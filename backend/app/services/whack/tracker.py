"""Per-hole and per-boss-place state machines: what is where, when it came and went, and how it ended.

Pure logic, no threads and no I/O: frames with their detections go in, settled animals come out. The
engine calls it from its loop thread only. Times are time.perf_counter() seconds.

A small mole (小怪) stands in one hole: slots 0, 1, 2 … are the holes in reading order (1, 2, 3 … on the
page). A boss (大怪) covers three holes and stands in one of a few places, the boss regions of the holes
(on the 3-4-3 board holes 1·4·5, 2·5·6 and 3·6·7): slots -2, -3, -4 … in that order. Places sharing a
hole never hold two bosses at once, so a boss seen there goes to the place already taken; while a boss
stands somewhere, small moles seen in its holes are not followed. Holes without boss regions send every
boss to the one boss slot -1. Every slot runs

    EMPTY ──(seen in appear_frames frames over appear_ms)──▶ CONFIRMED ──(first tap)──▶ HITTING
      ▲                                                          │                         │
      │                                        (not seen in vanish_frames frames over vanish_ms)
      │                                                          ▼                         ▼
    COOLDOWN ◀──────────────(nothing new for cooldown_ms)─────── ENDED (waiting for the outcome)

and a boss knocked down is BEATEN: never tapped again, waiting for its reward, also while it shows again
for a moment. An animal that vanished waits in the pending list for its outcome, while its slot may already
show the next one; a boss of the same type seen in its place before then is that boss back.

A boss is knocked down when it is gone with its 「X打掉」 where it stood: seen there (or floating away from
there) no longer than _FALL_WAIT_S before the boss was seen last, or first seen there soon after. A 「X打掉」
on a boss that goes on standing knocks nothing down: the model reads a boss coming up, or one standing, as
its 「X打掉」 now and then (on the recorded games at least 30 of 475 bosses were given up so, 9 of them in
their first half second). Such a boss is only left alone for a moment (it may be going down: no taps while
the sign stays, _FALL_WAIT_S at most). One taken for knocked down that stands in its place again for
_STOOD_UP_S was not, or another of its type came up there at once: it is tapped again, and not counted
(stood_up). And a 「X打掉」 that first shows when the boss has been up its whole lifetime is the boss going
back: it timed out.

The model may also read a standing boss twice in one frame, as X and as its 「X打掉」 on nearly the same box.
That is X standing: the 「X打掉」 is dropped before anything looks at the frame (dedupe), whichever of the two
the model was surer of.

Every animal of a type stays up the same time (its lifetime, class_life_ms) unless it is knocked out.

Outcomes (killed by us and stolen are both killed, told apart by effect_role: kill_self / kill_other):

    small mole  killed    its kill effect first seen inside its last box, between effect_lead before it
                          was last seen and effect_wait after it vanished: 「小怪打掉」 ours, 「小怪被抢」
                          somebody else's
                escaped   timed out: gone, or another animal in the hole, when its lifetime was up (no
                          earlier than life_tolerance before), and no kill effect by then. Of a type
                          without a lifetime: gone without a kill effect
    boss        killed    its reward (「X奖励」) came: ours. The reward shows big in the middle of the screen
                          wherever the boss stood, so it goes by type to the boss waiting for it: the one
                          knocked down, else the one that may be going down, else the only one of the type
                stolen    knocked down, then no reward within reward_wait of the last sign of it (itself,
                          or its 「X打掉」 floating away), or another animal came up in its place first. A
                          boss with a stolen class of its own (「白熊被抢」) is stolen by that class only
                escaped   timed out: gone without being knocked down when its lifetime was up, then
                          another animal in its place, or reward_wait went by

Covers. While a reward is on the screen (a boss's 「X奖励」, or a bonus such as 「钥匙奖励」) the screen takes
no taps, and what it covers cannot be told from what is gone: nothing is tapped, and animals not seen
meanwhile are not taken for gone. Once the screen shows again, one still there is the same animal (unless
its lifetime is up since: then it is another one of its type), and one gone went somewhere in between: its
lifetime says whether it timed out. One first seen just after came up somewhere under the cover, so it may
be older than it looks: its lifetime is reckoned from the start of the cover (its floor). A scene change
(several holes emptied at once) is a cover found afterwards: its animals may come back for as long as they
could still be up, and what is first seen when the board shows again is reckoned from the change.

Flows (app.services.whack.flows). One that does something else on the screen covers the board while it runs
(hold, release), as a reward does. One that leaves the board (switching rooms) settles what is on it and what
waits for its outcome (leave): what the next board shows when it is first seen has been up since nobody knows
when (started_midway).

Uncertain, with a reason: frames missing (frame_gap), several holes emptied at once and not back
(scene_change), evidence between two animals (contested_effect), no clear type (type_unclear), killed
without a tap of ours (no_clicks), a tap that failed (tap_failed), a tap of ours that fell on a reward and
was followed by more (tap_blocked), killed only after the tap limit was reached and the taps stopped, so how
many it takes is not known (max_clicks; one that timed out at the limit simply timed out), there before the
session began (started_midway; also on a board a flow came to), still there when it ended (stopped; also one
that had gone before the end and is back after it), gone before its lifetime was up without a kill effect
(vanished_early), gone so while the screen was covered, where its kill effect may have been hidden too, or of
a type without a lifetime (hidden), a boss knocked down that got neither its reward nor its own stolen class
(boss_unresolved), a boss taken for knocked down that stood in its place again (stood_up), on the board or
waiting for its outcome when a flow left it (left). Older records also have reward_block: still there when a
reward showed.

Its type is the class seen in most of its frames. An animal replaced by another one without a gap (the
hole changed animals) ends once the other one is steady: switch_frames frames over switch_ms.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from app.clients.detector import Detection
from app.core.enums import ClassRole, HoleState, MoleOutcome
from app.services.whack.config import BOSS_SUFFIXES, Holes, WhackConfig

BOSS_SLOT = -1  # every boss, when the holes have no boss regions
Box = tuple[float, float, float, float]  # x1, y1, x2, y2 as fractions of the frame

# Why an animal is uncertain (mole_events.reason)
FRAME_GAP = "frame_gap"
SCENE_CHANGE = "scene_change"
CONTESTED_EFFECT = "contested_effect"
TYPE_UNCLEAR = "type_unclear"
NO_CLICKS = "no_clicks"
TAP_FAILED = "tap_failed"
TAP_BLOCKED = "tap_blocked"
MAX_CLICKS = "max_clicks"
STARTED_MIDWAY = "started_midway"
STOPPED = "stopped"
VANISHED_EARLY = "vanished_early"
HIDDEN = "hidden"
REWARD_BLOCK = "reward_block"  # older records only: still there when a reward showed
BOSS_UNRESOLVED = "boss_unresolved"
STOOD_UP = "stood_up"  # a boss taken for knocked down that stood in its place again
LEFT = "left"  # a flow left the board (switched rooms) while it was there or waiting for its outcome
REASONS = (FRAME_GAP, SCENE_CHANGE, CONTESTED_EFFECT, TYPE_UNCLEAR, NO_CLICKS, TAP_FAILED, TAP_BLOCKED, MAX_CLICKS,
           STARTED_MIDWAY, STOPPED, VANISHED_EARLY, HIDDEN, REWARD_BLOCK, BOSS_UNRESOLVED, STOOD_UP, LEFT)

KILL_ROLES = (ClassRole.KILL_SELF, ClassRole.KILL_OTHER)  # a small mole's kill effects
BOSS_EFFECT_ROLES = (ClassRole.BOSS_HIT, ClassRole.BOSS_REWARD, ClassRole.BOSS_STOLEN)
EFFECT_ROLES = KILL_ROLES + BOSS_EFFECT_ROLES + (ClassRole.BONUS,)
TARGET_ROLES = (ClassRole.MOLE, ClassRole.BOSS)
COVER_ROLES = (ClassRole.BOSS_REWARD, ClassRole.BONUS)  # on the screen: it takes no taps and hides the board

_EFFECT_TRACK_S = 0.5  # an effect not seen for this long is gone; seen again later, it is another one
_EFFECT_STEP = (1.5, 3.0)  # an effect moves at most this many of its widths / heights a frame (it floats up)
_CLEAR_WINNER = 0.7  # an effect is a mole's when it is this much nearer to it than to the next one
_TAP_WAIT_S = 2.0  # an animal waits at most this long for a tap under way before it is settled
_REWARD_GRACE_S = 0.3  # the screen takes taps again, and shows the board, this long after a reward was last seen
# A tap this long before a reward was first seen may already have fallen on it: the frame showing it came late
_BLOCK_LEAD_S = 0.15
_UNSEEN_KEEP_S = 180.0  # covers are remembered this long: longer than any animal stays up and waits
# A 「X打掉」 knocks a boss down where it stands, at least this much of the boss's width: the small one
# floating away afterwards is not another boss of the type knocked down
_HIT_WIDTH = 0.4
# A 「X打掉」 and an X seen in the same frame overlapping at least this much (intersection over union) are one
# boss read twice. Two boss places a boss may stand in at once never overlap this much
_SAME_BOX = 0.6
# A boss going down is read as itself for a while yet: 1.2 s at most after its 「X打掉」 first showed, on the
# recorded games (the false ones stood on for 5 s and more). So a boss gone no later than this after its
# 「X打掉」 was seen last went down; and a boss is not tapped while the sign is on it, for this long at most:
# a sign that stays on a standing boss longer is a misreading, and the taps go on
_FALL_WAIT_S = 1.5
# A boss taken for knocked down that stands in its place again this long, without its 「X打掉」 on it, was
# not knocked down: one that was shows again for a moment only
_STOOD_UP_S = 2.0
_REPEAT_S = 5.0  # a reward or stolen class seen again within this long after a gap is the same one


def region_slot(index: int) -> int:
    """The slot of the index-th boss region: -2, -3, -4 …"""
    return -2 - index


def _center(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _inside(x: float, y: float, box: Box, margin: float) -> bool:
    width, height = box[2] - box[0], box[3] - box[1]
    return (box[0] - margin * width <= x <= box[2] + margin * width
            and box[1] - margin * height <= y <= box[3] + margin * height)


def _distance(x: float, y: float, box: Box) -> float:
    """How far (x, y) is from the middle of box, in sizes of the box: 0.5 is its edge."""
    cx, cy = _center(box)
    return math.hypot((x - cx) / max(box[2] - box[0], 1e-6), (y - cy) / max(box[3] - box[1], 1e-6))


def _box_of(found: Detection) -> Box:
    return found.x1, found.y1, found.x2, found.y2


def _overlap(a: Box, b: Box) -> float:
    """Intersection over union of two boxes: 0 apart, 1 the same."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    both = width * height
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


