"""whack.db：写入线程存储的内容，以及读回的统计。"""

from __future__ import annotations

import dataclasses
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from app.core import errors
from app.core.enums import ClassRole, MoleOutcome
from app.services.whack.store import (
    SessionInfo,
    WhackStore,
    auto_width,
    forecast,
    hours_covered,
    pieces,
    rank_shift,
    stake_runs,
    thin,
    thin_stakes,
)
from app.services.whack.tracker import Click, Settled

IMAGE = np.zeros((148, 320, 3), np.uint8)


def click(n: int, *, ok: bool = True) -> Click:
    return Click(slot=0, x=10.0 * n, y=20.0, width=320, height=148, frame_seq=n, t_frame=1.0 + n, t_sent=1.1 + n,
                 t_down=1.2 + n, t_up=1.25 + n, ok=ok)


def settled(session_id: int, class_name: str, taps: int, outcome: MoleOutcome = MoleOutcome.KILLED, *,
            reason: str | None = None, role: ClassRole | None = ClassRole.KILL_SELF, uid: int = 1,
            at: float = 1.0, slot: int = 3) -> Settled:
    """在 `at` 首次出现的地鼠（场次 t_start 的时钟），除非 `slot` 另有说明，否则在洞 3。"""
    killed = outcome is MoleOutcome.KILLED
    return Settled(
        uid=uid, session_id=session_id, slot=slot, class_id=0, class_name=class_name, vote_share=0.9,
        votes={class_name: 9, "鼹鼠": 1}, frames=10, outcome=outcome, reason=reason,
        effect_class=("小怪打掉" if role is ClassRole.KILL_SELF else "小怪被抢") if killed else None,
        effect_role=role if killed else None, clicks=tuple(click(n) for n in range(1, taps + 1)),
        box=(0.1, 0.2, 0.3, 0.4), effect_box=(0.15, 0.25, 0.2, 0.3) if killed else None,
        t_appear=at, t_confirm=at + 0.1, t_last_seen=at + 2.0, t_vanish=at + 2.05,
        t_effect=at + 2.4 if killed else None, t_decided=at + 2.8, image_appear=IMAGE, image_last=IMAGE,
        image_effect=IMAGE if killed else None,
    )


