"""Automatic flows: their JSON, and which flow is due frame by frame (pure logic)."""

from __future__ import annotations

import unittest
from unittest import mock

from app.services.whack.flows import (
    GAP_S,
    Flow,
    FlowError,
    FlowStep,
    FlowTrigger,
    FlowWatcher,
    Sighting,
    check_flows,
    flow_from_json,
    flow_to_json,
    flows_from_json,
    step_from_json,
)

DRAGON = Flow(
    id="dragon", name="出现龙换房间", trigger=FlowTrigger(kind="seen", classes=("龙",), confidence=0.6, hold_ms=500),
    steps=(FlowStep(kind="tap", x=0.95, y=0.05, x2=0.95, y2=0.05, note="退出"), FlowStep(kind="wait", ms=1500),
           FlowStep(kind="swipe", x=0.5, y=0.8, x2=0.5, y2=0.2, ms=400), FlowStep(kind="back"),
           FlowStep(kind="wait_for", ms=8000, classes=("老鼠", "鼹鼠"), gone=False, on_timeout="stop")),
    cooldown_ms=20000, leaves_board=True, frame_width=1280, frame_height=592,
)


def minimal(**changes) -> dict:
    return {"id": "f1", "name": "流程", "trigger": {"kind": "seen", "classes": ["龙"]},
            "steps": [{"kind": "tap", "x": 0.5, "y": 0.5}], **changes}


