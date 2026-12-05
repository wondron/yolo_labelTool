"""Process-global video-detect demo engine for Yolo26-Annotation.

Uploads a temporary test video, runs OnnxDetector frame-by-frame, writes an overlay
mp4 under ``backend/output/video-detect/``. Does not touch workspace images/labels.
Must not import ultralytics.
"""

from __future__ import annotations

import logging
import time
import os
import shutil
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import cv2
import numpy as np

from app.clients.detector import Detection, OnnxDetector
from app.clients.video_reader import probe_video
from app.core import errors
from app.core.config.constant import OUTPUT_DIR
from app.core.config.settings import AutoLabelSettings, VideoSettings
from app.core.enums import VideoDetectStatus
from app.services.auto_label import find_model

logger = logging.getLogger("video_detect")

ROOT = OUTPUT_DIR / "video-detect"
SOURCES_DIR = ROOT / "sources"
JOBS_DIR = ROOT / "jobs"

LOG_BUFFER_LIMIT = 200
# Packaging state (running + current_frame == total_frames) must stay visible
# long enough for a ~1000ms frontend poll. Encode time counts toward this.
_MUX_VISIBLE_SECONDS = 1.1
RESULT_URL = "/api/video-detect/result"
DOWNLOAD_URL = "/api/video-detect/result/download"
ACTIVE_STATUSES = frozenset(
    {
        VideoDetectStatus.STARTING,
        VideoDetectStatus.RUNNING,
        VideoDetectStatus.CANCELLING,
    }
)
_FREE_SPACE_MARGIN = 64 * 2**20
_WRITE_SIZE = 8 * 2**20
_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path(r"C:\Windows\Fonts\msyhbd.ttc"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)

AutoLabelStatusFn = Callable[[], str | None]
TrainExportBusyFn = Callable[[], bool]


@dataclass(slots=True)
class VideoDetectDefaults:
    model_source: Literal["default"]
    model_name: str
    confidence: float
    max_video_bytes: int
    extensions: list[str]


@dataclass(slots=True)
class VideoDetectSource:
    id: str
    name: str
    size_bytes: int
    width: int
    height: int
    fps: float
    duration_seconds: float
    path: Path  # absolute; never exposed on the wire


@dataclass(slots=True)
class VideoDetectJob:
    id: str
    status: VideoDetectStatus = VideoDetectStatus.STARTING
    current_frame: int | None = None
    total_frames: int | None = None
    boxes_total: int = 0
    error: str | None = None
    source_id: str = ""
    source_name: str = ""
    model_source: Literal["default", "custom"] = "default"
    model_name: str = ""
    confidence: float = 0.25
    device: str | None = None
    result_ready: bool = False
    result_name: str | None = None
    result_media_type: str | None = None
    result_url: str | None = None
    download_url: str | None = None
    log_tail: list[str] = field(default_factory=list)
    log_line_count: int = 0
    log_truncated: bool = False
    # Internal
    result_path: Path | None = None
    input_path: Path | None = None
    cancelled: bool = False
    _log_buffer_start: int = 0

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES


def _ensure_root() -> None:
    SOURCES_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)


