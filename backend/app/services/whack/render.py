"""The preview: a frame with the holes, the detections and the latest taps drawn on it.

Labels are Chinese, which OpenCV cannot write: each one is drawn once with Pillow and kept as a small
image, so a frame costs a few small copies instead of converting the whole picture back and forth.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path

import cv2
import numpy as np

from app.clients.detector import Detection
from app.core.enums import ClassRole, HoleState
from app.services.video_detect import class_color_bgr, class_text_color_bgr
from app.services.whack.config import Holes
from app.services.whack.tracker import BOSS_SLOT, KILL_ROLES, TARGET_ROLES, SlotView

_FONTS = (
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)
STATE_COLORS: dict[HoleState, tuple[int, int, int]] = {  # BGR
    HoleState.EMPTY: (170, 170, 170),
    HoleState.CONFIRMED: (0, 215, 255),
    HoleState.HITTING: (0, 90, 255),
    HoleState.ENDED: (255, 170, 0),
    HoleState.COOLDOWN: (110, 110, 110),
}
_GREY = (128, 128, 128)
_TAP_SHOWN_S = 0.4


class _Labels:
    """Text drawn on a filled box, once per (text, colours)."""

    def __init__(self, size: int = 15, limit: int = 2048) -> None:
        self._font = None
        try:
            from PIL import ImageFont

            for path in _FONTS:
                if path.is_file():
                    try:
                        self._font = ImageFont.truetype(str(path), size)
                        break
                    except OSError:
                        continue
        except ImportError:
            pass
        self._limit = limit
        self._cache: OrderedDict[tuple[str, tuple[int, int, int], tuple[int, int, int]], np.ndarray] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, text: str, fill: tuple[int, int, int], ink: tuple[int, int, int]) -> np.ndarray:
        key = (text, fill, ink)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
        label = self._make(text, fill, ink)
        with self._lock:
            self._cache[key] = label
            while len(self._cache) > self._limit:
                self._cache.popitem(last=False)
        return label

    def _make(self, text: str, fill: tuple[int, int, int], ink: tuple[int, int, int]) -> np.ndarray:
        pad = 2
        if self._font is None:  # no font for Chinese: what OpenCV can write
            ascii_text = text.encode("ascii", "replace").decode("ascii")
            (width, height), base = cv2.getTextSize(ascii_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            label = np.full((height + base + 2 * pad, width + 2 * pad, 3), fill, np.uint8)
            cv2.putText(label, ascii_text, (pad, pad + height), cv2.FONT_HERSHEY_SIMPLEX, 0.45, ink, 1, cv2.LINE_AA)
            return label
        from PIL import Image, ImageDraw

        left, top, right, bottom = self._font.getbbox(text)
        image = Image.new("RGB", (right - left + 2 * pad, bottom - top + 2 * pad), fill[::-1])
        ImageDraw.Draw(image).text((pad - left, pad - top), text, font=self._font, fill=ink[::-1])
        return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


_LABELS = _Labels()


def _paste(image: np.ndarray, label: np.ndarray, x: int, y: int) -> None:
    """label with its top left at (x, y), cut at the edges."""
    height, width = image.shape[:2]
    lh, lw = label.shape[:2]
    x, y = min(max(x, 0), max(width - lw, 0)), min(max(y, 0), max(height - lh, 0))
    image[y:y + min(lh, height - y), x:x + min(lw, width - x)] = label[:min(lh, height - y), :min(lw, width - x)]


def render(image: np.ndarray, *, detections: Sequence[Detection], names: Mapping[int, str],
           roles: Mapping[int, ClassRole], holes: Holes | None, slots: Sequence[SlotView],
           taps: Sequence[tuple[float, float, float]], now: float) -> np.ndarray:
    """A copy of image (BGR) with everything drawn. taps: (x, y as fractions, when) of recent taps."""
    out = image.copy()
    height, width = out.shape[:2]
    if holes is not None and holes.aspect_matches(width, height):
        radius = max(4, int(holes.radius * height))
        for view in slots:
            if view.slot < 0 or view.slot >= len(holes.points):
                continue
            hole = holes.points[view.slot]
            centre = (int(hole.x * width), int(hole.y * height))
            color = STATE_COLORS[view.state]
            cv2.circle(out, centre, radius, color, 1 if view.state is HoleState.EMPTY else 3, cv2.LINE_AA)
            text = f"{view.slot + 1}" + (f" ×{view.clicks}" if view.clicks else "")
            label = _LABELS.get(text, color, (0, 0, 0) if view.state in (HoleState.CONFIRMED, HoleState.EMPTY) else (255, 255, 255))
            _paste(out, label, centre[0] - label.shape[1] // 2, centre[1] + radius - label.shape[0] // 2)
    boss = next((view for view in slots if view.slot == BOSS_SLOT), None)
    for found in detections:
        role = roles.get(found.class_id, ClassRole.IGNORE)
        x1, y1 = int(found.x1 * width), int(found.y1 * height)
        x2, y2 = int(found.x2 * width), int(found.y2 * height)
        if role in TARGET_ROLES or role in KILL_ROLES:
            fill, ink = class_color_bgr(found.class_id), class_text_color_bgr(found.class_id)
            cv2.rectangle(out, (x1, y1), (x2, y2), fill, 2)
        else:  # not followed: thin and grey
            fill, ink = _GREY, (255, 255, 255)
            cv2.rectangle(out, (x1, y1), (x2, y2), fill, 1)
        name = names.get(found.class_id, str(found.class_id))
        if role is ClassRole.BOSS and boss is not None and boss.clicks:
            name = f"{name} ×{boss.clicks}"
        label = _LABELS.get(f"{name} {found.confidence:.2f}", fill, ink)
        _paste(out, label, x1, y1 - label.shape[0])
    for x, y, at in taps:
        if now - at <= _TAP_SHOWN_S:
            cv2.drawMarker(out, (int(x * width), int(y * height)), (255, 255, 255), cv2.MARKER_CROSS, 26, 3)
            cv2.drawMarker(out, (int(x * width), int(y * height)), (0, 0, 255), cv2.MARKER_CROSS, 22, 1)
    return out


def encode_jpeg(image: np.ndarray, quality: int = 70) -> bytes:
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return data.tobytes()
