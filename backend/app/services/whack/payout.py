"""结算页上的数字：我们打倒一只大怪赢了多少金币，以及由此得出的倍数。

打倒狮子、牛魔王、火焰鸟或腾蛇之后，奖励页的最后是「奖励结算」：一块牌子上写着赢得的金币。数字
从 0 滚到最终值再停住；狮子的小游戏期间牌子上是累计到目前的数。赢得的金币 ÷ 打倒它时的倍率，就是
这只大怪的倍数（赔率）。白熊和龙龟的奖励后面没有结算页：奖励过去之后，左下角头像旁边冒出一块小牌子
（「白熊龙龟结算」），写着赢了多少，数字不滚。读法一样，只是只认金色的字（gold）：牌子就在余额上面，
框稍大一点、偏下一点就会框进余额的白字，白字也能排成一个像样的数。模型不认识这一类时读不到，按配置里
的默认倍数记（plain_payout）。在 12-11 标注的 78 帧这种牌子上，76 帧读对，剩下 2 帧是刚冒出来时太小，
读不出。

读法不用模型，和 hud.py 读倍率是同一个思路。在模型给出的「奖励结算」框里，按「红和绿里较小的那个」
分割：金色、淡黄的数字两者都高，红、蓝、绿、黑的底板都低。取连通块，找出大小一致、排成一行的那些，
每块和 payout_digits.json 里的数字比对（由 scripts/whack_payout_digits.py 从标注过的帧里裁出）。
各种结算页（腾蛇的蓝牌子、火焰鸟的红牌子、牛魔王的绶带、狮子的黑牌子）用的是同一种字体，只是大小
不同，所以每块先缩放到同一个尺寸再比。

框里别的金色东西（标题、边框、金币）不能被读成数字，游戏自己的数字（左上角的奖池、底部的倍率和
余额）也不能。所以一个读数要满足：至少四位；千位的逗号在该在的地方（跨过逗号的空隙更宽，别处的
空隙都窄）；不以 0 开头；位于框的左右正中。框几乎占满整个画面时（金币雨：牌子已经缩小或消失，
框里却有游戏自己的数字）不读。在标注过的 253 帧「奖励结算」上，牌子上四位以上的数全部读对，
滚动中的也一样；没有牌子的帧什么都读不出。

数字被挡住一位只会读成更小的数，滚动中的数也都比最终值小，所以一只大怪赢了多少，取奖励页期间
停住过的读数里最大的那个（PayoutWatch）。

这里的东西都没有自己的线程或 I/O：

    Amounts       读一帧：框里写着的数
    PayoutWatch   一只大怪的奖励页期间的各次读数 → 它赢了多少
    payout_of     赢得的金币和倍率 → 倍数；不像话的（比如把倍率本身读成了奖励）不算
    bonus_payout_of  随机奖励（钥匙）的宝库开出的金币和倍率 → 倍数

随机奖励（钥匙）的宝库开奖后面也是「奖励结算」，写着宝库开出多少，读法一样。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

Box = tuple[float, float, float, float]  # x1, y1, x2, y2，以帧的比例表示

PAYOUT_DIGITS_FILE = Path(__file__).with_name("payout_digits.json")
GLYPH = (20, 30)  # 每个数位在比较之前都缩放到这个 width × height

_MAX_BOX = 0.85  # 框的宽或高占画面的比例超过这么多：金币雨，不是牌子，不读
_MIN_TALL = 12  # 像素：更矮的块不是能读的数位
_DIGIT_WIDE = (0.15, 1.0)  # 占它自身高度的比例：更窄的是边框的一条边，更宽的是连在一起的东西
_SAME_SIZE = 0.15  # 占数位高度的比例：一行里各数位的高度、上下位置相差不超过这么多
# 相邻两个数位之间的空隙，以数位高度计。实测：普通的 0.07–0.13，跨过逗号的 0.33–0.47
_PLAIN_GAP = 0.22
_COMMA_GAP = (0.25, 0.60)
_MIN_DIGITS = 4  # 奖励至少是倍率的几十倍；更短的「数」多半是金币的碎片或游戏自己的小数字
_MAX_DIGITS = 9
_CENTRED = 0.12  # 占框宽度的比例：数字的中心离框的中心不超过这么多
_ASPECT_WEIGHT = 0.5  # 一个块是它相关性最好的那个数字，减去宽高比相差每单位的这么多（见 hud.py）
_SURE = 0.6  # 一个数里最没把握的数位至少这么确定，否则就是没读到

# 只用于头像旁的牌子（「白熊龙龟结算」）：一行数位的像素里，(红绿里较小的 − 蓝) ÷ 红绿里较小的，中位数至少
# 这么多才算金色的字。牌子就在余额旁边，框稍大一点、偏下一点就会框进余额的白字，白字也能排成一个像样的数。
# 实测（12-11 的录制）：牌子上的数最低 0.59（正在淡出的那帧），通常约 0.8；「奖励结算」的 222 帧最低 0.47；
# 余额的白字最高 0.27
_GOLD = 0.4

_HOLD_S = 0.3  # 同一个数连续读到这么久才算停住：滚动中的数每帧都在变
_HOLD_READS = 3  # ……并且至少读到这么多次
# 倍数在这个范围之外的不算：规则里大怪的倍数是几十到一千多，范围外的多半是读错了，或倍率不对
PAYOUT_RANGE = (5.0, 5000.0)


def _lit(crop: np.ndarray) -> np.ndarray:
    """红和绿里较小的那个：金色、淡黄和白色都高；红、蓝、绿、黑的底板都低。"""
    return np.minimum(crop[:, :, 1], crop[:, :, 2])


def golden(crop: np.ndarray, mask: np.ndarray, row: Sequence[tuple[int, int, int, int]]) -> float:
    """一行数位有多「金」：它们在掩膜里的像素上，(红绿里较小的 − 蓝) ÷ 红绿里较小的，取中位数。金色的字
    约 0.8，白字接近 0。"""
    parts = []
    for x, y, w, h in row:
        lit = mask[y:y + h, x:x + w] > 0
        parts.append(crop[y:y + h, x:x + w][lit])
    pixels = np.concatenate(parts).astype(np.float32) if parts else np.empty((0, 3), np.float32)
    if not len(pixels):
        return 0.0
    low = np.maximum(np.minimum(pixels[:, 1], pixels[:, 2]), 1.0)
    return float(np.median((low - pixels[:, 0]) / low))


def _rows(boxes: Sequence[tuple[int, int, int, int]]) -> list[list[tuple[int, int, int, int]]]:
    """大小和上下位置一致的块组成的行（每行从左到右），从最高的块所在的行开始。"""
    rows: list[list[tuple[int, int, int, int]]] = []
    left = sorted(boxes, key=lambda box: -box[3])
    while left:
        _, top, _, tall = left[0]
        middle = top + tall / 2
        row = [box for box in left
               if abs(box[3] - tall) <= _SAME_SIZE * tall and abs(box[1] + box[3] / 2 - middle) <= _SAME_SIZE * tall]
        left = [box for box in left if box not in row]
        rows.append(sorted(row))
    return rows


class Amounts:
    """读结算页上的数字。整个进程一个：读取只是查表。"""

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
        self._digits = [str(digit) for digit, _, _ in templates]

    @classmethod
    def load(cls, path: Path = PAYOUT_DIGITS_FILE) -> Amounts:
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
    def crop(image: np.ndarray, box: Box) -> tuple[np.ndarray, int, int] | None:
        """box 在帧里的那一块，以及它左上角的像素位置；框太小、不在帧里或几乎占满画面时为 None。"""
        height, width = image.shape[:2]
        if image.ndim != 3 or box[2] - box[0] > _MAX_BOX or box[3] - box[1] > _MAX_BOX:
            return None
        x1, y1 = max(int(round(box[0] * width)), 0), max(int(round(box[1] * height)), 0)
        x2, y2 = min(int(round(box[2] * width)), width), min(int(round(box[3] * height)), height)
        if x2 - x1 < 3 * _MIN_TALL or y2 - y1 < _MIN_TALL:
            return None
        return image[y1:y2, x1:x2], x1, y1

    @staticmethod
    def lines(crop: np.ndarray) -> tuple[np.ndarray, list[list[tuple[int, int, int, int]]]]:
        """这一块里亮色块的掩膜，以及其中排成行的块（每块为 left、top、width、height），每行从左到右。"""
        _, mask = cv2.threshold(_lit(crop), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        height, width = mask.shape
        boxes = [(x, y, w, h) for x, y, w, h, _ in stats[1:count].tolist()
                 if h >= _MIN_TALL and x > 0 and y > 0 and x + w < width and y + h < height
                 and _DIGIT_WIDE[0] * h <= w <= _DIGIT_WIDE[1] * h]
        return mask, _rows(boxes)

    @staticmethod
    def glyph(mask: np.ndarray, box: tuple[int, int, int, int]) -> tuple[float, np.ndarray]:
        """一个块：它的 width / height，和它缩放到 GLYPH 尺寸的图像（值在 0..1）。"""
        x, y, w, h = box
        picture = cv2.resize(mask[y:y + h, x:x + w], GLYPH, interpolation=cv2.INTER_AREA)
        return w / h, picture.astype(np.float32) / 255.0

    def _digit(self, aspect: float, picture: np.ndarray) -> tuple[str, float] | None:
        vector = picture.reshape(-1)
        total = float(vector.sum())
        spread = float(vector @ vector) - total * total / vector.size
        if spread <= 1e-9:
            return None
        # 用 einsum，不用 @：见 hud.py
        scores = (np.einsum("ij,j->i", self._matrix, vector) / math.sqrt(spread)
                  - _ASPECT_WEIGHT * np.abs(self._aspects - aspect))
        best = int(scores.argmax())
        return self._digits[best], float(scores[best])

    @staticmethod
    def spaced(row: Sequence[tuple[int, int, int, int]], width: int) -> bool:
        """这一行排得像牌子上的一个数：四位以上，位于宽为 width 的框的左右正中，千位的逗号在该在的
        地方（跨过逗号的空隙宽，别处的都窄）。"""
        if not _MIN_DIGITS <= len(row) <= _MAX_DIGITS:
            return False
        if abs((row[0][0] + row[-1][0] + row[-1][2]) / 2 - width / 2) > _CENTRED * width:
            return False
        tall = sorted(box[3] for box in row)[len(row) // 2]
        for index, (box, after) in enumerate(zip(row, row[1:], strict=False)):
            gap = (after[0] - (box[0] + box[2])) / tall
            if (len(row) - 1 - index) % 3 == 0:  # 这两个数位之间隔着逗号
                if not _COMMA_GAP[0] <= gap <= _COMMA_GAP[1]:
                    return False
            elif gap > _PLAIN_GAP:
                return False
        return True

    def _number(self, mask: np.ndarray, row: Sequence[tuple[int, int, int, int]]) -> int | None:
        """这一行写着的数；有一个数位认不出，或者它以 0 开头时为 None。"""
        text = ""
        for box in row:
            read = self._digit(*self.glyph(mask, box))
            if read is None or read[1] < _SURE:
                return None
            text += read[0]
        return None if text[0] == "0" else int(text)

    def read(self, image: np.ndarray, box: Box, *, gold: bool = False) -> int | None:
        """帧里「奖励结算」的框中写着的金币数；读不到时为 None。gold：只认金色的字（读头像旁的牌子时，
        挡掉框进来的余额）。"""
        cut = self.crop(image, box)
        if cut is None:
            return None
        crop = cut[0]
        mask, rows = self.lines(crop)
        found: list[tuple[int, int, int]] = []  # (位数, 数位高度, 读数)
        for row in rows:
            if not self.spaced(row, crop.shape[1]):
                continue
            if gold and golden(crop, mask, row) < _GOLD:
                continue
            number = self._number(mask, row)
            if number is not None:
                found.append((len(row), row[0][3], number))
        # 牌子上的数比框里别的数（飘着的小数字）位数多、字也大
        return max(found)[2] if found else None


@dataclass(slots=True)
class PayoutWatch:
    """一只大怪（uid）的奖励页期间读到的数。它赢了多少（amount）是停住过的读数里最大的：滚动中的数
    每帧都在变，被挡住一位的数只会更小。"""

    uid: int
    amount: int | None = None
    reads: int = 0  # 一共读到过多少次数字
    _value: int | None = None  # 正在连续读到的那个数
    _since: float = 0.0
    _count: int = 0

    def see(self, t: float, value: int) -> None:
        """t 时刻的帧里读到了 value。"""
        self.reads += 1
        if value != self._value:
            self._value, self._since, self._count = value, t, 0
        self._count += 1
        if (self._count >= _HOLD_READS and t - self._since >= _HOLD_S
                and (self.amount is None or value > self.amount)):
            self.amount = value


def payout_of(amount: int | None, stake: int | None) -> float | None:
    """赢得的金币 ÷ 倍率：这只大怪的倍数。哪个不知道，或者结果不像话（PAYOUT_RANGE 之外）时为 None。"""
    if amount is None or not stake or stake <= 0:
        return None
    value = amount / stake
    return round(value, 2) if PAYOUT_RANGE[0] <= value <= PAYOUT_RANGE[1] else None


def bonus_payout_of(amount: int | None, stake: int | None) -> float | None:
    """宝库开出的金币 ÷ 倍率：这次随机奖励的倍数。规则里小奖 50 倍、大奖 100 倍，巨奖是奖池的一成，没有上限，
    所以不像大怪那样卡范围。哪个不知道时为 None。"""
    if amount is None or not stake or stake <= 0:
        return None
    return round(amount / stake, 2)
