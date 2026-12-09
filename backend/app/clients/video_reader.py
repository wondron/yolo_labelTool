"""用 OpenCV（其 FFmpeg 后端）解码视频。

帧按顺序读取，从不通过跳转定位：许多文件中跳转定位并不精确，而一帧的
编号在每次导入同一个视频时都必须相同。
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
    fps: float  # 按文件所声明的；文件未声明时为 0
    duration_seconds: float  # 按文件所声明的；文件未声明时为 0


@dataclass(frozen=True, slots=True)
class Sample:
    """采样网格上的一帧。调用方已经有这一帧时 image 为 None。"""

    index: int
    seconds: float
    image: np.ndarray | None


class ReadingStopped(Exception):
    """should_stop() 这样说了。"""


@contextmanager
def _capture(path: Path) -> Iterator[cv2.VideoCapture]:
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        if not capture.isOpened():
            raise errors.video_unreadable("无法打开这个视频：文件不完整，或编码格式不支持")
        yield capture
    finally:
        capture.release()  # 在此之前 Windows 无法删除这个文件


def _finite(value: float) -> float:
    return value if math.isfinite(value) and value > 0 else 0.0


def _fps(capture: cv2.VideoCapture) -> float:
    fps = _finite(capture.get(cv2.CAP_PROP_FPS))
    return fps if fps <= 1000 else 0.0  # 有些流报告的是它们的时间基（90000）


def probe_video(path: Path) -> VideoInfo:
    """解码第一帧：这证明编解码器可用，并给出真实（旋转后）的尺寸。"""
    with _capture(path) as capture:
        ok, image = capture.read()
        if not ok or image is None or not image.size:
            raise errors.video_unreadable("无法解码这个视频的画面：文件不完整，或编码格式不支持")
        fps = _fps(capture)
        frames = _finite(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        height, width = image.shape[:2]
    return VideoInfo(width, height, fps, frames / fps if fps else 0.0)


class SampleReader:
    """每个 interval_seconds 的整数倍处或之后的第一帧。

    能整除较大间隔的较小间隔会给出相同的帧，再加上它们之间的帧，
    因此用更密的间隔再次导入视频只会增加帧。
    """

    def __init__(self, path: Path, interval_seconds: float) -> None:
        self._path = path
        self._interval = interval_seconds
        self._start = 0.0  # 第一帧的时间戳；例如在传输流中不为 0
        self.position = 0.0  # 最后解码的一帧的秒数，从第一帧起算

    def read(self, have: Container[int], should_stop: Callable[[], bool]) -> Iterator[Sample]:
        """have：不再需要其图像的帧号。"""
        with _capture(self._path) as capture:
            fps = _fps(capture) or 25.0
            index = -1
            due = 0  # 下一个要提供的间隔整数倍
            while not should_stop():
                if not capture.grab():  # 结尾，或第一个无法读取的帧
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
        """容器的时间戳（对可变帧率也正确），否则为 编号 / fps。"""
        seconds = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
        if index == 0:
            self._start = seconds if math.isfinite(seconds) else 0.0
            return 0.0
        seconds -= self._start
        return seconds if math.isfinite(seconds) and seconds > self.position else index / fps


def encode_jpeg(image: np.ndarray, quality: int) -> bytes:
    """cv2.imwrite 在含非 ASCII 字符的 Windows 路径上会静默失败，因此调用方自己写入这些字节。"""
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise errors.internal_error("cv2.imencode failed")
    return data.tobytes()


def decode_jpeg(jpeg: bytes, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """文件损坏时为 None。cv2.imread 在路径上的问题和 cv2.imwrite 一样。"""
    return cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), flags) if jpeg else None


def make_thumbnail(jpeg: bytes, long_side: int, quality: int) -> bytes:
    # 以四分之一尺寸解码要快好几倍，而且仍然比缩略图大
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
