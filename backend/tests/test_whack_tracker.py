"""洞的状态机、点击调度器和洞校准：纯逻辑，逐帧喂入。"""

from __future__ import annotations

import dataclasses
import math
import random
import unittest
from unittest import mock

import numpy as np

from app.core import errors
from app.core.enums import ClassRole, HoleState, MoleOutcome
from app.services.whack import config as config_module
from app.services.whack.calibrate import cluster_holes
from app.services.whack.config import (
    DEFAULT_BOSS_REGIONS,
    DEFAULT_BOSS_WAITS_MS,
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
    DRAGON_SLOT,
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
    DRAGON,
    DRAGON_HEAD,
    DRAGON_HEAD_BOX,
    DRAGON_NAMES,
    KEY,
    KNOCKED,
    LION,
    LION_HIT,
    LION_REWARD,
    MOLE,
    MOUSE,
    NAMES,
    PLAQUE,
    PLAQUE_BOX,
    PLAQUE_NAMES,
    REWARD_BOX,
    SETTLED_NAMES,
    SETTLEMENT,
    STOLEN,
    TURTLE,
    TURTLE_HIT,
    TURTLE_REWARD,
    detection,
    effect_box,
    mole_box,
)

WIDTH, HEIGHT = 1280, 592
LEFT, MIDDLE, RIGHT = region_slot(0), region_slot(1), region_slot(2)  # 洞 1·4·5, 2·5·6, 3·6·7


class Feed:
    """以稳定速率的帧，收集已判定的地鼠。"""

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

    def assertTrue(self, value) -> None:  # noqa: N802 - unittest 风格
        assert value

    def state(self, slot: int) -> HoleState:
        return next(view.state for view in self.tracker.view(self.t) if view.slot == slot)


class PictureFeed(Feed):
    """每一帧带一张自己的画面（images[t]），看跟踪器记下的是哪一帧。"""

    def __init__(self, tracker: Tracker, fps: float = 30.0) -> None:
        super().__init__(tracker, fps)
        self.images: dict[float, np.ndarray] = {}

    def frame(self, *found, gap: float | None = None) -> None:
        self.t += self.dt if gap is None else gap
        image = self.images[self.t] = np.zeros((2, 2, 3), np.uint8)
        self.settled += self.tracker.update(t=self.t, width=WIDTH, height=HEIGHT, detections=list(found), image=image)


def mouse(hole: int, class_id: int = MOUSE, confidence: float = 0.9):
    return detection(class_id, mole_box(DEFAULT_HOLES, hole), confidence)


def money(hole: int, class_id: int = KNOCKED):
    return detection(class_id, effect_box(mole_box(DEFAULT_HOLES, hole)), 0.8)


def boss(place: int, class_id: int = LION, confidence: float = 0.9):
    return detection(class_id, BOSS_BOXES[place], confidence)


def hit(place: int, class_id: int = LION_HIT):
    """被打倒的大怪：它的「X打掉」在它所站的位置。"""
    return detection(class_id, BOSS_BOXES[place], 0.8)


def soul(x: float, class_id: int = LION_HIT):
    """之后飘走的那个小的「X打掉」。"""
    return detection(class_id, (x, 0.30, x + 0.05, 0.36), 0.8)


def reward(class_id: int = LION_REWARD):
    return detection(class_id, REWARD_BOX, 0.8)


def key():
    """钥匙：随机出现的奖励道具，像奖励一样大且在中间。"""
    return detection(KEY, REWARD_BOX, 0.8)


def dragon(confidence: float = 0.8):
    """「强敌来袭」的横幅（类别「龙」），在画面中间。"""
    return detection(DRAGON, (0.40, 0.38, 0.62, 0.68), confidence)


def settlement():
    """「奖励结算」：奖励页的最后一段，压暗的棋盘中间的一块牌子。"""
    return detection(SETTLEMENT, (0.27, 0.20, 0.73, 0.72), 0.9)


def head(confidence: float = 0.9):
    """「龙头」：横幅之后进场的龙身上要打的地方，在画面中间偏上。"""
    return detection(DRAGON_HEAD, DRAGON_HEAD_BOX, confidence)


def plaque(confidence: float = 0.8):
    """「白熊龙龟结算」：白熊、龙龟的奖励过后，左下角头像旁边写着赢了多少的小牌子。"""
    return detection(PLAQUE, PLAQUE_BOX, confidence)