@dataclass(frozen=True, slots=True)
class Region:
    """A place a boss can stand: its slot, the holes it covers, and its middle (fractions of the frame)."""

    slot: int
    holes: tuple[int, ...]
    x: float
    y: float


def regions_of(holes: Holes) -> list[Region]:
    """The boss slots of these holes: one per boss region, or the one boss slot when there are none."""
    regions = []
    for index, members in enumerate(holes.boss_regions):
        points = [holes.points[hole] for hole in members if 0 <= hole < len(holes.points)]
        if points:
            regions.append(Region(slot=region_slot(index), holes=tuple(members),
                                  x=sum(p.x for p in points) / len(points), y=sum(p.y for p in points) / len(points)))
    return regions or [Region(slot=BOSS_SLOT, holes=(), x=0.5, y=0.5)]


@dataclass(frozen=True, slots=True)
class Seen:
    """One detection, in the frame it was made in."""

    class_id: int
    confidence: float
    box: Box


@dataclass(slots=True)
class Click:
    """One tap on an animal; t_down, t_up and ok are filled in when the tap is done."""

    slot: int
    x: float  # pixels of the frame aimed at
    y: float
    width: int
    height: int
    frame_seq: int
    t_frame: float  # when that frame arrived
    t_sent: float  # when the tap was ordered
    t_down: float | None = None
    t_up: float | None = None
    ok: bool | None = None  # None while under way
    error: str | None = None
    stake: int | None = None  # what the tap cost, as the game showed it when it was ordered; None: not read
    balance: int | None = None  # our coins as last read before it; None: not read


@dataclass(slots=True)
class Effect:
    """One piece of evidence (a kill effect, a boss's 「打掉」 / 「奖励」 / 「被抢」, or a bonus), followed over
    the frames it is seen in."""

    uid: int
    class_id: int
    role: ClassRole
    t_first: float
    t_last: float
    first_box: Box  # where it came up; it floats away later
    box: Box
    image: np.ndarray | None
    frames: int = 1
    owner: int | None = None  # uid of the animal it was given to; -1: nobody's for sure


@dataclass(slots=True)
class _Unseen:
    """A stretch of time the board could not be seen: a reward on it (blocking: the screen took no taps
    either), a flow doing something else on the screen, or a scene change (found afterwards)."""

    start: float
    end: float
    blocking: bool
    scene: bool = False


@dataclass(slots=True)
class _Candidate:
    """Something seen in an empty slot, not yet long enough to be an animal."""

    t_first: float
    t_floor: float  # the earliest it may have come up
    frames: int = 0
    votes: dict[int, int] = field(default_factory=dict)


@dataclass(slots=True)
class _Switch:
    """Another animal seen where one is: that one may have been replaced."""

    class_id: int
    t_first: float
    t_floor: float  # the earliest the other animal may have come up
    old_box: Box  # the animal as seen last before; restored when it was replaced indeed
    old_t: float
    old_image: np.ndarray | None
    frames: int = 0


@dataclass(slots=True)
class Mole:
    """An animal followed in a slot: a small mole in a hole, or a boss in its place."""

    uid: int
    slot: int
    session_id: int | None  # None: seen outside a session, never recorded
    t_appear: float  # the first frame it was seen in
    t_confirm: float
    votes: dict[int, int]  # class id -> frames
    frames: int
    box: Box  # as seen last
    t_last_seen: float
    image_appear: np.ndarray | None
    image_last: np.ndarray | None
    t_floor: float  # the earliest it may have come up: t_appear, or earlier when the board was covered before
    boss: bool = False
    clicks: list[Click] = field(default_factory=list)
    misses: int = 0  # frames in a row it was not seen in
    t_first_miss: float | None = None
    t_vanish: float | None = None  # the first frame it was no longer seen in
    t_ended: float | None = None  # when the vanish was decided
    settle_at: float = math.inf  # no outcome before this (a scene change may still show up)
    deadline: float = math.inf  # a small mole escaped when no kill effect came by then
    held_until: float = -math.inf  # gone in a scene change: it may come back until then
    effect: Effect | None = None  # the kill effect of a small mole; the reward or stolen class of a boss
    taint: str | None = None  # the first reason it cannot be counted
    switch: _Switch | None = None
    unseen_end: bool = False  # it went while the board could not be seen (between t_last_seen and t_vanish)
    scene: bool = False  # it went in a scene change
    fall: Effect | None = None  # a boss: the 「X打掉」 seen last where it stands; it may be going down
    t_fall: float = -math.inf  # a boss: since when its 「X打掉」 has been on it without a break
    beaten: Effect | None = None  # a boss: the 「X打掉」 that knocked it down (it went with that one there)
    verdict: ClassRole | None = None  # a boss: KILL_SELF by its reward, KILL_OTHER by its stolen class
    t_sign: float = -math.inf  # a boss: when its 「X打掉」 was seen last, wherever it floated
    t_held: float = -math.inf  # a boss: when its 「X打掉」 was seen last where it stood
    t_up: float | None = None  # a boss knocked down: since when it stands there again, no 「X打掉」 on it

    def leading(self) -> tuple[int | None, float]:
        """The class seen in most of its frames, and its share of them."""
        total = sum(self.votes.values())
        if total == 0:
            return None, 0.0
        class_id, count = max(self.votes.items(), key=lambda item: (item[1], -item[0]))
        return class_id, count / total

    def mark(self, reason: str) -> None:
        if self.taint is None:
            self.taint = reason


