"""低置信度截图: frames the model was unsure of, kept to be annotated and trained on.

While tapping, the loop asks the model for boxes down to lowconf_min as well; the tracker, the preview and the
flows still get only what they got before, so nothing changes for them. A frame with a box of confidence
lowconf_min up to (not including) lowconf_max is one the model may be getting wrong: an animal it hardly sees,
one it is torn between two types of, an effect it half reads. UnsurePicker keeps such a frame unless

    - one was kept less than lowconf_gap_s seconds before it,
    - each of its unsure boxes is where one of the same class was in a frame kept less than SAME_SPOT_S
      seconds before (the same animal, still unsure: one picture of it does for a while),
    - lowconf_max_frames of the session are kept already.

HardFrameKeeper writes the kept frames one after the other in a thread of its own, through its sink: into the
save directory as a video of the session (app.services.keep_hard_frames), the raw picture with every box the
model found down to lowconf_min as suggestions, to be confirmed or corrected like those of 自动标注. When the
disk does not keep up, a frame that finds QUEUE others waiting is dropped and counted: the loop never waits.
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
SAME_SPOT_IOU = 0.5  # boxes of one class overlapping this much are one spot
QUEUE = 8  # frames waiting to be written, at most (some 2 MB each in memory)
CLOSE_WAIT_S = 5.0  # what is still waiting at shutdown is written for this long at most

Box = tuple[float, float, float, float]


def _box(found: Detection) -> Box:
    return found.x1, found.y1, found.x2, found.y2


def overlap(a: Box, b: Box) -> float:
    """Intersection over union of two boxes: 0 apart, 1 the same."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    both = width * height
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


@dataclass(frozen=True, slots=True)
class HardFrame:
    """A frame to keep, with what it is written with."""

    session_id: int
    session_t0: float  # time.perf_counter() when the session started: the frames are numbered from it
    t: float  # when the frame arrived
    width: int
    height: int
    image: np.ndarray  # the raw frame (BGR); nobody changes it
    found: tuple[Detection, ...]  # every box the model found down to lowconf_min, the surest first
    unsure: tuple[Detection, ...]  # those of them that made it a frame to keep
    names: Mapping[int, str]  # the model's classes


@dataclass(frozen=True, slots=True)
class KeptFrame:
    """Where a frame went."""

    video_key: str
    video_name: str
    index: int


@dataclass(frozen=True, slots=True)
class _Spot:
    class_id: int
    box: Box
    t: float


class UnsurePicker:
    """Which frames of a session are kept. Only the loop's thread uses it; others may read its numbers."""

    def __init__(self) -> None:
        self.session_id: int | None = None
        self.kept = 0  # frames of the session handed over
        self._last: float | None = None
        self._spots: list[_Spot] = []

    def pick(self, session_id: int, t: float, found: Sequence[Detection], config: WhackConfig) -> list[Detection]:
        """The unsure boxes of a frame that is to be kept; empty when it is not one. A frame of another session
        than the one before starts the counting over."""
        if session_id != self.session_id:
            self.session_id, self.kept, self._last, self._spots = session_id, 0, None, []
        if not config.lowconf or self.kept >= config.lowconf_max_frames:
            return []
        unsure = [item for item in found if config.lowconf_min <= item.confidence < config.lowconf_max]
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
        """The session has all it may keep."""
        return self.kept >= config.lowconf_max_frames


Sink = Callable[[HardFrame], KeptFrame]


class HardFrameKeeper:
    """Writes the frames the picker kept, one at a time, in a thread of its own (started with the first one).
    Counts, for the page, what became of those of the latest session that handed any over."""

    def __init__(self, sink: Sink | None = None) -> None:
        self.sink = sink  # None: nowhere to write them (the application wires it)
        self._queue: queue.Queue[HardFrame | threading.Event | None] = queue.Queue(maxsize=QUEUE)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._session: int | None = None
        self._saved = 0
        self._dropped = 0
        self._video: tuple[str, str] | None = None  # key, name
        self._error: str | None = None
        self._logged: str | None = None  # the failure logged last: one that repeats is logged once

    def offer(self, frame: HardFrame) -> None:
        """Never waits: a frame that finds the writer too far behind is dropped, and counted."""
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
        """Waits until what was handed over so far is written."""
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
        """At shutdown: what waits is written (for `timeout` at most), nothing more is taken."""
        with self._lock:
            self._closed = True
            thread = self._thread
        if thread is None:
            return
        try:
            self._queue.put(None, timeout=timeout)
        except queue.Full:
            return  # the disk hangs: the thread goes down with the process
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
            except Exception:  # noqa: BLE001 - a frame that cannot be kept must not stop the others
                logger.exception("keeping a frame of 低置信度截图 failed")
                error = "保存低置信度截图失败，请查看后端日志"
        if error is not None and error != self._logged:
            logger.warning("低置信度截图 not kept: %s", error)
        self._logged = error
        with self._lock:
            if frame.session_id != self._session:  # a later session counts its own
                return
            if kept is not None:
                self._saved += 1
                self._video, self._error = (kept.video_key, kept.video_name), None
            else:
                self._dropped += 1
                self._error = error