INFO = SessionInfo(device="phone", model="yolo26.onnx", frame_width=320, frame_height=148,
                   config={"tap_interval_ms": 150}, holes={"points": []})


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 store ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"
        self.store = WhackStore(self.directory)
        self.addCleanup(self.store.close)

    def fill(self) -> int:
        session = self.store.begin_session(INFO, 0.5)
        for taps in (3, 3, 3, 4, 2):
            self.store.record(settled(session, "老鼠", taps), keyframes=True)
        self.store.record(settled(session, "老鼠", 7, role=ClassRole.KILL_OTHER), keyframes=True)
        self.store.record(settled(session, "鼹鼠", 2), keyframes=False)
        self.store.record(settled(session, "鼹鼠", 5, MoleOutcome.ESCAPED), keyframes=False)
        self.store.record(settled(session, "鼹鼠", 9, MoleOutcome.UNCERTAIN, reason="frame_gap"), keyframes=True)
        self.store.end_session(session, 9.5)
        self.assertTrue(self.store.flush())
        return session

    def test_nothing_recorded_yet(self) -> None:
        self.assertEqual(self.store.stats()["classes"], [])
        self.assertEqual(self.store.sessions(), [])
        self.assertFalse((self.directory / "whack.db").exists())

    def test_stats_per_type(self) -> None:
        self.fill()
        stats = self.store.stats()
        mouse, mole = stats["classes"]
        self.assertEqual(mouse["class_name"], "老鼠")
        self.assertEqual((mouse["samples"], mouse["mode"]), (6, 3))
        self.assertAlmostEqual(mouse["mode_share"], 0.5)
        self.assertEqual(mouse["histogram"], [{"clicks": 2, "count": 1}, {"clicks": 3, "count": 3},
                                              {"clicks": 4, "count": 1}, {"clicks": 7, "count": 1}])
        self.assertEqual((mouse["kill_self"], mouse["kill_other"]), (5, 1))
        self.assertEqual((mole["samples"], mole["mode"], mole["escaped"], mole["uncertain"]), (1, 2, 1, 1))
        self.assertEqual(stats["total_samples"], 7)
        self.assertAlmostEqual(mouse["share_of_samples"], 6 / 7, places=3)
        self.assertEqual(stats["reasons"], {"frame_gap": 1})
        # 对该类型的每次点击都计入，逃脱和不确定的也算；它们都在洞里
        self.assertEqual((mouse["taps"], mole["taps"]), (22, 16))
        self.assertEqual((mouse["kind"], mole["kind"]), ("small", "small"))

    def test_where_the_taps_went_and_how_long_it_took(self) -> None:
        self.fill()
        stats = self.store.stats()
        mouse, mole = stats["classes"]
        self.assertEqual(mouse["tap_split"], {"killed": 15, "stolen": 7, "escaped": 0, "uncertain": 0})
        self.assertEqual(mole["tap_split"], {"killed": 2, "stolen": 0, "escaped": 5, "uncertain": 9})
        self.assertEqual((mouse["kill_seconds"], mole["kill_seconds"]), (2.0, 2.0))  # 首次出现 → 最后出现
        # 一个 9 s 的场次；第一次点击在每只首次出现后 1.2 s 落下（不确定的那只除外）
        self.assertEqual(stats["summary"], {"sessions": 1, "seconds": 9.0, "first_tap_ms": 1200})
        self.assertEqual(self.store.stats(session_id=99)["summary"], {"sessions": 0, "seconds": 0.0, "first_tap_ms": None})

    def test_one_there_when_tapping_started_is_not_timed(self) -> None:
        """开始点击时已经在场、被我们打掉的：下数照算；从出现到第一下、到被打掉的时间不算，那里有一段还没开始点。"""
        session = self.store.begin_session(INFO, 1.5)
        there = dataclasses.replace(settled(session, "老鼠", 4, at=1.0), t_last_seen=10.0)  # 开始前 0.4 s 就认出了
        self.store.record(there, keyframes=False)
        self.store.record(settled(session, "老鼠", 2, at=1.6), keyframes=False)
        self.store.end_session(session, 12.0)
        self.assertTrue(self.store.flush())
        stats = self.store.stats()
        [mouse] = stats["classes"]
        self.assertEqual((mouse["samples"], mouse["killed"], mouse["kill_seconds"]), (2, 2, 2.0))
        self.assertEqual(stats["summary"]["first_tap_ms"], 600)  # 第一下在 2.2 s：只算开始以后认出的那只

    def test_what_the_next_one_will_take(self) -> None:
        """预测按它们被看到的时间读取最近的那些，而不是按它们被写入的时间。"""
        session = self.store.begin_session(INFO, 0.0)
        for n in range(30):  # 较晚的在前：5 次和 6 次点击轮流
            self.store.record(settled(session, "老鼠", 5 + n % 2, at=100.0 + n), keyframes=False)
        for n in range(40):  # 在它们之前：每次 2 次点击
            self.store.record(settled(session, "老鼠", 2, at=1.0 + n), keyframes=False)
        for n in range(4):
            self.store.record(settled(session, "鼹鼠", 3, at=200.0 + n), keyframes=False)
        self.store.record(settled(session, "鼹鼠", 9, role=ClassRole.KILL_OTHER, at=210.0), keyframes=False)
        self.assertTrue(self.store.flush())
        by_name = {item["class_name"]: item for item in self.store.stats()["classes"]}
        mouse = by_name["老鼠"]["forecast"]
        self.assertEqual((mouse["expected"], mouse["low"], mouse["high"], mouse["p90"]), (5.5, 5, 6, 6))
        self.assertEqual((mouse["recent"], mouse["recent_mean"], mouse["before"], mouse["before_mean"]), (30, 5.5, 40, 2))
        self.assertEqual(mouse["trend"], "up")
        self.assertLess(mouse["p_value"], 0.001)
        self.assertEqual((by_name["鼹鼠"]["forecast"]["expected"], by_name["鼹鼠"]["forecast"]["trend"]), (3, None))
        # 只算我们自己的击杀：四只 鼹鼠 太少，说明不了什么
        self.assertIsNone({item["class_name"]: item for item in self.store.stats(effect_role="kill_self")["classes"]}
                          ["鼹鼠"]["forecast"])

    def test_a_boss_is_told_by_its_place(self) -> None:
        session = self.store.begin_session(INFO, 0.0)
        self.store.record(settled(session, "白熊", 30, MoleOutcome.ESCAPED, slot=-3), keyframes=False)
        self.store.record(settled(session, "老鼠", 2), keyframes=False)
        self.store.flush()
        by_name = {item["class_name"]: item for item in self.store.stats()["classes"]}
        self.assertEqual((by_name["白熊"]["kind"], by_name["白熊"]["taps"], by_name["白熊"]["samples"]), ("boss", 30, 0))
        self.assertEqual(by_name["老鼠"]["kind"], "small")

    def test_one_kind_of_effect_only(self) -> None:
        self.fill()
        mouse = self.store.stats(effect_role="kill_self")["classes"][0]
        self.assertEqual((mouse["samples"], mouse["max"]), (5, 4))
        mouse = self.store.stats(effect_role="kill_other")["classes"][0]
        self.assertEqual((mouse["samples"], mouse["mode"]), (1, 7))

    def test_per_session(self) -> None:
        first = self.fill()
        second = self.store.begin_session(INFO, 20.0)
        self.store.record(settled(second, "老鼠", 1), keyframes=False)
        self.store.flush()
        self.assertEqual(self.store.stats(session_id=second)["total_samples"], 1)
        self.assertEqual(self.store.stats(session_id=first)["total_samples"], 7)
        sessions = self.store.sessions()
        self.assertEqual([s["id"] for s in sessions], [second, first])
        first_row = sessions[1]
        self.assertEqual((first_row["moles"], first_row["killed"], first_row["stolen"], first_row["escaped"],
                          first_row["uncertain"], first_row["clicks"]), (9, 6, 1, 1, 1, 38))
        self.assertEqual(sessions[1]["duration_s"], 9.0)

    def test_events_taps_and_keyframes(self) -> None:
        session = self.fill()
        events = self.store.events(session_id=session, class_name="老鼠", limit=3)
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["clicks"], 7)
        older = self.store.events(session_id=session, class_name="老鼠", before_id=events[-1]["id"])
        self.assertEqual(len(older), 3)
        event = self.store.event(events[0]["id"])
        self.assertEqual([tap["n"] for tap in event["taps"]], list(range(1, 8)))
        self.assertEqual(event["votes"], {"老鼠": 9, "鼹鼠": 1})
        self.assertEqual(event["vanish_ms"], 2050)
        url = event["keyframes"]["effect"]
        self.assertTrue(url.startswith(f"/api/whack/keyframes/{session}/"))
        name = url.rsplit("/", 1)[1]
        self.assertTrue(self.store.keyframe(session, name).is_file())
        uncertain = self.store.events(result="uncertain")[0]
        self.assertIsNone(uncertain["keyframes"]["effect"])
        self.assertIsNotNone(uncertain["keyframes"]["last"])
        no_frames = self.store.events(class_name="鼹鼠", result="killed")[0]
        self.assertEqual(no_frames["keyframes"], {"appear": None, "last": None, "effect": None})

    def test_only_those_with_keyframes(self) -> None:
        session = self.fill()
        events = self.store.events(session_id=session, with_keyframes=True)
        self.assertEqual(len(events), 7)  # 9 个中：两个记录时没有
        self.assertTrue(all(any(event["keyframes"].values()) for event in events))
        self.assertEqual(len(self.store.events(class_name="鼹鼠", with_keyframes=True)), 1)

    def test_events_by_kind(self) -> None:
        """大怪 和 小怪 按各自被记录的位置区分，与统计的区分方式一样，与类型无关。"""
        session = self.store.begin_session(INFO, 0.0)
        bear = self.store.record(settled(session, "白熊", 30, MoleOutcome.ESCAPED, slot=-3), keyframes=False)
        lion = self.store.record(settled(session, "狮子", 12, slot=-1), keyframes=False)  # 大怪，位置未知
        mouse = self.store.record(settled(session, "老鼠", 2, slot=0), keyframes=False)
        odd = self.store.record(settled(session, "老鼠", 5, slot=-2), keyframes=False)  # 当时被认为是大怪
        self.store.flush()

        def ids(**filters) -> list[int]:
            return [event["id"] for event in self.store.events(**filters)]

        self.assertEqual(ids(kind="boss"), [odd, lion, bear])
        self.assertEqual(ids(kind="small"), [mouse])
        self.assertEqual(ids(kind="boss", class_name="老鼠"), [odd])
        self.assertEqual(ids(kind="boss", result="escaped"), [bear])
        self.assertEqual(ids(kind="boss", before_id=lion), [bear])
        self.assertEqual(ids(kind="small", class_name="白熊"), [])

    def test_events_by_result(self) -> None:
        self.fill()
        counts = {result: len(self.store.events(result=result)) for result in ("killed", "stolen", "escaped", "uncertain")}
        self.assertEqual(counts, {"killed": 6, "stolen": 1, "escaped": 1, "uncertain": 1})
        [stolen] = self.store.events(result="stolen")
        self.assertEqual((stolen["class_name"], stolen["clicks"], stolen["effect_role"]), ("老鼠", 7, "kill_other"))

    def test_keyframe_names_are_checked(self) -> None:
        session = self.fill()
        for name in ("../whack.db", "1_last.png", "x_last.jpg"):
            with self.assertRaises(errors.AppError):
                self.store.keyframe(session, name)

    def test_the_schema_keeps_its_invariants(self) -> None:
        self.fill()
        connection = sqlite3.connect(self.directory / "whack.db")
        self.addCleanup(connection.close)
        with self.assertRaises(sqlite3.IntegrityError):  # 不确定需要一个原因
            connection.execute(
                "INSERT INTO mole_events (session_id, slot, vote_share, votes, frames, outcome, clicks, t_appear,"
                " t_confirm, t_last_seen, t_decided, created_at) VALUES (1, 0, 1, '{}', 1, 'uncertain', 0, 0, 0, 0, 0, '')")
        with self.assertRaises(sqlite3.IntegrityError):  # 被打掉需要它的特效
            connection.execute(
                "INSERT INTO mole_events (session_id, slot, vote_share, votes, frames, outcome, clicks, t_appear,"
                " t_confirm, t_last_seen, t_decided, created_at) VALUES (1, 0, 1, '{}', 1, 'killed', 0, 0, 0, 0, 0, '')")

    def test_written_by_its_own_thread(self) -> None:
        seen = []
        original = self.store._write

        def spy(connection, item):
            seen.append(threading.current_thread().name)
            original(connection, item)

        self.store._write = spy
        self.fill()
        self.assertEqual(set(seen), {"whack-store"})

    def test_events_in_a_piece_of_time(self) -> None:
        session = self.store.begin_session(INFO, 100.0)
        first, second, third = (self.store.record(settled(session, "老鼠", 2, at=100.0 + rel), keyframes=False)
                                for rel in (10.0, 70.0, 130.0))
        self.store.flush()

        def ids(**window) -> list[int]:
            return [event["id"] for event in self.store.events(session_id=session, **window)]

        self.assertEqual(ids(from_s=60, to_s=120), [second])
        self.assertEqual(ids(from_s=60), [third, second])
        self.assertEqual(ids(to_s=60), [first])

    def test_ids_go_on_after_a_restart(self) -> None:
        self.fill()
        self.store.close()
        again = WhackStore(self.directory)
        self.addCleanup(again.close)
        session = again.begin_session(INFO, 1.0)
        mole = again.record(settled(session, "老鼠", 1), keyframes=False)
        again.flush()
        self.assertEqual((session, mole), (2, 10))

    # -- 随机奖励（钥匙） ----------------------------------------------------------------------

    def bonuses(self) -> list[tuple]:
        connection = sqlite3.connect(self.directory / "whack.db")
        try:
            return connection.execute("SELECT id, session_id, class_name, t_appear, stake, reward, payout"
                                      " FROM bonus_events ORDER BY id").fetchall()
        finally:
            connection.close()

    def test_a_bonus_is_kept_with_what_the_vault_paid(self) -> None:
        """钥匙来的时候记下它和那时的倍率；宝库开出多少，读完结算牌子再补上。它不算进动物的统计。"""
        session = self.fill()
        first = self.store.record_bonus(session, "钥匙奖励", 3.25, 100)
        second = self.store.record_bonus(session, "钥匙奖励", 8.5, None)
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        self.assertEqual(self.bonuses(), [(first, session, "钥匙奖励", 3.25, 100, None, None),
                                          (second, session, "钥匙奖励", 8.5, None, None, None)])
        self.store.bonus_reward(first, 5000, 50.0)
        self.store.bonus_reward(second, 12_000, None)
        self.assertTrue(self.store.flush())
        self.assertEqual(self.bonuses(), [(first, session, "钥匙奖励", 3.25, 100, 5000, 50.0),
                                          (second, session, "钥匙奖励", 8.5, None, 12_000, None)])
        self.assertEqual(self.store.known_bonuses([second, first, 99]), {first, second})
        self.assertEqual(self.store.known([first, 99]), {first})  # 地鼠的编号另算
        self.assertEqual(self.store.stats()["total_moles"], 9)
        self.assertNotIn("钥匙奖励", {item["class_name"] for item in self.store.stats()["classes"]})

    def test_bonus_ids_go_on_after_a_restart(self) -> None:
        session = self.fill()
        self.store.record_bonus(session, "钥匙奖励", 3.0, 100)
        self.assertTrue(self.store.flush())
        self.store.close()
        again = WhackStore(self.directory)
        self.addCleanup(again.close)
        self.assertEqual(again.record_bonus(session, "钥匙奖励", 4.0, 100), 2)
        again.flush()

    def test_a_late_bonus_of_a_session_taken_out_is_dropped(self) -> None:
        session = self.fill()
        self.store.forget_sessions([session])
        self.store.record_bonus(session, "钥匙奖励", 3.0, 100)
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        self.assertEqual(self.bonuses(), [])

    def test_a_database_from_before_bonuses_gets_their_table(self) -> None:
        """旧版本写出的数据库没有 bonus_events：打开时补上，原来的记录照旧。"""
        session = self.fill()
        self.store.close()
        connection = sqlite3.connect(self.directory / "whack.db")
        with connection:
            connection.execute("DROP TABLE bonus_events")
        connection.close()
        again = WhackStore(self.directory)
        self.addCleanup(again.close)
        self.assertEqual(again.known_bonuses([1]), set())
        bonus = again.record_bonus(session, "钥匙奖励", 3.0, 100)
        self.assertTrue(again.flush())
        self.assertIsNone(again.error)
        self.assertEqual((bonus, again.stats()["total_moles"]), (1, 9))


