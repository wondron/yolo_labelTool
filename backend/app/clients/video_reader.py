"""Decoding videos with OpenCV (its FFmpeg backend).

Frames are read in order, never by seeking: seeking is inexact in many files, and a frame's
number has to be the same every time the same video is imported.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Container, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.core import errors


@dataclass(frozen=True, slots=True)
class VideoInfo:
    width: int
    height: int
    fps: float  # as the file states it; 0 when it does not
    duration_seconds: float  # as the file states it; 0 when it does not


@dataclass(frozen=True, slots=True)
class Sample:
    """One frame on the sampling grid. image is None when the caller already has this frame."""

    index: int
    seconds: float
    image: np.ndarray | None


class ReadingStopped(Exception):
    """should_stop() said so."""


@contextmanager
def _capture(path: Path) -> Iterator[cv2.VideoCapture]:
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        if not capture.isOpened():
            raise errors.video_unreadable("无法打开这个视频：文件不完整，或编码格式不支持")
        yield capture
    finally:
        capture.release()  # Windows cannot delete the file before this


def _finite(value: float) -> float:
    return value if math.isfinite(value) and value > 0 else 0.0


def _fps(capture: cv2.VideoCapture) -> float:
    fps = _finite(capture.get(cv2.CAP_PROP_FPS))
    return fps if fps <= 1000 else 0.0  # some streams report their time base (90000) instead


def probe_video(path: Path) -> VideoInfo:
    """Decode the first frame: that proves the codec works and gives the real (rotated) size."""
    with _capture(path) as capture:
        ok, image = capture.read()
        if not ok or image is None or not image.size:
            raise errors.video_unreadable("无法解码这个视频的画面：文件不完整，或编码格式不支持")
        fps = _fps(capture)
        frames = _finite(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        height, width = image.shape[:2]
    return VideoInfo(width, height, fps, frames / fps if fps else 0.0)


class SampleReader:
    """The first frame at or after every multiple of interval_seconds.

    A smaller interval that divides a larger one gives the same frames plus the ones between,
    so importing a video again with a denser interval only adds frames.
    """

    def __init__(self, path: Path, interval_seconds: float) -> None:
        self._path = path
        self._interval = interval_seconds
        self._start = 0.0  # time stamp of the first frame; not 0 in e.g. transport streams
        self.position = 0.0  # seconds of the last frame decoded, counted from the first one

    def read(self, have: Container[int], should_stop: Callable[[], bool]) -> Iterator[Sample]:
        """have: frame numbers whose image is not needed again."""
        with _capture(self._path) as capture:
            fps = _fps(capture) or 25.0
            index = -1
            due = 0  # the next multiple of the interval to serve
            while not should_stop():
                if not capture.grab():  # the end, or the first frame that cannot be read
                    return
                index += 1
                self.position = self._seconds(capture, index, fps)
                if self.position + 1e-6 < due * self._interval:
                    continue
                due = math.floor((self.position + 1e-6) / self._interval) + 1
                if index in have:
                    yield Sample(index, self.position, None)
                    continue
                ok, image = capture.retrieve()
                if ok and image is not None and image.size:
                    yield Sample(index, self.position, image)
        raise ReadingStopped

    def _seconds(self, capture: cv2.VideoCapture, index: int, fps: float) -> float:
        """The container's time stamp (also right for variable frame rates), else number / fps."""
        seconds = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
        if index == 0:
            self._start = seconds if math.isfinite(seconds) else 0.0
            return 0.0
        seconds -= self._start
        return seconds if math.isfinite(seconds) and seconds > self.position else index / fps


def encode_jpeg(image: np.ndarray, quality: int) -> bytes:
    """cv2.imwrite fails silently on non-ASCII Windows paths, so callers write these bytes themselves."""
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise errors.internal_error("cv2.imencode failed")
    return data.tobytes()


def decode_jpeg(jpeg: bytes, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """None for a damaged file. cv2.imread has the same trouble with paths as cv2.imwrite."""
    return cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), flags) if jpeg else None


def make_thumbnail(jpeg: bytes, long_side: int, quality: int) -> bytes:
    # Decoding at a quarter of the size is several times faster and still larger than a thumbnail
    image = decode_jpeg(jpeg, cv2.IMREAD_REDUCED_COLOR_4)
    if image is None or max(image.shape[:2]) < long_side:
        image = decode_jpeg(jpeg)
    if image is None:
        raise errors.internal_error("frame image cannot be decoded")
    scale = long_side / max(image.shape[:2])
    if scale < 1:
        size = (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale)))
        image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    return encode_jpeg(image, quality)
