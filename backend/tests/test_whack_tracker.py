"""The hole state machines, the tap scheduler and hole calibration: pure logic, fed frame by frame."""

from __future__ import annotations

import dataclasses
import math
import random
import unittest

from app.core import errors
from app.core.enums import ClassRole, HoleState, MoleOutcome
from app.services.whack.calibrate import cluster_holes
from app.services.whack.config import (
    DEFAULT_BOSS_REGIONS,
    DEFAULT_HOLES,
    Hole,
    Holes,
    WhackConfig,
    config_from_json,
    holes_from_json,
)
from app.services.whack.scheduler import Scheduler
from app.services.whack.tracker import (
    BOSS_SLOT,
    BOSS_UNRESOLVED,
    CONTESTED_EFFECT,
    FRAME_GAP,
    HIDDEN,
    LEFT as LEFT_BOARD,
    MAX_CLICKS,
    NO_CLICKS,
    SCENE_CHANGE,
    STARTED_MIDWAY,
    STOOD_UP,
    STOPPED,
    TAP_BLOCKED,
    TYPE_UNCLEAR,
    VANISHED_EARLY,
    Click,
    Target,
    Tracker,
    region_slot,
)
from tests.whack_support import (
    BEAR,
    BEAR_HIT,
    BEAR_REWARD,
    BEAR_STOLEN,
    BOSS_BOXES,
    DOG,
    KEY,
    KNOCKED,
    LION,
    LION_HIT,
    LION_REWARD,
    MOLE,
    MOUSE,
    NAMES,
    REWARD_BOX,
    STOLEN,
    detection,
    effect_box,
    mole_box,
)

WIDTH, HEIGHT = 1280, 592
LEFT, MIDDLE, RIGHT = region_slot(0), region_slot(1), region_slot(2)  # holes 1·4·5, 2·5·6, 3·6·7


class Feed:
    """Frames at a steady rate, the settled moles collected."""

    def __init__(self, tracker: Tracker, fps: float = 30.0) -> None:
        self.tracker = tracker
        self.t = 100.0
        self.dt = 1.0 / fps
        self.settled = []

    def frame(self, *found, gap: float | None = None) -> None:
        self.t += self.dt if gap is None else gap
        self.settled += self.tracker.update(t=self.t, width=WIDTH, height=HEIGHT, detections=list(found))

    def frames(self, count: int, *found) -> None:
        for _ in range(count):
            self.frame(*found)

    def seconds(self, seconds: float, *found) -> None:
        self.frames(math.ceil(seconds / self.dt), *found)

    def tap(self, slot: int, *, ok: bool = True) -> Click:
        target = next(t for t in self.tracker.targets() if t.slot == slot)
        click = Click(slot=slot, x=100, y=100, width=WIDTH, height=HEIGHT, frame_seq=0, t_frame=self.t,
                      t_sent=self.t, t_down=self.t, t_up=self.t + 0.01, ok=ok)
        self.assertTrue(self.tracker.add_click(target.uid, click))
        return click

    def assertTrue(self, value) -> None:  # noqa: N802 - unittest style
        assert value

    def state(self, slot: int) -> HoleState:
        return next(view.state for view in self.tracker.view(self.t) if view.slot == slot)


def mouse(hole: int, class_id: int = MOUSE, confidence: float = 0.9):
    return detection(class_id, mole_box(DEFAULT_HOLES, hole), confidence)


def money(hole: int, class_id: int = KNOCKED):
    return detection(class_id, effect_box(mole_box(DEFAULT_HOLES, hole)), 0.8)


def boss(place: int, class_id: int = LION, confidence: float = 0.9):
    return detection(class_id, BOSS_BOXES[place], confidence)


def hit(place: int, class_id: int = LION_HIT):
    """A boss knocked down: its 「X打掉」 where it stood."""
    return detection(class_id, BOSS_BOXES[place], 0.8)


def soul(x: float, class_id: int = LION_HIT):
    """The small 「X打掉」 floating away afterwards."""
    return detection(class_id, (x, 0.30, x + 0.05, 0.36), 0.8)


def reward(class_id: int = LION_REWARD):
    return detection(class_id, REWARD_BOX, 0.8)


def key():
    """The key: a bonus that comes at random, big in the middle like a reward."""
    return detection(KEY, REWARD_BOX, 0.8)