class JsonCase(unittest.TestCase):
    def test_round_trip(self) -> None:
        self.assertEqual(flow_from_json(flow_to_json(DRAGON)), DRAGON)

    def test_what_is_left_out_has_defaults(self) -> None:
        flow = flow_from_json(minimal())
        self.assertEqual((flow.enabled, flow.cooldown_ms, flow.leaves_board, flow.frame_width), (True, 10000, True, None))
        self.assertEqual((flow.trigger.confidence, flow.trigger.hold_ms), (0.5, 500))
        self.assertEqual(flow.steps, (FlowStep(kind="tap", x=0.5, y=0.5, ms=0),))
        self.assertEqual(step_from_json({"kind": "swipe", "x": 0, "y": 0, "x2": 1, "y2": 1}).ms, 300)
        self.assertEqual(step_from_json({"kind": "wait_for", "classes": ["龙"]}).ms, 5000)

    def test_fields_a_step_does_not_use_are_dropped(self) -> None:
        step = step_from_json({"kind": "wait", "ms": 200, "x": 0.1, "classes": ["龙"], "gone": True})
        self.assertEqual(step, FlowStep(kind="wait", ms=200))
        self.assertEqual(step_from_json({"kind": "back", "ms": 900, "x": 0.2}), FlowStep(kind="back"))
        self.assertEqual(step_from_json({"kind": "tap", "x": 0.2, "y": 0.3, "x2": 0.9}).x2, 0.2)

    def test_names_and_notes_are_trimmed(self) -> None:
        flow = flow_from_json(minimal(name="  换房间 ", steps=[{"kind": "back", "note": " 返回 "}]))
        self.assertEqual((flow.name, flow.steps[0].note), ("换房间", "返回"))

    def test_what_cannot_be(self) -> None:
        bad = [
            minimal(id="有中文"), minimal(id=""), minimal(name="   "), minimal(steps=[]),
            minimal(trigger={"kind": "seen", "classes": []}),  # seen what?
            minimal(trigger={"kind": "sometimes", "classes": ["龙"]}),
            minimal(trigger={"kind": "seen", "classes": ["龙"], "confidence": 1.5}),
            minimal(steps=[{"kind": "jump"}]), minimal(steps=[{"kind": "tap", "x": 0.5}]),
            minimal(steps=[{"kind": "tap", "x": 1.2, "y": 0.5}]),
            minimal(steps=[{"kind": "swipe", "x": 0, "y": 0, "x2": 1, "y2": 1, "ms": 10}]),
            minimal(steps=[{"kind": "wait", "ms": 1.5}]), minimal(steps=[{"kind": "wait", "ms": True}]),
            minimal(steps=[{"kind": "wait_for", "classes": []}]),
            minimal(steps=[{"kind": "wait_for", "classes": ["龙"], "on_timeout": "cry"}]),
            minimal(frame_width=1280), minimal(enabled="yes"), minimal(cooldown_ms=-1),
            minimal(steps=[{"kind": "back", "note": "长" * 61}]),
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(FlowError):
                flow_from_json(data)
        with self.assertRaises(FlowError):
            check_flows([flow_from_json(minimal()), flow_from_json(minimal(name="另一个"))])  # the same id

    def test_absent_and_manual_need_no_classes(self) -> None:
        self.assertEqual(flow_from_json(minimal(trigger={"kind": "absent", "hold_ms": 30000})).trigger.classes, ())
        self.assertFalse(flow_from_json(minimal(trigger={"kind": "manual"})).automatic)

    def test_a_file_keeps_what_it_can(self) -> None:
        with mock.patch("app.services.whack.flows.logger") as logger:
            flows = flows_from_json({"flows": [minimal(), {"id": "x"}, minimal(name="重复"), minimal(id="f2", name="二")]})
        self.assertEqual([(flow.id, flow.name) for flow in flows], [("f1", "流程"), ("f2", "二")])
        self.assertEqual(logger.warning.call_count, 2)  # what was left out
        self.assertEqual(flows_from_json(None), [])
        self.assertEqual(flows_from_json({"flows": "all"}), [])


def seen(name: str, confidence: float = 0.9, animal: bool = False) -> Sighting:
    return Sighting(name, confidence, animal)


DT = 0.0625  # frames 1/16 s apart: the sums are exact


class WatcherCase(unittest.TestCase):
    def setUp(self) -> None:
        self.watcher = FlowWatcher()
        self.frame = 0

    def run_frames(self, flows: list[Flow], count: int, *found: Sighting) -> list[tuple[int, str]]:
        """count frames; in which frame (numbered from 1 on) which flow was due."""
        due = []
        for _ in range(count):
            self.frame += 1
            flow = self.watcher.due(flows, 100.0 + self.frame * DT, list(found))
            if flow is not None:
                due.append((self.frame, flow.id))
        return due

    def test_seen_long_enough(self) -> None:
        self.assertEqual(self.run_frames([DRAGON], 16, seen("龙"))[0], (9, "dragon"))  # 0.5 s after frame 1

    def test_a_short_gap_does_not_start_over(self) -> None:
        self.run_frames([DRAGON], 5, seen("龙"))
        self.run_frames([DRAGON], 3)  # 0.25 s from the last frame it was seen in to the next one
        self.assertLessEqual(4 * DT, GAP_S)
        self.assertEqual(self.run_frames([DRAGON], 2, seen("龙")), [(9, "dragon"), (10, "dragon")])

    def test_a_long_gap_does(self) -> None:
        self.run_frames([DRAGON], 5, seen("龙"))
        self.run_frames([DRAGON], 5)  # 0.375 s
        self.assertEqual(self.run_frames([DRAGON], 8, seen("龙")), [])  # from frame 11 on
        self.assertEqual(self.run_frames([DRAGON], 1, seen("龙")), [(19, "dragon")])

    def test_unsure_and_other_classes_do_not_count(self) -> None:
        self.assertEqual(self.run_frames([DRAGON], 16, seen("龙", 0.5), seen("老鼠")), [])

    def test_no_animal_for_a_while(self) -> None:
        idle = Flow(id="idle", name="没有动物", trigger=FlowTrigger(kind="absent", hold_ms=2000),
                    steps=(FlowStep(kind="back"),))
        self.assertEqual(self.run_frames([idle], 48, seen("老鼠", animal=True)), [])
        self.assertEqual(self.run_frames([idle], 40, seen("小怪打掉"))[0], (81, "idle"))  # an effect is no animal
        self.assertEqual(self.run_frames([idle], 1, seen("老鼠", 0.3, animal=True)), [(89, "idle")])  # unsure

    def test_manual_and_disabled_flows_never_come_by_themselves(self) -> None:
        manual = Flow(id="m", name="手动", trigger=FlowTrigger(kind="manual"), steps=(FlowStep(kind="back"),))
        off = Flow(id="off", name="关掉的", enabled=False, trigger=DRAGON.trigger, steps=DRAGON.steps)
        self.assertEqual(self.run_frames([manual, off], 32, seen("龙")), [])

    def test_the_first_in_the_list_goes_first(self) -> None:
        other = Flow(id="other", name="也看龙", trigger=FlowTrigger(kind="seen", classes=("龙",), hold_ms=125),
                     steps=(FlowStep(kind="back"),))
        due = self.run_frames([DRAGON, other], 12, seen("龙"))
        self.assertEqual(due, [(frame, "other") for frame in range(3, 9)] + [(frame, "dragon") for frame in range(9, 13)])

    def test_resting_and_starting_over(self) -> None:
        self.run_frames([DRAGON], 16, seen("龙"))
        self.watcher.rest("dragon", 100.0 + 48 * DT)
        self.watcher.reset()
        self.assertEqual(self.run_frames([DRAGON], 40, seen("龙"))[0], (48, "dragon"))
        self.watcher.reset()
        self.assertEqual(self.run_frames([DRAGON], 9, seen("龙"))[-1], (65, "dragon"))  # 0.5 s again from frame 57


if __name__ == "__main__":
    unittest.main()