class TrackerCase(unittest.TestCase):
    def setUp(self) -> None:
        # 没有存活时长：没有击杀特效就消失算逃脱，无论何时消失（LifetimeCase 有存活时长）
        self.config = WhackConfig(class_life_ms={})
        self.tracker = Tracker(self.config, DEFAULT_HOLES, NAMES)
        self.feed = Feed(self.tracker)

    def kill(self, hole: int, taps: int, *, effect_after: float = 0.4, effect: int = KNOCKED) -> None:
        """洞里的地鼠被看到 10 帧、被点击、消失，以及在 effect_after 秒后出现它的特效。"""
        feed = self.feed
        feed.frames(10, mouse(hole))
        for _ in range(taps):
            feed.tap(hole)
            feed.frames(3, mouse(hole))
        feed.seconds(effect_after)
        feed.seconds(0.3, money(hole, effect))
        feed.seconds(1.0)

    # -- 出现与消失 --------------------------------------------------------------

    def test_a_flicker_is_not_a_mole(self) -> None:
        self.feed.frames(2, mouse(0))
        self.assertEqual(self.feed.state(0), HoleState.EMPTY)
        self.feed.frames(5, mouse(0))
        self.assertEqual(self.feed.state(0), HoleState.CONFIRMED)

    def test_appear_needs_time_as_well_as_frames(self) -> None:
        feed = Feed(self.tracker, fps=120.0)
        feed.frames(10, mouse(0))  # 83 ms 内 10 帧 < 120 ms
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
        feed.seconds(0.3)  # 已消失
        feed.frames(1, mouse(0))
        self.assertIn(feed.state(0), (HoleState.COOLDOWN, HoleState.ENDED))
        self.assertIsNone(next(v for v in self.tracker.view(feed.t) if v.slot == 0).mole_uid)

    # -- 结果 -----------------------------------------------------------------------------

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
        self.assertEqual(feed.settled, [])  # 仍在等待特效
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.ESCAPED)
        self.assertEqual(len(mole.clicks), 1)

    def test_an_effect_that_came_up_before_it_vanished(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(1))
        feed.tap(1)
        feed.frames(4, mouse(1), money(1))  # 地鼠仍被看到时的特效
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
        feed.seconds(3.5)  # 足够长，让游离的特效被放弃
        [mole] = feed.settled
        self.assertEqual(mole.outcome, MoleOutcome.ESCAPED)
        self.assertEqual(self.tracker.orphan_effects, 1)

    def test_too_late_an_effect_is_not_its(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(0.3)
        feed.seconds(1.6)  # 超过 effect_wait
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

    # -- 类型 ------------------------------------------------------------------------------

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
        for _ in range(4):  # 三个类别轮流：没有一个超过一半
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
        feed.seconds(1.0, mouse(6, DOG))  # 洞换了动物，没有间隔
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
        feed.frames(4, mouse(6, MOUSE))  # 还不稳定
        feed.seconds(1.0, mouse(6, DOG))
        feed.tap(6)
        feed.seconds(0.4)
        feed.seconds(0.3, money(6))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.class_name, mole.outcome), ("小狗", MoleOutcome.KILLED))

    # -- 第一帧没看到它的画面 ---------------------------------------------------------------

    def test_the_picture_of_the_first_frame_it_was_missed_in(self) -> None:
        feed = PictureFeed(self.tracker)
        self.tracker.begin_session(1)
        feed.frames(10, mouse(2))
        feed.frames(2)  # 漏了两帧，又看到了：不算
        blink = feed.t
        feed.frames(5, mouse(2))
        feed.frame()
        missed = feed.t  # 这一帧起再也没看到
        feed.seconds(2.0)
        [mole] = feed.settled
        self.assertAlmostEqual(mole.t_vanish, missed)
        self.assertIs(mole.image_vanish, feed.images[missed])
        self.assertIsNot(mole.image_vanish, feed.images[blink])
        self.assertIs(mole.image_last, feed.images[missed - feed.dt])

    def test_the_picture_of_the_frame_another_animal_was_first_seen_in(self) -> None:
        feed = PictureFeed(self.tracker)
        self.tracker.begin_session(1)
        feed.frames(20, mouse(6, MOUSE))
        feed.frame(mouse(6, DOG))
        other = feed.t
        feed.seconds(1.0, mouse(6, DOG))
        feed.seconds(2.0)
        first, second = sorted(feed.settled, key=lambda m: m.t_appear)
        self.assertEqual((first.class_name, second.class_name), ("老鼠", "小狗"))
        self.assertIs(first.image_vanish, feed.images[other])
        self.assertIsNot(second.image_vanish, None)  # 它自己是漏看结束的

    def test_no_picture_when_it_ended_without_a_frame_that_missed_it(self) -> None:
        feed = PictureFeed(self.tracker)
        self.tracker.begin_session(1)
        feed.frames(10, mouse(2))
        feed.frames(1)  # 漏了一帧，还没算不见
        [mole] = self.tracker.end_session(feed.t + feed.dt)  # 还在场时点击停了
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, STOPPED))
        self.assertIsNone(mole.t_vanish)
        self.assertIsNone(mole.image_vanish)

    def test_back_in_its_place_it_has_no_picture_of_vanishing(self) -> None:
        feed = PictureFeed(self.tracker)
        self.tracker.begin_session(1)
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.4)  # 有一会儿没被看到：当它不见了，等结果
        self.assertEqual(self.tracker.pending, 1)
        feed.frames(5, boss(RIGHT))  # 回来了：同一只
        self.assertEqual(self.tracker.pending, 0)
        standing = self.tracker._slots[RIGHT].mole
        self.assertIsNone(standing.image_vanish)
        self.assertIsNone(standing.image_first_miss)

    # -- 使它不确定的原因 ---------------------------------------------------------------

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
        feed.seconds(0.3, detection(KNOCKED, (0.46, 0.33, 0.50, 0.38), 0.8))  # 正好在它们中间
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
        """连上设备时它已经在：之前（上一次连接里）点没点过它不知道，被我们打掉了也不计入。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        self.tracker.begin_session(1)
        feed.tap(0)
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, STARTED_MIDWAY))

    def test_back_after_a_scene_change_before_the_start_is_not_counted(self) -> None:
        """开始前 4 个洞同时变空（场景切换），开始以后它们回来：和开始时就在场的一样。它们连上设备时就在，打掉了
        也不计入。"""
        feed = self.feed
        four = [mouse(hole) for hole in range(4)]
        feed.seconds(1.0, *four)
        feed.seconds(0.3)
        self.tracker.begin_session(1)
        feed.frames(3, *four)
        feed.tap(0)
        feed.frames(3, *four)
        feed.seconds(0.4, *four[1:])
        feed.seconds(0.3, money(0), *four[1:])
        feed.seconds(2.0, *four[1:])
        [mole] = [settled for settled in feed.settled if settled.slot == 0]
        self.assertEqual((mole.session_id, mole.outcome, mole.reason, len(mole.clicks)),
                         (1, MoleOutcome.UNCERTAIN, STARTED_MIDWAY, 1))

    def test_there_before_the_session_and_killed_by_us_is_counted(self) -> None:
        """连上以后才出来、开始点击时已经在场：被我们打掉的照常计入，点它的每一下都在这一场；被抢的、超时的仍不
        计入：开始前它就在场，我们点它的机会比别的少。"""
        for effect, expected in ((KNOCKED, (MoleOutcome.KILLED, None, ClassRole.KILL_SELF)),
                                 (STOLEN, (MoleOutcome.UNCERTAIN, STARTED_MIDWAY, ClassRole.KILL_OTHER)),
                                 (None, (MoleOutcome.UNCERTAIN, STARTED_MIDWAY, None))):
            with self.subTest(effect=effect):
                self.setUp()
                feed = self.feed
                feed.seconds(2.0)  # 连上设备时棋盘空着
                feed.frames(10, mouse(0))
                self.tracker.begin_session(1)
                feed.tap(0)
                feed.frames(3, mouse(0))
                feed.seconds(0.4)
                feed.seconds(0.3, *([money(0, effect)] if effect is not None else []))
                feed.seconds(2.0)
                [mole] = feed.settled
                self.assertEqual((mole.session_id, mole.outcome, mole.reason, mole.effect_role, len(mole.clicks)),
                                 (1, *expected, 1))

    def test_tapped_in_the_session_before_is_not_counted_in_the_next(self) -> None:
        """上一场点过、停止时还在场：那几下记在上一场，下一场再打掉它，要几下不知道，不计入；上一场没点过的照常
        计入，上一场开始时它就已经在场也一样。"""
        for taps, early, expected in ((1, False, (MoleOutcome.UNCERTAIN, STARTED_MIDWAY)),
                                      (0, False, (MoleOutcome.KILLED, None)), (0, True, (MoleOutcome.KILLED, None))):
            with self.subTest(taps=taps, early=early):
                self.setUp()
                feed = self.feed
                feed.seconds(2.0)
                if early:
                    feed.frames(10, mouse(0))
                self.tracker.begin_session(1)
                feed.frames(10, mouse(0))
                for _ in range(taps):
                    feed.tap(0)
                    feed.frames(3, mouse(0))
                [first] = self.tracker.end_session(feed.t)
                self.tracker.begin_session(2)
                feed.frames(3, mouse(0))
                feed.tap(0)
                feed.frames(3, mouse(0))
                feed.seconds(0.4)
                feed.seconds(0.3, money(0))
                feed.seconds(1.0)
                [second] = feed.settled
                self.assertEqual((first.session_id, first.reason, len(first.clicks)),
                                 (1, STARTED_MIDWAY if early else STOPPED, taps))
                self.assertEqual((second.session_id, second.outcome, second.reason, len(second.clicks)),
                                 (2, *expected, 1))

    def test_there_before_the_session_and_then_a_frame_gap_is_not_counted(self) -> None:
        """开始时已经在场，之后又缺了一段帧：被我们打掉了也不计入，原因记缺帧。"""
        feed = self.feed
        feed.seconds(2.0)
        feed.frames(10, mouse(0))
        self.tracker.begin_session(1)
        feed.tap(0)
        feed.frame(mouse(0), gap=0.6)
        feed.frames(3, mouse(0))
        feed.seconds(0.4)
        feed.seconds(0.3, money(0))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, FRAME_GAP))

    def test_back_after_a_scene_change_and_killed_by_us_is_counted(self) -> None:
        """连上以后才出来的 4 只，开始点击之前（或之后）4 个洞同时变空（场景切换），然后它们回来：它们没有走，是
        屏幕变了，被我们打掉的照常计入。"""
        for before in (True, False):
            with self.subTest(before=before):
                self.setUp()
                feed = self.feed
                four = [mouse(hole) for hole in range(4)]
                feed.seconds(2.0)
                feed.seconds(1.0, *four)
                if not before:
                    self.tracker.begin_session(1)
                feed.seconds(0.3)
                if before:
                    self.tracker.begin_session(1)
                feed.frames(3, *four)
                feed.tap(0)
                feed.frames(3, *four)
                feed.seconds(0.4, *four[1:])
                feed.seconds(0.3, money(0), *four[1:])
                feed.seconds(2.0, *four[1:])
                [mole] = [settled for settled in feed.settled if settled.slot == 0]
                self.assertEqual((mole.session_id, mole.outcome, mole.reason, len(mole.clicks)),
                                 (1, MoleOutcome.KILLED, None, 1))

    def test_still_there_when_the_session_ends(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, mouse(0))
        feed.tap(0)
        [mole] = self.tracker.end_session(feed.t)
        self.assertEqual((mole.outcome, mole.reason), (MoleOutcome.UNCERTAIN, STOPPED))
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(2.0)
        self.assertEqual(feed.settled, [])  # 从不记录两次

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
        feed.frames(10, mouse(1))  # 0 已消失，1 仍在场
        settled = self.tracker.flush(feed.t)
        self.assertEqual(sorted((m.slot, m.reason) for m in settled), [(0, STOPPED), (1, STOPPED)])

    # -- 槽位 ---------------------------------------------------------------------------------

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
        self.feed.frames(10, boss(LEFT), boss(MIDDLE, BEAR))  # 那里不能站两只：左边那只被看到两次
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])

    def test_without_boss_places_every_boss_goes_to_one_slot(self) -> None:
        tracker = Tracker(self.config, dataclasses.replace(DEFAULT_HOLES, boss_regions=()), NAMES)
        tracker.begin_session(1)
        Feed(tracker).frames(10, boss(LEFT), mouse(9))
        self.assertEqual({t.slot for t in tracker.targets()}, {BOSS_SLOT, 9})

    def test_moles_under_a_boss_are_not_followed(self) -> None:
        self.tracker.begin_session(1)
        self.feed.frames(10, boss(LEFT))
        self.feed.frames(10, boss(LEFT), mouse(4), mouse(9))  # 洞 5 在左边大怪下面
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
        """点击停止之后才被打掉：它需要多少次未知。"""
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
        """场次结束时有一会儿没被看到（它在等待结果），然后继续站着。"""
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
        self.assertEqual(feed.settled, [settled])  # 从不记录两次

    def test_missed_as_one_session_ends_and_back_in_the_next(self) -> None:
        """场次结束时有一会儿没被看到（在等结果），下一场开始以后才回来：先记到上一场（不确定），这一场重新算，
        上一场的点击不算到这一场。"""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.4)
        self.assertEqual(self.tracker.end_session(feed.t), [])
        self.tracker.begin_session(2)
        feed.frames(5, boss(LEFT))
        [first] = feed.settled
        self.assertEqual((first.session_id, first.reason, len(first.clicks)), (1, STOPPED, 1))
        feed.tap(LEFT)
        [second] = self.tracker.end_session(feed.t)
        self.assertEqual((second.session_id, second.reason, len(second.clicks)), (2, STARTED_MIDWAY, 1))


class BossCase(TrackerCase):
    def knock_down(self, place: int, *, kind: int = LION, taps: int = 3, hit_class: int = LION_HIT) -> None:
        """看到一只大怪，点击它，然后它的「X打掉」在它所站的位置持续半秒（期间它已经消失）。"""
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
        self.assertEqual(self.tracker.targets(), [])  # 从不再次点击
        for step in range(36):  # 飘走的小的那个
            feed.frame(soul(0.30 + 0.01 * step))
        feed.frames(3, boss(LEFT))  # 大怪再出现一会儿
        feed.seconds(0.9)  # 并且什么都没有
        self.assertEqual(feed.settled, [])
        feed.seconds(1.0, reward())  # 在中间，尽管大怪站在左边
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class, settled.slot, len(settled.clicks)),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, "狮子奖励", LEFT, 3))
        self.assertIsNone(settled.reason)

    def test_knocked_down_without_a_reward_was_stolen(self) -> None:
        feed = self.feed
        self.knock_down(RIGHT)
        feed.seconds(2.5)
        self.assertEqual(feed.settled, [])  # 奖励可能还会来
        feed.seconds(1.0)
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class),
                         (MoleOutcome.KILLED, ClassRole.KILL_OTHER, "狮子打掉"))

    def test_knocked_down_then_another_animal_in_its_place_was_stolen(self) -> None:
        feed = self.feed
        self.knock_down(LEFT)
        feed.frames(10, mouse(3))  # 洞 4 是左边位置的一个
        [settled] = [s for s in feed.settled if s.slot == LEFT]
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_OTHER))

    def test_another_animal_beside_its_place_says_nothing(self) -> None:
        feed = self.feed
        self.knock_down(LEFT)
        feed.frames(10, mouse(6), boss(RIGHT, BEAR))  # 右边位置与左边位置不共享洞
        feed.frame()
        feed.seconds(1.0, reward())
        [settled] = [s for s in feed.settled if s.slot == LEFT]
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))

    def test_a_boss_maybe_replaced_is_timed_from_the_other_one(self) -> None:
        """大怪位置上读到了另一只、换没换还没确认：t_appear（出来后先等从这时起算）是看到另一只的那一帧，新出来
        的不借上一只的时间；读回原来那只，就还是原来那只的。"""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.seconds(2.0, boss(LEFT))
        [lion] = self.tracker.targets()
        feed.frame(boss(LEFT, BEAR))
        other = feed.t
        feed.frame(boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertEqual((target.uid, target.t_appear), (lion.uid, other))
        self.assertLess(lion.t_appear, other - 1.5)
        feed.frame(boss(LEFT))  # 只是读错了两帧
        [target] = self.tracker.targets()
        self.assertEqual((target.uid, target.t_appear), (lion.uid, lion.t_appear))

    def wait(self, **waits: int) -> None:
        """大怪出来后先等多久（毫秒，按类别名）；没给的类别不等。"""
        self.tracker.configure(dataclasses.replace(self.config, class_wait_ms=waits))

    def test_a_boss_is_ready_after_the_wait_of_its_class(self) -> None:
        """什么时候能点：大怪从第一次看到它起，再等它这一类的 class_wait_ms；小怪不等，它的类别设了也不等。"""
        self.wait(狮子=1500, 老鼠=800)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.seconds(0.5, boss(LEFT), mouse(8))
        lion, small = sorted(self.tracker.targets(), key=lambda target: target.slot)
        self.assertEqual(lion.slot, LEFT)
        self.assertAlmostEqual(lion.t_ready, lion.t_appear + 1.5)
        self.assertEqual(small.t_ready, small.t_appear)
        self.wait(狮子=0, 白熊=3000)  # 改参数立即生效；别的类别等不等和它无关
        [lion] = [target for target in self.tracker.targets() if target.slot == LEFT]
        self.assertEqual(lion.t_ready, lion.t_appear)

    def test_a_boss_maybe_replaced_waits_until_both_would_be_ready(self) -> None:
        """换没换还没确认时，两种可能都要等够：原来那只还在，按它的等；换成了另一只，从看到另一只的那一帧起按
        另一只那一类的等。确认换了，新的那只按它自己的等；读回原来那只，就还是原来那只的。"""
        self.wait(狮子=1500, 白熊=3000)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.seconds(2.0, boss(LEFT))
        [lion] = self.tracker.targets()
        self.assertAlmostEqual(lion.t_ready, lion.t_appear + 1.5)
        feed.frame(boss(LEFT, BEAR))
        other = feed.t
        feed.frame(boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertAlmostEqual(target.t_ready, other + 3.0)  # 可能来了一只白熊：从看到它起等 3 秒
        self.wait(狮子=1500, 白熊=0)
        [target] = self.tracker.targets()
        self.assertAlmostEqual(target.t_ready, other)  # 狮子早就等够了，白熊不用等：照常点
        feed.frame(boss(LEFT))  # 只是读错了两帧
        [target] = self.tracker.targets()
        self.assertEqual(target.uid, lion.uid)
        self.assertAlmostEqual(target.t_ready, lion.t_appear + 1.5)
        self.wait(狮子=1500, 白熊=3000)
        feed.frame(boss(LEFT, BEAR))
        other = feed.t
        feed.seconds(1.0, boss(LEFT, BEAR))  # 换成了白熊
        [bear] = self.tracker.targets()
        self.assertNotEqual(bear.uid, lion.uid)
        self.assertEqual(bear.t_appear, other)
        self.assertAlmostEqual(bear.t_ready, other + 3.0)

    def test_a_boss_read_as_two_classes_waits_as_long_as_the_longer(self) -> None:
        """出场时一会儿读成白熊、一会儿读成狮子：哪一类领先都按等得久的狮子等，等够之前一帧都不点。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT, BEAR))
        start = feed.t
        shown, early = 0, []
        for step in range(41):  # 约 1.4 秒
            feed.frame(boss(LEFT, LION if step % 2 == 0 else BEAR))
            targets = self.tracker.targets()
            shown += len(targets)
            early += [target for target in targets if target.t_ready <= feed.t]
        self.assertGreater(shown, 30)  # 早就认出来了，只是还不点
        self.assertEqual(early, [])
        feed.seconds(0.3, boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertAlmostEqual(target.t_ready, start + 1.5)
        self.assertLessEqual(target.t_ready, feed.t)

    def test_a_boss_soon_read_as_a_class_that_does_not_wait_still_waits(self) -> None:
        """狮子看了 5 帧就认出来了，之后一直读成白熊（投票里白熊领先）：还是按狮子等。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(RIGHT))
        start = feed.t
        feed.frames(4, boss(RIGHT))
        feed.seconds(1.0, boss(RIGHT, BEAR))
        [target] = self.tracker.targets()
        self.assertEqual(target.t_appear, start)  # 一只，不是换了一只
        self.assertAlmostEqual(target.t_ready, start + 1.5)
        self.assertGreater(target.t_ready, feed.t)

    def test_a_young_boss_read_as_another_for_a_moment_still_waits(self) -> None:
        """刚出来的狮子有两帧读成了白熊（换没换还没确认）：白熊不用等，可原来那只还在的话还没等够，照样不点。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.seconds(0.5, boss(LEFT))
        feed.frames(2, boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertGreater(target.t_appear, start)  # 换没换还没确认：从看到白熊算
        self.assertAlmostEqual(target.t_ready, start + 1.5)

    def test_a_young_boss_read_as_another_long_enough_to_count_as_one_still_waits(self) -> None:
        """刚出来的狮子读对了几帧，之后一直读成白熊，久到算成换了一只：可能还是那只狮子，照样等到狮子该等的
        时候。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.frames(9, boss(LEFT))
        [lion] = self.tracker.targets()
        feed.seconds(0.9, boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertNotEqual(target.uid, lion.uid)  # 算成了另一只
        self.assertAlmostEqual(target.t_ready, start + 1.5)
        self.assertGreater(target.t_ready, feed.t)

    def test_a_young_boss_missed_for_a_while_and_back_as_another_still_waits(self) -> None:
        """刚出来的狮子漏检了一阵（判为不见），回来读成了白熊，被当成新的一只：可能还是那只狮子，照样等到狮子
        该等的时候。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.seconds(0.2, boss(LEFT))
        [lion] = self.tracker.targets()
        feed.seconds(0.3)  # 漏检：判为不见，在等结果
        self.assertEqual((self.tracker.targets(), self.tracker.pending), ([], 1))
        feed.seconds(0.5, boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertNotEqual(target.uid, lion.uid)  # 新的一只
        self.assertAlmostEqual(target.t_ready, start + 1.5)
        self.assertGreater(target.t_ready, feed.t)

    def test_a_young_boss_missed_for_a_while_and_back_a_little_aside_still_waits(self) -> None:
        """刚出来的狮子漏检了一阵，回来读成了白熊、离旁边那个位置更近（两个位置共用洞，站不下两只）：照样等。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.seconds(0.2, boss(LEFT))
        feed.seconds(0.3)  # 漏检：判为不见，在等结果
        feed.seconds(0.5, boss(MIDDLE, BEAR))
        [target] = self.tracker.targets()
        self.assertEqual(target.slot, MIDDLE)
        self.assertAlmostEqual(target.t_ready, start + 1.5)

    def test_a_boss_out_elsewhere_as_a_young_one_is_missed_does_not_wait_for_it(self) -> None:
        """刚出来的狮子漏检了一阵，这时不和它共用洞的位置上出来一只白熊：那是另一只，不用等。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.seconds(0.2, boss(LEFT))
        feed.seconds(0.3)  # 漏检：判为不见，在等结果
        feed.seconds(0.5, boss(RIGHT, BEAR))
        [target] = self.tracker.targets()
        self.assertEqual((target.slot, target.t_ready), (RIGHT, target.t_appear))

    def test_a_boss_missed_before_it_is_made_out_still_waits(self) -> None:
        """狮子刚看到三帧、还没认定就漏了一帧，接着读成了白熊：照样等到狮子该等的时候。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.frames(2, boss(LEFT))
        self.assertEqual(self.tracker.targets(), [])  # 还没认定
        feed.frame()  # 漏了一帧
        feed.seconds(0.5, boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertAlmostEqual(target.t_ready, start + 1.5)
        self.assertGreater(target.t_ready, feed.t)

    def test_a_boss_missed_before_it_is_made_out_and_back_a_little_aside_still_waits(self) -> None:
        """还没认定就漏了一帧的狮子，回来读成了白熊、离旁边那个共用洞的位置更近：照样等。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.frames(2, boss(LEFT))
        feed.frame()  # 漏了一帧
        feed.seconds(0.5, boss(MIDDLE, BEAR))
        [target] = self.tracker.targets()
        self.assertEqual(target.slot, MIDDLE)
        self.assertAlmostEqual(target.t_ready, start + 1.5)

    def test_a_boss_missed_before_it_is_made_out_does_not_hold_another_board(self) -> None:
        """还没认定就漏了一帧的狮子，接着离开了棋盘：另一个棋盘上同一个位置出来的白熊不用等它。"""
        self.wait(狮子=1500)
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(3, boss(LEFT))
        feed.frame()  # 漏了一帧
        self.tracker.leave(feed.t)
        feed.seconds(0.5, boss(LEFT, BEAR))
        [target] = self.tracker.targets()
        self.assertEqual(target.t_ready, target.t_appear)

    def with_turtles(self) -> Feed:
        """换成认识龙龟的模型（SETTLED_NAMES）：要三种大怪时用。"""
        self.tracker = Tracker(self.config, DEFAULT_HOLES, SETTLED_NAMES)
        self.feed = Feed(self.tracker)
        return self.feed

    def test_a_young_boss_read_as_one_and_then_another_still_waits(self) -> None:
        """刚出来的狮子先读成白熊、再读成龙龟，每次都久到算成换了一只：照样等到狮子该等的时候，一帧都不早点。"""
        feed = self.with_turtles()
        self.wait(狮子=2000)
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT))
        start = feed.t
        feed.frames(6, boss(LEFT))
        [lion] = self.tracker.targets()
        feed.seconds(0.85, boss(LEFT, BEAR))
        [bear] = self.tracker.targets()
        self.assertNotEqual(bear.uid, lion.uid)  # 算成了白熊
        early = []
        for _ in range(45):  # 1.5 秒
            feed.frame(boss(LEFT, TURTLE))
            early += [target for target in self.tracker.targets() if target.t_ready <= feed.t < start + 2.0]
        [turtle] = self.tracker.targets()
        self.assertNotIn(turtle.uid, (lion.uid, bear.uid))  # 又算成了龙龟
        self.assertAlmostEqual(turtle.t_ready, start + 2.0)
        self.assertEqual(early, [])

    def test_a_boss_read_as_two_classes_and_then_replaced_still_waits_as_long_as_the_longer(self) -> None:
        """出场时多半读成白熊、夹着几帧狮子，接着一直读成龙龟，久到算成换了一只：照样按狮子等。"""
        feed = self.with_turtles()
        self.wait(狮子=1500)
        self.tracker.begin_session(1)
        feed.frame(boss(LEFT, BEAR))
        start = feed.t
        for step in range(12):  # 白熊领先，夹着狮子
            feed.frame(boss(LEFT, LION if step % 3 == 0 else BEAR))
        [first] = self.tracker.targets()
        feed.seconds(0.9, boss(LEFT, TURTLE))
        [target] = self.tracker.targets()
        self.assertNotEqual(target.uid, first.uid)  # 算成了龙龟
        self.assertAlmostEqual(target.t_ready, start + 1.5)
        self.assertGreater(target.t_ready, feed.t)

    def test_gone_without_being_knocked_down_timed_out(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(MIDDLE))
        feed.tap(MIDDLE)
        feed.frames(3, boss(MIDDLE))
        feed.seconds(0.5)
        self.assertEqual(feed.state(MIDDLE), HoleState.ENDED)
        feed.frames(10, mouse(5))  # 洞 6 是中间位置的一个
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
        feed.seconds(0.4)  # 有一会儿没被看到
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
        feed.frames(4, boss(MIDDLE, BEAR))  # 再出现一会儿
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
        feed.frames(10, mouse(3))  # 它的位置上出现另一只动物不能说明它被抢了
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
        feed.seconds(1.0, reward())  # 奖励下看不到地鼠
        feed.seconds(2.0, mouse(8))  # 奖励页过去了：棋盘上又看得到动物
        self.assertFalse(self.tracker.reward_showing)
        by_slot = {s.slot: s for s in feed.settled}
        self.assertEqual((by_slot[LEFT].outcome, by_slot[LEFT].effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))
        # 在它下面消失：怎样消失的未知（而且这里它的类型没有存活时长来判断是否超时）
        self.assertEqual((by_slot[9].outcome, by_slot[9].reason), (MoleOutcome.UNCERTAIN, HIDDEN))
        self.assertEqual([t.slot for t in self.tracker.targets()], [8])

    def test_the_small_one_floating_over_another_boss_does_not_knock_it_down(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))  # 两只狮子
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.seconds(0.5, hit(LEFT), boss(RIGHT))
        feed.frame(boss(RIGHT))
        feed.seconds(1.0, boss(RIGHT), soul(0.66))  # 在右边的狮子上方
        self.assertEqual(feed.state(RIGHT), HoleState.HITTING)
        self.assertEqual(self.tracker.targets(), [])  # 左边那只的奖励还没来：什么都不点
        feed.seconds(1.0, boss(RIGHT), reward())
        [settled] = feed.settled
        self.assertEqual((settled.slot, settled.outcome, settled.effect_role),
                         (LEFT, MoleOutcome.KILLED, ClassRole.KILL_SELF))
        feed.frames(12, boss(RIGHT))  # 奖励页过去了：右边那只没有被打倒，接着点它
        self.assertEqual([t.slot for t in self.tracker.targets()], [RIGHT])

    def test_a_reward_two_bosses_wait_for_counts_for_neither(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.seconds(0.5, hit(LEFT), hit(RIGHT))
        feed.seconds(1.0, reward())
        feed.seconds(3.5, mouse(9))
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
        feed.seconds(0.5, reward())  # 又是狮子的奖励，不是熊的
        feed.seconds(1.0, reward(BEAR_REWARD))
        self.assertEqual({(s.slot, s.outcome, s.effect_class) for s in feed.settled},
                         {(LEFT, MoleOutcome.KILLED, "狮子奖励"), (RIGHT, MoleOutcome.KILLED, "白熊奖励")})

    def test_a_reward_is_not_for_a_boss_we_never_tapped(self) -> None:
        """两只狮子，只点过左边那只，它倒下时没认出它的「狮子打掉」。奖励是左边那只的：右边那只一下都
        没点过，不是我们打倒的，奖励页过后接着点它。"""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.seconds(0.5, boss(RIGHT))
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.slot, settled.outcome, settled.effect_role, settled.reason),
                         (LEFT, MoleOutcome.KILLED, ClassRole.KILL_SELF, None))
        feed.frames(12, boss(RIGHT))
        self.assertEqual([t.slot for t in self.tracker.targets()], [RIGHT])

    def test_knocked_down_when_the_session_ends_still_gets_its_outcome(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.frames(2, hit(LEFT))  # 被打倒，还没消失
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.seconds(0.5, hit(LEFT))
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.session_id), (MoleOutcome.KILLED, 1))

    def test_knocked_down_in_one_session_and_seen_again_as_the_next_starts_is_still_its_own(self) -> None:
        """第 1 场打倒了狮子，停下来；倒下的余影又被看到，这时开始了第 2 场：奖励还是第 1 场的。"""
        feed = self.feed
        self.knock_down(LEFT)
        self.assertEqual(self.tracker.end_session(feed.t), [])
        for step in range(36):  # 飘走的小的那个
            feed.frame(soul(0.30 + 0.01 * step))
        feed.frames(3, boss(LEFT))  # 倒下的余影
        self.tracker.begin_session(2)
        feed.seconds(0.9)
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.session_id, settled.outcome, settled.reason, len(settled.clicks)),
                         (1, MoleOutcome.KILLED, None, 3))

    def test_thought_knocked_down_in_one_session_and_standing_as_the_next_starts(self) -> None:
        """第 1 场以为打倒了狮子（误读），停下来；它一直站着，还没站满就开始了第 2 场：第 1 场照常记下它（不确定），
        第 2 场重新算，第 1 场的点击不算到第 2 场。"""
        feed = self.feed
        self.knock_down(LEFT)
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.seconds(0.5, boss(LEFT))
        self.tracker.begin_session(2)
        feed.seconds(3.0, boss(LEFT))
        [first] = feed.settled
        self.assertEqual((first.session_id, first.reason, len(first.clicks)), (1, STOPPED, 3))
        [target] = self.tracker.targets()
        self.assertEqual(target.clicks, 0)
        [second] = self.tracker.end_session(feed.t)
        self.assertEqual((second.session_id, second.reason, len(second.clicks)), (2, STARTED_MIDWAY, 0))

    def test_a_boss_missed_as_tapping_starts_is_tapped_when_back(self) -> None:
        """开始点击时大怪正好漏检了一阵（已判为不见、在等结果），开始以后又看到它：和开始时就在场的一样，接着点、
        切倍率，记下来但不计入（started_midway）。"""
        feed = self.feed
        feed.seconds(2.0, boss(LEFT))
        feed.seconds(0.4)  # 漏检：判为不见，在等结果
        self.tracker.begin_session(1)
        feed.seconds(0.5, boss(LEFT))
        [target] = self.tracker.targets()
        self.assertEqual(target.slot, LEFT)
        self.assertLessEqual(target.t_ready, feed.t)
        self.assertTrue(self.tracker.boss_up())
        feed.tap(LEFT)
        [settled] = self.tracker.end_session(feed.t)
        self.assertEqual((settled.session_id, settled.reason, len(settled.clicks)), (1, STARTED_MIDWAY, 1))

    def test_hidden_by_a_dimming_reward_page_as_tapping_starts_is_tapped_after_it(self) -> None:
        """开始前大怪和整个棋盘一起不见（奖励页出来之前屏幕先暗一下），开始以后奖励页出来、过去，它还在：
        和开始时就在场的一样，接着点。"""
        feed = self.feed
        feed.seconds(2.0, boss(LEFT))
        feed.seconds(0.3)  # 暗了一下
        self.tracker.begin_session(1)
        feed.seconds(0.6, key())
        feed.seconds(1.0, boss(LEFT))
        [target] = self.tracker.targets()
        self.assertLessEqual(target.t_ready, feed.t)
        self.assertTrue(self.tracker.boss_up())
        [settled] = self.tracker.end_session(feed.t)
        self.assertEqual((settled.session_id, settled.reason), (1, STARTED_MIDWAY))

    def test_a_boss_read_twice_is_not_knocked_down(self) -> None:
        """模型把站着的狮子读成 狮子，并且在同一个框上更确定地读成 狮子打掉：它是站着的
        狮子，继续被点击，直到它确实被打倒（它所站的位置只剩 狮子打掉）。"""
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
        feed.seconds(0.5, hit(LEFT), boss(LEFT, confidence=0.32))  # 低于它被跟踪的置信度
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        self.assertEqual(self.tracker.targets(), [])

    def test_a_knock_down_read_on_a_boss_that_stands_on_knocks_nothing_down(self) -> None:
        """模型连续两帧把站着的狮子读成 狮子打掉：它暂时不被理会（它可能
        正在倒下），然后继续被点击，当它消失时它的 狮子打掉 确实在那里，就算被打倒。"""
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
        """正在出现的狮子在它的最初几帧被读成 狮子打掉：它会被点击，不会被放弃。"""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(4, boss(LEFT), detection(LION_HIT, (0.26, 0.32, 0.42, 0.58), 0.8))  # 不在同一个框上
        feed.seconds(1.0, boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.CONFIRMED)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])

    def test_a_knock_down_that_stays_on_a_standing_boss_stops_the_taps_for_a_moment_only(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        for _ in range(15):  # 狮子 和 狮子打掉 轮流出现，各持续一秒
            feed.frame(hit(LEFT))
            feed.frame(boss(LEFT))
        self.assertEqual(self.tracker.targets(), [])
        for _ in range(15):
            feed.frame(hit(LEFT))
            feed.frame(boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])

    def test_knocked_down_but_standing_again_was_not_knocked_down(self) -> None:
        """狮子有半秒没被看到，在它所站的位置读到了它的 狮子打掉；然后它像之前一样
        站在那里（或者下一只狮子出现在那里）。两秒之后它再次被点击；它不计入。"""
        feed = self.feed
        self.knock_down(LEFT)
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(1.0, boss(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)  # 被打倒的可能再出现一会儿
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
        self.knock_down(LEFT, hit_class=BEAR_HIT)  # 迹象的类型被误读
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(3.5)
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class),
                         (MoleOutcome.KILLED, ClassRole.KILL_OTHER, "白熊打掉"))

    def test_the_next_boss_coming_up_does_not_knock_down_the_one_gone(self) -> None:
        """一只狮子消失了；不到一秒之后一只熊出现在它的位置上，起初被读成 白熊打掉。这
        说明不了关于狮子的任何事情。"""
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
        self.assertEqual([t.slot for t in self.tracker.targets()], [LEFT])  # 熊

    def test_its_own_knock_down_soon_after_it_went_knocks_it_down(self) -> None:
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT))
        feed.tap(LEFT)
        feed.frames(3, boss(LEFT))
        feed.seconds(0.8)  # 它倒下时什么都没读到
        feed.seconds(0.3, hit(LEFT))
        self.assertEqual(feed.state(LEFT), HoleState.BEATEN)
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role), (MoleOutcome.KILLED, ClassRole.KILL_SELF))

    def test_the_reward_goes_to_the_one_going_down(self) -> None:
        """两只狮子；正在倒下的那只彻底消失之前，奖励就出现了。"""
        feed = self.feed
        self.tracker.begin_session(1)
        feed.frames(10, boss(LEFT), boss(RIGHT))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.frames(3, hit(LEFT), boss(RIGHT))
        self.assertEqual(feed.state(LEFT), HoleState.HITTING)  # 还没消失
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
        feed.frames(2, hit(LEFT))  # 误读
        self.assertEqual(self.tracker.end_session(feed.t), [])  # 它可能还会得到它的奖励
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
        nearly = detection(LION_HIT, (0.23, 0.24, 0.45, 0.59), 0.6)  # 狮子的框，稍微偏一点
        kept = [lion, bear, hit(RIGHT), hit(LEFT, BEAR_HIT), soul(0.30)]  # 另一只大怪的，或不在它的框上
        self.assertEqual(self.tracker.dedupe([hit(LEFT), lion, nearly, bear, hit(RIGHT), hit(LEFT, BEAR_HIT),
                                              soul(0.30), hit(RIGHT, BEAR_HIT)]), kept)
        unsure = [boss(LEFT, confidence=0.32), hit(LEFT)]
        self.assertEqual(self.tracker.dedupe(unsure), unsure)


