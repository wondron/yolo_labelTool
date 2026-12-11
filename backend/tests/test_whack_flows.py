"""动作和触发条件：它们的 JSON、一帧满不满足条件，以及逐帧判断哪个触发条件到期（纯逻辑）。"""

from __future__ import annotations

import unittest
from unittest import mock

from app.services.whack.flows import (
    GAP_S,
    MAX_CONDITIONS,
    Condition,
    Flow,
    FlowError,
    FlowStep,
    FlowWatcher,
    Sighting,
    Table,
    Trigger,
    check_flows,
    condition_from_json,
    flow_from_json,
    flow_to_json,
    flows_from_json,
    flows_to_json,
    holds,
    is_legacy,
    met,
    step_from_json,
    trigger_from_json,
    trigger_to_json,
)

ROOM = Flow(
    id="room", name="换房间",
    steps=(FlowStep(kind="tap", x=0.95, y=0.05, x2=0.95, y2=0.05, note="退出"), FlowStep(kind="wait", ms=1500),
           FlowStep(kind="swipe", x=0.5, y=0.8, x2=0.5, y2=0.2, ms=400), FlowStep(kind="back"),
           FlowStep(kind="wait_for", ms=8000, classes=("老鼠", "鼹鼠"), gone=False, on_timeout="stop")),
    leaves_board=True, frame_width=1280, frame_height=592, button=(0.9, 0.12),
)
DRAGON = Trigger(id="dragon", flow_id="room", conditions=(Condition(kind="seen", classes=("龙",), confidence=0.6),),
                 hold_ms=500, cooldown_ms=20000)
CROWD = Trigger(
    id="crowd", flow_id="room", enabled=False, hold_ms=3000, cooldown_ms=0, once=True,
    conditions=(Condition(kind="players"), Condition(kind="player_stake", op="gte", value=10_000),
                Condition(kind="stake", op="eq", value=100), Condition(kind="balance", op="lte", value=2_500_000),
                Condition(kind="absent", classes=("龙",), confidence=0.3)),
)


def action(**changes) -> dict:
    return {"id": "f1", "name": "动作", "steps": [{"kind": "tap", "x": 0.5, "y": 0.5}], **changes}


def trigger(*conditions: dict, **changes) -> dict:
    return {"id": "t1", "flow_id": "f1", "conditions": list(conditions) or [{"kind": "seen", "classes": ["龙"]}],
            **changes}