class BalanceCase(StoreCase):
    """每一场的余额曲线：场次进行中存下的余额，以及读回来的曲线。"""

    def curve(self, session: int, **more: int) -> dict:
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        curve = self.store.balance_curve(session, **more)
        assert curve is not None
        return curve

    def samples(self) -> list[tuple]:
        connection = sqlite3.connect(self.directory / "whack.db")
        try:
            return connection.execute("SELECT session_id, t, balance FROM balance_samples ORDER BY session_id, t"
                                      ).fetchall()
        finally:
            connection.close()

    def test_no_such_session(self) -> None:
        self.assertIsNone(self.store.balance_curve(1))  # 还没有数据库
        self.fill()
        self.assertIsNone(self.store.balance_curve(99))

    def test_the_samples_of_a_session_in_order(self) -> None:
        """时间从场次开始起算；余额没变的那一笔不重复给。"""
        session = self.store.begin_session(INFO, 100.0)
        for t, balance in ((100.5, 5000), (103.0, 4700), (101.5, 4900), (104.0, 4700), (109.0, 9000)):
            self.store.balance(session, t, balance)
        self.store.end_session(session, 130.0)
        curve = self.curve(session)
        self.assertEqual(curve["points"], [{"t": 0.5, "balance": 5000}, {"t": 1.5, "balance": 4900},
                                           {"t": 3.0, "balance": 4700}, {"t": 9.0, "balance": 9000}])
        self.assertEqual((curve["start"], curve["end"], curve["low"], curve["high"]), (5000, 9000, 4700, 9000))
        self.assertEqual((curve["source"], curve["samples"], curve["duration_s"]), ("samples", 4, 30.0))
        self.assertEqual((curve["session_id"], curve["ended_at"] is not None), (session, True))

    def test_only_its_own_session(self) -> None:
        first = self.store.begin_session(INFO, 0.0)
        second = self.store.begin_session(INFO, 50.0)
        self.store.balance(first, 1.0, 111)
        self.store.balance(second, 51.0, 222)
        self.assertEqual(self.curve(first)["points"], [{"t": 1.0, "balance": 111}])
        self.assertEqual(self.curve(second)["points"], [{"t": 1.0, "balance": 222}])

    def test_a_session_without_a_balance(self) -> None:
        session = self.fill()  # 从 0.5 到 9.5，点击都没有余额
        curve = self.curve(session)
        self.assertEqual((curve["points"], curve["samples"]), ([], 0))
        self.assertEqual((curve["start"], curve["end"], curve["low"], curve["high"]), (None, None, None, None))
        self.assertEqual(curve["duration_s"], 9.0)

    def test_older_sessions_read_it_from_their_taps(self) -> None:
        """有余额曲线之前的场次：用每一下点击前读到的余额；没读到的和读成 0 的不算。"""
        session = self.store.begin_session(INFO, 0.5)
        mole = settled(session, "老鼠", 5)  # 第 n 下在 1.1 + n 下令
        for tap, balance in zip(mole.clicks, (8000, None, 0, 7800, 7800), strict=True):
            tap.balance = balance
        self.store.record(mole, keyframes=False)
        self.store.end_session(session, 9.5)
        curve = self.curve(session)
        self.assertEqual(curve["source"], "clicks")
        self.assertEqual(curve["points"], [{"t": 1.6, "balance": 8000}, {"t": 4.6, "balance": 7800}])
        self.assertEqual((curve["start"], curve["end"], curve["low"], curve["high"]), (8000, 7800, 7800, 8000))

    def test_samples_are_read_rather_than_taps(self) -> None:
        session = self.store.begin_session(INFO, 0.5)
        mole = settled(session, "老鼠", 2)
        for tap in mole.clicks:
            tap.balance = 8000
        self.store.record(mole, keyframes=False)
        self.store.balance(session, 1.5, 7000)
        curve = self.curve(session)
        self.assertEqual((curve["source"], curve["points"]), ("samples", [{"t": 1.0, "balance": 7000}]))

    def test_a_session_still_running_goes_as_far_as_its_last_sample(self) -> None:
        session = self.store.begin_session(INFO, 100.0)
        self.store.balance(session, 160.0, 5000)
        curve = self.curve(session)
        self.assertEqual((curve["duration_s"], curve["ended_at"]), (60.0, None))

    def test_the_same_frame_twice_keeps_the_later(self) -> None:
        session = self.store.begin_session(INFO, 0.0)
        self.store.balance(session, 2.0, 100)
        self.store.balance(session, 2.0, 300)
        self.assertEqual(self.curve(session)["points"], [{"t": 2.0, "balance": 300}])

    def test_a_balance_of_nothing_is_a_balance(self) -> None:
        """输光了读到的 0 也是余额（点击里读成 0 的不算，是因为那是修好以前读错的）。"""
        session = self.store.begin_session(INFO, 0.0)
        self.store.balance(session, 1.0, 500)
        self.store.balance(session, 2.0, 0)
        curve = self.curve(session)
        self.assertEqual((curve["end"], curve["low"]), (0, 0))

    def test_a_late_sample_of_a_session_taken_out_is_dropped(self) -> None:
        session = self.fill()
        self.store.forget_sessions([session])
        self.store.balance(session, 3.0, 100)
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        self.assertEqual(self.samples(), [])

    def test_a_long_curve_is_thinned_but_keeps_its_peaks(self) -> None:
        session = self.store.begin_session(INFO, 0.0)
        for index in range(3000):
            balance = {1234: 5_000_000, 2000: 10}.get(index, 1_000_000 - index * 100)
            self.store.balance(session, 1.0 + index, balance)
        curve = self.curve(session)
        points = curve["points"]
        self.assertLessEqual(len(points), 800)
        self.assertGreater(len(points), 300)
        self.assertEqual((curve["samples"], curve["low"], curve["high"]), (3000, 10, 5_000_000))
        self.assertEqual((points[0], points[-1]), ({"t": 1.0, "balance": 1_000_000}, {"t": 3000.0, "balance": 700_100}))
        self.assertEqual([point["t"] for point in points], sorted(point["t"] for point in points))
        self.assertIn({"t": 1235.0, "balance": 5_000_000}, points)
        self.assertIn({"t": 2001.0, "balance": 10}, points)
        self.assertEqual(len(self.curve(session, max_points=5000)["points"]), 3000)

    def test_a_database_from_before_the_curve_gets_its_table(self) -> None:
        """旧版本写出的数据库没有 balance_samples：打开时补上，原来的记录照旧。"""
        session = self.fill()
        self.store.close()
        connection = sqlite3.connect(self.directory / "whack.db")
        with connection:
            connection.execute("DROP TABLE balance_samples")
        connection.close()
        again = WhackStore(self.directory)
        self.addCleanup(again.close)
        self.assertEqual(again.balance_curve(session)["points"], [])
        again.balance(session, 3.0, 100)
        self.assertTrue(again.flush())
        self.assertIsNone(again.error)
        self.assertEqual((again.balance_curve(session)["points"], again.stats()["total_moles"]),
                         ([{"t": 2.5, "balance": 100}], 9))

    def test_the_samples_go_with_their_session(self) -> None:
        """场次的行没了，它的余额也跟着没（外键）。"""
        session = self.store.begin_session(INFO, 0.0)
        self.store.balance(session, 1.0, 500)
        self.assertEqual(len(self.curve(session)["points"]), 1)
        connection = sqlite3.connect(self.directory / "whack.db")
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            connection.execute("DELETE FROM sessions WHERE id = ?", (session,))
        connection.close()
        self.assertEqual(self.samples(), [])

    def tapped(self, session: int, taps: tuple[tuple[float, int | None], ...]) -> None:
        """一只老鼠：每一下在 taps 给的时刻（场次的时钟）下令，用给的倍率。"""
        mole = settled(session, "老鼠", len(taps))
        for tap, (t, stake) in zip(mole.clicks, taps, strict=True):
            tap.t_sent, tap.stake = t, stake
        self.store.record(mole, keyframes=False)

    def test_the_stake_of_the_taps_in_runs(self) -> None:
        """点击时的倍率：连着用同一档点的并成一段，时间从场次开始起算；每一档一共点了几下另给。"""
        session = self.store.begin_session(INFO, 100.0)
        other = self.store.begin_session(INFO, 500.0)
        self.tapped(session, ((101.0, 1000), (102.0, 1000), (103.5, 50000), (104.0, 50000), (105.0, 50000)))
        self.tapped(session, ((110.0, 1000), (111.0, 100)))
        self.tapped(other, ((501.0, 200000),))
        self.store.end_session(session, 130.0)
        curve = self.curve(session)
        self.assertEqual(curve["stakes"], [
            {"t": 1.0, "stake": 1000, "taps": 2}, {"t": 3.5, "stake": 50000, "taps": 3},
            {"t": 10.0, "stake": 1000, "taps": 1}, {"t": 11.0, "stake": 100, "taps": 1}])
        self.assertEqual(curve["stake_runs"], 4)
        self.assertEqual(curve["stake_levels"], [{"stake": 100, "taps": 1}, {"stake": 1000, "taps": 3},
                                                 {"stake": 50000, "taps": 3}])
        # 只有它自己这一场的
        self.assertEqual(self.curve(other)["stakes"], [{"t": 1.0, "stake": 200000, "taps": 1}])

    def test_the_stakes_go_by_the_time_of_the_tap(self) -> None:
        """两只轮着点：按下令的时间排，不按写进库的先后。"""
        session = self.store.begin_session(INFO, 0.0)
        self.tapped(session, ((1.0, 1000), (5.0, 1000)))
        self.tapped(session, ((3.0, 50000),))
        self.assertEqual(self.curve(session)["stakes"], [
            {"t": 1.0, "stake": 1000, "taps": 1}, {"t": 3.0, "stake": 50000, "taps": 1},
            {"t": 5.0, "stake": 1000, "taps": 1}])

    def test_taps_whose_stake_was_not_read(self) -> None:
        """倍率没读到的那些下自成一段，不并进前后的档里；读成 0 的也当没读到。"""
        session = self.store.begin_session(INFO, 0.0)
        self.tapped(session, ((1.0, 1000), (2.0, None), (3.0, 0), (4.0, 1000)))
        curve = self.curve(session)
        self.assertEqual(curve["stakes"], [{"t": 1.0, "stake": 1000, "taps": 1}, {"t": 2.0, "stake": None, "taps": 2},
                                           {"t": 4.0, "stake": 1000, "taps": 1}])
        self.assertEqual((curve["stake_runs"], curve["stake_levels"]), (3, [{"stake": 1000, "taps": 2}]))

    def test_a_session_from_before_the_stake_was_read(self) -> None:
        session = self.fill()  # 从 0.5 开始，38 下，都没有倍率；第一下在 2.1 下令
        curve = self.curve(session)
        self.assertEqual((curve["stakes"], curve["stake_runs"], curve["stake_levels"]),
                         ([{"t": 1.6, "stake": None, "taps": 38}], 1, []))

    def test_a_session_without_taps_has_no_stakes(self) -> None:
        session = self.store.begin_session(INFO, 0.0)
        self.store.balance(session, 1.0, 500)
        curve = self.curve(session)
        self.assertEqual((curve["stakes"], curve["stake_runs"], curve["stake_levels"]), ([], 0, []))

    def test_many_changes_of_stake_are_put_together(self) -> None:
        """换得太密时按时间分格，每格算作点得最多的那一档；下数都留着，每一档一共几下照实给。"""
        session = self.store.begin_session(INFO, 0.0)
        # 每秒一下，每 4 下里第一下 1000；前 200 下其余的是 100，后 200 下其余的是 50000
        self.tapped(session, tuple(
            (1.0 + index, 1000 if index % 4 == 0 else 100 if index < 200 else 50000) for index in range(400)))
        curve = self.curve(session, max_stakes=20)
        self.assertEqual(curve["stakes"], [{"t": 1.0, "stake": 100, "taps": 200},
                                           {"t": 201.0, "stake": 50000, "taps": 200}])
        self.assertEqual(curve["stake_runs"], 200)
        self.assertEqual(curve["stake_levels"], [{"stake": 100, "taps": 150}, {"stake": 1000, "taps": 100},
                                                 {"stake": 50000, "taps": 150}])
        # 放得下时一段不并
        self.assertEqual(len(self.curve(session)["stakes"]), 200)