class _Lifetimes(unittest.TestCase):
    """默认存活时长下已经开始的一个场次：老鼠 为 10.6 s，狮子 为 51.4 s，容差 1 s。"""

    names = NAMES

    def setUp(self) -> None:
        self.config = WhackConfig()
        self.tracker = Tracker(self.config, DEFAULT_HOLES, self.names)
        self.feed = Feed(self.tracker)
        self.tracker.begin_session(1)

    def outcomes(self) -> list[tuple[int, MoleOutcome, str | None]]:
        return [(m.slot, m.outcome, m.reason) for m in sorted(self.feed.settled, key=lambda m: (m.t_appear, m.slot))]

    def kill_after(self, hole: int, *others) -> None:
        """洞里的地鼠消失，之后出现它的击杀特效；期间其他的留着。"""
        feed = self.feed
        feed.seconds(0.4, *others)
        feed.seconds(0.3, money(hole), *others)
        feed.seconds(1.0, *others)


class LifetimeCase(_Lifetimes):
    """同一类型的每只动物在场上停留的时间相同，除非它被打掉。这里的模型不认识「奖励结算」
    （SettlementCase 的认识）。"""

    # -- 超时 ----------------------------------------------------------------------------

    def test_gone_when_its_time_is_up_timed_out(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(10.3, mouse(0))
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None)])

    def test_gone_well_before_its_time_without_a_kill_effect_is_not_counted(self) -> None:
        feed = self.feed
        feed.seconds(9.1, mouse(0), mouse(9))  # 比它的时间少 1.5 s
        feed.seconds(0.7, mouse(9))  # 少 0.8 s：在容差之内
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
        """狮子站满了它的整个 51.4 s；它回去时被读成 狮子打掉。它超时了：没有人抢它。"""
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

    # -- 被奖励遮住 ---------------------------------------------------------------------

    def test_still_there_after_a_reward_is_the_same_animal(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        first = feed.tap(0)
        feed.frames(10, mouse(0))
        [before] = self.tracker.targets()
        feed.seconds(1.5, reward())  # 在它下面没被看到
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
        feed.seconds(10.0, mouse(0))  # 它的 10.6 s 在奖励下用完了
        feed.seconds(1.5, reward())
        feed.seconds(2.0, mouse(5))
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None)])

    def test_gone_under_a_reward_before_its_time_was_stolen(self) -> None:
        """奖励页期间我们点不了：它没到出场时长就不见了，又没有击杀特效，是别人打掉的。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.5, reward())
        feed.seconds(2.0, mouse(5))
        [mole] = feed.settled
        self.assertEqual((mole.slot, mole.outcome, mole.effect_role, mole.effect_class, mole.reason, len(mole.clicks)),
                         (0, MoleOutcome.KILLED, ClassRole.KILL_OTHER, None, None, 1))

    def test_gone_under_a_reward_before_its_time_without_our_taps_is_not_counted(self) -> None:
        feed = self.feed
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.5, reward())
        feed.seconds(2.0, mouse(5))
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, NO_CLICKS)])

    def test_killed_under_a_reward_by_its_effect(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(10, mouse(0))
        feed.seconds(1.0, reward())
        feed.seconds(0.3, reward(), money(0))  # 它的击杀特效在奖励旁边显示
        feed.seconds(2.0, mouse(5))
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.KILLED, None)])

    def test_first_seen_after_a_reward_it_may_be_older_than_it_looks(self) -> None:
        feed = self.feed
        feed.frames(5)
        feed.seconds(2.0, reward())  # 它在奖励下出现
        feed.seconds(8.8, mouse(1))  # 自奖励出现以来 10.8 s
        feed.seconds(1.0)
        feed.seconds(8.8, mouse(2))  # 被看到正在出现：8.8 s 远少于它的时间
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(1, MoleOutcome.ESCAPED, None), (2, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])

    def test_past_its_time_after_a_reward_it_is_another_one(self) -> None:
        feed = self.feed
        feed.seconds(10.0, mouse(0))
        feed.seconds(2.0, reward())  # 它的时间在它下面用完了，连容差一起
        feed.seconds(2.0, mouse(0))  # 它这个类型的另一只
        feed.seconds(2.0)
        first, second = sorted(feed.settled, key=lambda m: m.t_appear)
        self.assertNotEqual(first.uid, second.uid)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None), (0, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])
        self.assertLess(first.t_last_seen, second.t_appear)

    def test_several_found_gone_after_a_reward_are_not_a_scene_change(self) -> None:
        feed = self.feed
        holes = [0, 2, 4, 6, 8]
        feed.frames(10, *(mouse(h) for h in holes))
        for hole in holes:
            feed.tap(hole)
        feed.seconds(1.0, *(mouse(h) for h in holes))
        feed.seconds(1.5, reward())
        feed.seconds(2.0, mouse(9))
        self.assertEqual({(m.outcome, m.effect_role, m.reason) for m in feed.settled},
                         {(MoleOutcome.KILLED, ClassRole.KILL_OTHER, None)})
        self.assertEqual(len(feed.settled), 5)

    def test_a_tap_that_fell_on_a_reward_is_not_counted(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frame(mouse(0))  # 奖励已经在屏幕上：显示它的帧接下来才到
        feed.seconds(1.0, reward())
        feed.frames(12, mouse(0))
        feed.tap(0)
        feed.frames(3, mouse(0))
        self.kill_after(0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, TAP_BLOCKED)])

    def test_a_boss_tap_that_fell_on_a_key_still_counts(self) -> None:
        """大怪要挨几十下，差一下不要紧：有一下点在钥匙上，它照常记打掉，下数照常算（第 21 次的腾蛇）。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frame(boss(RIGHT))  # 钥匙已经在屏幕上：显示它的帧接下来才到
        feed.seconds(1.0, key())
        feed.frames(12, boss(RIGHT))  # 钥匙过去，还是那只
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(1.0, reward())
        [settled] = feed.settled
        self.assertEqual((settled.outcome, settled.effect_role, settled.reason, len(settled.clicks)),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, None, 2))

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
        self.assertEqual(self.tracker.orphan_effects, 0)  # 奖励道具不属于任何人：不算漏掉一个

    # -- 奖励结算页（模型不认识「奖励结算」） ------------------------------------------------

    def test_the_settlement_after_a_reward_still_covers_the_board(self) -> None:
        """奖励页的最后一段（压暗的「奖励结算」）这样的模型认不出，也看不到下面的动物：仍算奖励页，
        不点、不算消失。之后在它位置上的是同一只，接着点、接着数。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        first = feed.tap(0)
        feed.frames(10, mouse(0))
        [before] = self.tracker.targets()
        feed.seconds(1.5, reward())
        feed.seconds(4.0)  # 结算页：什么都认不出
        self.assertTrue(self.tracker.reward_showing)
        self.assertEqual((self.tracker.targets(), feed.state(0), self.tracker.pending), ([], HoleState.HITTING, 0))
        feed.frames(12, mouse(0))
        self.assertFalse(self.tracker.reward_showing)
        self.assertEqual([target.uid for target in self.tracker.targets()], [before.uid])
        second = feed.tap(0)
        feed.frames(3, mouse(0))
        self.kill_after(0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason, mole.clicks), (MoleOutcome.KILLED, None, (first, second)))

    def test_once_the_board_shows_again_the_reward_page_is_over(self) -> None:
        """奖励之后棋盘上又看到了动物，奖励页就结束了：之后棋盘再空，是上面的动物走了。"""
        feed = self.feed
        feed.seconds(10.0, mouse(0))
        feed.seconds(1.0, mouse(0), reward())  # 奖励下面还看得到它
        feed.frames(3, mouse(0))
        feed.seconds(1.0)  # 它的时间到了，走了
        self.assertFalse(self.tracker.reward_showing)
        feed.seconds(1.0)  # 等满击杀特效
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None)])

    def test_an_empty_board_counts_as_the_reward_page_for_a_while_only(self) -> None:
        feed = self.feed
        feed.seconds(1.0, reward())
        feed.seconds(14.5)
        self.assertTrue(self.tracker.reward_showing)
        feed.seconds(1.0)
        self.assertFalse(self.tracker.reward_showing)

    def test_a_boss_there_through_a_reward_page_is_the_same_boss(self) -> None:
        """第 13 次的牛魔王：另一只大怪的奖励页期间（最后 5.7 s 是认不出的结算页）它一直站着。
        之后接着点的是同一只；「强敌来袭」之后 5.5 s 它走了：超时，只记一次。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        first = feed.tap(RIGHT)
        feed.frames(10, boss(RIGHT))
        [before] = self.tracker.targets()
        feed.seconds(12.3, reward(BEAR_REWARD))
        feed.seconds(5.7)  # 结算页
        feed.frames(12, boss(RIGHT))
        self.assertEqual(([target.uid for target in self.tracker.targets()], self.tracker.pending), ([before.uid], 0))
        second = feed.tap(RIGHT)
        feed.seconds(10.0, boss(RIGHT))
        feed.seconds(0.5, boss(RIGHT), dragon())  # 强敌来袭：它最多再待 5 s
        feed.seconds(5.0, boss(RIGHT))
        feed.seconds(3.5)
        [settled] = feed.settled
        self.assertEqual((settled.uid, settled.outcome, settled.reason, settled.clicks),
                         (before.uid, MoleOutcome.ESCAPED, None, (first, second)))

    def test_a_boss_gone_under_a_reward_page_before_its_time_was_stolen(self) -> None:
        """奖励页期间不见了，存活时长又没到：我们点不了，是别人打掉的。它自己的奖励可能排在奖励页
        后面，所以从奖励页结束起等满 reward_wait，其间它的位置上出现的动物也说明不了什么。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(10, boss(RIGHT))
        feed.seconds(12.3, reward(BEAR_REWARD))
        feed.seconds(5.7)  # 结算页
        feed.seconds(2.5, mouse(5))  # 洞 6 在它的位置上
        self.assertEqual(feed.settled, [])
        feed.seconds(1.0, mouse(5))
        [settled] = feed.settled
        self.assertEqual((settled.slot, settled.outcome, settled.effect_role, settled.effect_class, settled.reason),
                         (RIGHT, MoleOutcome.KILLED, ClassRole.KILL_OTHER, None, None))

    def test_a_knocked_down_boss_waits_for_its_reward_behind_another_reward(self) -> None:
        """被打倒后先来了别的奖励页：它自己的奖励排在后面。等奖励从奖励页结束算起，奖励页之后
        它的位置上出现的动物也不说明它被抢了。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(6.0, key())
        feed.seconds(3.0)  # 结算页
        feed.seconds(2.0, mouse(5))  # 洞 6 在它的位置上
        self.assertEqual(feed.settled, [])
        feed.seconds(1.0, mouse(5), reward())
        [settled] = [m for m in feed.settled if m.slot == RIGHT]
        self.assertEqual((settled.outcome, settled.effect_role, settled.effect_class, settled.reason),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, "狮子奖励", None))

    # -- 龙（强敌来袭） ------------------------------------------------------------------------

    def test_the_dragon_cuts_every_stay_to_its_countdown(self) -> None:
        """「强敌来袭」：场上的动物最多再待 5 s，到点走算超时。只剩不到 5 s 的照旧。"""
        feed = self.feed
        feed.seconds(8.0, mouse(0))
        feed.seconds(1.0, mouse(0), mouse(5))
        feed.seconds(0.5, mouse(0), mouse(5), dragon())  # 0 还剩 1.1 s，5 还剩 9.6 s
        feed.seconds(1.1, mouse(0), mouse(5))  # 0 到了它自己的时间
        feed.seconds(3.6, mouse(5))  # 5 在倒计时结束时走
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.ESCAPED, None), (5, MoleOutcome.ESCAPED, None)])

    def test_a_dragon_seen_once_or_unsurely_changes_nothing(self) -> None:
        feed = self.feed
        feed.seconds(1.0, mouse(0))
        feed.frame(mouse(0), dragon())  # 只有一帧：误读
        feed.seconds(1.5, mouse(0), dragon(0.2))  # 太不确定
        feed.frame(mouse(0), dragon())  # 隔了一会儿又一帧：另一次，也只有一帧
        feed.seconds(4.0, mouse(0))
        feed.seconds(2.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])

    def test_leaving_the_board_forgets_the_dragon(self) -> None:
        feed = self.feed
        feed.seconds(0.5, mouse(0), dragon())
        feed.settled += self.tracker.leave(feed.t)
        feed.frame(mouse(9), gap=0.4)  # 下一个房间：先显示的那只本来就在
        feed.seconds(0.5, mouse(9))
        feed.seconds(6.0, mouse(9), mouse(5))  # 新出来的：上一个房间的倒计时管不到它
        feed.seconds(2.0, mouse(9))
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, LEFT_BOARD), (5, MoleOutcome.UNCERTAIN, VANISHED_EARLY)])

    # -- 场景切换 -------------------------------------------------------------------------

    def test_back_after_a_scene_change_is_the_same_animal(self) -> None:
        feed = self.feed
        holes = [0, 2, 4, 6, 8]
        feed.frames(10, *(mouse(h) for h in holes))
        first = feed.tap(0)
        feed.frames(10, *(mouse(h) for h in holes))
        before = {target.slot: target.uid for target in self.tracker.targets()}
        feed.seconds(1.0)  # 屏幕显示了别的东西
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
        self.assertEqual(self.feed.settled, [])  # 它们可能还会回来
        self.feed.seconds(9.0)
        self.assertEqual(len(self.feed.settled), 5)
        self.assertEqual({(m.outcome, m.reason) for m in self.feed.settled}, {(MoleOutcome.UNCERTAIN, SCENE_CHANGE)})


