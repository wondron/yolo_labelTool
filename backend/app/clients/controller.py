"""What the whack-a-mole loop needs from a device: the newest frame (grab) and a tap; flows also swipe and
press the back key.

A controller runs its own capture thread, which keeps only the newest frame: a reader never works
through a backlog, it always sees the screen as it is now. Frames older than the newest are dropped
without being converted to pixels.

Two implementations: ScrcpyController (app.clients.scrcpy_client) for a real device, and
ImageSequenceController below, which plays images at a fixed rate and only records taps (tests and
offline replays).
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
    """One screen. image is BGR (height × width × 3) and shared: never modify it."""

    image: np.ndarray
    seq: int  # 1, 2, 3 … per controller; a newer frame has a larger number
    t: float  # time.perf_counter() when the frame arrived (was decoded)
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class TapTiming:
    """time.perf_counter() when the finger went down and when it was lifted."""

    t_down: float
    t_up: float


class ControllerError(Exception):
    """The device stopped answering (stream closed, control socket broken). detail is for people."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class FrameSlot:
    """The newest frame only. publish() replaces it; readers wait for one newer than they have seen.

    convert turns what the producer published into BGR pixels. It runs on the first read of a frame,
    outside the lock, so a decoder publishing 60 frames a second pays nothing for frames nobody reads.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._seq = 0
        self._raw: Any = None
        self._convert: Callable[[Any], np.ndarray] | None = None
        self._t = 0.0
        self._frame: Frame | None = None  # the newest one, once converted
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
        """The newest frame if it is newer than after_seq; waits up to timeout seconds for one."""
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
    """A device seen through its screen: grab() the newest frame, tap() a point of it."""

    @abstractmethod
    def open(self) -> None:
        """Connect and start capturing; blocks until the first frame can come. Raises AppError."""

    @abstractmethod
    def close(self) -> None:
        """Stop everything; safe to call more than once, and from any thread."""

    @property
    @abstractmethod
    def alive(self) -> bool:
        """False once the stream or the control channel has failed or was closed."""

    @property
    def error(self) -> str | None:
        """Why it is no longer alive, for people; None while alive or after a normal close."""
        return None

    def info(self) -> dict[str, Any]:
        """What the page shows about the device and the stream."""
        return {}

    @abstractmethod
    def grab(self, after_seq: int = 0, timeout: float = 0.0) -> Frame | None:
        """The newest frame when it is newer than after_seq, waiting up to timeout seconds."""

    @abstractmethod
    def tap(self, x: float, y: float, *, width: int, height: int, press_s: float,
            abort: threading.Event | None = None) -> TapTiming:
        """Touch (x, y), pixels of a frame of size width × height, for press_s seconds.

        The finger is always lifted, also when abort is set during the press (the press is cut short).
        Raises ControllerError when the device cannot be reached.
        """

    def swipe(self, x1: float, y1: float, x2: float, y2: float, *, width: int, height: int, duration_s: float,
              abort: threading.Event | None = None) -> TapTiming:
        """Put a finger down at (x1, y1), move it to (x2, y2) in duration_s seconds, lift it (pixels of a frame of
        size width × height). abort stops the move where it is and lifts the finger. Raises ControllerError."""
        raise ControllerError("这个设备不支持滑动")

    def back(self) -> None:
        """Press and release the Android back key. Raises ControllerError."""
        raise ControllerError("这个设备不支持返回键")


class ImageSequenceController(Controller):
    """Plays images at a fixed rate, then stays on the last one (or loops); taps are only recorded.

    For tests and offline replays: nothing is sent anywhere.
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