class GainCase(StoreCase):
    """每一场的盈亏：它的本金（读到的第一笔余额）和最后一笔，页面按范围把它们加起来。"""

    def gains(self) -> list[dict]:
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        return self.store.gains()

    def played(self, t_start: float, balances: tuple[tuple[float, int], ...], *, length: float | None = 30.0) -> int:
        """一个场次，和在它开始后第几秒读到了多少余额；length 为 None：还没结束。"""
        session = self.store.begin_session(INFO, t_start)
        for at, balance in balances:
            self.store.balance(session, t_start + at, balance)
        if length is not None:
            self.store.end_session(session, t_start + length)
        return session

    def test_no_sessions_yet(self) -> None:
        self.assertEqual(self.store.gains(), [])
        self.assertFalse((self.directory / "whack.db").exists())  # 读它不会建出数据库

    def test_the_first_and_the_last_balance_of_each_session(self) -> None:
        """最早的在前；本金是读到的第一笔，不是最低的，也不是存得最早的那一行。"""
        won = self.played(100.0, ((3.0, 4700), (0.5, 5000), (9.0, 9000)))
        lost = self.played(500.0, ((1.0, 8000), (20.0, 100), (25.0, 7000)), length=60.0)
        first, second = self.gains()
        self.assertEqual((first["session_id"], first["start"], first["end"], first["source"]),
                         (won, 5000, 9000, "samples"))
        self.assertEqual((second["session_id"], second["start"], second["end"], second["source"]),
                         (lost, 8000, 7000, "samples"))
        self.assertEqual((first["lasted_s"], first["purged_s"], second["lasted_s"], second["purged_s"]),
                         (30.0, 0.0, 60.0, 0.0))
        self.assertEqual((first["started_at"], first["ended_at"] is not None),
                         (self.store.sessions()[-1]["started_at"], True))

    def test_they_are_the_ends_of_the_curve(self) -> None:
        """和余额曲线是同一个数：页面在两个地方写的盈亏对得上。"""
        sessions = [
            self.played(0.0, ((1.0, 500), (2.0, 0))),  # 输光了：0 也是余额
            self.played(100.0, ((1.0, 300),)),  # 只读到一笔
            self.played(200.0, ()),  # 一笔都没读到
            self.fill(),  # 点击都没有余额
            self.played(400.0, ((5.0, 800), (45.0, 900)), length=None),  # 还在进行
        ]
        rows = self.gains()
        self.assertEqual([row["session_id"] for row in rows], sessions)
        for row in rows:
            curve = self.store.balance_curve(row["session_id"])
            self.assertEqual((row["start"], row["end"], row["source"], row["lasted_s"], row["ended_at"]),
                             (curve["start"], curve["end"], curve["source"], curve["duration_s"], curve["ended_at"]))
        self.assertEqual([(row["start"], row["end"]) for row in rows],
                         [(500, 0), (300, 300), (None, None), (None, None), (800, 900)])

    def test_a_session_still_running_goes_as_far_as_its_last_sample(self) -> None:
        self.played(100.0, ((1.0, 5000), (60.0, 4000)), length=None)
        [row] = self.gains()
        self.assertEqual((row["start"], row["end"], row["lasted_s"], row["ended_at"]), (5000, 4000, 60.0, None))

    def test_older_sessions_read_it_from_their_taps(self) -> None:
        """有余额曲线之前的场次：每一下点击前读到的余额里最早和最晚的一笔；没读到的和读成 0 的不算。"""
        session = self.store.begin_session(INFO, 0.5)
        early = settled(session, "老鼠", 5, uid=1)  # 第 n 下在 1.1 + n 下令
        for tap, balance in zip(early.clicks, (None, 8000, 0, 7800, 7600), strict=True):
            tap.balance = balance
        late = settled(session, "鼹鼠", 2, uid=2)
        for tap, (t_sent, balance) in zip(late.clicks, ((1.5, 8100), (9.0, 0)), strict=True):
            tap.t_sent, tap.balance = t_sent, balance
        # 后判定的那只先点的：按点击的时间排，不按写进库里的先后
        self.store.record(early, keyframes=False)
        self.store.record(late, keyframes=False)
        self.store.end_session(session, 9.5)
        [row] = self.gains()
        self.assertEqual((row["source"], row["start"], row["end"], row["lasted_s"]), ("clicks", 8100, 7600, 9.0))
        curve = self.store.balance_curve(session)
        self.assertEqual((curve["start"], curve["end"]), (8100, 7600))

    def test_samples_are_read_rather_than_taps(self) -> None:
        session = self.store.begin_session(INFO, 0.5)
        mole = settled(session, "老鼠", 2)
        for tap in mole.clicks:
            tap.balance = 8000
        self.store.record(mole, keyframes=False)
        self.store.balance(session, 1.5, 7000)
        [row] = self.gains()
        self.assertEqual((row["source"], row["start"], row["end"]), ("samples", 7000, 7000))

    def test_only_its_own_session(self) -> None:
        """一场没存过余额、用点击读的，不会读到别的场次的点击和余额上去。"""
        sampled = self.played(0.0, ((1.0, 111), (2.0, 222)))
        tapped = self.store.begin_session(INFO, 50.0)
        mole = settled(tapped, "老鼠", 2)
        for tap, balance in zip(mole.clicks, (900, 700), strict=True):
            tap.balance = balance
        self.store.record(mole, keyframes=False)
        self.store.end_session(tapped, 60.0)
        self.assertEqual([(row["session_id"], row["source"], row["start"], row["end"]) for row in self.gains()],
                         [(sampled, "samples", 111, 222), (tapped, "clicks", 900, 700)])

    def test_time_taken_out_of_a_session(self) -> None:
        """从场次里移出的时间段（数据管理）不再算点了多久。"""
        session = self.played(100.0, ((5.0, 9000), (590.0, 8400)), length=600.0)
        self.assertTrue(self.store.flush())
        connection = sqlite3.connect(self.directory / "whack.db")
        with connection:
            connection.execute("INSERT INTO purges (session_id, t_from, t_to, trash, created_at)"
                               " VALUES (?, 220.0, 400.0, NULL, '2026-12-17T00:00:00')", (session,))
        connection.close()
        [row] = self.gains()
        self.assertEqual((row["lasted_s"], row["purged_s"], row["start"], row["end"]), (600.0, 180.0, 9000, 8400))

    def test_a_database_from_before_the_curve(self) -> None:
        """旧版本写出的数据库没有 balance_samples：打开时补上，旧场次照样从点击里读。"""
        session = self.store.begin_session(INFO, 0.5)
        mole = settled(session, "老鼠", 2)
        for tap, balance in zip(mole.clicks, (600, 450), strict=True):
            tap.balance = balance
        self.store.record(mole, keyframes=False)
        self.store.end_session(session, 9.5)
        self.assertTrue(self.store.flush())
        self.store.close()
        connection = sqlite3.connect(self.directory / "whack.db")
        with connection:
            connection.execute("DROP TABLE balance_samples")
        connection.close()
        again = WhackStore(self.directory)
        self.addCleanup(again.close)
        [row] = again.gains()
        self.assertEqual((row["source"], row["start"], row["end"]), ("clicks", 600, 450))