class TrackerCase(unittest.TestCase):
    def setUp(self) -> None:
        # No lifetimes: gone without a kill effect is escaped, whenever it goes (LifetimeCase has them)
        self.config = WhackConfig(class_life_ms={})
        self.tracker = Tracker(self.config, DEFAULT_HOLES, NAMES)
        self.feed = Feed(self.tracker)

    def kill(self, hole: int, taps: int, *, effect_after: float = 0.4, effect: int = KNOCKED) -> None:
        """A mole in hole seen 10 frames, tapped, gone, and its effect after effect_after seconds."""
        feed = self.feed
        feed.frames(10, mouse(hole))
        for _ in range(taps):
            feed.tap(hole)
            feed.frames(3, mouse(hole))
        feed.seconds(effect_after)
        feed.seconds(0.3, money(hole, effect))
        feed.seconds(1.0)

    # -- appearing and vanishing --------------------------------------------------------------

    def test_a_flicker_is_not_a_mole(self) -> None:
        self.feed.frames(2, mouse(0))
        self.assertEqual(self.feed.state(0), HoleState.EMPTY)
        self.feed.frames(5, mouse(0))
        self.assertEqual(self.feed.state(0), HoleState.CONFIRMED)

    def test_appear_needs_time_as_well_as_frames(self) -> None:
        feed = Feed(self.tracker, fps=120.0)
        feed.frames(10, mouse(0))  # 10 frames in 83 ms < 120 ms
        self.assertEqual(feed.state(0), HoleState.EMPTY)
        feed.frames(6, mouse(0))
        self.assertEqual(feed.state(0), HoleState.CONFIRMED)

    def test_a_missed_frame_does_not_end_a_mole(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.frames(2)
        feed.frames(3, mouse(0))
        self.assertEqual(feed.state(0), HoleState.CONFIRMED)
        self.assertEqual(self.tracker.pending, 0)

    def test_states_through_a_kill(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(3))
        self.assertEqual(feed.state(3), HoleState.CONFIRMED)
        feed.tap(3)
        feed.frame(mouse(3))
        self.assertEqual(feed.state(3), HoleState.HITTING)
        feed.seconds(0.3)
        self.assertEqual(feed.state(3), HoleState.ENDED)
        feed.seconds(0.3, money(3))
        feed.seconds(0.5)
        self.assertEqual(feed.state(3), HoleState.EMPTY)
        self.assertEqual([s.outcome for s in feed.settled], [MoleOutcome.KILLED])

    def test_cooldown_ignores_what_shows_right_after(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.seconds(0.3)  # vanished
        feed.frames(1, mouse(0))
        self.assertIn(feed.state(0), (HoleState.COOLDOWN, HoleState.ENDED))
        self.assertIsNone(next(v for v in self.tracker.view(feed.t) if v.slot == 0).mole_uid)

    # -- outcomes -----------------------------------------------------------------------------

    def test_killed_with_its_taps_and_type(self) -> None:
        self.tracker.begin_session(7)
        self.kill(0, 3)
        [mole] = self.feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.KILLED)
        self.assertIsNone(mole.reason)
        self.assertEqual(len(mole.clicks), 3)
        self.assertEqual(mole.class_name, "老鼠")
        self.assertEqual(mole.effect_class, "小怪打掉")
        self.assertIs(mole.effect_role, ClassRole.KILL_SELF)
        self.assertEqual(mole.session_id, 7)
        self.assertEqual(mole.slot, 0)
        self.assertLess(mole.t_last_seen, mole.t_vanish)
        self.assertLess(mole.t_vanish, mole.t_effect)

    def test_robbed_counts_as_killed_by_somebody_else(self) -> None:
        self.tracker.begin_session(1)
        self.kill(2, 1, effect=STOLEN)
        [mole] = self.feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.KILLED)
        self.assertIs(mole.effect_role, ClassRole.KILL_OTHER)

    def test_escaped_without_an_effect(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(5))
        feed.tap(5)
        feed.seconds(1.0)
        self.assertEqual(feed.settled, [])  # still waiting for an effect
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.ESCAPED)
        self.assertEqual(len(mole.clicks), 1)

    def test_an_effect_that_came_up_before_it_vanished(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(1))
        feed.tap(1)
        feed.frames(4, mouse(1), money(1))  # the effect while the mole is still seen
        feed.seconds(1.0, money(1))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.KILLED)

    def test_an_effect_elsewhere_is_not_its(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(0.4)
        feed.seconds(0.3, money(9))
        feed.seconds(3.5)  # long enough for the stray effect to be given up
        [mole] = feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.ESCAPED)
        self.assertEqual(self.tracker.orphan_effects, 1)

    def test_too_late_an_effect_is_not_its(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(0.3)
        feed.seconds(1.6)  # past effect_wait
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        self.assertEqual([m.outcome for m in feed.settled], [MoleOutcome.ESCAPED])

    def test_killed_without_a_tap_of_ours_is_uncertain(self) -> None:
        self.tracker.begin_session(1)
        self.kill(4, 0)
        [mole] = self.feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, NO_CLICKS))

    def test_nothing_is_recorded_outside_a_session(self) -> None:
        self.kill(0, 0)
        self.assertEqual(self.feed.settled, [])

    # -- the type ------------------------------------------------------------------------------

    def test_the_type_is_the_class_seen_most(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(6, mouse(0, MOUSE))
        feed.frames(2, mouse(0, MOLE))
        feed.frames(6, mouse(0, MOUSE))
        feed.tap(0)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual(mole.class_name, "老鼠")
        self.assertEqual(mole.votes, {"老鼠": 12, "鼹鼠": 2})
        self.assertAlmostEqual(mole.vote_share, 12 / 14)

    def test_no_clear_type_is_uncertain(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        for _ in range(4):  # three classes in turn: none above half
            feed.frame(mouse(0, MOUSE))
            feed.frame(mouse(0, MOLE))
            feed.frame(mouse(0, DOG))
        feed.tap(0)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, TYPE_UNCLEAR))

    def test_another_animal_in_the_same_hole_is_another_mole(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(20, mouse(6, MOUSE))
        first = feed.tap(6)
        feed.frames(3, mouse(6, MOUSE))
        feed.seconds(1.0, mouse(6, DOG))  # the hole changed animals, no gap
        second = feed.tap(6)
        feed.frames(3, mouse(6, DOG))
        feed.seconds(2.0)
        moles = sorted(feed.settled, key=lambda m: m.t_appear)
        self.assertEqual([m.class_name for m in moles], ["老鼠", "小狗"])
        self.assertEqual([m.clicks for m in moles], [(first,), (second,)])
        self.assertEqual([m.outcome for m in moles], [MoleOutcome.ESCAPED, MoleOutcome.ESCAPED])
        self.assertAlmostEqual(moles[0].t_vanish, moles[1].t_appear)

    def test_a_steady_different_class_from_the_start_is_one_mole(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(4, mouse(6, MOUSE))  # not steady yet
        feed.seconds(1.0, mouse(6, DOG))
        feed.tap(6)
        feed.seconds(0.4)
        feed.seconds(0.3, money(6))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.class_name, mole.outcome), ("小狗", MoleOutcome.KILLED))

    # -- what makes it uncertain ---------------------------------------------------------------

    def test_a_frame_gap_makes_it_uncertain(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frame(mouse(0), gap=0.8)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, FRAME_GAP))

    def test_many_holes_emptying_at_once_is_a_scene_change(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        holes = [0, 2, 4, 6, 8]
        feed.frames(10, *(mouse(h) for h in holes))
        for hole in holes:
            feed.tap(hole)
        feed.seconds(0.4)
        feed.seconds(0.3, *(money(h) for h in holes))
        feed.seconds(1.0)
        self.assertEqual(len(feed.settled), 5)
        self.assertEqual({(m.outcome, m.reason) for m in feed.settled}, {(MoleOutcome.UNCERTAIN, SCENE_CHANGE)})

    def test_two_moles_emptying_at_once_are_not(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0), mouse(9))
        feed.tap(0)
        feed.tap(9)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0), money(9))
        feed.seconds(1.0)
        self.assertEqual([m.outcome for m in feed.settled], [MoleOutcome.KILLED, MoleOutcome.KILLED])

    def test_an_effect_between_two_moles_is_nobodys(self) -> None:
        holes = Holes(1280, 592, 0.09, (Hole(0.40, 0.5), Hole(0.56, 0.5)))
        tracker = Tracker(self.config, holes, NAMES)
        feed = Feed(tracker)
        tracker.begin_session(1)
        wide = [detection(MOUSE, (p.x - 0.12, 0.22, p.x + 0.12, 0.5)) for p in holes.points]
        feed.frames(10, *wide)
        feed.tap(0)
        feed.tap(1)
        feed.seconds(0.4)
        feed.seconds(0.3, detection(KNOCKED, (0.46, 0.33, 0.50, 0.38), 0.8))  # right between them
        feed.seconds(2.0)
        self.assertEqual({(m.outcome, m.reason) for m in feed.settled}, {(MoleOutcome.UNCERTAIN, CONTESTED_EFFECT)})

    def test_a_clearly_nearer_mole_gets_the_effect(self) -> None:
        holes = Holes(1280, 592, 0.09, (Hole(0.40, 0.5), Hole(0.56, 0.5)))
        tracker = Tracker(self.config, holes, NAMES)
        feed = Feed(tracker)
        tracker.begin_session(1)
        wide = [detection(MOUSE, (p.x - 0.12, 0.22, p.x + 0.12, 0.5)) for p in holes.points]
        feed.frames(10, *wide)
        feed.tap(0)
        feed.tap(1)
        feed.seconds(0.4)
        feed.seconds(0.3, detection(KNOCKED, (0.54, 0.33, 0.58, 0.38), 0.8))
        feed.seconds(2.0)
        outcomes = {m.slot: m.outcome for m in feed.settled}
        self.assertEqual(outcomes, {0: MoleOutcome.ESCAPED, 1: MoleOutcome.KILLED})

    def test_there_before_the_session_is_not_counted(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        self.tracker.begin_session(1)
        feed.tap(0)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, STARTED_MIDWAY))

    def test_still_there_when_the_session_ends(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        [mole] = self.tracker.end_session(feed.t)
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, STOPPED))
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(2.0)
        self.assertEqual(feed.settled, [])  # never recorded twice

    def test_vanished_before_the_end_still_gets_its_outcome(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(0.3)
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.session_id), (MoleOutcome.KILLED, 1))

    def test_flush_settles_everything(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0), mouse(1))
        feed.tap(0)
        feed.tap(1)
        feed.frames(10, mouse(1))  # 0 vanished, 1 still there
        settled = self.tracker.flush(feed.t)
        self.assertEqual(sorted((m.slot, m.reason) for m in settled), [(0, STOPPED), (1, STOPPED)])

    # -- slots ---------------------------------------------------------------------------------

    def test_bosses_go_to_their_place(self) -> None:
        self.tracker.begin_session(1)
        self.feed.frames(10, boss(LEFT), boss(RIGHT, BEAR), mouse(7))
        self.assertEqual({t.slot for t in self.tracker.targets()}, {LEFT, RIGHT, 7})
        views = {view.slot: view for view in self.tracker.view(self.feed.t)}
        self.assertEqual([views[slot].holes for slot in (LEFT, MIDDLE, RIGHT)], list(DEFAULT_BOSS_REGIONS))
        self.assertEqual(views[MIDDLE].state, HoleState.EMPTY)

    def test_the_middle_place_holds_one_boss_alone(self) -> None:
        self.tracker.begin_session(1)
        self.feed.frames(10, boss(LEFT))
        self.feed.frames(10, boss(LEFT), boss(MIDDLE, BEAR))  # two cannot stand there: the left one seen twice
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])

    def test_without_boss_places_every_boss_goes_to_one_slot(self) -> None:
        tracker = Tracker(self.config, dataclasses.replace(DEFAULT_HOLES, boss_regions=()), NAMES)
        tracker.begin_session(1)
        Feed(tracker).frames(10, boss(LEFT), mouse(9))
        self.assertEqual({t.slot for t in tracker.targets()}, {BOSS_SLOT, 9})

    def test_moles_under_a_boss_are_not_followed(self) -> None:
        self.tracker.begin_session(1)
        self.feed.frames(10, boss(LEFT))
        self.feed.frames(10, boss(LEFT), mouse(4), mouse(9))  # hole 5 is under the left boss
        self.assertEqual({t.slot for t in self.tracker.targets()}, {LEFT, 9})

    def test_a_mole_far_from_every_hole_is_not_followed(self) -> None:
        self.tracker.begin_session(1)
        self.feed.frames(10, detection(MOUSE, (0.0, 0.0, 0.05, 0.1)))
        self.assertEqual(self.tracker.targets(), [])

    def test_classes_that_cannot_be_tapped_are_skipped(self) -> None:
        config = dataclasses.replace(self.config, class_roles={**self.config.class_roles, "老鼠": ClassRole.SKIP})
        self.tracker.configure(config)
        self.tracker.begin_session(1)
        self.feed.frames(10, mouse(0), mouse(1, MOLE))
        self.assertEqual([t.slot for t in self.tracker.targets()], [1])

    def test_unsure_detections_are_dropped(self) -> None:
        self.tracker.begin_session(1)
        self.feed.frames(10, mouse(0, confidence=0.2))
        self.assertEqual(self.tracker.targets(), [])

    def test_no_taps_beyond_the_limit(self) -> None:
        self.tracker.configure(dataclasses.replace(self.config, max_clicks_per_mole=2))
        self.tracker.begin_session(1)
        self.feed.frames(10, mouse(0))
        self.feed.tap(0)
        self.feed.tap(0)
        self.assertEqual(self.tracker.targets(), [])

    def test_a_boss_has_a_tap_limit_of_its_own(self) -> None:
        self.tracker.configure(dataclasses.replace(self.config, max_clicks_per_mole=1, max_clicks_per_boss=3))
        self.tracker.begin_session(1)
        self.feed.frames(10, boss(LEFT), mouse(9))
        self.feed.tap(9)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])
        for _ in range(3):
            self.feed.tap(LEFT)
        self.assertEqual(self.tracker.targets(), [])

    def test_timed_out_at_the_tap_limit_simply_timed_out(self) -> None:
        self.tracker.configure(dataclasses.replace(self.config, max_clicks_per_mole=2))
        self.tracker.begin_session(1)
        self.feed.frames(10, mouse(0))
        self.feed.tap(0)
        self.feed.tap(0)
        self.feed.seconds(2.5)
        [mole] = self.feed.settled
        self.assertEqual((mole.outcome, mole.reason, len(mole.clicks)), (MoleOutcome.ESCAPED, None, 2))

    def test_killed_at_the_tap_limit_is_uncertain(self) -> None:
        """Knocked out once the taps had stopped: how many it takes is not known."""
        self.tracker.configure(dataclasses.replace(self.config, max_clicks_per_mole=2))
        self.tracker.begin_session(1)
        self.kill(0, taps=2)
        [mole] = self.feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, MAX_CLICKS))

    def test_there_through_the_end_of_a_session_and_the_start_of_the_next(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        [first] = self.tracker.end_session(feed.t)
        self.tracker.begin_session(2)
        feed.frames(3, mouse(0))
        feed.tap(0)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [second] = feed.settled
        self.assertEqual((first.session_id, first.reason, len(first.clicks)), (1, STOPPED, 1))
        self.assertEqual((second.session_id, second.reason, len(second.clicks)), (2, STARTED_MIDWAY, 1))

    def test_back_after_its_session_ended_was_still_there(self) -> None:
        """Not seen for a moment when the session ended (it waited for its outcome), then standing on."""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.4)
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.frames(5, boss(LEFT))
        [settled] = feed.settled
        self.assertEqual((settled.session_id, settled.outcome, settled.reason, len(settled.clicks)),
                         (1, MoleOutcome.UNCERTAIN, STOPPED, 1))
        feed.seconds(1.0, boss(LEFT))
        feed.seconds(4.0)
        self.assertEqual(feed.settled, [settled])  # never recorded twice


