"""低置信度截图：模型不确定的帧，保留下来以便标注和训练。

点击期间，循环还会向模型要求低至 lowconf_min 的框；跟踪器、预览和
流程仍然只得到它们之前得到的内容，因此对它们没有任何变化。带有置信度从
lowconf_min 到（不含）lowconf_max 的框的帧，是模型可能判断错误的帧：它几乎看不到的动物、
它在两个类型之间犹豫的动物、它只读出一半的特效。类型在 lowconf_skip_classes 里的框不算（只有它们不确定的帧
不保留，也不占下面的间隔和张数）。UnsurePicker 保留这样的帧，除非

    - 在它之前不到 lowconf_gap_s 秒保留过一帧，
    - 它的每个不确定的框，都在不到 SAME_SPOT_S 秒之前保留的某一帧中同类框所在的位置
      （同一只动物，仍然不确定：一段时间内有它的一张图就够了），
    - 该场次已经保留了 lowconf_max_frames 帧。

HardFrameKeeper 在它自己的线程中通过它的 sink 逐个写入保留的帧：作为该场次的一个视频写入
保存位置（app.services.keep_hard_frames），原始画面加上模型找到的低至 lowconf_min 的每个框
作为建议（lowconf_skip_classes 里的类型也写：一帧要标全），像 自动标注 的那些一样等待确认或修正。当
磁盘跟不上时，发现已有 QUEUE 个其他帧在等待的帧会被丢弃并计数：循环从不等待。
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.clients.detector import Detection
from app.core import errors
from app.services.whack.config import WhackConfig

logger = logging.getLogger("whack.lowconf")

SAME_SPOT_S = 10.0
SAME_SPOT_IOU = 0.5  # 同一类别的框重叠这么多时算同一个位置
QUEUE = 8  # 等待写入的帧，最多这么多（内存中每帧约 2 MB）
CLOSE_WAIT_S = 5.0  # 关闭时仍在等待的内容最多写入这么长时间

Box = tuple[float, float, float, float]


def _box(found: Detection) -> Box:
    return found.x1, found.y1, found.x2, found.y2


def overlap(a: Box, b: Box) -> float:
    """两个框的交并比：分离时为 0，相同时为 1。"""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    both = width * height
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


@dataclass(frozen=True, slots=True)
class HardFrame:
    """要保留的一帧，以及写入它时所用的内容。"""

    session_id: int
    session_t0: float  # 场次开始时的 time.perf_counter()：帧从它开始编号
    t: float  # 帧到达的时间
    width: int
    height: int
    image: np.ndarray  # 原始帧（BGR）；没有人会改它
    found: tuple[Detection, ...]  # 模型找到的低至 lowconf_min 的每个框，最确定的在前
    unsure: tuple[Detection, ...]  # 其中使它成为要保留的帧的那些
    names: Mapping[int, str]  # 模型的类别


@dataclass(frozen=True, slots=True)
class KeptFrame:
    """一帧去了哪里。"""

    video_key: str
    video_name: str
    index: int


@dataclass(frozen=True, slots=True)
class _Spot:
    class_id: int
    box: Box
    t: float


class UnsurePicker:
    """一个场次的哪些帧被保留。只有循环的线程使用它；其他地方可以读取它的数字。"""

    def __init__(self) -> None:
        self.session_id: int | None = None
        self.kept = 0  # 交出的场次帧数
        self._last: float | None = None
        self._spots: list[_Spot] = []

    def pick(self, session_id: int, t: float, found: Sequence[Detection], config: WhackConfig, *,
             names: Mapping[int, str] | None = None) -> list[Detection]:
        """要保留的一帧中不确定的框；不是要保留的帧时为空。与前一帧不属于同一
        场次的帧会让计数重新开始。names：模型的类别，靠它认出 lowconf_skip_classes 里的类型（不给时都算）。"""
        if session_id != self.session_id:
            self.session_id, self.kept, self._last, self._spots = session_id, 0, None, []
        if not config.lowconf or self.kept >= config.lowconf_max_frames:
            return []
        skip = config.lowconf_skip_classes
        unsure = [item for item in found if config.lowconf_min <= item.confidence < config.lowconf_max
                  and not (skip and names and names.get(item.class_id) in skip)]
        if not unsure or (self._last is not None and t - self._last < config.lowconf_gap_s):
            return []
        self._spots = [spot for spot in self._spots if t - spot.t < SAME_SPOT_S]
        if all(self._seen(item) for item in unsure):
            return []
        self._last = t
        self.kept += 1
        self._spots += [_Spot(item.class_id, _box(item), t) for item in unsure]
        return unsure

    def _seen(self, found: Detection) -> bool:
        box = _box(found)
        return any(spot.class_id == found.class_id and overlap(spot.box, box) >= SAME_SPOT_IOU for spot in self._spots)

    def full(self, config: WhackConfig) -> bool:
        """场次已保留了它允许保留的全部。"""
        return self.kept >= config.lowconf_max_frames


Sink = Callable[[HardFrame], KeptFrame]


class HardFrameKeeper:
    """逐个写入挑选器保留的帧，在自己的线程中（随第一帧启动）。
    为页面统计最近一个交出过帧的场次中这些帧的结果。"""

    def __init__(self, sink: Sink | None = None) -> None:
        self.sink = sink  # None：没有地方写它们（由应用接线）
        self._queue: queue.Queue[HardFrame | threading.Event | None] = queue.Queue(maxsize=QUEUE)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._session: int | None = None
        self._saved = 0
        self._dropped = 0
        self._video: tuple[str, str] | None = None  # key, name
        self._error: str | None = None
        self._logged: str | None = None  # 上次记录的失败：重复的失败只记录一次

    def offer(self, frame: HardFrame) -> None:
        """从不等待：发现写入方落后太多的帧会被丢弃，并计数。"""
        with self._lock:
            if frame.session_id != self._session:
                self._session, self._saved, self._dropped, self._video, self._error = frame.session_id, 0, 0, None, None
            if self._closed:
                self._dropped += 1
                return
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="whack-lowconf", daemon=True)
                self._thread.start()
        try:
            self._queue.put_nowait(frame)
        except queue.Full:
            with self._lock:
                self._dropped += 1

    def flush(self, timeout: float = 10.0) -> bool:
        """等待到目前为止交出的内容都已写入。"""
        with self._lock:
            thread = self._thread
        if thread is None:
            return True
        done = threading.Event()
        try:
            self._queue.put(done, timeout=timeout)
        except queue.Full:
            return False
        return done.wait(timeout)

    def close(self, timeout: float = CLOSE_WAIT_S) -> None:
        """关闭时：等待的内容会被写入（最多 `timeout`），不再接收新的。"""
        with self._lock:
            self._closed = True
            thread = self._thread
        if thread is None:
            return
        try:
            self._queue.put(None, timeout=timeout)
        except queue.Full:
            return  # 磁盘卡住：线程随进程一起结束
        thread.join(timeout)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "session_id": self._session, "saved": self._saved, "dropped": self._dropped,
                "video_key": self._video[0] if self._video else None,
                "video_name": self._video[1] if self._video else None, "error": self._error,
            }

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            if isinstance(item, threading.Event):
                item.set()
                continue
            self._write(item)

    def _write(self, frame: HardFrame) -> None:
        sink, kept, error = self.sink, None, None
        if sink is None:
            error = "没有地方保存低置信度截图"
        else:
            try:
                kept = sink(frame)
            except errors.AppError as exc:
                error = exc.detail
            except Exception:  # noqa: BLE001 - 一帧无法保留不能阻止其他帧
                logger.exception("keeping a frame of 低置信度截图 failed")
                error = "保存低置信度截图失败，请查看后端日志"
        if error is not None and error != self._logged:
            logger.warning("低置信度截图 not kept: %s", error)
        self._logged = error
        with self._lock:
            if frame.session_id != self._session:  # 之后的场次自己计数
                return
            if kept is not None:
                self._saved += 1
                self._video, self._error = (kept.video_key, kept.video_name), None
            else:
                self._dropped += 1
                self._error = error