class JsonCase(unittest.TestCase):
    def test_round_trip(self) -> None:
        self.assertEqual(flow_from_json(flow_to_json(ROOM)), ROOM)
        for one in (DRAGON, CROWD):
            self.assertEqual(trigger_from_json(trigger_to_json(one)), one)
        self.assertEqual(flows_from_json(flows_to_json([ROOM], [DRAGON, CROWD])), ([ROOM], [DRAGON, CROWD]))

    def test_what_is_left_out_has_defaults(self) -> None:
        flow = flow_from_json(action())
        self.assertEqual((flow.leaves_board, flow.frame_width, flow.button), (True, None, None))
        self.assertEqual(flow.steps, (FlowStep(kind="tap", x=0.5, y=0.5, ms=0),))
        self.assertEqual(step_from_json({"kind": "swipe", "x": 0, "y": 0, "x2": 1, "y2": 1}).ms, 300)
        self.assertEqual(step_from_json({"kind": "wait_for", "classes": ["龙"]}).ms, 5000)
        one = trigger_from_json(trigger())
        self.assertEqual((one.enabled, one.hold_ms, one.cooldown_ms, one.once), (True, 500, 10000, False))
        self.assertEqual(one.conditions, (Condition(kind="seen", classes=("龙",), confidence=0.5),))
        self.assertEqual(condition_from_json({"kind": "stake", "value": 1000}).op, "gte")

    def test_fields_a_step_does_not_use_are_dropped(self) -> None:
        step = step_from_json({"kind": "wait", "ms": 200, "x": 0.1, "classes": ["龙"], "gone": True})
        self.assertEqual(step, FlowStep(kind="wait", ms=200))
        self.assertEqual(step_from_json({"kind": "back", "ms": 900, "x": 0.2}), FlowStep(kind="back"))
        self.assertEqual(step_from_json({"kind": "tap", "x": 0.2, "y": 0.3, "x2": 0.9}).x2, 0.2)

    def test_fields_a_condition_does_not_use_are_dropped(self) -> None:
        self.assertEqual(condition_from_json({"kind": "players", "classes": ["龙"], "op": "eq", "value": 5}),
                         Condition(kind="players"))
        self.assertEqual(condition_from_json({"kind": "absent", "op": "ne", "value": 7}), Condition(kind="absent"))
        self.assertEqual(condition_from_json({"kind": "balance", "classes": ["龙"], "confidence": 0.9, "op": "lte",
                                              "value": 0}), Condition(kind="balance", op="lte", value=0))

    def test_names_and_notes_are_trimmed(self) -> None:
        flow = flow_from_json(action(name="  换房间 ", steps=[{"kind": "back", "note": " 返回 "}]))
        self.assertEqual((flow.name, flow.steps[0].note), ("换房间", "返回"))

    def test_the_old_fields_of_a_flow_are_not_looked_at(self) -> None:
        flow = flow_from_json(action(enabled="yes", cooldown_ms=-1, trigger={"kind": "sometimes"}))
        self.assertEqual(flow, flow_from_json(action()))

    def test_an_action_that_cannot_be(self) -> None:
        bad = [
            action(id="有中文"), action(id=""), action(name="   "), action(steps=[]),
            action(steps=[{"kind": "jump"}]), action(steps=[{"kind": "tap", "x": 0.5}]),
            action(steps=[{"kind": "tap", "x": 1.2, "y": 0.5}]),
            action(steps=[{"kind": "swipe", "x": 0, "y": 0, "x2": 1, "y2": 1, "ms": 10}]),
            action(steps=[{"kind": "wait", "ms": 1.5}]), action(steps=[{"kind": "wait", "ms": True}]),
            action(steps=[{"kind": "wait_for", "classes": []}]),
            action(steps=[{"kind": "wait_for", "classes": ["龙"], "on_timeout": "cry"}]),
            action(frame_width=1280), action(leaves_board="yes"),
            action(steps=[{"kind": "back", "note": "长" * 61}]),
            action(button={"x": 0.5}), action(button={"x": 0.5, "y": 1.5}), action(button=[0.5, 0.5]),
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(FlowError):
                flow_from_json(data)

    def test_a_trigger_that_cannot_be(self) -> None:
        bad = [
            trigger(id="有中文"), trigger(flow_id=""), trigger(flow_id=None), trigger(conditions=[]),
            trigger(conditions="all"), trigger(enabled="yes"), trigger(hold_ms=-1), trigger(cooldown_ms=1.5),
            trigger(once=1), trigger(once="true"),
            trigger(*[{"kind": "players"}] * (MAX_CONDITIONS + 1)),
            trigger({"kind": "seen", "classes": []}),  # 看到了什么？
            trigger({"kind": "sometimes", "classes": ["龙"]}),
            trigger({"kind": "seen", "classes": ["龙"], "confidence": 1.5}),
            trigger({"kind": "stake", "value": 500}),  # 游戏里没有这一档
            trigger({"kind": "player_stake"}), trigger({"kind": "stake", "value": 1000, "op": "about"}),
            trigger({"kind": "balance", "value": -1}), trigger({"kind": "balance", "value": 1.5}),
            trigger({"kind": "balance", "value": True}), trigger({"kind": "balance", "value": 10**13}),
            trigger("players"),
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(FlowError):
                trigger_from_json(data)

    def test_the_whole_list(self) -> None:
        flows = [flow_from_json(action()), flow_from_json(action(id="f2", name="另一个"))]
        check_flows(flows, [trigger_from_json(trigger()), trigger_from_json(trigger(id="t2", flow_id="f2"))])
        check_flows(flows, [])  # 只手动执行的动作
        with self.assertRaises(FlowError):  # 同一个 id 的两个动作
            check_flows([flow_from_json(action()), flow_from_json(action(name="另一个"))], [])
        with self.assertRaises(FlowError):  # 同一个 id 的两个触发条件
            check_flows(flows, [trigger_from_json(trigger()), trigger_from_json(trigger(flow_id="f2"))])
        with self.assertRaises(FlowError) as raised:  # 它的动作不在了
            check_flows(flows[:1], [trigger_from_json(trigger(flow_id="f2"))])
        self.assertIn("动作不存在", str(raised.exception))

    def test_a_file_keeps_what_it_can(self) -> None:
        data = {
            "flows": [action(), {"id": "x"}, action(name="重复"), action(id="f2", name="二")],
            "triggers": [trigger(), trigger(id="t2", conditions=[]), trigger(name="重复"),
                         trigger(id="t3", flow_id="gone"), trigger({"kind": "alone"}, id="t4", flow_id="f2")],
        }
        with mock.patch("app.services.whack.flows.logger") as logger:
            flows, triggers = flows_from_json(data)
        self.assertEqual([(flow.id, flow.name) for flow in flows], [("f1", "动作"), ("f2", "二")])
        self.assertEqual([(one.id, one.flow_id) for one in triggers], [("t1", "f1"), ("t4", "f2")])
        self.assertEqual(logger.warning.call_count, 5)  # 被略过的内容
        self.assertEqual(flows_from_json(None), ([], []))
        self.assertEqual(flows_from_json({"flows": "all"}), ([], []))
        self.assertEqual(flows_from_json({"flows": [action()], "triggers": "all"}), ([flow_from_json(action())], []))

    def test_a_file_of_the_first_version_is_taken_apart(self) -> None:
        """那时触发条件写在流程里：每个流程变成一个动作，加上绑定它的触发条件。"""
        old = {"flows": [
            {**action(id="a", name="换房间"), "enabled": False, "cooldown_ms": 7000, "leaves_board": True,
             "trigger": {"kind": "seen", "classes": ["龙"], "confidence": 0.4, "hold_ms": 800},
             "frame_width": 1280, "frame_height": 800},
            {**action(id="b", name="没动物了"), "trigger": {"kind": "absent", "hold_ms": 30000}},
            {**action(id="c", name="手动的"), "trigger": {"kind": "manual"}, "cooldown_ms": 500},
            {**action(id="d", name="坏的"), "trigger": {"kind": "seen", "classes": []}},
        ]}
        self.assertTrue(is_legacy(old))
        with mock.patch("app.services.whack.flows.logger") as logger:
            flows, triggers = flows_from_json(old)
        self.assertEqual([flow.id for flow in flows], ["a", "b", "c", "d"])  # 动作都在，坏的只是没有触发条件
        self.assertEqual((flows[0].frame_width, flows[0].frame_height, flows[0].button), (1280, 800, None))
        self.assertEqual(triggers, [
            Trigger(id="a", flow_id="a", enabled=False, hold_ms=800, cooldown_ms=7000,
                    conditions=(Condition(kind="seen", classes=("龙",), confidence=0.4),)),
            Trigger(id="b", flow_id="b", enabled=True, hold_ms=30000, cooldown_ms=10000,
                    conditions=(Condition(kind="absent"),)),
        ])
        self.assertEqual(logger.warning.call_count, 1)
        saved = flows_to_json(flows, triggers)
        self.assertFalse(is_legacy(saved))
        self.assertEqual(flows_from_json(saved), (flows, triggers))
        self.assertFalse(is_legacy({"flows": [], "triggers": []}))
        self.assertFalse(is_legacy(None))


def seen(name: str, confidence: float = 0.9, animal: bool = False) -> Sighting:
    return Sighting(name, confidence, animal)


def number(kind: str, op: str, value: int) -> Condition:
    return Condition(kind=kind, op=op, value=value)


class ConditionCase(unittest.TestCase):
    """一帧满不满足条件。"""

    def test_classes(self) -> None:
        dragon = Condition(kind="seen", classes=("龙",), confidence=0.6)
        self.assertIs(holds(dragon, [seen("龙")], None), True)
        self.assertIs(holds(dragon, [seen("龙", 0.5), seen("老鼠")], None), False)
        gone = Condition(kind="absent", classes=("龙",), confidence=0.6)
        self.assertIs(holds(gone, [seen("老鼠")], None), True)
        self.assertIs(holds(gone, [seen("龙")], None), False)
        nothing = Condition(kind="absent")  # 没有类别：没有任何动物
        self.assertIs(holds(nothing, [seen("小怪打掉")], None), True)
        self.assertIs(holds(nothing, [seen("老鼠", animal=True)], None), False)

    def test_who_is_at_the_table(self) -> None:
        players, alone = Condition(kind="players"), Condition(kind="alone")
        self.assertIs(holds(players, [], Table(others=1, alone=False, seats=(1000, None))), True)
        self.assertIs(holds(players, [], Table(others=0, alone=True, seats=(None, None))), False)
        self.assertIs(holds(alone, [], Table(others=0, alone=True)), True)
        self.assertIs(holds(alone, [], Table(others=2, alone=False)), False)
        # 座位刚空出来，控件看得见的时间还不够长：没有别人，但还不能说只有自己
        self.assertIs(holds(alone, [], Table(others=0, alone=None)), None)
        for condition in (players, alone):
            self.assertIs(holds(condition, [], Table()), None)  # 座位还不知道
            self.assertIs(holds(condition, [], None), None)  # 控件看不见

    def test_the_stake_of_another_player(self) -> None:
        table = Table(others=2, alone=False, seats=(1000, 50_000))
        self.assertIs(holds(number("player_stake", "gte", 50_000), [], table), True)  # 有一个就算
        self.assertIs(holds(number("player_stake", "gte", 100_000), [], table), False)
        self.assertIs(holds(number("player_stake", "lte", 1000), [], table), True)
        self.assertIs(holds(number("player_stake", "eq", 10_000), [], table), False)
        self.assertIs(holds(number("player_stake", "ne", 1000), [], table), True)
        self.assertIs(holds(number("player_stake", "ne", 1000), [], Table(others=1, seats=(1000, None))), False)
        self.assertIs(holds(number("player_stake", "lte", 200_000), [], Table(others=0, seats=(None, None))), False)
        self.assertIs(holds(number("player_stake", "gte", 100), [], Table()), None)
        self.assertIs(holds(number("player_stake", "gte", 100), [], None), None)

    def test_our_stake_and_balance(self) -> None:
        table = Table(others=0, alone=True, stake=1000, balance=2_500_000)
        for kind, op, value, expected in (
            ("stake", "gte", 1000, True), ("stake", "gte", 10_000, False), ("stake", "lte", 100, False),
            ("stake", "eq", 1000, True), ("stake", "ne", 1000, False),
            ("balance", "gte", 2_500_000, True), ("balance", "gte", 2_500_001, False),
            ("balance", "lte", 3_000_000, True), ("balance", "eq", 0, False), ("balance", "ne", 0, True),
        ):
            with self.subTest(kind=kind, op=op, value=value):
                self.assertIs(holds(number(kind, op, value), [], table), expected)
        for kind in ("stake", "balance"):
            self.assertIs(holds(number(kind, "gte", 100), [], Table(others=0, alone=True)), None)  # 还没读到
            self.assertIs(holds(number(kind, "gte", 100), [], None), None)

    def test_all_of_them(self) -> None:
        dragon, players = Condition(kind="seen", classes=("龙",)), Condition(kind="players")
        crowded, empty = Table(others=1, alone=False, seats=(1000,)), Table(others=0, alone=True, seats=(None,))
        self.assertIs(met([dragon, players], [seen("龙")], crowded), True)
        self.assertIs(met([dragon, players], [seen("龙")], empty), False)
        self.assertIs(met([dragon, players], [], crowded), False)
        self.assertIs(met([dragon, players], [seen("龙")], None), None)  # 一个满足，一个看不出来
        self.assertIs(met([dragon, players], [], None), False)  # 一个不满足就够了


DT = 0.0625  # 帧间隔 1/16 s：累加是精确的


class FramesCase(unittest.TestCase):
    """一帧一帧地喂给监视器。"""

    def setUp(self) -> None:
        self.watcher = FlowWatcher()
        self.frame = 0

    def run_frames(self, triggers: list[Trigger], count: int, *found: Sighting,
                   table: Table | None = None) -> list[tuple[int, str]]:
        """count 帧；在哪一帧（从 1 开始编号）哪个触发条件到期。"""
        due = []
        for _ in range(count):
            self.frame += 1
            states = {one.id: met(one.conditions, list(found), table) for one in triggers}
            chosen = self.watcher.due(triggers, 100.0 + self.frame * DT, states)
            if chosen is not None:
                due.append((self.frame, chosen.id))
        return due


class WatcherCase(FramesCase):
    def test_seen_long_enough(self) -> None:
        self.assertEqual(self.run_frames([DRAGON], 16, seen("龙"))[0], (9, "dragon"))  # 第 1 帧之后 0.5 s

    def test_a_short_gap_does_not_start_over(self) -> None:
        self.run_frames([DRAGON], 5, seen("龙"))
        self.run_frames([DRAGON], 3)  # 从它最后被看到的那一帧到下一帧 0.25 s
        self.assertLessEqual(4 * DT, GAP_S)
        self.assertEqual(self.run_frames([DRAGON], 2, seen("龙")), [(9, "dragon"), (10, "dragon")])

    def test_a_long_gap_does(self) -> None:
        self.run_frames([DRAGON], 5, seen("龙"))
        self.run_frames([DRAGON], 5)  # 0.375 s
        self.assertEqual(self.run_frames([DRAGON], 8, seen("龙")), [])  # 从第 11 帧起
        self.assertEqual(self.run_frames([DRAGON], 1, seen("龙")), [(19, "dragon")])

    def test_unsure_and_other_classes_do_not_count(self) -> None:
        self.assertEqual(self.run_frames([DRAGON], 16, seen("龙", 0.5), seen("老鼠")), [])

    def test_no_animal_for_a_while(self) -> None:
        idle = Trigger(id="idle", flow_id="room", conditions=(Condition(kind="absent"),), hold_ms=2000)
        self.assertEqual(self.run_frames([idle], 48, seen("老鼠", animal=True)), [])
        self.assertEqual(self.run_frames([idle], 40, seen("小怪打掉"))[0], (81, "idle"))  # 特效不是动物
        self.assertEqual(self.run_frames([idle], 1, seen("老鼠", 0.3, animal=True)), [(89, "idle")])  # 不确定

    def test_a_trigger_that_is_off_never_comes(self) -> None:
        off = Trigger(id="off", flow_id="room", enabled=False, conditions=DRAGON.conditions)
        self.assertEqual(self.run_frames([off], 32, seen("龙")), [])

    def test_the_first_in_the_list_goes_first(self) -> None:
        other = Trigger(id="other", flow_id="room", conditions=(Condition(kind="seen", classes=("龙",)),), hold_ms=125)
        due = self.run_frames([DRAGON, other], 12, seen("龙"))
        self.assertEqual(due, [(frame, "other") for frame in range(3, 9)] + [(frame, "dragon") for frame in range(9, 13)])

    def test_resting_and_starting_over(self) -> None:
        self.run_frames([DRAGON], 16, seen("龙"))
        self.assertEqual(self.watcher.resting("dragon", 100.0), 0.0)
        self.watcher.rest("dragon", 100.0 + 48 * DT)
        self.assertEqual(self.watcher.resting("dragon", 100.0 + 16 * DT), 32 * DT)
        self.watcher.reset()
        self.assertEqual(self.run_frames([DRAGON], 40, seen("龙"))[0], (48, "dragon"))
        self.assertEqual(self.watcher.resting("dragon", 100.0 + 56 * DT), 0.0)
        self.watcher.reset()
        self.assertEqual(self.run_frames([DRAGON], 9, seen("龙"))[-1], (65, "dragon"))  # 从第 57 帧起又是 0.5 s

    def test_every_condition_has_to_hold(self) -> None:
        both = Trigger(id="both", flow_id="room", hold_ms=250,
                       conditions=(Condition(kind="seen", classes=("龙",)), Condition(kind="players")))
        crowded, empty = Table(others=1, alone=False, seats=(1000,)), Table(others=0, alone=True, seats=(None,))
        self.assertEqual(self.run_frames([both], 16, seen("龙"), table=empty), [])
        self.assertEqual(self.run_frames([both], 16, table=crowded), [])
        # 从第 33 帧起两个都满足，再过 0.25 s
        self.assertEqual(self.run_frames([both], 6, seen("龙"), table=crowded), [(37, "both"), (38, "both")])

    def test_frames_that_do_not_tell_neither_count_nor_break(self) -> None:
        """奖励遮住游戏的控件时桌上的情况看不出来：计时接着走，但动作只在看得出来的一帧开始。"""
        crowd = Trigger(id="crowd", flow_id="room", conditions=(Condition(kind="players"),), hold_ms=1000)
        crowded, empty = Table(others=1, alone=False, seats=(1000,)), Table(others=0, alone=True, seats=(None,))
        self.assertEqual(self.run_frames([crowd], 40), [])  # 一直看不出来：不开始
        self.assertEqual(self.run_frames([crowd], 2, table=crowded), [])  # 第 41 帧起
        self.assertEqual(self.run_frames([crowd], 30), [])  # 遮住了将近 2 s：到了时间也不开始
        self.assertEqual(self.run_frames([crowd], 2, table=crowded), [(73, "crowd"), (74, "crowd")])
        self.watcher.reset()
        self.assertEqual(self.run_frames([crowd], 2, table=crowded), [])  # 第 75 帧起
        self.run_frames([crowd], 8)
        self.assertEqual(self.run_frames([crowd], 6, table=empty), [])  # 人走了：不满足，超过 GAP_S
        self.assertEqual(self.run_frames([crowd], 16, table=crowded), [])  # 重新计时，从第 91 帧起
        self.assertEqual(self.run_frames([crowd], 1, table=crowded), [(107, "crowd")])


ALONE = Trigger(id="alone", flow_id="up", conditions=(Condition(kind="alone"),), hold_ms=500, cooldown_ms=0, once=True)
EMPTY = Table(others=0, alone=True, seats=(None,))
CROWDED = Table(others=1, alone=False, seats=(1000,))


class OnceCase(FramesCase):
    """只执行一次：执行过之后条件一直满足就不再到期；条件不满足够久、再满足才又到期。"""

    def ran(self, trigger: Trigger, count: int, *found: Sighting, table: Table | None = None) -> list[int]:
        """count 帧，像引擎那样：到期就执行，动作做完了就冷却、重新计时，只执行一次的记为执行过；
        在哪些帧执行。"""
        frames = []
        for _ in range(count):
            due = self.run_frames([trigger], 1, *found, table=table)
            if due:
                frames.append(due[0][0])
                t = 100.0 + self.frame * DT
                self.watcher.reset()
                self.watcher.rest(trigger.id, t + trigger.cooldown_ms / 1000)
                if trigger.once:
                    self.watcher.spend(trigger.id)
        return frames

    def test_once_while_it_holds(self) -> None:
        self.assertEqual(self.ran(ALONE, 9, table=EMPTY), [9])  # 第 1 帧之后 0.5 s
        self.assertTrue(self.watcher.spent("alone"))
        # 一直只有自己：冷却是 0、计时也重新开始过，也不再执行
        self.assertEqual(self.ran(ALONE, 160, table=EMPTY), [])
        # 不是只执行一次的：冷却（1 s）一过就再执行
        again = Trigger(id="again", flow_id="up", conditions=ALONE.conditions, hold_ms=500, cooldown_ms=1000)
        self.assertEqual(self.ran(again, 64, table=EMPTY), [178, 194, 210, 226])
        self.assertFalse(self.watcher.spent("again"))

    def test_again_after_it_stopped_holding_long_enough(self) -> None:
        self.assertEqual(self.ran(ALONE, 9, table=EMPTY), [9])
        self.ran(ALONE, 7, table=CROWDED)  # 来了人，但不到 0.5 s
        self.assertEqual(self.ran(ALONE, 32, table=EMPTY), [])
        self.assertTrue(self.watcher.spent("alone"))
        self.ran(ALONE, 9, table=CROWDED)  # 0.5 s：条件变了
        self.assertFalse(self.watcher.spent("alone"))
        self.assertEqual(self.ran(ALONE, 9, table=EMPTY), [66])  # 人走了：满足够 0.5 s 就再执行一次
        self.assertEqual(self.ran(ALONE, 32, table=EMPTY), [])

    def test_frames_that_do_not_tell_are_no_change(self) -> None:
        """奖励遮住控件、看不出桌上有谁的帧，不算条件不满足：之后还是只有自己，就不再执行。"""
        self.assertEqual(self.ran(ALONE, 9, table=EMPTY), [9])
        self.ran(ALONE, 80)  # 5 s 看不出来
        self.ran(ALONE, 4, table=CROWDED)  # 看得出来地不满足，不到 0.5 s
        self.ran(ALONE, 16)
        self.ran(ALONE, 4, table=CROWDED)  # 中间隔着看不出来的帧：两段接着算，够 0.5 s 了
        self.assertFalse(self.watcher.spent("alone"))
        self.assertEqual(self.ran(ALONE, 9, table=EMPTY), [122])

    def test_a_trigger_that_needs_no_time_still_needs_a_real_change(self) -> None:
        """持续 0 秒的：条件不满足至少要 GAP_S 才算变了，漏一两帧不算。"""
        dragon = Trigger(id="dragon", flow_id="room", hold_ms=0, cooldown_ms=0, once=True,
                         conditions=(Condition(kind="seen", classes=("龙",)),))
        self.assertEqual(self.ran(dragon, 3, seen("龙")), [1])
        self.ran(dragon, 4)  # 4 帧没看到：不满足从第 4 帧到第 7 帧，不到 GAP_S
        self.assertLess(3 * DT, GAP_S)
        self.assertEqual(self.ran(dragon, 8, seen("龙")), [])
        self.ran(dragon, 6)  # 6 帧：从第 16 帧到第 21 帧，超过 GAP_S
        self.assertGreaterEqual(5 * DT, GAP_S)
        self.assertEqual(self.ran(dragon, 2, seen("龙")), [22])

    def test_starting_over(self) -> None:
        other = Trigger(id="other", flow_id="up", conditions=ALONE.conditions, hold_ms=500, cooldown_ms=0, once=True)
        self.ran(ALONE, 9, table=EMPTY)
        self.ran(other, 9, table=EMPTY)
        self.assertEqual((self.watcher.spent("alone"), self.watcher.spent("other")), (True, True))
        self.watcher.reset()  # 只是重新计时：执行过的照旧
        self.assertEqual((self.watcher.spent("alone"), self.watcher.spent("other")), (True, True))
        self.watcher.rearm(keep=["other"])
        self.assertEqual((self.watcher.spent("alone"), self.watcher.spent("other")), (False, True))
        self.watcher.rearm()
        self.assertEqual(self.ran(ALONE, 9, table=EMPTY), [27])


if __name__ == "__main__":
    unittest.main()
