"""数据管理: records taken out of whack.db into the trash, brought back, and thrown away for good."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from app.core import errors
from app.core.enums import MoleOutcome
from app.services.whack.cleanup import Cleanup, selection
from app.services.whack.store import WhackStore, local_time
from tests.test_whack_store import INFO, settled

LENGTH = 600.0  # every session here went on for ten minutes


class CleanupCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 清理 ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"
        self.store = WhackStore(self.directory)
        self.addCleanup(self.store.close)
        self.cleanup = Cleanup(self.store)

    def session(self, t_start: float, moles: list[tuple[float, int]], *, keyframes: bool = True,
                store: WhackStore | None = None) -> int:
        """A session whose moles were first seen (seconds after its start, taps that knocked it out)."""
        store = store or self.store
        session = store.begin_session(INFO, t_start)
        for at, taps in moles:
            store.record(settled(session, "老鼠", taps, at=t_start + at), keyframes=keyframes)
        store.end_session(session, t_start + LENGTH)
        self.assertTrue(store.flush())
        self.assertIsNone(store.error)
        return session

    def started(self, session: int) -> datetime:
        row = next(row for row in self.store.sessions() if row["id"] == session)
        return local_time(row["started_at"])

    def later(self, session: int, **by: float) -> None:
        """The session began that much later than the database says: sessions written one after the other
        here would else all have begun in the same second."""
        moment = (self.started(session) + timedelta(**by)).isoformat(timespec="seconds")
        with closing(sqlite3.connect(self.store.path)) as connection, connection:
            connection.execute("UPDATE sessions SET started_at = ? WHERE id = ?", (moment, session))

    def stretch(self, session: int, first: float, last: float | None = None):
        """The moles first seen from `first` to before `last` seconds after the session began."""
        start = self.started(session)
        return selection("range", start=start + timedelta(seconds=first),
                         end=None if last is None else start + timedelta(seconds=last))

    def tables(self) -> dict[str, list[tuple]]:
        """Every row of the database (the taps without their ids: those are given anew)."""
        with closing(sqlite3.connect(self.store.path)) as connection:
            return {
                "sessions": connection.execute("SELECT * FROM sessions ORDER BY id").fetchall(),
                "mole_events": connection.execute("SELECT * FROM mole_events ORDER BY id").fetchall(),
                "clicks": connection.execute(
                    "SELECT session_id, mole_id, n, slot, x, y, frame_seq, t_frame, t_sent, t_down, t_up, ok, error"
                    " FROM clicks ORDER BY mole_id, n").fetchall(),
                "purges": connection.execute(
                    "SELECT session_id, t_from, t_to, trash FROM purges ORDER BY session_id, t_from").fetchall(),
            }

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
            {"scope": "sessions"},  # which ones?
            {"scope": "sessions", "session_ids": [1], "start": now},
            {"scope": "range"},  # from when, or till when?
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
        self.assertFalse(self.directory.exists())  # looking made nothing

    def test_a_session_goes_to_the_trash_and_comes_back(self) -> None:
        first = self.session(100.0, [(10, 3), (20, 2), (300, 4)])
        second = self.session(1000.0, [(5, 1), (50, 2)])
        before, pictures, began = self.tables(), self.pictures(), self.started(first)
        self.assertEqual(len(pictures), 15)  # three of each: as it came up, as it was last seen, its effect

        entry = self.cleanup.purge(selection("sessions", session_ids=[first, 99]))  # 99: there is none
        self.assertEqual((entry["scope"], entry["session_ids"], entry["whole_session_ids"]), ("sessions", [first], [first]))
        self.assertEqual((entry["moles"], entry["clicks"], entry["keyframes"], entry["left_behind"]), (3, 9, 9, 0))
        self.assertEqual((entry["start"], entry["end"], entry["problem"]), (None, None, None))
        self.assertEqual((local_time(entry["first_at"]), local_time(entry["last_at"])),
                         (began + timedelta(seconds=10), began + timedelta(seconds=300)))
        self.assertEqual([row["id"] for row in self.store.sessions()], [second])
        self.assertEqual(self.store.stats()["total_moles"], 2)
        self.assertEqual(self.store.events(session_id=first), [])
        self.assertEqual({path.split("/")[0] for path in self.pictures()}, {str(second)})
        folder = self.directory / "trash" / entry["name"]
        self.assertEqual(len(self.pictures(folder / "keyframes")), 9)
        self.assertEqual(self.cleanup.entries(), [entry])
        self.assertGreater(entry["bytes"], (folder / "whack.db").stat().st_size)  # the pictures count too

        restored, top = self.cleanup.restore(entry["name"])
        self.assertEqual((restored, top), (entry, (first, 3)))
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)
        self.assertEqual(self.cleanup.entries(), [])
        self.assertFalse((self.directory / "trash").exists())
        self.assertEqual(self.store.keyframe(first, "1_appear.jpg").name, "1_appear.jpg")

    def test_a_stretch_of_time_leaves_the_session_with_less(self) -> None:
        session = self.session(100.0, [(10, 3), (130, 2), (200, 5), (400, 1)])
        before, pictures = self.tables(), self.pictures()
        picked = self.stretch(session, 120, 300)

        preview = self.cleanup.preview(picked)
        self.assertEqual(preview["parts"], [{"session_id": session, "started_at": before["sessions"][0][1],
                                             "whole": False, "moles": 2, "clicks": 7, "keyframes": 6, "seconds": 180.0}])
        self.assertEqual((preview["sessions"], preview["whole_sessions"], preview["moles"], preview["clicks"],
                          preview["keyframes"], preview["seconds"]), (1, 0, 2, 7, 6, 180.0))
        self.assertEqual(self.tables(), before)  # looking changed nothing

        entry = self.cleanup.purge(picked)
        self.assertEqual((entry["scope"], entry["session_ids"], entry["whole_session_ids"]), ("range", [session], []))
        self.assertEqual((entry["moles"], entry["clicks"], entry["keyframes"]), (2, 7, 6))
        self.assertEqual((local_time(entry["start"]), local_time(entry["end"])), (picked.start, picked.end))
        [row] = self.store.sessions()
        self.assertEqual((row["moles"], row["clicks"], row["lasted_s"], row["purged_s"]), (2, 4, 600.0, 180.0))
        self.assertEqual([event["id"] for event in self.store.events()], [4, 1])
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 400.0, entry["name"])])
        self.assertEqual(self.pictures(), [f"{session}/{mole}_{kind}.jpg" for mole in (1, 4)
                                           for kind in ("appear", "effect", "last")])
        # the stretch no longer counts as time spent tapping: per minute stays right
        self.assertEqual(self.store.stats()["summary"]["seconds"], 420.0)
        self.assertEqual(self.store.stats(session_id=session)["summary"]["seconds"], 420.0)
        trend = self.store.trend(width=60)
        self.assertEqual([bucket["seconds"] for bucket in trend["buckets"]], [60, 60, 0, 0, 0, 60, 60, 60, 60, 60])
        self.assertEqual({bucket["span_s"] for bucket in trend["buckets"]}, {60.0})  # as long as they were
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
        empty = self.session(2000.0, [])  # started and stopped at once
        self.later(second, hours=2)
        self.later(empty, hours=4)
        before = self.tables()

        entry = self.cleanup.purge(self.stretch(first, 0, 60))  # the first minute of ten: all it had
        self.assertEqual((entry["session_ids"], entry["whole_session_ids"]), ([first], [first]))
        self.assertEqual([row["id"] for row in self.store.sessions()], [empty, second])
        self.assertEqual(self.tables()["purges"], [])

        # with no end: from then on, and a session without a mole goes when it began in the stretch
        self.assertEqual(self.cleanup.preview(self.stretch(second, 6))["sessions"], 1)
        rest = self.cleanup.purge(self.stretch(second, 0))
        self.assertEqual((rest["session_ids"], rest["whole_session_ids"], rest["moles"]), ([second, empty], [second, empty], 1))
        self.assertIsNone(rest["end"])
        self.assertEqual(self.store.sessions(), [])

        self.cleanup.restore(rest["name"])
        self.cleanup.restore(entry["name"])
        self.assertEqual(self.tables(), before)

    def test_a_mole_that_was_up_when_the_session_began(self) -> None:
        """It was first seen before the session's clock started: it belongs to the session's start."""
        session = self.store.begin_session(INFO, 100.0)
        self.store.record(settled(session, "小狗", 0, MoleOutcome.UNCERTAIN, reason="started_midway", at=97.5),
                          keyframes=True)
        self.store.record(settled(session, "老鼠", 3, at=130.0), keyframes=True)
        self.store.end_session(session, 100.0 + LENGTH)
        self.assertTrue(self.store.flush())
        before = self.tables()

        # from the session's start on, as the page fills the stretch in: all of it, the session goes whole
        self.assertEqual(self.cleanup.preview(self.stretch(session, 0, LENGTH + 1))["parts"][0]["whole"], True)
        self.assertEqual(self.cleanup.preview(self.stretch(session, 0, 20))["moles"], 1)  # the first seconds: it
        self.assertEqual(self.cleanup.preview(self.stretch(session, 1))["moles"], 1)  # a second in: no longer
        self.assertEqual(self.cleanup.preview(self.stretch(session, -60, 0))["sessions"], 0)  # the minute before: nothing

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
        two = self.cleanup.purge(self.stretch(session, 180, 300))  # a minute of it is gone already
        self.assertNotEqual(one["name"], two["name"])  # in the same second, and still two entries
        self.assertEqual((one["moles"], two["moles"]), (1, 1))
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 340.0, one["name"]), (session, 340.0, 400.0, two["name"])])
        self.assertEqual(self.store.stats()["summary"]["seconds"], 420.0)
        self.assertEqual([entry["name"] for entry in self.cleanup.entries()], [two["name"], one["name"]])

        self.cleanup.restore(one["name"])  # each gives back the time it took, in any order
        self.assertEqual(self.tables()["purges"], [(session, 340.0, 400.0, two["name"])])
        self.assertEqual(self.store.stats()["summary"]["seconds"], 540.0)
        self.cleanup.restore(two["name"])
        self.assertEqual(self.tables(), before)

    def test_a_part_waits_for_its_session(self) -> None:
        session = self.session(100.0, [(10, 3), (130, 2), (400, 1)])
        before, pictures = self.tables(), self.pictures()
        part = self.cleanup.purge(self.stretch(session, 120, 300))
        whole = self.cleanup.purge(selection("sessions", session_ids=[session]))
        self.assertEqual((whole["moles"], whole["whole_session_ids"]), (2, [session]))
        self.assertEqual(self.tables()["purges"], [])  # the stretch went with its session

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
        # the stretch stays out of the time spent tapping
        self.assertEqual(self.tables()["purges"], [(session, 220.0, 400.0, None)])
        self.assertEqual(self.store.stats()["summary"]["seconds"], 420.0)
        self.assertFails("WHACK_TRASH_NOT_FOUND", self.cleanup.restore, entry["name"])
        self.assertFails("WHACK_TRASH_NOT_FOUND", self.cleanup.discard, entry["name"])

        self.cleanup.purge(selection("all"))
        self.session(1000.0, [(5, 1)])
        self.cleanup.purge(selection("all"))
        self.assertEqual(self.cleanup.overview()["totals"]["moles"], 0)
        self.assertEqual(self.cleanup.discard(), 2)  # all of it at once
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
            self.assertEqual(listed["scope"], "unknown")  # nobody knows any more what was asked for
            self.assertEqual({key: listed[key] for key in ("name", "session_ids", "whole_session_ids", "moles",
                                                           "clicks", "keyframes", "bytes", "first_at", "last_at")},
                             {key: entry[key] for key in ("name", "session_ids", "whole_session_ids", "moles",
                                                          "clicks", "keyframes", "bytes", "first_at", "last_at")})
            self.assertEqual(self.cleanup.entries(), [listed])  # written down again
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
        second = self.session(1000.0, [(5, 1)])  # the same process goes on counting
        self.assertEqual(second, first + 1)
        self.assertEqual([event["id"] for event in self.store.events()], [3])
        self.cleanup.discard(entry["name"])
        self.cleanup.discard(self.cleanup.purge(selection("all"))["name"])

        store, _ = self.restarted()  # and after a restart the database remembers, the trash empty or not
        third = self.session(5000.0, [(1, 1)], store=store)
        self.assertEqual(third, second + 1)
        self.assertEqual([event["id"] for event in store.events()], [4])

    def test_ids_go_past_those_in_the_trash(self) -> None:
        """Also when the database is thrown away by hand: what is in the trash can still come back."""
        first = self.session(100.0, [(10, 3), (20, 2)])
        entry = self.cleanup.purge(selection("all"))
        self.store.close()
        for path in self.directory.glob("whack.db*"):
            path.unlink()
        store, cleanup = self.restarted()
        second = self.session(1000.0, [(5, 1)], store=store)
        self.assertEqual(second, first + 1)
        self.assertEqual([event["id"] for event in store.events()], [3])
        cleanup.restore(entry["name"])
        self.assertEqual([event["id"] for event in store.events()], [3, 2, 1])
        self.assertEqual([row["id"] for row in store.sessions()], [second, first])

    def test_what_does_not_fit_stays_in_the_trash(self) -> None:
        """An entry from somewhere else, with ids that mean other records here."""
        first = self.session(100.0, [(10, 3)])
        entry = self.cleanup.purge(selection("all"))
        self.store.close()
        aside = self.directory.parent / "aside"
        shutil.move(self.directory / "trash", aside)
        for path in self.directory.glob("whack.db*"):
            path.unlink()
        store, cleanup = self.restarted()
        other = self.session(7.0, [(1, 2)], keyframes=False, store=store)
        self.assertEqual(other, first)  # nothing told it of the ids put aside
        shutil.move(aside, self.directory / "trash")

        with self.assertRaises(errors.AppError) as raised:
            cleanup.restore(entry["name"])
        self.assertEqual(raised.exception.code, "WHACK_DATA_CONFLICT")
        self.assertEqual([item["name"] for item in cleanup.entries()], [entry["name"]])
        self.assertEqual([(event["id"], event["clicks"]) for event in store.events()], [(1, 2)])
        self.assertEqual(len(self.pictures(self.directory / "trash")), 3)

    def test_bringing_back_twice_does_not_double(self) -> None:
        """The backend stopped after the rows were back and before the entry was removed."""
        self.session(100.0, [(10, 3), (130, 2)])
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
        """The backend stopped after the rows were copied into the entry and before they were deleted."""
        self.session(100.0, [(10, 3), (130, 2)])
        before, pictures = self.tables(), self.pictures()
        entry = self.cleanup.purge(selection("all"))
        folder = self.directory / "trash" / entry["name"]
        copy = self.directory.parent / "copy"
        shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("keyframes", "info.json"))
        self.cleanup.restore(entry["name"])
        shutil.copytree(copy, folder)  # the rows in both places, the pictures still where they were
        [listed] = self.cleanup.entries()
        self.assertEqual((listed["scope"], listed["moles"], listed["keyframes"]), ("unknown", 2, 0))
        self.assertEqual(self.cleanup.discard(listed["name"]), 1)  # thrown away: nothing is lost
        self.assertEqual(self.tables(), before)
        self.assertEqual(self.pictures(), pictures)

    def test_a_late_record_of_a_session_that_is_gone(self) -> None:
        session = self.session(100.0, [(10, 3)])
        entry = self.cleanup.purge(selection("all"))
        self.store.forget_sessions(entry["whole_session_ids"])  # as the engine does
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


if __name__ == "__main__":
    unittest.main()