class ThinCase(unittest.TestCase):
    def test_few_points_are_left_as_they_are(self) -> None:
        points = [(float(index), index % 7) for index in range(40)]
        self.assertEqual(thin(points, 40), points)
        self.assertEqual(thin([], 8), [])

    def test_each_piece_keeps_its_first_last_lowest_and_highest(self) -> None:
        # 两段（limit 8）：0–49 秒和 50–99 秒
        points = [(float(index), 100 + index) for index in range(100)]
        points[20], points[30], points[70] = (20.0, 5), (30.0, 900), (70.0, 1)
        self.assertEqual(thin(points, 8), [(0.0, 100), (20.0, 5), (30.0, 900), (49.0, 149),
                                           (50.0, 150), (70.0, 1), (99.0, 199)])

    def test_points_at_one_moment(self) -> None:
        points = [(3.0, index) for index in range(20)]
        self.assertEqual(thin(points, 8), [(3.0, 0), (3.0, 19)])


class StakeRunCase(unittest.TestCase):
    """点击时的倍率并成段（余额曲线下面画的那一条）。"""

    def test_taps_in_a_row_at_one_stake_are_one_run(self) -> None:
        taps = [(1.0, 100), (2.0, 100), (3.0, 1000), (4.0, None), (5.0, None), (6.0, 100)]
        self.assertEqual(stake_runs(taps), [(1.0, 100, 2), (3.0, 1000, 1), (4.0, None, 2), (6.0, 100, 1)])
        self.assertEqual(stake_runs([]), [])

    def test_few_runs_are_left_as_they_are(self) -> None:
        runs = [(1.0, 100, 2), (3.0, 1000, 1)]
        self.assertEqual(thin_stakes(runs, 2), runs)
        self.assertEqual(thin_stakes([], 5), [])

    def test_each_piece_goes_by_the_stake_tapped_most(self) -> None:
        # 两格（limit 2）：0–50 秒里 100 点得多，50–100 秒里 1000 点得多；下数都留着
        runs = [(0.0, 100, 9), (10.0, 1000, 2), (20.0, 100, 5), (60.0, 1000, 7), (70.0, 100, 3), (100.0, 1000, 1)]
        self.assertEqual(thin_stakes(runs, 2), [(0.0, 100, 16), (60.0, 1000, 11)])

    def test_neighbours_at_the_same_stake_become_one(self) -> None:
        runs = [(0.0, 100, 4), (10.0, 1000, 1), (40.0, 100, 4), (50.0, 1000, 1), (80.0, 100, 4), (90.0, 1000, 1)]
        self.assertEqual(thin_stakes(runs, 3), [(0.0, 100, 15)])

    def test_a_tie_goes_to_the_higher_stake(self) -> None:
        runs = [(0.0, 100, 3), (1.0, 50000, 3), (2.0, None, 3)]
        self.assertEqual(thin_stakes(runs, 1), [(0.0, 50000, 9)])

    def test_taps_not_read_can_be_what_a_piece_goes_by(self) -> None:
        runs = [(0.0, None, 8), (1.0, 100, 1), (10.0, 100, 5), (11.0, None, 1), (20.0, 100, 1)]
        self.assertEqual(thin_stakes(runs, 2), [(0.0, None, 9), (10.0, 100, 7)])

    def test_runs_at_one_moment(self) -> None:
        runs = [(3.0, 100 * (index % 2 + 1), 1) for index in range(10)]
        self.assertEqual(thin_stakes(runs, 4), [(3.0, 200, 10)])