def _rm_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _hardlink_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _extension(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def _result_download_name(source_name: str) -> str:
    stem = Path(source_name).stem or "demo"
    return f"{stem}.detected.mp4"


def _ascii_filename(name: str) -> str:
    cleaned = "".join(ch if 32 <= ord(ch) < 127 and ch not in '\\/:"*?<>|' else "_" for ch in name)
    return cleaned.strip(" ._") or "result.mp4"


def content_disposition(disposition: str, filename: str) -> str:
    ascii_name = _ascii_filename(filename)
    encoded = quote(filename, safe="")
    return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


# Same 20-colour cycle as frontend/src/entities/label-class/model.ts (SSOT). Do not invent a second table.
_CLASS_PALETTE = (
    "#ff3b30",
    "#0a84ff",
    "#34c759",
    "#ff9f0a",
    "#bf5af2",
    "#00c7be",
    "#ffd60a",
    "#ff2d92",
    "#5e5ce6",
    "#a2845e",
    "#64d2ff",
    "#9be000",
    "#ff4fd8",
    "#ff6d00",
    "#12a178",
    "#afb42b",
    "#ff375f",
    "#1de9b6",
    "#ff8a65",
    "#00a0d2",
)


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    raw = color.removeprefix("#")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def class_color_bgr(class_id: int) -> tuple[int, int, int]:
    """OpenCV stroke/fill: PALETTE[id % 20] as BGR (hex is RGB)."""
    red, green, blue = _hex_to_rgb(_CLASS_PALETTE[class_id % 20])
    return (blue, green, red)


def class_text_color_rgb(class_id: int) -> tuple[int, int, int]:
    """Same formula as frontend classTextColor: luminance > 150 → #111, else #fff."""
    red, green, blue = _hex_to_rgb(_CLASS_PALETTE[class_id % 20])
    luminance = 0.299 * red + 0.587 * green + 0.114 * blue
    return (0x11, 0x11, 0x11) if luminance > 150 else (0xFF, 0xFF, 0xFF)


def class_text_color_bgr(class_id: int) -> tuple[int, int, int]:
    red, green, blue = class_text_color_rgb(class_id)
    return (blue, green, red)


def _draw_label_cv(
    image: np.ndarray,
    text: str,
    origin: tuple[int, int],
    fill_bgr: tuple[int, int, int],
    text_bgr: tuple[int, int, int],
) -> None:
    x, y = origin
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale, thickness = 0.5, 1
    (text_w, text_h), baseline = cv2.getTextSize(text, font, scale, thickness)
    pad = 2
    left, top = x, max(0, y - text_h - pad)
    cv2.rectangle(
        image,
        (left, top),
        (left + text_w + 2 * pad, top + text_h + baseline + pad),
        fill_bgr,
        cv2.FILLED,
    )
    cv2.putText(image, text, (left + pad, top + text_h + pad), font, scale, text_bgr, thickness, cv2.LINE_AA)


def _draw_label(
    image: np.ndarray,
    text: str,
    origin: tuple[int, int],
    fill_bgr: tuple[int, int, int],
    text_bgr: tuple[int, int, int],
) -> None:
    """UTF-8 overlay via Pillow when available; otherwise ASCII putText / class-id fallback already applied."""
    x, y = origin
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        _draw_label_cv(image, text, origin, fill_bgr, text_bgr)
        return

    font = None
    for candidate in _FONT_CANDIDATES:
        if candidate.is_file():
            try:
                font = ImageFont.truetype(str(candidate), 16)
                break
            except OSError:
                continue
    if font is None:
        _draw_label_cv(image, text, origin, fill_bgr, text_bgr)
        return

    fill_rgb = (fill_bgr[2], fill_bgr[1], fill_bgr[0])
    text_rgb = (text_bgr[2], text_bgr[1], text_bgr[0])
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb)
    draw = ImageDraw.Draw(pil)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad = 2
    left, top = x, max(0, y - th - pad)
    draw.rectangle((left, top, left + tw + 2 * pad, top + th + 2 * pad), fill=fill_rgb)
    draw.text((left + pad, top + pad), text, font=font, fill=text_rgb)
    image[:, :, :] = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)


def draw_detections(image: np.ndarray, detections: list[Detection], names: dict[int, str]) -> None:
    height, width = image.shape[:2]
    for det in detections:
        x1 = int(round(det.x1 * width))
        y1 = int(round(det.y1 * height))
        x2 = int(round(det.x2 * width))
        y2 = int(round(det.y2 * height))
        fill_bgr = class_color_bgr(det.class_id)
        text_bgr = class_text_color_bgr(det.class_id)
        cv2.rectangle(image, (x1, y1), (x2, y2), fill_bgr, 2)
        raw_name = names.get(det.class_id, str(det.class_id))
        try:
            raw_name.encode("ascii")
            label = f"{raw_name} {det.confidence:.2f}"
        except UnicodeEncodeError:
            # Prefer readable Chinese via Pillow; keep id in the string as a stable fallback token.
            label = f"{raw_name} {det.confidence:.2f}"
        _draw_label(image, label, (x1, y1), fill_bgr, text_bgr)