@dataclass(frozen=True, slots=True)
class Settled:
    """An animal with its outcome: what the store writes."""

    uid: int
    session_id: int
    slot: int
    class_id: int | None
    class_name: str | None
    vote_share: float
    votes: dict[str, int]  # class name -> frames
    frames: int
    outcome: MoleOutcome
    reason: str | None
    effect_class: str | None  # the evidence: kill effect, reward, stolen class, or the 「X打掉」 of a boss stolen
    effect_role: ClassRole | None  # KILL_SELF: ours, KILL_OTHER: somebody else's (killed only, mostly)
    clicks: tuple[Click, ...]
    box: Box
    effect_box: Box | None
    t_appear: float
    t_confirm: float
    t_last_seen: float
    t_vanish: float | None
    t_effect: float | None
    t_decided: float
    image_appear: np.ndarray | None
    image_last: np.ndarray | None
    image_effect: np.ndarray | None


@dataclass(frozen=True, slots=True)
class SlotView:
    """A slot as the page shows it."""

    slot: int
    holes: tuple[int, ...]  # a hole: itself; a boss place: the holes it covers
    state: HoleState
    class_id: int | None  # the present animal's type so far; ended: the type of the one waiting for its outcome
    clicks: int
    seen: Seen | None  # what this frame shows there
    mole_uid: int | None
    last_outcome: MoleOutcome | None  # of the animal settled last in this slot
    last_effect_role: ClassRole | None
    last_class_id: int | None
    last_clicks: int | None


@dataclass(frozen=True, slots=True)
class Target:
    """An animal that can be tapped now: seen in this frame, in a session, below the tap limit."""

    slot: int
    uid: int
    box: Box  # where it is in this frame
    clicks: int
    t_confirm: float


@dataclass(slots=True)
class _Slot:
    index: int
    mole: Mole | None = None
    candidate: _Candidate | None = None
    seen: Seen | None = None
    quiet_until: float = -math.inf  # nothing new is taken in before this (cooldown)
    # outcome, effect role, class, taps of the one settled last
    last: tuple[MoleOutcome, ClassRole | None, int | None, int] | None = None