class ForecastCase(unittest.TestCase):
    BEFORE = [2, 3, 3, 4] * 20

    def test_too_few_samples_say_nothing(self) -> None:
        self.assertIsNone(forecast([3, 3, 4, 2]))
        few = forecast([3, 3, 4, 2, 9])
        self.assertEqual((few["expected"], few["low"], few["high"], few["recent"], few["trend"]), (3, 3, 4, 5, None))

    def test_the_latest_thirty_are_what_it_reads(self) -> None:
        out = forecast([9] * 500 + [1, 2, 3] * 10)
        self.assertEqual((out["expected"], out["low"], out["high"], out["recent"], out["before"]), (2, 1, 3, 30, 90))
        self.assertEqual((out["recent_mean"], out["before_mean"], out["trend"]), (2, 9, "down"))

    def test_a_trend_needs_ten_before(self) -> None:
        self.assertIsNone(forecast([3] * 39)["trend"])
        same = forecast([3] * 40)
        self.assertEqual((same["trend"], same["p_value"], same["before"]), ("flat", 1.0, 10))

    def test_a_shift_is_told_from_no_shift(self) -> None:
        self.assertEqual(forecast(self.BEFORE + [2, 3, 3, 4] * 7 + [3, 3])["trend"], "flat")
        self.assertEqual(forecast(self.BEFORE + [3, 4, 4, 5] * 7 + [4, 4])["trend"], "up")
        self.assertEqual(forecast(self.BEFORE + [1, 2, 2, 3] * 7 + [2, 2])["trend"], "down")
        # 平均略多一点，偶然也常会这样：没有趋势
        self.assertEqual(forecast(self.BEFORE + [2, 3, 3, 4] * 6 + [3, 4, 4, 4, 3, 3])["trend"], "flat")

    def test_ranks(self) -> None:
        self.assertIsNone(rank_shift([], [1, 2]))
        self.assertEqual(rank_shift([1, 1], [1, 1, 1]), (0.0, 1.0))
        effect, p = rank_shift([5, 6, 7], [1, 2, 3])  # 第一组的每一个都高于第二组的每一个
        self.assertEqual(effect, 1.0)
        self.assertAlmostEqual(p, 0.0809, places=4)  # scipy.stats.mannwhitneyu，渐近，带连续性修正
        effect, p = rank_shift([1, 2, 2, 3], [2, 3, 3, 4, 4])
        self.assertAlmostEqual(effect, -0.7, places=6)
        self.assertAlmostEqual(p, 0.0978, places=4)


