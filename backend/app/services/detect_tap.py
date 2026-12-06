"""Process-global detect-and-tap engine: device screencap → OnnxDetector → adb input tap."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from app.clients import adb as adb_client
from app.clients.detector import Detection, OnnxDetector
from app.core import errors
from app.core.config.constant import OUTPUT_DIR
from app.core.config.settings import AutoLabelSettings
from app.core.enums import DetectTapMode, DetectTapStatus
from app.repositories.classes import ClassesRepository
from app.repositories.workspace import WorkspaceManager
from app.services.train_export import require_allowed_existing, to_wire_path
from app.services.video_detect import draw_detections

logger = logging.getLogger("detect_tap")

ROOT = OUTPUT_DIR / "detect-tap"
PREVIEW_DIR = ROOT / "preview"
DEFAULT_MODEL_WIRE = "backend/config/model/yolo26.onnx"
DEFAULT_TAP_INTERVAL_MS = 800
DEFAULT_MAX_TAPS = 50
PREVIEW_IMAGE_URL = "/api/detect-tap/preview/image"
LOG_BUFFER_LIMIT = 200
JPEG_QUALITY = 85
ACTIVE_STATUSES = frozenset(
    {
        DetectTapStatus.STARTING,
        DetectTapStatus.RUNNING,
        DetectTapStatus.CANCELLING,
    }
)

BusyFn = Callable[[], bool]
AutoLabelStatusFn = Callable[[], str | None]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ensure_root() -> None:
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)


CoordTransform = Literal["rot0", "rot90", "rot180", "rot270"]
SizeRelation = Literal["same", "transposed", "other"]


@dataclass(frozen=True, slots=True)
class FrameAlign:
    display_rotation: int  # response value: read R, or 0 if unread
    coord_transform: CoordTransform
    oriented_width: int
    oriented_height: int
    scale_x: float
    scale_y: float
    same_orientation_log: bool  # True → log「本帧同向，未叠加旋转」


@dataclass(frozen=True, slots=True)
class TapResult:
    center_x: float
    center_y: float
    tap_x: int
    tap_y: int
    align: FrameAlign


def classify_size_relation(cw: int, ch: int, ww: int, wh: int) -> SizeRelation:
    if cw <= 0 or ch <= 0 or ww <= 0 or wh <= 0:
        return "other"
    # Same aspect first: squares satisfy both same and reciprocal checks; prefer 同向.
    same = cw * wh == ch * ww
    transposed = ((cw == wh and ch == ww) or (cw * ww == ch * wh and cw != ww)) and not same
    if transposed:
        return "transposed"
    if same:
        return "same"
    return "other"


def select_coord_transform(
    *,
    capture_width: int,
    capture_height: int,
    wm_size_width: int,
    wm_size_height: int,
    display_rotation: int | None,
) -> FrameAlign:
    """§5.3.1 — choose transform from size relation + R. Never invent 90/270."""
    cw, ch, ww, wh = capture_width, capture_height, wm_size_width, wm_size_height
    relation = classify_size_relation(cw, ch, ww, wh)
    if relation == "other":
        raise errors.coord_space_mismatch("截图像素与设备分辨率尺寸关系不一致，无法换算点击坐标")

    if relation == "same":
        # Always rot0; record R (0 if unread). Never 502 for R∈{1,2,3}.
        r_resp = 0 if display_rotation is None else int(display_rotation)
        if r_resp not in (0, 1, 2, 3):
            r_resp = 0
        return FrameAlign(
            display_rotation=r_resp,
            coord_transform="rot0",
            oriented_width=cw,
            oriented_height=ch,
            scale_x=ww / cw,
            scale_y=wh / ch,
            same_orientation_log=True,
        )

    # transposed
    if display_rotation is None or display_rotation not in (0, 1, 2, 3):
        raise errors.display_rotation_unavailable(
            "截图与设备分辨率轴向转置，但无法读取显示器旋转，不能判定 90° 或 270°"
        )
    if display_rotation in (0, 2):
        raise errors.coord_space_mismatch(
            "截图与设备分辨率轴向转置，但读到的显示器旋转不是 90°/270°，无法对齐"
        )
    transform: CoordTransform = "rot90" if display_rotation == 1 else "rot270"
    ow, oh = ch, cw
    if ow <= 0 or oh <= 0 or ww <= 0 or wh <= 0 or ow * wh != oh * ww:
        raise errors.coord_space_mismatch("截图/设备分辨率/旋转变换不一致，无法换算点击坐标")
    return FrameAlign(
        display_rotation=int(display_rotation),
        coord_transform=transform,
        oriented_width=ow,
        oriented_height=oh,
        scale_x=ww / ow,
        scale_y=wh / oh,
        same_orientation_log=False,
    )


def _map_oriented(cx_px: float, cy_px: float, cw: int, ch: int, transform: CoordTransform) -> tuple[float, float, int, int]:
    if transform == "rot0":
        return cx_px, cy_px, cw, ch
    if transform == "rot90":
        return cy_px, (cw - 1 - cx_px), ch, cw
    if transform == "rot180":
        return (cw - 1 - cx_px), (ch - 1 - cy_px), cw, ch
    if transform == "rot270":
        return (ch - 1 - cy_px), cx_px, ch, cw
    raise errors.coord_space_mismatch("未知坐标变换")


def compute_tap(
    *,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    capture_width: int,
    capture_height: int,
    wm_size_width: int,
    wm_size_height: int,
    display_rotation: int | None,
    align: FrameAlign | None = None,
) -> TapResult:
    """Contract §5.3 with §5.3.1 axial alignment. Shared by preview taps and input tap."""
    center_x = (x1 + x2) / 2.0
    center_y = (y1 + y2) / 2.0
    cx_px = center_x * capture_width
    cy_px = center_y * capture_height
    frame = align or select_coord_transform(
        capture_width=capture_width,
        capture_height=capture_height,
        wm_size_width=wm_size_width,
        wm_size_height=wm_size_height,
        display_rotation=display_rotation,
    )
    ox, oy, ow, oh = _map_oriented(cx_px, cy_px, capture_width, capture_height, frame.coord_transform)
    if ow <= 0 or oh <= 0 or wm_size_width <= 0 or wm_size_height <= 0:
        raise errors.coord_space_mismatch("截图/设备分辨率/旋转变换不一致，无法换算点击坐标")
    if ow * wm_size_height != oh * wm_size_width:
        raise errors.coord_space_mismatch("截图/设备分辨率/旋转变换不一致，无法换算点击坐标")
    scale_x = wm_size_width / ow
    scale_y = wm_size_height / oh
    tap_x = int(round(ox * scale_x))
    tap_y = int(round(oy * scale_y))
    tap_x = min(max(tap_x, 0), wm_size_width - 1)
    tap_y = min(max(tap_y, 0), wm_size_height - 1)
    # Keep align scales authoritative (same math).
    align_out = FrameAlign(
        display_rotation=frame.display_rotation,
        coord_transform=frame.coord_transform,
        oriented_width=ow,
        oriented_height=oh,
        scale_x=scale_x,
        scale_y=scale_y,
        same_orientation_log=frame.same_orientation_log,
    )
    return TapResult(center_x=center_x, center_y=center_y, tap_x=tap_x, tap_y=tap_y, align=align_out)


def sort_candidates(items: list[dict]) -> list[dict]:
    """§6.3: confidence desc, center_y asc, center_x asc, class_id asc."""
    return sorted(
        items,
        key=lambda d: (-float(d["confidence"]), float(d["center_y"]), float(d["center_x"]), int(d["class_id"])),
    )


@dataclass(slots=True)
class DetectTapDefaults:
    model_source: Literal["default"]
    model_name: str
    model_path: str
    confidence: float
    tap_interval_ms: int
    max_taps: int
    mode: Literal["rescan"]


@dataclass(slots=True)
class DetectTapDevice:
    adb_available: bool
    connected: bool
    serial: str | None = None
    transport: Literal["usb", "tcp", "none"] = "none"
    state: str = "none"
    product: str | None = None
    model: str | None = None
    wm_size_width: int | None = None
    wm_size_height: int | None = None
    wm_density: int | None = None
    capture_width: int | None = None
    capture_height: int | None = None
    display_rotation: int | None = None


@dataclass(slots=True)
class DetectTapDetection:
    class_id: int
    class_name: str
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float
    center_x: float
    center_y: float
    tap_x: int
    tap_y: int
    selected: bool = False


@dataclass(slots=True)
class DetectTapPreview:
    id: str
    created_at: str
    image_url: str
    media_type: str
    capture_width: int
    capture_height: int
    wm_size_width: int
    wm_size_height: int
    display_rotation: int
    coord_transform: Literal["rot0", "rot90", "rot180", "rot270"]
    oriented_width: int
    oriented_height: int
    scale_x: float
    scale_y: float
    model_source: Literal["default", "custom"]
    model_name: str
    confidence: float
    detections: list[DetectTapDetection]
    image_path: Path


@dataclass(slots=True)
class DetectTapLastTap:
    class_id: int
    class_name: str
    tap_x: int
    tap_y: int
    confidence: float


@dataclass(slots=True)
class DetectTapJob:
    id: str
    status: DetectTapStatus = DetectTapStatus.STARTING
    mode: DetectTapMode = DetectTapMode.RESCAN
    class_ids: list[int] = field(default_factory=list)
    class_names: list[str] = field(default_factory=list)
    confidence: float = 0.25
    tap_interval_ms: int = DEFAULT_TAP_INTERVAL_MS
    max_taps: int = DEFAULT_MAX_TAPS
    taps_done: int = 0
    current_step: str = "connecting"
    last_tap: DetectTapLastTap | None = None
    model_source: Literal["default", "custom"] = "default"
    model_name: str = "yolo26.onnx"
    preview_id: str | None = None
    device_serial: str | None = None
    error: str | None = None
    log_tail: list[str] = field(default_factory=list)
    log_line_count: int = 0
    log_truncated: bool = False
    started_at: str | None = None
    finished_at: str | None = None
    cancelled: bool = False
    _log_buffer_start: int = 0
    # internal for same_frame
    _same_frame_dets: list[DetectTapDetection] = field(default_factory=list)
    _model_path: Path | None = None

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES


class DetectTapEngine:
    def __init__(
        self,
        *,
        auto_label: AutoLabelSettings,
        workspaces: WorkspaceManager,
        classes: ClassesRepository,
        get_auto_label_status: AutoLabelStatusFn | None = None,
        get_train_export_busy: BusyFn | None = None,
        get_video_detect_busy: BusyFn | None = None,
    ) -> None:
        self._auto_label = auto_label
        self._workspaces = workspaces
        self._classes = classes
        self._get_auto_label_status = get_auto_label_status
        self._get_train_export_busy = get_train_export_busy
        self._get_video_detect_busy = get_video_detect_busy
        self._lock = threading.RLock()
        self._preview: DetectTapPreview | None = None
        self._job: DetectTapJob | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._device_cache = DetectTapDevice(adb_available=False, connected=False)
        _ensure_root()

    # -- public -----------------------------------------------------------------

    def is_busy(self) -> bool:
        with self._lock:
            return self._job is not None and self._job.active

    def get_defaults(self) -> DetectTapDefaults:
        path = self._auto_label.model_path
        wire = to_wire_path(path) or DEFAULT_MODEL_WIRE
        return DetectTapDefaults(
            model_source="default",
            model_name=path.name,
            model_path=wire,
            confidence=self._auto_label.confidence,
            tap_interval_ms=DEFAULT_TAP_INTERVAL_MS,
            max_taps=DEFAULT_MAX_TAPS,
            mode="rescan",
        )

    def get_device(self, *, refresh: bool = True) -> DetectTapDevice:
        with self._lock:
            cached = replace(self._device_cache)
            capture_w = cached.capture_width
            capture_h = cached.capture_height
            if self._preview is not None:
                capture_w = self._preview.capture_width
                capture_h = self._preview.capture_height
        if not refresh:
            return replace(cached, capture_width=capture_w, capture_height=capture_h)
        device = self._probe_device()
        device = replace(device, capture_width=capture_w, capture_height=capture_h)
        with self._lock:
            self._device_cache = device
        return replace(device)

    def get_preview(self) -> DetectTapPreview | None:
        with self._lock:
            return None if self._preview is None else replace(self._preview, detections=list(self._preview.detections))

    def get_job(self, *, since_line: int = 0) -> DetectTapJob | None:
        with self._lock:
            if self._job is None:
                return None
            return self._snapshot(self._job, since_line=since_line)

    def preview_image(self) -> tuple[Path, str]:
        with self._lock:
            preview = self._preview
            if preview is None or not preview.image_path.is_file():
                raise errors.detect_tap_preview_not_found("还没有预览图，请先截屏检测")
            return preview.image_path, preview.media_type

    def create_preview(
        self,
        *,
        confidence: float | None = None,
        model_path: str | None = None,
        class_ids: Sequence[int] | None = None,
    ) -> tuple[DetectTapPreview, DetectTapDevice]:
        self._refuse_if_busy_peers(for_preview=True)
        conf = self._auto_label.confidence if confidence is None else float(confidence)
        path, model_source = self._resolve_model(model_path)
        adb = adb_client.require_adb()
        device_info = adb_client.require_single_ready_device(adb)
        wm_w, wm_h = adb_client.wm_size(device_info.serial, adb)
        density = adb_client.wm_density(device_info.serial, adb)
        rotation = adb_client.read_display_rotation(device_info.serial, adb)
        png = adb_client.screencap_png(device_info.serial, adb)
        image = self._decode_png(png)
        capture_h, capture_w = image.shape[:2]
        names = self._class_names_for(path)
        selected_ids = self._normalize_class_ids(class_ids, names, required=False)

        align = select_coord_transform(
            capture_width=capture_w,
            capture_height=capture_h,
            wm_size_width=wm_w,
            wm_size_height=wm_h,
            display_rotation=rotation,
        )
        if align.same_orientation_log:
            logger.info(
                "本帧同向，未叠加旋转 capture=%sx%s wm=%sx%s display_rotation=%s",
                capture_w,
                capture_h,
                wm_w,
                wm_h,
                align.display_rotation,
            )

        detector = OnnxDetector(path, use_gpu=self._auto_label.use_gpu, device_id=self._auto_label.device_id)
        classes_map = {i: i for i in detector.names}
        found = detector.detect(image, conf, classes_map)
        detections = self._to_detections(
            found,
            names,
            capture_w,
            capture_h,
            wm_w,
            wm_h,
            selected_ids,
            display_rotation=rotation,
            align=align,
        )

        # Draw overlay with the shared 20-colour palette (video_detect helpers).
        overlay = image.copy()
        draw_detections(overlay, found, {d.class_id: d.class_name for d in detections} | dict(detector.names))

        preview_id = f"dtprev_{uuid.uuid4().hex[:12]}"
        image_path = PREVIEW_DIR / f"{preview_id}.jpg"
        ok, buf = cv2.imencode(".jpg", overlay, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
        if not ok:
            raise errors.storage_error(OSError("encode preview jpeg failed"))
        try:
            image_path.write_bytes(buf.tobytes())
        except OSError as exc:
            raise errors.storage_error(exc) from exc

        preview = DetectTapPreview(
            id=preview_id,
            created_at=_now_iso(),
            image_url=PREVIEW_IMAGE_URL,
            media_type="image/jpeg",
            capture_width=capture_w,
            capture_height=capture_h,
            wm_size_width=wm_w,
            wm_size_height=wm_h,
            display_rotation=align.display_rotation,
            coord_transform=align.coord_transform,
            oriented_width=align.oriented_width,
            oriented_height=align.oriented_height,
            scale_x=align.scale_x,
            scale_y=align.scale_y,
            model_source=model_source,
            model_name=path.name,
            confidence=conf,
            detections=detections,
            image_path=image_path,
        )
        device = DetectTapDevice(
            adb_available=True,
            connected=True,
            serial=device_info.serial,
            transport=device_info.transport,
            state=device_info.state,
            product=device_info.product,
            model=device_info.model,
            wm_size_width=wm_w,
            wm_size_height=wm_h,
            wm_density=density,
            capture_width=capture_w,
            capture_height=capture_h,
            display_rotation=align.display_rotation,
        )
        with self._lock:
            old = self._preview
            self._preview = preview
            self._device_cache = device
        if old is not None and old.image_path != image_path:
            old.image_path.unlink(missing_ok=True)
        return preview, device

    def start(
        self,
        *,
        class_ids: Sequence[int],
        confidence: float | None = None,
        model_path: str | None = None,
        tap_interval_ms: int | None = None,
        max_taps: int | None = None,
        mode: DetectTapMode | None = None,
        preview_id: str | None = None,
    ) -> DetectTapJob:
        self._refuse_if_busy_peers(for_preview=False)
        conf = self._auto_label.confidence if confidence is None else float(confidence)
        interval = DEFAULT_TAP_INTERVAL_MS if tap_interval_ms is None else int(tap_interval_ms)
        limit = DEFAULT_MAX_TAPS if max_taps is None else int(max_taps)
        run_mode = mode or DetectTapMode.RESCAN
        path, model_source = self._resolve_model(model_path)
        names = self._class_names_for(path)
        ids = self._normalize_class_ids(class_ids, names, required=True)
        class_names = [names.get(i, str(i)) for i in ids]

        with self._lock:
            preview = self._preview
        same_frame_dets: list[DetectTapDetection] = []
        if run_mode is DetectTapMode.SAME_FRAME:
            if not preview_id:
                raise errors.validation_error("same_frame 模式必须提供 preview_id")
            if preview is None or preview.id != preview_id:
                raise errors.detect_tap_preview_not_found("找不到该预览，请重新截屏检测后再用 same_frame")
            rows = [
                {
                    "class_id": x.class_id,
                    "class_name": x.class_name,
                    "confidence": x.confidence,
                    "x1": x.x1,
                    "y1": x.y1,
                    "x2": x.x2,
                    "y2": x.y2,
                    "center_x": x.center_x,
                    "center_y": x.center_y,
                    "tap_x": x.tap_x,
                    "tap_y": x.tap_y,
                }
                for x in preview.detections
                if x.class_id in set(ids) and x.confidence >= conf
            ]
            same_frame_dets = [
                DetectTapDetection(
                    class_id=int(d["class_id"]),
                    class_name=str(d["class_name"]),
                    confidence=float(d["confidence"]),
                    x1=float(d["x1"]),
                    y1=float(d["y1"]),
                    x2=float(d["x2"]),
                    y2=float(d["y2"]),
                    center_x=float(d["center_x"]),
                    center_y=float(d["center_y"]),
                    tap_x=int(d["tap_x"]),
                    tap_y=int(d["tap_y"]),
                    selected=True,
                )
                for d in sort_candidates(rows)
            ]
            used_preview_id = preview.id
        else:
            used_preview_id = preview.id if preview is not None else None

        adb = adb_client.require_adb()
        device_info = adb_client.require_single_ready_device(adb)

        with self._lock:
            if self._job is not None and self._job.active:
                raise errors.detect_tap_busy("正在执行检测并点击，请稍候或先取消")
            job = DetectTapJob(
                id=f"dtjob_{uuid.uuid4().hex[:12]}",
                status=DetectTapStatus.STARTING,
                mode=run_mode,
                class_ids=ids,
                class_names=class_names,
                confidence=conf,
                tap_interval_ms=interval,
                max_taps=limit,
                current_step="connecting",
                model_source=model_source,
                model_name=path.name,
                preview_id=used_preview_id if run_mode is DetectTapMode.SAME_FRAME else used_preview_id,
                device_serial=device_info.serial,
                started_at=_now_iso(),
                _same_frame_dets=same_frame_dets,
                _model_path=path,
            )
            self._append_log(
                job,
                f"已受理：mode={run_mode.value} serial={device_info.serial} classes={ids} max_taps={limit}",
            )
            if run_mode is DetectTapMode.SAME_FRAME:
                self._append_log(job, "same_frame：过程中旋转设备可能导致点击偏移")
            self._job = job
            self._thread = threading.Thread(target=self._run, args=(job,), name="detect-tap", daemon=True)
            self._thread.start()
        return self.get_job()  # type: ignore[return-value]

    def cancel(self) -> DetectTapJob | None:
        with self._lock:
            job = self._job
            if job is None:
                return None
            if not job.active:
                return self._snapshot(job)
            job.cancelled = True
            if job.status is not DetectTapStatus.CANCELLING:
                job.status = DetectTapStatus.CANCELLING
                job.current_step = "cancelling"
                self._append_log(job, "正在取消…")
            return self._snapshot(job)

    def stop(self) -> None:
        self._stopping = True
        with self._lock:
            if self._job is not None and self._job.active:
                self._job.cancelled = True
                self._job.status = DetectTapStatus.CANCELLING
            thread = self._thread
        if thread is not None:
            thread.join(20.0)

    # -- internals --------------------------------------------------------------

    def _refuse_if_busy_peers(self, *, for_preview: bool) -> None:
        with self._lock:
            if self._job is not None and self._job.active:
                raise errors.detect_tap_busy("正在执行检测并点击，请稍候或先取消")
        if self._get_auto_label_status is not None and self._get_auto_label_status() is not None:
            raise errors.auto_label_busy("自动标注正在进行，请等它完成或先停止")
        if self._get_train_export_busy is not None and self._get_train_export_busy():
            raise errors.train_export_busy("正在训练或导出，请稍候再试")
        if self._get_video_detect_busy is not None and self._get_video_detect_busy():
            raise errors.video_detect_busy("正在检测展示视频，请稍候再试或先取消")

    def _resolve_model(self, model_path: str | None) -> tuple[Path, Literal["default", "custom"]]:
        if model_path:
            path = require_allowed_existing(
                model_path,
                missing="找不到模型文件",
                kind="onnx",
            )
            if path.suffix.lower() != ".onnx":
                raise errors.model_invalid("模型要是 ONNX 格式，扩展名 .onnx")
            return path, "custom"
        path = self._auto_label.model_path
        if not path.is_file():
            raise errors.model_not_found(f"没有默认模型文件：{path.name}")
        if path.suffix.lower() != ".onnx":
            raise errors.model_invalid("默认模型要是 ONNX 格式，扩展名 .onnx")
        return path, "default"

    def _class_names_for(self, model_path: Path) -> dict[int, str]:
        """O2: with workspace (even empty/missing classes.txt) never fall back to model names."""
        workspace = self._workspaces._current
        if workspace is not None:
            # ClassesRepository.list returns [] when classes.txt is missing.
            names = self._classes.list(workspace)
            return {i: name for i, name in enumerate(names)}
        from app.clients.detector import read_class_names

        listed = read_class_names(model_path)
        return {i: name for i, name in enumerate(listed)}

    def _normalize_class_ids(
        self, class_ids: Sequence[int] | None, names: dict[int, str], *, required: bool
    ) -> list[int]:
        if class_ids is None:
            if required:
                raise errors.validation_error("请至少选择一个类别")
            return []
        seen: set[int] = set()
        ordered: list[int] = []
        for raw in class_ids:
            cid = int(raw)
            if cid in seen:
                continue
            if cid not in names:
                raise errors.validation_error(f"类别编号 {cid} 不存在")
            seen.add(cid)
            ordered.append(cid)
        if required and not ordered:
            raise errors.validation_error("请至少选择一个类别")
        return ordered

    def _to_detections(
        self,
        found: list[Detection],
        names: dict[int, str],
        capture_w: int,
        capture_h: int,
        wm_w: int,
        wm_h: int,
        selected_ids: Sequence[int],
        *,
        display_rotation: int | None,
        align: FrameAlign | None = None,
    ) -> list[DetectTapDetection]:
        selected = set(selected_ids)
        out: list[DetectTapDetection] = []
        for det in found:
            mapped = compute_tap(
                x1=det.x1,
                y1=det.y1,
                x2=det.x2,
                y2=det.y2,
                capture_width=capture_w,
                capture_height=capture_h,
                wm_size_width=wm_w,
                wm_size_height=wm_h,
                display_rotation=display_rotation,
                align=align,
            )
            out.append(
                DetectTapDetection(
                    class_id=det.class_id,
                    class_name=names.get(det.class_id, str(det.class_id)),
                    confidence=float(det.confidence),
                    x1=float(det.x1),
                    y1=float(det.y1),
                    x2=float(det.x2),
                    y2=float(det.y2),
                    center_x=mapped.center_x,
                    center_y=mapped.center_y,
                    tap_x=mapped.tap_x,
                    tap_y=mapped.tap_y,
                    selected=(det.class_id in selected) if selected else False,
                )
            )
        return out

    def _decode_png(self, png: bytes) -> np.ndarray:
        image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None or not image.size:
            raise errors.screencap_failed("截屏数据无法解码")
        return image

    def _probe_device(self) -> DetectTapDevice:
        adb = adb_client.find_adb()
        if not adb:
            return DetectTapDevice(adb_available=False, connected=False, state="none", transport="none")
        try:
            devices = adb_client.list_devices(adb)
        except errors.AppError:
            return DetectTapDevice(adb_available=True, connected=False, state="none", transport="none")
        ready = [d for d in devices if d.state == "device"]
        if len(ready) == 1:
            d = ready[0]
            wm_w = wm_h = density = None
            try:
                wm_w, wm_h = adb_client.wm_size(d.serial, adb)
            except errors.AppError as exc:
                logger.info("wm size probe failed: %s", exc.detail)
            try:
                density = adb_client.wm_density(d.serial, adb)
            except errors.AppError:
                density = None
            return DetectTapDevice(
                adb_available=True,
                connected=True,
                serial=d.serial,
                transport=d.transport,
                state=d.state,
                product=d.product,
                model=d.model,
                wm_size_width=wm_w,
                wm_size_height=wm_h,
                wm_density=density,
            )
        if not devices:
            return DetectTapDevice(adb_available=True, connected=False, state="none", transport="none")
        # Prefer first listed for GET display when not uniquely ready.
        d = devices[0]
        return DetectTapDevice(
            adb_available=True,
            connected=False,
            serial=d.serial if len(devices) == 1 else None,
            transport=d.transport if len(devices) == 1 else "none",
            state=d.state if len(devices) == 1 else ("device" if len(ready) > 1 else d.state),
            product=d.product if len(devices) == 1 else None,
            model=d.model if len(devices) == 1 else None,
        )

    def _run(self, job: DetectTapJob) -> None:
        try:
            if job.mode is DetectTapMode.SAME_FRAME:
                self._run_same_frame(job)
            else:
                self._run_rescan(job)
        except errors.AppError as exc:
            logger.warning("detect-tap failed: %s", exc.detail)
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    job.status = DetectTapStatus.FAILED
                    job.error = errors.client_detail(exc)
                    job.current_step = "failed"
                    job.finished_at = _now_iso()
                    self._append_log(job, f"失败：{job.error}")
        except Exception:  # noqa: BLE001
            logger.exception("detect-tap failed")
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    job.status = DetectTapStatus.FAILED
                    job.error = "检测并点击失败，请查看后端日志"
                    job.current_step = "failed"
                    job.finished_at = _now_iso()
                    self._append_log(job, f"失败：{job.error}")
        finally:
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    if job.cancelled:
                        job.status = DetectTapStatus.CANCELLED
                        job.current_step = "cancelled"
                    else:
                        job.status = DetectTapStatus.FAILED
                        job.error = job.error or "任务异常结束"
                        job.current_step = "failed"
                    job.finished_at = job.finished_at or _now_iso()

    def _should_stop(self, job: DetectTapJob) -> bool:
        return job.cancelled or self._stopping

    def _wait_interval(self, job: DetectTapJob) -> None:
        deadline = time.monotonic() + job.tap_interval_ms / 1000.0
        with self._lock:
            job.current_step = "waiting"
        while time.monotonic() < deadline and not self._should_stop(job):
            time.sleep(min(0.05, deadline - time.monotonic()))

    def _run_rescan(self, job: DetectTapJob) -> None:
        assert job._model_path is not None
        adb = adb_client.require_adb()
        with self._lock:
            job.status = DetectTapStatus.RUNNING
            job.current_step = "capturing"
            self._append_log(job, "开始 rescan 循环")

        detector: OnnxDetector | None = None
        while not self._should_stop(job):
            if job.taps_done >= job.max_taps:
                break
            serial = job.device_serial
            if not serial:
                raise errors.device_not_found("没有已连接的安卓设备，请用 USB 或无线调试连接后再试")
            # Re-validate device each loop
            device = adb_client.require_single_ready_device(adb)
            if device.serial != serial:
                raise errors.device_offline("作业绑定的设备已变化或断开")
            with self._lock:
                job.current_step = "capturing"
            wm_w, wm_h = adb_client.wm_size(serial, adb)
            rotation = adb_client.read_display_rotation(serial, adb)
            png = adb_client.screencap_png(serial, adb)
            image = self._decode_png(png)
            capture_h, capture_w = image.shape[:2]
            align = select_coord_transform(
                capture_width=capture_w,
                capture_height=capture_h,
                wm_size_width=wm_w,
                wm_size_height=wm_h,
                display_rotation=rotation,
            )
            with self._lock:
                job.current_step = "detecting"
                self._append_log(
                    job,
                    f"截屏 {capture_w}x{capture_h} wm={wm_w}x{wm_h} R={align.display_rotation} {align.coord_transform}",
                )
                if align.same_orientation_log:
                    self._append_log(job, "本帧同向，未叠加旋转")
            if detector is None:
                detector = OnnxDetector(
                    job._model_path,
                    use_gpu=self._auto_label.use_gpu,
                    device_id=self._auto_label.device_id,
                )
            names = self._class_names_for(job._model_path)
            found = detector.detect(image, job.confidence, {i: i for i in detector.names})
            dets = self._to_detections(
                found,
                names,
                capture_w,
                capture_h,
                wm_w,
                wm_h,
                job.class_ids,
                display_rotation=rotation,
                align=align,
            )
            candidates = [
                {
                    "class_id": d.class_id,
                    "class_name": d.class_name,
                    "confidence": d.confidence,
                    "center_x": d.center_x,
                    "center_y": d.center_y,
                    "tap_x": d.tap_x,
                    "tap_y": d.tap_y,
                }
                for d in dets
                if d.class_id in set(job.class_ids) and d.confidence >= job.confidence
            ]
            ordered = sort_candidates(candidates)
            if not ordered:
                with self._lock:
                    self._append_log(job, "无符合条件的检测框，结束")
                break
            target = ordered[0]
            with self._lock:
                job.current_step = "tapping"
                self._append_log(
                    job,
                    f"点击 {target['class_name']} @ ({target['tap_x']},{target['tap_y']}) conf={target['confidence']:.2f}",
                )
            try:
                adb_client.input_tap(serial, int(target["tap_x"]), int(target["tap_y"]), adb)
            except errors.AppError as exc:
                raise exc
            with self._lock:
                job.taps_done += 1
                job.last_tap = DetectTapLastTap(
                    class_id=int(target["class_id"]),
                    class_name=str(target["class_name"]),
                    tap_x=int(target["tap_x"]),
                    tap_y=int(target["tap_y"]),
                    confidence=float(target["confidence"]),
                )
            if job.taps_done >= job.max_taps or self._should_stop(job):
                break
            self._wait_interval(job)

        with self._lock:
            if self._should_stop(job):
                job.status = DetectTapStatus.CANCELLED
                job.current_step = "cancelled"
                self._append_log(job, "已取消")
            else:
                job.status = DetectTapStatus.FINISHED
                job.current_step = "done"
                self._append_log(job, f"完成：成功点击 {job.taps_done} 次")
            job.finished_at = _now_iso()

    def _run_same_frame(self, job: DetectTapJob) -> None:
        adb = adb_client.require_adb()
        with self._lock:
            job.status = DetectTapStatus.RUNNING
            dets = list(job._same_frame_dets)
            self._append_log(job, f"same_frame：共 {len(dets)} 个候选")
        for det in dets:
            if self._should_stop(job) or job.taps_done >= job.max_taps:
                break
            serial = job.device_serial
            if not serial:
                raise errors.device_not_found("没有已连接的安卓设备，请用 USB 或无线调试连接后再试")
            device = adb_client.require_single_ready_device(adb)
            if device.serial != serial:
                raise errors.device_offline("作业绑定的设备已变化或断开")
            with self._lock:
                job.current_step = "tapping"
                self._append_log(
                    job,
                    f"点击 {det.class_name} @ ({det.tap_x},{det.tap_y}) conf={det.confidence:.2f}",
                )
            adb_client.input_tap(serial, det.tap_x, det.tap_y, adb)
            with self._lock:
                job.taps_done += 1
                job.last_tap = DetectTapLastTap(
                    class_id=det.class_id,
                    class_name=det.class_name,
                    tap_x=det.tap_x,
                    tap_y=det.tap_y,
                    confidence=det.confidence,
                )
            if job.taps_done >= job.max_taps or self._should_stop(job):
                break
            if det is not dets[-1]:
                self._wait_interval(job)
        with self._lock:
            if self._should_stop(job):
                job.status = DetectTapStatus.CANCELLED
                job.current_step = "cancelled"
                self._append_log(job, "已取消")
            else:
                job.status = DetectTapStatus.FINISHED
                job.current_step = "done"
                self._append_log(job, f"完成：成功点击 {job.taps_done} 次")
            job.finished_at = _now_iso()

    def _append_log(self, job: DetectTapJob, line: str) -> None:
        job.log_line_count += 1
        job.log_tail.append(line)
        overflow = len(job.log_tail) - LOG_BUFFER_LIMIT
        if overflow > 0:
            del job.log_tail[:overflow]
            job._log_buffer_start += overflow
            job.log_truncated = True

    def _snapshot(self, job: DetectTapJob, *, since_line: int = 0) -> DetectTapJob:
        if since_line < 0:
            since_line = 0
        buffer_start = job._log_buffer_start
        truncated = job.log_truncated
        if since_line < buffer_start:
            truncated = True
            start_offset = 0
        else:
            start_offset = since_line - buffer_start
        lines = list(job.log_tail[start_offset:])
        if len(lines) > 500:
            lines = lines[-500:]
            truncated = True
        return DetectTapJob(
            id=job.id,
            status=job.status,
            mode=job.mode,
            class_ids=list(job.class_ids),
            class_names=list(job.class_names),
            confidence=job.confidence,
            tap_interval_ms=job.tap_interval_ms,
            max_taps=job.max_taps,
            taps_done=job.taps_done,
            current_step=job.current_step,
            last_tap=None
            if job.last_tap is None
            else DetectTapLastTap(
                class_id=job.last_tap.class_id,
                class_name=job.last_tap.class_name,
                tap_x=job.last_tap.tap_x,
                tap_y=job.last_tap.tap_y,
                confidence=job.last_tap.confidence,
            ),
            model_source=job.model_source,
            model_name=job.model_name,
            preview_id=job.preview_id,
            device_serial=job.device_serial,
            error=job.error,
            log_tail=lines,
            log_line_count=job.log_line_count,
            log_truncated=truncated,
            started_at=job.started_at,
            finished_at=job.finished_at,
            cancelled=job.cancelled,
            _log_buffer_start=buffer_start,
        )


def build_engine(
    *,
    auto_label: AutoLabelSettings,
    workspaces: WorkspaceManager,
    classes: ClassesRepository,
    get_auto_label_status: AutoLabelStatusFn | None = None,
    get_train_export_busy: BusyFn | None = None,
    get_video_detect_busy: BusyFn | None = None,
) -> DetectTapEngine:
    return DetectTapEngine(
        auto_label=auto_label,
        workspaces=workspaces,
        classes=classes,
        get_auto_label_status=get_auto_label_status,
        get_train_export_busy=get_train_export_busy,
        get_video_detect_busy=get_video_detect_busy,
    )
