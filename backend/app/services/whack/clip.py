"""保留数据: the last seconds of the screen, kept in memory while a device is connected.

The engine's recorder thread adds the frame the loop worked on last, clip_fps times a second, as JPEG: a
frame of 1280 × 592 is a few hundred kB, so ten seconds at ten frames a second take some tens of MB, where
the pixels would take hundreds. Frames clip_seconds or more older than the newest one are dropped.

「保留数据」 (app.services.import_clip) writes them into the save directory as a video and then drops them
here, so the same frame is never kept twice. Nothing else empties the buffer: what led up to an emergency
stop or a lost device can still be kept afterwards, until the frames of a new connection push it out.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

# Whatever the settings: a screen that is not scaled down (WHACK_CONFIG.max_size 0) at 30 frames a second
# must not take the memory of the machine; the oldest frames go first
MAX_BYTES = 512 * 2**20
_EPSILON = 1e-6  # the ticks are sums of periods: 10 s of 0.1 s ticks may come out as 9.9999999


@dataclass(frozen=True, slots=True)
class ClipFrame:
    t: float  # time.perf_counter() of the tick it was kept at; ticks are 1 / clip_fps seconds apart
    width: int
    height: int
    jpeg: bytes


@dataclass(frozen=True, slots=True)
class ClipStats:
    frames: int
    span: float  # seconds from the oldest frame to the newest
    bytes: int


class ClipBuffer:
    """Oldest first; every frame of it has the same size."""

    def __init__(self, max_bytes: int = MAX_BYTES) -> None:
        self._lock = threading.Lock()
        self._frames: deque[ClipFrame] = deque()
        self._bytes = 0
        self._max_bytes = max_bytes

    def add(self, frame: ClipFrame, keep_seconds: float) -> None:
        with self._lock:
            if self._frames and (self._frames[-1].width, self._frames[-1].height) != (frame.width, frame.height):
                self._frames.clear()  # the screen turned: one clip, one size of picture
                self._bytes = 0
            self._frames.append(frame)
            self._bytes += len(frame.jpeg)
            while len(self._frames) > 1 and (frame.t - self._frames[0].t >= keep_seconds - _EPSILON
                                             or self._bytes > self._max_bytes):
                self._bytes -= len(self._frames.popleft().jpeg)

    def frames(self) -> list[ClipFrame]:
        with self._lock:
            return list(self._frames)

    def drop_through(self, t: float) -> None:
        """Forget the frames up to the one kept at t, that one included: they were saved."""
        with self._lock:
            while self._frames and self._frames[0].t <= t:
                self._bytes -= len(self._frames.popleft().jpeg)

    def stats(self) -> ClipStats:
        with self._lock:
            if not self._frames:
                return ClipStats(0, 0.0, 0)
            return ClipStats(len(self._frames), self._frames[-1].t - self._frames[0].t, self._bytes)