def _open_writer(path: Path, fps: float, size: tuple[int, int]) -> tuple[cv2.VideoWriter, str]:
    """Open a VideoWriter. Prefer mp4v (widely available via OpenCV FFmpeg); try H.264 tags next.
    Returns (writer, media_type). Caller may log which fourcc opened.
    """
    width, height = size
    fps = fps if fps and fps > 0 else 25.0
    # mp4v first: OpenH264 is often missing on Windows onnxgpu images; avc1/H264 then spam stderr.
    last_error = None
    for fourcc_name in ("mp4v", "avc1", "H264", "X264"):
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*fourcc_name), fps, (width, height))
        if writer.isOpened():
            logger.info("video writer opened with fourcc=%s -> %s", fourcc_name, path.name)
            return writer, "video/mp4"
        writer.release()
        last_error = fourcc_name
    raise errors.internal_error(f"无法创建展示视频编码器（tried up to {last_error})")


class VideoDetectEngine:
    """One process-global source + one active detect/overlay job."""

    def __init__(
        self,
        *,
        video: VideoSettings,
        auto_label: AutoLabelSettings,
        get_auto_label_status: AutoLabelStatusFn | None = None,
        get_train_export_busy: TrainExportBusyFn | None = None,
    ) -> None:
        self._video = video
        self._auto_label = auto_label
        self._get_auto_label_status = get_auto_label_status
        self._get_train_export_busy = get_train_export_busy
        self._lock = threading.RLock()
        self._source: VideoDetectSource | None = None
        self._job: VideoDetectJob | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._font_warned = False
        self._mux_visible_seconds = _MUX_VISIBLE_SECONDS
        _ensure_root()

    # -- public -----------------------------------------------------------------

    def get_defaults(self) -> VideoDetectDefaults:
        return VideoDetectDefaults(
            model_source="default",
            model_name=self._auto_label.model_path.name,
            confidence=self._auto_label.confidence,
            max_video_bytes=self._video.max_video_bytes,
            extensions=list(self._video.extensions),
        )

    def is_busy(self) -> bool:
        with self._lock:
            return self._job is not None and self._job.active

    def get_source(self) -> VideoDetectSource | None:
        with self._lock:
            return None if self._source is None else replace(self._source)

    def get_job(self, *, since_line: int = 0) -> VideoDetectJob | None:
        with self._lock:
            if self._job is None:
                return None
            return self._snapshot(self._job, since_line=since_line)

    def result_file(self) -> tuple[Path, str, str]:
        """(path, media_type, download_name) for a finished result; else raises."""
        with self._lock:
            job = self._job
            if (
                job is None
                or job.status is not VideoDetectStatus.FINISHED
                or not job.result_ready
                or job.result_path is None
                or not job.result_path.is_file()
            ):
                raise errors.video_detect_result_not_found("还没有可播放的检测展示视频")
            return job.result_path, job.result_media_type or "video/mp4", job.result_name or "demo.detected.mp4"

    async def upload_source(
        self,
        *,
        name: str,
        declared_size: int | None,
        body: AsyncIterator[bytes],
    ) -> VideoDetectSource:
        suffix = _extension(name)
        if suffix not in self._video.extensions:
            raise errors.unsupported_media_type(
                f"不支持 .{suffix or '?'} 视频；允许：{', '.join(self._video.extensions)}"
            )
        _ensure_root()
        if declared_size is not None:
            if declared_size == 0:
                raise errors.empty_file("上传的文件是空的")
            if declared_size > self._video.max_video_bytes:
                raise errors.file_too_large(
                    f"视频超过 {self._video.max_video_bytes / 2**30:g} GB 的上限"
                )
            free = shutil.disk_usage(ROOT).free
            if free < declared_size + _FREE_SPACE_MARGIN:
                raise errors.insufficient_storage(
                    f"临时目录所在磁盘只剩 {free / 2**30:.1f} GB，放不下这个测试视频"
                )

        source_id = f"vdsrc_{uuid.uuid4().hex[:12]}"
        folder = SOURCES_DIR / source_id
        folder.mkdir(parents=True, exist_ok=True)
        part = folder / f"video.{suffix}"
        try:
            size = await self._store(body, part)
            info = probe_video(part)
        except Exception:
            _rm_tree(folder)
            raise

        source = VideoDetectSource(
            id=source_id,
            name=name,
            size_bytes=size,
            width=info.width,
            height=info.height,
            fps=info.fps,
            duration_seconds=info.duration_seconds,
            path=part,
        )
        with self._lock:
            previous = self._source
            self._source = source
            occupied = (
                self._job is not None
                and self._job.active
                and previous is not None
                and self._job.source_id == previous.id
            )
        if previous is not None and not occupied:
            _rm_tree(previous.path.parent)
        elif previous is not None and occupied:
            # Job holds a snapshot; the old source dir can still be removed after hardlink.
            # Keep files if hardlink may share inode — safe to leave until job ends.
            pass
        return source

    def delete_source(self) -> str | None:
        with self._lock:
            source = self._source
            if source is None:
                return None
            if self._job is not None and self._job.active and self._job.source_id == source.id:
                raise errors.video_detect_busy("正在检测展示这段视频，请先取消或等它完成再删除")
            self._source = None
            path = source.path
            source_id = source.id
        _rm_tree(path.parent)
        return source_id

    def start(
        self,
        *,
        source_id: str,
        confidence: float | None = None,
        model_path: str | None = None,
    ) -> VideoDetectJob:
        # Concurrency gates before mutating state (contract §4.3 order).
        with self._lock:
            if self._job is not None and self._job.active:
                raise errors.video_detect_busy("正在检测展示视频，请稍候再试或先取消")
        if self._get_auto_label_status is not None:
            status = self._get_auto_label_status()
            if status is not None:
                raise errors.auto_label_busy("自动标注正在进行，请等它完成或先停止")
        if self._get_train_export_busy is not None and self._get_train_export_busy():
            raise errors.train_export_busy("正在训练或导出，请稍候再试")

        with self._lock:
            source = self._source
            if source is None or source.id != source_id:
                raise errors.video_detect_source_not_found("找不到这个测试视频，请重新上传")
            source_snapshot = replace(source)

        conf = self._auto_label.confidence if confidence is None else float(confidence)
        if model_path:
            path = find_model(model_path)
            model_source: Literal["default", "custom"] = "custom"
        else:
            path = self._auto_label.model_path
            if not path.is_file():
                raise errors.model_not_found(f"没有默认模型文件：{path.name}")
            if path.suffix.lower() != ".onnx":
                raise errors.model_invalid("默认模型要是 ONNX 格式，扩展名 .onnx")
            model_source = "default"

        job_id = str(uuid.uuid4())
        job_dir = JOBS_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / f"input{source_snapshot.path.suffix.lower()}"
        try:
            _hardlink_or_copy(source_snapshot.path, input_path)
        except OSError as exc:
            _rm_tree(job_dir)
            raise errors.storage_error(exc) from exc

        previous_result_dirs: list[Path] = []
        with self._lock:
            if self._job is not None and self._job.active:
                # Race: another start slipped in
                _rm_tree(job_dir)
                raise errors.video_detect_busy("正在检测展示视频，请稍候再试或先取消")
            if self._job is not None and self._job.result_path is not None:
                previous_result_dirs.append(self._job.result_path.parent)
            job = VideoDetectJob(
                id=job_id,
                status=VideoDetectStatus.STARTING,
                source_id=source_snapshot.id,
                source_name=source_snapshot.name,
                model_source=model_source,
                model_name=path.name,
                confidence=conf,
                input_path=input_path,
                result_name=_result_download_name(source_snapshot.name),
            )
            self._append_log(job, f"已受理：源 {source_snapshot.name}，模型 {path.name}，阈值 {conf:g}")
            self._job = job
            self._thread = threading.Thread(
                target=self._run,
                args=(job, path, input_path, job_dir),
                name="video-detect",
                daemon=True,
            )
            self._thread.start()

        for folder in previous_result_dirs:
            if folder != job_dir:
                _rm_tree(folder)
        return self.get_job()  # type: ignore[return-value]

    def cancel(self) -> VideoDetectJob | None:
        with self._lock:
            job = self._job
            if job is None or not job.active:
                return None if job is None else self._snapshot(job)
            job.cancelled = True
            if job.status is not VideoDetectStatus.CANCELLING:
                job.status = VideoDetectStatus.CANCELLING
                self._append_log(job, "正在取消…")
            return self._snapshot(job)

    def stop(self) -> None:
        """Lifespan shutdown: cooperative stop, then join."""
        self._stopping = True
        with self._lock:
            if self._job is not None and self._job.active:
                self._job.cancelled = True
                self._job.status = VideoDetectStatus.CANCELLING
            thread = self._thread
        if thread is not None:
            thread.join(20.0)

    # -- upload body ------------------------------------------------------------

    async def _store(self, body: AsyncIterator[bytes], part: Path) -> int:
        import asyncio

        size = 0
        buffer = bytearray()
        with part.open("wb") as file:

            def flush(data: bytes) -> None:
                file.write(data)

            async for chunk in body:
                size += len(chunk)
                if size > self._video.max_video_bytes:
                    raise errors.file_too_large(
                        f"视频超过 {self._video.max_video_bytes / 2**30:g} GB 的上限"
                    )
                buffer += chunk
                if len(buffer) >= _WRITE_SIZE:
                    data = bytes(buffer)
                    buffer.clear()
                    await asyncio.to_thread(flush, data)
            await asyncio.to_thread(flush, bytes(buffer))
        if size == 0:
            raise errors.empty_file("上传的文件是空的")
        return size

    # -- worker thread ----------------------------------------------------------

    def _run(self, job: VideoDetectJob, model_path: Path, input_path: Path, job_dir: Path) -> None:
        try:
            self._process(job, model_path, input_path, job_dir)
        except errors.AppError as exc:
            logger.warning("failed: %s", exc.detail)
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    job.status = VideoDetectStatus.FAILED
                    job.error = errors.client_detail(exc)
                    self._append_log(job, f"失败：{job.error}")
        except OSError as exc:
            logger.exception("failed")
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    job.status = VideoDetectStatus.FAILED
                    job.error = errors.storage_error(exc).detail
                    self._append_log(job, f"失败：{job.error}")
        except Exception:  # noqa: BLE001 — never leave job stuck active
            logger.exception("failed")
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    job.status = VideoDetectStatus.FAILED
                    job.error = "检测展示失败，请查看后端日志"
                    self._append_log(job, f"失败：{job.error}")
        finally:
            with self._lock:
                if job.status in ACTIVE_STATUSES:
                    # Hard guarantee: leave active set
                    if job.cancelled:
                        job.status = VideoDetectStatus.CANCELLED
                    else:
                        job.status = VideoDetectStatus.FAILED
                        if not job.error:
                            job.error = "任务异常结束"
            logger.info("end video-detect status=%s", job.status)

    def _process(self, job: VideoDetectJob, model_path: Path, input_path: Path, job_dir: Path) -> None:
        if self._should_stop(job):
            with self._lock:
                job.status = VideoDetectStatus.CANCELLED
                self._append_log(job, "已取消")
            return

        self._append_log_locked(job, f"加载模型 {model_path.name}…")
        detector = OnnxDetector(
            model_path,
            use_gpu=self._auto_label.use_gpu,
            device_id=self._auto_label.device_id,
        )
        classes = {class_id: class_id for class_id in detector.names}
        with self._lock:
            job.device = detector.device
            self._append_log(job, f"模型已加载：{detector.device}，{len(detector.names)} 类")
            if self._should_stop(job):
                job.status = VideoDetectStatus.CANCELLED
                self._append_log(job, "已取消")
                return
            job.status = VideoDetectStatus.RUNNING

        capture = cv2.VideoCapture(str(input_path), cv2.CAP_FFMPEG)
        if not capture.isOpened():
            raise errors.video_unreadable("无法打开这个视频：文件不完整，或编码格式不支持")
        try:
            reported = capture.get(cv2.CAP_PROP_FRAME_COUNT)
            total = int(reported) if reported and reported > 0 else None
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
            if not fps or fps > 1000 or fps <= 0:
                fps = 25.0
                self._append_log_locked(job, "源未报告可靠帧率，按 25 fps 封装")
            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            with self._lock:
                if total is not None:
                    job.total_frames = total
                    self._append_log(job, f"探测到约 {total} 帧")
                else:
                    self._append_log(job, "容器未报告总帧数，进度按已读帧计")

            # Phase 1: infer every frame; keep boxes only. Do not open the result writer yet.
            detected: list[list[Detection]] = []
            index = 0
            boxes_total = 0
            frame_size: tuple[int, int] | None = None
            while not self._should_stop(job):
                ok, frame = capture.read()
                if not ok or frame is None:
                    break
                if frame_size is None:
                    h, w = frame.shape[:2]
                    frame_size = (w, h)
                    if width <= 0 or height <= 0:
                        width, height = w, h
                    elif (w, h) != (width, height):
                        self._append_log_locked(
                            job, f"实际帧尺寸 {w}x{h}（容器报告 {width}x{height}）"
                        )
                detections = detector.detect(frame, job.confidence, classes)
                boxes_total += len(detections)
                detected.append(detections)
                index += 1
                with self._lock:
                    job.current_frame = index
                    if job.total_frames is not None and index > job.total_frames:
                        # Do not shrink; only raise if we read more than reported.
                        job.total_frames = index
                    job.boxes_total = boxes_total
                    if index == 1 or index % 30 == 0:
                        total_txt = str(job.total_frames) if job.total_frames is not None else "?"
                        self._append_log(job, f"进度 {index}/{total_txt}，累计框 {boxes_total}")

            if self._should_stop(job):
                with self._lock:
                    job.status = VideoDetectStatus.CANCELLED
                    job.result_ready = False
                    self._append_log(job, "已取消")
                return

            if index == 0 or frame_size is None:
                raise errors.video_unreadable("视频没有可读的画面帧")

            # Publish packaging state before opening or writing the result video.
            with self._lock:
                if job.total_frames is None:
                    job.total_frames = index
                job.current_frame = index
                job.boxes_total = boxes_total
                if job.total_frames == index:
                    self._append_log(job, "正在生成结果视频…")
                else:
                    self._append_log(
                        job,
                        f"正在生成结果视频…（已检测 {index} 帧，容器报告 {job.total_frames}）",
                    )

            mux_started = time.monotonic()
            result_path = job_dir / "result.mp4"

            # Re-open sequentially: seeking is inexact on many containers.
            capture.release()
            capture = cv2.VideoCapture(str(input_path), cv2.CAP_FFMPEG)
            if not capture.isOpened():
                raise errors.video_unreadable("无法重新打开源视频以封装结果")

            writer, media_type = _open_writer(result_path, fps, frame_size)
            try:
                for dets in detected:
                    if self._should_stop(job):
                        break
                    ok, frame = capture.read()
                    if not ok or frame is None:
                        raise errors.video_unreadable("封装结果时无法重读源视频画面")
                    draw_detections(frame, dets, detector.names)
                    writer.write(frame)
            finally:
                writer.release()

            if self._should_stop(job):
                with self._lock:
                    job.status = VideoDetectStatus.CANCELLED
                    job.result_ready = False
                    self._append_log(job, "已取消")
                result_path.unlink(missing_ok=True)
                return

            if not result_path.is_file() or result_path.stat().st_size <= 0:
                raise errors.internal_error("展示视频封装后文件缺失")

            # Encode duration counts; if it is shorter than one ~1000ms poll, yield the remainder
            # so GET can observe running + current_frame == total_frames. Cancel stays responsive.
            deadline = mux_started + self._mux_visible_seconds
            while time.monotonic() < deadline and not self._should_stop(job):
                time.sleep(min(0.05, deadline - time.monotonic()))

            if self._should_stop(job):
                with self._lock:
                    job.status = VideoDetectStatus.CANCELLED
                    job.result_ready = False
                    self._append_log(job, "已取消")
                result_path.unlink(missing_ok=True)
                return

            with self._lock:
                if job.total_frames is None:
                    job.total_frames = index
                job.current_frame = index
                job.boxes_total = boxes_total
                job.result_path = result_path
                job.result_media_type = media_type
                job.result_ready = True
                job.result_url = RESULT_URL
                job.download_url = DOWNLOAD_URL
                job.status = VideoDetectStatus.FINISHED
                self._append_log(
                    job,
                    f"完成：{index} 帧，累计框 {boxes_total}，封装 {media_type}",
                )
        finally:
            capture.release()

    def _should_stop(self, job: VideoDetectJob) -> bool:
        return job.cancelled or self._stopping

    def _append_log_locked(self, job: VideoDetectJob, line: str) -> None:
        with self._lock:
            self._append_log(job, line)

    def _append_log(self, job: VideoDetectJob, line: str) -> None:
        job.log_line_count += 1
        job.log_tail.append(line)
        overflow = len(job.log_tail) - LOG_BUFFER_LIMIT
        if overflow > 0:
            del job.log_tail[:overflow]
            job._log_buffer_start += overflow
            job.log_truncated = True

    def _snapshot(self, job: VideoDetectJob, *, since_line: int = 0) -> VideoDetectJob:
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
        result_ready = bool(
            job.status is VideoDetectStatus.FINISHED
            and job.result_path is not None
            and job.result_path.is_file()
        )
        return VideoDetectJob(
            id=job.id,
            status=job.status,
            current_frame=job.current_frame,
            total_frames=job.total_frames,
            boxes_total=job.boxes_total,
            error=job.error,
            source_id=job.source_id,
            source_name=job.source_name,
            model_source=job.model_source,
            model_name=job.model_name,
            confidence=job.confidence,
            device=job.device,
            result_ready=result_ready,
            result_name=job.result_name if result_ready else None,
            result_media_type=job.result_media_type if result_ready else None,
            result_url=RESULT_URL if result_ready else None,
            download_url=DOWNLOAD_URL if result_ready else None,
            log_tail=lines,
            log_line_count=job.log_line_count,
            log_truncated=truncated,
            result_path=job.result_path,
            input_path=job.input_path,
            cancelled=job.cancelled,
            _log_buffer_start=buffer_start,
        )


def build_engine(
    *,
    video: VideoSettings,
    auto_label: AutoLabelSettings,
    get_auto_label_status: AutoLabelStatusFn | None = None,
    get_train_export_busy: TrainExportBusyFn | None = None,
) -> VideoDetectEngine:
    return VideoDetectEngine(
        video=video,
        auto_label=auto_label,
        get_auto_label_status=get_auto_label_status,
        get_train_export_busy=get_train_export_busy,
    )
