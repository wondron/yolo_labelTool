"""保留数据：屏幕最近几秒的画面，在设备连接期间保存在内存中。

引擎的录制线程把循环最后处理的那一帧以 JPEG 形式加入，每秒 clip_fps 次：一帧
1280 × 592 的画面只有几百 kB，因此每秒十帧的十秒只占几十 MB，而
原始像素要占几百 MB。比最新一帧早 clip_seconds 或更多的帧会被丢弃。

「保留数据」（app.services.import_clip）把它们作为视频写入保存位置，然后在这里丢弃它们，
因此同一帧永远不会被保留两次。没有别的东西会清空这个缓冲区：紧急停止
或设备丢失之前的画面之后仍可以保留，直到新连接的帧把它挤出去。
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

# 无论设置如何：未缩小的屏幕（WHACK_CONFIG.max_size 0）以每秒 30 帧
# 不能占满机器的内存；最旧的帧先丢弃
MAX_BYTES = 512 * 2**20
_EPSILON = 1e-6  # 节拍是周期的累加：10 s 的 0.1 s 节拍可能算出来是 9.9999999


@dataclass(frozen=True, slots=True)
class ClipFrame:
    t: float  # 保留它时那个节拍的 time.perf_counter()；节拍间隔为 1 / clip_fps 秒
    width: int
    height: int
    jpeg: bytes


@dataclass(frozen=True, slots=True)
class ClipStats:
    frames: int
    span: float  # 从最旧的帧到最新的帧的秒数
    bytes: int


class ClipBuffer:
    """最旧的在前；其中每一帧的尺寸都相同。"""

    def __init__(self, max_bytes: int = MAX_BYTES) -> None:
        self._lock = threading.Lock()
        self._frames: deque[ClipFrame] = deque()
        self._bytes = 0
        self._max_bytes = max_bytes

    def add(self, frame: ClipFrame, keep_seconds: float) -> None:
        with self._lock:
            if self._frames and (self._frames[-1].width, self._frames[-1].height) != (frame.width, frame.height):
                self._frames.clear()  # 屏幕转动了：一个片段，一种画面尺寸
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
        """忘记直到在 t 保留的那一帧为止的帧，包括那一帧：它们已经保存了。"""
        with self._lock:
            while self._frames and self._frames[0].t <= t:
                self._bytes -= len(self._frames.popleft().jpeg)

    def stats(self) -> ClipStats:
        with self._lock:
            if not self._frames:
                return ClipStats(0, 0.0, 0)
            return ClipStats(len(self._frames), self._frames[-1].t - self._frames[0].t, self._bytes)