class PiecesCase(unittest.TestCase):
    def test_a_session_cut_into_pieces(self) -> None:
        self.assertEqual([pieces(duration, 60) for duration in (0, 59, 60, 61, 85, 130)], [1, 1, 1, 1, 2, 2])
        self.assertEqual(pieces(3930, 600), 7)  # 最后 330 s 保持为单独的一个片段
        self.assertEqual(pieces(3610, 600), 6)  # 最后 10 s 并入前一个片段
        self.assertEqual(pieces(5000, 0), 1)  # 每个场次一个片段

    def test_the_width_picked_on_its_own(self) -> None:
        self.assertEqual(auto_width([440.6, 3930.0, 4451.7]), 300)  # 2 + 13 + 15 个片段
        self.assertEqual(auto_width([600.0]), 60)
        self.assertEqual(auto_width([60.0] * 31), 0)  # 场次多于片段：每个一个片段
        self.assertEqual(auto_width([]), 60)

    def test_hours_of_the_day(self) -> None:
        start = datetime(2026, 12, 7, 6, 50, tzinfo=timezone(timedelta(hours=-7)))
        self.assertEqual(hours_covered(start, 1200), {6: 600.0, 7: 600.0})
        self.assertEqual(hours_covered(start.replace(hour=23), 3600), {23: 600.0, 0: 3000.0})
        self.assertEqual(hours_covered(start, 0), {})