class BossCase(TrackerCase):
    def knock_down(self, place: int, *, kind: int = LION, taps: int = 3, hit_class: int = LION_HIT) -> None:
        """A boss seen, tapped, then its 「X打掉」 where it stood for half a second (it is gone meanwhile)."""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(place, kind))
        for _ in range(taps):
            feed.tap(place)
            feed.frames(3, boss(place, kind))
        feed.seconds(0.5, hit(place, hit_class))

    def test_knocked_down_and_rewarded_is_ours(self) -> None:
        feed = self.feed
        self.knock_down(LEFT)
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        self.assertEqual(self.tracker.targets(), [])  # never tapped again
        for step in range(36):  # the small one floating away
            feed.frame(soul(0.30 + 0.01 * step))
        feed.frames(3, boss(LEFT))  # the boss shows again for a moment
        feed.seconds(0.9)  # and nothing
        self.assertEqual(feed.settled, [])
        feed.seconds(1.0, reward())  # in the middle, though the boss stood on the left
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class, settled.slot, len(settled.clicks)),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, "狮子奖励", LEFT, 3))
        self.assertIsNone(settled.reason)

    def test_knocked_down_without_a_reward_was_stolen(self) -> None:
        feed = self.feed
        self.knock_down(RIGHT)
        feed.seconds(2.5)
        self.assertEqual(feed.settled, [])  # the reward may still come
        feed.seconds(1.0)
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class),
                         (MoleOutcome.KILLED, ClassRole.KILL_OTHER, "狮子打掉"))

    def test_knocked_down_then_another_animal_in_its_place_was_stolen(self) -> None:
        feed = self.feed
        self.knock_down(LEFT)
        feed.frames(10, mouse(3))  # hole 4 is one of the left place's
        [settled] = [s for s in feed.settled if s.slot == LEFT]
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_OTHER))

    def test_another_animal_beside_its_place_says_nothing(self) -> None:
        feed = self.feed
        self.knock_down(LEFT)
        feed.frames(10, mouse(6), boss(RIGHT, BEAR))  # the right place shares no hole with the left one
        feed.frame()
        feed.seconds(1.0, reward())
        [settled] = [s for s in feed.settled if s.slot == LEFT]
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))

    def test_gone_without_being_knocked_down_timed_out(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(MIDDLE))
        feed.tap(MIDDLE)
        feed.frames(3, boss(MIDDLE))
        feed.seconds(0.5)
        self.assertEqual(feed.state(MIDDLE), HoleState.ENDED)
        feed.frames(10, mouse(5))  # hole 6 is one of the middle place's
        [settled] = [s for s in feed.settled if s.slot == MIDDLE]
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.ESCAPED, None))

    def test_gone_and_nothing_else_timed_out_too(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(2.5)
        self.assertEqual(feed.settled, [])
        feed.seconds(1.0)
        self.assertEqual([s.outcome for s in feed.settled], [MoleOutcome.ESCAPED])

    def test_a_gap_in_a_standing_boss_is_the_same_boss(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(RIGHT))
        first = feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.4)  # not seen for a moment
        feed.frames(5, boss(RIGHT))
        second = feed.tap(RIGHT)
        self.assertEqual(self.tracker.pending, 0)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.clicks), (MoleOutcome.KILLED, (first, second)))

    def test_the_white_bear_is_stolen_by_its_own_class(self) -> None:
        feed = self.feed
        self.knock_down(MIDDLE, kind=BEAR, taps=1, hit_class=BEAR_HIT)
        feed.frames(4, boss(MIDDLE, BEAR))  # shows again for a moment
        self.assertEqual(feed.state(MIDDLE), HoleState.BEATEN)
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(0.3, hit(MIDDLE, BEAR_HIT))
        feed.seconds(1.0, detection(BEAR_STOLEN, BOSS_BOXES[MIDDLE], 0.8))
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class, len(settled.clicks)),
                         (MoleOutcome.KILLED, ClassRole.KILL_OTHER, "白熊被抢", 1))

    def test_the_white_bear_rewarded_is_ours(self) -> None:
        feed = self.feed
        self.knock_down(LEFT, kind=BEAR, hit_class=BEAR_HIT)
        feed.seconds(1.0, reward(BEAR_REWARD))
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))

    def test_the_white_bear_with_neither_is_uncertain(self) -> None:
        feed = self.feed
        self.knock_down(LEFT, kind=BEAR, hit_class=BEAR_HIT)
        feed.frames(10, mouse(3))  # another animal in its place does not say it was stolen
        self.assertEqual([s for s in feed.settled if s.slot == LEFT], [])
        feed.seconds(3.5)
        [settled] = [s for s in feed.settled if s.slot == LEFT]
        self.assertEqual((settled.outcome, settled.reason), (MoleOutcome.UNCERTAIN, BOSS_UNRESOLVED))

    def test_no_taps_while_a_reward_shows(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), mouse(9))
        feed.tap(LEFT)
        feed.tap(9)
        feed.frames(3, boss(LEFT), mouse(9))
        feed.seconds(0.5, hit(LEFT), mouse(9))
        feed.frames(3, reward(), mouse(9))
        self.assertTrue(self.tracker.reward_showing)
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(1.0, reward())  # the mole is not seen under the reward
        feed.seconds(2.0)
        self.assertFalse(self.tracker.reward_showing)
        by_slot = {s.slot: s for s in feed.settled}
        self.assertEqual((by_slot[LEFT].outcome, by_slot[LEFT].effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))
        # gone under it: how is not known (and its type has no lifetime here to tell a time-out)
        self.assertEqual((by_slot[9].outcome, by_slot[9].reason), (MoleOutcome.UNCERTAIN, HIDDEN))
        feed.frames(10, mouse(8))
        self.assertEqual([t.slot for t in self.tracker.targets()], [8])

    def test_the_small_one_floating_over_another_boss_does_not_knock_it_down(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))  # two lions
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.seconds(0.5, hit(LEFT), boss(RIGHT))
        feed.frame(boss(RIGHT))
        feed.seconds(1.0, boss(RIGHT), soul(0.66))  # over the right lion
        self.assertEqual(feed.state(RIGHT), HoleState.HITTING)
        self.assertEqual([t.slot for t in self.tracker.targets()], [RIGHT])
        feed.seconds(1.0, boss(RIGHT), reward())
        [settled] = feed.settled
        self.assertEqual((settled.slot, settled.outcome, settled.effect_role),
                         (LEFT, MoleOutcome.KILLED, ClassRole.KILL_SELF))

    def test_a_reward_two_bosses_wait_for_counts_for_neither(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.seconds(0.5, hit(LEFT), hit(RIGHT))
        feed.seconds(1.0, reward())
        feed.seconds(3.5)
        self.assertEqual({(s.slot, s.outcome, s.reason) for s in feed.settled},
                         {(LEFT, MoleOutcome.UNCERTAIN, CONTESTED_EFFECT), (RIGHT, MoleOutcome.UNCERTAIN, CONTESTED_EFFECT)})

    def test_a_reward_shown_again_after_a_gap_is_not_another_one(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT, BEAR))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT, BEAR))
        feed.seconds(0.5, hit(LEFT), hit(RIGHT, BEAR_HIT))
        feed.seconds(0.5, reward())
        feed.seconds(0.8)
        feed.seconds(0.5, reward())  # the lion's reward again, not the bear's
        feed.seconds(1.0, reward(BEAR_REWARD))
        self.assertEqual({(s.slot, s.outcome, s.effect_class) for s in feed.settled},
                         {(LEFT, MoleOutcome.KILLED, "狮子奖励"), (RIGHT, MoleOutcome.KILLED, "白熊奖励")})

    def test_knocked_down_when_the_session_ends_still_gets_its_outcome(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.frames(2, hit(LEFT))  # knocked down, not gone yet
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.seconds(0.5, hit(LEFT))
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.session_id), (MoleOutcome.KILLED, 1))

    def test_a_boss_read_twice_is_not_knocked_down(self) -> None:
        """The model reads the standing lion as 狮子 and, surer even, as 狮子打掉 on the same box: it is the lion
        standing, tapped on until it is knocked down indeed (狮子打掉 alone where it stood)."""
        feed = self.feed
        self.tracker.begin_session(1)
        twice = (boss(LEFT), detection(LION_HIT, BOSS_BOXES[LEFT], 0.95))
        feed.frames(10, *twice)
        for _ in range(3):
            feed.tap(LEFT)
            feed.frames(3, *twice)
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])
        feed.seconds(0.5, hit(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class, len(settled.clicks)),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, "狮子奖励", 3))
        self.assertIsNone(settled.reason)

    def test_a_boss_read_too_unsurely_does_not_hide_its_knock_down(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.5, hit(LEFT), boss(LEFT, confidence=0.32))  # below the confidence it is followed at
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        self.assertEqual(self.tracker.targets(), [])

    def test_a_knock_down_read_on_a_boss_that_stands_on_knocks_nothing_down(self) -> None:
        """The model reads the standing lion as 狮子打掉 for two frames: it is left alone for a moment (it may
        be going down), then tapped on, and knocked down when it goes with its 狮子打掉 there indeed."""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.frames(2, hit(LEFT))
        feed.frame(boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(0.7, boss(LEFT))
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.5, hit(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, len(settled.clicks), settled.reason),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, 2, None))

    def test_a_knock_down_read_on_a_boss_coming_up_knocks_nothing_down(self) -> None:
        """A lion coming up is read as 狮子打掉 in its first frames: it is tapped, not given up."""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(4, boss(LEFT), detection(LION_HIT, (0.26, 0.32, 0.42, 0.58), 0.8))  # not on the same box
        feed.seconds(1.0, boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.CONFIRMED)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])

    def test_a_knock_down_that_stays_on_a_standing_boss_stops_the_taps_for_a_moment_only(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        for _ in range(15):  # 狮子 and 狮子打掉 in turn, a second long
            feed.frame(hit(LEFT))
            feed.frame(boss(LEFT))
        self.assertEqual(self.tracker.targets(), [])
        for _ in range(15):
            feed.frame(hit(LEFT))
            feed.frame(boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])

    def test_knocked_down_but_standing_again_was_not_knocked_down(self) -> None:
        """The lion was not seen for half a second, its 狮子打掉 read where it stands; then it stands there as
        before (or the next lion came up there). After two seconds it is tapped again; it is not counted."""
        feed = self.feed
        self.knock_down(LEFT)
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(1.0, boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)  # one knocked down may show again for a moment
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(1.2, boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])
        feed.tap(LEFT)
        feed.seconds(4.0)
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.reason, settled.effect_role, len(settled.clicks)),
                         (MoleOutcome.UNCERTAIN, STOOD_UP, None, 4))

    def test_a_knock_down_of_another_type_where_it_just_stood_knocks_it_down(self) -> None:
        feed = self.feed
        self.knock_down(LEFT, hit_class=BEAR_HIT)  # the sign's type misread
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(3.5)
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class),
                         (MoleOutcome.KILLED, ClassRole.KILL_OTHER, "白熊打掉"))

    def test_the_next_boss_coming_up_does_not_knock_down_the_one_gone(self) -> None:
        """A lion went; most of a second later a bear comes up in its place, read as 白熊打掉 at first. That
        says nothing about the lion."""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.8)
        feed.seconds(0.3, hit(LEFT, BEAR_HIT))
        self.assertEqual(feed.state(LEFT), HoleState.ENDED)
        feed.seconds(0.5, boss(LEFT, BEAR))
        [settled] = feed.settled
        self.assertEqual((settled.class_name, settled.outcome, settled.effect_role), ("狮子", MoleOutcome.ESCAPED, None))
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])  # the bear

    def test_its_own_knock_down_soon_after_it_went_knocks_it_down(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.8)  # nothing read while it goes down
        feed.seconds(0.3, hit(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))

    def test_the_reward_goes_to_the_one_going_down(self) -> None:
        """Two lions; the reward shows before the one going down is gone for good."""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.frames(3, hit(LEFT), boss(RIGHT))
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)  # not gone yet
        feed.seconds(1.0, reward())
        feed.seconds(0.5, boss(RIGHT))
        [settled] = feed.settled
        self.assertEqual((settled.slot, settled.outcome, settled.effect_role),
                         (LEFT, MoleOutcome.KILLED, ClassRole.KILL_SELF))
        self.assertEqual(feed.state(RIGHT), HoleState.HITTING)

    def test_going_down_when_the_session_ends_but_standing_on_was_still_there(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.frames(2, hit(LEFT))  # misread
        self.assertEqual(self.tracker.end_session(feed.t), [])  # it may get its reward yet
        feed.seconds(1.9, boss(LEFT))
        self.assertEqual(feed.settled, [])
        feed.seconds(0.3, boss(LEFT))
        [settled] = feed.settled
        self.assertEqual((settled.session_id, settled.outcome, settled.reason), (1, MoleOutcome.UNCERTAIN, STOPPED))
        feed.seconds(1.0, boss(LEFT))
        feed.seconds(4.0)
        self.assertEqual(feed.settled, [settled])

    def test_only_a_bosss_own_knock_down_on_its_box_is_dropped(self) -> None:
        lion, bear = boss(LEFT), boss(RIGHT, BEAR)
        nearly = detection(LION_HIT, (0.23, 0.24, 0.45, 0.59), 0.6)  # the lion's box, a little off
        kept = [lion, bear, hit(RIGHT), hit(LEFT, BEAR_HIT), soul(0.30)]  # another boss's, or not on its box
        self.assertEqual(self.tracker.dedupe([hit(LEFT), lion, nearly, bear, hit(RIGHT), hit(LEFT, BEAR_HIT),
                                              soul(0.30), hit(RIGHT, BEAR_HIT)]), kept)
        unsure = [boss(LEFT, confidence=0.32), hit(LEFT)]
        self.assertEqual(self.tracker.dedupe(unsure), unsure)


class LifetimeCase(unittest.TestCase):
    """Every animal of a type stays up the same time unless it is knocked out: the default lifetimes,
    10.6 s for 老鼠 and 51.4 s for 狮子, 1 s tolerance."""

    def setUp(self) -> None:
        self.config = WhackConfig()
        self.tracker = Tracker(self.config, DEFAULT_HOLES, NAMES)
        self.feed = Feed(self.tracker)
        self.tracker.begin_session(1)

    def outcomes(self) -> list[tuple[int, MoleOutcome, str | None]]:
        return [(m.slot, m.outcome, m.reason) for m in sorted(self.feed.settled, key=lambda m: (m.t_appear, m.slot))]

    def kill_after(self, hole: int, *others) -> None:
        """The mole in hole gone and its kill effect after; the others stay meanwhile."""
        feed = self.feed
        feed.seconds(0.4, *others)
        feed.seconds(0.3, money(hole), *others)
        feed.seconds(1.0, *others)

    # -- timing out ----------------------------------------------------------------------------

    def test_gone_when_its_time_is_up_timed_out(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(10.3, mouse(0))
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None)])

    def test_gone_well_before_its_time_without_a_kill_effect_is_not_counted(self) -> None:
        feed = self.feed
        feed.seconds(9.1, mouse(0), mouse(9))  # 1.5 s short of its time
        feed.seconds(0.7, mouse(9))  # 0.8 s short: within the tolerance
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, VANISHED_EARLY), (9, MoleOutcome.ESCAPED, None)])

    def test_killed_before_its_time_is_killed(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(3, mouse(0))
        self.kill_after(0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.KILLED, None)])

    def test_a_type_without_a_lifetime_times_out_whenever_it_goes(self) -> None:
        self.tracker.configure(dataclasses.replace(self.config, class_life_ms={**self.config.class_life_ms, "老鼠": 0}))
        self.feed.seconds(1.0, mouse(0))
        self.feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None)])

    def test_a_boss_gone_when_its_time_is_up_timed_out(self) -> None:
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.seconds(51.2, boss(RIGHT))
        feed.seconds(3.5)
        self.assertEqual(self.outcomes(), [(RIGHT, MoleOutcome.ESCAPED, None)])

    def test_a_boss_whose_time_is_up_is_not_knocked_down_by_its_going(self) -> None:
        """The lion stood its whole 51.4 s; its going back is read as 狮子打掉. It timed out: nobody robbed it."""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.seconds(51.2, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        self.assertEqual(feed.state(RIGHT), HoleState.ENDED)
        feed.seconds(3.5)
        self.assertEqual(self.outcomes(), [(RIGHT, MoleOutcome.ESCAPED, None)])

    def test_a_boss_whose_time_is_up_and_its_reward_is_ours(self) -> None:
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.seconds(51.2, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(1.0, reward())
        self.assertEqual([(m.outcome, m.effect_role) for m in feed.settled], [(MoleOutcome.KILLED, ClassRole.KILL_SELF)])

    def test_a_boss_knocked_down_before_its_time_was_robbed(self) -> None:
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.seconds(20.0, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(3.5)
        self.assertEqual([(m.outcome, m.effect_role) for m in feed.settled], [(MoleOutcome.KILLED, ClassRole.KILL_OTHER)])

    def test_a_boss_timed_out_at_the_tap_limit_simply_timed_out(self) -> None:
        self.tracker.configure(dataclasses.replace(self.config, max_clicks_per_boss=2))
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.tap(RIGHT)
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(51.2, boss(RIGHT))
        feed.seconds(3.5)
        self.assertEqual(self.outcomes(), [(RIGHT, MoleOutcome.ESCAPED, None)])

    def test_a_boss_gone_early_without_being_knocked_down_is_not_counted(self) -> None:
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.seconds(5.0, boss(RIGHT))
        feed.seconds(3.5)
        self.assertEqual(self.outcomes(), [(RIGHT, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])

    # -- covered by a reward ---------------------------------------------------------------------

    def test_still_there_after_a_reward_is_the_same_animal(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        first = feed.tap(0)
        feed.frames(10, mouse(0))
        [before] = self.tracker.targets()
        feed.seconds(1.5, reward())  # not seen under it
        self.assertEqual((self.tracker.targets(), feed.state(0), self.tracker.pending), ([], HoleState.HITTING, 0))
        feed.frames(12, mouse(0))
        self.assertEqual([target.uid for target in self.tracker.targets()], [before.uid])
        second = feed.tap(0)
        feed.frames(3, mouse(0))
        self.kill_after(0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason, mole.clicks), (MoleOutcome.KILLED, None, (first, second)))

    def test_gone_under_a_reward_when_its_time_was_up_timed_out(self) -> None:
        feed = self.feed
        feed.seconds(10.0, mouse(0))  # its 10.6 s are up under the reward
        feed.seconds(1.5, reward())
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None)])

    def test_gone_under_a_reward_before_its_time_is_not_counted(self) -> None:
        feed = self.feed
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.5, reward())
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, HIDDEN)])

    def test_killed_under_a_reward_by_its_effect(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(10, mouse(0))
        feed.seconds(1.0, reward())
        feed.seconds(0.3, reward(), money(0))  # its kill effect shows beside the reward
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.KILLED, None)])

    def test_first_seen_after_a_reward_it_may_be_older_than_it_looks(self) -> None:
        feed = self.feed
        feed.frames(5)
        feed.seconds(2.0, reward())  # it came up under the reward
        feed.seconds(8.8, mouse(1))  # 10.8 s since the reward came
        feed.seconds(1.0)
        feed.seconds(8.8, mouse(2))  # seen coming up: 8.8 s is well short of its time
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(1, MoleOutcome.ESCAPED, None), (2, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])

    def test_past_its_time_after_a_reward_it_is_another_one(self) -> None:
        feed = self.feed
        feed.seconds(10.0, mouse(0))
        feed.seconds(2.0, reward())  # its time is up under it, tolerance and all
        feed.seconds(2.0, mouse(0))  # another one of its type
        feed.seconds(2.0)
        first, second = sorted(feed.settled, key=lambda m: m.t_appear)
        self.assertNotEqual(first.uid, second.uid)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None), (0, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])
        self.assertLess(first.t_last_seen, second.t_appear)

    def test_several_found_gone_after_a_reward_are_not_a_scene_change(self) -> None:
        holes = [0, 2, 4, 6, 8]
        self.feed.seconds(1.0, *(mouse(h) for h in holes))
        self.feed.seconds(1.5, reward())
        self.feed.seconds(2.0)
        self.assertEqual({(outcome, reason) for _, outcome, reason in self.outcomes()}, {(MoleOutcome.UNCERTAIN, HIDDEN)})
        self.assertEqual(len(self.feed.settled), 5)

    def test_a_tap_that_fell_on_a_reward_is_not_counted(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frame(mouse(0))  # the reward is on the screen already: the frame showing it comes next
        feed.seconds(1.0, reward())
        feed.frames(12, mouse(0))
        feed.tap(0)
        feed.frames(3, mouse(0))
        self.kill_after(0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, TAP_BLOCKED)])

    def test_no_taps_while_a_key_shows(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.frames(3, mouse(0), key())
        self.assertTrue(self.tracker.reward_showing)
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(1.0, key())
        feed.frames(12, mouse(0))
        self.assertFalse(self.tracker.reward_showing)
        self.assertEqual(([t.slot for t in self.tracker.targets()], self.tracker.pending), ([0], 0))
        feed.seconds(2.0, mouse(0))
        self.assertEqual(self.tracker.orphan_effects, 0)  # a bonus is nobody's: not one missed

    # -- scene changes -------------------------------------------------------------------------

    def test_back_after_a_scene_change_is_the_same_animal(self) -> None:
        feed = self.feed
        holes = [0, 2, 4, 6, 8]
        feed.frames(10, *(mouse(h) for h in holes))
        first = feed.tap(0)
        feed.frames(10, *(mouse(h) for h in holes))
        before = {target.slot: target.uid for target in self.tracker.targets()}
        feed.seconds(1.0)  # the screen showed something else
        feed.frames(10, *(mouse(h) for h in holes))
        self.assertEqual(({target.slot: target.uid for target in self.tracker.targets()}, self.tracker.pending),
                         (before, 0))
        second = feed.tap(0)
        feed.frames(3, *(mouse(h) for h in holes))
        self.kill_after(0, *(mouse(h) for h in holes[1:]))
        [mole] = feed.settled
        self.assertEqual((mole.slot, mole.outcome, mole.reason, mole.clicks), (0, MoleOutcome.KILLED, None, (first, second)))

    def test_not_back_after_a_scene_change_is_not_counted(self) -> None:
        holes = [0, 2, 4, 6, 8]
        self.feed.frames(10, *(mouse(h) for h in holes))
        self.feed.seconds(3.0)
        self.assertEqual(self.feed.settled, [])  # they may still come back
        self.feed.seconds(9.0)
        self.assertEqual(len(self.feed.settled), 5)
        self.assertEqual({(m.outcome, m.reason) for m in self.feed.settled}, {(MoleOutcome.UNCERTAIN, SCENE_CHANGE)})


class FlowCase(unittest.TestCase):
    """A flow that switches rooms leaves the board (leave); one that does something else on the screen covers
    it a while (hold, release). The default lifetimes."""

    def setUp(self) -> None:
        self.tracker = Tracker(WhackConfig(), DEFAULT_HOLES, NAMES)
        self.feed = Feed(self.tracker)
        self.tracker.begin_session(1)

    def outcomes(self) -> list[tuple[int, MoleOutcome, str | None]]:
        return [(m.slot, m.outcome, m.reason) for m in sorted(self.feed.settled, key=lambda m: (m.t_appear, m.slot))]

    def kill(self, hole: int) -> None:
        feed = self.feed
        feed.frames(10, mouse(hole))
        feed.tap(hole)
        feed.frames(3, mouse(hole))
        feed.seconds(0.4)
        feed.seconds(0.3, money(hole))
        feed.seconds(1.0)

    def test_leaving_the_board_settles_what_is_on_it(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0), mouse(2), mouse(3))
        feed.tap(0)
        feed.tap(3)
        feed.frames(3, mouse(0), mouse(2), mouse(3))
        feed.seconds(0.3, mouse(0), mouse(2))  # 3 is gone
        feed.frames(3, mouse(0), mouse(2), money(3))  # and knocked out: its outcome is due a moment later
        self.assertEqual((feed.settled, self.tracker.pending), ([], 1))
        feed.settled += self.tracker.leave(feed.t)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, LEFT_BOARD), (2, MoleOutcome.UNCERTAIN, LEFT_BOARD),
                                           (3, MoleOutcome.KILLED, None)])
        self.assertEqual((self.tracker.pending, self.tracker.targets()), (0, []))
        self.assertEqual({view.state for view in self.tracker.view(feed.t)}, {HoleState.EMPTY})

    def test_what_the_next_board_shows_first_was_there_before(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.settled += self.tracker.leave(feed.t)
        feed.frame(mouse(5), gap=1.0)  # the flow switched rooms meanwhile, the tracker saw nothing
        feed.frames(9, mouse(5))
        feed.tap(5)
        feed.frames(3, mouse(5))
        feed.seconds(0.4)
        feed.seconds(0.3, money(5))
        feed.seconds(1.0)
        self.kill(6)  # seen coming up on the new board
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, LEFT_BOARD),
                                           (5, MoleOutcome.UNCERTAIN, STARTED_MIDWAY), (6, MoleOutcome.KILLED, None)])

    def test_a_flow_on_the_board_only_covers_it(self) -> None:
        feed = self.feed
        holes = [0, 2, 4, 6, 8]
        feed.frames(10, *(mouse(h) for h in holes))
        feed.tap(0)
        feed.frames(3, *(mouse(h) for h in holes))
        [before] = [target.uid for target in self.tracker.targets() if target.slot == 0]
        self.tracker.hold(feed.t)
        feed.seconds(1.5)  # a window over the board: nothing seen
        self.tracker.release(feed.t)
        self.assertEqual(self.tracker.pending, 0)  # not taken for gone
        feed.seconds(2.0, mouse(0))  # the others went meanwhile
        self.assertEqual([target.uid for target in self.tracker.targets() if target.slot == 0], [before])
        feed.seconds(2.0, mouse(0))
        # gone while covered, well before their time: maybe knocked out by somebody, unseen. Not a scene change
        self.assertEqual(self.outcomes(), [(h, MoleOutcome.UNCERTAIN, HIDDEN) for h in holes[1:]])


class SchedulerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.config = WhackConfig(tap_interval_ms=100, hole_interval_ms=300)
        self.scheduler = Scheduler()

    def targets(self, *slots: int) -> list[Target]:
        return [Target(slot=s, uid=100 + s, box=(0, 0, 1, 1), clicks=0, t_confirm=float(s)) for s in slots]

    def test_taps_go_round(self) -> None:
        picked, now = [], 0.0
        for _ in range(9):
            target = self.scheduler.pick(self.targets(0, 1, 2), now, self.config)
            if target is not None:
                self.scheduler.record(target, now)
                picked.append(target.slot)
            now += 0.1
        self.assertEqual(picked, [0, 1, 2, 0, 1, 2, 0, 1, 2])

    def test_intervals(self) -> None:
        first = self.scheduler.pick(self.targets(0, 1), 0.0, self.config)
        self.scheduler.record(first, 0.0)
        self.assertIsNone(self.scheduler.pick(self.targets(0, 1), 0.05, self.config))  # any two taps
        self.assertEqual(self.scheduler.pick(self.targets(0, 1), 0.1, self.config).slot, 1)
        self.assertIsNone(self.scheduler.pick(self.targets(0), 0.2, self.config))  # the same hole
        self.assertEqual(self.scheduler.pick(self.targets(0), 0.3, self.config).slot, 0)

    def test_a_new_mole_goes_first(self) -> None:
        now = 0.0
        for _ in range(3):
            self.scheduler.record(self.targets(0)[0], now)
            now += 0.4
        self.assertEqual(self.scheduler.pick(self.targets(0, 5), now, self.config).slot, 5)


