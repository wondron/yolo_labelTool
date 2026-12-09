"""倍率、余额和别的玩家：游戏自身的控件所说的内容，从帧中读取，以及由此得出的结果。

一次点击的花费（倍率：100 … 200,000）写在桌子底部中央的一个框里。
框两侧各有一个箭头，分别把倍率降一档或升一档（无处可去的那个是灰色的）；点击
这个框会打开一排六个按钮，每个倍率一个。我们的金币（余额）写在左下角。桌上的另一个
玩家在左边缘或右边缘有一张卡片，卡片下方是他使用的倍率。

这些都是深色底上的亮色数字，位置总是相同：读取它们不需要模型。
在它的框内，数字按亮度分割出来（Otsu），它的各个数位是那些较高的连通块，
每个数位都与 digits.json 中的数字比对（由
scripts/whack_hud_digits.py 从录制的帧中裁出）。没有显示数字的框会自己表明这一点：对比度太低（屏幕
在大怪的奖励下变暗，期间它的控件不可用）、不是数字的块，或
游戏中不存在的数字。

被部分遮住的数字不能被读成更小的数字：「1,000」被遮住一个零就会是「100」，
被当作便宜的点击会花费十倍。一次击杀所给的金币飞入余额时，上面写着它们的
数额，因此那里确实会发生这种情况。所以倍率和余额的读取
是严格的：它们的数位在同一行，大小相同，彼此间隔均匀（逗号使
一个间隔变长，缺少一个数位使它变为两倍长），并且数字位于其框的中央，
任一端缺少一个数位都会使它偏移。在 1280 × 800 桌子的 980 帧录制画面上，每个
倍率、每个玩家和每个面板都读取正确，没有内容的地方没有读出任何东西，被金币
遮住一半的 13 个余额全部被拒绝。

这里有三样东西，它们都没有自己的线程或 I/O：

    Hud        控件在哪里，以帧的比例表示：默认是 1280 × 800 的桌子，
               数据目录中的 hud.json 会替换它（另一种形状的屏幕上它们在别处）
    Digits     读取一帧：Reading(stake, balance, seats, panel)
    HudState   把到目前为止各帧的读取结果变成可以信赖的内容：我们使用的倍率
               （连续两次读到相同）、桌上还有谁（座位一旦有数字就立即算被占用，只有在
               其下方一段时间没有数字之后才算空闲）、余额

以及规则：倍率应该是多少（wanted：桌上有别人时或
无法判断时用低倍率，没有大怪在场时用低倍率，独自一人且有大怪可打时
在余额允许的范围内用大怪倍率），以及在游戏显示的倍率下可以点击什么（tappable）。
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger("whack")

STAKES = (100, 1_000, 10_000, 50_000, 100_000, 200_000)
LOWEST = STAKES[0]

Rect = tuple[float, float, float, float]  # x1, y1, x2, y2，以帧的比例表示
Point = tuple[float, float]

DIGITS_FILE = Path(__file__).with_name("digits.json")
GLYPH = (16, 24)  # 每个数字在比较之前都缩放到这个 width × height

_MIN_CONTRAST = 55.0  # 数字至少比其底色亮这么多（满 255）；变暗的屏幕则不是
_MIN_AREA = 6  # 像素：更小的块是斑点
_MIN_TALL = 0.35  # 占框的比例：一个数字中最高的块至少这么高
_DIGIT_TALL = 0.72  # 占最高块的比例：更矮的是逗号和斑点
_DIGIT_WIDE = (0.12, 1.1)  # 占它自身高度的比例：更窄或更宽的是数字周围边框的一条边
_MAX_DIGITS = 9
# 严格读取时，一个数字是一行大小相同、间距均匀、位于框中央的数位
_SAME_TALL = 0.2  # 占中间数位高度的比例：各数位的高度相差不超过这么多 ……
_SAME_ROW = 0.2  # …… 顶部位置也一样
# 从一个数位的右边缘到下一个数位的右边缘，以数位高度计：通常 0.65–0.75，跨过逗号时最多 1.18；
# 中间缺一个数位时至少 1.29
_MAX_STEP = 1.25
_CENTRED = 0.025  # 占框宽度的比例：数字的中心离框的中心这么近（实测：在 0.007 以内）
# 一个块是它相关性最好的那个数字，减去它宽高比相差每单位的这么多（1
# 很窄，单凭形状说明不了多少）
_ASPECT_WEIGHT = 0.5
_SURE = 0.62  # 一个数字中最不确定的数位至少这么确定，否则就是没有读到
_SURE_BALANCE = 0.70  # 那里可能是任何数字，因此没有别的东西能发现读错的数位


# -- 控件的位置 ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Hud:
    """控件的位置，以测量时所在帧的比例表示。倍率的框和
    余额的框把数字放在中间（左右方向），并为更长的数字留有空间。"""

    frame_width: int
    frame_height: int
    stake: Rect  # 框中的数字；点击它的中间会打开面板
    down: Point  # 到下一个更低倍率的箭头
    up: Point
    panel: tuple[Rect, ...]  # 面板按钮上的数字，最低倍率在前：每个倍率一个
    balance: Rect
    seats: tuple[Rect, ...]  # 其他每位玩家卡片下的倍率

    def aspect_matches(self, width: int, height: int, tolerance: float = 0.03) -> bool:
        if width <= 0 or height <= 0:
            return False
        ours = self.frame_width / self.frame_height
        return abs(width / height - ours) <= tolerance * ours

    def to_json(self) -> dict[str, Any]:
        return {
            "frame_width": self.frame_width, "frame_height": self.frame_height,
            "stake": list(self.stake), "down": list(self.down), "up": list(self.up),
            "panel": [list(rect) for rect in self.panel], "balance": list(self.balance),
            "seats": [list(rect) for rect in self.seats],
        }


def middle(rect: Rect) -> Point:
    return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2


def _pixels(width: int, height: int, x1: float, y1: float, x2: float, y2: float) -> Rect:
    return x1 / width, y1 / height, x2 / width, y2 / height


def _default_hud() -> Hud:
    """1280 × 800 平板显示的桌面（在它的一段录制上测量）。"""
    width, height = 1280, 800
    return Hud(
        frame_width=width, frame_height=height,
        stake=_pixels(width, height, 566, 720, 716, 763),
        down=(520 / width, 741 / height), up=(760 / width, 741 / height),
        panel=tuple(_pixels(width, height, x - 43, 644, x + 43, 676) for x in (350, 466, 582, 698, 814, 930)),
        balance=_pixels(width, height, 186, 726, 355, 764),
        seats=(_pixels(width, height, 28, 446, 103, 470), _pixels(width, height, 1184, 446, 1259, 470)),
    )


DEFAULT_HUD = _default_hud()


def _rect(value: Any) -> Rect:
    x1, y1, x2, y2 = (float(v) for v in value)
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise ValueError(f"not a box inside the frame: {value!r}")
    return x1, y1, x2, y2


def _point(value: Any) -> Point:
    x, y = (float(v) for v in value)
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError(f"not a point inside the frame: {value!r}")
    return x, y


def hud_from_json(data: Any) -> Hud | None:
    """从解析后的 hud.json 得到的布局；它不是布局时为 None。"""
    try:
        hud = Hud(
            frame_width=int(data["frame_width"]), frame_height=int(data["frame_height"]),
            stake=_rect(data["stake"]), down=_point(data["down"]), up=_point(data["up"]),
            panel=tuple(_rect(rect) for rect in data["panel"]), balance=_rect(data["balance"]),
            seats=tuple(_rect(rect) for rect in data["seats"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning("hud.json is not a layout of the controls: %s", exc)
        return None
    if hud.frame_width <= 0 or hud.frame_height <= 0 or len(hud.panel) not in (0, len(STAKES)) or len(hud.seats) > 8:
        logger.warning("hud.json is not a layout of the controls: a frame size, %d panel buttons or none, at most "
                       "8 seats", len(STAKES))
        return None
    return hud


# -- 读取一帧 -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reading:
    """一帧显示的内容。None：那里读不到数字。"""

    stake: int | None
    balance: int | None
    seats: tuple[int | None, ...]  # 每个座位上玩家的倍率；None：没人，或无法读取
    panel: bool | None = None  # 倍率按钮那一行是打开的；None：未查看


class Digits:
    """读取控件上的数字。整个进程一个：读取只是查表。"""

    def __init__(self, templates: Sequence[tuple[str, float, np.ndarray]]) -> None:
        """templates：（数字、它被截取的那块的 width / height、它的 GLYPH 尺寸图像，值在 0..1）。"""
        if not templates:
            raise ValueError("no digit templates")
        rows = []
        for _, _, picture in templates:
            row = np.asarray(picture, np.float32).reshape(-1)
            row = row - row.mean()
            norm = float(np.linalg.norm(row))
            rows.append(row / norm if norm > 0 else row)
        self._matrix = np.stack(rows)  # 每个模板一行：零均值，长度为 1
        self._aspects = np.array([aspect for _, aspect, _ in templates], np.float32)
        self._values = np.array([int(digit) for digit, _, _ in templates], np.int64)

    @classmethod
    def load(cls, path: Path = DIGITS_FILE) -> Digits:
        data = json.loads(path.read_text(encoding="utf-8"))
        width, height = data["size"]
        if (width, height) != GLYPH:
            raise ValueError(f"{path.name} holds digits of {width} × {height}, not {GLYPH[0]} × {GLYPH[1]}")
        templates = []
        for entry in data["templates"]:
            rows = entry["rows"]
            if len(rows) != height or any(len(row) != width for row in rows):
                raise ValueError(f"{path.name}: a picture of digit {entry['digit']} is not {width} × {height}")
            picture = np.array([[int(char) for char in row] for row in rows], np.float32) / 9.0
            templates.append((str(entry["digit"]), float(entry["aspect"]), picture))
        return cls(templates)

    @staticmethod
    def pieces(image: np.ndarray, rect: Rect, *, strict: bool = False) -> list[tuple[float, np.ndarray]]:
        """rect 内亮色数字的各个数位，从左到右：每个为（width / height、GLYPH 尺寸图像，
        值在 0..1）。框中没有数字时为空；strict：框中显示的不是位于框中央的一个
        完整数字时也为空。"""
        height, width = image.shape[:2]
        x1, y1 = int(round(rect[0] * width)), int(round(rect[1] * height))
        x2, y2 = int(round(rect[2] * width)), int(round(rect[3] * height))
        crop = image[max(y1, 0):y2, max(x1, 0):x2]
        if crop.shape[0] < 4 or crop.shape[1] < 4:
            return []
        if crop.ndim == 3:  # 蓝、绿、红中最亮的那个：金色数字和白色数字都适用
            value = np.maximum(np.maximum(crop[:, :, 0], crop[:, :, 1]), crop[:, :, 2])
        else:
            value = np.ascontiguousarray(crop)
        _, mask = cv2.threshold(value, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        lit = int(cv2.countNonZero(mask))
        if lit == 0 or lit == mask.size:
            return []
        bright = cv2.mean(value, mask)[0]
        if bright - (float(value.sum()) - bright * lit) / (mask.size - lit) < _MIN_CONTRAST:
            return []
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        # 除背景外每个块的 left、top、width、height、area，从左到右
        boxes = sorted(box for box in stats[1:count].tolist() if box[4] >= _MIN_AREA)
        if not boxes:
            return []
        tall = max(box[3] for box in boxes)
        if tall < _MIN_TALL * crop.shape[0]:
            return []
        kept = [(x, y, w, h) for x, y, w, h, _ in boxes
                if h >= _DIGIT_TALL * tall and _DIGIT_WIDE[0] * h <= w <= _DIGIT_WIDE[1] * h]
        if not kept:
            return []
        if strict:
            heights = sorted(h for _, _, _, h in kept)
            size = heights[len(heights) // 2]
            tops = [y for _, y, _, _ in kept]
            rights = [x + w for x, _, w, _ in kept]
            if (heights[-1] - heights[0] > _SAME_TALL * size or max(tops) - min(tops) > _SAME_ROW * size
                    or any(b - a > _MAX_STEP * size for a, b in zip(rights, rights[1:], strict=False))
                    or abs((kept[0][0] + rights[-1]) / 2 - crop.shape[1] / 2) > _CENTRED * crop.shape[1]):
                return []
        out: list[tuple[float, np.ndarray]] = []
        for x, y, w, h in kept:
            picture = cv2.resize(mask[y:y + h, x:x + w], GLYPH, interpolation=cv2.INTER_AREA)
            out.append((w / h, picture.astype(np.float32) / 255.0))
        return out

    def number(self, image: np.ndarray, rect: Rect, *, sure: float = _SURE, strict: bool = False) -> int | None:
        """rect 内写着的数字；那里读不到时为 None。"""
        pieces = self.pieces(image, rect, strict=strict)
        if not pieces or len(pieces) > _MAX_DIGITS:
            return None
        number = 0
        for aspect, picture in pieces:
            vector = picture.reshape(-1)
            # 与每个模板的相关性。它们的行是零均值的，因此块自身的均值
            # 在乘积中抵消，只有它的长度需要均值。用 einsum，不用 @：BLAS 为这么小的
            # 乘积启动的线程，代价是乘积本身的二十倍
            total = float(vector.sum())
            spread = float(vector @ vector) - total * total / vector.size
            if spread <= 1e-9:
                return None
            scores = (np.einsum("ij,j->i", self._matrix, vector) / math.sqrt(spread)
                      - _ASPECT_WEIGHT * np.abs(self._aspects - aspect))
            best = int(scores.argmax())
            if scores[best] < sure:
                return None
            number = number * 10 + int(self._values[best])
        return number

    def stake_in(self, image: np.ndarray, rect: Rect, *, strict: bool = False) -> int | None:
        """rect 内写着的倍率；那里的内容不是倍率时为 None。"""
        number = self.number(image, rect, strict=strict)
        return number if number in STAKES else None

    def read(self, image: np.ndarray, hud: Hud, *, panel: bool = False) -> Reading:
        """这一帧显示的内容。面板的六个按钮只在被要求时才查看：除了
        通过面板更改倍率，没有别的地方需要它们。"""
        opened: bool | None = None
        if panel:
            opened = bool(hud.panel) and all(
                self.number(image, rect) == stake for rect, stake in zip(hud.panel, STAKES, strict=True))
        # 座位不做严格读取：那里要避免的错误是漏掉有人，而卡片下的任何倍率
        # 都说明那里坐着人
        return Reading(
            stake=self.stake_in(image, hud.stake, strict=True),
            balance=self.number(image, hud.balance, sure=_SURE_BALANCE, strict=True),
            seats=tuple(self.stake_in(image, rect) for rect in hud.seats),
            panel=opened,
        )


# -- 可以信赖的内容 -----------------------------------------------------------------------

_STAKE_FRAMES = 2  # 点击控件之后，连续这么多帧显示同一个倍率时它才算数
# 没人要求的倍率（没有点击过控件）需要更多帧：采信一个并非
# 那里是会损失真金币的那个错误
_STAKE_FRAMES_UNASKED = 5
_EXPECT_S = 2.0  # 在点击控件被要求之后这么长时间的一次倍率更改
_STAKE_FRESH_S = 2.0  # 超过这么久没看到的倍率不可信：有东西遮住了控件
_BALANCE_FRAMES = 2  # 连续这么多帧显示同一个余额时它才算数（它的数字会滚动）
# 数位比之前少的余额，更常见的是被遮住一半的数字，而不是金币丢失：
# 只有这么长时间没有读到更长的数字时它才算数
_BALANCE_SHRINK_S = 1.5
_BALANCE_FRESH_S = 60.0  # 读到太久之前的余额，对现在能负担什么没有说明力
_SEAT_IN_S = 0.3  # 卡片下的数字持续这么久：那里坐着人
_SEAT_OUT_S = 2.0  # 这么久都没有，且期间控件一直可见：没人坐
_STEADY_S = 0.3  # 控件不间断地可见这么久：座位显示的内容可以信赖


@dataclass(slots=True)
class _Seat:
    taken: bool | None = None  # None：还不知道
    since: float | None = None  # 从何时起帧显示的内容与 `taken` 相反（未知时：任何内容）
    showing: bool | None = None  # 从那时起它们显示的内容
    stake: int | None = None  # 那里最后读到的倍率


@dataclass(slots=True)
class HudState:
    """到目前为止各帧的读数，整理成可以信赖的内容。每帧按顺序调用一次 update()；
    其他一切只读取。"""

    stake: int | None = None  # 我们使用的倍率；None：未知（从未读到，或之后点击过控件）
    t_stake: float = -math.inf  # 某一帧最后显示它的时间
    shown: int | None = None  # 最新一帧显示的倍率；None：没有（控件不可见）
    balance: int | None = None
    t_balance: float = -math.inf
    _candidate: int | None = None
    _candidate_frames: int = 0
    _hold: tuple[int, float] | None = None  # (stake, until)：在那之前不再采信那个倍率
    _expect_until: float = -math.inf  # 点击过控件：在那之前，另一个倍率才是所要求的
    _balance_candidate: int | None = None
    _balance_frames: int = 0
    _short_since: float | None = None  # 从何时起读到的余额数位比我们依据的那个少
    _seats: list[_Seat] = field(default_factory=list)  # 布局的每个座位一个，从第一帧起
    _read: bool = False  # 自什么都不知道以来读取过一帧
    _steady_since: float | None = None  # 从何时起每一帧都显示控件

    @property
    def seen(self) -> bool:
        """最新一帧显示了倍率：控件可见且有效。"""
        return self.shown is not None

    def reset(self) -> None:
        """不再知道任何东西（控件不在布局所说的位置：另一个屏幕）。"""
        self.stake, self.t_stake, self.shown = None, -math.inf, None
        self.balance, self.t_balance = None, -math.inf
        self._candidate, self._candidate_frames, self._hold, self._expect_until = None, 0, None, -math.inf
        self._balance_candidate, self._balance_frames, self._short_since = None, 0, None
        self._seats, self._read, self._steady_since = [], False, None

    def forget(self) -> None:
        """倍率现在可能已是另一个（屏幕上做了别的事）：在重新读取之前
        它是未知的。"""
        self.stake, self._candidate, self._candidate_frames, self._hold = None, None, 0, None

    def touched(self, t: float, settle_s: float) -> None:
        """在 t 点击了一个会更改倍率的控件。在帧再次显示倍率之前倍率未知；
        之前那里显示的那个在 settle_s 过去之前不被采信，因为点击
        之后紧接着的帧可能仍然显示它，尽管点击已经生效。（在重新读取之前
        又点击了一次：第一次点击之前那里显示的那个。）"""
        stood = self.stake if self.stake is not None else (self._hold[0] if self._hold is not None else None)
        self._hold = (stood, t + settle_s) if stood is not None else None
        self.stake, self._candidate, self._candidate_frames = None, None, 0
        self._expect_until = t + _EXPECT_S

    def update(self, t: float, reading: Reading) -> None:
        self.shown = reading.stake
        if reading.stake is None:
            self._candidate, self._candidate_frames = None, 0
            self._steady_since = None
        else:
            if self._steady_since is None:
                self._steady_since = t
            if reading.stake == self._candidate:
                self._candidate_frames += 1
            else:
                self._candidate, self._candidate_frames = reading.stake, 1
            if reading.stake == self.stake:
                self.t_stake = t
            else:
                held = self._hold is not None and self._hold[0] == reading.stake and t < self._hold[1]
                needed = _STAKE_FRAMES if t < self._expect_until else _STAKE_FRAMES_UNASKED
                if self._candidate_frames >= needed and not held:
                    self.stake, self.t_stake, self._hold = reading.stake, t, None
        self._update_balance(t, reading.balance)
        self._read = True
        if len(self._seats) != len(reading.seats):
            self._seats = [_Seat() for _ in reading.seats]
        if not self.seen:
            # 控件不可见（奖励使屏幕变暗）：卡片下的空框说明不了什么
            for seat in self._seats:
                seat.since = seat.showing = None
            return
        for seat, shown in zip(self._seats, reading.seats, strict=True):
            there = shown is not None
            if there:
                seat.stake = shown
            if there == seat.taken:
                seat.since = seat.showing = None
                continue
            if seat.showing != there or seat.since is None:
                seat.since, seat.showing = t, there
            if t - seat.since >= (_SEAT_IN_S if there else _SEAT_OUT_S):
                seat.taken, seat.since, seat.showing = there, None, None
                if not there:
                    seat.stake = None

    def _update_balance(self, t: float, shown: int | None) -> None:
        if shown is None:
            self._balance_candidate, self._balance_frames = None, 0
            return
        if shown == self._balance_candidate:
            self._balance_frames += 1
        else:
            self._balance_candidate, self._balance_frames = shown, 1
        if self.balance is not None and len(str(shown)) < len(str(self.balance)):
            if self._short_since is None:
                self._short_since = t
            if t - self._short_since < _BALANCE_SHRINK_S:
                return
        else:
            self._short_since = None
        if self._balance_frames >= _BALANCE_FRAMES:
            self.balance, self.t_balance, self._short_since = shown, t, None

    def stake_at(self, t: float) -> int | None:
        """我们使用的倍率，以在 t 可以信赖的程度为准：未知、上次看到
        太久之前，或最新一帧显示了另一个倍率（两者中是哪一个，再过几帧
        就会知道）时为 None。"""
        if self.stake is None or t - self.t_stake > _STAKE_FRESH_S:
            return None
        return self.stake if self.shown is None or self.shown == self.stake else None

    @property
    def others(self) -> int | None:
        """桌上坐着多少其他玩家；None：（还）不知道。（没有座位的布局：不找
        任何人，也不计数。）"""
        if not self._read:
            return None
        taken = sum(1 for seat in self._seats if seat.taken)
        if taken or all(seat.taken is False for seat in self._seats):
            return taken
        return None

    def alone(self, t: float) -> bool | None:
        """桌上没有别人；None：未知。只有在控件已经可见一会儿时才知道：
        奖励遮住屏幕期间可能有人坐下了。"""
        others = self.others
        if others is None:
            return None
        if others:
            return False
        if self._steady_since is None or t - self._steady_since < _STEADY_S:
            return None
        return True

    def seat_stakes(self) -> list[int | None]:
        """每个座位上玩家的倍率；None：那里没人（或还不知道）。"""
        return [seat.stake if seat.taken else None for seat in self._seats]

    def balance_at(self, t: float) -> int | None:
        """余额，除非它是太久之前读到的而不可信赖。"""
        return self.balance if t - self.t_balance <= _BALANCE_FRESH_S else None


# -- 倍率应该是多少 --------------------------------------------------------------------

_KEEP_SHARE = 0.8  # 已经设置的倍率，在余额是设置它所需要的这么多比例时继续保留


def affordable(highest: int, lowest: int, balance: int | None, bankroll: int, *, have: int | None = None) -> int:
    """从低到高、余额允许的最高倍率：一次点击最多可以花费
    balance / bankroll。已经在使用的倍率会多保留一会儿（低至它的 _KEEP_SHARE），
    这样刚好在边缘的余额不会来回切换。没有余额：最低档。"""
    if balance is None:
        return lowest
    best = lowest
    for stake in STAKES:
        if not lowest < stake <= highest:
            continue
        need = stake * bankroll
        if balance >= need or (stake == have and balance >= need * _KEEP_SHARE):
            best = stake
    return best


# 倍率为何应该是它所应该的（页面把这些转成文字）
OFF = "off"  # 自动倍率已关闭
MISFIT = "misfit"  # 控件不在布局所说的位置：另一种形状的屏幕
IDLE = "idle"  # 没有在点击
OTHERS = "others"  # 桌上有别人：最低档
UNSURE = "unsure"  # 桌上有谁还不知道：最低档
QUIET = "quiet"  # 独自一人，没有大怪可打：最低档
BOSS = "boss"  # 独自一人，有大怪可打：大怪倍率
POOR = "poor"  # 独自一人，有大怪可打，但余额不允许更高（或无法读取）
REASONS = (OFF, MISFIT, IDLE, OTHERS, UNSURE, QUIET, BOSS, POOR)


def wanted(state: HudState, t: float, *, low: int, boss: int, bankroll: int, boss_up: bool) -> tuple[int, str]:
    """现在应使用的倍率，以及原因。"""
    alone = state.alone(t)
    if alone is None:
        return low, UNSURE
    if not alone:
        return low, OTHERS
    if not boss_up:
        return low, QUIET
    best = affordable(boss, low, state.balance_at(t), bankroll, have=state.stake)
    return best, BOSS if best > low or boss <= low else POOR


# 在我们使用的倍率下可以点击什么
ALL = "all"
BOSSES = "bosses"
NOTHING = "nothing"


def tappable(have: int | None, want: int, low: int) -> str:
    """游戏显示倍率 `have` 且 `want` 是应使用的倍率时，可以点击什么：不高于低倍率时
    任何东西都可以，高于低倍率时只点大怪（小怪花费多于收益），
    高于想要的倍率时或倍率未知时什么都不点。"""
    if have is None:
        return NOTHING
    if have <= low:
        return ALL
    return BOSSES if have <= want else NOTHING
