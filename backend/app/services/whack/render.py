"""预览：一帧画面，上面画有洞、正在使用的大怪位置、检测结果、游戏控件
被读成的内容（倍率、余额、其他玩家的倍率）以及最近的点击。

标签是中文，OpenCV 无法书写：每个标签用 Pillow 绘制一次并保存为一张小
图像，因此一帧只需几次小的复制，而不必把整张图来回转换。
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
from app.services.whack.config import DRAGON_HEAD, Holes
from app.services.whack.tracker import BOSS_SLOT, DRAGON_SLOT, EFFECT_ROLES, TARGET_ROLES, SlotView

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
    HoleState.BEATEN: (200, 60, 170),
    HoleState.ENDED: (255, 170, 0),
    HoleState.COOLDOWN: (110, 110, 110),
}
_GREY = (128, 128, 128)
_READ = (90, 200, 90)  # 已读取的控件
_TAP_SHOWN_S = 0.4


class _Labels:
    """画在填充框上的文字，每个 (text, colours) 一次。"""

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
        if self._font is None:  # 没有中文字体：用 OpenCV 能写的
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
    """label，其左上角在 (x, y)，在边缘处截断。"""
    height, width = image.shape[:2]
    lh, lw = label.shape[:2]
    x, y = min(max(x, 0), max(width - lw, 0)), min(max(y, 0), max(height - lh, 0))
    image[y:y + min(lh, height - y), x:x + min(lw, width - x)] = label[:min(lh, height - y), :min(lw, width - x)]


def _ink(state: HoleState) -> tuple[int, int, int]:
    return (0, 0, 0) if state in (HoleState.CONFIRMED, HoleState.EMPTY) else (255, 255, 255)


def render(image: np.ndarray, *, detections: Sequence[Detection], names: Mapping[int, str],
           roles: Mapping[int, ClassRole], holes: Holes | None, slots: Sequence[SlotView],
           taps: Sequence[tuple[float, float, float]], now: float, reward_showing: bool = False,
           reward_due: bool = False, flow_text: str | None = None,
           controls: Sequence[tuple[tuple[float, float, float, float], str, bool]] = (),
           stake_text: str | None = None) -> np.ndarray:
    """image（BGR）的副本，画上所有内容。taps：最近点击的 (x, y 比例, 时间)；flow_text：
    正在运行的流程在做什么；controls：读取到的游戏控件，每个为（比例表示的框、它
    显示的内容、是否可信）；stake_text：正在进行的倍率更改在做什么。reward_showing、reward_due：
    点击为什么停着（奖励页在屏幕上；我们点过的大怪被打倒了，在等它的奖励）。"""
    out = image.copy()
    height, width = out.shape[:2]
    if holes is not None and holes.aspect_matches(width, height):
        radius = max(4, int(holes.radius * height))
        # 正在使用的大怪位置：把它的洞连起来，以及那里站着什么
        for view in slots:
            members = [holes.points[hole] for hole in view.holes if 0 <= hole < len(holes.points)]
            if view.slot >= 0 or not members or view.state is HoleState.EMPTY:
                continue
            color = STATE_COLORS[view.state]
            corners = np.array([(int(p.x * width), int(p.y * height)) for p in members], np.int32)
            cv2.polylines(out, [corners], True, color, 3, cv2.LINE_AA)
            text = "大怪 " + "·".join(str(hole + 1) for hole in view.holes)
            text += " 已打倒" if view.state is HoleState.BEATEN else (f" ×{view.clicks}" if view.clicks else "")
            label = _LABELS.get(text, color, _ink(view.state))
            cx, cy = int(corners[:, 0].mean()), int(corners[:, 1].mean())
            _paste(out, label, cx - label.shape[1] // 2, cy - label.shape[0] // 2)
        for view in slots:
            if view.slot < 0 or view.slot >= len(holes.points):
                continue
            hole = holes.points[view.slot]
            centre = (int(hole.x * width), int(hole.y * height))
            color = STATE_COLORS[view.state]
            cv2.circle(out, centre, radius, color, 1 if view.state is HoleState.EMPTY else 3, cv2.LINE_AA)
            text = f"{view.slot + 1}" + (f" ×{view.clicks}" if view.clicks else "")
            label = _LABELS.get(text, color, _ink(view.state))
            _paste(out, label, centre[0] - label.shape[1] // 2, centre[1] + radius - label.shape[0] // 2)
    boss = next((view for view in slots if view.slot == BOSS_SLOT), None)
    dragon = next((view for view in slots if view.slot == DRAGON_SLOT), None)
    for found in detections:
        role = roles.get(found.class_id, ClassRole.IGNORE)
        x1, y1 = int(found.x1 * width), int(found.y1 * height)
        x2, y2 = int(found.x2 * width), int(found.y2 * height)
        if role in TARGET_ROLES or role in EFFECT_ROLES:
            fill, ink = class_color_bgr(found.class_id), class_text_color_bgr(found.class_id)
            cv2.rectangle(out, (x1, y1), (x2, y2), fill, 2)
        else:  # 未被跟踪：细且灰
            fill, ink = _GREY, (255, 255, 255)
            cv2.rectangle(out, (x1, y1), (x2, y2), fill, 1)
        name = names.get(found.class_id, str(found.class_id))
        if name == DRAGON_HEAD:  # 龙头在它自己的槽位里，不占大怪位置
            if role in TARGET_ROLES and dragon is not None and dragon.clicks:
                name = f"{name} ×{dragon.clicks}"
        elif role is ClassRole.BOSS and boss is not None and boss.clicks:  # 没有大怪位置：唯一的大怪槽位
            name = f"{name} ×{boss.clicks}"
        label = _LABELS.get(f"{name} {found.confidence:.2f}", fill, ink)
        _paste(out, label, x1, y1 - label.shape[0])
    for (x1, y1, x2, y2), text, sure in controls:
        fill, ink = (_READ, (0, 0, 0)) if sure else (_GREY, (255, 255, 255))
        corner = (int(x1 * width), int(y1 * height))
        cv2.rectangle(out, corner, (int(x2 * width), int(y2 * height)), fill, 1)
        label = _LABELS.get(text, fill, ink)
        _paste(out, label, corner[0], corner[1] - label.shape[0])
    top = 8
    if reward_showing or reward_due:
        text = "奖励出现中：屏幕点不了，暂停点击" if reward_showing else "大怪被打倒，等它的奖励：暂停点击"
        label = _LABELS.get(text, (0, 0, 200), (255, 255, 255))
        _paste(out, label, 8, top)
        top += label.shape[0] + 4
    if flow_text:
        label = _LABELS.get(flow_text, (150, 70, 20), (255, 255, 255))
        _paste(out, label, 8, top)
        top += label.shape[0] + 4
    if stake_text:
        _paste(out, _LABELS.get(stake_text, (20, 110, 150), (255, 255, 255)), 8, top)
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
