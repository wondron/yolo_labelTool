"""The hole state machines, the tap scheduler and hole calibration: pure logic, fed frame by frame."""

from __future__ import annotations

import dataclasses
import math
import random
import unittest

from app.core import errors
from app.core.enums import ClassRole, HoleState, MoleOutcome
from app.services.whack.calibrate import cluster_holes
from app.services.whack.config import DEFAULT_HOLES, Hole, Holes, WhackConfig, config_from_json
from app.services.whack.scheduler import Scheduler
from app.services.whack.tracker import (
    BOSS_SLOT,
    CONTESTED_EFFECT,
    FRAME_GAP,
    NO_CLICKS,
    SCENE_CHANGE,
    STARTED_MIDWAY,
    STOPPED,
    TYPE_UNCLEAR,
    Click,
    Target,
    Tracker,
)
from tests.whack_support import BEAR, DOG, MONEY, MOLE, MOUSE, NAMES, ROBBED, detection, effect_box, mole_box

WIDTH, HEIGHT = 1280, 592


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


def money(hole: int, class_id: int = MONEY):
    return detection(class_id, effect_box(mole_box(DEFAULT_HOLES, hole)), 0.8)


class TrackerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.config = WhackConfig()
        self.tracker = Tracker(self.config, DEFAULT_HOLES, NAMES)
        self.feed = Feed(self.tracker)

    def kill(self, hole: int, taps: int, *, effect_after: float = 0.4, effect: int = MONEY) -> None:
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
        self.assertEqual(mole.effect_class, "赚钱")
        self.assertIs(mole.effect_role, ClassRole.KILL_SELF)
        self.assertEqual(mole.session_id, 7)
        self.assertEqual(mole.slot, 0)
        self.assertLess(mole.t_last_seen, mole.t_vanish)
        self.assertLess(mole.t_vanish, mole.t_effect)

    def test_robbed_counts_as_killed_by_somebody_else(self) -> None:
        self.tracker.begin_session(1)
        self.kill(2, 1, effect=ROBBED)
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
        feed.seconds(0.3, detection(MONEY, (0.46, 0.33, 0.50, 0.38), 0.8))  # right between them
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
        feed.seconds(0.3, detection(MONEY, (0.54, 0.33, 0.58, 0.38), 0.8))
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

    def test_bosses_go_to_the_boss_slot(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        boss = detection(BEAR, (0.40, 0.25, 0.62, 0.72))
        feed.frames(10, boss, mouse(0))
        slots = {t.slot for t in self.tracker.targets()}
        self.assertEqual(slots, {BOSS_SLOT, 0})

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
        self.assertEqual(config.class_roles, {"老鼠": ClassRole.SKIP})

    def test_aspect(self) -> None:
        self.assertTrue(DEFAULT_HOLES.aspect_matches(2340, 1080))
        self.assertTrue(DEFAULT_HOLES.aspect_matches(320, 148))
        self.assertFalse(DEFAULT_HOLES.aspect_matches(1080, 2340))
        self.assertFalse(DEFAULT_HOLES.aspect_matches(1280, 800))


if __name__ == "__main__":
    unittest.main()
