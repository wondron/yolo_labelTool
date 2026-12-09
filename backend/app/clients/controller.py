"""打地鼠循环需要从设备得到的东西：最新的一帧（grab）和一次点击；流程还会滑动和
按返回键。

控制器运行自己的采集线程，只保留最新的一帧：读取方永远不会去消化积压的帧，
它看到的总是此刻的屏幕。比最新一帧更旧的帧会被丢弃，
不会被转换成像素。

两种实现：ScrcpyController（app.clients.scrcpy_client）用于真实设备，以及
下面的 ImageSequenceController，它以固定速率播放图像，只记录点击（用于测试和
离线回放）。
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True, slots=True)
class Frame:
    """一个屏幕画面。image 是 BGR（height × width × 3），并且是共享的：绝不要修改它。"""

    image: np.ndarray
    seq: int  # 每个控制器内 1, 2, 3 …；越新的帧编号越大
    t: float  # 帧到达（被解码）时的 time.perf_counter()
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class TapTiming:
    """手指按下时和抬起时的 time.perf_counter()。"""

    t_down: float
    t_up: float


class ControllerError(Exception):
    """设备不再应答（流已关闭、控制套接字损坏）。detail 是给人看的。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class FrameSlot:
    """只保留最新的一帧。publish() 替换它；读取方等待比自己见过的更新的一帧。

    convert 把生产者发布的内容转换成 BGR 像素。它在某一帧第一次被读取时运行，
    并且在锁之外，因此每秒发布 60 帧的解码器不会为没人读取的帧付出代价。
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._seq = 0
        self._raw: Any = None
        self._convert: Callable[[Any], np.ndarray] | None = None
        self._t = 0.0
        self._frame: Frame | None = None  # 最新的一帧，转换之后
        self._closed = False

    @property
    def seq(self) -> int:
        with self._cond:
            return self._seq

    def publish(self, raw: Any, convert: Callable[[Any], np.ndarray], t: float | None = None) -> int:
        with self._cond:
            self._seq += 1
            self._raw, self._convert = raw, convert
            self._t = time.perf_counter() if t is None else t
            self._frame = None
            self._cond.notify_all()
            return self._seq

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def wait(self, after_seq: int, timeout: float) -> Frame | None:
        """最新一帧，如果它比 after_seq 更新；最多等待 timeout 秒。"""
        deadline = time.perf_counter() + max(0.0, timeout)
        with self._cond:
            while self._seq <= after_seq and not self._closed:
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)
            if self._seq <= after_seq:
                return None
            if self._frame is not None and self._frame.seq == self._seq:
                return self._frame
            seq, raw, convert, t = self._seq, self._raw, self._convert, self._t
        assert convert is not None
        image = convert(raw)
        frame = Frame(image=image, seq=seq, t=t, width=int(image.shape[1]), height=int(image.shape[0]))
        with self._cond:
            if self._seq == seq:
                self._frame = frame
        return frame


class Controller(ABC):
    """通过屏幕看到的设备：grab() 取最新一帧，tap() 点击其中一点。"""

    @abstractmethod
    def open(self) -> None:
        """连接并开始采集；阻塞直到第一帧可以到来。抛出 AppError。"""

    @abstractmethod
    def close(self) -> None:
        """停止一切；可以多次调用，也可以从任何线程调用。"""

    @property
    @abstractmethod
    def alive(self) -> bool:
        """流或控制通道失败或被关闭之后为 False。"""

    @property
    def error(self) -> str | None:
        """它为何不再存活，给人看；存活时或正常关闭后为 None。"""
        return None

    def info(self) -> dict[str, Any]:
        """页面上显示的关于设备和流的信息。"""
        return {}

    @abstractmethod
    def grab(self, after_seq: int = 0, timeout: float = 0.0) -> Frame | None:
        """最新一帧，当它比 after_seq 更新时；最多等待 timeout 秒。"""

    @abstractmethod
    def tap(self, x: float, y: float, *, width: int, height: int, press_s: float,
            abort: threading.Event | None = None) -> TapTiming:
        """触摸 (x, y)，坐标是大小为 width × height 的帧的像素，持续 press_s 秒。

        手指总会被抬起，即使按下期间 abort 被置位（按下会被提前截断）也一样。
        设备无法访问时抛出 ControllerError。
        """

    def swipe(self, x1: float, y1: float, x2: float, y2: float, *, width: int, height: int, duration_s: float,
              abort: threading.Event | None = None) -> TapTiming:
        """在 (x1, y1) 按下手指，在 duration_s 秒内移动到 (x2, y2)，再抬起（坐标是大小为 width × height 的帧的
        像素）。abort 让移动停在当前位置并抬起手指。抛出 ControllerError。"""
        raise ControllerError("这个设备不支持滑动")

    def back(self) -> None:
        """按下并释放 Android 返回键。抛出 ControllerError。"""
        raise ControllerError("这个设备不支持返回键")


class ImageSequenceController(Controller):
    """以固定速率播放图像，然后停在最后一张（或循环）；点击只被记录。

    用于测试和离线回放：不会向任何地方发送任何东西。
    """

    def __init__(self, images: Sequence[np.ndarray] | Callable[[int], np.ndarray | None], *, fps: float = 30.0,
                 loop: bool = False, name: str = "replay") -> None:
        self._images = images
        self._fps = fps
        self._loop = loop
        self._name = name
        self._slot = FrameSlot()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._alive = False
        self.taps: list[tuple[float, float, int, int, TapTiming]] = []
        self.swipes: list[tuple[float, float, float, float, int, int, TapTiming]] = []
        self.backs = 0
        self.played = 0

    def _image(self, index: int) -> np.ndarray | None:
        if callable(self._images):
            return self._images(index)
        if not self._images:
            return None
        if index >= len(self._images):
            if not self._loop:
                return None
            index %= len(self._images)
        return self._images[index]

    def open(self) -> None:
        self._alive = True
        self._thread = threading.Thread(target=self._run, name=f"{self._name}-capture", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        period = 1.0 / self._fps
        next_at = time.perf_counter()
        index = 0
        while not self._stop.is_set():
            image = self._image(index)
            if image is None:
                break
            self._slot.publish(image, lambda raw: raw)
            self.played = index + 1
            index += 1
            next_at += period
            self._stop.wait(max(0.0, next_at - time.perf_counter()))

    def close(self) -> None:
        self._stop.set()
        self._alive = False
        self._slot.close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    @property
    def alive(self) -> bool:
        return self._alive

    def info(self) -> dict[str, Any]:
        return {"name": self._name}

    def grab(self, after_seq: int = 0, timeout: float = 0.0) -> Frame | None:
        return self._slot.wait(after_seq, timeout)

    def tap(self, x: float, y: float, *, width: int, height: int, press_s: float,
            abort: threading.Event | None = None) -> TapTiming:
        if not self._alive:
            raise ControllerError("设备已断开")
        t_down = time.perf_counter()
        if press_s > 0:
            (abort or self._stop).wait(press_s)
        timing = TapTiming(t_down, time.perf_counter())
        with self._lock:
            self.taps.append((x, y, width, height, timing))
        return timing

    def swipe(self, x1: float, y1: float, x2: float, y2: float, *, width: int, height: int, duration_s: float,
              abort: threading.Event | None = None) -> TapTiming:
        if not self._alive:
            raise ControllerError("设备已断开")
        t_down = time.perf_counter()
        if duration_s > 0:
            (abort or self._stop).wait(duration_s)
        timing = TapTiming(t_down, time.perf_counter())
        with self._lock:
            self.swipes.append((x1, y1, x2, y2, width, height, timing))
        return timing

    def back(self) -> None:
        if not self._alive:
            raise ControllerError("设备已断开")
        with self._lock:
            self.backs += 1