class CalibrationCase(unittest.TestCase):
    def test_holes_found_in_reading_order(self) -> None:
        rng = random.Random(3)
        anchors = []
        for index, hole in enumerate(DEFAULT_HOLES.points):
            for _ in range(20 + index * 3):  # some holes busier than others
                anchors.append((hole.x + rng.gauss(0, 0.004), hole.y + rng.gauss(0, 0.008)))
        anchors += [(rng.random(), rng.random()) for _ in range(5)]  # stray detections
        rng.shuffle(anchors)
        holes = cluster_holes(anchors, width=1280, height=592, radius=0.09)
        self.assertEqual(len(holes.points), 10)
        for found, expected in zip(holes.points, DEFAULT_HOLES.points):
            self.assertAlmostEqual(found.x, expected.x, delta=0.01)
            self.assertAlmostEqual(found.y, expected.y, delta=0.015)
        self.assertEqual((holes.frame_width, holes.frame_height), (1280, 592))

    def test_too_few_moles(self) -> None:
        with self.assertRaises(errors.AppError) as caught:
            cluster_holes([(0.5, 0.5), (0.2, 0.2)], width=1280, height=592, radius=0.09)
        self.assertEqual(caught.exception.code, "WHACK_CALIBRATION_EMPTY")


class ConfigCase(unittest.TestCase):
    def test_bad_values_keep_the_defaults(self) -> None:
        config = config_from_json({"confidence": 5, "tap_interval_ms": 200, "keyframes": "some",
                                   "class_roles": {"老鼠": "skip", "x": "nonsense"}, "unknown": 1})
        self.assertEqual(config.confidence, WhackConfig().confidence)
        self.assertEqual(config.tap_interval_ms, 200)
        self.assertEqual(config.keyframes, "all")
        self.assertEqual(config.class_roles, {**WhackConfig().class_roles, "老鼠": ClassRole.SKIP})

    def test_saved_roles_keep_the_defaults_of_classes_they_do_not_name(self) -> None:
        config = config_from_json({"class_roles": {"赚钱": "kill_self", "龙": "mole"}})
        self.assertEqual((config.role("赚钱"), config.role("龙")), (ClassRole.KILL_SELF, ClassRole.MOLE))
        self.assertEqual((config.role("小怪打掉"), config.role("小怪被抢")), (ClassRole.KILL_SELF, ClassRole.KILL_OTHER))
        self.assertEqual((config.role("狮子"), config.role("狮子打掉"), config.role("狮子奖励"), config.role("白熊被抢")),
                         (ClassRole.BOSS, ClassRole.BOSS_HIT, ClassRole.BOSS_REWARD, ClassRole.BOSS_STOLEN))
        self.assertEqual(config.role("钥匙奖励"), ClassRole.BONUS)

    def test_lifetimes_keep_the_defaults_of_types_they_do_not_name(self) -> None:
        config = config_from_json({"class_life_ms": {"老鼠": 5000, "鼹鼠": -1, "狼人": 0, "新怪": 7000}})
        self.assertEqual([config.life_ms(name) for name in ("老鼠", "鼹鼠", "狼人", "新怪", "狮子", "小怪打掉")],
                         [5000, 10600, 0, 7000, 51400, 0])
        self.assertEqual(config_from_json(config.to_json()), config)

    def test_boss_places_of_the_holes(self) -> None:
        saved = DEFAULT_HOLES.to_json()
        self.assertEqual(holes_from_json(saved), DEFAULT_HOLES)
        older = {key: value for key, value in saved.items() if key != "boss_regions"}
        self.assertEqual(holes_from_json(older).boss_regions, DEFAULT_BOSS_REGIONS)  # written before there were any
        self.assertEqual(holes_from_json({**saved, "boss_regions": [[0, 1]]}).boss_regions, ((0, 1),))
        self.assertEqual(holes_from_json({**saved, "boss_regions": [[0, 99]]}).boss_regions, DEFAULT_BOSS_REGIONS)
        self.assertEqual(holes_from_json({**older, "points": saved["points"][:4]}).boss_regions, ())

    def test_aspect(self) -> None:
        self.assertTrue(DEFAULT_HOLES.aspect_matches(2340, 1080))
        self.assertTrue(DEFAULT_HOLES.aspect_matches(320, 148))
        self.assertFalse(DEFAULT_HOLES.aspect_matches(1080, 2340))
        self.assertFalse(DEFAULT_HOLES.aspect_matches(1280, 800))


if __name__ == "__main__":
    unittest.main()
