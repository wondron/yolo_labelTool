"""内存中的打地鼠游戏，供引擎和 API 使用：它持续输出帧，并对点击作出反应。

FakeGame 是一个 Controller：地鼠按脚本在洞中出现，落在地鼠身上的一次点击消耗它的一次可承受次数，
没有剩余次数的地鼠倒下，片刻之后它的击杀特效（小怪打掉）显示在它所在的位置；
被打倒的大怪在它所站的位置显示它的「X打掉」，然后在中央大大地显示它的奖励（「X奖励」）；
没有被打掉的动物在它的存活时长之后回去（除非脚本另有说明，否则为 LIFETIME）。
「龙」的横幅按 banners 里的时间出来；龙头（类别 DRAGON_HEAD 的 Spawn）在 DRAGON_HEAD_BOX，被打掉后没有
「打掉」和奖励，紧接着就是「奖励结算」。
点击门（如果有）会离开房间：房间里的一切都消失，下一个房间加载期间屏幕什么都不显示，
然后下一个房间的脚本从那时起开始播放（切换房间，供流程使用）。
GameDetector 扮演模型：对一帧，它回答游戏在该帧中显示的内容（帧号
写在它的最初几个像素里）。

有 Table 时，游戏还有它自己的控件，像真实游戏那样画在每一帧中（深色底上的
亮色数字）：两侧各有一个箭头的倍率以及点击它打开的面板、余额，
以及每个其他玩家卡片下方的倍率。点击箭头和面板会设置倍率；屏幕上有
奖励时，控件变暗且不可用。
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.clients.controller import Controller, ControllerError, Frame, FrameSlot, TapTiming
from app.clients.detector import Detection
from app.services.whack.config import DEFAULT_BOSS_WAITS_MS, DEFAULT_HOLES, Holes
from app.services.whack.hud import DIGITS_FILE, STAKES, YI, Hud, Rect
from app.services.whack.payout import PAYOUT_DIGITS_FILE

# 与真实模型中一样
NAMES = {0: "老鼠", 1: "鼹鼠", 2: "小狗", 8: "白熊", 10: "狮子", 14: "龙", 15: "小怪打掉", 16: "小怪被抢",
         17: "狮子打掉", 18: "狮子奖励", 19: "白熊被抢", 20: "白熊奖励", 29: "白熊打掉", 30: "钥匙奖励"}
MOUSE, MOLE, DOG, BEAR, LION, DRAGON = 0, 1, 2, 8, 10, 14
KNOCKED, STOLEN = 15, 16  # 小怪的击杀特效：我们的，别人的
LION_HIT, LION_REWARD, BEAR_STOLEN, BEAR_REWARD, BEAR_HIT = 17, 18, 19, 20, 29
KEY = 30  # 随机出现的奖励道具
# 认识「奖励结算」的模型还有这几个类别（NAMES 是不认识它的那种模型）。龙龟和白熊的奖励后面没有结算
TURTLE, TURTLE_HIT, TURTLE_REWARD, SETTLEMENT = 9, 21, 22, 31
SETTLED_NAMES = {**NAMES, TURTLE: "龙龟", TURTLE_HIT: "龙龟打掉", TURTLE_REWARD: "龙龟奖励", SETTLEMENT: "奖励结算"}
# 还认识「白熊龙龟结算」的模型：白熊、龙龟的奖励过后，左下角头像旁边写着它赢了多少的小牌子
PLAQUE = 32
PLAQUE_NAMES = {**SETTLED_NAMES, PLAQUE: "白熊龙龟结算"}
# 还认识「龙头」的模型：横幅（「龙」）之后进场的龙身上要打的地方。它没有自己的「打掉」「奖励」，打掉后直接是结算
DRAGON_HEAD = 33
DRAGON_NAMES = {**PLAQUE_NAMES, DRAGON_HEAD: "龙头"}
BOSS_EFFECTS = {LION: (LION_HIT, LION_REWARD), BEAR: (BEAR_HIT, BEAR_REWARD)}
COVERS = (LION_REWARD, BEAR_REWARD, KEY, SETTLEMENT)  # 在屏幕上：它是暗的，不接受点击
FRAME = (1280, 592)

# DEFAULT_HOLES 的每个位置上站着的大怪（左：洞 1·4·5，中：2·5·6，右：3·6·7），按槽位
BOSS_BOXES = {
    -2: (0.22, 0.22, 0.44, 0.58),
    -3: (0.39, 0.22, 0.61, 0.58),
    -4: (0.57, 0.22, 0.79, 0.58),
}
REWARD_BOX = (0.25, 0.30, 0.75, 0.95)  # 大，在中间，无论大怪站在哪里
SETTLE_BOX = (0.27, 0.20, 0.73, 0.72)  # 「奖励结算」的牌子：标题在上，写着赢了多少的底板在下
PLAQUE_BOX = (0.13, 0.68, 0.29, 0.84)  # 「白熊龙龟结算」：左下角头像旁边（12-11 标注的录制里差不多在这）
DRAGON_HEAD_BOX = (0.40, 0.08, 0.60, 0.40)  # 「龙头」：画面中间偏上，不在哪个洞、哪个大怪位置上
BANNER_BOX = (0.40, 0.38, 0.62, 0.68)  # 「龙」（强敌来袭的横幅）：画面中间
LIFETIME = 4.0  # 没人打掉时动物在场上停留多久


def _table_hud() -> Hud:
    """真实 1280 × 800 桌面的控件上移到 FRAME 尺寸的帧中：在最低的洞下面，那里
    没有对动物的点击会落下。"""
    width, height = FRAME

    def box(x1: float, y1: float, x2: float, y2: float) -> Rect:
        return x1 / width, y1 / height, x2 / width, y2 / height

    return Hud(
        frame_width=width, frame_height=height,
        stake=box(566, 512, 716, 555), down=(520 / width, 533 / height), up=(760 / width, 533 / height),
        panel=tuple(box(x - 43, 456, x + 43, 488) for x in (350, 466, 582, 698, 814, 930)),
        balance=box(186, 518, 355, 556),
        seats=(box(28, 238, 103, 262), box(1184, 238, 1259, 262)),
    )


TABLE_HUD = _table_hud()


class _Glyphs:
    """读取器认识的数字（digits.json），用来写数字。"""

    def __init__(self) -> None:
        self._pictures: dict[str, tuple[float, np.ndarray]] = {}
        for entry in json.loads(DIGITS_FILE.read_text(encoding="utf-8"))["templates"]:
            picture = np.array([[int(char) for char in row] for row in entry["rows"]], np.float32) / 9.0
            self._pictures.setdefault(str(entry["digit"]), (float(entry["aspect"]), picture))

    def stamp(self, digit: str, tall: int) -> np.ndarray:
        """高 `tall` 像素的数字：亮的地方为 True。"""
        aspect, picture = self._pictures[digit]
        wide = max(2, round(tall * aspect))
        return cv2.resize(picture, (wide, tall), interpolation=cv2.INTER_LINEAR) > 0.5


_GLYPHS: _Glyphs | None = None


def draw_number(image: np.ndarray, rect: Rect, text: str, *, tall: float = 0.56, bright: int = 255,
                shift: int = 0, skip: Sequence[int] = ()) -> None:
    """text（数字、逗号、小数点，过 1 亿的余额末尾的「亿」）像游戏写它的数字那样写入 rect：居中，数字
    高为框的 `tall`；「亿」比数字高一些，上下各探出一点（像游戏里那样）。「·」是游戏不会写的、半高处的一个点。
    shift：向右偏离中心的像素；skip：被遮住的数位（从 0 开始数，「亿」也算一位），保持暗色。"""
    global _GLYPHS
    if _GLYPHS is None:
        _GLYPHS = _Glyphs()
    height, width = image.shape[:2]
    x1, y1 = round(rect[0] * width), round(rect[1] * height)
    x2, y2 = round(rect[2] * width), round(rect[3] * height)
    size = max(8, round((y2 - y1) * tall))
    gap = max(2, round(size * 0.1))
    yi = round(size * 1.2)  # 「亿」的高：游戏里约 28 像素，数字约 23
    pieces: list[np.ndarray | str] = []  # 字符串：逗号或点
    for char in text:
        pieces.append(char if char in ",.·" else _GLYPHS.stamp(char, yi if char == YI else size))
    comma = (max(2, round(size * 0.25)), max(2, round(size * 0.45)))  # 游戏里约 5–6 × 10–11 像素，数字高约 23
    dot = max(2, round(size * 0.2))
    total = sum((comma[0] if piece == "," else dot) if isinstance(piece, str) else piece.shape[1] for piece in pieces)
    total += gap * (len(pieces) - 1)
    x = round((x1 + x2) / 2 - total / 2) + shift
    top = round((y1 + y2) / 2 - size / 2)
    digit = 0
    for piece in pieces:
        if isinstance(piece, str):
            if piece == ",":
                image[top + size - comma[1] + 2:top + size + 2, x:x + comma[0]] = bright
                x += comma[0] + gap
            else:
                low = top + size if piece == "." else top + (size + dot) // 2
                image[low - dot:low, x:x + dot] = bright
                x += dot + gap
            continue
        if digit not in skip:
            up = top - (piece.shape[0] - size) // 2  # 「亿」上下各探出一点；数字正好在这一行
            image[up:up + piece.shape[0], x:x + piece.shape[1]][piece] = bright
        digit += 1
        x += piece.shape[1] + gap


_AMOUNT_GLYPHS: dict[str, tuple[float, np.ndarray]] | None = None
GOLD = (60, 200, 255)  # 蓝、绿、红：结算牌子上数字的颜色
WHITE, CREAM = (255, 255, 255), (190, 235, 250)  # 游戏自己的数字（余额）的颜色
PLATES = {"red": (30, 20, 150), "blue": (200, 110, 40), "green": (40, 120, 30), "black": (14, 14, 14)}


def amount_rect(box: Rect) -> Rect:
    """「奖励结算」的框里写着数的那块底板：框的下面一半，两边各缩进一点。"""
    x1, y1, x2, y2 = box
    return (x1 + 0.06 * (x2 - x1), y1 + 0.5 * (y2 - y1), x2 - 0.06 * (x2 - x1), y2 - 0.04 * (y2 - y1))


def draw_amount(image: np.ndarray, box: Rect, amount: int | str, *, plate: str = "red", tall: float = 0.2,
                shift: float = 0.0, skip: Sequence[int] = (), title: bool = False,
                color: tuple[int, int, int] = GOLD) -> None:
    """像游戏那样在 box（「奖励结算」的框）里画出结算牌子：下半部分是一块底板，中间是金色的 amount
    （带千位的逗号），数位高为框高的 `tall`。amount 也可以是写好的文字（数字和逗号）。shift：数字向右
    偏离正中多少（框宽的比例）；skip：被挡住的数位（从 0 开始数），不画；title：底板上方再画一行
    标题那样的金色方块；color：数字的颜色（蓝、绿、红）。"""
    global _AMOUNT_GLYPHS
    if _AMOUNT_GLYPHS is None:
        _AMOUNT_GLYPHS = {}
        for entry in json.loads(PAYOUT_DIGITS_FILE.read_text(encoding="utf-8"))["templates"]:
            picture = np.array([[int(char) for char in row] for row in entry["rows"]], np.float32) / 9.0
            _AMOUNT_GLYPHS.setdefault(str(entry["digit"]), (float(entry["aspect"]), picture))
    height, width = image.shape[:2]
    x1, y1, x2, y2 = box
    px1, py1, px2, py2 = amount_rect(box)
    image[round(py1 * height):round(py2 * height), round(px1 * width):round(px2 * width)] = PLATES[plate]
    size = max(12, round((y2 - y1) * height * tall))
    if title:  # 四个方块：大小和数位差不多，但不是数字
        side, top = size, round(y1 * height + 0.12 * (y2 - y1) * height)
        left = round((x1 + x2) / 2 * width - 2.3 * side)
        for index in range(4):
            x = left + round(index * 1.2 * side)
            image[top:top + side, x:x + side] = GOLD
            image[top + side // 3:top + 2 * side // 3, x + side // 3:x + 2 * side // 3] = (0, 0, 0)
    text = f"{amount:,}" if isinstance(amount, int) else amount
    gap, comma = max(1, round(size * 0.1)), (max(2, round(size * 0.14)), max(3, round(size * 0.28)))
    pieces: list[np.ndarray | None] = []  # None：逗号
    for char in text:
        if char == ",":
            pieces.append(None)
        else:
            aspect, picture = _AMOUNT_GLYPHS[char]
            pieces.append(cv2.resize(picture, (max(2, round(size * aspect)), size), interpolation=cv2.INTER_LINEAR) > 0.5)
    total = sum(comma[0] if piece is None else piece.shape[1] for piece in pieces) + gap * (len(pieces) - 1)
    x = round((px1 + px2) / 2 * width - total / 2 + shift * (x2 - x1) * width)
    top = round((py1 + py2) / 2 * height - size / 2)
    digit = 0
    for piece in pieces:
        if piece is None:
            image[top + size - comma[1] + 2:top + size + 2, x:x + comma[0]] = color
            x += comma[0] + gap
            continue
        if digit not in skip:
            image[top:top + size, x:x + piece.shape[1]][piece] = color
        digit += 1
        x += piece.shape[1] + gap


@dataclass(slots=True)
class Table:
    """游戏自己的控件：它们显示什么，以及它们如何接受点击。"""

    hud: Hud = TABLE_HUD
    stake: int = STAKES[0]  # 现在一次点击的花费
    balance: int | None = 843_000
    charge: bool = False  # 落在动物上的点击从余额里扣掉一个倍率
    seats: list[int | None] = field(default_factory=lambda: [None, None])  # 每个座位上玩家的倍率
    hidden: bool = False  # 控件什么都不显示（别的东西在前面），也不接受点击
    # 余额不画出来，照样扣钱：像点得快时余额的数字一直在变，读不出两帧一样的（12-14 第 69 场那样）
    balance_hidden: bool = False
    arrows_dead: bool = False  # 点击箭头没有任何变化
    panel_dead: bool = False  # 点击倍率不会打开面板
    panel_stays: bool = False  # 选择倍率之后面板保持打开：点击倍率会关闭它
    lag: float = 0.0  # 写出的倍率比设置的倍率晚这么多才跟上
    panel_open: bool = False
    shown: int | None = None  # 写出的倍率；None：设置的那个
    pending: tuple[float, int] | None = None  # (when, 从那时起写出的倍率)
    taps: list[str] = field(default_factory=list)  # 控件接受的点击：按下、抬起、框，或选择的倍率

    def set(self, stake: int, now: float) -> None:
        if self.lag > 0:
            if self.shown is None:
                self.shown = self.stake
            self.pending = (now + self.lag, stake)
        self.stake = stake

    def written(self, now: float) -> int:
        if self.pending is not None and now >= self.pending[0]:
            self.shown, self.pending = self.pending[1], None
        if self.shown is not None and self.pending is None:
            self.shown = None
        return self.stake if self.shown is None else self.shown

    def tap(self, fx: float, fy: float, now: float) -> bool:
        """在 (fx, fy) 的一次点击：落在控件上时为 True。"""
        hud = self.hud

        def near(point: tuple[float, float]) -> bool:
            return abs(fx - point[0]) <= 0.02 and abs(fy - point[1]) <= 0.03

        def inside(rect: Rect) -> bool:
            return rect[0] <= fx <= rect[2] and rect[1] <= fy <= rect[3]

        index = STAKES.index(self.stake)
        if near(hud.down) or near(hud.up):
            up = near(hud.up)
            self.taps.append("up" if up else "down")
            step = index + (1 if up else -1)
            if not self.arrows_dead and 0 <= step < len(STAKES):
                self.set(STAKES[step], now)
            return True
        if inside(hud.stake):
            self.taps.append("box")
            if self.panel_open:
                self.panel_open = False
            elif not self.panel_dead:
                self.panel_open = True
            return True
        if self.panel_open:
            for rect, stake in zip(hud.panel, STAKES, strict=True):
                if inside(rect):
                    self.taps.append(str(stake))
                    self.set(stake, now)
                    self.panel_open = self.panel_stays
                    return True
        return False

    def draw(self, image: np.ndarray, now: float, *, dim: bool) -> None:
        if self.hidden:
            return
        bright = 40 if dim else 255
        hud = self.hud
        draw_number(image, hud.stake, f"{self.written(now):,}", bright=bright)
        if self.balance is not None and not self.balance_hidden:
            draw_number(image, hud.balance, f"{self.balance:,}", bright=bright)
        for rect, stake in zip(hud.seats, self.seats, strict=False):
            if stake is not None:
                draw_number(image, rect, f"{stake:,}", bright=bright)
        if self.panel_open:
            for rect, stake in zip(hud.panel, STAKES, strict=True):
                draw_number(image, rect, f"{stake:,}", bright=bright)


def mole_box(holes: Holes, hole: int, *, width: float = 0.1, height: float = 0.28) -> tuple[float, float, float, float]:
    """站在洞里的地鼠：它的框的底部中央在洞上。"""
    point = holes.points[hole]
    return (point.x - width / 2, point.y - height, point.x + width / 2, point.y)


def effect_box(box: tuple[float, float, float, float], *, width: float = 0.04, height: float = 0.05) -> tuple[float, float, float, float]:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)


def detection(class_id: int, box: tuple[float, float, float, float], confidence: float = 0.9) -> Detection:
    return Detection(class_id, confidence, *box)


@dataclass(frozen=True, slots=True)
class Spawn:
    at: float  # 游戏开始后的秒数
    hole: int  # 大怪：它的位置（-2 左，-3 中，-4 右；-1 也是中）
    class_id: int
    hits: int
    lifetime: float = LIFETIME


@dataclass(slots=True)
class _Animal:
    spawn: Spawn
    box: tuple[float, float, float, float]
    born: float
    hits: int
    taps: int = 0
    gone_at: float | None = None  # 已经被打倒（或到了出场时长），还照原样站到这时候（FakeGame.linger）：点它不扣钱


@dataclass(slots=True)
class _Effect:
    class_id: int
    box: tuple[float, float, float, float]
    start: float
    end: float
    amount: int | None = None  # 结算牌子：最后停在多少（前面一段从 0 滚上来）
    rolls: bool = True  # False：数不滚，一出来就是 amount（「白熊龙龟结算」）

    def written(self, now: float) -> int:
        """结算牌子现在写着的数：前四成的时间从 0 滚到 amount，之后停住。"""
        assert self.amount is not None
        if not self.rolls:
            return self.amount
        share = (now - self.start) / (0.4 * (self.end - self.start))
        return self.amount if share >= 1 else int(self.amount * max(share, 0.0))


@dataclass(slots=True)
class Kill:
    class_id: int
    taps: int


@dataclass(slots=True)
class FakeGame(Controller):
    script: list[Spawn]
    holes: Holes = DEFAULT_HOLES
    size: tuple[int, int] = (320, 148)  # DEFAULT_HOLES 的帧的形状，更小
    fps: float = 30.0
    effect_delay: float = 0.3
    effect_length: float = 0.5
    hit_length: float = 0.5  # 大怪的「X打掉」在它所站的位置
    reward_delay: float = 0.3  # 然后这么长时间什么都没有
    reward_length: float = 0.8
    # 大怪被打倒、或者到了出场时长以后，还照原样在画面上站这么久才不见（「X打掉」从它不见时算起）：这段时间落在它
    # 身上的点击游戏不收钱，记在 free 里
    linger: float = 0.0
    # 奖励后面有「奖励结算」的大怪：类别 → 牌子上最后停在多少金币。奖励消失后隔 settle_delay 出来，
    # 显示 settle_length（没列出的大怪没有结算页，像白熊）
    settlements: dict[int, int] = field(default_factory=dict)
    settle_delay: float = 0.1
    settle_length: float = 1.5
    # 奖励后面没有结算页的大怪（白熊、龙龟）：类别 → 左下角「白熊龙龟结算」上写着的金币。奖励消失后隔
    # plaque_delay 出来，显示 plaque_length；它不挡画面，数也不滚
    plaques: dict[int, int] = field(default_factory=dict)
    plaque_delay: float = 0.7
    plaque_length: float = 1.0
    # 随机奖励：(游戏开始后的秒数, 宝库开出多少)。那时钥匙在画面中间出现 key_length 秒（飞过和宝库开奖），
    # 隔 settle_delay 是写着开出多少的「奖励结算」
    keys: list[tuple[float, int]] = field(default_factory=list)
    key_length: float = 1.2
    # 「龙」的横幅：游戏开始后的秒数，各显示 banner_length 秒。龙头（类别 DRAGON_HEAD 的 Spawn）被打掉后隔
    # dragon_delay 就是「奖励结算」（settlements 里它那一类的金币；没列出时牌子上没有数），没有「打掉」和奖励
    banners: list[float] = field(default_factory=list)
    banner_length: float = 1.0
    dragon_delay: float = 0.1
    door: tuple[float, float, float, float] | None = None  # 这里的点击会进入下一个房间
    next_room: list[Spawn] = field(default_factory=list)  # 它的脚本，从它加载完成起
    loading: float = 0.2
    rooms: int = 0  # 剩下的房间
    table: Table | None = None  # 游戏自己的控件；None：它不画控件，只有一个价格
    costs: list[tuple[int, int]] = field(default_factory=list)  # 落在动物上的每次点击的 (class, stake)
    free: list[int] = field(default_factory=list)  # 落在已经倒下（linger）的大怪上、没收钱的每次点击的 class
    taps: list[tuple[float, float]] = field(default_factory=list)
    tapped_at: list[float] = field(default_factory=list)  # 每次点击的游戏时间
    swipes: list[tuple[float, float, float, float]] = field(default_factory=list)
    backs: int = 0
    kills: list[Kill] = field(default_factory=list)
    escapes: list[Kill] = field(default_factory=list)
    shown: dict[int, list[Detection]] = field(default_factory=dict)
    _slot: FrameSlot = field(default_factory=FrameSlot)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None
    _animals: list[_Animal] = field(default_factory=list)
    _effects: list[_Effect] = field(default_factory=list)
    _next: int = 0
    _next_key: int = 0
    _next_banner: int = 0
    _t0: float = 0.0
    _alive: bool = False

    def open(self) -> None:
        self._t0 = time.perf_counter()
        self._alive = True
        self._thread = threading.Thread(target=self._run, name="fake-game", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._alive = False
        self._slot.close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    @property
    def alive(self) -> bool:
        return self._alive

    def info(self) -> dict:
        width, height = self.size
        return {"serial": "fake", "name": "fake game", "width": width, "height": height}

    def grab(self, after_seq: int = 0, timeout: float = 0.0) -> Frame | None:
        return self._slot.wait(after_seq, timeout)

    @property
    def over(self) -> bool:
        with self._lock:
            return (self._next >= len(self.script) and self._next_key >= len(self.keys)
                    and self._next_banner >= len(self.banners) and not self._animals and not self._effects)

    def _box(self, spawn: Spawn) -> tuple[float, float, float, float]:
        if spawn.class_id == DRAGON_HEAD:
            return DRAGON_HEAD_BOX
        if spawn.hole < 0:
            return BOSS_BOXES.get(spawn.hole, BOSS_BOXES[-3])
        return mole_box(self.holes, spawn.hole)

    def _run(self) -> None:
        period, number = 1.0 / self.fps, 0
        width, height = self.size
        while not self._stop.is_set():
            now = time.perf_counter() - self._t0
            with self._lock:
                while self._next < len(self.script) and self.script[self._next].at <= now:
                    spawn = self.script[self._next]
                    self._animals.append(_Animal(spawn, self._box(spawn), now, spawn.hits))
                    self._next += 1
                while self._next_key < len(self.keys) and self.keys[self._next_key][0] <= now:
                    amount = self.keys[self._next_key][1]
                    self._effects.append(_Effect(KEY, REWARD_BOX, now, now + self.key_length))
                    at = now + self.key_length + self.settle_delay
                    self._effects.append(_Effect(SETTLEMENT, SETTLE_BOX, at, at + self.settle_length, amount))
                    self._next_key += 1
                while self._next_banner < len(self.banners) and self.banners[self._next_banner] <= now:
                    self._effects.append(_Effect(DRAGON, BANNER_BOX, now, now + self.banner_length))
                    self._next_banner += 1
                for animal in [a for a in self._animals if a.gone_at is not None and now >= a.gone_at]:
                    self._animals.remove(animal)
                for animal in [a for a in self._animals if a.gone_at is None and now - a.born >= a.spawn.lifetime]:
                    self.escapes.append(Kill(animal.spawn.class_id, animal.taps))
                    if self.linger > 0 and animal.spawn.hole < 0:
                        animal.gone_at = now + self.linger  # 退场的那一小段：还看得见，点了不收钱
                    else:
                        self._animals.remove(animal)
                self._effects = [e for e in self._effects if e.end > now]
                shown = [detection(a.spawn.class_id, a.box) for a in self._animals]
                shown += [detection(e.class_id, e.box, 0.8) for e in self._effects if e.start <= now]
                number += 1
                self.shown[number] = shown
                self.shown.pop(number - 300, None)
                image = np.zeros((height, width, 3), np.uint8)
                if self.table is not None:
                    self.table.draw(image, now, dim=self._covered(now))
                for effect in self._effects:
                    if effect.amount is not None and effect.start <= now:
                        draw_amount(image, effect.box, effect.written(now))
            image[0, 0] = (number & 0xFF, (number >> 8) & 0xFF, (number >> 16) & 0xFF)
            self._slot.publish(image, lambda raw: raw)
            self._stop.wait(period)

    def clock(self) -> float:
        """游戏时间：开始后的秒数，和 tapped_at 一样。"""
        return time.perf_counter() - self._t0

    def covered(self) -> bool:
        """奖励（或者它后面的结算页）现在在屏幕上。"""
        with self._lock:
            return self._covered(self.clock())

    def cover(self, seconds: float) -> float:
        """从现在起奖励道具（钥匙的宝库开奖）遮住屏幕 seconds 秒，后面不跟结算页：返回它走掉的游戏时间。"""
        with self._lock:
            now = self.clock()
            self._effects.append(_Effect(KEY, REWARD_BOX, now, now + seconds))
            return now + seconds

    def _covered(self, now: float) -> bool:
        """奖励在屏幕上（持锁）。"""
        return any(effect.class_id in COVERS and effect.start <= now < effect.end for effect in self._effects)

    def tap(self, x: float, y: float, *, width: int, height: int, press_s: float,
            abort: threading.Event | None = None) -> TapTiming:
        if not self._alive:
            raise ControllerError("设备已断开")
        t_down = time.perf_counter()
        fx, fy = x / width, y / height
        now = t_down - self._t0
        with self._lock:
            self.taps.append((fx, fy))
            self.tapped_at.append(now)
            door = self.door
            if door is not None and door[0] <= fx <= door[2] and door[1] <= fy <= door[3]:
                self._leave(now)
            table = self.table
            on_control = (table is not None and not table.hidden and not self._covered(now)
                          and table.tap(fx, fy, now))
            for animal in [] if on_control else self._animals:
                x1, y1, x2, y2 = animal.box
                if x1 <= fx <= x2 and y1 <= fy <= y2:
                    if animal.gone_at is not None:
                        self.free.append(animal.spawn.class_id)
                        break
                    if table is not None:
                        self.costs.append((animal.spawn.class_id, table.stake))
                        if table.charge and table.balance is not None:
                            table.balance -= table.stake
                    animal.taps += 1
                    animal.hits -= 1
                    if animal.hits <= 0:
                        self.kills.append(Kill(animal.spawn.class_id, animal.taps))
                        boss = BOSS_EFFECTS.get(animal.spawn.class_id)
                        if self.linger > 0 and boss is not None:
                            animal.gone_at = now + self.linger  # 倒下了还照原样站一会儿：特效从它不见时算起
                            now = animal.gone_at
                        else:
                            self._animals.remove(animal)
                        if animal.spawn.class_id == DRAGON_HEAD:  # 龙头：没有「打掉」和奖励，紧接着就是结算
                            at = now + self.dragon_delay
                            self._effects.append(_Effect(SETTLEMENT, SETTLE_BOX, at, at + self.settle_length,
                                                         self.settlements.get(DRAGON_HEAD)))
                        elif boss is None:
                            self._effects.append(_Effect(KNOCKED, effect_box(animal.box), now + self.effect_delay,
                                                         now + self.effect_delay + self.effect_length))
                        else:
                            hit, reward = boss
                            at = now + self.hit_length + self.reward_delay
                            self._effects.append(_Effect(hit, animal.box, now, now + self.hit_length))
                            self._effects.append(_Effect(reward, REWARD_BOX, at, at + self.reward_length))
                            amount = self.settlements.get(animal.spawn.class_id)
                            if amount is not None:
                                at += self.reward_length + self.settle_delay
                                self._effects.append(_Effect(SETTLEMENT, SETTLE_BOX, at, at + self.settle_length, amount))
                            amount = self.plaques.get(animal.spawn.class_id)
                            if amount is not None:
                                at += self.reward_length + self.plaque_delay
                                self._effects.append(_Effect(PLAQUE, PLAQUE_BOX, at, at + self.plaque_length, amount,
                                                             rolls=False))
                    break
        if press_s > 0:
            (abort or self._stop).wait(press_s)
        return TapTiming(t_down, time.perf_counter())

    def _leave(self, now: float) -> None:
        """穿过门：这个房间的动物和特效不会再被看到。"""
        self._animals.clear()
        self._effects.clear()
        self.script = [dataclasses.replace(spawn, at=now + self.loading + spawn.at)
                       for spawn in sorted(self.next_room, key=lambda spawn: spawn.at)]
        self._next, self.next_room = 0, []
        self.rooms += 1

    def swipe(self, x1: float, y1: float, x2: float, y2: float, *, width: int, height: int, duration_s: float,
              abort: threading.Event | None = None) -> TapTiming:
        if not self._alive:
            raise ControllerError("设备已断开")
        t_down = time.perf_counter()
        with self._lock:
            self.swipes.append((x1 / width, y1 / height, x2 / width, y2 / height))
        if duration_s > 0:
            (abort or self._stop).wait(duration_s)
        return TapTiming(t_down, time.perf_counter())

    def back(self) -> None:
        if not self._alive:
            raise ControllerError("设备已断开")
        with self._lock:
            self.backs += 1


class GameDetector:
    """由游戏扮演的模型：该帧显示的内容。twice：它在同一个框上还读成另一个类别、
    并且对那个更确定的类别（比如把站着的大怪读成它的「X打掉」）。"""

    device = "CPU"

    def __init__(self, game: FakeGame, names: dict[int, str] | None = None, twice: dict[int, int] | None = None) -> None:
        self.names = dict(names or NAMES)
        self._game = game
        self._twice = dict(twice or {})

    def detect(self, image: np.ndarray, confidence: float, classes) -> list[Detection]:
        b, g, r = (int(v) for v in image[0, 0])
        number = b | (g << 8) | (r << 16)
        with self._game._lock:
            shown = list(self._game.shown.get(number, []))
        misread = [dataclasses.replace(d, class_id=self._twice[d.class_id], confidence=0.95)
                   for d in shown if d.class_id in self._twice]
        return [d for d in shown + misread if d.confidence >= confidence and d.class_id in classes]


# 对测试来说足够快，足够严格以表示同样的意思
FAST_CONFIG = {
    "appear_frames": 2, "appear_ms": 40, "vanish_frames": 2, "vanish_ms": 70, "tap_interval_ms": 40,
    "hole_interval_ms": 150, "press_ms": 10, "cooldown_ms": 100, "effect_wait_ms": 900, "effect_lead_ms": 300,
    "scene_change_ms": 60, "stale_frame_ms": 1000, "max_frame_gap_ms": 1500, "preview_fps": 15,
    "class_life_ms": {NAMES[class_id]: int(LIFETIME * 1000) for class_id in (MOUSE, MOLE, DOG, BEAR, LION)},
    # 大怪一出来就点：出来后先等在 test_whack_stake.BossWaitCase 里单独测
    "class_wait_ms": dict.fromkeys(DEFAULT_BOSS_WAITS_MS, 0),
}