class SettlementCase(_Lifetimes):
    """认识「奖励结算」的模型。奖励流程是 打倒 → 「X奖励」 → 「奖励结算」 → 棋盘回来：奖励页到结算
    消失为止，什么都认不出的画面就是棋盘上什么都没有。白熊和龙龟的奖励后面没有结算。我们点过的
    大怪被打倒之后，到它的奖励出来（或确定被抢）为止什么都不点。"""

    names = SETTLED_NAMES

    # -- 奖励页到结算为止 -------------------------------------------------------------------

    def test_the_settlement_is_the_end_of_the_reward_page(self) -> None:
        """「奖励结算」和奖励一样：不点它（它不是动物），下面的动物不算消失。之后在原位的是同一只，
        接着点、接着数。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        first = feed.tap(0)
        feed.frames(10, mouse(0))
        [before] = self.tracker.targets()
        feed.seconds(1.5, reward())
        feed.seconds(4.0, settlement())
        self.assertTrue(self.tracker.reward_showing)
        self.assertEqual((self.tracker.targets(), feed.state(0), self.tracker.pending), ([], HoleState.HITTING, 0))
        self.assertEqual([view.state for view in self.tracker.view(feed.t) if view.slot != 0],
                         [HoleState.EMPTY] * 12)  # 结算的牌子不在哪个洞里
        feed.frames(12, mouse(0))
        self.assertFalse(self.tracker.reward_showing)
        self.assertEqual([target.uid for target in self.tracker.targets()], [before.uid])
        second = feed.tap(0)
        feed.frames(3, mouse(0))
        self.kill_after(0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.reason, mole.clicks), (MoleOutcome.KILLED, None, (first, second)))
        self.assertEqual(self.tracker.orphan_effects, 0)

    def test_the_dark_moment_before_the_settlement_is_still_the_page(self) -> None:
        """奖励没了、结算还没出来的那一小段屏幕暗着，什么都认不出（牛魔王的转盘之后）：仍算奖励页。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(10, mouse(0))
        [before] = self.tracker.targets()
        feed.seconds(1.0, reward())
        feed.seconds(0.6)
        self.assertTrue(self.tracker.reward_showing)
        self.assertEqual((feed.state(0), self.tracker.pending), (HoleState.HITTING, 0))
        feed.seconds(1.5, settlement())
        feed.frames(12, mouse(0))
        self.assertFalse(self.tracker.reward_showing)
        self.assertEqual(([target.uid for target in self.tracker.targets()], self.tracker.pending), ([before.uid], 0))

    def test_a_reward_waits_only_a_moment_for_its_settlement(self) -> None:
        feed = self.feed
        feed.seconds(1.0, reward())
        feed.seconds(0.9)
        self.assertTrue(self.tracker.reward_showing)
        feed.seconds(0.3)
        self.assertFalse(self.tracker.reward_showing)

    def test_once_its_settlement_showed_the_page_ends_with_it(self) -> None:
        """结算出来过就不用再等它：它一消失棋盘就回来，哪怕它只闪了一下。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.seconds(1.0, reward())
        feed.seconds(0.2, settlement())
        feed.seconds(0.5, mouse(0))  # 离奖励最后被看到还不到 1 s
        self.assertFalse(self.tracker.reward_showing)
        self.assertEqual(len(self.tracker.targets()), 1)

    def test_nothing_recognized_after_the_page_is_an_empty_board(self) -> None:
        """结算消失后什么都认不出，就是棋盘上什么都没有：原来的那只走了（不像不认识结算的模型那样
        再等到棋盘上看到动物为止）。存活时长没到：奖励页期间被抢了。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(10, mouse(0))
        feed.seconds(1.0, reward())
        feed.seconds(1.0, settlement())
        feed.seconds(0.5)
        self.assertFalse(self.tracker.reward_showing)
        feed.seconds(2.0)
        [mole] = feed.settled
        self.assertEqual((mole.slot, mole.outcome, mole.effect_role, mole.reason),
                         (0, MoleOutcome.KILLED, ClassRole.KILL_OTHER, None))

    def test_the_white_bear_and_the_turtle_have_no_settlement(self) -> None:
        """白熊和龙龟的奖励一消失棋盘就回来了，不等结算；狮子的奖励和钥匙（宝库）后面有结算。"""
        for kind, waits in ((BEAR_REWARD, False), (TURTLE_REWARD, False), (LION_REWARD, True), (KEY, True)):
            with self.subTest(kind=SETTLED_NAMES[kind]):
                self.setUp()
                self.feed.seconds(1.0, reward(kind))
                self.feed.seconds(0.5)
                self.assertEqual(self.tracker.reward_showing, waits)

    # -- 打倒和奖励之间不点 -----------------------------------------------------------------

    def test_nothing_is_tapped_between_a_knock_down_and_its_reward(self) -> None:
        """龙龟：「龙龟打掉」之后将近 1 s 棋盘还亮着、动物都在，然后才是「龙龟奖励」。这中间什么都不点。
        打倒 + 奖励就出结果；它没有结算，奖励一消失就接着点原来的动物。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT, TURTLE), mouse(0))
        feed.tap(RIGHT)
        feed.tap(0)
        feed.frames(3, boss(RIGHT, TURTLE), mouse(0))
        [before] = [target for target in self.tracker.targets() if target.slot == 0]
        self.assertFalse(self.tracker.reward_due)
        feed.frames(3, hit(RIGHT, TURTLE_HIT), mouse(0))
        self.assertEqual((self.tracker.reward_due, self.tracker.targets()), (True, []))  # 从它开始倒下起
        feed.seconds(0.5, hit(RIGHT, TURTLE_HIT), mouse(0))
        self.assertEqual((self.tracker.reward_due, self.tracker.targets()), (True, []))
        feed.seconds(0.9, mouse(0))  # 「龙龟打掉」没了，奖励还没来
        self.assertEqual((self.tracker.reward_due, self.tracker.targets(), feed.settled), (True, [], []))
        feed.seconds(2.0, reward(TURTLE_REWARD))
        [turtle] = feed.settled
        self.assertEqual((turtle.slot, turtle.outcome, turtle.effect_role, turtle.effect_class, turtle.reason),
                         (RIGHT, MoleOutcome.KILLED, ClassRole.KILL_SELF, "龙龟奖励", None))
        self.assertFalse(self.tracker.reward_due)
        feed.frames(12, mouse(0))
        self.assertFalse(self.tracker.reward_showing)
        self.assertEqual([target.uid for target in self.tracker.targets()], [before.uid])

    def test_taps_go_on_once_the_knocked_down_boss_was_stolen(self) -> None:
        """奖励在 reward_wait 内没来：是别人打倒的，接着点。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT), mouse(0))
        feed.tap(RIGHT)
        feed.tap(0)
        feed.frames(3, boss(RIGHT), mouse(0))
        feed.seconds(0.5, hit(RIGHT), mouse(0))
        feed.seconds(2.8, mouse(0))
        self.assertEqual((self.tracker.reward_due, self.tracker.targets(), feed.settled), (True, [], []))
        feed.seconds(0.4, mouse(0))
        [lion] = feed.settled
        self.assertEqual((lion.slot, lion.outcome, lion.effect_role), (RIGHT, MoleOutcome.KILLED, ClassRole.KILL_OTHER))
        self.assertFalse(self.tracker.reward_due)
        self.assertEqual([target.slot for target in self.tracker.targets()], [0])

    def test_the_white_bear_shown_stolen_lets_the_taps_go_on_at_once(self) -> None:
        feed = self.feed
        feed.frames(10, boss(RIGHT, BEAR), mouse(0))
        feed.tap(RIGHT)
        feed.tap(0)
        feed.frames(3, boss(RIGHT, BEAR), mouse(0))
        feed.seconds(0.5, hit(RIGHT, BEAR_HIT), mouse(0))
        self.assertEqual((self.tracker.reward_due, self.tracker.targets()), (True, []))
        feed.frames(3, detection(BEAR_STOLEN, BOSS_BOXES[RIGHT], 0.8), mouse(0))
        self.assertFalse(self.tracker.reward_due)
        self.assertEqual([target.slot for target in self.tracker.targets()], [0])

    def test_a_boss_we_never_tapped_going_down_stops_nothing(self) -> None:
        """没点过的大怪被打倒：不是我们打的，奖励不会来，照常点别的。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT), mouse(0))
        feed.tap(0)
        feed.frames(3, boss(RIGHT), mouse(0))
        feed.seconds(0.5, hit(RIGHT), mouse(0))
        self.assertFalse(self.tracker.reward_due)
        self.assertEqual([target.slot for target in self.tracker.targets()], [0])

    def test_no_reward_is_due_outside_a_session(self) -> None:
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        self.assertTrue(self.tracker.reward_due)
        feed.settled += self.tracker.end_session(feed.t)
        self.assertFalse(self.tracker.reward_due)

    # -- 奖励页出来之前的那一暗 ---------------------------------------------------------------

    def test_animals_lost_in_the_dark_before_a_reward_page_were_only_hidden(self) -> None:
        """腾蛇那样的奖励页出来之前屏幕先暗半秒，什么都认不出。那一会儿「不见」的动物是被挡住了：
        奖励页结束后还在原位的是同一只，接着点、接着数；不在了、存活时长又没到的是奖励页期间被抢的。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT), mouse(0), mouse(1))
        feed.tap(RIGHT)
        first = feed.tap(0)
        feed.tap(1)
        feed.frames(3, boss(RIGHT), mouse(0), mouse(1))
        [before] = [target for target in self.tracker.targets() if target.slot == 0]
        feed.seconds(0.5, hit(RIGHT), mouse(0), mouse(1))
        feed.seconds(0.5)  # 暗了：打掉的迹象和动物都认不出
        self.assertEqual(self.tracker.pending, 3)  # 被打倒的狮子，和两只「不见了」的老鼠
        feed.seconds(2.0, reward())
        self.assertEqual((feed.state(0), feed.state(1), self.tracker.pending),
                         (HoleState.HITTING, HoleState.HITTING, 0))
        feed.seconds(2.0, settlement())
        page_end = feed.t
        feed.frames(12, mouse(0))
        self.assertEqual([target.uid for target in self.tracker.targets()], [before.uid])
        second = feed.tap(0)
        feed.seconds(2.0, mouse(0))
        [stolen] = [mole for mole in feed.settled if mole.slot == 1]
        self.assertEqual((stolen.outcome, stolen.effect_role, stolen.reason),
                         (MoleOutcome.KILLED, ClassRole.KILL_OTHER, None))
        self.assertGreater(stolen.t_vanish, page_end)  # 什么时候走的不知道：棋盘回来时它不在了
        self.kill_after(0)
        [mole] = [mole for mole in feed.settled if mole.slot == 0]
        self.assertEqual((mole.outcome, mole.effect_role, mole.reason, mole.clicks),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, None, (first, second)))

    def test_a_whole_board_lost_in_that_dark_is_not_a_scene_change(self) -> None:
        feed = self.feed
        holes = (0, 1, 7, 8)
        mice = [mouse(hole) for hole in holes]
        feed.frames(10, boss(RIGHT), *mice)
        feed.tap(RIGHT)
        for hole in holes:
            feed.tap(hole)
        feed.frames(3, boss(RIGHT), *mice)
        before = sorted(target.uid for target in self.tracker.targets() if target.slot >= 0)
        feed.seconds(0.5, hit(RIGHT), *mice)
        feed.seconds(0.5)
        feed.seconds(2.0, reward())
        self.assertEqual(([feed.state(hole) for hole in holes], self.tracker.pending), ([HoleState.HITTING] * 4, 0))
        feed.seconds(2.0, settlement())
        feed.frames(12, *mice)
        self.assertEqual(sorted(target.uid for target in self.tracker.targets()), before)
        feed.tap(0)
        feed.frames(3, *mice)
        self.kill_after(0, *mice[1:])
        [mole] = [mole for mole in feed.settled if mole.slot == 0]
        self.assertEqual((mole.outcome, mole.reason, len(mole.clicks)), (MoleOutcome.KILLED, None, 2))

    def test_one_gone_well_before_the_reward_page_is_not_brought_back(self) -> None:
        """奖励页出来之前 1 s 以上就不见的，不是被它挡住的：不放回去。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(3, mouse(0))
        feed.seconds(1.4)
        feed.seconds(1.0, reward(BEAR_REWARD))
        feed.seconds(1.0)
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, HIDDEN)])  # 它的击杀特效可能被挡住了

    def test_one_gone_while_the_board_still_shows_is_not_brought_back(self) -> None:
        """棋盘还看得到时不见的，是它自己走了，哪怕奖励紧跟着出来（钥匙飞过时棋盘一直亮着）。"""
        feed = self.feed
        feed.frames(10, mouse(0), mouse(9))
        feed.tap(0)
        feed.frames(3, mouse(0), mouse(9))
        feed.seconds(0.5, mouse(9))  # 洞 1 的那只不见了，别的还看得到
        feed.seconds(1.0, key(), mouse(9))
        self.assertEqual((feed.state(0), self.tracker.pending), (HoleState.ENDED, 1))
        feed.seconds(2.5, mouse(9))
        self.assertEqual(self.outcomes(), [(0, MoleOutcome.UNCERTAIN, HIDDEN)])  # 它的击杀特效可能被挡住了

    def test_one_killed_just_before_the_reward_page_stays_killed(self) -> None:
        """有击杀特效的那只是真走了：奖励页出来也不放回去，它是什么时候不见的照旧。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(3, mouse(0))
        feed.seconds(0.3)
        feed.seconds(0.3, money(0))  # 它的击杀特效在奖励页出来之前就看到了
        dark = feed.t
        feed.seconds(1.0, reward(BEAR_REWARD))
        feed.seconds(1.0)
        [mole] = feed.settled
        self.assertEqual((mole.outcome, mole.effect_role, mole.reason),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, None))
        self.assertLess(mole.t_vanish, dark)

    def test_a_boss_knocked_down_as_the_screen_dims_went_when_it_fell(self) -> None:
        """被打倒的大怪是真走了：它的奖励页出来时不放回去，它是什么时候不见的照旧。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.frames(3, hit(RIGHT))  # 刚倒下
        feed.seconds(0.5)  # 屏幕就暗了：它和它的迹象都认不出
        dark = feed.t
        self.assertEqual(feed.state(RIGHT), HoleState.BEATEN)
        feed.seconds(1.0, reward())
        [lion] = feed.settled
        self.assertEqual((lion.outcome, lion.effect_role, lion.reason),
                         (MoleOutcome.KILLED, ClassRole.KILL_SELF, None))
        self.assertLess(lion.t_vanish, dark)

    # -- 奖励页下面超时的那只 -----------------------------------------------------------------

    def test_one_long_gone_under_a_page_does_not_take_the_next_ones_kill(self) -> None:
        """长的奖励页下面超时了的那只，洞里后来又出来一只并被我们打掉：击杀特效是后来那只的。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.tap(0)
        feed.frames(3, mouse(0))
        feed.seconds(11.0, reward())  # 老鼠的 10.6 s 在奖励页下面到了
        feed.seconds(1.5, settlement())
        feed.frames(10, mouse(0, DOG))  # 洞里是另一只
        feed.tap(0)
        feed.frames(3, mouse(0, DOG))
        self.kill_after(0)
        self.assertEqual([(m.class_name, m.outcome, m.effect_role, m.reason)
                          for m in sorted(feed.settled, key=lambda m: m.t_appear)],
                         [("老鼠", MoleOutcome.ESCAPED, None, None),
                          ("小狗", MoleOutcome.KILLED, ClassRole.KILL_SELF, None)])


    # -- 奖励页是谁的（结算牌子上的数记给谁） ---------------------------------------------------

    def knock_down(self, place: int = RIGHT) -> int:
        """点过的狮子被打倒（它的「狮子打掉」显示了半秒）：它的 uid。"""
        feed = self.feed
        feed.frames(10, boss(place))
        feed.tap(place)
        [lion] = self.tracker.targets()
        feed.frames(3, boss(place))
        feed.seconds(0.5, hit(place))
        return lion.uid

    def test_the_reward_page_of_a_boss_we_knocked_down_is_its_own(self) -> None:
        """从它的奖励出来到结算消失，屏幕上是这只大怪的奖励页：结算牌子上的数是它赢的。"""
        feed = self.feed
        lion = self.knock_down()
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (None, None))
        feed.seconds(1.0, reward())
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (lion, None))
        feed.seconds(0.4)  # 奖励和结算之间暗着的那一下
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (lion, None))
        feed.seconds(1.0, settlement())
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (lion, (0.27, 0.20, 0.73, 0.72)))
        feed.frame()  # 这一帧没认出结算：没有框，页还是它的
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (lion, None))
        feed.seconds(1.0)
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (None, None))

    def test_the_page_after_a_key_is_nobodys(self) -> None:
        """钥匙后面的结算是宝库的，不是哪只大怪的：它是这次随机奖励的。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.seconds(1.0, key())
        [bonus] = self.tracker.take_bonuses()
        self.assertIsNone(self.tracker.paying)
        feed.seconds(1.0, settlement())
        self.assertIsNone(self.tracker.paying)
        self.assertEqual(self.tracker.bonus_paying, bonus.uid)
        self.assertIsNotNone(self.tracker.settlement)

    def test_a_key_after_a_boss_reward_ends_its_page(self) -> None:
        feed = self.feed
        lion = self.knock_down()
        feed.seconds(1.0, reward())
        self.assertEqual(self.tracker.paying, lion)
        feed.seconds(0.5, key())
        [bonus] = self.tracker.take_bonuses()
        self.assertIsNone(self.tracker.paying)
        feed.seconds(1.0, settlement())  # 这是宝库的结算
        self.assertEqual((self.tracker.paying, self.tracker.bonus_paying), (None, bonus.uid))

    # -- 随机奖励（钥匙）：来了几次，宝库开奖是哪一次的 ---------------------------------------------

    def test_a_key_comes_once_through_its_vault(self) -> None:
        """钥匙在亮着的棋盘上飞（中间有半秒认不出），接着是宝库开奖（也认成钥匙），然后是写着开出多少的
        结算：一次随机奖励，认出第三帧时交出来；整个奖励页都是它的，结算一消失就不是了。"""
        feed = self.feed
        feed.frames(10, mouse(0))
        [mouse_up] = self.tracker.targets()
        feed.frames(2, key(), mouse(0))
        self.assertEqual(self.tracker.take_bonuses(), [])  # 两帧可能是误读
        feed.frame(key(), mouse(0))
        [bonus] = self.tracker.take_bonuses()
        self.assertNotEqual(bonus.uid, mouse_up.uid)  # 和动物的 uid 取自同一个计数
        self.assertEqual((bonus.class_id, bonus.session_id, bonus.frames, bonus.counted), (KEY, 1, 3, True))
        self.assertAlmostEqual(bonus.t_first, feed.t - 2 * feed.dt)
        self.assertEqual(self.tracker.bonus_paying, bonus.uid)
        feed.seconds(1.5, key(), mouse(0))
        feed.seconds(0.5, mouse(0))  # 飞着的钥匙认不出的那一会儿
        feed.seconds(3.0, key())  # 宝库开奖
        feed.seconds(0.3)
        feed.seconds(2.0, settlement())
        self.assertEqual(self.tracker.take_bonuses(), [])  # 还是那一次
        self.assertEqual((self.tracker.paying, self.tracker.bonus_paying), (None, bonus.uid))
        feed.seconds(1.0, mouse(0))
        self.assertIsNone(self.tracker.bonus_paying)

    def test_a_key_misread_as_a_boss_reward_is_still_one(self) -> None:
        """宝库开出的奖被读成「狮子奖励」好几秒，然后又认出钥匙：一直在同一个奖励页里，还是那一次。"""
        feed = self.feed
        feed.seconds(1.0, key())
        [bonus] = self.tracker.take_bonuses()
        feed.seconds(6.0, reward())
        feed.seconds(0.5, key())
        feed.seconds(1.5, settlement())
        self.assertEqual(self.tracker.take_bonuses(), [])
        self.assertEqual(self.tracker.bonus_paying, bonus.uid)

    def test_a_key_lost_for_a_while_is_still_the_same(self) -> None:
        """钥匙有两秒没认出来（棋盘露出来了，奖励页断了），然后宝库开奖：还是那一次，开奖是它的。"""
        feed = self.feed
        feed.seconds(1.0, key())
        [bonus] = self.tracker.take_bonuses()
        feed.seconds(2.0, mouse(0))
        self.assertIsNone(self.tracker.bonus_paying)  # 这时没有奖励页
        feed.seconds(2.0, key())
        feed.seconds(1.5, settlement())
        self.assertEqual(self.tracker.take_bonuses(), [])
        self.assertEqual(self.tracker.bonus_paying, bonus.uid)

    def test_a_key_again_later_is_another_bonus(self) -> None:
        feed = self.feed
        feed.seconds(1.0, key())
        feed.seconds(1.5, settlement())
        feed.seconds(6.0, mouse(0))
        feed.seconds(1.0, key())
        first, second = self.tracker.take_bonuses()
        self.assertNotEqual(first.uid, second.uid)
        self.assertEqual(self.tracker.bonus_paying, second.uid)

    def test_a_page_without_the_key_is_not_its_vault(self) -> None:
        """宝库开奖过去了，后来又出来的奖励页里没有钥匙（单独的结算、别人打倒的大怪的奖励）：不是它的。"""
        feed = self.feed
        feed.seconds(1.0, key())
        [bonus] = self.tracker.take_bonuses()
        feed.seconds(1.5, settlement())
        self.assertEqual(self.tracker.bonus_paying, bonus.uid)
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.0, settlement())
        self.assertIsNone(self.tracker.bonus_paying)
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.0, reward())
        self.assertIsNone(self.tracker.bonus_paying)

    def test_a_flicker_of_a_key_is_no_bonus(self) -> None:
        feed = self.feed
        feed.frames(10, mouse(0))
        feed.frames(2, key(), mouse(0))
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.0, settlement())
        self.assertEqual(self.tracker.take_bonuses(), [])
        self.assertIsNone(self.tracker.bonus_paying)

    def test_a_boss_reward_after_the_key_takes_the_page(self) -> None:
        """钥匙之后才出来的是我们打倒的狮子的奖励：这一页是狮子的，结算牌子上的数是它赢的。"""
        feed = self.feed
        lion = self.knock_down()
        feed.seconds(0.5, key())
        [bonus] = self.tracker.take_bonuses()
        self.assertEqual(self.tracker.bonus_paying, bonus.uid)
        feed.seconds(1.0, reward())
        feed.seconds(1.0, settlement())
        self.assertEqual((self.tracker.paying, self.tracker.bonus_paying), (lion, None))

    def test_a_key_outside_a_session_is_not_handed_over(self) -> None:
        feed = self.feed
        self.tracker.end_session(feed.t)
        feed.seconds(1.0, key())
        self.assertEqual(self.tracker.take_bonuses(), [])
        self.tracker.begin_session(2)
        feed.seconds(1.0, settlement())  # 同一个奖励页：它在场次开始之前就来了
        feed.seconds(1.0, mouse(0))
        self.assertEqual(self.tracker.take_bonuses(), [])

    def test_leaving_the_board_forgets_the_key(self) -> None:
        feed = self.feed
        feed.seconds(1.0, key())
        [first] = self.tracker.take_bonuses()
        self.tracker.leave(feed.t)
        self.assertIsNone(self.tracker.bonus_paying)
        feed.frames(3, key())  # 另一个棋盘上：又一次
        [second] = self.tracker.take_bonuses()
        self.assertNotEqual(first.uid, second.uid)

    def test_the_treasure_read_as_a_reward_is_not_for_a_boss_we_never_tapped(self) -> None:
        """狮子刚出来就飞来一把钥匙（宝库），开奖期间点不了，狮子一下都没点过。模型把宝库开出的奖读成了
        「狮子奖励」：那不是它的，结算牌子上的数是宝库的。奖励页过后它还在，是同一只，接着点，站满
        出场时长超时，只有一条记录。之后才点的几下也不会让它认领那个奖励。"""
        feed = self.feed
        feed.frames(10, boss(RIGHT))
        [lion] = self.tracker.targets()
        feed.seconds(1.0, key(), boss(RIGHT))  # 钥匙飞过时棋盘还亮着
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(1.0, reward())  # 宝库开出的奖，被读成「狮子奖励」
        self.assertIsNone(self.tracker.paying)
        feed.seconds(1.5, settlement())
        self.assertIsNone(self.tracker.paying)
        self.assertEqual(feed.settled, [])
        feed.seconds(0.5, boss(RIGHT))
        self.assertEqual([(t.slot, t.uid) for t in self.tracker.targets()], [(RIGHT, lion.uid)])
        for _ in range(3):
            feed.tap(RIGHT)
            feed.frames(3, boss(RIGHT))
        feed.seconds(47.0, boss(RIGHT))  # 从出现算起站满它的 51.4 s
        feed.seconds(3.5)
        [settled] = feed.settled
        self.assertEqual((settled.uid, settled.outcome, settled.reason, settled.effect_class, len(settled.clicks)),
                         (lion.uid, MoleOutcome.ESCAPED, None, None, 3))

    def test_a_settlement_on_its_own_later_is_nobodys(self) -> None:
        """大怪的奖励页过去之后，单独再出来的结算（比如「强敌来袭」的那种）不是它的。"""
        feed = self.feed
        self.knock_down()
        feed.seconds(1.0, reward())
        feed.seconds(1.0, settlement())
        feed.seconds(2.0)
        feed.seconds(1.0, settlement())
        self.assertIsNone(self.tracker.paying)
        self.assertIsNotNone(self.tracker.settlement)

    def test_a_key_flying_by_during_the_reward_does_not_take_the_page(self) -> None:
        """奖励还在屏幕上时飞过一把钥匙：奖励接着被看到，页还是这只大怪的。"""
        feed = self.feed
        lion = self.knock_down()
        feed.seconds(0.5, reward())
        feed.seconds(0.3, reward(), key())
        self.assertEqual(self.tracker.paying, lion)
        feed.seconds(0.5, reward())
        self.assertEqual(self.tracker.paying, lion)
        feed.seconds(1.0, settlement())
        self.assertEqual(self.tracker.paying, lion)

    def test_the_next_boss_reward_takes_the_page_over(self) -> None:
        """两只大怪前后脚被打倒：第二只的奖励一出来，页就是它的了。"""
        feed = self.feed
        feed.frames(10, boss(LEFT), boss(RIGHT))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        uids = {target.slot: target.uid for target in self.tracker.targets()}
        feed.frames(3, boss(LEFT), boss(RIGHT))
        feed.seconds(0.5, hit(LEFT), boss(RIGHT))
        feed.seconds(1.0, reward())
        self.assertEqual(self.tracker.paying, uids[LEFT])
        feed.seconds(1.0, settlement())
        self.assertEqual(self.tracker.paying, uids[LEFT])
        feed.seconds(0.4, boss(RIGHT))  # 棋盘回来了一下
        self.assertIsNone(self.tracker.paying)
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(1.0, reward())
        self.assertEqual(self.tracker.paying, uids[RIGHT])

    def test_a_reward_that_flickers_keeps_the_page(self) -> None:
        """奖励中间有大半秒没认出来，再认出来时是「同一个奖励又看到了」：页还是那只大怪的。"""
        feed = self.feed
        lion = self.knock_down()
        feed.seconds(1.0, reward())
        feed.seconds(0.7)
        self.assertEqual(self.tracker.paying, lion)
        feed.seconds(1.0, reward())
        self.assertEqual(self.tracker.paying, lion)
        feed.seconds(1.0, settlement())
        self.assertEqual(self.tracker.paying, lion)

    def test_leaving_the_board_ends_the_page(self) -> None:
        feed = self.feed
        self.knock_down()
        feed.seconds(1.0, reward())
        feed.frames(3, settlement())
        self.tracker.leave(feed.t)
        self.assertEqual((self.tracker.paying, self.tracker.settlement), (None, None))

    # -- 白熊的奖励在它站的地方演 --------------------------------------------------------------

    def bear_down(self, place: int = LEFT) -> None:
        """点过的白熊被打倒：它的「白熊打掉」在它所站的位置显示半秒，然后约 1 s 什么都认不出，
        奖励才出来（第 27 次里约 1.2 s）。"""
        feed = self.feed
        feed.frames(10, boss(place, BEAR))
        feed.tap(place)
        feed.frames(3, boss(place, BEAR))
        feed.seconds(0.5, hit(place, BEAR_HIT))
        feed.seconds(1.0)

    @staticmethod
    def bear_show(place: int, class_id: int = BEAR_REWARD):
        """白熊的奖励（别人打倒的是「白熊被抢」）：它在原地跳起来砸三下，框就在它站的地方。"""
        return detection(class_id, BOSS_BOXES[place], 0.8)

    @staticmethod
    def jumping_bear(place: int):
        """砸之前跳起来的白熊，被模型读成了白熊本身：框比它站着时稍高。"""
        x1, y1, x2, y2 = BOSS_BOXES[place]
        return detection(BEAR, (x1, y1 - 0.03, x2, y2 - 0.04), 0.9)

    def test_the_white_bear_jumping_in_its_reward_is_not_another_one(self) -> None:
        """第 27 次 #23610：白熊的奖励出来一帧之后，模型把跳起来的它读成了白熊本身，0.6 s 后又读成
        奖励。那不是新来的一只：不点它，奖励也不会再记给它一次。"""
        feed = self.feed
        self.bear_down(LEFT)
        feed.frame(self.bear_show(LEFT))
        tapped = 0
        for _ in range(18):  # 0.6 s
            feed.frame(self.jumping_bear(LEFT))
            if any(target.slot == LEFT for target in self.tracker.targets()):  # 引擎会去点
                feed.tap(LEFT)
                tapped += 1
        feed.seconds(3.0, self.bear_show(LEFT))
        feed.seconds(3.0, mouse(9))
        self.assertEqual(tapped, 0)
        self.assertEqual([(m.slot, m.class_name, m.outcome, m.effect_class, len(m.clicks))
                          for m in feed.settled if m.slot < 0],
                         [(LEFT, "白熊", MoleOutcome.KILLED, "白熊奖励", 1)])

    def test_the_white_bear_jumping_after_somebody_else_took_it_is_not_another_one(self) -> None:
        """别人打倒的白熊也在原地砸三下（「白熊被抢」），跳起来的它同样不是新来的一只，读得久一点
        （1 s）也一样。"""
        feed = self.feed
        self.bear_down(LEFT)
        feed.frame(self.bear_show(LEFT, BEAR_STOLEN))
        feed.seconds(1.0, self.jumping_bear(LEFT))
        self.assertEqual(self.tracker.targets(), [])
        feed.seconds(3.0, self.bear_show(LEFT, BEAR_STOLEN))
        feed.seconds(3.0, mouse(9))
        self.assertEqual([(m.slot, m.outcome, m.effect_role, m.effect_class) for m in feed.settled if m.slot < 0],
                         [(LEFT, MoleOutcome.KILLED, ClassRole.KILL_OTHER, "白熊被抢")])

    def test_a_reward_seen_again_is_not_for_another_of_its_kind_still_standing(self) -> None:
        """两只白熊都点过，左边那只被打倒、领了奖励。奖励中间有大半秒没认出来，再认出来时还是左边那只
        的：右边那只没倒，不能领。奖励页过后接着点右边那只。"""
        feed = self.feed
        feed.frames(10, boss(LEFT, BEAR), boss(RIGHT, BEAR))
        feed.tap(LEFT)
        feed.tap(RIGHT)
        feed.frames(3, boss(LEFT, BEAR), boss(RIGHT, BEAR))
        feed.seconds(0.5, hit(LEFT, BEAR_HIT), boss(RIGHT, BEAR))
        feed.seconds(0.5, self.bear_show(LEFT), boss(RIGHT, BEAR))
        feed.seconds(0.8, boss(RIGHT, BEAR))  # 这一会儿没认出奖励
        feed.seconds(2.0, self.bear_show(LEFT), boss(RIGHT, BEAR))
        feed.seconds(0.5, boss(RIGHT, BEAR))
        self.assertEqual([(m.slot, m.outcome, m.effect_class) for m in feed.settled],
                         [(LEFT, MoleOutcome.KILLED, "白熊奖励")])
        self.assertEqual([target.slot for target in self.tracker.targets()], [RIGHT])

    def test_a_white_bear_in_the_same_place_after_its_reward_is_a_new_one(self) -> None:
        """奖励最后被看到 2 s 以后，同一个位置上出来的白熊是新的一只：照常认、照常点。"""
        feed = self.feed
        self.bear_down(LEFT)
        feed.seconds(3.0, self.bear_show(LEFT))
        feed.seconds(2.2, mouse(9))
        feed.frames(10, boss(LEFT, BEAR), mouse(9))
        self.assertEqual([target.slot for target in self.tracker.targets() if target.slot < 0], [LEFT])

    def test_another_kind_in_the_same_place_right_after_the_reward_is_a_new_one(self) -> None:
        """白熊的奖励动画一结束，那个位置上就可能出来下一只别的大怪（最早在奖励首次出现后 5.0 s）：
        它照常认、照常点。"""
        feed = self.feed
        self.bear_down(LEFT)
        feed.seconds(3.0, self.bear_show(LEFT))
        feed.seconds(0.4, mouse(9))
        feed.frames(10, boss(LEFT, LION), mouse(9))
        self.assertEqual([target.slot for target in self.tracker.targets() if target.slot < 0], [LEFT])


class PlaqueCase(_Lifetimes):
    """还认识「白熊龙龟结算」的模型：白熊、龙龟的奖励过去约 0.7 s 之后，左下角头像旁边冒出一块写着它赢了多少
    的小牌子，停 1 s 左右。它不挡棋盘；它是等着它的那只白熊或龙龟的（plaque_paying）。"""

    names = PLAQUE_NAMES
    HITS = {BEAR: BEAR_HIT, TURTLE: TURTLE_HIT}

    def down(self, place: int, kind: int = BEAR) -> int:
        """点过的白熊（或龙龟）被打倒：它的「X打掉」在它所站的位置显示半秒，然后约 1 s 什么都认不出。
        它的 uid。"""
        feed = self.feed
        feed.frames(10, boss(place, kind))
        feed.tap(place)
        [target] = [target for target in self.tracker.targets() if target.slot == place]
        feed.frames(3, boss(place, kind))
        feed.seconds(0.5, hit(place, self.HITS[kind]))
        feed.seconds(1.0)
        return target.uid

    @staticmethod
    def shown(place: int, kind: int = BEAR):
        """它的奖励：白熊的在它站的地方跳起来砸三下，龙龟的在画面中间。"""
        if kind == BEAR:
            return detection(BEAR_REWARD, BOSS_BOXES[place], 0.8)
        return reward(TURTLE_REWARD)

    def test_the_plaque_after_a_white_bear_or_a_turtle_is_its_own(self) -> None:
        """奖励过去之后冒出来的牌子是它的，牌子没了就不是谁的了。牌子在的时候棋盘照常亮着，照常点。"""
        for kind in (BEAR, TURTLE):
            with self.subTest(kind=PLAQUE_NAMES[kind]):
                self.setUp()
                feed = self.feed
                self.assertTrue(self.tracker.reads_plaques)
                uid = self.down(LEFT, kind)
                feed.seconds(4.0, self.shown(LEFT, kind))  # 龙龟开水晶的那一页可以有好几秒
                self.assertEqual((self.tracker.plaque_paying, self.tracker.plaque), (None, None))
                feed.seconds(0.7, mouse(9))
                self.assertEqual([settled.uid for settled in feed.settled], [uid])
                feed.seconds(0.5, plaque(), mouse(9))
                self.assertEqual((self.tracker.plaque_paying, self.tracker.plaque), (uid, PLAQUE_BOX))
                self.assertIsNone(self.tracker.paying)  # 奖励页早就过去了
                self.assertFalse(self.tracker.reward_showing)
                self.assertEqual([target.slot for target in self.tracker.targets()], [9])
                feed.tap(9)
                feed.frame(mouse(9))  # 这一帧没认出牌子：没有框，还是它的
                self.assertEqual((self.tracker.plaque_paying, self.tracker.plaque), (uid, None))
                feed.seconds(0.5, plaque(), mouse(9))
                self.assertEqual(self.tracker.plaque_paying, uid)
                feed.seconds(0.6, mouse(9))
                self.assertEqual((self.tracker.plaque_paying, self.tracker.plaque), (None, None))
                feed.seconds(1.0, plaque(), mouse(9))  # 又一块：没有谁等着它
                self.assertEqual((self.tracker.plaque_paying, self.tracker.plaque), (None, PLAQUE_BOX))

    def test_each_plaque_goes_to_the_bear_it_came_after(self) -> None:
        """左边那只的牌子还在时，右边那只被打倒了（牌子不挡棋盘）：牌子还是左边那只的。右边那只的奖励过去
        之后冒出来的下一块才是它的。"""
        feed = self.feed
        first = self.down(LEFT)
        feed.seconds(2.0, self.shown(LEFT))
        feed.seconds(0.7)
        feed.seconds(0.3, plaque())
        self.assertEqual(self.tracker.plaque_paying, first)
        feed.frames(10, plaque(), boss(RIGHT, BEAR))
        feed.tap(RIGHT)
        [second] = [target.uid for target in self.tracker.targets() if target.slot == RIGHT]
        feed.frames(3, plaque(), boss(RIGHT, BEAR))
        feed.seconds(0.4, plaque(), hit(RIGHT, BEAR_HIT))
        self.assertEqual(self.tracker.plaque_paying, first)
        feed.seconds(1.5, self.shown(RIGHT))
        self.assertEqual([settled.uid for settled in feed.settled], [first, second])
        feed.seconds(0.8)
        self.assertIsNone(self.tracker.plaque_paying)
        feed.seconds(1.0, plaque())
        self.assertEqual(self.tracker.plaque_paying, second)

    def test_a_plaque_there_before_the_reward_is_not_its(self) -> None:
        """白熊的奖励出来时已经在的牌子（不知道是谁的）不是它的：它的在奖励过去之后才冒出来。"""
        feed = self.feed
        uid = self.down(LEFT)
        feed.seconds(0.5, plaque())
        feed.seconds(1.0, plaque(), self.shown(LEFT))
        self.assertIsNone(self.tracker.plaque_paying)
        feed.seconds(1.0, self.shown(LEFT))
        feed.seconds(0.7)
        feed.seconds(0.5, plaque())
        self.assertEqual(self.tracker.plaque_paying, uid)

    def test_a_plaque_too_long_after_the_reward_is_nobodys(self) -> None:
        feed = self.feed
        self.down(LEFT)
        feed.seconds(2.0, self.shown(LEFT))
        feed.seconds(3.2)
        feed.seconds(0.5, plaque())
        self.assertEqual((self.tracker.plaque_paying, self.tracker.plaque), (None, PLAQUE_BOX))

    def test_no_plaque_is_waited_for_after_a_stolen_bear_or_a_lion(self) -> None:
        """被抢的白熊不是我们赢的；狮子赢了多少在它的结算页上：之后冒出来的牌子都不是它们的。"""
        feed = self.feed
        self.down(LEFT)
        feed.seconds(2.0, detection(BEAR_STOLEN, BOSS_BOXES[LEFT], 0.8))
        feed.seconds(0.7)
        feed.seconds(0.5, plaque())
        self.assertIsNone(self.tracker.plaque_paying)
        feed.seconds(1.0)
        feed.frames(10, boss(RIGHT))
        feed.tap(RIGHT)
        feed.frames(3, boss(RIGHT))
        feed.seconds(0.5, hit(RIGHT))
        feed.seconds(1.0, reward())
        feed.seconds(1.5, settlement())
        feed.seconds(0.7)
        feed.seconds(0.5, plaque())
        self.assertEqual([(settled.class_name, settled.effect_role) for settled in feed.settled],
                         [("白熊", ClassRole.KILL_OTHER), ("狮子", ClassRole.KILL_SELF)])
        self.assertIsNone(self.tracker.plaque_paying)

    def test_a_model_without_the_plaque_reads_none(self) -> None:
        """不认识「白熊龙龟结算」的模型：白熊、龙龟按默认倍数记，没有牌子可读。"""
        tracker = Tracker(self.config, DEFAULT_HOLES, SETTLED_NAMES)
        self.assertFalse(tracker.reads_plaques)
        tracker.update(t=1.0, width=WIDTH, height=HEIGHT, detections=[plaque()])
        self.assertEqual((tracker.plaque, tracker.plaque_paying), (None, None))

    def test_leaving_the_board_forgets_the_plaques(self) -> None:
        feed = self.feed
        self.down(LEFT)
        feed.seconds(2.0, self.shown(LEFT))
        self.tracker.leave(feed.t)
        feed.seconds(0.7)
        feed.seconds(0.5, plaque())
        self.assertIsNone(self.tracker.plaque_paying)


class DragonHeadCase(_Lifetimes):
    """还认识「龙头」的模型。「龙」的横幅之后动物退场、龙进场，它身上要打的地方是「龙头」：有自己的槽位
    （DRAGON_SLOT），出来 3 秒后才点；没有自己的「打掉」「奖励」，我们打掉它，屏幕上直接弹出「奖励结算」。"""

    names = DRAGON_NAMES

    def arrive(self, seconds: float = 4.0) -> int:
        """横幅过去 9 秒后龙头出来，被看到 seconds 秒：它的 uid。"""
        feed = self.feed
        feed.seconds(0.5, dragon())
        feed.seconds(9.0)
        feed.seconds(seconds, head())
        [target] = self.tracker.targets()
        return target.uid

    def kills(self) -> list[tuple]:
        return [(mole.slot, mole.class_name, mole.outcome, mole.reason, mole.effect_role, mole.effect_class)
                for mole in self.feed.settled]

    # -- 出来 ------------------------------------------------------------------------------

    def test_the_head_has_its_own_slot_and_waits_three_seconds(self) -> None:
        feed = self.feed
        self.assertEqual((self.tracker.dragon_up(), feed.state(DRAGON_SLOT)), (False, HoleState.EMPTY))
        feed.seconds(0.5, dragon())
        feed.seconds(9.0)
        feed.frame(head())
        first = feed.t
        feed.frames(9, head())
        [target] = self.tracker.targets()
        self.assertEqual((target.slot, target.t_appear, target.t_ready), (DRAGON_SLOT, first, first + 3.0))
        self.assertEqual((self.tracker.dragon_up(), self.tracker.boss_up()), (True, False))  # 它有自己的倍率
        views = self.tracker.view(feed.t)
        [view] = [view for view in views if view.slot == DRAGON_SLOT]
        self.assertEqual((view.holes, view.state, self.names[view.class_id]), ((), HoleState.CONFIRMED, "龙头"))
        self.assertEqual(views[-1].slot, DRAGON_SLOT)  # 排在洞和大怪位置后面
        # 它不占哪个洞、哪个大怪位置
        self.assertEqual([view.state for view in views if view.slot != DRAGON_SLOT], [HoleState.EMPTY] * 13)

    def test_a_model_without_the_head_has_no_slot_for_it(self) -> None:
        tracker = Tracker(self.config, DEFAULT_HOLES, PLAQUE_NAMES)
        tracker.begin_session(1)
        self.assertEqual(([view.slot for view in tracker.view(0.0) if view.slot == DRAGON_SLOT], len(tracker.view(0.0))),
                         ([], 13))
        self.assertFalse(tracker.dragon_up())

    def test_a_head_that_is_not_to_be_tapped_is_not_tracked(self) -> None:
        """「龙头」的作用设成了不参与：不跟踪，也不点。"""
        self.tracker.configure(dataclasses.replace(
            self.config, class_roles={**self.config.class_roles, "龙头": ClassRole.IGNORE}))
        feed = self.feed
        feed.seconds(0.5, dragon())
        feed.seconds(2.0, head())
        self.assertEqual((feed.state(DRAGON_SLOT), self.tracker.targets(), self.tracker.dragon_up()),
                         (HoleState.EMPTY, [], False))

    def test_without_the_banner_a_head_counts_only_on_an_empty_board(self) -> None:
        """没看到横幅：场上还有动物时认出的「龙头」是误读，不跟踪；场上没有别的动物（连上设备时龙已经在场）
        才算。"""
        feed = self.feed
        feed.seconds(1.0, mouse(0))
        feed.seconds(1.0, mouse(0), head())
        self.assertEqual((feed.state(DRAGON_SLOT), self.tracker.dragon_up()), (HoleState.EMPTY, False))
        self.assertEqual([target.slot for target in self.tracker.targets()], [0])
        feed.seconds(0.5)  # 老鼠走了
        feed.seconds(1.0, head())
        self.assertEqual((feed.state(DRAGON_SLOT), self.tracker.dragon_up()), (HoleState.CONFIRMED, True))
        feed.seconds(1.0, head(), mouse(5))  # 已经在跟着的那只：旁边再出来动物也还是它
        self.assertEqual(sorted(target.slot for target in self.tracker.targets()), [DRAGON_SLOT, 5])

    def test_after_the_banner_a_head_counts_with_animals_still_out(self) -> None:
        feed = self.feed
        feed.seconds(0.5, mouse(0), dragon())
        feed.seconds(1.0, mouse(0), head())
        self.assertEqual(feed.state(DRAGON_SLOT), HoleState.CONFIRMED)

    def test_a_banner_long_ago_does_not_make_a_head_count(self) -> None:
        feed = self.feed
        feed.seconds(0.5, mouse(0), dragon())
        feed.seconds(121.0, mouse(0))
        feed.seconds(1.0, mouse(0), head())
        self.assertEqual(feed.state(DRAGON_SLOT), HoleState.EMPTY)

    def test_the_countdown_of_the_banner_is_not_the_heads(self) -> None:
        """横幅的倒计时（这里 20 s）是给龙腾地方的：倒计时里出来的龙头不跟着到点离场。"""
        self.tracker.configure(dataclasses.replace(self.config, dragon_stay_ms=20000))
        feed = self.feed
        self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.seconds(16.0, head())  # 横幅之后约 30 s 不见了：倒计时早过了，它自己的出场时长（50 s）还没到
        feed.seconds(4.0)
        self.assertEqual(self.kills(), [(DRAGON_SLOT, "龙头", MoleOutcome.UNCERTAIN, VANISHED_EARLY, None, None)])

    # -- 打掉 ------------------------------------------------------------------------------

    def test_the_settlement_after_a_tapped_head_is_our_kill(self) -> None:
        feed = self.feed
        uid = self.arrive()
        taps = []
        for _ in range(5):
            taps.append(feed.tap(DRAGON_SLOT))
            feed.frames(10, head())
        self.assertEqual(feed.state(DRAGON_SLOT), HoleState.HITTING)
        feed.frames(2)  # 最后一下之后它不见了，紧接着是结算
        self.assertIsNone(self.tracker.paying)
        feed.frame(settlement())
        self.assertEqual(self.tracker.paying, uid)  # 这一页是它的：结算牌子上的数记到它头上
        self.assertEqual(self.kills(), [(DRAGON_SLOT, "龙头", MoleOutcome.KILLED, None, ClassRole.KILL_SELF, "奖励结算")])
        [mole] = feed.settled
        self.assertEqual((mole.uid, mole.clicks, mole.session_id), (uid, tuple(taps), 1))
        feed.seconds(2.0, settlement())
        self.assertEqual((self.tracker.paying, self.tracker.targets(), self.tracker.dragon_up()), (uid, [], False))
        self.assertIsNotNone(self.tracker.settlement)
        feed.seconds(0.5)
        self.assertEqual((self.tracker.paying, self.tracker.reward_showing, len(feed.settled)), (None, False, 1))

    def test_a_misread_key_does_not_take_the_page_from_the_head(self) -> None:
        """龙头的结算页上有一帧被读出了钥匙：结算还在，这一页就还是龙头的。"""
        feed = self.feed
        uid = self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.frames(5, settlement())
        feed.frame(settlement(), key())
        self.assertEqual(self.tracker.paying, uid)
        feed.frames(5, settlement())
        self.assertEqual((self.tracker.paying, self.tracker.bonus_paying), (uid, None))

    def test_a_settlement_shortly_after_the_head_went_is_still_its_kill(self) -> None:
        """龙头不见了（倒下的样子模型认不出），2 s 后才认出结算：还是它的。等结果至少等 3 s，哪怕别的大怪
        等奖励的时间（reward_wait_ms）设得更短。"""
        self.tracker.configure(dataclasses.replace(self.config, reward_wait_ms=1000))
        feed = self.feed
        uid = self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.seconds(2.0)
        self.assertEqual(feed.settled, [])
        feed.frame(settlement())
        self.assertEqual((self.tracker.paying, self.kills()),
                         (uid, [(DRAGON_SLOT, "龙头", MoleOutcome.KILLED, None, ClassRole.KILL_SELF, "奖励结算")]))

    def test_a_settlement_long_after_the_head_went_is_nobodys(self) -> None:
        feed = self.feed
        self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.seconds(2.9)
        self.assertEqual(feed.settled, [])  # 结算可能还会来
        feed.seconds(0.3)
        self.assertEqual(self.kills(), [(DRAGON_SLOT, "龙头", MoleOutcome.UNCERTAIN, VANISHED_EARLY, None, None)])
        feed.seconds(1.0, settlement())
        self.assertEqual((self.tracker.paying, len(feed.settled)), (None, 1))

    def test_a_settlement_is_not_the_kill_of_a_head_we_never_tapped(self) -> None:
        """没点过的龙头：打掉它的不是我们，那是单独出来的结算。它还在的话接着是它。"""
        feed = self.feed
        uid = self.arrive()
        feed.seconds(2.0, settlement())
        self.assertIsNone(self.tracker.paying)
        feed.seconds(0.5, head())
        self.assertEqual(([target.uid for target in self.tracker.targets()], feed.settled), ([uid], []))

    def test_a_head_gone_without_a_settlement_is_judged_by_its_stay(self) -> None:
        """没等到结算就不见了：出场时长（默认 102.2 s）没到的不计入，到了的算超时。49.5 s 时不见的以前（默认 50 s）
        算超时，现在不计入。"""
        for stay, outcome in ((20.0, (MoleOutcome.UNCERTAIN, VANISHED_EARLY)),
                              (49.5, (MoleOutcome.UNCERTAIN, VANISHED_EARLY)), (101.7, (MoleOutcome.ESCAPED, None))):
            with self.subTest(stay=stay):
                self.setUp()
                feed = self.feed
                self.arrive()
                feed.tap(DRAGON_SLOT)
                feed.seconds(stay - 4.0, head())
                feed.seconds(3.5)
                self.assertEqual(self.kills(), [(DRAGON_SLOT, "龙头", *outcome, None, None)])

    def test_the_settlement_of_a_treasure_is_not_the_heads(self) -> None:
        """打龙头的一下带来了钥匙：钥匙飞过、宝库开奖、结算，这个结算是宝库的。之后龙头还在，接着点、接着数。"""
        feed = self.feed
        uid = self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(5, head())
        feed.seconds(1.0, key(), head())  # 钥匙飞过时龙还看得到
        feed.seconds(2.0, key())  # 宝库开奖的那一页
        feed.seconds(2.0, settlement())
        self.assertIsNone(self.tracker.paying)
        self.assertIsNotNone(self.tracker.bonus_paying)
        feed.seconds(0.5, head())
        [target] = self.tracker.targets()
        self.assertEqual((target.uid, target.clicks, feed.settled), (uid, 1, []))

    def test_a_key_seen_only_briefly_still_makes_it_the_treasures_settlement(self) -> None:
        """钥匙只被认出了一小会儿，紧接着就是结算：这一页里认出过钥匙，结算就是宝库的，不是龙头的。"""
        feed = self.feed
        uid = self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(5, head())
        feed.seconds(0.3, key())
        feed.seconds(2.0, settlement())
        self.assertIsNone(self.tracker.paying)
        feed.seconds(0.5, head())
        self.assertEqual(([target.uid for target in self.tracker.targets()], feed.settled), ([uid], []))

    def test_the_evidence_of_other_bosses_is_not_the_heads(self) -> None:
        """龙头身上被读出的「狮子打掉」、接着的「狮子奖励」和它后面的结算都不是龙头的：它不算正在倒下，那一页
        也不是从结算开始的。"""
        feed = self.feed
        uid = self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(5, head())
        feed.seconds(0.5, head(), detection(LION_HIT, DRAGON_HEAD_BOX, 0.8))
        self.assertFalse(self.tracker.reward_due)
        self.assertEqual([target.uid for target in self.tracker.targets()], [uid])
        feed.seconds(1.0, reward())
        feed.seconds(2.0, settlement())
        self.assertIsNone(self.tracker.paying)
        feed.seconds(0.5, head())
        self.assertEqual(([target.uid for target in self.tracker.targets()], feed.settled), ([uid], []))

    def test_after_a_long_cover_it_is_still_the_same_head(self) -> None:
        """奖励页挡了一阵，再看到时它的出场时长（默认 50 s）已经过了：还是它（一次只有一条龙），接着点、接着数。"""
        feed = self.feed
        uid = self.arrive()
        first = feed.tap(DRAGON_SLOT)
        feed.seconds(43.0, head())
        feed.seconds(1.0, key(), head())
        feed.seconds(4.0, key())
        feed.seconds(3.0, settlement())
        feed.frame(head())  # 第一次看到它之后 55 s 多
        self.assertEqual((self.tracker.pending, feed.state(DRAGON_SLOT), self.tracker.dragon_up()),
                         (0, HoleState.HITTING, True))  # 一帧都没离开它的槽位
        feed.seconds(0.5, head())
        [target] = self.tracker.targets()
        self.assertEqual((target.uid, target.clicks), (uid, 1))
        second = feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.frame(settlement())
        [mole] = feed.settled
        self.assertEqual((mole.uid, mole.outcome, mole.effect_role, mole.clicks),
                         (uid, MoleOutcome.KILLED, ClassRole.KILL_SELF, (first, second)))

    def test_a_head_back_after_its_stay_is_over_is_still_the_same(self) -> None:
        """出场时长（默认 50 s）过了以后漏检了一秒：回来的还是它，不是新的一只（龙在场可能比设的久）。"""
        feed = self.feed
        uid = self.arrive()
        first = feed.tap(DRAGON_SLOT)
        feed.seconds(48.0, head())
        feed.seconds(1.0)
        self.assertEqual((feed.state(DRAGON_SLOT), feed.settled), (HoleState.ENDED, []))
        feed.frames(3, head())
        [target] = self.tracker.targets()
        self.assertEqual((target.uid, target.clicks, self.tracker.pending), (uid, 1, 0))
        second = feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.frame(settlement())
        [mole] = feed.settled
        self.assertEqual((mole.uid, mole.outcome, mole.clicks), (uid, MoleOutcome.KILLED, (first, second)))

    def test_the_head_behind_its_own_settlement_is_not_another_one(self) -> None:
        """结算牌子后面龙还在：我们打掉的那只的结算页还在时（和刚过去的 2 s 里）认出的龙头不是新的一只。
        下一次横幅之后出来的才是。"""
        feed = self.feed
        self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.seconds(2.0, settlement(), head())
        feed.seconds(1.5, head())
        self.assertEqual((len(feed.settled), feed.state(DRAGON_SLOT), self.tracker.dragon_up()),
                         (1, HoleState.EMPTY, False))
        feed.seconds(1.0)
        feed.seconds(0.5, dragon())
        feed.seconds(9.0)
        feed.seconds(0.5, head())
        self.assertEqual((len(feed.settled), feed.state(DRAGON_SLOT), self.tracker.dragon_up()),
                         (1, HoleState.CONFIRMED, True))

    def test_the_head_has_its_own_tap_limit(self) -> None:
        """龙头最多点 max_clicks_per_dragon 下（大怪的上限不管它）；点满之后才等到结算的不计入，但仍是我们打掉的。"""
        self.tracker.configure(dataclasses.replace(self.config, max_clicks_per_dragon=3, max_clicks_per_boss=1))
        feed = self.feed
        self.arrive()
        for _ in range(3):
            feed.tap(DRAGON_SLOT)
            feed.frames(3, head())
        self.assertEqual((self.tracker.targets(), self.tracker.dragon_up()), ([], False))
        feed.frame(settlement())
        self.assertEqual(self.kills(),
                         [(DRAGON_SLOT, "龙头", MoleOutcome.UNCERTAIN, MAX_CLICKS, ClassRole.KILL_SELF, "奖励结算")])

    # -- 场次 ------------------------------------------------------------------------------

    def test_a_stop_between_the_last_tap_and_the_settlement_keeps_the_kill(self) -> None:
        """停止点击时我们点过的龙头先等结果：紧跟着出来的结算仍然是它的，记回这一场。"""
        feed = self.feed
        self.arrive()
        tap = feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.frames(2)
        feed.seconds(1.0, settlement())
        [mole] = feed.settled
        self.assertEqual((mole.session_id, mole.outcome, mole.effect_role, mole.clicks),
                         (1, MoleOutcome.KILLED, ClassRole.KILL_SELF, (tap,)))

    def test_a_head_still_there_after_the_stop_is_stopped(self) -> None:
        feed = self.feed
        self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        self.assertEqual(self.tracker.end_session(feed.t), [])
        feed.frames(3, head())
        self.assertEqual([(mole.session_id, mole.outcome, mole.reason) for mole in feed.settled],
                         [(1, MoleOutcome.UNCERTAIN, STOPPED)])
        self.assertEqual(self.tracker.targets(), [])
        # 没点过的龙头和别的动物一样，停止时当场记
        self.setUp()
        self.arrive(1.0)
        self.assertEqual([(mole.outcome, mole.reason) for mole in self.tracker.end_session(self.feed.t)],
                         [(MoleOutcome.UNCERTAIN, STOPPED)])

    def test_a_head_already_there_when_tapping_starts(self) -> None:
        """开始点击时龙头已经在场（没看到横幅，场上没有别的动物）：照常点。它连上设备时就在，之前（上一次连接里）
        点没点过它不知道：打掉了是我们的，但不计入。"""
        tracker = Tracker(self.config, DEFAULT_HOLES, self.names)
        feed = Feed(tracker)
        feed.seconds(2.0, head())
        tracker.begin_session(7)
        feed.frames(3, head())
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.frame(settlement())
        self.assertEqual([(mole.session_id, mole.outcome, mole.reason, mole.effect_role) for mole in feed.settled],
                         [(7, MoleOutcome.UNCERTAIN, STARTED_MIDWAY, ClassRole.KILL_SELF)])

    def test_a_head_out_before_tapping_starts_and_killed_is_counted(self) -> None:
        """连上以后龙头才出来，出来 1.2 s 后开始点击（12-13 第 45 场那只）：照常从它出来算先等 3 秒；被我们打掉的
        照常计入。"""
        tracker = Tracker(self.config, DEFAULT_HOLES, self.names)
        feed = Feed(tracker)
        feed.seconds(15.0)  # 连上设备，棋盘空着
        feed.frame(head())
        first = feed.t
        feed.seconds(1.2, head())
        tracker.begin_session(7)
        [target] = tracker.targets()
        self.assertEqual(target.t_ready, first + 3.0)
        feed.seconds(2.0, head())
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.frame(settlement())
        self.assertEqual([(mole.session_id, mole.outcome, mole.reason, mole.effect_role, len(mole.clicks))
                          for mole in feed.settled], [(7, MoleOutcome.KILLED, None, ClassRole.KILL_SELF, 1)])

    def test_leaving_the_board_forgets_the_head(self) -> None:
        feed = self.feed
        self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.settled += self.tracker.leave(feed.t)
        self.assertEqual(self.kills(), [(DRAGON_SLOT, "龙头", MoleOutcome.UNCERTAIN, LEFT_BOARD, None, None)])
        feed.seconds(1.0, settlement())
        self.assertEqual((self.tracker.paying, len(feed.settled)), (None, 1))

    def test_leaving_the_board_forgets_the_head_just_killed(self) -> None:
        """刚打掉一只就换了房间：下一个房间里的龙头照常跟踪，不当成刚打掉那只退场的样子。"""
        feed = self.feed
        self.arrive()
        feed.tap(DRAGON_SLOT)
        feed.frames(3, head())
        feed.seconds(1.0, settlement())
        self.tracker.leave(feed.t)
        feed.seconds(0.5, head())
        self.assertEqual(feed.state(DRAGON_SLOT), HoleState.CONFIRMED)


class FlowCase(unittest.TestCase):
    """切换房间的流程离开棋盘（leave）；在屏幕上做别的事的流程遮住
    它一会儿（hold, release）。默认存活时长。"""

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
        feed.seconds(0.3, mouse(0), mouse(2))  # 3 已消失
        feed.frames(3, mouse(0), mouse(2), money(3))  # 并且被打掉了：它的结果稍后片刻到期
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
        feed.frame(mouse(5), gap=1.0)  # 期间流程切换了房间，跟踪器什么都没看到
        feed.frames(9, mouse(5))
        feed.tap(5)
        feed.frames(3, mouse(5))
        feed.seconds(0.4)
        feed.seconds(0.3, money(5))
        feed.seconds(1.0)
        self.kill(6)  # 在新棋盘上被看到正在出现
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
        feed.seconds(1.5)  # 棋盘上的一个窗口：什么都看不到
        self.tracker.release(feed.t)
        self.assertEqual(self.tracker.pending, 0)  # 不被视为消失
        feed.seconds(2.0, mouse(0))  # 期间其他的消失了
        self.assertEqual([target.uid for target in self.tracker.targets() if target.slot == 0], [before])
        feed.seconds(2.0, mouse(0))
        # 被遮住时消失，远早于它们的时间：也许被某人打掉了，没被看到。不是场景切换
        self.assertEqual(self.outcomes(), [(h, MoleOutcome.UNCERTAIN, HIDDEN) for h in holes[1:]])


class SchedulerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.config = WhackConfig(tap_interval_ms=100, hole_interval_ms=300)
        self.scheduler = Scheduler()

    def targets(self, *slots: int) -> list[Target]:
        return [Target(slot=s, uid=100 + s, box=(0, 0, 1, 1), clicks=0, t_confirm=float(s), t_appear=float(s),
                       t_ready=float(s))
                for s in slots]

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
        self.assertIsNone(self.scheduler.pick(self.targets(0, 1), 0.05, self.config))  # 任意两次点击
        self.assertEqual(self.scheduler.pick(self.targets(0, 1), 0.1, self.config).slot, 1)
        self.assertIsNone(self.scheduler.pick(self.targets(0), 0.2, self.config))  # 同一个洞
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
            for _ in range(20 + index * 3):  # 有些洞比其他的更忙
                anchors.append((hole.x + rng.gauss(0, 0.004), hole.y + rng.gauss(0, 0.008)))
        anchors += [(rng.random(), rng.random()) for _ in range(5)]  # 游离的检测结果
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

    def test_the_waits_keep_the_defaults_of_bosses_they_do_not_name(self) -> None:
        """大怪出来后先等：默认狮子 1.5 秒、牛魔王和腾蛇 2 秒，另三类不等；不像话的值用默认的。"""
        self.assertEqual([WhackConfig().wait_ms(name) for name in ("狮子", "牛魔王", "腾蛇", "白熊", "老鼠", None)],
                         [1500, 2000, 2000, 0, 0, 0])
        config = config_from_json({"class_wait_ms": {"狮子": 1750, "腾蛇": -1, "牛魔王": "很久", "白熊": 30001,
                                                     "龙龟": 500, "新怪": 300}})
        self.assertEqual(config.class_wait_ms, {**DEFAULT_BOSS_WAITS_MS, "狮子": 1750, "龙龟": 500, "新怪": 300})
        self.assertEqual(config_from_json(config.to_json()), config)
        self.assertEqual(config_from_json({"class_wait_ms": "x"}).class_wait_ms, DEFAULT_BOSS_WAITS_MS)
        # 12-12 以前所有大怪一个值的等待（boss_wait_ms）：不再用，按类的默认值等；设过（不是 0）的在日志里提醒一句
        with mock.patch.object(config_module.logger, "warning") as warning:
            self.assertEqual(config_from_json({"boss_wait_ms": 1750}).class_wait_ms, DEFAULT_BOSS_WAITS_MS)
            config_from_json({"boss_wait_ms": 0})
        warning.assert_called_once_with(mock.ANY, 1750)

    def test_the_settlement_pauses_the_taps_like_a_reward(self) -> None:
        self.assertIs(WhackConfig().role("奖励结算"), ClassRole.BONUS)
        saved = config_from_json({"class_roles": {"钥匙奖励": "bonus"}})  # 在有这个类别之前保存的作用
        self.assertIs(saved.role("奖励结算"), ClassRole.BONUS)

    def test_the_payout_of_bosses_without_a_settlement(self) -> None:
        """白熊、龙龟按多少倍记：默认 85，可以改，0 是不记；不像话的值保持原样。"""
        self.assertEqual(WhackConfig().plain_payout, 85.0)
        self.assertEqual(config_from_json({"plain_payout": 60}).plain_payout, 60.0)
        self.assertEqual(config_from_json({"plain_payout": 0}).plain_payout, 0.0)
        self.assertEqual(config_from_json({"plain_payout": -5}).plain_payout, 85.0)
        self.assertEqual(config_from_json({"plain_payout": "很多"}).plain_payout, 85.0)
        self.assertEqual(config_from_json(WhackConfig(plain_payout=120.5).to_json()).plain_payout, 120.5)

    def test_the_dragon_countdown(self) -> None:
        self.assertEqual(config_from_json({"dragon_stay_ms": 3000}).dragon_stay_ms, 3000)
        self.assertEqual(config_from_json({"dragon_stay_ms": 10}).dragon_stay_ms, WhackConfig().dragon_stay_ms)
        self.assertEqual(WhackConfig().role("龙"), ClassRole.SKIP)  # 横幅打不到

    def test_boss_places_of_the_holes(self) -> None:
        saved = DEFAULT_HOLES.to_json()
        self.assertEqual(holes_from_json(saved), DEFAULT_HOLES)
        older = {key: value for key, value in saved.items() if key != "boss_regions"}
        self.assertEqual(holes_from_json(older).boss_regions, DEFAULT_BOSS_REGIONS)  # 在有任何之前写出的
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