class Tracker:
    """The slots of one device. configure() and set_holes() may be called between frames."""

    def __init__(self, config: WhackConfig, holes: Holes, names: Mapping[int, str]) -> None:
        self._names = dict(names)
        self.session_id: int | None = None
        self._uid = 0
        self._effect_uid = 0
        self._effects: list[Effect] = []
        self._pending: list[Mole] = []
        self._ends: list[Mole] = []  # recent vanishes, for scene changes
        self._last_t: float | None = None
        self._reward_until = -math.inf
        self._given: dict[int, float] = {}  # class of a reward or stolen class -> when one given away was seen last
        self._unseen: list[_Unseen] = []  # covers and scene changes, oldest first
        self._cover: _Unseen | None = None  # the reward on the screen now
        self._hold: _Unseen | None = None  # a flow doing something else on the screen now
        self._hold_until = -math.inf  # inf while the flow runs, then a moment after it ended
        # What comes up now may have come up as early as _floor (the start of a cover or a scene change); this
        # holds for what is first seen until _floor_until (inf: until something shows on the board again)
        self._floor: float | None = None
        self._floor_until = -math.inf
        self.frames = 0
        self.orphan_effects = 0  # effects nobody could be given (diagnostics)
        self._slots: dict[int, _Slot] = {}
        self._regions: dict[int, Region] = {}
        self._sharing: dict[int, frozenset[int]] = {}  # boss slot -> the boss slots sharing a hole with it (itself too)
        self.holes = holes
        self.configure(config)
        self.set_holes(holes)

    # -- settings -----------------------------------------------------------------------------

    def configure(self, config: WhackConfig) -> None:
        self.config = config
        self._roles = {class_id: config.role(name) for class_id, name in self._names.items()}
        # Each boss class of 「X打掉」 / 「X奖励」 / 「X被抢」 belongs to the boss class X
        bosses = {name: class_id for class_id, name in self._names.items() if self._roles[class_id] is ClassRole.BOSS}
        self._boss_of: dict[int, int] = {}
        self._stolen_shown: set[int] = set()  # bosses with a stolen class of their own
        for class_id, name in self._names.items():
            suffix = BOSS_SUFFIXES.get(self._roles[class_id])
            boss = bosses.get(name[:-len(suffix)]) if suffix and name.endswith(suffix) else None
            if boss is not None:
                self._boss_of[class_id] = boss
                if self._roles[class_id] is ClassRole.BOSS_STOLEN:
                    self._stolen_shown.add(boss)
        # class id -> seconds it stays up; types without one are not listed
        self._life = {class_id: config.life_ms(name) / 1000 for class_id, name in self._names.items()
                      if config.life_ms(name) > 0}
        self._life_tol_s = config.life_tolerance_ms / 1000
        self._appear_s = config.appear_ms / 1000
        self._vanish_s = config.vanish_ms / 1000
        self._switch_s = config.switch_ms / 1000
        self._cooldown_s = config.cooldown_ms / 1000
        self._effect_wait_s = config.effect_wait_ms / 1000
        self._effect_lead_s = config.effect_lead_ms / 1000
        self._reward_wait_s = config.reward_wait_ms / 1000
        self._gap_s = config.max_frame_gap_ms / 1000
        self._scene_s = config.scene_change_ms / 1000

    def set_holes(self, holes: Holes) -> None:
        """Moles in holes are forgotten (the engine allows this outside sessions only); a boss stays while
        its place is still there."""
        self.holes = holes
        regions = regions_of(holes)
        old = self._slots
        self._slots = {index: _Slot(index) for index in range(len(holes.points))}
        for region in regions:
            self._slots[region.slot] = old.get(region.slot) or _Slot(region.slot)
        self._regions = {region.slot: region for region in regions}
        self._sharing = {
            region.slot: frozenset(other.slot for other in regions
                                   if other.slot == region.slot or set(other.holes) & set(region.holes))
            for region in regions
        }

    def role(self, class_id: int) -> ClassRole:
        return self._roles.get(class_id, ClassRole.IGNORE)

    def name(self, class_id: int | None) -> str | None:
        return None if class_id is None else self._names.get(class_id, str(class_id))

    @property
    def regions(self) -> list[Region]:
        return list(self._regions.values())

    # -- sessions -----------------------------------------------------------------------------

    def begin_session(self, session_id: int) -> None:
        """From now on animals are recorded; those already there are, but not counted (started_midway)."""
        self.session_id = session_id
        for slot in self._slots.values():
            if slot.mole is not None:
                slot.mole.session_id = session_id
                slot.mole.mark(STARTED_MIDWAY)

    def end_session(self, t: float) -> list[Settled]:
        """Animals still there are settled as uncertain (stopped); those that vanished still get their
        outcome, and so does a boss knocked down or going down (its reward may still come)."""
        out: list[Settled] = []
        for slot in self._slots.values():
            mole = slot.mole
            if mole is None or mole.session_id is None:
                continue
            if mole.beaten is not None or mole.verdict is not None or self._falling(mole):
                self._end(slot, mole, t, vanished_at=None)
                continue
            self._let_go(mole, t, out)
        self.session_id = None
        return out

    def _let_go(self, mole: Mole, t: float, out: list[Settled]) -> None:
        """Still there when its session ended: uncertain (stopped). It is followed on, never recorded again
        for that session, and is to the next one what any animal is that was there before it began."""
        mole.mark(STOPPED)
        self._finish(mole, MoleOutcome.UNCERTAIN, t, out)
        mole.session_id, mole.clicks, mole.taint = None, [], None

    def _release(self, t: float, out: list[Settled]) -> None:
        """An animal standing in its slot after its session ended: it had gone and waited for its outcome when
        the session ended, and is back (a small mole the screen hid, a boss that only seemed to be knocked
        down). It was still there when the session ended. Not a boss knocked down: that one waits on."""
        for slot in self._slots.values():
            mole = slot.mole
            if mole is None or mole.session_id is None or mole.session_id == self.session_id:
                continue
            if mole.beaten is not None or mole.verdict is not None:
                continue
            self._let_go(mole, t, out)
            if self.session_id is not None:  # another session began meanwhile: there before it did
                mole.session_id = self.session_id
                mole.mark(STARTED_MIDWAY)

    def flush(self, t: float) -> list[Settled]:
        """Everything still open, settled now: the device is going away."""
        out = self.end_session(t) if self.session_id is not None else []
        for mole in self._pending:
            role = mole.verdict if mole.boss else (mole.effect.role if mole.effect is not None else None)
            if role is None:
                mole.mark(STOPPED)
            self._finish(mole, MoleOutcome.KILLED if role is not None else MoleOutcome.UNCERTAIN, t, out, role=role)
        self._pending = []
        return out

    # -- flows (app.services.whack.flows) -------------------------------------------------------

    def hold(self, t: float) -> None:
        """From t on a flow does something else on the screen (closes a window, say): what is not seen
        meanwhile is not gone, and what is first seen after it may have come up under it."""
        if self._hold is None:
            self._hold = _Unseen(start=t, end=t, blocking=False)
            self._unseen.append(self._hold)
        self._hold_until = math.inf

    def release(self, t: float) -> None:
        """The flow is over: the board shows again a moment later."""
        if self._hold is not None:
            self._hold_until = t + _REWARD_GRACE_S

    def leave(self, t: float) -> list[Settled]:
        """The board is left (a flow switches rooms, say) and nothing on it is seen again. The animals on it and
        those still waiting for their outcome are settled now: one with its sign of being knocked out as that,
        the others as uncertain (left), a boss knocked down too (its reward will not show here). What the next
        board shows when it is first seen was there before (started_midway); what comes up later is new."""
        out: list[Settled] = []
        for slot in self._slots.values():
            if slot.mole is not None:
                self._pending.append(slot.mole)
            slot.mole, slot.candidate, slot.seen, slot.quiet_until = None, None, None, -math.inf
        for mole in self._pending:
            role = mole.verdict if mole.boss else (mole.effect.role if mole.effect is not None else None)
            if role is None:
                mole.mark(LEFT)
            self._finish(mole, MoleOutcome.KILLED if role is not None else MoleOutcome.UNCERTAIN, t, out, role=role)
        self._pending, self._effects, self._ends = [], [], []
        self._given.clear()
        self._cover = self._hold = None
        self._reward_until = self._hold_until = -math.inf
        self._floor, self._floor_until = -math.inf, math.inf  # not known, until the next board shows
        return out

    # -- frames -------------------------------------------------------------------------------

    def dedupe(self, detections: Sequence[Detection]) -> list[Detection]:
        """A frame's detections with every boss read twice made one: a 「X打掉」 on nearly the box of an X seen
        in the same frame, surely enough to be followed, is that X standing and is dropped, whichever of the two
        the model was surer of. update() does this itself; the engine does it first, so that the page and the
        flows see the frame as it is followed."""
        sure = [(found.class_id, _box_of(found)) for found in detections
                if self.role(found.class_id) is ClassRole.BOSS and found.confidence >= self.config.confidence]

        def doubled(found: Detection) -> bool:
            kind = self._boss_of.get(found.class_id)
            return (kind is not None and self.role(found.class_id) is ClassRole.BOSS_HIT
                    and any(class_id == kind and _overlap(box, _box_of(found)) >= _SAME_BOX for class_id, box in sure))

        return [found for found in detections if not doubled(found)] if sure else list(detections)

    def update(self, *, t: float, width: int, height: int, detections: Sequence[Detection],
               image: np.ndarray | None = None) -> list[Settled]:
        """One frame: t is when it arrived. Returns the animals of a session whose outcome is now known."""
        if self._last_t is not None and t - self._last_t > self._gap_s:
            self._mark_all(FRAME_GAP)
        self._last_t = t
        self.frames += 1
        seen_in, effects = self._assign(self.dedupe(detections), width, height)
        self._follow_effects(effects, t, image)
        covered = self._follow_cover(t, bool(seen_in))
        for slot in self._slots.values():
            self._step(slot, seen_in.get(slot.index), t, image, covered)
        self._claim()
        self._claim_boss(t)
        self._stand_up(t)
        out: list[Settled] = []
        self._release(t, out)
        return out + self._settle(t)

    @property
    def reward_showing(self) -> bool:
        """A reward (a boss's, or a bonus) is on the screen, or was a moment ago: the screen takes no taps."""
        return self._last_t is not None and self._last_t <= self._reward_until

    def _mark_all(self, reason: str) -> None:
        for slot in self._slots.values():
            slot.candidate = None
            if slot.mole is not None:
                slot.mole.mark(reason)
        for mole in self._pending:
            mole.mark(reason)

    def _assign(self, detections: Sequence[Detection], width: int, height: int
                ) -> tuple[dict[int, Seen], list[tuple[Seen, ClassRole]]]:
        """Each small mole to the nearest hole around its bottom middle (unless a boss stands over that
        hole), each boss to its place, the surest one per slot; evidence apart. Everything else is not
        followed."""
        config = self.config
        aspect = width / height if height else 1.0
        points, radius = self.holes.points, self.holes.radius
        covered = {hole for slot, region in self._regions.items() if self._slots[slot].mole is not None
                   for hole in region.holes}
        slots: dict[int, Seen] = {}
        effects: list[tuple[Seen, ClassRole]] = []
        for found in detections:
            role = self.role(found.class_id)
            seen = Seen(found.class_id, float(found.confidence), (found.x1, found.y1, found.x2, found.y2))
            if role in EFFECT_ROLES:
                if found.confidence >= config.effect_confidence:
                    effects.append((seen, role))
                continue
            if role not in TARGET_ROLES or found.confidence < config.confidence:
                continue
            if role is ClassRole.BOSS:
                index: int | None = self._place(seen, aspect)
            else:
                anchor_x, anchor_y = (found.x1 + found.x2) / 2, found.y2
                index, nearest = None, radius
                for number, hole in enumerate(points):
                    distance = math.hypot((anchor_x - hole.x) * aspect, anchor_y - hole.y)
                    if distance <= nearest:
                        index, nearest = number, distance
                if index is None or index in covered:
                    continue
            held = slots.get(index)
            if held is None or seen.confidence > held.confidence:
                slots[index] = seen
        return slots, effects

    def _place(self, seen: Seen, aspect: float) -> int:
        """The boss slot a boss seen here goes to: the nearest place; but a place sharing a hole with it
        where a boss stands (two cannot), or one a boss of this type just left (it may be back), first."""
        x, y = _center(seen.box)

        def distance(slot: int) -> float:
            region = self._regions[slot]
            return math.hypot((x - region.x) * aspect, y - region.y)

        nearest = min(self._regions, key=distance)
        sharing = self._sharing[nearest]
        standing = [slot for slot in sharing if self._slots[slot].mole is not None]
        if standing:
            return min(standing, key=distance)
        left = [mole.slot for mole in self._pending
                if mole.boss and mole.verdict is None and mole.slot in sharing and mole.leading()[0] == seen.class_id]
        if left:
            return min(left, key=distance)
        return nearest

    # -- covers -------------------------------------------------------------------------------

    def _follow_cover(self, t: float, anything: bool) -> bool:
        """Whether something covers the board in this frame: a reward (also a moment after it was last seen),
        or a flow doing something else on the screen (also a moment after it ended). Keeps the stretches the
        board could not be seen, and the floor of what comes up now."""
        rewards = [effect for effect in self._effects if effect.role in COVER_ROLES and effect.t_last == t]
        if rewards:
            self._reward_until = t + _REWARD_GRACE_S
        rewarded = t <= self._reward_until
        if rewarded:
            if self._cover is None:
                self._cover = _Unseen(start=min((e.t_first for e in rewards), default=t), end=t, blocking=True)
                self._unseen.append(self._cover)
            self._cover.end = t
            self._lower_floor(self._cover.start, t + self._appear_s)
        else:
            self._cover = None
        held = self._hold is not None and t <= self._hold_until
        if held:
            assert self._hold is not None
            self._hold.end = max(self._hold.end, t)
            self._lower_floor(self._hold.start, t + self._appear_s)
        else:
            self._hold = None
        if not rewarded and not held and self._floor is not None:
            if self._floor_until == math.inf:  # after a scene change or a board left: until the board shows something
                if anything:
                    self._floor_until = t + self._appear_s
            elif t > self._floor_until:
                self._floor = None
        self._unseen = [span for span in self._unseen if t - span.end <= _UNSEEN_KEEP_S]
        return rewarded or held

    def _lower_floor(self, start: float, until: float) -> None:
        if self._floor is None:
            self._floor, self._floor_until = start, until
        else:
            self._floor, self._floor_until = min(self._floor, start), max(self._floor_until, until)

    def _floor_at(self, t: float) -> float:
        """The earliest something first seen now may have come up."""
        return t if self._floor is None else self._floor

    def _unseen_between(self, t0: float, t1: float, *, covers_only: bool = False) -> bool:
        """The board could not be seen at some time from t0 to t1 (covers_only: because something covered it,
        a reward or a flow, not because of a scene change)."""
        return any(span.start <= t1 and span.end >= t0 and not (covers_only and span.scene) for span in self._unseen)

    def _life_of(self, mole: Mole) -> float | None:
        """How long an animal of its type stays up (seconds); None: not known."""
        class_id = mole.leading()[0]
        return None if class_id is None else self._life.get(class_id)

    def _overdue(self, mole: Mole, t: float) -> bool:
        """Not seen while the board was covered, and its lifetime is up since: what shows in its slot now is
        another animal."""
        life = self._life_of(mole)
        return (life is not None and t > mole.t_appear + life + self._life_tol_s
                and self._unseen_between(mole.t_last_seen, t))

    def _went_early(self, mole: Mole) -> bool | None:
        """Gone before its lifetime could be up, so it did not time out; None: its type has no lifetime."""
        life = self._life_of(mole)
        if life is None or mole.t_vanish is None:
            return None
        return mole.t_vanish < mole.t_floor + life - self._life_tol_s

    def _time_up(self, mole: Mole, t: float) -> bool:
        """It has been up its whole lifetime at t (no earlier than life_tolerance before): going then, it
        timed out, whatever its going looks like."""
        life = self._life_of(mole)
        return life is not None and t >= mole.t_appear + life - self._life_tol_s

    def _judge_gone(self, mole: Mole, t0: float, t1: float) -> None:
        """Gone without a sign of being knocked out: it timed out, unless it went before its lifetime was up
        (vanished_early), or while the screen was covered, where its kill effect may have been hidden as
        well (hidden; also for a type without a lifetime). [t0, t1]: where its kill effect could have been."""
        early = self._went_early(mole)
        covered = mole.unseen_end or self._unseen_between(t0, t1)
        if early or (early is None and covered):
            mole.mark(HIDDEN if covered else VANISHED_EARLY)

    # -- one slot -----------------------------------------------------------------------------

    def _step(self, slot: _Slot, seen: Seen | None, t: float, image: np.ndarray | None, covered: bool) -> None:
        slot.seen = seen
        mole = slot.mole
        floor: float | None = None
        if mole is not None:
            if seen is None:
                if covered:  # under the reward, not gone
                    mole.misses, mole.t_first_miss = 0, None
                else:
                    self._miss(slot, mole, t)
                return
            if not self._overdue(mole, t):
                self._observe(slot, mole, seen, t, image)
                return
            # It went under the cover; this one came up after it was seen last
            self._end(slot, mole, t, vanished_at=t)
            floor = max(self._floor_at(t), mole.t_last_seen)
        elif seen is not None:
            back = self._back(slot.index, seen.class_id, t)
            if back is not None:
                self._resume(slot, back, seen, t, image)
                return
        if seen is None or t < slot.quiet_until:
            slot.candidate = None
            return
        candidate = slot.candidate
        if candidate is None:
            candidate = slot.candidate = _Candidate(t_first=t, t_floor=self._floor_at(t) if floor is None else floor)
        candidate.frames += 1
        candidate.votes[seen.class_id] = candidate.votes.get(seen.class_id, 0) + 1
        if candidate.frames >= self.config.appear_frames and t - candidate.t_first >= self._appear_s:
            self._uid += 1
            slot.mole = Mole(
                uid=self._uid, slot=slot.index, session_id=self.session_id, t_appear=candidate.t_first,
                t_confirm=t, votes=dict(candidate.votes), frames=candidate.frames, box=seen.box,
                t_last_seen=t, image_appear=image, image_last=image, t_floor=candidate.t_floor,
                boss=slot.index < 0,
            )
            if candidate.t_floor == -math.inf:  # on the board when we came to it: up since nobody knows when
                slot.mole.mark(STARTED_MIDWAY)
            slot.candidate = None

    def _back(self, slot: int, class_id: int, t: float) -> Mole | None:
        """The animal of this type that left this slot and may be back: a boss still waiting for its outcome,
        or a small mole that went while the board could not be seen. Not one whose lifetime is up."""
        found = []
        for mole in self._pending:
            if mole.slot != slot or mole.leading()[0] != class_id:
                continue
            if mole.boss:
                if mole.verdict is not None:
                    continue
            elif mole.effect is not None or not (mole.unseen_end or mole.scene):
                continue
            life = self._life_of(mole)
            if life is not None and t > mole.t_appear + life + self._life_tol_s:
                continue
            found.append(mole)
        return max(found, key=lambda mole: mole.t_last_seen, default=None)

    def _resume(self, slot: _Slot, mole: Mole, seen: Seen, t: float, image: np.ndarray | None) -> None:
        """Back in its slot: a boss that never left (a gap in the detections) or shows for a moment after it
        was knocked down; a small mole that was there all along while the board could not be seen. Same
        animal, same taps."""
        self._pending.remove(mole)
        if mole.scene and mole.taint == SCENE_CHANGE:
            mole.taint = None  # it did not go: the screen did
        mole.scene, mole.unseen_end, mole.held_until = False, False, -math.inf
        mole.t_vanish = mole.t_ended = None
        mole.settle_at = mole.deadline = math.inf
        slot.mole, slot.candidate, slot.quiet_until = mole, None, -math.inf
        self._observe(slot, mole, seen, t, image)

    def _miss(self, slot: _Slot, mole: Mole, t: float) -> None:
        mole.misses += 1
        if mole.t_first_miss is None:
            mole.t_first_miss = t
        if mole.misses >= self.config.vanish_frames and t - mole.t_last_seen >= self._vanish_s:
            if mole.switch is not None:  # the other animal went too: it was all one appearance
                self._merge_switch(mole)
            self._end(slot, mole, t, vanished_at=mole.t_first_miss)
            slot.quiet_until = t + self._cooldown_s

    def _observe(self, slot: _Slot, mole: Mole, seen: Seen, t: float, image: np.ndarray | None) -> None:
        leading, _ = mole.leading()
        if seen.class_id == leading:
            if mole.switch is not None:  # the other animal was a flicker
                self._merge_switch(mole)
            mole.votes[seen.class_id] = mole.votes.get(seen.class_id, 0) + 1
        else:
            switch = mole.switch
            if switch is not None and switch.class_id != seen.class_id:
                self._merge_switch(mole)
                switch = None
            if switch is None:
                switch = mole.switch = _Switch(class_id=seen.class_id, t_first=t,
                                               t_floor=max(self._floor_at(t), mole.t_last_seen),
                                               old_box=mole.box, old_t=mole.t_last_seen, old_image=mole.image_last)
            switch.frames += 1
        mole.frames += 1
        mole.box, mole.t_last_seen, mole.image_last = seen.box, t, image
        mole.misses, mole.t_first_miss = 0, None
        if mole.beaten is not None and mole.t_up is None:
            mole.t_up = t  # standing again: for a moment, or it was not knocked down (_stand_up)
        switch = mole.switch
        if switch is not None and switch.frames >= self.config.switch_frames and t - switch.t_first >= self._switch_s:
            if leading is not None and mole.votes.get(leading, 0) >= self.config.switch_frames:
                self._replace(slot, mole, seen, t, image)
            else:  # it was never steady before: one animal, and the votes decide what it was
                self._merge_switch(mole)

    @staticmethod
    def _merge_switch(mole: Mole) -> None:
        switch = mole.switch
        if switch is not None:
            mole.votes[switch.class_id] = mole.votes.get(switch.class_id, 0) + switch.frames
            mole.switch = None

    def _replace(self, slot: _Slot, old: Mole, seen: Seen, t: float, image: np.ndarray | None) -> None:
        """The slot changed animals: the old one ended when the new one came, taps since are the new one's."""
        switch = old.switch
        assert switch is not None
        old.switch = None
        old.frames -= switch.frames
        old.box, old.t_last_seen, old.image_last = switch.old_box, switch.old_t, switch.old_image
        self._uid += 1
        new = Mole(
            uid=self._uid, slot=slot.index, session_id=self.session_id, t_appear=switch.t_first, t_confirm=t,
            votes={switch.class_id: switch.frames}, frames=switch.frames, box=seen.box, t_last_seen=t,
            image_appear=image, image_last=image, t_floor=switch.t_floor, boss=slot.index < 0,
        )
        new.clicks = [click for click in old.clicks if click.t_frame >= switch.t_first]
        old.clicks = [click for click in old.clicks if click.t_frame < switch.t_first]
        self._end(slot, old, t, vanished_at=switch.t_first)
        slot.mole = new

    def _end(self, slot: _Slot, mole: Mole, t: float, *, vanished_at: float | None) -> None:
        if slot.mole is mole:
            slot.mole = None
        slot.candidate = None
        mole.t_vanish = vanished_at if vanished_at is not None else t
        mole.t_ended = t
        mole.unseen_end = self._unseen_between(mole.t_last_seen, mole.t_vanish)
        self._pending.append(mole)
        if mole.boss:  # a boss's end clears the screen by itself: not a scene change
            mole.settle_at = t
            mole.t_up = None
            if mole.beaten is None and mole.fall is not None and self._falling(mole) and not self._time_up(
                    mole, mole.fall.t_first):
                mole.beaten = mole.fall  # gone with its 「X打掉」 where it stood: knocked down
            return
        mole.settle_at = t + self._scene_s
        mole.deadline = mole.t_vanish + self._effect_wait_s
        # Several found gone together once a reward is off the board: not a scene change
        if not self._unseen_between(mole.t_last_seen, mole.t_vanish, covers_only=True):
            self._check_scene(mole, t)

    def _check_scene(self, mole: Mole, t: float) -> None:
        """scene_change_holes slots emptied within scene_change_ms: the screen changed, nobody knows why.
        They may be back when it shows the board again, for as long as they could still be up."""
        window = self._scene_s
        assert mole.t_vanish is not None
        self._ends = [m for m in self._ends if m.t_vanish is not None and mole.t_vanish - m.t_vanish <= 2 * window]
        self._ends.append(mole)
        together = [m for m in self._ends if m.t_vanish is not None and abs(m.t_vanish - mole.t_vanish) <= window]
        if len(together) < self.config.scene_change_holes:
            return
        for other in together:
            other.mark(SCENE_CHANGE)
            other.scene = True
            life = self._life_of(other)
            if life is not None:
                other.held_until = other.t_appear + life + self._life_tol_s
        start = min(other.t_last_seen for other in together)
        self._unseen.append(_Unseen(start=start, end=t, blocking=False, scene=True))
        self._lower_floor(start, math.inf)

    # -- evidence -----------------------------------------------------------------------------

    def _follow_effects(self, found: list[tuple[Seen, ClassRole]], t: float, image: np.ndarray | None) -> None:
        live = [effect for effect in self._effects if t - effect.t_last <= _EFFECT_TRACK_S]
        taken: set[int] = set()
        for seen, role in sorted(found, key=lambda item: -item[0].confidence):
            x, y = _center(seen.box)
            width, height = seen.box[2] - seen.box[0], seen.box[3] - seen.box[1]
            best, best_step = None, math.inf
            for effect in live:
                if effect.class_id != seen.class_id or effect.uid in taken:
                    continue
                ex, ey = _center(effect.box)
                step_x = abs(x - ex) / max(width, effect.box[2] - effect.box[0], 1e-6)
                step_y = abs(y - ey) / max(height, effect.box[3] - effect.box[1], 1e-6)
                if step_x <= _EFFECT_STEP[0] and step_y <= _EFFECT_STEP[1] and step_x + step_y < best_step:
                    best, best_step = effect, step_x + step_y
            if best is None:
                self._effect_uid += 1
                best = Effect(uid=self._effect_uid, class_id=seen.class_id, role=role, t_first=t, t_last=t,
                              first_box=seen.box, box=seen.box, image=image,
                              owner=-1 if role is ClassRole.BONUS else None)  # a bonus is nobody's
                self._effects.append(best)
            else:
                best.t_last, best.box = t, seen.box
                best.frames += 1
            taken.add(best.uid)
        # An unclaimed effect is kept as long as an animal could still end and claim it; one covered by a
        # reward ends only once the board shows again
        horizon = self._effect_lead_s + self._vanish_s + self._effect_wait_s + self._scene_s + 0.5
        last_unseen = max((span.end for span in self._unseen), default=-math.inf)
        kept: list[Effect] = []
        for effect in self._effects:
            if t - effect.t_last <= _EFFECT_TRACK_S or (
                    effect.owner is None and (t - effect.t_first <= horizon or t - last_unseen <= horizon)):
                kept.append(effect)
            elif effect.owner is None:
                self.orphan_effects += 1
        self._effects = kept

    def _could_claim(self, mole: Mole, effect: Effect) -> bool:
        """The kill effect came up while this small mole could have been dying, inside its last box."""
        x, y = _center(effect.first_box)
        if not mole.t_appear <= effect.t_first:
            return False
        if mole.t_last_seen - self._effect_lead_s > effect.t_first:
            return False
        if mole.t_vanish is not None and effect.t_first > mole.t_vanish + self._effect_wait_s:
            return False
        return _inside(x, y, mole.box, self.config.effect_margin)

    def _claim(self) -> None:
        """Give each new kill effect to the vanished small mole it belongs to. A mole still there that may
        yet vanish with it makes it wait; two moles equally near make it nobody's, and both uncertain."""
        for effect in self._effects:
            if effect.owner is not None or effect.role not in KILL_ROLES:
                continue
            pending = [m for m in self._pending if not m.boss and m.effect is None and self._could_claim(m, effect)]
            if not pending:
                continue
            present = [s.mole for s in self._slots.values()
                       if s.mole is not None and not s.mole.boss and self._could_claim(s.mole, effect)]
            x, y = _center(effect.first_box)
            ranked = sorted(pending + present, key=lambda m: _distance(x, y, m.box))
            best = ranked[0]
            if best.t_vanish is None:
                continue  # rather the one still there: wait until it vanishes or stays
            if len(ranked) > 1:
                nearest, second = _distance(x, y, best.box), _distance(x, y, ranked[1].box)
                if nearest > _CLEAR_WINNER * second:
                    if ranked[1].t_vanish is None:
                        continue
                    effect.owner = -1
                    for mole in ranked:
                        if mole.t_vanish is not None and _distance(x, y, mole.box) * _CLEAR_WINNER <= nearest:
                            mole.mark(CONTESTED_EFFECT)
                    continue
            effect.owner = best.uid
            best.effect = effect

    def _bosses(self) -> list[Mole]:
        """Bosses not decided yet: standing in their place, or gone and waiting for their outcome."""
        bosses = [slot.mole for slot in self._slots.values() if slot.mole is not None and slot.mole.boss]
        bosses += [mole for mole in self._pending if mole.boss]
        return [mole for mole in bosses if mole.verdict is None]

    def _claim_boss(self, t: float) -> None:
        """Boss evidence. A 「X打掉」 where a boss stands says it may be going down, where one just stood that
        it was knocked down; seen on (also floating away), it is a sign of that boss for as long. A reward
        or a stolen class decides the boss waiting for it."""
        for effect in self._effects:
            if effect.role not in BOSS_EFFECT_ROLES:
                continue
            if effect.owner is None:
                if effect.role is ClassRole.BOSS_HIT:
                    self._knock_down(effect)
                else:
                    self._decide(effect, t)
            if effect.owner is None or effect.t_last != t:
                continue
            if effect.role is not ClassRole.BOSS_HIT:
                self._given[effect.class_id] = t
                continue
            boss = next((m for m in self._bosses() if m.uid == effect.owner), None)
            if boss is None:
                continue
            boss.t_sign = t
            x, y = _center(effect.box)
            if _inside(x, y, boss.box, self.config.effect_margin):
                boss.t_held = t
                boss.t_up = None  # its 「X打掉」 is on it: not standing up

    def _knock_down(self, effect: Effect) -> None:
        """A new 「X打掉」, given to the boss whose place it shows in, at least _HIT_WIDTH of that boss wide.
        One still standing may be going down (fall): it is knocked down once it is gone with the sign there
        (_end). One gone just before was knocked down. A 「X打掉」 in nobody's place is the small one floating
        away from a boss knocked down."""
        x, y = _center(effect.first_box)
        width = effect.first_box[2] - effect.first_box[0]
        kind = self._boss_of.get(effect.class_id)
        bosses = [m for m in self._bosses() if m.t_appear <= effect.t_first]
        there = [m for m in bosses if m.beaten is None and _inside(x, y, m.box, self.config.effect_margin)
                 and width >= _HIT_WIDTH * (m.box[2] - m.box[0])]
        # One gone a while ago is not knocked down by what shows now. And one of another type (its type or
        # the sign's misread: where it stands decides) only if it went this very moment: later, the sign is
        # the next boss coming up in its place
        own = [m for m in there if m.leading()[0] == kind
               and (m.t_vanish is None or effect.t_first <= m.t_vanish + self._effect_wait_s)]
        there = own or [m for m in there if m.t_vanish is None or effect.t_first <= m.t_vanish + self._vanish_s]
        if there:
            boss = min(there, key=lambda m: _distance(x, y, m.box))
            effect.owner = boss.uid
            if boss.t_vanish is None:  # still standing
                if effect.t_first - boss.t_held > _EFFECT_TRACK_S:
                    boss.t_fall = effect.t_first
                boss.fall = effect
            elif not self._time_up(boss, effect.t_first):
                boss.beaten = effect
            return
        beaten = [m for m in bosses if m.beaten is not None and (kind is None or m.leading()[0] == kind)]
        if beaten:  # the small one floating away from a boss knocked down
            effect.owner = min(beaten, key=lambda m: _distance(x, y, m.box)).uid

    def _falling(self, boss: Mole) -> bool:
        """Its 「X打掉」 came up where the boss stands and was seen about when the boss itself was seen last,
        or since: it may be going down. (One seen on standing long after the sign went is not.)"""
        return boss.fall is not None and boss.t_sign >= boss.t_last_seen - _FALL_WAIT_S

    def _down(self, bosses: list[Mole]) -> list[Mole]:
        """Those of these bosses that were knocked down; when none was, those that may be going down."""
        return [m for m in bosses if m.beaten is not None] or [m for m in bosses if self._falling(m)]

    def _stand_up(self, t: float) -> None:
        """A boss taken for knocked down that stands in its place again, long enough and without its 「X打掉」
        on it, was not knocked down (the model misread it), or it was and the next boss of its type came up
        in its place at once. Which of the two cannot be told: it is tapped again, and not counted."""
        for slot in self._slots.values():
            boss = slot.mole
            if (boss is not None and boss.beaten is not None and boss.verdict is None
                    and boss.t_up is not None and t - boss.t_up >= _STOOD_UP_S):
                boss.beaten = boss.fall = boss.t_up = None
                boss.t_sign = boss.t_held = boss.t_fall = -math.inf
                if boss.session_id == self.session_id:  # else: still there when its session ended (_release)
                    boss.mark(STOOD_UP)

    def _decide(self, effect: Effect, t: float) -> None:
        """A reward (ours) or a stolen class (somebody else's) for the boss of its type: the one knocked
        down, else the one that may be going down, else (its 「X打掉」 missed) the only one of the type. It
        shows wherever the boss stood, so where it is says nothing. Two bosses it may be for: neither is
        counted."""
        kind = self._boss_of.get(effect.class_id)
        bosses = [m for m in self._bosses() if m.t_appear <= effect.t_first]
        same = [m for m in bosses if kind is not None and m.leading()[0] == kind]
        chosen = self._down(same) or same
        if not chosen:
            if t - self._given.get(effect.class_id, -math.inf) <= _REPEAT_S:
                effect.owner = -1  # the one already given, seen again after a gap
                return
            chosen = self._down(bosses)  # the boss's type misread
        if not chosen:
            return  # nobody's, for now
        if len(chosen) > 1:
            effect.owner = -1
            for mole in chosen:
                mole.mark(CONTESTED_EFFECT)
            return
        boss = chosen[0]
        effect.owner = boss.uid
        boss.effect = effect
        boss.verdict = ClassRole.KILL_SELF if effect.role is ClassRole.BOSS_REWARD else ClassRole.KILL_OTHER
        slot = self._slots.get(boss.slot)
        if slot is not None and slot.mole is boss:
            self._end(slot, boss, t, vanished_at=None)
            slot.quiet_until = t + self._cooldown_s

    # -- outcomes -----------------------------------------------------------------------------

    def _settle(self, t: float) -> list[Settled]:
        out: list[Settled] = []
        waiting: list[Mole] = []
        for mole in self._pending:
            under_way = [click for click in mole.clicks if click.ok is None]
            if (under_way and t - max(click.t_sent for click in under_way) < _TAP_WAIT_S) or t < mole.settle_at:
                waiting.append(mole)
            elif mole.boss:
                decided = self._boss_outcome(mole, t)
                if decided is None:
                    waiting.append(mole)
                else:
                    self._finish(mole, decided[0], t, out, role=decided[1])
            elif mole.effect is None and (t < mole.deadline or t < mole.held_until):
                waiting.append(mole)
            elif mole.effect is not None:
                self._finish(mole, MoleOutcome.KILLED, t, out, role=mole.effect.role)
            else:
                if any(e.owner is None and e.role in KILL_ROLES and self._could_claim(mole, e) for e in self._effects):
                    mole.mark(CONTESTED_EFFECT)  # an effect that may be its own is still waiting for another
                self._judge_gone(mole, mole.t_last_seen - self._effect_lead_s, mole.deadline)
                self._finish(mole, MoleOutcome.ESCAPED, t, out)
        self._pending = waiting
        return out

    def _boss_outcome(self, boss: Mole, t: float) -> tuple[MoleOutcome, ClassRole | None] | None:
        """Killed (KILL_SELF: its reward; KILL_OTHER: stolen), escaped (timed out), or None: not yet."""
        if boss.verdict is not None:
            return MoleOutcome.KILLED, boss.verdict
        waited = t - max(boss.t_last_seen, boss.t_sign) >= self._reward_wait_s
        if boss.beaten is None:
            if not (waited or self._displaced(boss)):
                return None
            self._judge_gone(boss, boss.t_last_seen, boss.t_vanish if boss.t_vanish is not None else t)
            return MoleOutcome.ESCAPED, None
        if boss.leading()[0] in self._stolen_shown:  # only its own stolen class says it was stolen
            if not waited:
                return None
            boss.mark(BOSS_UNRESOLVED)
            return MoleOutcome.UNCERTAIN, None
        return (MoleOutcome.KILLED, ClassRole.KILL_OTHER) if waited or self._displaced(boss) else None

    def _displaced(self, boss: Mole) -> bool:
        """Another animal came up in the boss's place after the boss was last there."""
        region = self._regions.get(boss.slot)
        if region is None:
            return False
        since = max(boss.t_last_seen, boss.t_held)
        others = [self._slots[hole].mole for hole in region.holes if hole in self._slots]
        others += [self._slots[slot].mole for slot in self._sharing[boss.slot]]
        return any(other is not None and other is not boss and other.t_appear > since for other in others)

    def _tap_lost(self, mole: Mole) -> bool:
        """A tap of it fell on a reward (the screen took no taps then), and more taps followed: how many it
        took is off by that one. Its last tap may have knocked it out before the reward came."""
        for click in mole.clicks[:-1]:
            at = click.t_down if click.t_down is not None else click.t_sent
            if any(span.blocking and span.start - _BLOCK_LEAD_S <= at <= span.end for span in self._unseen):
                return True
        return False

    def _finish(self, mole: Mole, outcome: MoleOutcome, t: float, out: list[Settled], *,
                role: ClassRole | None = None) -> None:
        class_id, share = mole.leading()
        reason = mole.taint
        if reason is None:
            if class_id is None or share < self.config.min_vote_share:
                reason = TYPE_UNCLEAR
            elif any(click.ok is False for click in mole.clicks):
                reason = TAP_FAILED
            elif outcome is MoleOutcome.KILLED and len(mole.clicks) >= self._tap_limit(mole):
                reason = MAX_CLICKS  # knocked out after the taps stopped: how many it takes is not known
            elif outcome is MoleOutcome.KILLED and not mole.clicks:
                reason = NO_CLICKS
            elif outcome is MoleOutcome.KILLED and self._tap_lost(mole):
                reason = TAP_BLOCKED
        final = MoleOutcome.UNCERTAIN if reason is not None else outcome
        slot = self._slots.get(mole.slot)
        if slot is not None:
            slot.last = (final, role, class_id, len(mole.clicks))
        if mole.session_id is None:
            return
        effect = mole.effect if mole.effect is not None else mole.beaten
        out.append(Settled(
            uid=mole.uid, session_id=mole.session_id, slot=mole.slot, class_id=class_id,
            class_name=self.name(class_id), vote_share=share,
            votes={self.name(key) or str(key): count for key, count in sorted(mole.votes.items())},
            frames=mole.frames, outcome=final, reason=reason,
            effect_class=self.name(effect.class_id) if effect else None, effect_role=role,
            clicks=tuple(mole.clicks), box=mole.box, effect_box=effect.first_box if effect else None,
            t_appear=mole.t_appear, t_confirm=mole.t_confirm, t_last_seen=mole.t_last_seen,
            t_vanish=mole.t_vanish, t_effect=effect.t_first if effect else None, t_decided=t,
            image_appear=mole.image_appear, image_last=mole.image_last,
            image_effect=effect.image if effect else None,
        ))

    # -- what the loop and the page need ------------------------------------------------------

    def _tap_limit(self, mole: Mole) -> int:
        return self.config.max_clicks_per_boss if mole.boss else self.config.max_clicks_per_mole

    def targets(self) -> list[Target]:
        """Nothing while a reward is on the screen; never a boss knocked down, nor one that may be going
        down just now."""
        if self.session_id is None or self.reward_showing:
            return []
        out: list[Target] = []
        for slot in self._slots.values():
            mole, seen = slot.mole, slot.seen
            if mole is None or seen is None or mole.session_id is None:
                continue
            if mole.beaten is not None or mole.verdict is not None:
                continue
            if (mole.fall is not None and mole.t_last_seen - mole.t_held <= self._effect_lead_s
                    and mole.t_last_seen - mole.t_fall <= _FALL_WAIT_S):
                continue  # its 「X打掉」 was on it a moment ago: it may be going down
            if len(mole.clicks) >= self._tap_limit(mole):
                continue
            out.append(Target(slot=slot.index, uid=mole.uid, box=seen.box, clicks=len(mole.clicks),
                              t_confirm=mole.t_confirm))
        return out

    def boss_up(self) -> bool:
        """A boss stands in its place and is still to be hit: one of this session, not knocked down, below
        its tap limit. Whether this very frame shows it does not matter (targets() asks for that): a boss
        the model misses for a frame, or one behind a reward, is still up."""
        if self.session_id is None:
            return False
        return any(
            mole is not None and mole.boss and mole.session_id is not None and mole.beaten is None
            and mole.verdict is None and len(mole.clicks) < self._tap_limit(mole)
            for mole in (slot.mole for slot in self._slots.values()))

    def add_click(self, uid: int, click: Click) -> bool:
        """Count a tap ordered on a present animal; False when it is no longer there."""
        for slot in self._slots.values():
            if slot.mole is not None and slot.mole.uid == uid:
                slot.mole.clicks.append(click)
                return True
        return False

    def view(self, t: float) -> list[SlotView]:
        """Holes in order, then the boss slots in order."""
        # A slot whose animal is gone shows it (the newest, if more wait) until its outcome is decided
        ended = {mole.slot: mole for mole in self._pending}
        out: list[SlotView] = []
        for slot in sorted(self._slots.values(), key=lambda s: (s.index < 0, abs(s.index))):
            mole = slot.mole
            shown = mole
            if mole is not None:
                if mole.beaten is not None or mole.verdict is not None:
                    state = HoleState.BEATEN
                else:
                    state = HoleState.HITTING if mole.clicks else HoleState.CONFIRMED
            elif slot.index in ended:
                shown = ended[slot.index]
                state = HoleState.BEATEN if shown.beaten is not None else HoleState.ENDED
            elif t < slot.quiet_until:
                state = HoleState.COOLDOWN
            else:
                state = HoleState.EMPTY
            region = self._regions.get(slot.index)
            last = slot.last
            out.append(SlotView(
                slot=slot.index, holes=region.holes if region is not None else (slot.index,), state=state,
                class_id=shown.leading()[0] if shown else None, clicks=len(shown.clicks) if shown else 0,
                seen=slot.seen, mole_uid=mole.uid if mole else None,
                last_outcome=last[0] if last else None, last_effect_role=last[1] if last else None,
                last_class_id=last[2] if last else None, last_clicks=last[3] if last else None,
            ))
        return out

    @property
    def pending(self) -> int:
        return len(self._pending)

    def anchors(self, detections: Sequence[Detection]) -> list[tuple[float, float]]:
        """Bottom middles of the sure moles (not bosses) of a frame: what hole calibration clusters."""
        return [
            ((found.x1 + found.x2) / 2, found.y2) for found in detections
            if self.role(found.class_id) is ClassRole.MOLE and found.confidence >= self.config.confidence
        ]