class TrendCase(StoreCase):
    def session(self, t_start: float = 100.0, length: float = 130.0) -> int:
        """从开始前一点到 75 s 的小怪，70 s 时一只大怪；它在 `length` s 后结束。"""
        session = self.store.begin_session(INFO, t_start)
        moles = [
            settled(session, "老鼠", 0, MoleOutcome.UNCERTAIN, reason="started_midway", at=t_start - 5),
            settled(session, "老鼠", 3, at=t_start + 10),
            settled(session, "老鼠", 5, at=t_start + 20),
            settled(session, "老鼠", 2, role=ClassRole.KILL_OTHER, at=t_start + 30),
            settled(session, "鼹鼠", 4, MoleOutcome.ESCAPED, at=t_start + 40),
            settled(session, "白熊", 30, MoleOutcome.ESCAPED, at=t_start + 70, slot=-2),
            settled(session, "老鼠", 2, at=t_start + 75),
        ]
        for mole in moles:
            self.store.record(mole, keyframes=False)
        self.store.end_session(session, t_start + length)
        self.assertTrue(self.store.flush())
        return session

    def test_nothing_recorded_yet(self) -> None:
        self.assertEqual(self.store.trend(), {"axis": "timeline", "width": None, "buckets": [], "kinds": [],
                                              "classes": []})

    def test_pieces_of_a_session(self) -> None:
        session = self.session()
        trend = self.store.trend(width=60)
        self.assertEqual(trend["width"], 60)
        # 130 s：一分钟，然后是剩余部分（最后 10 s 太短，不能单独成片段）
        self.assertEqual([(b["session_id"], b["offset_s"], b["seconds"], b["hour"]) for b in trend["buckets"]],
                         [(session, 0.0, 60.0, None), (session, 60.0, 70.0, None)])
        # 没有从中移出任何内容（数据管理）：每一段的时长内点击一直在继续
        self.assertEqual([b["span_s"] for b in trend["buckets"]], [60.0, 70.0])
        self.assertEqual({b["span_s"] for b in self.store.trend(axis="hour")["buckets"]}, {None})
        started = datetime.fromisoformat(trend["buckets"][0]["start"])
        self.assertEqual(datetime.fromisoformat(trend["buckets"][1]["start"]) - started, timedelta(minutes=1))

        small, boss = trend["kinds"]
        self.assertEqual((small["key"], small["kind"], small["class_name"]), ("small", "small", None))
        first, second = small["cells"]
        # 开始前看到的那只在第一个片段中
        self.assertEqual((first["moles"], first["killed"], first["stolen"], first["escaped"], first["uncertain"],
                          first["taps"]), (5, 2, 1, 1, 1, 14))
        self.assertEqual((first["samples"], first["median"], first["p25"], first["p75"]), (3, 3, 2.5, 4.0))
        self.assertAlmostEqual(first["mean"], 3.33)
        self.assertEqual((second["moles"], second["samples"], second["median"], second["p25"], second["p75"]),
                         (1, 1, 2.0, 2.0, 2.0))
        self.assertEqual(boss["key"], "boss")
        self.assertEqual([(cell["moles"], cell["escaped"], cell["taps"], cell["samples"], cell["median"])
                          for cell in boss["cells"]], [(0, 0, 0, 0, None), (1, 1, 30, 0, None)])

        by_name = {series["key"]: series for series in trend["classes"]}
        self.assertEqual({name: series["kind"] for name, series in by_name.items()},
                         {"老鼠": "small", "鼹鼠": "small", "白熊": "boss"})
        self.assertEqual([cell["moles"] for cell in by_name["老鼠"]["cells"]], [4, 1])

    def test_only_one_kind_of_kill_is_counted(self) -> None:
        self.session()
        first = self.store.trend(width=60, effect_role="kill_self")["kinds"][0]["cells"][0]
        self.assertEqual((first["samples"], first["median"], first["moles"], first["stolen"]), (2, 4.0, 5, 1))
        first = self.store.trend(width=60, effect_role="kill_other")["kinds"][0]["cells"][0]
        self.assertEqual((first["samples"], first["median"]), (1, 2.0))

    def test_widths(self) -> None:
        self.session()
        self.assertEqual(self.store.trend()["width"], 60)  # 单独选中
        whole = self.store.trend(width=0)
        self.assertEqual([(b["offset_s"], b["seconds"]) for b in whole["buckets"]], [(0.0, 130.0)])
        self.assertEqual(whole["kinds"][0]["cells"][0]["moles"], 6)

    def test_sessions_one_after_the_other(self) -> None:
        first = self.session()
        second = self.session(t_start=1000.0, length=170.0)
        trend = self.store.trend(width=60)
        self.assertEqual([b["session_id"] for b in trend["buckets"]], [first, first, second, second, second])
        self.assertEqual(trend["buckets"][-1]["seconds"], 50.0)
        only = self.store.trend(session_id=second, width=60)
        self.assertEqual([b["session_id"] for b in only["buckets"]], [second] * 3)
        self.assertEqual(sum(cell["moles"] for cell in only["kinds"][0]["cells"]), 6)

    def test_a_session_without_an_end(self) -> None:
        # 点击期间后端停止了：场次持续到它的最后一个结果
        session = self.store.begin_session(INFO, 0.0)
        self.store.record(settled(session, "老鼠", 2, at=100.0), keyframes=False)
        self.store.flush()
        [bucket] = self.store.trend(width=0)["buckets"]
        self.assertEqual(bucket["seconds"], 102.8)

    def test_too_many_pieces(self) -> None:
        self.session(length=70000.0)
        with self.assertRaises(errors.AppError) as caught:
            self.store.trend(width=60)
        self.assertEqual(caught.exception.code, "VALIDATION_ERROR")
        self.assertEqual(len(self.store.trend(width=600)["buckets"]), 117)

    def test_hours_of_the_day(self) -> None:
        with mock.patch("app.services.whack.store._now", return_value="2026-12-07T06:50:00-07:00"):
            session = self.store.begin_session(INFO, 100.0)
        for rel in (100.0, 700.0, 800.0):
            self.store.record(settled(session, "老鼠", 3, at=100.0 + rel), keyframes=False)
        self.store.end_session(session, 1300.0)  # 07:10
        self.store.flush()
        trend = self.store.trend(axis="hour")
        self.assertEqual((trend["axis"], trend["width"]), ("hour", None))
        self.assertEqual([(b["hour"], b["seconds"], b["session_id"]) for b in trend["buckets"]],
                         [(6, 600.0, None), (7, 600.0, None)])
        self.assertEqual([cell["moles"] for cell in trend["kinds"][0]["cells"]], [1, 2])
        with self.assertRaises(errors.AppError):
            self.store.trend(axis="week")


if __name__ == "__main__":
    unittest.main()
