"""The whack-a-mole engine: one device, one model, and the loop that sees and taps.

    connect()      adb → scrcpy (screen and touch) → the model; the loop starts: frames are detected and
                   followed, the page sees them, nothing is tapped yet
    start()        a session: the loop taps, and every mole of it is recorded
    stop()         the session ends after the tap under way; moles still up are recorded as uncertain
    estop()        emergency: the finger is lifted at once, the session ends and the device is let go
    disconnect()   everything stops

    run_flow()     a flow (app.services.whack.flows) now, by hand; during a session flows also come by
                   their triggers. No mole is tapped while one runs; cancel_flow() stops it
    operate()      one tap, swipe or back key by hand, outside sessions (recording a flow on the page)

    set_stake()    the game's stake (倍率: what a tap costs) set now, by hand, outside sessions. During a
                   session 自动倍率 sets it (app.services.whack.hud): every frame the stake, the balance and
                   who else is at the table are read off the game's own controls; alone with a boss up the
                   loop plays at the boss stake and taps bosses only, otherwise at the low one; while the
                   stake cannot be read nothing is tapped; stop() puts the low stake back

    purge_records(), restore_records(), discard_records()
                   数据管理 (app.services.whack.cleanup): records out of the database into the trash, back
                   again, or gone for good. The first two only between sessions, and no session starts
                   while one of them runs

Threads: the loop (newest frame → detect → track → pick a mole, or a flow or a change of stake that is due →
order it), the tapper (one tap, one flow or one change of stake at a time, so a press never holds up
detection), the preview (draws and encodes JPEG only while somebody watches), the recorder (keeps the last seconds of the screen for 保留数据, see
app.services.whack.clip) and the store's writer. The tracker is only touched with the engine's lock held.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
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
from app.services.whack.cleanup import Cleanup, Selection
from app.services.whack.clip import ClipBuffer, ClipFrame
from app.services.whack.config import DEFAULT_HOLES, ConfigFiles, Holes, WhackConfig
from app.services.whack.flows import SURE_S, Flow, FlowStep, FlowWatcher, Sighting
from app.services.whack.hud import (
    BOSSES,
    IDLE,
    MISFIT,
    NOTHING,
    OFF,
    STAKES,
    Digits,
    Hud,
    HudState,
    Point,
    Reading,
    Rect,
    middle,
    tappable,
    wanted,
)
from app.services.whack.lowconf import HardFrame, HardFrameKeeper, UnsurePicker
from app.services.whack.render import encode_jpeg, render
from app.services.whack.scheduler import Scheduler
from app.services.whack.store import SessionInfo, WhackStore
from app.services.whack.tracker import EFFECT_ROLES, TARGET_ROLES, Click, Settled, SlotView, Tracker, regions_of

logger = logging.getLogger("whack")

CALIBRATION_SECONDS = (5.0, 120.0)
_MISFIT_REST_S = 30.0  # a flow due on a frame of another aspect is not tried again for this long
_WAIT_POLL_S = 0.03  # wait_for looks at the newest frame this often
_STAKE_SETTLE_S = 0.5  # the stake that stood there before a tap on a control is not believed again this soon
_STAKE_STABLE_S = 0.5  # another stake is set once it has been the one to play at for this long
_STAKE_CHANGE_S = 8.0  # a change of stake takes at most this long …
_STAKE_RESTORE_S = 20.0  # … the one back to the low stake when tapping ends longer: a reward may cover the controls
# How long after a change that failed the next one is tried: after the first, the second … in a row
_STAKE_RETRY_S = (5.0, 20.0, 60.0, 300.0)
_STAKE_MISSES = 3  # taps on an arrow in a row that changed nothing: it does not work
_STAKE_TAPS = 12  # taps on the controls for one change, at most (five lead from the lowest stake to the highest)
_PANEL_LOOK_S = 0.6  # this long to see whether the panel is open
_PANEL_MOVE_S = 1.5  # the panel opens, or closes, within this long after the tap, or it does not
_PANEL_FRAMES = 2  # frames in a row that show the panel open (or closed) before it counts as that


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


class _FlowFailed(Exception):
    """A flow cannot go on; the message is for people."""


@dataclass(eq=False, slots=True)
class _FlowJob:
    """A flow ordered to run, by its trigger (auto) or by hand (manual)."""

    flow: Flow
    trigger: str  # auto | manual
    started_at: str
    cancel: threading.Event = field(default_factory=threading.Event)
    why: str | None = None  # why it was cancelled
    t_start: float | None = None  # None: still waiting for the tap under way
    step: int = 0  # the step under way, from 0
    steps_done: int = 0


class _StakeFailed(Exception):
    """A change of the stake cannot go on; the message is for people."""


@dataclass(eq=False, slots=True)
class _StakeJob:
    """A change of the stake ordered: by the loop (auto), by hand (manual), or back to the low stake when
    tapping ends (restore)."""

    target: int
    origin: str  # auto | manual | restore
    method: str  # arrows | panel
    started_at: str
    cancel: threading.Event = field(default_factory=threading.Event)
    why: str | None = None  # why it was cancelled
    t_start: float | None = None  # None: still waiting for the tap under way
    before: int | None = None  # the stake it found
    taps: int = 0  # on the controls
    fell_back: bool = False  # the panel did not do it: by the arrows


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
    # A tap ordered by the loop (one at a time: tap_busy), a flow (one at a time: flow) and a change of
    # stake (one at a time: stake_job)
    orders: queue.Queue[Click | _FlowJob | _StakeJob] = field(default_factory=lambda: queue.Queue(maxsize=4))
    threads: list[threading.Thread] = field(default_factory=list)
    tap_busy: bool = False
    flow: _FlowJob | None = None  # ordered or running; no mole is tapped meanwhile
    # The game's controls (app.services.whack.hud)
    hud: HudState = field(default_factory=HudState)
    hud_fits: bool = False  # the newest frame was read: the controls can be where the layout says
    hud_broken: bool = False  # reading failed (and was logged): not tried again on this connection
    panel_wanted: bool = False  # a change by the panel is under way: the loop looks at the panel too
    panel_open: bool | None = None  # what the newest frames show of it; None: not looked at
    panel_frames: int = 0  # … for how many frames in a row
    stake_job: _StakeJob | None = None  # ordered or running; no mole is tapped meanwhile
    stake_want: int | None = None  # the stake to play at now; None: 自动倍率 leaves it alone
    stake_why: str = OFF
    stake_want_since: float = -math.inf  # since when it is that one
    stake_may: str | None = None  # what may be tapped at the stake the game shows (hud.tappable); None: anything
    stake_error: str | None = None  # why the last change failed; gone once one worked
    stake_failures: int = 0  # changes that failed in a row
    stake_retry_at: float = -math.inf
    stake_changes: int = 0  # changes done on this connection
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
    reward_showing: bool  # a reward (a boss's, or a bonus such as the key) on the screen: no taps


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
        self.flows: list[Flow] = self._files.load_flows()
        self.store = WhackStore(settings.data_dir)
        self.cleanup = Cleanup(self.store)
        self.preview = PreviewBuffer()
        # 保留数据: the last seconds of the screen, as JPEG of the quality the extracted frames have
        self.clip = ClipBuffer()
        self._jpeg_quality = jpeg_quality
        # 低置信度截图: which frames of a session to keep (the loop's thread picks them, under the lock), and the
        # thread that writes them (through hard.sink: the application points it at the save directory)
        self.unsure = UnsurePicker()
        self.hard = HardFrameKeeper()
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
        self._watcher = FlowWatcher()
        self._flow_log: deque[dict[str, Any]] = deque(maxlen=20)
        # 自动倍率: where the game's controls are (hud.json in the data directory, read at start; else the
        # 1280 × 800 table) and what reads them (None: its digits could not be loaded, nothing is read)
        self.hud: Hud = self._files.load_hud()
        self._digits: Digits | None = None
        try:
            self._digits = Digits.load()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.error("the digits for reading the game's controls could not be loaded: %s", exc)
        self._stake_log: deque[dict[str, Any]] = deque(maxlen=20)
        # 数据管理 at work: "records" (taken out or brought back: no session may start) or "trash"
        self._tidying: str | None = None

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
                self._watcher = FlowWatcher()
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
                if run.flow is not None:
                    self._cancel_job(run.flow, "急停")
                if run.stake_job is not None:
                    self._cancel_job(run.stake_job, "急停")
                self._drop_order(run)
            self._end_session(time.perf_counter())
            if run is None:
                self._notice = "已急停"
        if run is not None:
            self._shutdown(run, error=None, notice="已急停：点击已停止，设备已断开")

    def close(self) -> None:
        """At shutdown of the backend."""
        self.disconnect()
        self.hard.close()
        self.store.close()

    def _shutdown(self, run: _Run, *, error: str | None, notice: str | None = None) -> None:
        """Stop one connection; from any thread, also its own, any number of times."""
        with self._lock:
            if self._run is not run:
                return
            self._end_session(time.perf_counter())
            self._run, self._latest = None, None
            self._state = WhackState.ERROR if error else WhackState.IDLE
            # 自动倍率 could not put the low stake back: the game is left at the one it played at
            left, low = (run.hud.stake if run.hud_fits else None), self.config.stake_low
            if self.config.stake_auto and left is not None and left > low:
                hint = f"断开时游戏里的倍率是 {left:,}，没有调回 {low:,}"
                notice = f"{notice}；{hint}" if notice else hint
            self._error, self._notice = error, notice
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                calibration.status, calibration.error = "failed", "设备断开了，标定没有完成"
            if run.flow is not None:
                self._cancel_job(run.flow, "设备断开了")
            if run.stake_job is not None:
                self._cancel_job(run.stake_job, "设备断开了")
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
            if self._tidying == "records":
                raise errors.whack_busy("正在整理记录（清理或恢复），请等它做完再开始")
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
            self._watcher.reset()  # a trigger's condition counts from now
            run.tracker.begin_session(session_id)
            if run.stake_job is not None:  # by hand, or back to the low stake: the session sees to it now
                self._cancel_job(run.stake_job, "开始点击时取消了")
            run.stake_want, run.stake_want_since, run.stake_may = None, -math.inf, None
            run.stake_error, run.stake_failures, run.stake_retry_at = None, 0, -math.inf
            if self.config.stake_auto:
                if self._digits is None or run.hud_broken:
                    self._notice = "自动倍率没有生效：读倍率用的数字模板没有加载，倍率保持游戏里现在的"
                elif not self.hud.aspect_matches(width, height):
                    self._notice = f"自动倍率没有生效：{self._hud_misfit(width, height)}，倍率保持游戏里现在的"
        logger.info("whack session %d started", session_id)

    def stop(self) -> None:
        """The tap under way is finished, no other one follows; a flow running is stopped too, and so is a
        change of stake. With 自动倍率 the game is then put back to the low stake."""
        with self._lock:
            run, tapping = self._run, self._session is not None
            if run is not None:
                if run.flow is not None:
                    self._cancel_job(run.flow, "停止点击时取消了")
                if run.stake_job is not None:
                    self._cancel_job(run.stake_job, "停止点击时取消了")
                self._drop_order(run)
            self._end_session(time.perf_counter())
            if run is not None and tapping and self.config.stake_auto:
                self._restore_stake(run, self.config.stake_low)

    def _drop_order(self, run: _Run) -> None:
        """Orders not taken up yet are dropped: a tap is not sent, a flow does not start, a stake stays."""
        while True:
            try:
                order = run.orders.get_nowait()
            except queue.Empty:
                return
            if isinstance(order, _FlowJob):
                self._cancel_job(order, "停止时取消了")
                self._flow_over(run, order, "cancelled", order.why)
            elif isinstance(order, _StakeJob):
                self._cancel_job(order, "停止时取消了")
                self._stake_over(run, order, "cancelled", order.why)
            else:
                order.ok, order.error = False, "停止时取消"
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
                # What the tracker follows starts at `floor`. While tapping, 低置信度截图 asks for less sure boxes
                # as well; they leave the others as they are (no box suppresses a surer one), and only
                # _look_for_unsure gets them
                floor = min(config.confidence, config.effect_confidence)
                low = min(floor, config.lowconf_min) if config.lowconf and self._session is not None else floor
                started = time.perf_counter()
                found = run.detector.detect(frame.image, low, run.classes)
                detected = time.perf_counter()
                reading = self._read_hud(run, frame)
                done = time.perf_counter()
                self._step(run, frame, [item for item in found if item.confidence >= floor] if low < floor else found,
                           done, reading)
                if config.lowconf:
                    self._look_for_unsure(run, frame, found, config)
                took = detected - started
                run.detect_ms = took * 1000 if run.frames <= 1 else run.detect_ms * 0.9 + took * 100
                run.frame_age_ms = (done - frame.t) * 1000
                counted += 1
                if done - since >= 1.0:
                    run.fps, counted, since = counted / (done - since), 0, done
        except errors.AppError as exc:
            self._shutdown(run, error=exc.detail)
        except Exception:
            logger.exception("whack loop failed")
            self._shutdown(run, error="打地鼠循环出错，请查看后端日志")

    def _read_hud(self, run: _Run, frame: Frame) -> Reading | None:
        """What the game's controls show in the frame (the loop's thread, without the lock). None: they are
        not read, because the frame is not of the shape the layout was measured on, or reading does not work."""
        digits, hud = self._digits, self.hud
        if digits is None or run.hud_broken or not hud.aspect_matches(frame.width, frame.height):
            return None
        try:
            return digits.read(frame.image, hud, panel=run.panel_wanted)
        except Exception:  # noqa: BLE001 - what the controls show is not worth the connection
            logger.exception("reading the game's controls failed: not read again on this connection")
            run.hud_broken = True
            return None

    @staticmethod
    def _see_controls(run: _Run, t: float, reading: Reading | None) -> None:
        """With the lock held: what a frame showed of the game's controls, added to what is known of them."""
        if reading is None:
            if run.hud_fits:
                run.hud.reset()
            run.hud_fits, run.panel_open, run.panel_frames = False, None, 0
            return
        run.hud.update(t, reading)
        run.hud_fits = True
        if reading.panel is None:
            run.panel_open, run.panel_frames = None, 0
        elif reading.panel == run.panel_open:
            run.panel_frames += 1
        else:
            run.panel_open, run.panel_frames = reading.panel, 1

    def _step(self, run: _Run, frame: Frame, found: list[Detection], now: float,
              reading: Reading | None = None) -> None:
        order: Click | _FlowJob | _StakeJob | None = None
        with self._lock:
            if self._run is not run:
                return
            found = run.tracker.dedupe(found)  # a boss read twice is one, for the preview and the flows as well
            run.frames += 1
            config = self.config
            run.holes_match = self.holes.aspect_matches(frame.width, frame.height)
            self._see_controls(run, frame.t, reading)
            job = run.flow
            away = job is not None and job.t_start is not None and job.flow.leaves_board  # off the board
            if run.holes_match and not away:
                for settled in run.tracker.update(t=frame.t, width=frame.width, height=frame.height,
                                                  detections=found, image=frame.image):
                    self._record(settled)
            self._gather(run, frame, found, now)
            self._latest = _Latest(frame, found, run.tracker.view(now), run.tracker.reward_showing)
            session = self._session
            # 自动倍率: the stake to play at, the one the game shows, and what may be tapped at that one
            want, why = self._stake_wanted(run, frame.t, config)
            if want != run.stake_want or not run.hud.seen:
                # Only time with the controls in sight counts: behind a reward nobody knows who is at the
                # table, and that the low stake was "wanted" all the while is no reason to set it
                run.stake_want_since = frame.t
            have = run.hud.stake_at(frame.t) if run.hud_fits else None
            run.stake_want, run.stake_why = want, why
            run.stake_may = None if want is None else tappable(have, want, config.stake_low)
            due = self._due_flow(run, frame, found) if session is not None and job is None else None
            if due is not None:
                if not run.tap_busy and run.stake_job is None:  # else what is under way first, and no other tap
                    order = run.flow = _FlowJob(due, "auto", _now())
                    logger.info("flow %r is due", due.name)
            elif (session is not None and job is None and run.stake_job is None and run.holes_match
                    and not run.tap_busy and (now - frame.t) * 1000 <= config.stale_frame_ms):
                if want is not None and self._stake_due(run, frame.t, now, want, have):
                    order = run.stake_job = _StakeJob(want, "auto", config.stake_method, _now())
                    logger.info("stake %s → %s (%s)", have, want, why)
                else:
                    targets = run.tracker.targets()
                    if run.stake_may == NOTHING:
                        targets = []
                    elif run.stake_may == BOSSES:  # a boss stands in a boss place: the slots below 0
                        targets = [target for target in targets if target.slot < 0]
                    target = self._scheduler.pick(targets, now, config)
                    if target is not None:
                        x1, y1, x2, y2 = target.box
                        click = Click(slot=target.slot, x=(x1 + x2) / 2 * frame.width,
                                      y=(y1 + y2) / 2 * frame.height, width=frame.width, height=frame.height,
                                      frame_seq=frame.seq, t_frame=frame.t, t_sent=now, stake=have,
                                      balance=run.hud.balance_at(frame.t) if run.hud_fits else None)
                        if run.tracker.add_click(target.uid, click):
                            self._scheduler.record(target, now)
                            run.tap_busy = True
                            session.taps += 1
                            order = click
        if order is not None:
            run.orders.put(order)

    def _look_for_unsure(self, run: _Run, frame: Frame, found: list[Detection], config: WhackConfig) -> None:
        """低置信度截图: a frame of the session the model was unsure of something in goes to be kept. Only frames
        of the board as the tracker sees it: not while the holes do not fit the screen, nor while a flow has
        left the board."""
        with self._lock:
            session, job = self._session, run.flow
            if (session is None or self._run is not run or not run.holes_match
                    or (job is not None and job.t_start is not None and job.flow.leaves_board)):
                return
            unsure = self.unsure.pick(session.id, frame.t, found, config)
            if not unsure:
                return
            hard = HardFrame(session_id=session.id, session_t0=session.t_start, t=frame.t, width=frame.width,
                             height=frame.height, image=frame.image, found=tuple(found), unsure=tuple(unsure),
                             names=run.names)
        self.hard.offer(hard)

    def _tapper(self, run: _Run) -> None:
        while not run.stop.is_set():
            try:
                order = run.orders.get(timeout=0.25)
            except queue.Empty:
                continue
            if isinstance(order, _FlowJob):
                if not self._play(run, order):
                    return
                continue
            if isinstance(order, _StakeJob):
                if not self._set_stake(run, order):
                    return
                continue
            click = order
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

    # -- flows --------------------------------------------------------------------------------

    def _due_flow(self, run: _Run, frame: Frame, found: list[Detection]) -> Flow | None:
        """The flow whose trigger has held long enough, if it fits this frame (else it rests a while)."""
        if not any(flow.automatic for flow in self.flows):
            return None
        sightings = [Sighting(run.names.get(d.class_id, str(d.class_id)), float(d.confidence),
                              run.tracker.role(d.class_id) in TARGET_ROLES) for d in found]
        due = self._watcher.due(self.flows, frame.t, sightings)
        if due is None or due.aspect_matches(frame.width, frame.height):
            return due
        self._watcher.rest(due.id, frame.t + max(due.cooldown_ms / 1000, _MISFIT_REST_S))
        self._log_flow(due, "auto", "failed", self._misfit(due, frame.width, frame.height), _now(), 0.0, 0)
        return None

    @staticmethod
    def _misfit(flow: Flow, width: int, height: int) -> str:
        return (f"流程是在 {flow.frame_width}×{flow.frame_height} 的画面上设置的，现在的画面是 {width}×{height}，"
                "比例不同：请在现在的画面上重新选点")

    @staticmethod
    def _cancel_job(job: _FlowJob | _StakeJob, why: str) -> None:
        if not job.cancel.is_set():
            job.why = why
            job.cancel.set()

    def _log_flow(self, flow: Flow, trigger: str, status: str, error: str | None, started_at: str,
                  elapsed_s: float, steps_done: int) -> None:
        self._flow_log.appendleft({
            "flow_id": flow.id, "name": flow.name, "trigger": trigger, "status": status, "error": error,
            "started_at": started_at, "elapsed_s": round(elapsed_s, 1), "steps_done": steps_done,
            "steps": len(flow.steps),
        })
        log = logger.info if status == "done" else logger.warning
        log("flow %r (%s) %s after %d of %d steps%s", flow.name, trigger, status, steps_done, len(flow.steps),
            f": {error}" if error else "")

    def _flow_over(self, run: _Run, job: _FlowJob, status: str, error: str | None) -> None:
        """With the lock held. Every trigger starts over (the screen is another one), the flow rests."""
        t = time.perf_counter()
        if run.flow is job:
            run.flow = None
        if job.t_start is not None:
            # It did things on the screen. On another board somebody else may sit at the table; on this one
            # a tap of it may have landed on the stake's controls
            if job.flow.leaves_board:
                run.hud.reset()
            else:
                run.hud.forget()
        self._watcher.reset()
        self._watcher.rest(job.flow.id, t + job.flow.cooldown_ms / 1000)
        self._log_flow(job.flow, job.trigger, status, error, job.started_at,
                       t - job.t_start if job.t_start is not None else 0.0, job.steps_done)

    def _play(self, run: _Run, job: _FlowJob) -> bool:
        """A flow's steps one after the other, in the tap thread. False: the device failed (the connection
        is shut down)."""
        flow = job.flow
        with self._lock:
            latest = self._latest if self._run is run else None
            problem = None
            if job.cancel.is_set():
                problem = "cancelled"
            elif latest is None:
                problem = "还没有收到设备画面"
            elif not flow.aspect_matches(latest.frame.width, latest.frame.height):
                problem = self._misfit(flow, latest.frame.width, latest.frame.height)
            if problem is not None:
                if problem == "cancelled":
                    self._flow_over(run, job, "cancelled", job.why)
                else:
                    self._flow_over(run, job, "failed", problem)
                return True
            t = time.perf_counter()
            job.t_start = t
            if flow.leaves_board:  # the animals on the board are not seen again
                for settled in run.tracker.leave(t):
                    self._record(settled)
            else:
                run.tracker.hold(t)
        status, error, device_error = "done", None, None
        try:
            for index, step in enumerate(flow.steps):
                with self._lock:
                    job.step = index
                self._do(run, job, step, index)
                if job.cancel.is_set():
                    break
                with self._lock:
                    job.steps_done = index + 1
        except _FlowFailed as exc:
            status, error = "failed", str(exc)
        except ControllerError as exc:
            status, error, device_error = "failed", exc.detail, exc.detail
        if status == "done" and job.cancel.is_set():
            status, error = "cancelled", job.why
        with self._lock:
            if not flow.leaves_board:
                run.tracker.release(time.perf_counter())
            self._flow_over(run, job, status, error)
        if device_error is not None:
            self._shutdown(run, error=f"流程「{flow.name}」操作设备失败：{device_error}")
            return False
        return True

    def _screen(self, run: _Run) -> tuple[int, int]:
        """The size of the newest frame: touches are sent for it (the device drops those for another size)."""
        with self._lock:
            latest = self._latest if self._run is run else None
        if latest is None:
            raise _FlowFailed("没有设备画面了")
        return latest.frame.width, latest.frame.height

    def _do(self, run: _Run, job: _FlowJob, step: FlowStep, index: int) -> None:
        if step.kind == "wait":
            job.cancel.wait(step.ms / 1000)
        elif step.kind == "wait_for":
            self._wait_for(run, job, step, index)
        elif step.kind == "back":
            run.controller.back()
        else:
            self._touch(run, step, job.cancel)

    def _touch(self, run: _Run, step: FlowStep, abort: threading.Event) -> None:
        """A tap or a swipe of a flow, or done by hand."""
        width, height = self._screen(run)
        if step.kind == "tap":
            press = step.ms / 1000 if step.ms > 0 else self.config.press_ms / 1000
            timing = run.controller.tap(step.x * width, step.y * height, width=width, height=height, press_s=press,
                                        abort=abort)
            shown = [(step.x, step.y)]
        else:
            timing = run.controller.swipe(step.x * width, step.y * height, step.x2 * width, step.y2 * height,
                                          width=width, height=height, duration_s=step.ms / 1000, abort=abort)
            shown = [(step.x, step.y), (step.x2, step.y2)]
        with self._lock:
            for x, y in shown:
                self._taps_shown.append((x, y, timing.t_down))

    def _wait_for(self, run: _Run, job: _FlowJob, step: FlowStep, index: int) -> None:
        """Until one of the step's classes shows (gone: none does) for SURE_S, at most step.ms."""
        deadline = time.perf_counter() + step.ms / 1000
        since: float | None = None
        seq = -1
        while not job.cancel.is_set():
            with self._lock:
                latest = self._latest if self._run is run else None
                if latest is not None and latest.frame.seq != seq:
                    seq = latest.frame.seq
                    config = self.config
                    seen = any(
                        run.names.get(d.class_id) in step.classes and d.confidence >= (
                            config.effect_confidence if run.tracker.role(d.class_id) in EFFECT_ROLES
                            else config.confidence)
                        for d in latest.detections)
                    if seen != step.gone:
                        since = latest.frame.t if since is None else since
                        if latest.frame.t - since >= SURE_S:
                            return
                    else:
                        since = None
            if time.perf_counter() >= deadline:
                if step.on_timeout == "stop":
                    names = "、".join(step.classes)
                    raise _FlowFailed(f"第 {index + 1} 步等了 {step.ms / 1000:g} 秒，{names}还没有"
                                      f"{'消失' if step.gone else '出现'}")
                return
            job.cancel.wait(_WAIT_POLL_S)

    def run_flow(self, flow_id: str) -> None:
        """A flow now, by hand; it starts after the tap under way."""
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            flow = next((entry for entry in self.flows if entry.id == flow_id), None)
            if flow is None:
                raise errors.whack_flow_not_found("没有这个流程，可能已经删掉了")
            if run.flow is not None:
                raise errors.whack_busy(f"流程「{run.flow.flow.name}」正在执行，请等它结束或先停止它")
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                raise errors.whack_busy("正在标定洞位，请等标定结束")
            latest = self._latest
            if latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            if not flow.aspect_matches(latest.frame.width, latest.frame.height):
                raise errors.whack_flow_misfit(self._misfit(flow, latest.frame.width, latest.frame.height))
            job = run.flow = _FlowJob(flow, "manual", _now())
            run.orders.put_nowait(job)  # room for it: at most one tap waits
        logger.info("flow %r ordered by hand", flow.name)

    def cancel_flow(self) -> None:
        """Stop the flow that runs (a press under way is cut short); nothing when none does."""
        with self._lock:
            run = self._run
            if run is not None and run.flow is not None:
                self._cancel_job(run.flow, "手动停止")

    def set_flows(self, flows: Sequence[Flow]) -> None:
        """A flow running goes on as it was."""
        with self._lock:
            self.flows = list(flows)
            try:
                self._files.save_flows(self.flows)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    def operate(self, step: FlowStep) -> None:
        """One tap, swipe or back key now, by hand: to record a flow on the page. Not while tapping or while a
        flow runs, it would get in their way."""
        if step.kind not in ("tap", "swipe", "back"):
            raise errors.validation_error("只能手动点击、滑动或按返回键")
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能手动操作，请先停止")
            if run.flow is not None:
                raise errors.whack_busy(f"流程「{run.flow.flow.name}」正在执行，请等它结束")
            if run.stake_job is not None:
                raise errors.whack_busy("正在切换倍率，请等它结束")
            if self._latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            run.hud.forget()  # the tap may land on the stake's controls: it is read again
        try:
            if step.kind == "back":
                run.controller.back()
            else:
                self._touch(run, step, self._abort)
        except _FlowFailed as exc:
            raise errors.whack_not_connected(str(exc)) from exc
        except ControllerError as exc:
            self._shutdown(run, error=f"手动操作失败：{exc.detail}")
            raise errors.whack_not_connected(f"手动操作失败：{exc.detail}") from exc
        finally:
            with self._lock:
                run.hud.forget()  # … and what was read while the finger was down does not count

    # -- 自动倍率 (app.services.whack.hud) ------------------------------------------------------

    def _hud_misfit(self, width: int, height: int) -> str:
        return (f"倍率控件的位置是在 {self.hud.frame_width}×{self.hud.frame_height} 的画面上量的，"
                f"现在的画面是 {width}×{height}，比例不同，读不了倍率")

    def _stake_wanted(self, run: _Run, t: float, config: WhackConfig) -> tuple[int | None, str]:
        """With the lock held: the stake 自动倍率 plays at now, and why. None: it leaves the stake alone, and
        what is tapped does not depend on it."""
        if not config.stake_auto:
            return None, OFF
        if self._session is None:
            return None, IDLE
        if not run.hud_fits:
            return None, MISFIT
        return wanted(run.hud, t, low=config.stake_low, boss=config.stake_boss, bankroll=config.stake_bankroll,
                      boss_up=run.tracker.boss_up())

    @staticmethod
    def _stake_due(run: _Run, t: float, now: float, want: int, have: int | None) -> bool:
        """With the lock held: the stake is to be changed now. It is known and not the one to play at, that
        one has been it for a moment (who is at the table is unsure for an instant after every reward), the
        controls are in sight and alive, and the last change that failed is a while ago."""
        return (have is not None and have != want and t - run.stake_want_since >= _STAKE_STABLE_S
                and run.hud.seen and not run.tracker.reward_showing and now >= run.stake_retry_at)

    def _restore_stake(self, run: _Run, low: int) -> None:
        """With the lock held, tapping over: the game is put back to the low stake, unless it shows that one
        (or less) or its controls cannot be read at all."""
        if not run.hud_fits or (run.hud.stake is not None and run.hud.stake <= low):
            return
        job = run.stake_job = _StakeJob(low, "restore", self.config.stake_method, _now())
        run.orders.put_nowait(job)  # room for it: at most a tap and a flow wait
        logger.info("stake back to %s", low)

    def set_stake(self, stake: int, method: str | None = None) -> None:
        """The game's stake set now, by hand: to see that its controls are where the layout says and that
        taps on them work. Not while tapping, nor while a flow runs. How it went is in the status:
        stake.changing while it runs, then the first entry of stake.log."""
        if stake not in STAKES:
            raise errors.validation_error("倍率只能是 " + "、".join(f"{value:,}" for value in STAKES))
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能手动切换倍率，请先停止")
            if run.flow is not None:
                raise errors.whack_busy(f"流程「{run.flow.flow.name}」正在执行，请等它结束")
            if run.stake_job is not None:
                raise errors.whack_busy("正在切换倍率，请等它结束")
            latest = self._latest
            if latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            if self._digits is None or run.hud_broken:
                raise errors.whack_stake_unreadable("读倍率用的数字模板没有加载，请查看后端日志")
            if not self.hud.aspect_matches(latest.frame.width, latest.frame.height):
                raise errors.whack_stake_unreadable(self._hud_misfit(latest.frame.width, latest.frame.height))
            job = run.stake_job = _StakeJob(stake, "manual", method or self.config.stake_method, _now())
            run.orders.put_nowait(job)
        logger.info("stake %s ordered by hand", stake)

    def _set_stake(self, run: _Run, job: _StakeJob) -> bool:
        """A change of the stake, in the tap thread: taps on the game's controls, each one checked against
        what the frames show afterwards. False: the device failed (the connection is shut down)."""
        with self._lock:
            if job.cancel.is_set():
                self._stake_over(run, job, "cancelled", job.why)
                return True
            job.t_start = time.perf_counter()
        status, error, device_error = "done", None, None
        try:
            self._change_stake(run, job, job.t_start)
        except _StakeFailed as exc:
            status, error = "failed", str(exc)
        except ControllerError as exc:
            status, error, device_error = "failed", exc.detail, exc.detail
        if status == "done" and job.cancel.is_set():
            status, error = "cancelled", job.why
        with self._lock:
            self._stake_over(run, job, status, error)
        if device_error is not None:
            self._shutdown(run, error=f"切换倍率时操作设备失败：{device_error}")
            return False
        return True

    def _change_stake(self, run: _Run, job: _StakeJob, t_start: float) -> None:
        """Returns with the stake at job.target, or cancelled; raises _StakeFailed otherwise."""
        deadline = t_start + (_STAKE_RESTORE_S if job.origin == "restore" else _STAKE_CHANGE_S)
        hud = self.hud
        if job.method == "panel" and hud.panel:
            if self._stake_by_panel(run, job, hud, deadline):
                return
            with self._lock:
                job.fell_back = True
            logger.warning("the stake's panel did not set %s: by the arrows", job.target)
        # By the arrows: one stake a tap, towards the target from wherever the frames say we are
        have = self._await_stake(run, job, deadline)
        misses = 0
        while have is not None and have != job.target:
            if job.taps >= _STAKE_TAPS:
                raise _StakeFailed(f"点了 {job.taps} 次控件，倍率是 {have:,}，还不是 {job.target:,}")
            self._tap_control(run, job, hud.up if job.target > have else hud.down)
            after = self._await_stake(run, job, deadline)
            if after == have:
                misses += 1
                if misses >= _STAKE_MISSES:
                    raise _StakeFailed(f"点了 {misses} 次箭头，倍率一直是 {have:,}，没有变：箭头的位置可能不对")
            else:
                misses = 0
            have = after

    def _stake_by_panel(self, run: _Run, job: _StakeJob, hud: Hud, deadline: float) -> bool:
        """The stake set by the panel: a tap on the stake's box opens it, a tap on the button of the stake
        wanted sets that one, and a second tap on the box closes the panel when it does not close by
        itself. True: nothing left to do (the stake is the one wanted, or the change was cancelled); False:
        the panel did not do it."""
        have = self._await_stake(run, job, deadline)
        if have is None or have == job.target:
            return True
        with self._lock:
            run.panel_wanted, run.panel_open, run.panel_frames = True, None, 0
        try:
            opened = self._await_panel(run, job, None, _PANEL_LOOK_S)
            if opened is None:
                return job.cancel.is_set()
            if not opened:
                self._tap_control(run, job, middle(hud.stake))
                if not self._await_panel(run, job, True, _PANEL_MOVE_S):
                    return job.cancel.is_set()
            self._tap_control(run, job, middle(hud.panel[STAKES.index(job.target)]))
            after = self._await_stake(run, job, deadline)
            if after is None:
                return True
            if self._await_panel(run, job, False, _PANEL_MOVE_S) is None and not job.cancel.is_set():
                self._tap_control(run, job, middle(hud.stake))  # still open
                self._await_panel(run, job, False, _PANEL_MOVE_S)
                after = self._await_stake(run, job, deadline)
            return after is None or after == job.target
        finally:
            with self._lock:
                run.panel_wanted, run.panel_open, run.panel_frames = False, None, 0

    def _await_stake(self, run: _Run, job: _StakeJob, deadline: float) -> int | None:
        """Until the frames say what the stake is (the controls in sight), at most until deadline: then the
        change has failed. None: cancelled."""
        while not job.cancel.is_set():
            with self._lock:
                latest = self._latest if self._run is run else None
                if latest is not None and run.hud_fits and run.hud.seen:
                    have = run.hud.stake_at(latest.frame.t)
                    if have is not None:
                        if job.before is None:
                            job.before = have
                        return have
            if time.perf_counter() >= deadline:
                raise _StakeFailed("读不出倍率：控件被挡住了，或者画面上不是打地鼠的桌面")
            job.cancel.wait(_WAIT_POLL_S)
        return None

    def _await_panel(self, run: _Run, job: _StakeJob, opened: bool | None, timeout_s: float) -> bool | None:
        """Until a few frames in a row show the panel open, or closed (opened: until they show it that way),
        at most timeout_s. What they show; None: nothing of the kind in time, or cancelled."""
        deadline = time.perf_counter() + timeout_s
        while not job.cancel.is_set():
            with self._lock:
                if (self._run is run and run.panel_open is not None and run.panel_frames >= _PANEL_FRAMES
                        and (opened is None or run.panel_open == opened)):
                    return run.panel_open
            if time.perf_counter() >= deadline:
                return None
            job.cancel.wait(_WAIT_POLL_S)
        return None

    def _tap_control(self, run: _Run, job: _StakeJob, point: Point) -> None:
        """One tap on a control of the stake. From before it is sent the stake is not known: only what the
        frames show afterwards says what it is."""
        press = self.config.press_ms / 1000
        with self._lock:
            latest = self._latest if self._run is run else None
            if latest is None:
                raise _StakeFailed("没有设备画面了")
            width, height = latest.frame.width, latest.frame.height
            run.hud.touched(time.perf_counter(), _STAKE_SETTLE_S + press)
            job.taps += 1
        timing = run.controller.tap(point[0] * width, point[1] * height, width=width, height=height, press_s=press,
                                    abort=job.cancel)
        with self._lock:
            self._taps_shown.append((point[0], point[1], timing.t_down))

    def _stake_over(self, run: _Run, job: _StakeJob, status: str, error: str | None) -> None:
        """With the lock held."""
        t = time.perf_counter()
        if run.stake_job is job:
            run.stake_job = None
        elapsed = t - job.t_start if job.t_start is not None else 0.0
        if status == "done":
            run.stake_error, run.stake_failures = None, 0
            if job.taps:
                run.stake_changes += 1
        elif status == "failed":
            run.stake_error = error
            run.stake_retry_at = t + _STAKE_RETRY_S[min(run.stake_failures, len(_STAKE_RETRY_S) - 1)]
            run.stake_failures += 1
            if job.origin == "restore" and self._session is None:
                self._notice = f"没能把倍率调回 {job.target:,}（{error}），请在游戏里手动调回"
        if not job.taps and job.origin != "manual" and status != "failed":
            return  # nothing was done and nobody asked: not worth a line
        self._stake_log.appendleft({
            "target": job.target, "origin": job.origin, "method": job.method, "fell_back": job.fell_back,
            "status": status, "error": error, "started_at": job.started_at, "elapsed_s": round(elapsed, 1),
            "taps": job.taps, "before": job.before, "after": run.hud.stake if status == "done" else None,
        })
        log = logger.info if status == "done" else logger.warning
        log("stake %s → %s (%s, %s) %s after %d taps in %.1f s%s", job.before, job.target, job.origin, job.method,
            status, job.taps, elapsed, f": {error}" if error else "")

    def _hud_overlay(self, run: _Run, t: float) -> tuple[list[tuple[Rect, str, bool]], str | None]:
        """With the lock held, for the preview: what the game's controls were read as, (box, text, whether
        it can be gone by) each, and what a change of stake under way is doing."""
        job = run.stake_job
        doing = None
        if job is not None:
            doing = (f"正在把倍率调到 {job.target:,}：不点地鼠" if job.t_start is not None
                     else f"等着把倍率调到 {job.target:,}")
        if not run.hud_fits:
            return [], doing
        hud, state = self.hud, run.hud
        stake = state.stake_at(t)
        boxes = [(hud.stake, f"倍率 {stake:,}" if stake is not None else "倍率 ?", stake is not None)]
        balance = state.balance_at(t)
        if balance is not None:
            boxes.append((hud.balance, f"余额 {balance:,}", True))
        for rect, seat in zip(hud.seats, state.seat_stakes(), strict=False):
            if seat is not None:
                boxes.append((rect, f"玩家 {seat:,}", True))
        return boxes, doing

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
                job = run.flow
                flow_text = None if job is None else (
                    f"流程「{job.flow.name}」第 {job.step + 1}/{len(job.flow.steps)} 步：不点地鼠"
                    if job.t_start is not None else f"流程「{job.flow.name}」等着开始")
                controls, stake_text = self._hud_overlay(run, latest.frame.t) if latest is not None else ([], None)
            if latest is not None and latest.frame.seq != drawn:
                drawn = latest.frame.seq
                try:
                    image = render(latest.frame.image, detections=latest.detections, names=run.names, roles=roles,
                                   holes=holes, slots=latest.view, taps=taps, now=time.perf_counter(),
                                   reward_showing=latest.reward_showing, flow_text=flow_text, controls=controls,
                                   stake_text=stake_text)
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
            if self._run.flow is not None:
                raise errors.whack_busy("流程正在执行，请等它结束再标定")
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
            before, self.config = self.config, config
            run = self._run
            if run is not None:
                run.tracker.configure(config)
                if before.stake_auto and not config.stake_auto and self._session is not None:
                    # 自动倍率 switched off while tapping: from now on everything is tapped at whatever the
                    # game shows, so the low stake is put back first
                    if run.stake_job is not None:
                        self._cancel_job(run.stake_job, "关掉了自动倍率")
                    self._restore_stake(run, before.stake_low)
            try:
                self._files.save_config(config)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    # -- 数据管理: records out, back, and gone ---------------------------------------------------

    @contextmanager
    def _quiet(self, *, records: bool = True) -> Iterator[None]:
        """Nothing else tidies the records meanwhile. With `records` they also hold still: no session is
        under way, none starts until this is over, and what the loop handed over is written."""
        with self._lock:
            if self._tidying is not None:
                raise errors.whack_busy("正在整理记录，请等它做完")
            if records and self._session is not None:
                raise errors.whack_busy("点击进行中不能清理或恢复记录，请先停止")
            self._tidying = "records" if records else "trash"
        try:
            if records and not self.store.flush():
                raise errors.whack_busy("还有记录没写完，请稍后再试")
            yield
        finally:
            with self._lock:
                self._tidying = None

    def purge_records(self, picked: Selection) -> dict[str, Any]:
        """Takes records out of the database, into the trash: the new entry of it."""
        with self._quiet():
            entry = self.cleanup.purge(picked)
            whole = set(entry["whole_session_ids"])
            self.store.forget_sessions(whole)
            with self._lock:
                if self._ended is not None and self._ended.id in whole:
                    self._ended = None
                shown = [item["id"] for item in self._recent if item["id"] is not None]
            known = self.store.known(shown)
            with self._lock:  # the page no longer lists outcomes it could not open
                self._recent = deque((item for item in self._recent if item["id"] is None or item["id"] in known),
                                     maxlen=self._recent.maxlen)
        return entry

    def restore_records(self, name: str) -> dict[str, Any]:
        """Brings an entry of the trash back into the database: the entry as it was."""
        with self._quiet():
            entry, (session_id, mole_id) = self.cleanup.restore(name)
            self.store.raise_ids(session_id, mole_id)
            self.store.recall_sessions(entry["session_ids"])
        return entry

    def discard_records(self, name: str | None = None) -> int:
        """Throws an entry of the trash (None: all of it) away for good; how many went. Also during a
        session: the records in the database are not touched."""
        with self._quiet(records=False):
            return self.cleanup.discard(name)

    def records_overview(self) -> dict[str, Any]:
        """The records and the trash for the page, and whether they can be changed now."""
        overview = self.cleanup.overview()
        with self._lock:
            running = self._session.id if self._session is not None else None
            tidying = self._tidying is not None
        for row in overview["sessions"]:
            row["running"] = row["id"] == running
        overview["busy"] = "tapping" if running is not None else "tidying" if tidying else None
        return overview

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
                "flow": self._flow_json(run, now),
                "flow_runs": list(self._flow_log),
                "store_error": self.store.error,
                "lowconf": self._lowconf_json(config),
                "stake": self._stake_json(run, latest, now, config),
            }

    def _stake_json(self, run: _Run | None, latest: _Latest | None, now: float, config: WhackConfig) -> dict[str, Any]:
        """倍率 as the game shows it and as 自动倍率 wants it (under the lock)."""
        out: dict[str, Any] = {
            "ready": self._digits is not None and not (run is not None and run.hud_broken),
            "auto": config.stake_auto, "stakes": list(STAKES), "panel": bool(self.hud.panel),
            "layout_width": self.hud.frame_width, "layout_height": self.hud.frame_height,
            "fits": None, "current": None, "sure": False, "seen": False, "wanted": None,
            "why": OFF if not config.stake_auto else IDLE, "taps": None, "others": None, "seats": [],
            "balance": None, "changing": None, "error": None, "changes": 0, "log": list(self._stake_log),
        }
        if run is None or latest is None:
            return out
        t, state, job = latest.frame.t, run.hud, run.stake_job
        out.update({
            "fits": run.hud_fits, "wanted": run.stake_want, "why": run.stake_why, "taps": run.stake_may,
            "error": run.stake_error, "changes": run.stake_changes,
            "changing": ({
                "target": job.target, "origin": job.origin, "method": job.method,
                "status": "running" if job.t_start is not None else "waiting", "taps": job.taps,
                "elapsed_s": round(now - job.t_start, 1) if job.t_start is not None else 0.0,
                "cancelling": job.cancel.is_set(),
            } if job is not None else None),
        })
        if run.hud_fits:
            out.update({
                "current": state.stake, "sure": state.stake_at(t) is not None, "seen": state.seen,
                "others": state.others, "seats": state.seat_stakes(), "balance": state.balance_at(t),
            })
        return out

    def _lowconf_json(self, config: WhackConfig) -> dict[str, Any]:
        """What became of the 低置信度截图 of the latest session that kept any (under the lock)."""
        kept = self.hard.status()
        picker = self.unsure
        return {**kept, "full": kept["session_id"] is not None and picker.session_id == kept["session_id"]
                and picker.full(config)}

    @staticmethod
    def _flow_json(run: _Run | None, now: float) -> dict[str, Any] | None:
        job = run.flow if run is not None else None
        if job is None:
            return None
        flow = job.flow
        step = flow.steps[min(job.step, len(flow.steps) - 1)]
        return {
            "flow_id": flow.id, "name": flow.name, "trigger": job.trigger,
            "status": "running" if job.t_start is not None else "waiting", "leaves_board": flow.leaves_board,
            "step": job.step, "steps": len(flow.steps), "step_kind": step.kind, "step_note": step.note or None,
            "elapsed_s": round(now - job.t_start, 1) if job.t_start is not None else 0.0,
            "cancelling": job.cancel.is_set(),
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
