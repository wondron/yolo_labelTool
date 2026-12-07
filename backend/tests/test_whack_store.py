"""whack.db: what the writer thread stores, and the statistics read back."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

from app.core import errors
from app.core.enums import ClassRole, MoleOutcome
from app.services.whack.store import SessionInfo, WhackStore
from app.services.whack.tracker import Click, Settled

IMAGE = np.zeros((148, 320, 3), np.uint8)


def click(n: int, *, ok: bool = True) -> Click:
    return Click(slot=0, x=10.0 * n, y=20.0, width=320, height=148, frame_seq=n, t_frame=1.0 + n, t_sent=1.1 + n,
                 t_down=1.2 + n, t_up=1.25 + n, ok=ok)


def settled(session_id: int, class_name: str, taps: int, outcome: MoleOutcome = MoleOutcome.KILLED, *,
            reason: str | None = None, role: ClassRole | None = ClassRole.KILL_SELF, uid: int = 1) -> Settled:
    killed = outcome is MoleOutcome.KILLED
    return Settled(
        uid=uid, session_id=session_id, slot=3, class_id=0, class_name=class_name, vote_share=0.9,
        votes={class_name: 9, "鼹鼠": 1}, frames=10, outcome=outcome, reason=reason,
        effect_class=("小怪打掉" if role is ClassRole.KILL_SELF else "小怪被抢") if killed else None,
        effect_role=role if killed else None, clicks=tuple(click(n) for n in range(1, taps + 1)),
        box=(0.1, 0.2, 0.3, 0.4), effect_box=(0.15, 0.25, 0.2, 0.3) if killed else None,
        t_appear=1.0, t_confirm=1.1, t_last_seen=3.0, t_vanish=3.05, t_effect=3.4 if killed else None,
        t_decided=3.8, image_appear=IMAGE, image_last=IMAGE, image_effect=IMAGE if killed else None,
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

    def test_ids_go_on_after_a_restart(self) -> None:
        self.fill()
        self.store.close()
        again = WhackStore(self.directory)
        self.addCleanup(again.close)
        session = again.begin_session(INFO, 1.0)
        mole = again.record(settled(session, "老鼠", 1), keyframes=False)
        again.flush()
        self.assertEqual((session, mole), (2, 10))


if __name__ == "__main__":
    unittest.main()
