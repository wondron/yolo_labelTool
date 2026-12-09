"""whack.db: what the writer thread stores, and the statistics read back."""

from __future__ import annotations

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
)
from app.services.whack.tracker import Click, Settled

IMAGE = np.zeros((148, 320, 3), np.uint8)


def click(n: int, *, ok: bool = True) -> Click:
    return Click(slot=0, x=10.0 * n, y=20.0, width=320, height=148, frame_seq=n, t_frame=1.0 + n, t_sent=1.1 + n,
                 t_down=1.2 + n, t_up=1.25 + n, ok=ok)


def settled(session_id: int, class_name: str, taps: int, outcome: MoleOutcome = MoleOutcome.KILLED, *,
            reason: str | None = None, role: ClassRole | None = ClassRole.KILL_SELF, uid: int = 1,
            at: float = 1.0, slot: int = 3) -> Settled:
    """A mole first seen at `at` (the clock of the session's t_start), in hole 3 unless `slot` says else."""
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
        # every tap on the type counts, escaped and uncertain ones too; all of them were in a hole
        self.assertEqual((mouse["taps"], mole["taps"]), (22, 16))
        self.assertEqual((mouse["kind"], mole["kind"]), ("small", "small"))

    def test_where_the_taps_went_and_how_long_it_took(self) -> None:
        self.fill()
        stats = self.store.stats()
        mouse, mole = stats["classes"]
        self.assertEqual(mouse["tap_split"], {"killed": 15, "stolen": 7, "escaped": 0, "uncertain": 0})
        self.assertEqual(mole["tap_split"], {"killed": 2, "stolen": 0, "escaped": 5, "uncertain": 9})
        self.assertEqual((mouse["kill_seconds"], mole["kill_seconds"]), (2.0, 2.0))  # first seen → last seen
        # one session of 9 s; the first tap fell 1.2 s after each was first seen (the uncertain one is left out)
        self.assertEqual(stats["summary"], {"sessions": 1, "seconds": 9.0, "first_tap_ms": 1200})
        self.assertEqual(self.store.stats(session_id=99)["summary"], {"sessions": 0, "seconds": 0.0, "first_tap_ms": None})

    def test_what_the_next_one_will_take(self) -> None:
        """The forecast reads the latest ones by when they were seen, not by when they were written."""
        session = self.store.begin_session(INFO, 0.0)
        for n in range(30):  # the later ones first: 5 and 6 taps in turn
            self.store.record(settled(session, "老鼠", 5 + n % 2, at=100.0 + n), keyframes=False)
        for n in range(40):  # before them: 2 taps each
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
        # only our own kills: four 鼹鼠 are too few to say anything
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
        self.assertEqual(len(events), 7)  # of 9: two were recorded without
        self.assertTrue(all(any(event["keyframes"].values()) for event in events))
        self.assertEqual(len(self.store.events(class_name="鼹鼠", with_keyframes=True)), 1)

    def test_events_by_kind(self) -> None:
        """大怪 and 小怪 apart by where each was recorded, as the statistics tell them, whatever the type."""
        session = self.store.begin_session(INFO, 0.0)
        bear = self.store.record(settled(session, "白熊", 30, MoleOutcome.ESCAPED, slot=-3), keyframes=False)
        lion = self.store.record(settled(session, "狮子", 12, slot=-1), keyframes=False)  # a boss, no places known
        mouse = self.store.record(settled(session, "老鼠", 2, slot=0), keyframes=False)
        odd = self.store.record(settled(session, "老鼠", 5, slot=-2), keyframes=False)  # taken for a boss then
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
        with self.assertRaises(sqlite3.IntegrityError):  # uncertain needs a reason
            connection.execute(
                "INSERT INTO mole_events (session_id, slot, vote_share, votes, frames, outcome, clicks, t_appear,"
                " t_confirm, t_last_seen, t_decided, created_at) VALUES (1, 0, 1, '{}', 1, 'uncertain', 0, 0, 0, 0, 0, '')")
        with self.assertRaises(sqlite3.IntegrityError):  # killed needs its effect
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
        # a little more on average, as chance gives often enough: no trend
        self.assertEqual(forecast(self.BEFORE + [2, 3, 3, 4] * 6 + [3, 4, 4, 4, 3, 3])["trend"], "flat")

    def test_ranks(self) -> None:
        self.assertIsNone(rank_shift([], [1, 2]))
        self.assertEqual(rank_shift([1, 1], [1, 1, 1]), (0.0, 1.0))
        effect, p = rank_shift([5, 6, 7], [1, 2, 3])  # every one of the first above every one of the second
        self.assertEqual(effect, 1.0)
        self.assertAlmostEqual(p, 0.0809, places=4)  # scipy.stats.mannwhitneyu, asymptotic, with continuity
        effect, p = rank_shift([1, 2, 2, 3], [2, 3, 3, 4, 4])
        self.assertAlmostEqual(effect, -0.7, places=6)
        self.assertAlmostEqual(p, 0.0978, places=4)


class PiecesCase(unittest.TestCase):
    def test_a_session_cut_into_pieces(self) -> None:
        self.assertEqual([pieces(duration, 60) for duration in (0, 59, 60, 61, 85, 130)], [1, 1, 1, 1, 2, 2])
        self.assertEqual(pieces(3930, 600), 7)  # the last 330 s stay a piece of their own
        self.assertEqual(pieces(3610, 600), 6)  # the last 10 s join the piece before
        self.assertEqual(pieces(5000, 0), 1)  # one piece per session

    def test_the_width_picked_on_its_own(self) -> None:
        self.assertEqual(auto_width([440.6, 3930.0, 4451.7]), 300)  # 2 + 13 + 15 pieces
        self.assertEqual(auto_width([600.0]), 60)
        self.assertEqual(auto_width([60.0] * 31), 0)  # more sessions than pieces: one piece each
        self.assertEqual(auto_width([]), 60)

    def test_hours_of_the_day(self) -> None:
        start = datetime(2026, 12, 7, 6, 50, tzinfo=timezone(timedelta(hours=-7)))
        self.assertEqual(hours_covered(start, 1200), {6: 600.0, 7: 600.0})
        self.assertEqual(hours_covered(start.replace(hour=23), 3600), {23: 600.0, 0: 3000.0})
        self.assertEqual(hours_covered(start, 0), {})


class TrendCase(StoreCase):
    def session(self, t_start: float = 100.0, length: float = 130.0) -> int:
        """Small moles from just before the start to 75 s, a boss at 70 s; it ends after `length` s."""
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
        # 130 s: a minute, then the rest (the last 10 s are too short to stand alone)
        self.assertEqual([(b["session_id"], b["offset_s"], b["seconds"], b["hour"]) for b in trend["buckets"]],
                         [(session, 0.0, 60.0, None), (session, 60.0, 70.0, None)])
        # nothing was taken out of it (数据管理): tapping went on for as long as each piece is
        self.assertEqual([b["span_s"] for b in trend["buckets"]], [60.0, 70.0])
        self.assertEqual({b["span_s"] for b in self.store.trend(axis="hour")["buckets"]}, {None})
        started = datetime.fromisoformat(trend["buckets"][0]["start"])
        self.assertEqual(datetime.fromisoformat(trend["buckets"][1]["start"]) - started, timedelta(minutes=1))

        small, boss = trend["kinds"]
        self.assertEqual((small["key"], small["kind"], small["class_name"]), ("small", "small", None))
        first, second = small["cells"]
        # the one seen before the start is in the first piece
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
        self.assertEqual(self.store.trend()["width"], 60)  # picked on its own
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
        # the backend stopped while tapping: the session lasts till its last outcome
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
