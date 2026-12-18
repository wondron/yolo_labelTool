"""数据管理：把记录从 whack.db 移入回收站、移回，以及彻底丢弃；只删关键帧。"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from app.core import errors
from app.core.enums import MoleOutcome
from app.services.whack.cleanup import Cleanup, selection
from app.services.whack.store import WhackStore, local_time
from tests.test_whack_store import INFO, settled

LENGTH = 600.0  # 这里每个场次都持续了十分钟


class CleanupCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 清理 ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"
        self.store = WhackStore(self.directory)
        self.addCleanup(self.store.close)
        self.cleanup = Cleanup(self.store)

    def session(self, t_start: float, moles: list[tuple[float, int]], *, keyframes: bool = True,
                store: WhackStore | None = None, bonuses: tuple[float, ...] = (),
                balances: tuple[float, ...] = ()) -> int:
        """一个场次，及其地鼠首次出现的时间（场次开始后的秒数，打掉它所用的点击），以及钥匙（随机奖励）
        来的时间（场次开始后的秒数；倍率 100，宝库开出 5,000），以及读到余额的时间（场次开始后的秒数；
        余额曲线的点，第 n 笔是 9,000 − 100 n）。"""
        store = store or self.store
        session = store.begin_session(INFO, t_start)
        for at, taps in moles:
            store.record(settled(session, "老鼠", taps, at=t_start + at), keyframes=keyframes)
        for at in bonuses:
            store.bonus_reward(store.record_bonus(session, "钥匙奖励", t_start + at, 100), 5000, 50.0)
        for number, at in enumerate(balances):
            store.balance(session, t_start + at, 9000 - 100 * number)
        store.end_session(session, t_start + LENGTH)
        self.assertTrue(store.flush())
        self.assertIsNone(store.error)
        return session

    def started(self, session: int) -> datetime:
        row = next(row for row in self.store.sessions() if row["id"] == session)
        return local_time(row["started_at"])

    def later(self, session: int, **by: float) -> None:
        """场次比数据库所说的晚了那么多开始：这里一个接一个写入的场次
        否则都会在同一秒开始。"""
        moment = (self.started(session) + timedelta(**by)).isoformat(timespec="seconds")
        with closing(sqlite3.connect(self.store.path)) as connection, connection:
            connection.execute("UPDATE sessions SET started_at = ? WHERE id = ?", (moment, session))

    def stretch(self, session: int, first: float, last: float | None = None):
        """场次开始后从 `first` 到 `last` 秒之前首次出现的地鼠。"""
        start = self.started(session)
        return selection("range", start=start + timedelta(seconds=first),
                         end=None if last is None else start + timedelta(seconds=last))

    def tables(self) -> dict[str, list[tuple]]:
        """数据库的每一行（点击不带它们的 id：那些会重新分配）。"""
        with closing(sqlite3.connect(self.store.path)) as connection:
            return {
                "sessions": connection.execute("SELECT * FROM sessions ORDER BY id").fetchall(),
                "mole_events": connection.execute("SELECT * FROM mole_events ORDER BY id").fetchall(),
                "clicks": connection.execute(
                    "SELECT session_id, mole_id, n, slot, x, y, frame_seq, t_frame, t_sent, t_down, t_up, ok, error"
                    " FROM clicks ORDER BY mole_id, n").fetchall(),
                "purges": connection.execute(
                    "SELECT session_id, t_from, t_to, trash FROM purges ORDER BY session_id, t_from").fetchall(),
                "bonus_events": connection.execute("SELECT * FROM bonus_events ORDER BY id").fetchall(),
                "balance_samples": connection.execute(
                    "SELECT * FROM balance_samples ORDER BY session_id, t").fetchall(),
            }

    def balance_times(self, session: int, store: WhackStore | None = None) -> list[float]:
        """这个场次的余额曲线还有哪些点：场次开始后的秒数。"""
        curve = (store or self.store).balance_curve(session)
        return [] if curve is None else [point["t"] for point in curve["points"]]

    def bonus_ids(self, store: WhackStore | None = None) -> list[int]:
        with closing(sqlite3.connect((store or self.store).path)) as connection:
            return [row[0] for row in connection.execute("SELECT id FROM bonus_events ORDER BY id")]

    def pictures(self, root: Path | None = None) -> list[str]:
        root = root or self.directory / "keyframes"
        return sorted(path.relative_to(root).as_posix() for path in root.rglob("*.jpg"))

    def assertFails(self, code: str, call, *arguments) -> None:
        with self.assertRaises(errors.AppError) as raised:
            call(*arguments)
        self.assertEqual(raised.exception.code, code)


class SelectionCase(unittest.TestCase):
    def test_selections_that_make_no_sense(self) -> None:
        now = datetime(2026, 12, 8, 12, 0, 0)
        for arguments in (
            {"scope": "week"},
            {"scope": "sessions"},  # 哪些？
            {"scope": "sessions", "session_ids": [1], "start": now},
            {"scope": "range"},  # 从什么时候，或到什么时候？
            {"scope": "range", "start": now, "end": now},
            {"scope": "range", "start": now, "end": now - timedelta(seconds=1)},
            {"scope": "range", "start": now, "session_ids": [1]},
            {"scope": "all", "session_ids": [1]},
            {"scope": "all", "end": now},
        ):
            with self.subTest(arguments), self.assertRaises(errors.AppError) as raised:
                selection(**arguments)
            self.assertEqual(raised.exception.code, "VALIDATION_ERROR")

    def test_a_moment_without_a_zone_is_local_time(self) -> None:
        picked = selection("range", start=datetime(2026, 12, 8, 12, 0, 0), end=datetime(2026, 12, 8, 13, 0, 0))
        self.assertEqual(picked.start, datetime(2026, 12, 8, 12, 0, 0).astimezone())
        self.assertIsNotNone(picked.end.tzinfo)
        self.assertEqual(selection("sessions", session_ids=[3, 1, 3]).session_ids, (1, 3))


class PurgeCase(CleanupCase):
    def test_nothing_recorded_yet(self) -> None:
        overview = self.cleanup.overview()
        self.assertEqual((overview["sessions"], overview["trash"], overview["trash_bytes"]), ([], [], 0))
        self.assertEqual(overview["totals"], {"sessions": 0, "moles": 0, "clicks": 0, "keyframes": 0,
                                              "keyframe_bytes": 0, "db_bytes": 0, "first_at": None, "last_at": None})
        self.assertEqual(self.cleanup.preview(selection("all"))["moles"], 0)
        self.assertFails("VALIDATION_ERROR", self.cleanup.purge, selection("all"))
        self.assertEqual(self.cleanup.discard(), 0)
        self.assertFalse(self.directory.exists())  # 查看没有产生任何东西

    def test_a_session_goes_to_the_trash_and_comes_back(self) -> None:
        first = self.session(100.0, [(10, 3), (20, 2), (300, 4)], bonuses=(15.0, 500.0), balances=(1.0, 250.0, 590.0))
        second = self.session(1000.0, [(5, 1), (50, 2)], bonuses=(40.0,), balances=(2.0, 60.0))
        before, pictures, began = self.tables(), self.pictures(), self.started(first)
        self.assertEqual(len(before["balance_samples"]), 5)
        self.assertEqual(len(pictures), 15)  # 每种三张：它出现时、它最后被看到时、它的特效
        self.assertEqual(self.bonus_ids(), [1, 2, 3])

        entry = self.cleanup.purge(selection("sessions", session_ids=[first, 99]))  # 99：没有这个
        self.assertEqual((entry["scope"], entry["session_ids"], entry["whole_session_ids"]), ("sessions", [first], [first]))
        self.assertEqual((entry["moles"], entry["clicks"], entry["keyframes"], entry["left_behind"]), (3, 9, 9, 0))
        self.assertEqual((entry["start"], entry["end"], entry["problem"]), (None, None, None))
        self.assertEqual((local_time(entry["first_at"]), local_time(entry["last_at"])),
                         (began + timedelta(seconds=10), began + timedelta(seconds=300)))
        self.assertEqual([row["id"] for row in self.store.sessions()], [second])
        self.assertEqual(self.store.stats()["total_moles"], 2)
        self.assertEqual(self.store.events(session_id=first), [])
        self.assertEqual(self.bonus_ids(), [3])  # 钥匙随它的场次一起移出
        # 余额曲线也是：那一场的点都移出了，另一场的还在
        self.assertEqual([row[0] for row in self.tables()["balance_samples"]], [second, second])
        self.assertIsNone(self.store.balance_curve(first))
        self.assertEqual(self.balance_times(second), [2.0, 60.0])
        self.assertEqual({path.split("/")[0] for path in self.pictures()}, {str(second)})
        folder = self.directory / "trash" / entry["name"]
        self.assertEqual(len(self.pictures(folder / "keyframes")), 9)
        self.assertEqual(self.cleanup.entries(), [entry])
        self.assertGreater(entry["bytes"], (folder / "whack.db").stat().st_size)  # 图片也计入
        self.assertEqual(self.cleanup.highest_ids(), (first, 3, 2))

        restored, top = self.cleanup.restore(entry["name"])
        self.assertEqual((restored, top), (entry, (first, 3, 2)))
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)
        self.assertEqual(self.cleanup.entries(), [])
        self.assertFalse((self.directory / "trash").exists())
        self.assertEqual(self.store.keyframe(first, "1_appear.jpg").name, "1_appear.jpg")

    def test_a_stretch_of_time_leaves_the_session_with_less(self) -> None:
        session = self.session(100.0, [(10, 3), (130, 2), (200, 5), (400, 1)], bonuses=(125.0, 350.0),
                               balances=(5.0, 119.5, 120.0, 250.0, 299.5, 300.0, 590.0))
        before, pictures = self.tables(), self.pictures()
        picked = self.stretch(session, 120, 300)

        preview = self.cleanup.preview(picked)
        self.assertEqual(preview["parts"], [{"session_id": session, "started_at": before["sessions"][0][1],
                                             "whole": False, "moles": 2, "clicks": 7, "keyframes": 6, "seconds": 180.0}])
        self.assertEqual((preview["sessions"], preview["whole_sessions"], preview["moles"], preview["clicks"],
                          preview["keyframes"], preview["seconds"]), (1, 0, 2, 7, 6, 180.0))
        self.assertEqual(self.tables(), before)  # 查看没有改变任何东西

        entry = self.cleanup.purge(picked)
        self.assertEqual((entry["scope"], entry["session_ids"], entry["whole_session_ids"]), ("range", [session], []))
        self.assertEqual((entry["moles"], entry["clicks"], entry["keyframes"]), (2, 7, 6))
        self.assertEqual((local_time(entry["start"]), local_time(entry["end"])), (picked.start, picked.end))
        [row] = self.store.sessions()
        self.assertEqual((row["moles"], row["clicks"], row["lasted_s"], row["purged_s"]), (2, 4, 600.0, 180.0))
        self.assertEqual([event["id"] for event in self.store.events()], [4, 1])
        self.assertEqual(self.bonus_ids(), [2])  # 这一段里来的钥匙也移出了，之后的那把还在
        # 这一段里读到的余额也移出了（从 120 秒起，到 300 秒之前），前后的还在
        self.assertEqual(self.balance_times(session), [5.0, 119.5, 300.0, 590.0])
        # 这一场的盈亏还是按剩下的第一笔和最后一笔算，移出的那一段不算点了多久
        [gain] = self.store.gains()
        self.assertEqual((gain["start"], gain["end"], gain["lasted_s"], gain["purged_s"]), (9000, 8400, 600.0, 180.0))
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 400.0, entry["name"])])
        self.assertEqual(self.pictures(), [f"{session}/{mole}_{kind}.jpg" for mole in (1, 4)
                                           for kind in ("appear", "effect", "last")])
        # 这一段不再算作点击所用的时间：每分钟的数值保持正确
        self.assertEqual(self.store.stats()["summary"]["seconds"], 420.0)
        self.assertEqual(self.store.stats(session_id=session)["summary"]["seconds"], 420.0)
        trend = self.store.trend(width=60)
        self.assertEqual([bucket["seconds"] for bucket in trend["buckets"]], [60, 60, 0, 0, 0, 60, 60, 60, 60, 60])
        self.assertEqual({bucket["span_s"] for bucket in trend["buckets"]}, {60.0})  # 和它们原来一样长
        self.assertEqual([(bucket["span_s"], bucket["seconds"]) for bucket in self.store.trend(width=0)["buckets"]],
                         [(600.0, 420.0)])
        self.assertEqual([cell["moles"] for cell in trend["kinds"][0]["cells"]], [1, 0, 0, 0, 0, 0, 1, 0, 0, 0])
        self.assertAlmostEqual(sum(bucket["seconds"] for bucket in self.store.trend(axis="hour")["buckets"]), 420.0,
                               delta=0.2)

        self.cleanup.restore(entry["name"])
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)
        self.assertEqual(self.store.stats()["summary"]["seconds"], 600.0)
        self.assertEqual(self.store.sessions()[0]["purged_s"], 0.0)

    def test_a_stretch_that_leaves_no_mole_takes_the_session(self) -> None:
        first = self.session(100.0, [(10, 3), (20, 2)])
        second = self.session(1000.0, [(5, 1)])
        empty = self.session(2000.0, [])  # 开始后立即停止
        self.later(second, hours=2)
        self.later(empty, hours=4)
        before = self.tables()

        entry = self.cleanup.purge(self.stretch(first, 0, 60))  # 十分钟中的第一分钟：它所有的
        self.assertEqual((entry["session_ids"], entry["whole_session_ids"]), ([first], [first]))
        self.assertEqual([row["id"] for row in self.store.sessions()], [empty, second])
        self.assertEqual(self.tables()["purges"], [])

        # 没有结束：从那时起，没有地鼠的场次在它开始于这一段时被移出
        self.assertEqual(self.cleanup.preview(self.stretch(second, 6))["sessions"], 1)
        rest = self.cleanup.purge(self.stretch(second, 0))
        self.assertEqual((rest["session_ids"], rest["whole_session_ids"], rest["moles"]), ([second, empty], [second, empty], 1))
        self.assertIsNone(rest["end"])
        self.assertEqual(self.store.sessions(), [])

        self.cleanup.restore(rest["name"])
        self.cleanup.restore(entry["name"])
        self.assertEqual(self.tables(), before)

    def test_a_mole_that_was_up_when_the_session_began(self) -> None:
        """它在场次的时钟开始之前就首次出现了：它属于场次的开始。"""
        session = self.store.begin_session(INFO, 100.0)
        self.store.record(settled(session, "小狗", 0, MoleOutcome.UNCERTAIN, reason="started_midway", at=97.5),
                          keyframes=True)
        self.store.record(settled(session, "老鼠", 3, at=130.0), keyframes=True)
        self.store.end_session(session, 100.0 + LENGTH)
        self.assertTrue(self.store.flush())
        before = self.tables()

        # 从场次开始起，像页面填入这一段那样：全部，场次整个移出
        self.assertEqual(self.cleanup.preview(self.stretch(session, 0, LENGTH + 1))["parts"][0]["whole"], True)
        self.assertEqual(self.cleanup.preview(self.stretch(session, 0, 20))["moles"], 1)  # 最初几秒：它
        self.assertEqual(self.cleanup.preview(self.stretch(session, 1))["moles"], 1)  # 一秒之后：不再是
        self.assertEqual(self.cleanup.preview(self.stretch(session, -60, 0))["sessions"], 0)  # 之前的一分钟：没有

        entry = self.cleanup.purge(self.stretch(session, 0, 20))
        self.assertEqual((entry["moles"], entry["whole_session_ids"]), (1, []))
        self.assertEqual([event["class_name"] for event in self.store.events()], ["老鼠"])
        self.assertEqual(self.tables()["purges"], [(session, 100.0, 120.0, entry["name"])])
        self.cleanup.restore(entry["name"])
        self.assertEqual(self.tables(), before)

    def test_nothing_in_the_stretch(self) -> None:
        session = self.session(100.0, [(10, 3)])
        before = self.tables()
        for picked in (self.stretch(session, 3600), self.stretch(session, 30, 90), selection("sessions", session_ids=[99])):
            self.assertEqual(self.cleanup.preview(picked)["sessions"], 0)
            self.assertFails("VALIDATION_ERROR", self.cleanup.purge, picked)
        self.assertEqual(self.tables(), before)
        self.assertFalse((self.directory / "trash").exists())

    def test_stretches_that_overlap(self) -> None:
        session = self.session(100.0, [(10, 1), (130, 2), (250, 3), (400, 4)])
        before = self.tables()
        one = self.cleanup.purge(self.stretch(session, 120, 240))
        two = self.cleanup.purge(self.stretch(session, 180, 300))  # 它的一分钟已经不在了
        self.assertNotEqual(one["name"], two["name"])  # 在同一秒，但仍然是两个条目
        self.assertEqual((one["moles"], two["moles"]), (1, 1))
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 340.0, one["name"]), (session, 340.0, 400.0, two["name"])])
        self.assertEqual(self.store.stats()["summary"]["seconds"], 420.0)
        self.assertEqual([entry["name"] for entry in self.cleanup.entries()], [two["name"], one["name"]])

        self.cleanup.restore(one["name"])  # 每个都会归还它占用的时间，顺序任意
        self.assertEqual(self.tables()["purges"], [(session, 340.0, 400.0, two["name"])])
        self.assertEqual(self.store.stats()["summary"]["seconds"], 540.0)
        self.cleanup.restore(two["name"])
        self.assertEqual(self.tables(), before)

    def test_a_part_waits_for_its_session(self) -> None:
        session = self.session(100.0, [(10, 3), (130, 2), (400, 1)], bonuses=(125.0, 500.0))
        before, pictures = self.tables(), self.pictures()
        part = self.cleanup.purge(self.stretch(session, 120, 300))
        whole = self.cleanup.purge(selection("sessions", session_ids=[session]))
        self.assertEqual((whole["moles"], whole["whole_session_ids"]), (2, [session]))
        self.assertEqual(self.tables()["purges"], [])  # 这一段随它的场次一起移出

        self.assertFails("WHACK_DATA_CONFLICT", self.cleanup.restore, part["name"])
        self.assertEqual(len(self.cleanup.entries()), 2)
        self.assertEqual(self.store.sessions(), [])

        self.cleanup.restore(whole["name"])
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 400.0, part["name"])])
        self.cleanup.restore(part["name"])
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)

    def test_gone_for_good(self) -> None:
        session = self.session(100.0, [(10, 3), (130, 2), (400, 1)])
        entry = self.cleanup.purge(self.stretch(session, 120, 300))
        self.assertEqual(self.cleanup.discard(entry["name"]), 1)
        self.assertEqual(self.cleanup.entries(), [])
        self.assertFalse((self.directory / "trash").exists())
        # 这一段继续不计入点击所用的时间
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 400.0, None)])
        self.assertEqual(self.store.stats()["summary"]["seconds"], 420.0)
        self.assertFails("WHACK_TRASH_NOT_FOUND", self.cleanup.restore, entry["name"])
        self.assertFails("WHACK_TRASH_NOT_FOUND", self.cleanup.discard, entry["name"])

        self.cleanup.purge(selection("all"))
        self.session(1000.0, [(5, 1)])
        self.cleanup.purge(selection("all"))
        self.assertEqual(self.cleanup.overview()["totals"]["moles"], 0)
        self.assertEqual(self.cleanup.discard(), 2)  # 一次全部
        self.assertEqual(self.pictures(self.directory), [])

    def test_names_that_are_no_entries(self) -> None:
        self.session(100.0, [(10, 3)])
        self.cleanup.purge(selection("all"))
        for name in ("", ".", "..", "../数据", "a/b", "a\\b", "20260101-000000", "x" * 65):
            with self.subTest(name):
                self.assertFails("WHACK_TRASH_NOT_FOUND", self.cleanup.restore, name)
                self.assertFails("WHACK_TRASH_NOT_FOUND", self.cleanup.discard, name)
        self.assertEqual(len(self.cleanup.entries()), 1)

    def test_what_the_page_shows(self) -> None:
        first = self.session(100.0, [(10, 3), (20, 2)])
        second = self.session(1000.0, [(5, 1)], keyframes=False)
        self.later(second, hours=1)
        overview = self.cleanup.overview()
        rows = overview["sessions"]
        self.assertEqual([(row["id"], row["moles"], row["clicks"], row["keyframes"]) for row in rows],
                         [(second, 1, 1, 0), (first, 2, 5, 6)])
        self.assertEqual((rows[0]["keyframe_bytes"], rows[1]["keyframe_bytes"] > 0), (0, True))
        self.assertEqual(local_time(rows[1]["until"]), self.started(first) + timedelta(seconds=LENGTH))
        totals = overview["totals"]
        self.assertEqual((totals["sessions"], totals["moles"], totals["clicks"], totals["keyframes"]), (2, 3, 6, 6))
        self.assertEqual(totals["keyframe_bytes"], rows[1]["keyframe_bytes"])
        self.assertGreater(totals["db_bytes"], 0)
        self.assertEqual((local_time(totals["first_at"]), local_time(totals["last_at"])),
                         (self.started(first), self.started(second) + timedelta(seconds=LENGTH)))

        entry = self.cleanup.purge(selection("sessions", session_ids=[first]))
        overview = self.cleanup.overview()
        self.assertEqual((overview["trash"], overview["trash_bytes"]), ([entry], entry["bytes"]))
        self.assertEqual((overview["totals"]["keyframes"], overview["totals"]["keyframe_bytes"]), (0, 0))

    def test_an_entry_without_its_note(self) -> None:
        self.session(100.0, [(10, 3)])
        entry = self.cleanup.purge(selection("all"))
        note = self.directory / "trash" / entry["name"] / "info.json"
        for damage in (note.unlink, lambda: note.write_text("{", encoding="utf-8"),
                       lambda: note.write_text('{"name": "elsewhere"}', encoding="utf-8")):
            damage()
            [listed] = self.cleanup.entries()
            self.assertEqual(listed["scope"], "unknown")  # 没人再知道要求的是什么
            self.assertEqual({key: listed[key] for key in ("name", "session_ids", "whole_session_ids", "moles",
                                                           "clicks", "keyframes", "bytes", "first_at", "last_at")},
                             {key: entry[key] for key in ("name", "session_ids", "whole_session_ids", "moles",
                                                          "clicks", "keyframes", "bytes", "first_at", "last_at")})
            self.assertEqual(self.cleanup.entries(), [listed])  # 再次记下
        self.cleanup.restore(entry["name"])
        self.assertEqual(self.store.stats()["total_moles"], 1)


class IdsCase(CleanupCase):
    def restarted(self) -> tuple[WhackStore, Cleanup]:
        self.store.close()
        store = WhackStore(self.directory)
        self.addCleanup(store.close)
        return store, Cleanup(store)

    def test_ids_are_not_used_twice(self) -> None:
        first = self.session(100.0, [(10, 3), (20, 2)])
        entry = self.cleanup.purge(selection("all"))
        self.assertEqual(self.store.sessions(), [])
        second = self.session(1000.0, [(5, 1)])  # 同一进程继续计数
        self.assertEqual(second, first + 1)
        self.assertEqual([event["id"] for event in self.store.events()], [3])
        self.cleanup.discard(entry["name"])
        self.cleanup.discard(self.cleanup.purge(selection("all"))["name"])

        store, _ = self.restarted()  # 重启之后数据库也记得，回收站空不空都一样
        third = self.session(5000.0, [(1, 1)], store=store)
        self.assertEqual(third, second + 1)
        self.assertEqual([event["id"] for event in store.events()], [4])

    def test_ids_go_past_those_in_the_trash(self) -> None:
        """即使数据库被手工丢弃：回收站里的内容仍能恢复。"""
        first = self.session(100.0, [(10, 3), (20, 2)], bonuses=(15.0, 30.0))
        entry = self.cleanup.purge(selection("all"))
        self.store.close()
        for path in self.directory.glob("whack.db*"):
            path.unlink()
        store, cleanup = self.restarted()
        second = self.session(1000.0, [(5, 1)], store=store, bonuses=(10.0,))
        self.assertEqual(second, first + 1)
        self.assertEqual([event["id"] for event in store.events()], [3])
        self.assertEqual(self.bonus_ids(store), [3])
        cleanup.restore(entry["name"])
        self.assertEqual([event["id"] for event in store.events()], [3, 2, 1])
        self.assertEqual([row["id"] for row in store.sessions()], [second, first])
        self.assertEqual(self.bonus_ids(store), [1, 2, 3])

    def test_an_entry_from_before_bonuses(self) -> None:
        """有随机奖励记录之前移出的条目没有它们的表：照样数得出 id，也照样能恢复。"""
        first = self.session(100.0, [(10, 3), (20, 2)])
        before = self.tables()
        entry = self.cleanup.purge(selection("all"))
        with closing(sqlite3.connect(self.directory / "trash" / entry["name"] / "whack.db")) as old, old:
            old.execute("DROP TABLE bonus_events")
        self.assertEqual(self.cleanup.highest_ids(), (first, 2, 0))
        _, top = self.cleanup.restore(entry["name"])
        self.assertEqual(top, (first, 2, 0))
        self.assertEqual(self.tables(), before)

    def test_an_entry_from_before_the_balance_curve(self) -> None:
        """有余额曲线之前移出的条目没有 balance_samples：照样能恢复，之后存下的余额不受影响。"""
        first = self.session(100.0, [(10, 3), (20, 2)])
        before = self.tables()
        entry = self.cleanup.purge(selection("all"))
        with closing(sqlite3.connect(self.directory / "trash" / entry["name"] / "whack.db")) as old, old:
            old.execute("DROP TABLE balance_samples")
        self.assertEqual(self.cleanup.entries()[0]["moles"], 2)
        self.cleanup.restore(entry["name"])
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.balance_times(first), [])

    def test_a_database_from_before_the_balance_curve(self) -> None:
        """旧版本写出的数据库没有 balance_samples：重启后照样能移出、恢复。"""
        first = self.session(100.0, [(10, 3), (20, 2)])
        self.store.close()
        with closing(sqlite3.connect(self.directory / "whack.db")) as old, old:
            old.execute("DROP TABLE balance_samples")
        store, cleanup = self.restarted()
        entry = cleanup.purge(selection("all"))
        self.assertEqual(store.sessions(), [])
        cleanup.restore(entry["name"])
        self.assertEqual([row["id"] for row in store.sessions()], [first])

    def test_the_balance_of_a_part_waits_for_its_session(self) -> None:
        """先移出一段，再把剩下的整场移出并彻底删除：那一段里的余额没有场次可回。"""
        session = self.session(100.0, [(10, 3), (130, 2)], balances=(5.0, 140.0))
        part = self.cleanup.purge(self.stretch(session, 120, 300))
        whole = self.cleanup.purge(selection("all"))
        self.cleanup.discard(whole["name"])
        self.assertFails("WHACK_DATA_CONFLICT", self.cleanup.restore, part["name"])
        self.assertEqual(self.tables()["balance_samples"], [])

    def test_what_does_not_fit_stays_in_the_trash(self) -> None:
        """来自别处的条目，其 id 在这里对应其他记录。"""
        first = self.session(100.0, [(10, 3)])
        entry = self.cleanup.purge(selection("all"))
        self.store.close()
        aside = self.directory.parent / "aside"
        shutil.move(self.directory / "trash", aside)
        for path in self.directory.glob("whack.db*"):
            path.unlink()
        store, cleanup = self.restarted()
        other = self.session(7.0, [(1, 2)], keyframes=False, store=store)
        self.assertEqual(other, first)  # 没有东西告诉它那些被另行保存的 id
        shutil.move(aside, self.directory / "trash")

        with self.assertRaises(errors.AppError) as raised:
            cleanup.restore(entry["name"])
        self.assertEqual(raised.exception.code, "WHACK_DATA_CONFLICT")
        self.assertEqual([item["name"] for item in cleanup.entries()], [entry["name"]])
        self.assertEqual([(event["id"], event["clicks"]) for event in store.events()], [(1, 2)])
        self.assertEqual(len(self.pictures(self.directory / "trash")), 3)

    def test_bringing_back_twice_does_not_double(self) -> None:
        """行已恢复之后、条目被移除之前，后端停止了。"""
        self.session(100.0, [(10, 3), (130, 2)], balances=(1.0, 200.0))
        before, pictures = self.tables(), self.pictures()
        entry = self.cleanup.purge(selection("all"))
        folder = self.directory / "trash" / entry["name"]
        copy = self.directory.parent / "copy"
        shutil.copytree(folder, copy)
        self.cleanup.restore(entry["name"])
        shutil.copytree(copy, folder)
        self.assertEqual(len(self.cleanup.entries()), 1)
        self.cleanup.restore(entry["name"])
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)
        self.assertEqual(self.cleanup.entries(), [])

    def test_an_entry_whose_rows_never_left(self) -> None:
        """行被复制进条目之后、它们被删除之前，后端停止了。"""
        self.session(100.0, [(10, 3), (130, 2)])
        before, pictures = self.tables(), self.pictures()
        entry = self.cleanup.purge(selection("all"))
        folder = self.directory / "trash" / entry["name"]
        copy = self.directory.parent / "copy"
        shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("keyframes", "info.json"))
        self.cleanup.restore(entry["name"])
        shutil.copytree(copy, folder)  # 行在两个地方都有，图片仍在原来的位置
        [listed] = self.cleanup.entries()
        self.assertEqual((listed["scope"], listed["moles"], listed["keyframes"]), ("unknown", 2, 0))
        self.assertEqual(self.cleanup.discard(listed["name"]), 1)  # 丢弃：什么都没丢
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)

    def test_a_late_record_of_a_session_that_is_gone(self) -> None:
        session = self.session(100.0, [(10, 3)])
        entry = self.cleanup.purge(selection("all"))
        self.store.forget_sessions(entry["whole_session_ids"])  # 像引擎那样
        self.store.record(settled(session, "老鼠", 2, at=130.0), keyframes=True)
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        self.assertEqual(self.store.events(), [])
        self.assertEqual(self.pictures(), [])
        self.cleanup.restore(entry["name"])
        self.store.recall_sessions(entry["session_ids"])
        self.store.record(settled(session, "老鼠", 2, at=140.0), keyframes=False)
        self.assertTrue(self.store.flush())
        self.assertEqual([event["id"] for event in self.store.events()], [3, 1])


class KeyframesCase(CleanupCase):
    """只删关键帧：图片和指向它们的路径没了，记录一样不少，也不进回收站。"""

    def folder(self, session: int) -> Path:
        return self.directory / "keyframes" / str(session)

    def rows_but_pictures(self) -> dict[str, list[tuple]]:
        """数据库的每一行，动物的三个关键帧路径不算。"""
        tables = self.tables()
        with closing(sqlite3.connect(self.store.path)) as connection:
            names = [row[1] for row in connection.execute("PRAGMA table_info(mole_events)")]
        paths = {index for index, name in enumerate(names) if name.startswith("keyframe_")}
        self.assertEqual(len(paths), 3)
        tables["mole_events"] = [tuple(value for index, value in enumerate(row) if index not in paths)
                                 for row in tables["mole_events"]]
        return tables

    def test_the_pictures_go_and_the_records_stay(self) -> None:
        first = self.session(100.0, [(10, 3), (20, 2), (300, 4)], bonuses=(15.0,), balances=(1.0, 250.0))
        second = self.session(1000.0, [(5, 1), (50, 2)])
        self.store.record(settled(first, "小狗", 0, MoleOutcome.UNCERTAIN, reason="vanished_early", at=150.0),
                          keyframes=True)
        self.assertTrue(self.store.flush())
        self.assertEqual(len(self.store.uncertain_keyframes()), 1)
        before, stats = self.rows_but_pictures(), self.store.stats()
        size = sum(path.stat().st_size for path in self.folder(first).iterdir())

        done = self.cleanup.drop_keyframes([first, 99])  # 99：没有这一次
        self.assertEqual(done, {"session_ids": [first], "moles": 4, "keyframes": 11, "bytes": size, "left_behind": 0})
        self.assertEqual(self.rows_but_pictures(), before)  # 记录一样不少，统计也一样
        self.assertEqual(self.store.stats(), stats)
        self.assertFalse(self.folder(first).exists())
        self.assertEqual({path.split("/")[0] for path in self.pictures()}, {str(second)})
        self.assertEqual([event["keyframes"] for event in self.store.events(session_id=first)],
                         [{"appear": None, "last": None, "effect": None}] * 4)
        self.assertEqual(len(self.store.events(session_id=second, with_keyframes=True)), 2)
        self.assertEqual(self.store.uncertain_keyframes(), [])  # 也不能再从记录里放进保存位置
        self.assertFails("KEYFRAME_NOT_FOUND", self.store.keyframe, first, "1_appear.jpg")
        overview = self.cleanup.overview()
        self.assertEqual({row["id"]: row["keyframes"] for row in overview["sessions"]}, {first: 0, second: 6})
        self.assertEqual(overview["trash"], [])  # 不进回收站
        self.assertFalse((self.directory / "trash").exists())

        # 已经没有了：再删一次什么也不做
        self.assertFails("VALIDATION_ERROR", self.cleanup.drop_keyframes, [first])
        self.assertEqual(self.rows_but_pictures(), before)

    def test_nothing_to_delete(self) -> None:
        self.assertFails("VALIDATION_ERROR", self.cleanup.drop_keyframes, [1])
        self.assertFalse(self.directory.exists())  # 还没有记录：什么也没产生
        plain = self.session(100.0, [(10, 3)], keyframes=False)
        before = self.tables()
        for ids in ([], [plain], [plain, 99], [99]):
            with self.subTest(ids=ids):
                self.assertFails("VALIDATION_ERROR", self.cleanup.drop_keyframes, ids)
        self.assertEqual(self.tables(), before)

    def test_pictures_the_records_do_not_know_go_too(self) -> None:
        """场次的关键帧文件夹整个清空：库里没记着的图片（比如以前清理时正被占用、留下来的）也删掉。"""
        session = self.session(100.0, [(10, 3)])
        stray = self.folder(session) / "7_last.jpg"
        stray.write_bytes(b"\xff\xd8 not ours")
        done = self.cleanup.drop_keyframes([session])
        self.assertEqual((done["moles"], done["keyframes"], done["left_behind"]), (1, 4, 0))
        self.assertFalse(self.folder(session).exists())

    def test_a_picture_in_use_stays_behind(self) -> None:
        session = self.session(100.0, [(10, 3), (20, 2)])
        busy = self.folder(session) / "2_last.jpg"
        size = busy.stat().st_size
        remove = os.remove

        def held(path) -> None:
            if Path(path) == busy:
                raise PermissionError(13, "另一个程序正在使用此文件", str(path))
            remove(path)

        with mock.patch("app.services.whack.cleanup.os.remove", side_effect=held):
            done = self.cleanup.drop_keyframes([session])
        self.assertEqual((done["moles"], done["keyframes"], done["left_behind"]), (2, 5, 1))
        self.assertEqual(self.pictures(), [f"{session}/2_last.jpg"])  # 留在原处
        self.assertEqual([event["keyframes"]["last"] for event in self.store.events()], [None, None])  # 路径照样清空
        self.assertEqual(self.cleanup.overview()["sessions"][0]["keyframes"], 1)  # 页面上看得到它还在
        # 不再被占用时，再删一次就删掉了
        self.assertEqual(self.cleanup.drop_keyframes([session]),
                         {"session_ids": [session], "moles": 0, "keyframes": 1, "bytes": size, "left_behind": 0})
        self.assertFalse(self.folder(session).exists())

    def test_the_trash_keeps_its_pictures(self) -> None:
        """回收站里那一段的关键帧不动：恢复以后，那几只又带着它们的图片回来，别的还是没有。"""
        session = self.session(100.0, [(10, 3), (130, 2), (200, 5), (400, 1)])
        entry = self.cleanup.purge(self.stretch(session, 120, 300))  # 第 2、3 只进回收站
        self.assertEqual(self.cleanup.drop_keyframes([session])["moles"], 2)
        self.assertEqual(self.pictures(), [])
        [listed] = self.cleanup.entries()
        self.assertEqual(listed["keyframes"], 6)
        self.cleanup.restore(entry["name"])
        self.assertEqual([(event["id"], event["keyframes"]["appear"] is not None) for event in self.store.events()],
                         [(4, False), (3, True), (2, True), (1, False)])
        self.assertEqual(self.pictures(), [f"{session}/{mole}_{kind}.jpg" for mole in (2, 3)
                                           for kind in ("appear", "effect", "last")])
        self.assertEqual(self.store.keyframe(session, "2_appear.jpg").name, "2_appear.jpg")

    def test_late_records_come_without_pictures(self) -> None:
        """刚结束的那一次还会交出迟到的结果（在等奖励的大怪）：删了它的关键帧以后照常记下，只是不再存图片；
        选了它、但没有可删的也一样。还没开始的那一次不受影响，开始以后照常存。"""
        first = self.session(100.0, [(10, 3)])
        second = self.session(1000.0, [(5, 1)], keyframes=False)
        self.cleanup.drop_keyframes([first, second + 1])  # second + 1：还没开始
        self.assertFails("VALIDATION_ERROR", self.cleanup.drop_keyframes, [second])
        third = self.session(2000.0, [(5, 1)])
        self.assertEqual(third, second + 1)
        for session, t_start in ((first, 100.0), (second, 1000.0), (third, 2000.0)):
            self.store.record(settled(session, "老鼠", 2, at=t_start + 30.0), keyframes=True)
        self.assertTrue(self.store.flush())
        self.assertIsNone(self.store.error)
        self.assertEqual([len(self.store.events(session_id=session)) for session in (first, second, third)],
                         [2, 2, 2])  # 记录一样不少
        self.assertEqual([len(self.store.events(session_id=session, with_keyframes=True))
                          for session in (first, second, third)], [0, 0, 2])
        self.assertEqual({path.split("/")[0] for path in self.pictures()}, {str(third)})


if __name__ == "__main__":
    unittest.main()
