"""The whack-a-mole engine: one device, one model, and the loop that sees and taps.

    connect()      adb → scrcpy (screen and touch) → the model; the loop starts: frames are detected and
                   followed, the page sees them, nothing is tapped yet
    start()        a session: the loop taps, and every mole of it is recorded
    stop()         the session ends after the tap under way; moles still up are recorded as uncertain
    estop()        emergency: the finger is lifted at once, the session ends and the device is let go
    disconnect()   everything stops

Threads: the loop (newest frame → detect → track → pick a mole → order a tap), the tapper (one tap at a
time, so a press never holds up detection), the preview (draws and encodes JPEG only while somebody
watches), the recorder (keeps the last seconds of the screen for 保留数据, see app.services.whack.clip) and
the store's writer. The tracker is only touched with the engine's lock held.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from app.clients import adb as adb_client
from app.clients.controller import Controller, ControllerError, Frame
from app.clients.detector import Detection
from app.clients.video_reader import encode_jpeg as encode_frame
from app.core import errors
from app.core.config.settings import AutoLabelSettings, WhackSettings
from app.core.enums import ClassRole, MoleOutcome, WhackState
from app.services.whack.calibrate import cluster_holes
from app.services.whack.clip import ClipBuffer, ClipFrame
from app.services.whack.config import DEFAULT_HOLES, ConfigFiles, Holes, WhackConfig
from app.services.whack.render import encode_jpeg, render
from app.services.whack.scheduler import Scheduler
from app.services.whack.store import SessionInfo, WhackStore
from app.services.whack.tracker import Click, Settled, SlotView, Tracker, regions_of

logger = logging.getLogger("whack")

CALIBRATION_SECONDS = (5.0, 120.0)


class Detector(Protocol):
    names: dict[int, str]
    device: str

    def detect(self, image: np.ndarray, confidence: float, classes: Mapping[int, int]) -> list[Detection]: ...


OpenDevice = Callable[[str | None], tuple[Controller, str]]
LoadDetector = Callable[[Path], Detector]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class PreviewBuffer:
    """The newest preview JPEG. Frames are drawn only while somebody watches (or just asked for one)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._jpeg: bytes | None = None
        self._seq = 0
        self._viewers = 0
        self._wanted_until = 0.0

    def publish(self, jpeg: bytes) -> None:
        with self._cond:
            self._jpeg = jpeg
            self._seq += 1
            self._cond.notify_all()

    def clear(self) -> None:
        with self._cond:
            self._jpeg = None
            self._cond.notify_all()

    def latest(self) -> tuple[int, bytes | None]:
        with self._cond:
            return self._seq, self._jpeg

    def wait(self, after: int, timeout: float) -> tuple[int, bytes | None]:
        with self._cond:
            self._cond.wait_for(lambda: self._seq > after, timeout)
            return self._seq, self._jpeg

    def attach(self) -> None:
        with self._cond:
            self._viewers += 1
            self._cond.notify_all()

    def detach(self) -> None:
        with self._cond:
            self._viewers = max(0, self._viewers - 1)

    def poke(self, seconds: float = 3.0) -> None:
        with self._cond:
            self._wanted_until = max(self._wanted_until, time.perf_counter() + seconds)
            self._cond.notify_all()

    def _wanted(self) -> bool:
        return self._viewers > 0 or time.perf_counter() < self._wanted_until

    def wanted(self) -> bool:
        with self._cond:
            return self._wanted()

    def wait_wanted(self, timeout: float) -> bool:
        with self._cond:
            return self._cond.wait_for(self._wanted, timeout)

    @property
    def viewers(self) -> int:
        with self._cond:
            return self._viewers


@dataclass(eq=False, slots=True)
class _Run:
    """One connection: its device, its model, its threads."""

    controller: Controller
    detector: Detector
    tracker: Tracker
    names: dict[int, str]
    device_label: str
    model_label: str
    classes: dict[int, int] = field(default_factory=dict)
    stop: threading.Event = field(default_factory=threading.Event)
    orders: queue.Queue[Click] = field(default_factory=lambda: queue.Queue(maxsize=1))
    threads: list[threading.Thread] = field(default_factory=list)
    tap_busy: bool = False
    frames: int = 0
    fps: float = 0.0
    detect_ms: float = 0.0
    frame_age_ms: float = 0.0
    taps: int = 0
    tap_errors: int = 0
    holes_match: bool = True


