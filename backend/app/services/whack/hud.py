"""倍率、余额和别的玩家: what the game's own controls say, read from the frame, and what follows from it.

What a tap costs (the stake, 倍率: 100 … 200,000) is written in a box at the bottom middle of the table.
An arrow on each side of the box goes one stake down or up (the one that leads nowhere is grey); a tap on
the box opens a row of six buttons, one per stake. Our coins (余额) are written at the bottom left. Another
player at the table has a card on the left or the right edge, with the stake they play at under it.

All of these are bright digits on a dark ground, always at the same place: no model is needed to read
them. Inside its box a number is cut out by brightness (Otsu), its digits are the tall connected pieces,
and each is matched against the digits of digits.json (cut from recorded frames by
scripts/whack_hud_digits.py). A box that shows no number says so by itself: too little contrast (the screen
goes dark under a boss's reward, and its controls are dead meanwhile), pieces that are no digits, or a
number the game does not have.

A number partly covered must not be read as a smaller one: 「1,000」 with a zero hidden would be 「100」, and
taps taken for cheap would cost ten times as much. The coins a kill pays fly into the balance with their
amount written across it, so this does happen there. The stake and the balance are therefore read
strictly: their digits stand in one row, are of one size, follow each other at an even step (a comma makes
one step longer, a digit missing makes it twice as long), and the number sits in the middle of its box,
which a digit missing at either end would shift. On the 980 recorded frames of the 1280 × 800 table every
stake, every player and every panel was read right, nothing was read where nothing was, and the 13 balances
half covered by coins were all turned away.

Three things live here, none of them with threads or I/O of their own:

    Hud        where the controls are, as fractions of the frame: the default is the 1280 × 800 table, and
               hud.json in the data directory replaces it (another shape of screen has them elsewhere)
    Digits     reads a frame: Reading(stake, balance, seats, panel)
    HudState   the readings of the frames so far made into what can be relied on: the stake we play at
               (read twice the same), who else is at the table (a seat is taken at once, and free only
               after a while without a number under it), the balance

and the rules: what the stake should be (wanted: the low one while somebody else is at the table or while
that is not known, the low one while no boss is up, and the boss stake, as far as the balance allows,
while we are alone and a boss is to be hit), and what may be tapped at the stake the game shows (tappable).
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

Rect = tuple[float, float, float, float]  # x1, y1, x2, y2 as fractions of the frame
Point = tuple[float, float]

DIGITS_FILE = Path(__file__).with_name("digits.json")
GLYPH = (16, 24)  # every digit is brought to this width × height before it is compared

_MIN_CONTRAST = 55.0  # digits are at least this much brighter than their ground (of 255); a dimmed screen is not
_MIN_AREA = 6  # pixels: smaller pieces are specks
_MIN_TALL = 0.35  # of the box: the tallest piece of a number is at least this tall
_DIGIT_TALL = 0.72  # of the tallest piece: shorter ones are commas and specks
_DIGIT_WIDE = (0.12, 1.1)  # of its own height: narrower or wider is a bar of the frame around the number
_MAX_DIGITS = 9
# Read strictly, a number is one row of digits of one size, evenly set, in the middle of its box
_SAME_TALL = 0.2  # of the middle digit's height: the digits differ no more than this in height …
_SAME_ROW = 0.2  # … and in where their tops are
# From one digit's right edge to the next one's, in digit heights: 0.65–0.75 as a rule, up to 1.18 across a
# comma; with a digit missing in between at least 1.29
_MAX_STEP = 1.25
_CENTRED = 0.025  # of the box's width: the number's middle is this near the box's (measured: within 0.007)
# A piece is the digit it correlates best with, less this much per unit its width-to-height differs (a 1
# is narrow, and its shape alone says little)
_ASPECT_WEIGHT = 0.5
_SURE = 0.62  # the least sure digit of a number is at least this sure, or nothing was read
_SURE_BALANCE = 0.70  # any number may stand there, so nothing else would catch a digit misread


# -- where the controls are ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Hud:
    """Where the controls are, as fractions of the frame they were measured on. The box of the stake and
    that of the balance have the number in their middle (left to right), with room for a longer one."""

    frame_width: int
    frame_height: int
    stake: Rect  # the number in the box; a tap in its middle opens the panel
    down: Point  # the arrow to the next lower stake
    up: Point
    panel: tuple[Rect, ...]  # the numbers on the panel's buttons, lowest stake first: one per stake
    balance: Rect
    seats: tuple[Rect, ...]  # the stake under each other player's card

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
    """The table as the 1280 × 800 tablet shows it (measured on a recording of it)."""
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
    """A layout from a parsed hud.json; None when it is not one."""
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


# -- reading a frame -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reading:
    """What one frame shows. None: no number could be read there."""

    stake: int | None
    balance: int | None
    seats: tuple[int | None, ...]  # the stake of the player in each seat; None: nobody, or not readable
    panel: bool | None = None  # the row of stake buttons is open; None: not looked at


class Digits:
    """Reads the numbers of the controls. One for the process: reading only looks things up."""

    def __init__(self, templates: Sequence[tuple[str, float, np.ndarray]]) -> None:
        """templates: (digit, width / height of the piece it was cut from, its GLYPH-sized picture in 0..1)."""
        if not templates:
            raise ValueError("no digit templates")
        rows = []
        for _, _, picture in templates:
            row = np.asarray(picture, np.float32).reshape(-1)
            row = row - row.mean()
            norm = float(np.linalg.norm(row))
            rows.append(row / norm if norm > 0 else row)
        self._matrix = np.stack(rows)  # one row per template: zero mean, length one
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
        """The digits of the bright number inside rect, left to right: (width / height, GLYPH-sized picture
        in 0..1) of each. Empty when the box shows no number; strict: also when what it shows is not one
        whole number in the middle of the box."""
        height, width = image.shape[:2]
        x1, y1 = int(round(rect[0] * width)), int(round(rect[1] * height))
        x2, y2 = int(round(rect[2] * width)), int(round(rect[3] * height))
        crop = image[max(y1, 0):y2, max(x1, 0):x2]
        if crop.shape[0] < 4 or crop.shape[1] < 4:
            return []
        if crop.ndim == 3:  # the brightest of blue, green and red: gold digits and white ones alike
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
        # left, top, width, height, area of every piece but the ground, left to right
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
        """The number written inside rect; None when none can be read there."""
        pieces = self.pieces(image, rect, strict=strict)
        if not pieces or len(pieces) > _MAX_DIGITS:
            return None
        number = 0
        for aspect, picture in pieces:
            vector = picture.reshape(-1)
            # The correlation with every template. Their rows have zero mean, so the piece's own mean drops
            # out of the products and only its length needs it. einsum, not @: the threads BLAS starts for a
            # product this small cost twenty times the product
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
        """A stake written inside rect; None when what stands there is none."""
        number = self.number(image, rect, strict=strict)
        return number if number in STAKES else None

    def read(self, image: np.ndarray, hud: Hud, *, panel: bool = False) -> Reading:
        """What the frame shows. The panel's six buttons are only looked at when asked for: nothing but a
        change of stake by the panel needs them."""
        opened: bool | None = None
        if panel:
            opened = bool(hud.panel) and all(
                self.number(image, rect) == stake for rect, stake in zip(hud.panel, STAKES, strict=True))
        # A seat is not read strictly: there, missing somebody is the mistake to avoid, and any stake under a
        # card says somebody sits there
        return Reading(
            stake=self.stake_in(image, hud.stake, strict=True),
            balance=self.number(image, hud.balance, sure=_SURE_BALANCE, strict=True),
            seats=tuple(self.stake_in(image, rect) for rect in hud.seats),
            panel=opened,
        )


# -- what can be relied on -----------------------------------------------------------------------

_STAKE_FRAMES = 2  # after a tap on a control, the stake counts once this many frames in a row showed it
# A stake nobody asked for (no control was tapped) needs more frames: believing a cheap one that is not
# there is the one mistake that costs real coins
_STAKE_FRAMES_UNASKED = 5
_EXPECT_S = 2.0  # a change of stake this long after a tap on a control was asked for
_STAKE_FRESH_S = 2.0  # a stake not seen for longer is not gone by: something covers the controls
_BALANCE_FRAMES = 2  # the balance counts once this many frames in a row showed it (its digits roll)
# A balance with fewer digits than the one before is a number half covered far more often than coins lost:
# it counts only once nothing longer was read for this long
_BALANCE_SHRINK_S = 1.5
_BALANCE_FRESH_S = 60.0  # a balance read longer ago says nothing about what we can afford now
_SEAT_IN_S = 0.3  # a number under a card for this long: somebody sits there
_SEAT_OUT_S = 2.0  # none for this long, with the controls in sight all the while: nobody does
_STEADY_S = 0.3  # the controls in sight this long without a break: what the seats show can be relied on


@dataclass(slots=True)
class _Seat:
    taken: bool | None = None  # None: not known yet
    since: float | None = None  # since when the frames show the opposite of `taken` (or anything, while unknown)
    showing: bool | None = None  # what they show since then
    stake: int | None = None  # the stake read there last


@dataclass(slots=True)
class HudState:
    """The readings of the frames so far, made into what can be relied on. update() once per frame, in
    order; everything else only reads."""

    stake: int | None = None  # the stake we play at; None: not known (never read, or a control was tapped since)
    t_stake: float = -math.inf  # when a frame last showed it
    shown: int | None = None  # the stake the newest frame showed; None: none (the controls are out of sight)
    balance: int | None = None
    t_balance: float = -math.inf
    _candidate: int | None = None
    _candidate_frames: int = 0
    _hold: tuple[int, float] | None = None  # (stake, until): that stake is not believed again before then
    _expect_until: float = -math.inf  # a control was tapped: until then another stake is what was asked for
    _balance_candidate: int | None = None
    _balance_frames: int = 0
    _short_since: float | None = None  # since when the balance read has fewer digits than the one we go by
    _seats: list[_Seat] = field(default_factory=list)  # one per seat of the layout, from the first frame on
    _read: bool = False  # a frame was read since nothing was known
    _steady_since: float | None = None  # since when every frame showed the controls

    @property
    def seen(self) -> bool:
        """The newest frame showed a stake: the controls are in sight and alive."""
        return self.shown is not None

    def reset(self) -> None:
        """Nothing is known any more (the controls are not where the layout says: another screen)."""
        self.stake, self.t_stake, self.shown = None, -math.inf, None
        self.balance, self.t_balance = None, -math.inf
        self._candidate, self._candidate_frames, self._hold, self._expect_until = None, 0, None, -math.inf
        self._balance_candidate, self._balance_frames, self._short_since = None, 0, None
        self._seats, self._read, self._steady_since = [], False, None

    def forget(self) -> None:
        """The stake may be another one by now (something else was done on the screen): it is not known
        until it is read again."""
        self.stake, self._candidate, self._candidate_frames, self._hold = None, None, 0, None

    def touched(self, t: float, settle_s: float) -> None:
        """A control that changes the stake is tapped at t. The stake is not known until the frames show
        one again; the one that stood there is not believed before settle_s have passed, because the frames
        right after the tap may still show it although the tap went through. (Tapped again before it was
        read again: the one that stood there before the first tap.)"""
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
            # The controls are out of sight (a reward dims the screen): an empty box under a card says nothing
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
        """The stake we play at, as far as it can be gone by at t: None when it is not known, was last seen
        too long ago, or the newest frame shows another one (which of the two it is will be known a few
        frames on)."""
        if self.stake is None or t - self.t_stake > _STAKE_FRESH_S:
            return None
        return self.stake if self.shown is None or self.shown == self.stake else None

    @property
    def others(self) -> int | None:
        """How many other players sit at the table; None: not known (yet). (A layout without seats: nobody
        is looked for, and nobody counted.)"""
        if not self._read:
            return None
        taken = sum(1 for seat in self._seats if seat.taken)
        if taken or all(seat.taken is False for seat in self._seats):
            return taken
        return None

    def alone(self, t: float) -> bool | None:
        """Nobody else at the table; None: not known. Known only while the controls have been in sight for a
        moment: somebody may have sat down while a reward covered the screen."""
        others = self.others
        if others is None:
            return None
        if others:
            return False
        if self._steady_since is None or t - self._steady_since < _STEADY_S:
            return None
        return True

    def seat_stakes(self) -> list[int | None]:
        """The stake of the player in each seat; None: nobody there (or not known yet)."""
        return [seat.stake if seat.taken else None for seat in self._seats]

    def balance_at(self, t: float) -> int | None:
        """The balance, unless it was read too long ago to go by."""
        return self.balance if t - self.t_balance <= _BALANCE_FRESH_S else None


# -- what the stake should be --------------------------------------------------------------------

_KEEP_SHARE = 0.8  # a stake already set is kept while the balance is this much of what setting it takes


def affordable(highest: int, lowest: int, balance: int | None, bankroll: int, *, have: int | None = None) -> int:
    """The highest stake from lowest to highest that the balance allows: one tap may cost at most
    balance / bankroll. A stake we already play at is kept a little longer (down to _KEEP_SHARE of that),
    so a balance right at the edge does not switch back and forth. No balance: the lowest."""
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


# Why the stake should be what it should be (the page turns these into words)
OFF = "off"  # automatic stakes are switched off
MISFIT = "misfit"  # the controls are not where the layout says: another shape of screen
IDLE = "idle"  # not tapping
OTHERS = "others"  # somebody else is at the table: the lowest
UNSURE = "unsure"  # who is at the table is not known yet: the lowest
QUIET = "quiet"  # alone, no boss to hit: the lowest
BOSS = "boss"  # alone, a boss to hit: the boss stake
POOR = "poor"  # alone, a boss to hit, but the balance does not allow more (or cannot be read)
REASONS = (OFF, MISFIT, IDLE, OTHERS, UNSURE, QUIET, BOSS, POOR)


def wanted(state: HudState, t: float, *, low: int, boss: int, bankroll: int, boss_up: bool) -> tuple[int, str]:
    """The stake to play at now, and why."""
    alone = state.alone(t)
    if alone is None:
        return low, UNSURE
    if not alone:
        return low, OTHERS
    if not boss_up:
        return low, QUIET
    best = affordable(boss, low, state.balance_at(t), bankroll, have=state.stake)
    return best, BOSS if best > low or boss <= low else POOR


# What may be tapped at the stake we play at
ALL = "all"
BOSSES = "bosses"
NOTHING = "nothing"


def tappable(have: int | None, want: int, low: int) -> str:
    """What may be tapped while the game shows the stake `have` and `want` is the one to play at: anything
    at no more than the low stake, only bosses at more than that (a small one costs more than it pays),
    and nothing at more than is wanted or while the stake is not known."""
    if have is None:
        return NOTHING
    if have <= low:
        return ALL
    return BOSSES if have <= want else NOTHING
