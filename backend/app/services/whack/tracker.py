"""Per-hole state machines: what is in each hole, when it came and went, and whether it was knocked out.

Pure logic, no threads and no I/O: frames with their detections go in, settled moles come out. The
engine calls it from its loop thread only. Times are time.perf_counter() seconds.

A slot is a hole (0, 1, 2 … in reading order) or the boss slot (-1), where the big animals that are not
bound to a hole go, one at a time. Every slot runs

    EMPTY ──(seen in appear_frames frames over appear_ms)──▶ CONFIRMED ──(first tap)──▶ HITTING
      ▲                                                          │                         │
      │                                        (not seen in vanish_frames frames over vanish_ms)
      │                                                          ▼                         ▼
    COOLDOWN ◀──────────────(nothing new for cooldown_ms)─────── ENDED (waiting for the outcome)

A mole that vanished waits in the pending list for its outcome, while its hole may already show the
next one:

    killed     a kill effect (赚钱 / 被抢) first seen inside its last box, between effect_lead before it was
               last seen and effect_wait after it vanished
    escaped    effect_wait went by, every frame of it was seen, and no such effect came
    uncertain  the rest, with a reason: frames missing (frame_gap), several holes emptied at once
               (scene_change), an effect between two moles (contested_effect), no clear type
               (type_unclear), killed without a tap of ours (no_clicks), a tap that failed (tap_failed),
               the tap limit reached (max_clicks), there before the session began (started_midway),
               still there when it ended (stopped)

Its type is the class seen in most of its frames. A mole replaced by another animal without a gap (the
hole changed animals) ends once the other one is steady: switch_frames frames over switch_ms.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from app.clients.detector import Detection
from app.core.enums import ClassRole, HoleState, MoleOutcome
from app.services.whack.config import Holes, WhackConfig

BOSS_SLOT = -1
Box = tuple[float, float, float, float]  # x1, y1, x2, y2 as fractions of the frame

# Why a mole is uncertain (mole_events.reason)
FRAME_GAP = "frame_gap"
SCENE_CHANGE = "scene_change"
CONTESTED_EFFECT = "contested_effect"
TYPE_UNCLEAR = "type_unclear"
NO_CLICKS = "no_clicks"
TAP_FAILED = "tap_failed"
MAX_CLICKS = "max_clicks"
STARTED_MIDWAY = "started_midway"
STOPPED = "stopped"
REASONS = (FRAME_GAP, SCENE_CHANGE, CONTESTED_EFFECT, TYPE_UNCLEAR, NO_CLICKS, TAP_FAILED, MAX_CLICKS,
           STARTED_MIDWAY, STOPPED)

KILL_ROLES = (ClassRole.KILL_SELF, ClassRole.KILL_OTHER)
TARGET_ROLES = (ClassRole.MOLE, ClassRole.BOSS)

_EFFECT_TRACK_S = 0.5  # an effect not seen for this long is gone; seen again later, it is another one
_EFFECT_STEP = (1.5, 3.0)  # an effect moves at most this many of its widths / heights a frame (it floats up)
_CLEAR_WINNER = 0.7  # an effect is a mole's when it is this much nearer to it than to the next one
_TAP_WAIT_S = 2.0  # a mole waits at most this long for a tap under way before it is settled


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


@dataclass(frozen=True, slots=True)
class Seen:
    """One detection, in the frame it was made in."""

    class_id: int
    confidence: float
    box: Box


@dataclass(slots=True)
class Click:
    """One tap on a mole; t_down, t_up and ok are filled in when the tap is done."""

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


@dataclass(slots=True)
class Effect:
    """One kill effect, followed over the frames it is seen in."""

    uid: int
    class_id: int
    role: ClassRole
    t_first: float
    t_last: float
    first_box: Box  # where it came up; it floats away later
    box: Box
    image: np.ndarray | None
    frames: int = 1
    owner: int | None = None  # uid of the mole it was given to; -1: nobody's for sure


@dataclass(slots=True)
class _Candidate:
    """Something seen in an empty slot, not yet long enough to be a mole."""

    t_first: float
    frames: int = 0
    votes: dict[int, int] = field(default_factory=dict)


@dataclass(slots=True)
class _Switch:
    """Another animal seen where a mole is: the mole may have been replaced."""

    class_id: int
    t_first: float
    old_box: Box  # the mole as seen last before; restored when it was replaced indeed
    old_t: float
    old_image: np.ndarray | None
    frames: int = 0


@dataclass(slots=True)
class Mole:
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
    clicks: list[Click] = field(default_factory=list)
    misses: int = 0  # frames in a row it was not seen in
    t_first_miss: float | None = None
    t_vanish: float | None = None  # the first frame it was no longer seen in
    t_ended: float | None = None  # when the vanish was decided
    settle_at: float = math.inf  # no outcome before this (a scene change may still show up)
    deadline: float = math.inf  # escaped when no kill effect came by then
    effect: Effect | None = None
    taint: str | None = None  # the first reason it cannot be counted
    switch: _Switch | None = None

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
    """A mole with its outcome: what the store writes."""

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
    effect_class: str | None
    effect_role: ClassRole | None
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
    state: HoleState
    class_id: int | None  # the present mole's type so far; ended: the type of the one waiting for its outcome
    clicks: int
    seen: Seen | None  # what this frame shows there
    mole_uid: int | None
    last_outcome: MoleOutcome | None  # of the mole settled last in this slot
    last_class_id: int | None
    last_clicks: int | None


@dataclass(frozen=True, slots=True)
class Target:
    """A mole that can be tapped now: seen in this frame, in a session, below the tap limit."""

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
    last: tuple[MoleOutcome, int | None, int] | None = None  # outcome, class, taps of the last settled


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
        self.frames = 0
        self.orphan_effects = 0  # effects nobody could be given (diagnostics)
        self._slots: dict[int, _Slot] = {}
        self.holes = holes
        self.configure(config)
        self.set_holes(holes)

    # -- settings -----------------------------------------------------------------------------

    def configure(self, config: WhackConfig) -> None:
        self.config = config
        self._roles = {class_id: config.role(name) for class_id, name in self._names.items()}
        self._appear_s = config.appear_ms / 1000
        self._vanish_s = config.vanish_ms / 1000
        self._switch_s = config.switch_ms / 1000
        self._cooldown_s = config.cooldown_ms / 1000
        self._effect_wait_s = config.effect_wait_ms / 1000
        self._effect_lead_s = config.effect_lead_ms / 1000
        self._gap_s = config.max_frame_gap_ms / 1000
        self._scene_s = config.scene_change_ms / 1000

    def set_holes(self, holes: Holes) -> None:
        """Moles in holes are forgotten (the engine allows this outside sessions only); the boss stays."""
        self.holes = holes
        boss = self._slots.get(BOSS_SLOT) or _Slot(BOSS_SLOT)
        self._slots = {index: _Slot(index) for index in range(len(holes.points))}
        self._slots[BOSS_SLOT] = boss

    def role(self, class_id: int) -> ClassRole:
        return self._roles.get(class_id, ClassRole.IGNORE)

    def name(self, class_id: int | None) -> str | None:
        return None if class_id is None else self._names.get(class_id, str(class_id))

    # -- sessions -----------------------------------------------------------------------------

    def begin_session(self, session_id: int) -> None:
        """From now on moles are recorded; those already there are, but not counted (started_midway)."""
        self.session_id = session_id
        for slot in self._slots.values():
            if slot.mole is not None:
                slot.mole.session_id = session_id
                slot.mole.mark(STARTED_MIDWAY)

    def end_session(self, t: float) -> list[Settled]:
        """Moles still there are settled as uncertain (stopped); those that vanished still get their outcome."""
        out: list[Settled] = []
        for slot in self._slots.values():
            mole = slot.mole
            if mole is None or mole.session_id is None:
                continue
            mole.mark(STOPPED)
            self._finish(mole, MoleOutcome.UNCERTAIN, t, out)
            mole.session_id = None  # followed on, never recorded again
            mole.clicks = []
        self.session_id = None
        return out

    def flush(self, t: float) -> list[Settled]:
        """Everything still open, settled now: the device is going away."""
        out = self.end_session(t) if self.session_id is not None else []
        for mole in self._pending:
            if mole.effect is None:
                mole.mark(STOPPED)
            self._finish(mole, MoleOutcome.KILLED if mole.effect is not None else MoleOutcome.UNCERTAIN, t, out)
        self._pending = []
        return out

    # -- frames -------------------------------------------------------------------------------

    def update(self, *, t: float, width: int, height: int, detections: Sequence[Detection],
               image: np.ndarray | None = None) -> list[Settled]:
        """One frame: t is when it arrived. Returns the moles of a session whose outcome is now known."""
        if self._last_t is not None and t - self._last_t > self._gap_s:
            self._mark_all(FRAME_GAP)
        self._last_t = t
        self.frames += 1
        seen_in, effects = self._assign(detections, width, height)
        self._follow_effects(effects, t, image)
        for slot in self._slots.values():
            self._step(slot, seen_in.get(slot.index), t, image)
        self._claim()
        return self._settle(t)

    def _mark_all(self, reason: str) -> None:
        for slot in self._slots.values():
            slot.candidate = None
            if slot.mole is not None:
                slot.mole.mark(reason)
        for mole in self._pending:
            mole.mark(reason)

    def _assign(self, detections: Sequence[Detection], width: int, height: int
                ) -> tuple[dict[int, Seen], list[tuple[Seen, ClassRole]]]:
        """Each mole to the nearest hole around its bottom middle, each boss to the boss slot (the surest
        one per slot), kill effects apart. Everything else is not followed."""
        config = self.config
        aspect = width / height if height else 1.0
        points, radius = self.holes.points, self.holes.radius
        slots: dict[int, Seen] = {}
        effects: list[tuple[Seen, ClassRole]] = []
        for found in detections:
            role = self.role(found.class_id)
            seen = Seen(found.class_id, float(found.confidence), (found.x1, found.y1, found.x2, found.y2))
            if role in KILL_ROLES:
                if found.confidence >= config.effect_confidence:
                    effects.append((seen, role))
                continue
            if role not in TARGET_ROLES or found.confidence < config.confidence:
                continue
            if role is ClassRole.BOSS:
                index: int | None = BOSS_SLOT
            else:
                anchor_x, anchor_y = (found.x1 + found.x2) / 2, found.y2
                index, nearest = None, radius
                for number, hole in enumerate(points):
                    distance = math.hypot((anchor_x - hole.x) * aspect, anchor_y - hole.y)
                    if distance <= nearest:
                        index, nearest = number, distance
                if index is None:
                    continue
            held = slots.get(index)
            if held is None or seen.confidence > held.confidence:
                slots[index] = seen
        return slots, effects

    # -- one slot -----------------------------------------------------------------------------

    def _step(self, slot: _Slot, seen: Seen | None, t: float, image: np.ndarray | None) -> None:
        slot.seen = seen
        mole = slot.mole
        if mole is not None:
            if seen is None:
                self._miss(slot, mole, t)
            else:
                self._observe(slot, mole, seen, t, image)
            return
        if seen is None or t < slot.quiet_until:
            slot.candidate = None
            return
        candidate = slot.candidate
        if candidate is None:
            candidate = slot.candidate = _Candidate(t_first=t)
        candidate.frames += 1
        candidate.votes[seen.class_id] = candidate.votes.get(seen.class_id, 0) + 1
        if candidate.frames >= self.config.appear_frames and t - candidate.t_first >= self._appear_s:
            self._uid += 1
            slot.mole = Mole(
                uid=self._uid, slot=slot.index, session_id=self.session_id, t_appear=candidate.t_first,
                t_confirm=t, votes=dict(candidate.votes), frames=candidate.frames, box=seen.box,
                t_last_seen=t, image_appear=image, image_last=image,
            )
            slot.candidate = None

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
                switch = mole.switch = _Switch(class_id=seen.class_id, t_first=t, old_box=mole.box,
                                               old_t=mole.t_last_seen, old_image=mole.image_last)
            switch.frames += 1
        mole.frames += 1
        mole.box, mole.t_last_seen, mole.image_last = seen.box, t, image
        mole.misses, mole.t_first_miss = 0, None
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
        """The hole changed animals: the old one ended when the new one came, taps since are the new one's."""
        switch = old.switch
        assert switch is not None
        old.switch = None
        old.frames -= switch.frames
        old.box, old.t_last_seen, old.image_last = switch.old_box, switch.old_t, switch.old_image
        self._uid += 1
        new = Mole(
            uid=self._uid, slot=slot.index, session_id=self.session_id, t_appear=switch.t_first, t_confirm=t,
            votes={switch.class_id: switch.frames}, frames=switch.frames, box=seen.box, t_last_seen=t,
            image_appear=image, image_last=image,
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
        mole.settle_at = t + self._scene_s
        mole.deadline = mole.t_vanish + self._effect_wait_s
        self._pending.append(mole)
        self._check_scene(mole)

    def _check_scene(self, mole: Mole) -> None:
        """scene_change_holes slots emptied within scene_change_ms: the screen changed, nobody knows why."""
        window = self._scene_s
        assert mole.t_vanish is not None
        self._ends = [m for m in self._ends if m.t_vanish is not None and mole.t_vanish - m.t_vanish <= 2 * window]
        self._ends.append(mole)
        together = [m for m in self._ends if m.t_vanish is not None and abs(m.t_vanish - mole.t_vanish) <= window]
        if len(together) >= self.config.scene_change_holes:
            for other in together:
                other.mark(SCENE_CHANGE)

    # -- kill effects -------------------------------------------------------------------------

    def _follow_effects(self, found: list[tuple[Seen, ClassRole]], t: float, image: np.ndarray | None) -> None:
        live = [effect for effect in self._effects if t - effect.t_last <= _EFFECT_TRACK_S]
        taken: set[int] = set()
        for seen, role in sorted(found, key=lambda item: -item[0].confidence):
            x, y = _center(seen.box)
            width, height = seen.box[2] - seen.box[0], seen.box[3] - seen.box[1]
            best, best_step = None, math.inf
            for effect in live:
                if effect.role is not role or effect.uid in taken:
                    continue
                ex, ey = _center(effect.box)
                step_x = abs(x - ex) / max(width, effect.box[2] - effect.box[0], 1e-6)
                step_y = abs(y - ey) / max(height, effect.box[3] - effect.box[1], 1e-6)
                if step_x <= _EFFECT_STEP[0] and step_y <= _EFFECT_STEP[1] and step_x + step_y < best_step:
                    best, best_step = effect, step_x + step_y
            if best is None:
                self._effect_uid += 1
                best = Effect(uid=self._effect_uid, class_id=seen.class_id, role=role, t_first=t, t_last=t,
                              first_box=seen.box, box=seen.box, image=image)
                self._effects.append(best)
            else:
                best.t_last, best.box = t, seen.box
                best.frames += 1
            taken.add(best.uid)
        # An unclaimed effect is kept as long as a mole could still end and claim it
        horizon = self._effect_lead_s + self._vanish_s + self._effect_wait_s + self._scene_s + 0.5
        kept: list[Effect] = []
        for effect in self._effects:
            if t - effect.t_last <= _EFFECT_TRACK_S or (effect.owner is None and t - effect.t_first <= horizon):
                kept.append(effect)
            elif effect.owner is None:
                self.orphan_effects += 1
        self._effects = kept

    def _could_claim(self, mole: Mole, effect: Effect) -> bool:
        """The effect came up while this mole could have been dying, inside its last box."""
        x, y = _center(effect.first_box)
        if not mole.t_appear <= effect.t_first:
            return False
        if mole.t_last_seen - self._effect_lead_s > effect.t_first:
            return False
        if mole.t_vanish is not None and effect.t_first > mole.t_vanish + self._effect_wait_s:
            return False
        return _inside(x, y, mole.box, self.config.effect_margin)

    def _claim(self) -> None:
        """Give each new effect to the vanished mole it belongs to. A mole still there that may yet vanish
        with it makes it wait; two moles equally near make it nobody's, and both uncertain."""
        for effect in self._effects:
            if effect.owner is not None:
                continue
            pending = [m for m in self._pending if m.effect is None and self._could_claim(m, effect)]
            if not pending:
                continue
            present = [s.mole for s in self._slots.values() if s.mole is not None and self._could_claim(s.mole, effect)]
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

    # -- outcomes -----------------------------------------------------------------------------

    def _settle(self, t: float) -> list[Settled]:
        out: list[Settled] = []
        waiting: list[Mole] = []
        for mole in self._pending:
            under_way = [click for click in mole.clicks if click.ok is None]
            if under_way and t - max(click.t_sent for click in under_way) < _TAP_WAIT_S:
                waiting.append(mole)
            elif t < mole.settle_at or (mole.effect is None and t < mole.deadline):
                waiting.append(mole)
            elif mole.effect is not None:
                self._finish(mole, MoleOutcome.KILLED, t, out)
            else:
                if any(e.owner is None and self._could_claim(mole, e) for e in self._effects):
                    mole.mark(CONTESTED_EFFECT)  # an effect that may be its own is still waiting for another
                self._finish(mole, MoleOutcome.ESCAPED, t, out)
        self._pending = waiting
        return out

    def _finish(self, mole: Mole, outcome: MoleOutcome, t: float, out: list[Settled]) -> None:
        class_id, share = mole.leading()
        reason = mole.taint
        if reason is None:
            if class_id is None or share < self.config.min_vote_share:
                reason = TYPE_UNCLEAR
            elif any(click.ok is False for click in mole.clicks):
                reason = TAP_FAILED
            elif len(mole.clicks) >= self.config.max_clicks_per_mole:
                reason = MAX_CLICKS
            elif outcome is MoleOutcome.KILLED and not mole.clicks:
                reason = NO_CLICKS
        final = MoleOutcome.UNCERTAIN if reason is not None else outcome
        slot = self._slots.get(mole.slot)
        if slot is not None:
            slot.last = (final, class_id, len(mole.clicks))
        if mole.session_id is None:
            return
        effect = mole.effect
        out.append(Settled(
            uid=mole.uid, session_id=mole.session_id, slot=mole.slot, class_id=class_id,
            class_name=self.name(class_id), vote_share=share,
            votes={self.name(key) or str(key): count for key, count in sorted(mole.votes.items())},
            frames=mole.frames, outcome=final, reason=reason,
            effect_class=self.name(effect.class_id) if effect else None,
            effect_role=effect.role if effect else None,
            clicks=tuple(mole.clicks), box=mole.box, effect_box=effect.first_box if effect else None,
            t_appear=mole.t_appear, t_confirm=mole.t_confirm, t_last_seen=mole.t_last_seen,
            t_vanish=mole.t_vanish, t_effect=effect.t_first if effect else None, t_decided=t,
            image_appear=mole.image_appear, image_last=mole.image_last,
            image_effect=effect.image if effect else None,
        ))

    # -- what the loop and the page need ------------------------------------------------------

    def targets(self) -> list[Target]:
        if self.session_id is None:
            return []
        out: list[Target] = []
        for slot in self._slots.values():
            mole, seen = slot.mole, slot.seen
            if mole is None or seen is None or mole.session_id is None:
                continue
            if len(mole.clicks) >= self.config.max_clicks_per_mole:
                continue
            out.append(Target(slot=slot.index, uid=mole.uid, box=seen.box, clicks=len(mole.clicks),
                              t_confirm=mole.t_confirm))
        return out

    def add_click(self, uid: int, click: Click) -> bool:
        """Count a tap ordered on a present mole; False when it is no longer there."""
        for slot in self._slots.values():
            if slot.mole is not None and slot.mole.uid == uid:
                slot.mole.clicks.append(click)
                return True
        return False

    def view(self, t: float) -> list[SlotView]:
        """Holes in order, then the boss slot."""
        # A hole whose mole is gone shows that mole (the newest, if more wait) until its outcome is decided
        ended = {mole.slot: mole for mole in self._pending}
        out: list[SlotView] = []
        for slot in sorted(self._slots.values(), key=lambda s: (s.index < 0, s.index)):
            mole = slot.mole
            shown = mole
            if mole is not None:
                state = HoleState.HITTING if mole.clicks else HoleState.CONFIRMED
            elif slot.index in ended:
                state, shown = HoleState.ENDED, ended[slot.index]
            elif t < slot.quiet_until:
                state = HoleState.COOLDOWN
            else:
                state = HoleState.EMPTY
            last = slot.last
            out.append(SlotView(
                slot=slot.index, state=state, class_id=shown.leading()[0] if shown else None,
                clicks=len(shown.clicks) if shown else 0, seen=slot.seen, mole_uid=mole.uid if mole else None,
                last_outcome=last[0] if last else None, last_class_id=last[1] if last else None,
                last_clicks=last[2] if last else None,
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