@dataclass(frozen=True, slots=True)
class _Latest:
    frame: Frame
    detections: list[Detection]
    view: list[SlotView]
    reward_showing: bool  # a boss's reward on the screen: no taps


@dataclass(slots=True)
class _Session:
    id: int
    t_start: float
    started_at: str
    ended_at: str | None = None
    t_end: float | None = None
    taps: int = 0
    killed: int = 0  # by us
    stolen: int = 0  # killed by somebody else
    escaped: int = 0  # timed out
    uncertain: int = 0


@dataclass(slots=True)
class _Calibration:
    seconds: float
    t_start: float
    started_at: str
    anchors: list[tuple[float, float]] = field(default_factory=list)
    frames: int = 0
    size: tuple[int, int] | None = None
    status: str = "running"  # running | computing | done | failed
    error: str | None = None
    holes: int | None = None


class WhackEngine:
    def __init__(self, *, settings: WhackSettings, auto_label: AutoLabelSettings,
                 get_auto_label_status: Callable[[], str | None] | None = None,
                 get_train_export_busy: Callable[[], bool] | None = None,
                 get_video_detect_busy: Callable[[], bool] | None = None,
                 jpeg_quality: int = 95) -> None:
        self._settings = settings
        self._auto_label = auto_label
        self._peers = (get_auto_label_status, get_train_export_busy, get_video_detect_busy)
        self._files = ConfigFiles(settings.data_dir)
        self.config: WhackConfig = self._files.load_config()
        self.holes: Holes = self._files.load_holes()
        self.store = WhackStore(settings.data_dir)
        self.preview = PreviewBuffer()
        # 保留数据: the last seconds of the screen, as JPEG of the quality the extracted frames have
        self.clip = ClipBuffer()
        self._jpeg_quality = jpeg_quality
        # Replaceable (tests, offline replays): how a device is opened and a model loaded
        self.open_device: OpenDevice = self._open_scrcpy
        self.load_detector: LoadDetector = self._load_onnx
        self._lock = threading.RLock()
        self._state = WhackState.IDLE
        self._error: str | None = None
        self._notice: str | None = None
        self._run: _Run | None = None
        self._latest: _Latest | None = None
        self._session: _Session | None = None
        self._ended: _Session | None = None  # the last session, still collecting late outcomes
        self._scheduler = Scheduler()
        self._abort = threading.Event()  # cuts a press short
        self._cancel_connect = threading.Event()
        self._recent: deque[dict[str, Any]] = deque(maxlen=30)
        self._taps_shown: deque[tuple[float, float, float]] = deque(maxlen=16)
        self._calibration: _Calibration | None = None
        self._names_cache: dict[int, str] | None = None

    # -- opening ------------------------------------------------------------------------------

    def _open_scrcpy(self, serial: str | None) -> tuple[Controller, str]:
        from app.clients.scrcpy_client import ScrcpyController, find_server_jar

        adb = adb_client.require_adb(self._settings.adb)
        device = adb_client.require_ready_device(adb, serial)
        jar = find_server_jar(self._settings.scrcpy_server)
        controller = ScrcpyController(serial=device.serial, adb=adb, server=jar, max_size=self._settings.max_size,
                                      video_bit_rate=self._settings.video_bit_rate, max_fps=self._settings.max_fps)
        controller.open()
        return controller, device.model or device.serial

    def _load_onnx(self, path: Path) -> Detector:
        from app.clients.detector import OnnxDetector

        return OnnxDetector(path, use_gpu=self._auto_label.use_gpu, device_id=self._auto_label.device_id)

    def _resolve_model(self, model_path: str | None) -> Path:
        if model_path:
            from app.services.train_export import require_allowed_existing

            path = require_allowed_existing(model_path, missing="找不到模型文件", kind="onnx")
        else:
            path = self._auto_label.model_path
            if not path.is_file():
                raise errors.model_not_found(f"没有默认模型文件 {path.name}：请把导出的 ONNX 放到 backend/config/model/，"
                                             "或在 config.yaml 的 AUTO_LABEL_CONFIG.model_path 指定")
        if path.suffix.lower() != ".onnx":
            raise errors.model_invalid("模型要是 ONNX 格式，扩展名 .onnx")
        return path

    def _refuse_if_peers_busy(self) -> None:
        auto_label, train_export, video_detect = self._peers
        if auto_label is not None and auto_label() is not None:
            raise errors.auto_label_busy("自动标注正在用显卡，请等它完成或先停止")
        if train_export is not None and train_export():
            raise errors.train_export_busy("正在训练或导出，请稍候再连接")
        if video_detect is not None and video_detect():
            raise errors.video_detect_busy("正在检测展示视频，请稍候再连接或先取消")

    def connect(self, *, serial: str | None = None, model_path: str | None = None) -> None:
        """Blocks until the screen streams and the model is loaded (a few seconds)."""
        with self._lock:
            if self._state is WhackState.CONNECTING:
                raise errors.whack_busy("正在连接设备，请稍候")
            if self._run is not None:
                raise errors.whack_busy("已经连接了设备；要换设备请先断开")
            self._refuse_if_peers_busy()
            self._state, self._error, self._notice = WhackState.CONNECTING, None, None
            self._cancel_connect.clear()
        try:
            path = self._resolve_model(model_path)
            detector = self.load_detector(path)
            controller, device_label = self.open_device(serial)
        except errors.AppError as exc:
            with self._lock:
                self._state, self._error = WhackState.ERROR, exc.detail
            raise
        except Exception as exc:
            logger.exception("connecting failed")
            with self._lock:
                self._state, self._error = WhackState.ERROR, "连接失败，请查看后端日志"
            raise errors.internal_error(f"whack connect failed: {exc!r}") from exc
        names = dict(detector.names)
        run = _Run(controller=controller, detector=detector, tracker=Tracker(self.config, self.holes, names),
                   names=names, device_label=device_label, model_label=path.name,
                   classes={class_id: class_id for class_id in names})
        with self._lock:
            if self._cancel_connect.is_set():  # emergency stop while connecting
                self._state, self._notice = WhackState.IDLE, "已急停：连接已取消"
                cancelled = True
            else:
                cancelled = False
                self._run, self._state, self._latest = run, WhackState.CONNECTED, None
                self._names_cache = names
                self._abort.clear()
                self._scheduler.reset()
                for target, name in ((self._loop, "whack-loop"), (self._tapper, "whack-tap"),
                                     (self._previewer, "whack-preview"), (self._recorder, "whack-clip")):
                    thread = threading.Thread(target=target, args=(run,), name=name, daemon=True)
                    run.threads.append(thread)
                    thread.start()
        if cancelled:
            controller.close()
            return
        logger.info("whack connected: %s, model %s on %s", device_label, path.name, detector.device)

    def disconnect(self) -> None:
        with self._lock:
            run = self._run
            if run is None:
                if self._state is WhackState.ERROR:
                    self._state, self._error = WhackState.IDLE, None
                return
        self._shutdown(run, error=None)

    def estop(self) -> None:
        """Lift the finger now, end the session, let go of the device."""
        self._abort.set()
        self._cancel_connect.set()
        with self._lock:
            run = self._run
            if run is not None:
                self._drop_order(run)
            self._end_session(time.perf_counter())
            if run is None:
                self._notice = "已急停"
        if run is not None:
            self._shutdown(run, error=None, notice="已急停：点击已停止，设备已断开")

    def close(self) -> None:
        """At shutdown of the backend."""
        self.disconnect()
        self.store.close()

    def _shutdown(self, run: _Run, *, error: str | None, notice: str | None = None) -> None:
        """Stop one connection; from any thread, also its own, any number of times."""
        with self._lock:
            if self._run is not run:
                return
            self._end_session(time.perf_counter())
            self._run, self._latest = None, None
            self._state = WhackState.ERROR if error else WhackState.IDLE
            self._error, self._notice = error, notice
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                calibration.status, calibration.error = "failed", "设备断开了，标定没有完成"
            run.stop.set()
            self._abort.set()
        if error:
            logger.warning("whack stopped: %s", error)
        run.controller.close()
        current = threading.current_thread()
        for thread in run.threads:
            if thread is not current:
                thread.join(5.0)
        with self._lock:
            for settled in run.tracker.flush(time.perf_counter()):
                self._record(settled)
        self.preview.clear()

    # -- sessions -----------------------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("已经在点击了")
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                raise errors.whack_busy("正在标定洞位，请等标定结束再开始")
            latest = self._latest
            if latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            width, height = latest.frame.width, latest.frame.height
            if not self.holes.points:
                raise errors.whack_holes_missing("还没有洞位，请先标定")
            if not self.holes.aspect_matches(width, height):
                raise errors.whack_holes_missing(
                    f"洞位是在 {self.holes.frame_width}×{self.holes.frame_height} 的画面上标定的，"
                    f"现在的画面是 {width}×{height}：请重新标定洞位")
            t = time.perf_counter()
            session_id = self.store.begin_session(SessionInfo(
                device=run.device_label, model=run.model_label, frame_width=width, frame_height=height,
                config=self.config.to_json(), holes=self.holes.to_json(),
            ), t)
            self._session, self._ended, self._notice = _Session(session_id, t, _now()), None, None
            self._abort.clear()
            self._scheduler.reset()
            run.tracker.begin_session(session_id)
        logger.info("whack session %d started", session_id)

    def stop(self) -> None:
        """The tap under way is finished, no other one follows."""
        with self._lock:
            if self._run is not None:
                self._drop_order(self._run)
            self._end_session(time.perf_counter())

    def _drop_order(self, run: _Run) -> None:
        try:
            click = run.orders.get_nowait()
        except queue.Empty:
            return
        click.ok, click.error = False, "停止时取消"
        run.tap_busy = False

    def _end_session(self, t: float) -> None:
        session = self._session
        if session is None:
            return
        self._session, self._ended = None, session
        session.t_end, session.ended_at = t, _now()
        if self._run is not None:
            for settled in self._run.tracker.end_session(t):
                self._record(settled)
        self.store.end_session(session.id, t)
        logger.info("whack session %d ended: %d taps, %d killed, %d stolen, %d escaped, %d uncertain",
                    session.id, session.taps, session.killed, session.stolen, session.escaped, session.uncertain)

    def _record(self, settled: Settled) -> None:
        mode = self.config.keyframes
        keep = mode == "all" or (mode == "uncertain" and settled.outcome is MoleOutcome.UNCERTAIN)
        mole_id = None
        try:
            mole_id = self.store.record(settled, keyframes=keep)
        except errors.AppError as exc:
            self.store.error = exc.detail
        for session in (self._session, self._ended):
            if session is not None and session.id == settled.session_id:
                if settled.outcome is MoleOutcome.KILLED and settled.effect_role is ClassRole.KILL_OTHER:
                    session.stolen += 1
                elif settled.outcome is MoleOutcome.KILLED:
                    session.killed += 1
                elif settled.outcome is MoleOutcome.ESCAPED:
                    session.escaped += 1
                else:
                    session.uncertain += 1
                break
        self._recent.appendleft({
            "id": mole_id, "session_id": settled.session_id, "slot": settled.slot,
            "class_name": settled.class_name, "outcome": settled.outcome.value, "reason": settled.reason,
            "clicks": len(settled.clicks), "effect_class": settled.effect_class,
            "effect_role": settled.effect_role.value if settled.effect_role else None, "at": _now(),
        })

    # -- the threads --------------------------------------------------------------------------

    def _loop(self, run: _Run) -> None:
        last_seq, counted, since = 0, 0, time.perf_counter()
        try:
            while not run.stop.is_set():
                frame = run.controller.grab(last_seq, timeout=0.25)
                if frame is None:
                    if not run.controller.alive and not run.stop.is_set():
                        self._shutdown(run, error=run.controller.error or "设备连接断开了")
                        return
                    continue
                last_seq = frame.seq
                config = self.config
                started = time.perf_counter()
                found = run.detector.detect(frame.image, min(config.confidence, config.effect_confidence), run.classes)
                done = time.perf_counter()
                self._step(run, frame, found, done)
                run.detect_ms = (done - started) * 1000 if run.frames <= 1 else run.detect_ms * 0.9 + (done - started) * 100
                run.frame_age_ms = (done - frame.t) * 1000
                counted += 1
                if done - since >= 1.0:
                    run.fps, counted, since = counted / (done - since), 0, done
        except errors.AppError as exc:
            self._shutdown(run, error=exc.detail)
        except Exception:
            logger.exception("whack loop failed")
            self._shutdown(run, error="打地鼠循环出错，请查看后端日志")

    def _step(self, run: _Run, frame: Frame, found: list[Detection], now: float) -> None:
        order: Click | None = None
        with self._lock:
            if self._run is not run:
                return
            run.frames += 1
            config = self.config
            run.holes_match = self.holes.aspect_matches(frame.width, frame.height)
            if run.holes_match:
                for settled in run.tracker.update(t=frame.t, width=frame.width, height=frame.height,
                                                  detections=found, image=frame.image):
                    self._record(settled)
            self._gather(run, frame, found, now)
            self._latest = _Latest(frame, found, run.tracker.view(now), run.tracker.reward_showing)
            session = self._session
            if (session is not None and run.holes_match and not run.tap_busy
                    and (now - frame.t) * 1000 <= config.stale_frame_ms):
                target = self._scheduler.pick(run.tracker.targets(), now, config)
                if target is not None:
                    x1, y1, x2, y2 = target.box
                    click = Click(slot=target.slot, x=(x1 + x2) / 2 * frame.width, y=(y1 + y2) / 2 * frame.height,
                                  width=frame.width, height=frame.height, frame_seq=frame.seq, t_frame=frame.t,
                                  t_sent=now)
                    if run.tracker.add_click(target.uid, click):
                        self._scheduler.record(target, now)
                        run.tap_busy = True
                        session.taps += 1
                        order = click
        if order is not None:
            run.orders.put(order)

    def _tapper(self, run: _Run) -> None:
        while not run.stop.is_set():
            try:
                click = run.orders.get(timeout=0.25)
            except queue.Empty:
                continue
            error = None
            try:
                timing = run.controller.tap(click.x, click.y, width=click.width, height=click.height,
                                            press_s=self.config.press_ms / 1000, abort=self._abort)
            except ControllerError as exc:
                timing, error = None, exc.detail
            with self._lock:
                if timing is not None:
                    click.t_down, click.t_up, click.ok = timing.t_down, timing.t_up, True
                    self._taps_shown.append((click.x / click.width, click.y / click.height, timing.t_down))
                    run.taps += 1
                else:
                    click.ok, click.error = False, error
                    run.tap_errors += 1
                run.tap_busy = False
            if error is not None:
                self._shutdown(run, error=f"点击失败：{error}")
                return

    def _previewer(self, run: _Run) -> None:
        drawn = -1
        while not run.stop.is_set():
            if not self.preview.wait_wanted(0.5):
                continue
            started = time.perf_counter()
            with self._lock:
                latest = self._latest if self._run is run else None
                holes, taps, fps = self.holes, list(self._taps_shown), self.config.preview_fps
                roles = {class_id: run.tracker.role(class_id) for class_id in run.names}
            if latest is not None and latest.frame.seq != drawn:
                drawn = latest.frame.seq
                try:
                    image = render(latest.frame.image, detections=latest.detections, names=run.names, roles=roles,
                                   holes=holes, slots=latest.view, taps=taps, now=time.perf_counter(),
                                   reward_showing=latest.reward_showing)
                    self.preview.publish(encode_jpeg(image))
                except Exception:  # noqa: BLE001 - a bad preview must not end the connection
                    logger.exception("whack preview failed")
            run.stop.wait(max(0.005, 1.0 / fps - (time.perf_counter() - started)))

    def _recorder(self, run: _Run) -> None:
        """保留数据: on ticks 1 / clip_fps seconds apart, the frame the loop worked on last goes into the clip
        buffer as JPEG; a frame already in it is not added again (the screen stood still, the loop stalled).
        The raw frame, not the preview: it is to be annotated. Encoding here keeps it off the loop."""
        kept, due = -1, time.perf_counter()
        while not run.stop.is_set():
            config = self.config
            period, now = 1.0 / config.clip_fps, time.perf_counter()
            if now < due:
                run.stop.wait(due - now)
                continue
            tick = due
            due = tick + period * (math.floor((now - tick) / period) + 1)  # ticks missed meanwhile stay missed
            with self._lock:
                latest = self._latest if self._run is run else None
            if latest is None or latest.frame.seq == kept:
                continue
            kept = latest.frame.seq
            frame = latest.frame
            try:
                jpeg = encode_frame(frame.image, self._jpeg_quality)
            except Exception:  # noqa: BLE001 - a frame that cannot be kept must not end the connection
                logger.exception("keeping a frame for 保留数据 failed")
                continue
            self.clip.add(ClipFrame(t=tick, width=frame.width, height=frame.height, jpeg=jpeg),
                          keep_seconds=config.clip_seconds)

    # -- holes and calibration -----------------------------------------------------------------

    def _gather(self, run: _Run, frame: Frame, found: list[Detection], now: float) -> None:
        calibration = self._calibration
        if calibration is None or calibration.status != "running":
            return
        calibration.frames += 1
        calibration.size = (frame.width, frame.height)
        calibration.anchors.extend(run.tracker.anchors(found))
        if now - calibration.t_start >= calibration.seconds:
            calibration.status = "computing"
            threading.Thread(target=self._finish_calibration, args=(calibration,), name="whack-calibrate",
                             daemon=True).start()

    def start_calibration(self, seconds: float) -> None:
        with self._lock:
            if self._run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能标定洞位，请先停止")
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                raise errors.whack_busy("已经在标定了")
            self._calibration = _Calibration(seconds=seconds, t_start=time.perf_counter(), started_at=_now())

    def _finish_calibration(self, calibration: _Calibration) -> None:
        with self._lock:
            anchors, size, radius = list(calibration.anchors), calibration.size, self.holes.radius
        try:
            if size is None:
                raise errors.whack_calibration_empty("标定期间没有收到画面")
            holes = cluster_holes(anchors, width=size[0], height=size[1], radius=radius)
            self.set_holes(holes)
        except errors.AppError as exc:
            with self._lock:
                calibration.status, calibration.error = "failed", exc.detail
            return
        except Exception:
            logger.exception("hole calibration failed")
            with self._lock:
                calibration.status, calibration.error = "failed", "标定出错，请查看后端日志"
            return
        with self._lock:
            calibration.status, calibration.holes = "done", len(holes.points)
        logger.info("calibrated %d holes from %d anchors", len(holes.points), len(anchors))

    def set_holes(self, holes: Holes) -> None:
        with self._lock:
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能改洞位，请先停止")
            self.holes = holes
            if self._run is not None:
                self._run.tracker.set_holes(holes)
            try:
                self._files.save_holes(holes)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    def reset_holes(self) -> None:
        self.set_holes(DEFAULT_HOLES)

    def set_config(self, config: WhackConfig) -> None:
        with self._lock:
            self.config = config
            if self._run is not None:
                self._run.tracker.configure(config)
            try:
                self._files.save_config(config)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    # -- what the page reads ------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._run is not None

    def frame_size(self) -> tuple[int, int] | None:
        with self._lock:
            latest = self._latest
            return (latest.frame.width, latest.frame.height) if latest else None

    def class_names(self) -> dict[int, str]:
        """The model's classes: the connected one's, else the default model's (read once)."""
        with self._lock:
            if self._run is not None:
                return dict(self._run.names)
            cached = self._names_cache
        if cached is not None:
            return dict(cached)
        from app.clients.detector import read_class_names

        try:
            names = dict(enumerate(read_class_names(self._auto_label.model_path)))
        except errors.AppError:
            return {}
        with self._lock:
            self._names_cache = names
        return dict(names)

    def devices(self) -> dict[str, Any]:
        from app.clients.scrcpy_client import find_server_jar

        server, server_error = None, None
        try:
            jar = find_server_jar(self._settings.scrcpy_server)
            server = {"version": jar.version, "source": jar.source}
        except errors.AppError as exc:
            server_error = exc.detail
        adb = adb_client.find_adb(self._settings.adb)
        with self._lock:
            current = self._run.controller.info().get("serial") if self._run is not None else None
        if adb is None:
            return {"adb": False, "adb_error": adb_client.NOT_FOUND_MESSAGE, "devices": [], "connected_serial": current,
                    "scrcpy_server": server, "scrcpy_error": server_error}
        return {
            "adb": True, "adb_error": None, "connected_serial": current,
            "devices": [{"serial": d.serial, "state": d.state, "transport": d.transport, "model": d.model,
                         "product": d.product} for d in adb_client.list_devices(adb)],
            "scrcpy_server": server, "scrcpy_error": server_error,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            run, latest, now = self._run, self._latest, time.perf_counter()
            names = run.names if run is not None else {}
            slots = []
            for view in latest.view if latest is not None else []:
                slots.append({
                    "slot": view.slot, "holes": list(view.holes), "state": view.state.value,
                    "class_name": names.get(view.class_id) if view.class_id is not None else None,
                    "clicks": view.clicks,
                    "confidence": round(view.seen.confidence, 3) if view.seen is not None else None,
                    "last_outcome": view.last_outcome.value if view.last_outcome else None,
                    "last_effect_role": view.last_effect_role.value if view.last_effect_role else None,
                    "last_class_name": names.get(view.last_class_id) if view.last_class_id is not None else None,
                    "last_clicks": view.last_clicks,
                })
            holes = self.holes
            calibration = self._calibration
            config = self.config
            clip = self.clip.stats()
            return {
                "state": self._state.value, "error": self._error, "notice": self._notice,
                "device": {**run.controller.info(), "label": run.device_label} if run is not None else None,
                "model": ({"name": run.model_label, "device": run.detector.device, "classes": len(run.names)}
                          if run is not None else None),
                "loop": ({
                    "fps": round(run.fps, 1), "detect_ms": round(run.detect_ms, 1),
                    "frame_age_ms": round(run.frame_age_ms, 1), "frames": run.frames, "taps": run.taps,
                    "tap_errors": run.tap_errors, "pending": run.tracker.pending,
                    "orphan_effects": run.tracker.orphan_effects,
                } if run is not None else None),
                "frame": {"width": latest.frame.width, "height": latest.frame.height} if latest is not None else None,
                "holes_match": run.holes_match if run is not None and latest is not None else None,
                "session": self._session_json(self._session, now),
                "last_session": self._session_json(self._ended, now),
                "slots": slots,
                "reward_showing": latest.reward_showing if latest is not None else False,
                "layout": {
                    "points": [{"x": point.x, "y": point.y} for point in holes.points],
                    "regions": [{"slot": region.slot, "holes": list(region.holes)} for region in regions_of(holes)],
                },
                "recent": list(self._recent),
                "calibration": ({
                    "status": calibration.status, "seconds": calibration.seconds,
                    "elapsed_s": round(min(now - calibration.t_start, calibration.seconds), 1),
                    "frames": calibration.frames, "samples": len(calibration.anchors),
                    "holes": calibration.holes, "error": calibration.error,
                } if calibration is not None else None),
                "clip": {
                    # Every frame stands for one tick: 100 frames of 0.1 s are 10 s, not 9.9
                    "frames": clip.frames, "seconds": round(clip.span + 1 / config.clip_fps, 1) if clip.frames else 0.0,
                    "bytes": clip.bytes, "keep_seconds": config.clip_seconds, "fps": config.clip_fps,
                },
                "store_error": self.store.error,
            }

    @staticmethod
    def _session_json(session: _Session | None, now: float) -> dict[str, Any] | None:
        if session is None:
            return None
        end = session.t_end if session.t_end is not None else now
        return {
            "id": session.id, "started_at": session.started_at, "ended_at": session.ended_at,
            "elapsed_s": round(end - session.t_start, 1), "taps": session.taps, "killed": session.killed,
            "stolen": session.stolen, "escaped": session.escaped, "uncertain": session.uncertain,
        }


def build_engine(*, settings: WhackSettings, auto_label: AutoLabelSettings,
                 get_auto_label_status: Callable[[], str | None] | None = None,
                 get_train_export_busy: Callable[[], bool] | None = None,
                 get_video_detect_busy: Callable[[], bool] | None = None,
                 jpeg_quality: int = 95) -> WhackEngine:
    return WhackEngine(settings=settings, auto_label=auto_label, get_auto_label_status=get_auto_label_status,
                       get_train_export_busy=get_train_export_busy, get_video_detect_busy=get_video_detect_busy,
                       jpeg_quality=jpeg_quality)
