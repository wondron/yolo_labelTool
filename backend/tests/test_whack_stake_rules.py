"""倍率方案和规则（app.services.whack.stake_rules）：方案的 JSON 和不合格时说的话、规则在一场里怎么走、
余额够不够用一档。纯逻辑：把大怪一只一只交给 RuleRun.settle，看哪条规则触发了几次、档变成了多少。"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import itertools
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from app.services.whack import flows, hud, stake_rules
from app.services.whack.stake_rules import (
    EXAMPLE_PLANS,
    KILL,
    STOLEN,
    TIMEOUT,
    UNCERTAIN,
    BossResult,
    Fired,
    Plan,
    PlanError,
    Rule,
    RuleRun,
    Then,
    When,
    affordable,
    chased,
    check_plans,
    gain_line,
    plan_from_json,
    plan_to_json,
    plans_from_json,
    plans_to_json,
)

BACKEND = Path(__file__).resolve().parent.parent
WAN = 10_000

UP = Then("step", by=1)
DOWN = Then("step", by=-1)


# -- 造方案 -------------------------------------------------------------------------------------


def plan(*rules: Rule, **changes: Any) -> Plan:
    """5 万起、最低 1 万、最高 20 万的方案。"""
    fields = {"id": "p1", "name": "方案", "base": 50_000, "floor": 10_000, "cap": 200_000, "rules": rules, **changes}
    return Plan(**fields)


def rule(when: When, then: Then = UP, rule_id: str = "r1", *, on: bool = True) -> Rule:
    return Rule(rule_id, on, when, then)


def plan_json(**changes: Any) -> dict[str, Any]:
    return {"id": "p1", "name": "方案", "base": 50_000, "floor": 10_000, "cap": 200_000, **changes}


def rule_json(when: dict[str, Any] | None = None, then: dict[str, Any] | None = None, **changes: Any) -> dict[str, Any]:
    return {"id": "r1", "on": True, "when": when or {"kind": "timeout"}, "then": then or {"kind": "step", "by": 1},
            **changes}


def with_rule(entry: Any = None, **changes: Any) -> dict[str, Any]:
    """只有一条规则的方案。"""
    return plan_json(rules=[rule_json() if entry is None else entry], **changes)


def without(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key not in keys}


def problem_of(data: Any) -> str:
    """plan_from_json 说这份数据哪里不对；合格的是空的。"""
    try:
        plan_from_json(data)
    except PlanError as exc:
        return str(exc)
    return ""


def when_of(data: dict[str, Any]) -> When:
    return plan_from_json(with_rule(rule_json(when=data))).rules[0].when


def then_of(data: dict[str, Any], **changes: Any) -> Then:
    return plan_from_json(with_rule(rule_json(then=data), **changes)).rules[0].then


# -- 造大怪 -------------------------------------------------------------------------------------


def killed(payout: float | None = 100.0, taps: int = 100) -> BossResult:
    """我们打掉的。"""
    return BossResult(KILL, taps, payout)


def escaped(taps: int = 100) -> BossResult:
    """超时的。"""
    return BossResult(TIMEOUT, taps, None)


def stolen(taps: int = 100) -> BossResult:
    """别人打掉的。"""
    return BossResult(STOLEN, taps, None)


def unsure(taps: int = 100) -> BossResult:
    return BossResult(UNCERTAIN, taps, None)


NOTHING = stolen(taps=0)  # 一只不赚不亏、什么条件都不沾的大怪：只用来把本场盈亏带给规则


def fired_on(run: RuleRun, bosses: Sequence[BossResult]) -> list[int]:
    """把一串大怪依次交给规则（本场盈亏一直是 0）；第几只（从 1 起）有规则触发了。"""
    return [number for number, boss in enumerate(bosses, 1) if run.settle(boss, 0)]


def move_net(run: RuleRun, to: int) -> list[Fired]:
    """再打完一只，让大怪盈亏（次）正好变成 to。"""
    change = to - run.net
    return run.settle(killed(payout=change, taps=0) if change > 0 else stolen(taps=round(-change)), 0)


def walk_net(run: RuleRun, *targets: int) -> list[int]:
    """让大怪盈亏（次）一步一步走到 targets；每一步触发了几次。"""
    return [sum(one.times for one in move_net(run, to)) for to in targets]


def walk_pnl(run: RuleRun, *wan: float) -> list[int]:
    """一只一只打完（它们自己不赚不亏），本场盈亏依次是这么多万；每一只触发了几次。"""
    return [sum(one.times for one in run.settle(NOTHING, round(amount * WAN))) for amount in wan]


# -- 常量 ---------------------------------------------------------------------------------------


class ConstantsCase(unittest.TestCase):
    def test_the_stakes_are_the_ones_of_the_game(self) -> None:
        """六档自己写了一份（不能引 hud：它要 cv2）：和产品里的是同一份。"""
        self.assertEqual(stake_rules.STAKES, hud.STAKES)
        self.assertEqual(stake_rules.ID_PATTERN, flows.ID_PATTERN)

    def test_the_limits(self) -> None:
        limits = (stake_rules.MAX_PLANS, stake_rules.MAX_RULES, stake_rules.NAME_MAX, stake_rules.COUNT_MAX,
                  stake_rules.PAYOUT_MAX, stake_rules.TAPS_MAX, stake_rules.NET_MAX, stake_rules.WAN_MAX,
                  stake_rules.STEP_MAX, stake_rules.BANKROLL_MAX, stake_rules.GAIN_PCT_MAX, stake_rules.CHASE_MAX)
        self.assertEqual(limits, (20, 20, 40, 50, 5000, 2000, 1_000_000, 10_000_000, 5, 1_000_000, 10_000, 100_000))
        self.assertEqual(stake_rules.ID_PATTERN, r"^[A-Za-z0-9_-]{1,40}$")
        self.assertEqual((KILL, TIMEOUT, STOLEN, UNCERTAIN), ("kill", "timeout", "stolen", "uncertain"))

    def test_the_kinds(self) -> None:
        self.assertEqual(stake_rules.WHEN_KINDS,
                         ("timeout", "kill", "payout", "loss", "gain", "taps", "net", "pnl", "drawdown", "high"))
        self.assertEqual(stake_rules.THEN_KINDS, ("step", "set", "base", "stop"))
        self.assertEqual((stake_rules.OPS, stake_rules.SIDES, stake_rules.MODES),
                         (("gte", "lte"), ("loss", "gain"), ("reach", "back")))
        # 分的组和每种条件用得上的字段对得上
        written = {kind: set(plan_to_json(plan(rule(When(kind))))["rules"][0]["when"]) - {"kind"}
                   for kind in stake_rules.WHEN_KINDS}
        self.assertEqual(tuple(kind for kind in written if "count" in written[kind]), stake_rules.COUNT_KINDS)
        self.assertEqual(tuple(kind for kind in written if "op" in written[kind]), stake_rules.COMPARE_KINDS)
        self.assertEqual(tuple(kind for kind in written if "side" in written[kind]), stake_rules.TOTAL_KINDS)

    def test_what_others_call_is_spelled_as_agreed(self) -> None:
        """重放和接口是照着约好的写法用这些东西的：字段的名字、先后、默认值，参数的名字、哪些只能用关键字。"""
        blank = "When(kind='high', count=1, streak=True, op='gte', value=0.0, side='loss', mode='reach', repeat=False)"
        made = [
            (When("high"), blank),
            (Then("base"), "Then(kind='base', by=1, stake=0)"),
            (Rule("r1", True, When("high"), Then("base")),
             f"Rule(id='r1', on=True, when={blank}, then=Then(kind='base', by=1, stake=0))"),
            (Plan("p1", "方案", 100, 100, 100),
             "Plan(id='p1', name='方案', base=100, floor=100, cap=100, bankroll=100, stop_gain_wan=0, stop_gain_pct=0,"
             " stop_loss_wan=0, chase=0, rules=())"),
            (BossResult(KILL, 3, None), "BossResult(kind='kill', taps=3, payout=None)"),
            (Fired("r1", 2, 100), "Fired(rule_id='r1', times=2, stake=100)"),
        ]
        for one, written in made:
            with self.subTest(one=type(one).__name__):
                self.assertEqual(repr(one), written)
                self.assertEqual(hash(one), hash(dataclasses.replace(one)))  # 能当字典的键：相等按内容
                with self.assertRaises(dataclasses.FrozenInstanceError):  # 改不了
                    setattr(one, dataclasses.fields(one)[0].name, "x")

        def parameters(function: Any) -> list[str]:
            """参数的名字；只能用关键字的前面带个星号。"""
            return [("*" if parameter.kind is parameter.KEYWORD_ONLY else "") + name
                    for name, parameter in inspect.signature(function).parameters.items()]

        self.assertEqual(parameters(affordable), ["want", "*floor", "*low", "*bankroll", "*balance"])
        self.assertEqual((parameters(chased), parameters(gain_line)),
                         (["boss", "gap", "ratio", "*have"], ["plan", "start"]))
        self.assertEqual((parameters(RuleRun), parameters(RuleRun.settle)), (["plan"], ["self", "boss", "pnl"]))
        self.assertEqual([parameters(function) for function in (plan_from_json, plan_to_json, check_plans,
                                                                 plans_from_json, plans_to_json)],
                         [["data"], ["plan"], ["plans"], ["data"], ["plans"]])
        self.assertTrue(issubclass(PlanError, ValueError))
        self.assertIs(type(EXAMPLE_PLANS), tuple)
        run = RuleRun(plan(rule(When("timeout"))))
        self.assertEqual(run.settle(BossResult(kind=TIMEOUT, taps=3, payout=None), pnl=-150_000),
                         [Fired(rule_id="r1", times=1, stake=100_000)])

    def test_only_the_standard_library(self) -> None:
        """全部场次的重放在子进程里单独加载这个模块：只许依赖标准库，加载它不能带进 numpy、cv2 和来财别的模块。"""
        imported: set[str] = set()
        for node in ast.walk(ast.parse(Path(stake_rules.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                imported.add((node.module or "").split(".")[0])
        self.assertLessEqual(imported, set(sys.stdlib_module_names))
        code = ("import sys, app.services.whack.stake_rules as rules\n"
                "light = ('app', 'app.services', 'app.services.whack', rules.__name__)\n"
                "print(sorted(name for name in sys.modules if name.split('.')[0] in ('numpy', 'cv2')"
                " or name.split('.')[0] == 'app' and name not in light))")
        done = subprocess.run([sys.executable, "-X", "utf8", "-B", "-c", code], cwd=BACKEND, capture_output=True,
                              text=True, encoding="utf-8", timeout=120, check=False)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "[]"), done.stderr)


# -- JSON ---------------------------------------------------------------------------------------

EVERY_KIND = Plan(
    id="p-k3x9", name="每一种", base=50_000, floor=10_000, cap=200_000, bankroll=30, stop_gain_wan=3500,
    stop_gain_pct=18, stop_loss_wan=19_800, chase=800,
    rules=(
        Rule("r1", True, When("timeout", count=1, streak=True), Then("step", by=1)),
        Rule("r2", False, When("kill", count=2, streak=False), Then("step", by=-2)),
        Rule("r3", True, When("payout", count=1, streak=True, op="gte", value=300.0), Then("base")),
        Rule("r4", True, When("loss", count=3, streak=True), Then("set", stake=200_000)),
        Rule("r5", True, When("gain", count=50, streak=False), Then("stop")),
        Rule("r6", True, When("taps", count=2, streak=True, op="lte", value=20.5), Then("set", stake=10_000)),
        Rule("r7", True, When("net", side="loss", mode="reach", value=300.0, repeat=True), Then("step", by=5)),
        Rule("r8", True, When("pnl", side="gain", mode="back", value=0.5, repeat=False), Then("step", by=-5)),
        Rule("r9", True, When("drawdown", value=3000.0), Then("base")),
        Rule("r10", True, When("high"), Then("base")),
    ),
)
# 规范形式：每种条件、每种动作只带它用得上的字段
EVERY_KIND_JSON = {
    "id": "p-k3x9", "name": "每一种", "base": 50000, "floor": 10000, "cap": 200000, "bankroll": 30,
    "stop_gain_wan": 3500, "stop_gain_pct": 18, "stop_loss_wan": 19800, "chase": 800,
    "rules": [
        {"id": "r1", "on": True, "when": {"kind": "timeout", "count": 1, "streak": True},
         "then": {"kind": "step", "by": 1}},
        {"id": "r2", "on": False, "when": {"kind": "kill", "count": 2, "streak": False},
         "then": {"kind": "step", "by": -2}},
        {"id": "r3", "on": True, "when": {"kind": "payout", "op": "gte", "value": 300, "count": 1, "streak": True},
         "then": {"kind": "base"}},
        {"id": "r4", "on": True, "when": {"kind": "loss", "count": 3, "streak": True},
         "then": {"kind": "set", "stake": 200000}},
        {"id": "r5", "on": True, "when": {"kind": "gain", "count": 50, "streak": False}, "then": {"kind": "stop"}},
        {"id": "r6", "on": True, "when": {"kind": "taps", "op": "lte", "value": 20.5, "count": 2, "streak": True},
         "then": {"kind": "set", "stake": 10000}},
        {"id": "r7", "on": True,
         "when": {"kind": "net", "side": "loss", "mode": "reach", "value": 300, "repeat": True},
         "then": {"kind": "step", "by": 5}},
        {"id": "r8", "on": True,
         "when": {"kind": "pnl", "side": "gain", "mode": "back", "value": 0.5, "repeat": False},
         "then": {"kind": "step", "by": -5}},
        {"id": "r9", "on": True, "when": {"kind": "drawdown", "value": 3000}, "then": {"kind": "base"}},
        {"id": "r10", "on": True, "when": {"kind": "high"}, "then": {"kind": "base"}},
    ],
}

# 规格里定的四个示例，逐字
EXAMPLES_JSON = [
    {"id": "ex-timeout", "name": "超时升一档，打掉回起始档", "base": 50000, "floor": 10000, "cap": 200000,
     "bankroll": 100, "stop_gain_wan": 0, "stop_gain_pct": 0, "stop_loss_wan": 0, "chase": 0,
     "rules": [
         {"id": "r1", "on": True, "when": {"kind": "timeout", "count": 1, "streak": True},
          "then": {"kind": "step", "by": 1}},
         {"id": "r2", "on": True, "when": {"kind": "kill", "count": 1, "streak": True}, "then": {"kind": "base"}},
     ]},
    {"id": "ex-net", "name": "大怪盈亏每多亏 300 次升一档，每多赚 300 次降一档", "base": 50000, "floor": 10000,
     "cap": 200000, "bankroll": 100, "stop_gain_wan": 0, "stop_gain_pct": 0, "stop_loss_wan": 0, "chase": 0,
     "rules": [
         {"id": "r1", "on": True,
          "when": {"kind": "net", "side": "loss", "mode": "reach", "value": 300, "repeat": True},
          "then": {"kind": "step", "by": 1}},
         {"id": "r2", "on": True,
          "when": {"kind": "net", "side": "gain", "mode": "reach", "value": 300, "repeat": True},
          "then": {"kind": "step", "by": -1}},
     ]},
    {"id": "ex-payout", "name": "打出 300 倍以上回起始档，连着 2 只超时降一档", "base": 100000, "floor": 10000,
     "cap": 200000, "bankroll": 100, "stop_gain_wan": 0, "stop_gain_pct": 0, "stop_loss_wan": 0, "chase": 0,
     "rules": [
         {"id": "r1", "on": True, "when": {"kind": "payout", "op": "gte", "value": 300, "count": 1, "streak": True},
          "then": {"kind": "base"}},
         {"id": "r2", "on": True, "when": {"kind": "timeout", "count": 2, "streak": True},
          "then": {"kind": "step", "by": -1}},
     ]},
    {"id": "ex-flat", "name": "一直用 5 万档", "base": 50000, "floor": 10000, "cap": 200000, "bankroll": 100,
     "stop_gain_wan": 0, "stop_gain_pct": 0, "stop_loss_wan": 0, "chase": 0, "rules": []},
]


class JsonCase(unittest.TestCase):
    def test_round_trip(self) -> None:
        self.assertEqual(plan_to_json(EVERY_KIND), EVERY_KIND_JSON)
        self.assertEqual(plan_from_json(EVERY_KIND_JSON), EVERY_KIND)
        # 真的写成文字再读回来也一样；读的时候不动给它的那一份
        text = json.dumps(plan_to_json(EVERY_KIND), ensure_ascii=False)
        data = json.loads(text)
        self.assertEqual(plan_from_json(data), EVERY_KIND)
        self.assertEqual(data, json.loads(text))
        self.assertEqual(plans_from_json(plans_to_json([EVERY_KIND, plan()])), [EVERY_KIND, plan()])
        self.assertEqual(plans_to_json([plan()]), {"plans": [plan_to_json(plan())]})

    def test_a_value_is_written_whole_when_it_is(self) -> None:
        """要比的数里面一律是小数；写出去时是整数就写成整数（300，不是 300.0）。"""
        read = plan_from_json(with_rule(rule_json(when={"kind": "payout", "value": 300})))
        self.assertIs(type(read.rules[0].when.value), float)
        whole = plan_to_json(read)["rules"][0]["when"]["value"]
        self.assertEqual((whole, type(whole)), (300, int))
        self.assertIn('"value": 300,', json.dumps(plan_to_json(read)))
        part = plan_to_json(plan(rule(When("pnl", value=0.5))))["rules"][0]["when"]["value"]
        self.assertEqual((part, type(part)), (0.5, float))

    def test_what_is_left_out_has_defaults(self) -> None:
        read = plan_from_json(plan_json())
        self.assertEqual((read.bankroll, read.stop_gain_wan, read.stop_gain_pct, read.stop_loss_wan, read.chase, read.rules),
                         (100, 0, 0, 0, 0, ()))
        self.assertEqual(when_of({"kind": "timeout"}), When("timeout", count=1, streak=True))
        self.assertEqual(when_of({"kind": "payout", "value": 300}),
                         When("payout", count=1, streak=True, op="gte", value=300.0))
        self.assertEqual(when_of({"kind": "taps", "value": 150, "op": "lte"}), When("taps", op="lte", value=150.0))
        self.assertEqual(when_of({"kind": "net", "value": 300}),
                         When("net", side="loss", mode="reach", value=300.0, repeat=False))
        self.assertEqual(when_of({"kind": "pnl"}), When("pnl", value=0.0))  # 没写的数是 0：亏到 0 万也是一个数
        self.assertEqual(then_of({"kind": "step"}), Then("step", by=1))

    def test_fields_a_kind_does_not_use_are_not_looked_at(self) -> None:
        """别的种类的字段带着也行，写得再不对也不报错；读进来以后它们是默认值。"""
        junk = {"count": 0, "streak": "no", "op": "about", "value": "很多", "side": 5, "mode": None, "repeat": "yes"}
        self.assertEqual(when_of({**junk, "kind": "high"}), When("high"))
        self.assertEqual(when_of({**junk, "kind": "timeout", "count": 2, "streak": False}),
                         When("timeout", count=2, streak=False))
        self.assertEqual(when_of({**junk, "kind": "drawdown", "value": 3000}), When("drawdown", value=3000.0))
        back = {**junk, "kind": "net", "value": 300, "side": "gain", "mode": "back", "repeat": False}
        self.assertEqual(when_of(back), When("net", side="gain", mode="back", value=300.0))
        self.assertEqual(when_of({**junk, "kind": "taps", "count": 2, "streak": True, "op": "lte", "value": 20}),
                         When("taps", count=2, op="lte", value=20.0))
        self.assertEqual(then_of({"kind": "base", "by": 0, "stake": "很高"}), Then("base"))
        self.assertEqual(then_of({"kind": "stop", "by": 99}), Then("stop"))
        self.assertEqual(then_of({"kind": "step", "by": -2, "stake": 7}), Then("step", by=-2))
        self.assertEqual(then_of({"kind": "set", "stake": 100_000, "by": 99}), Then("set", stake=100_000))
        # 方案和规则里不认识的键也不看
        self.assertEqual(plan_from_json(with_rule(rule_json(note="备注"), note="备注")), plan(rule(When("timeout"))))

    def test_whole_numbers(self) -> None:
        """整数的字段：JSON 里的 3.0 当 3（3.5 和布尔不行，见下面不合格的那些）。"""
        read = plan_from_json(plan_json(
            base=50000.0, floor=10000.0, cap=200000.0, bankroll=30.0, stop_gain_wan=3500.0, stop_gain_pct=18.0,
            stop_loss_wan=0.0, chase=800.0, rules=[rule_json(when={"kind": "timeout", "count": 3.0}, then={"kind": "step", "by": -2.0}),
                   rule_json(id="r2", then={"kind": "set", "stake": 100000.0})]))
        numbers = (read.base, read.floor, read.cap, read.bankroll, read.stop_gain_wan, read.stop_gain_pct,
                   read.stop_loss_wan, read.chase, read.rules[0].when.count, read.rules[0].then.by,
                   read.rules[1].then.stake)
        self.assertEqual(numbers, (50_000, 10_000, 200_000, 30, 3500, 18, 0, 800, 3, -2, 100_000))
        self.assertEqual({type(number) for number in numbers}, {int})

    def test_names_are_trimmed(self) -> None:
        self.assertEqual(plan_from_json(plan_json(name="  超时升一档\t")).name, "超时升一档")
        self.assertEqual(plan_from_json(plan_json(name=" " + "字" * 40 + " ")).name, "字" * 40)

    def test_the_ends_of_every_range_are_allowed(self) -> None:
        good = [
            plan_json(id="a"), plan_json(id="A-z_0" * 8), plan_json(name="字" * 40),
            *[plan_json(base=stake, floor=stake, cap=stake) for stake in stake_rules.STAKES],
            plan_json(floor=100, cap=200_000), plan_json(bankroll=0), plan_json(bankroll=1_000_000),
            plan_json(stop_gain_wan=10_000_000, stop_loss_wan=10_000_000),
            plan_json(stop_gain_pct=0, chase=0), plan_json(stop_gain_pct=1, chase=1),
            plan_json(stop_gain_pct=10_000, chase=100_000),
            plan_json(rules=[rule_json(id=f"r{number}") for number in range(20)]),
            *[with_rule(rule_json(when=when)) for when in (
                {"kind": "timeout", "count": 1}, {"kind": "kill", "count": 50},
                {"kind": "payout", "value": 1}, {"kind": "payout", "value": 5000}, {"kind": "payout", "value": 2.5},
                {"kind": "taps", "value": 1}, {"kind": "taps", "value": 2000},
                {"kind": "net", "value": 0}, {"kind": "net", "value": 1_000_000},
                {"kind": "net", "value": 1, "repeat": True}, {"kind": "net", "mode": "back", "value": 0},
                {"kind": "pnl", "value": 0}, {"kind": "pnl", "value": 10_000_000}, {"kind": "pnl", "value": 0.5},
                {"kind": "pnl", "side": "gain", "value": 10_000_000, "repeat": True},
                {"kind": "drawdown", "value": 1}, {"kind": "drawdown", "value": 10_000_000},
            )],
            *[with_rule(rule_json(then={"kind": "step", "by": by})) for by in (-5, -1, 1, 5)],
            *[with_rule(rule_json(then={"kind": "set", "stake": stake})) for stake in (10_000, 50_000, 200_000)],
            with_rule(rule_json(then={"kind": "set", "stake": 100}), floor=100),
        ]
        for data in good:
            with self.subTest(data=data):
                self.assertEqual(problem_of(data), "")

    def test_what_is_wrong_with_a_plan(self) -> None:
        """每一句都有触发它的输入。说的话一个字都不能差：页面上的检查说的是同样的句子。"""
        cases: list[tuple[str, list[Any]]] = [
            ("方案的格式不对", [
                None, [], "方案", 5, [plan_json()],
                *[without(plan_json(), key) for key in ("id", "name", "base", "floor", "cap")],
                plan_json(id=7), plan_json(id=None), plan_json(name=None), plan_json(name=["方案"]),
                plan_json(base="50000"), plan_json(base=True), plan_json(floor=None), plan_json(cap=[200_000]),
                plan_json(bankroll="100"), plan_json(bankroll=None), plan_json(bankroll=True),
                plan_json(stop_gain_wan=False), plan_json(stop_loss_wan={}),
                plan_json(stop_gain_pct="18"), plan_json(stop_gain_pct=None), plan_json(chase=True),
                plan_json(chase=[800]),
                plan_json(rules={}), plan_json(rules="r1"), plan_json(rules=None),
            ]),
            ("方案要有名字", [plan_json(name=""), plan_json(name="  \t ")]),
            ("方案名最多 40 个字", [plan_json(name="字" * 41), plan_json(name="a" * 400)]),
            ("方案的 id 不合格", [plan_json(id=""), plan_json(id="有中文"), plan_json(id="a b"), plan_json(id="p.1"),
                             plan_json(id="a" * 41), plan_json(id="p1\n")]),
            ("起始档要是游戏里有的档", [plan_json(base=500), plan_json(base=0), plan_json(base=-50_000),
                                plan_json(base=50_000.5), plan_json(base=400_000), plan_json(base=float("nan"))]),
            ("最低档要是游戏里有的档", [plan_json(floor=5), plan_json(floor=10_000.5), plan_json(floor=20_000)]),
            ("最高档要是游戏里有的档", [plan_json(cap=300_000), plan_json(cap=150_000), plan_json(cap=10**400)]),
            ("最低档不能高于起始档", [plan_json(floor=100_000), plan_json(base=100, floor=1_000)]),
            ("最高档不能低于起始档", [plan_json(cap=10_000), plan_json(base=200_000, cap=100_000)]),
            ("余额倍数要在 0 到 1000000 之间", [plan_json(bankroll=-1), plan_json(bankroll=1_000_001),
                                      plan_json(bankroll=1.5), plan_json(bankroll=float("inf"))]),
            ("赚到多少万就停要在 0 到 10000000 之间", [plan_json(stop_gain_wan=-1), plan_json(stop_gain_wan=10_000_001),
                                           plan_json(stop_gain_wan=0.5)]),
            ("赚到本金的百分之几就停要在 0 到 10000 之间", [plan_json(stop_gain_pct=-1), plan_json(stop_gain_pct=10_001),
                                               plan_json(stop_gain_pct=18.5), plan_json(stop_gain_pct=float("nan"))]),
            ("亏到多少万就停要在 0 到 10000000 之间", [plan_json(stop_loss_wan=-1), plan_json(stop_loss_wan=10_000_001),
                                           plan_json(stop_loss_wan=0.5)]),
            ("追分的倍数要在 0 到 100000 之间", [plan_json(chase=-1), plan_json(chase=100_001), plan_json(chase=800.5),
                                       plan_json(chase=float("inf"))]),
            ("规则最多 20 条", [plan_json(rules=[rule_json(id=f"r{number}") for number in range(21)])]),
            ("规则的 id 重复了", [plan_json(rules=[rule_json(), rule_json()]),
                            plan_json(rules=[rule_json(), rule_json(id="r2"), rule_json(on=False)])]),
        ]
        for problem, bad in cases:
            for data in bad:
                with self.subTest(problem=problem, data=data):
                    self.assertEqual(problem_of(data), problem)

    def test_what_is_wrong_with_a_rule(self) -> None:
        """规则里的问题前面说是第几条。"""

        def when(**fields: Any) -> dict[str, Any]:
            return with_rule(rule_json(when=fields))

        def then(**fields: Any) -> dict[str, Any]:
            return with_rule(rule_json(then=fields))

        cases: list[tuple[str, list[Any]]] = [
            ("格式不对", [
                with_rule("r1"), with_rule(["r1"]), with_rule(5), plan_json(rules=[None]),
                *[with_rule(without(rule_json(), key)) for key in ("id", "on", "when", "then")],
                with_rule(rule_json(id=1)), with_rule(rule_json(id="")), with_rule(rule_json(id="第一条")),
                with_rule(rule_json(id="r" * 41)), with_rule(rule_json(id="r1\n")),
                with_rule(rule_json(on=1)), with_rule(rule_json(on="true")), with_rule(rule_json(on=None)),
                with_rule({**rule_json(), "when": "timeout"}), with_rule({**rule_json(), "when": ["timeout"]}),
                with_rule({**rule_json(), "then": "step"}), with_rule({**rule_json(), "then": None}),
                with_rule({**rule_json(), "when": {"count": 1}}), with_rule({**rule_json(), "then": {"by": 1}}),
                when(kind=5), when(kind=None), then(kind=["step"]),
                # 这一种条件、这一种动作用得上的字段，类型不对
                when(kind="timeout", count="2"), when(kind="timeout", count=True), when(kind="kill", count=None),
                when(kind="timeout", streak=1), when(kind="loss", streak="yes"),
                when(kind="payout", value="300"), when(kind="payout", value=None), when(kind="taps", value=True),
                when(kind="payout", value=300, op="eq"), when(kind="taps", value=150, op=1),
                when(kind="net", value=300, side="up"), when(kind="pnl", value=300, side=None),
                when(kind="net", value=300, mode="near"), when(kind="pnl", value=300, mode=0),
                when(kind="net", value=300, repeat=1), when(kind="pnl", value=300, repeat="yes"),
                when(kind="drawdown", value=[3000]),
                then(kind="step", by="1"), then(kind="step", by=True), then(kind="step", by=None),
                then(kind="set", stake="50000"), then(kind="set", stake=False),
            ]),
            ("不认识的条件", [when(kind="sometimes"), when(kind=""), when(kind="TIMEOUT"), when(kind="stop")]),
            ("不认识的动作", [then(kind="jump"), then(kind=""), then(kind="timeout")]),
            ("满几只要在 1 到 50 之间", [
                when(kind="timeout", count=0), when(kind="kill", count=51), when(kind="loss", count=-1),
                when(kind="gain", count=2.5), when(kind="payout", value=300, count=0),
                when(kind="taps", value=150, count=51),
            ]),
            ("倍数要在 1 到 5000 之间", [when(kind="payout", value=0.5), when(kind="payout", value=5000.5),
                                when(kind="payout", value=-300), when(kind="payout"),
                                when(kind="payout", value=float("nan"))]),
            ("下数要在 1 到 2000 之间", [when(kind="taps", value=0), when(kind="taps", value=2001),
                                when(kind="taps")]),
            ("次数要在 0 到 1000000 之间", [when(kind="net", value=-1), when(kind="net", value=1_000_001),
                                   when(kind="net", value=float("inf"))]),
            ("金额要在 0 到 10000000 万之间", [when(kind="pnl", value=-0.5), when(kind="pnl", value=10_000_001)]),
            ("金额要在 1 到 10000000 万之间", [when(kind="drawdown", value=0), when(kind="drawdown", value=0.5),
                                    when(kind="drawdown", value=10_000_001), when(kind="drawdown")]),
            ("「每多这么多再触发一次」的数不能小于 1", [
                when(kind="net", value=0, repeat=True), when(kind="net", value=0.5, repeat=True),
                when(kind="pnl", side="gain", value=0.99, repeat=True), when(kind="pnl", repeat=True),
            ]),
            ("「回到…以内」不能和「每多这么多再触发一次」一起用", [
                when(kind="net", mode="back", value=300, repeat=True),
                when(kind="pnl", side="gain", mode="back", value=2000, repeat=True),
                when(kind="net", mode="back", value=0, repeat=True),
            ]),
            ("升降的档数要在 1 到 5 之间", [then(kind="step", by=0), then(kind="step", by=6), then(kind="step", by=-6),
                                 then(kind="step", by=1.5), then(kind="step", by=0.0)]),
            ("要设成的档不在最低档和最高档之间", [
                then(kind="set", stake=1_000), then(kind="set", stake=100), then(kind="set"),
                then(kind="set", stake=500), then(kind="set", stake=75_000), then(kind="set", stake=50_000.5),
                with_rule(rule_json(then={"kind": "set", "stake": 200_000}), cap=100_000),
                with_rule(rule_json(then={"kind": "set", "stake": 10_000}), floor=50_000),
            ]),
        ]
        for problem, bad in cases:
            for data in bad:
                with self.subTest(problem=problem, data=data):
                    self.assertEqual(problem_of(data), f"第 1 条规则：{problem}")

    def test_a_problem_names_the_rule_by_its_place(self) -> None:
        good, bad = rule_json(), rule_json(id="r9", when={"kind": "sometimes"})
        self.assertEqual(problem_of(plan_json(rules=[good, rule_json(id="r2"), bad])), "第 3 条规则：不认识的条件")
        self.assertEqual(problem_of(plan_json(rules=[good, "r2", bad])), "第 2 条规则：格式不对")
        worse = rule_json(id="r8", then={"kind": "step", "by": 9})
        self.assertEqual(problem_of(plan_json(rules=[worse, bad])), "第 1 条规则：升降的档数要在 1 到 5 之间")
        self.assertEqual(problem_of(plan_json(rules=[bad, worse])), "第 1 条规则：不认识的条件")
        # 关着的规则也要合格
        self.assertEqual(problem_of(plan_json(rules=[good, {**bad, "on": False}])), "第 2 条规则：不认识的条件")

    def test_the_first_thing_wrong_is_the_one_told(self) -> None:
        """一个方案好几处不对时说哪一句，先后是固定的。每一行：两处不对，说的是前一处。"""
        many = [rule_json(id=f"r{number}") for number in range(21)]
        doubled = [rule_json(), rule_json()]
        cases: list[tuple[Any, str]] = [
            # 形状先于内容
            (plan_json(name="", base="5 万"), "方案的格式不对"),
            (plan_json(name="", rules="r1"), "方案的格式不对"),
            # 方案自己的：名字、id、三个档、档的大小、余额倍数、止盈（万、本金的百分之几）、止损、追分
            (plan_json(name="", id="有中文"), "方案要有名字"),
            (plan_json(name="字" * 41, id="有中文"), "方案名最多 40 个字"),
            (plan_json(id="有中文", base=500), "方案的 id 不合格"),
            (plan_json(base=500, floor=5, cap=3), "起始档要是游戏里有的档"),
            (plan_json(floor=5, cap=3), "最低档要是游戏里有的档"),
            (plan_json(cap=3, bankroll=-1), "最高档要是游戏里有的档"),
            (plan_json(base=10_000, floor=50_000, cap=1_000), "最低档不能高于起始档"),
            (plan_json(cap=10_000, bankroll=-1), "最高档不能低于起始档"),
            (plan_json(bankroll=-1, stop_gain_wan=-1), "余额倍数要在 0 到 1000000 之间"),
            (plan_json(stop_gain_wan=-1, stop_gain_pct=-1), "赚到多少万就停要在 0 到 10000000 之间"),
            (plan_json(stop_gain_pct=-1, stop_loss_wan=-1), "赚到本金的百分之几就停要在 0 到 10000 之间"),
            (plan_json(stop_loss_wan=-1, chase=-1), "亏到多少万就停要在 0 到 10000000 之间"),
            (plan_json(chase=-1, rules=many), "追分的倍数要在 0 到 100000 之间"),
            # 方案自己的先于规则；规则：条数、每条的形状、id 重复、每条的内容
            (plan_json(name="", rules=["r1"]), "方案要有名字"),
            (plan_json(rules=[*many[:20], "r21"]), "规则最多 20 条"),
            (plan_json(rules=[*doubled, "r3"]), "第 3 条规则：格式不对"),
            (plan_json(rules=[rule_json(when={"kind": "sometimes"}), *doubled]), "规则的 id 重复了"),
            # 一条规则里：认条件、认动作、字段的形状、条件的内容（满几只、要比的数、每多…）、动作的内容
            (with_rule(rule_json(when={"kind": "sometimes"}, then={"kind": "jump"})), "第 1 条规则：不认识的条件"),
            (with_rule(rule_json(when={"kind": "timeout", "count": "2"}, then={"kind": "jump"})),
             "第 1 条规则：不认识的动作"),
            (with_rule(rule_json(when={"kind": "timeout", "count": 0}, then={"kind": "step", "by": "1"})),
             "第 1 条规则：格式不对"),
            (with_rule(rule_json(when={"kind": "payout", "count": 0, "value": 0})), "第 1 条规则：满几只要在 1 到 50 之间"),
            (with_rule(rule_json(when={"kind": "net", "value": -1, "repeat": True})),
             "第 1 条规则：次数要在 0 到 1000000 之间"),
            (with_rule(rule_json(when={"kind": "net", "mode": "back", "value": 0.5, "repeat": True})),
             "第 1 条规则：「回到…以内」不能和「每多这么多再触发一次」一起用"),
            (with_rule(rule_json(when={"kind": "net", "value": 0.5, "repeat": True}, then={"kind": "step", "by": 0})),
             "第 1 条规则：「每多这么多再触发一次」的数不能小于 1"),
            (with_rule(rule_json(when={"kind": "drawdown", "value": 0}, then={"kind": "set", "stake": 5})),
             "第 1 条规则：金额要在 1 到 10000000 万之间"),
        ]
        for data, problem in cases:
            with self.subTest(problem=problem, data=data):
                self.assertEqual(problem_of(data), problem)

    def test_the_whole_list(self) -> None:
        twenty = [plan(id=f"p{number}") for number in range(20)]
        check_plans([])
        check_plans(twenty)
        check_plans(EXAMPLE_PLANS)
        with self.assertRaises(PlanError) as raised:
            check_plans([*twenty, plan(id="p20")])
        self.assertEqual(str(raised.exception), "方案最多 20 个")
        with self.assertRaises(PlanError) as raised:  # 名字一样没关系，id 一样不行
            check_plans([plan(), plan(id="p2"), plan(name="另一个")])
        self.assertEqual(str(raised.exception), "方案的 id 重复了")
        check_plans([plan(), plan(id="p2")])

    def test_a_file_keeps_what_it_can(self) -> None:
        """读文件：坏的一条略过并记一条日志，其余留下。"""
        data = {"plans": [plan_json(), {"id": "x"}, plan_json(name="重复"), plan_json(id="p2", name="二", base=500),
                          plan_json(id="p3", name="三", rules=[rule_json()]), "方案"]}
        with mock.patch("app.services.whack.stake_rules.logger") as logger:
            plans = plans_from_json(data)
        self.assertEqual([(one.id, one.name, len(one.rules)) for one in plans], [("p1", "方案", 0), ("p3", "三", 1)])
        written = [call.args[0] % call.args[1:] for call in logger.warning.call_args_list]
        self.assertEqual(written, [
            "略过 replay_plans.json 里的第 2 个方案：方案的格式不对",
            "略过 replay_plans.json 里的第 3 个方案：它的 id p1 和前面的重复了",
            "略过 replay_plans.json 里的第 4 个方案：起始档要是游戏里有的档",
            "略过 replay_plans.json 里的第 6 个方案：方案的格式不对",
        ])
        check_plans(plans)

    def test_a_file_with_too_many_keeps_the_first_ones(self) -> None:
        """读出来的一定过得了 check_plans：坏的不占名额，满了以后的不读。"""
        data = {"plans": ["坏的", *[plan_json(id=f"p{number}") for number in range(25)]]}
        with mock.patch("app.services.whack.stake_rules.logger") as logger:
            plans = plans_from_json(data)
        self.assertEqual([one.id for one in plans], [f"p{number}" for number in range(20)])
        written = [call.args[0] % call.args[1:] for call in logger.warning.call_args_list]
        self.assertEqual(written, ["略过 replay_plans.json 里的第 1 个方案：方案的格式不对",
                                   "replay_plans.json 里的方案超过 20 个，从第 22 个起没有读"])
        check_plans(plans)

    def test_a_file_of_another_shape_has_no_plans(self) -> None:
        with mock.patch("app.services.whack.stake_rules.logger") as logger:
            self.assertEqual(plans_from_json(None), [])  # 没有这个文件
            self.assertEqual(plans_from_json({"plans": []}), [])
            self.assertEqual(logger.warning.call_count, 0)
            for number, data in enumerate(([], "plans", 5, {}, {"flows": []}, {"plans": "all"}, {"plans": None},
                                           [plan_json()]), 1):
                with self.subTest(data=data):
                    self.assertEqual(plans_from_json(data), [])
                    self.assertEqual(logger.warning.call_count, number)

    def test_the_examples(self) -> None:
        """示例照规格里定的四个：都合格，能来回，放在一起也过得了整份的检查。"""
        self.assertEqual([plan_to_json(example) for example in EXAMPLE_PLANS], EXAMPLES_JSON)
        for example in EXAMPLE_PLANS:
            with self.subTest(example=example.id):
                self.assertEqual(plan_from_json(plan_to_json(example)), example)
                self.assertTrue(all(type(one.when.value) is float for one in example.rules))
        check_plans(EXAMPLE_PLANS)
        self.assertEqual(plans_from_json(plans_to_json(EXAMPLE_PLANS)), list(EXAMPLE_PLANS))


# -- 规则在一场里怎么走 ---------------------------------------------------------------------------


class BossCase(unittest.TestCase):
    def test_what_a_boss_made(self) -> None:
        """这只的盈亏（次）：我们打掉、知道倍数的是「倍数 − 实扣下数」，别的都是「−实扣下数」。"""
        self.assertEqual(killed(300.0, 141).net, 159.0)
        self.assertEqual(killed(92.4, 100).net, 92.4 - 100)
        self.assertEqual(escaped(141).net, -141.0)
        self.assertEqual(stolen(12).net, -12.0)
        self.assertEqual(unsure(7).net, -7.0)
        self.assertEqual(killed(None, 30).net, -30.0)  # 打掉了，倍数没读到：按 0 算
        self.assertEqual(BossResult(STOLEN, 10, 300.0).net, -10.0)  # 不是我们打掉的：倍数不算
        self.assertEqual(escaped(0).net, 0.0)
        for boss in (killed(300, 141), escaped(141), escaped(0)):
            self.assertIs(type(boss.net), float)


class StartCase(unittest.TestCase):
    def test_how_a_session_starts(self) -> None:
        run = RuleRun(plan(rule(When("timeout")), rule(When("kill"), DOWN, "r2", on=False), base=100_000))
        self.assertEqual((run.stake, run.stopped, run.stopped_by, run.net, run.peak), (100_000, False, None, 0.0, 0))
        self.assertEqual(run.fires, {"r1": 0, "r2": 0})  # 方案里每条规则都有，关着的也有
        self.assertEqual(RuleRun(plan()).fires, {})

    def test_two_sessions_do_not_share_anything(self) -> None:
        same = plan(rule(When("timeout", count=2)))
        first, second = RuleRun(same), RuleRun(same)
        self.assertEqual(fired_on(first, [escaped(), escaped()]), [2])
        self.assertEqual((first.stake, first.fires, first.net), (100_000, {"r1": 1}, -200.0))
        self.assertEqual((second.stake, second.fires, second.net), (50_000, {"r1": 0}, 0.0))
        self.assertEqual(fired_on(second, [escaped(), escaped()]), [2])  # 它的计数是从头数的

    def test_a_plan_that_cannot_run(self) -> None:
        """没经过 plan_from_json 的方案：会让档位出格、或者算不下去的，一开始就不让跑。"""
        bad = [
            plan(base=500), plan(floor=5), plan(cap=150_000), plan(floor=100_000), plan(cap=10_000),
            plan(rule(When("sometimes"))), plan(rule(When("timeout"), Then("jump"))),
            plan(rule(When("timeout"), Then("set", stake=1_000))), plan(rule(When("timeout"), Then("set", stake=500))),
            plan(rule(When("timeout"), Then("set"))),
            plan(rule(When("net", value=0.0, repeat=True))), plan(rule(When("pnl", value=0.5, repeat=True))),
        ]
        for one in bad:
            with self.subTest(plan=one), self.assertRaises(PlanError):
                RuleRun(one)
        # 关着的规则不看
        RuleRun(plan(rule(When("sometimes"), Then("jump"), on=False)))


class CountingCase(unittest.TestCase):
    """看这一只的条件：满几只触发一次。"""

    def run_of(self, when: When) -> RuleRun:
        return RuleRun(plan(rule(when)))

    def holds(self, when: When, boss: BossResult) -> bool:
        """开场第一只就是 boss：一条「满 1 只」的规则触发没有。"""
        return bool(self.run_of(when).settle(boss, 0))

    def test_every_one_when_the_count_is_one(self) -> None:
        run = self.run_of(When("timeout"))
        self.assertEqual(fired_on(run, [escaped(), escaped(), killed(), stolen(), escaped()]), [1, 2, 5])
        self.assertEqual(run.fires, {"r1": 3})
        run = self.run_of(When("kill"))
        self.assertEqual(fired_on(run, [escaped(), killed(), killed(None), stolen(), unsure()]), [2, 3])

    def test_two_in_a_row(self) -> None:
        """连续 2 只：触发以后清零，第 3 只不算，第 4 只再触发；中间断了重数。"""
        run = self.run_of(When("timeout", count=2))
        self.assertEqual(fired_on(run, [escaped(), escaped(), escaped(), escaped(), escaped()]), [2, 4])
        self.assertEqual(run.fires, {"r1": 2})
        run = self.run_of(When("timeout", count=2))
        bosses = [escaped(), killed(), escaped(), escaped(), killed(), escaped(), escaped()]
        self.assertEqual(fired_on(run, bosses), [4, 7])

    def test_three_in_all(self) -> None:
        """累计 3 只：中间不成立的不清零。"""
        run = self.run_of(When("timeout", count=3, streak=False))
        bosses = [escaped(), killed(), escaped(), killed(), killed(), escaped(),  # 第 1、3、6 只超时
                  escaped(), killed(), escaped(), escaped(),  # 第 7、9、10 只
                  killed(), escaped()]
        self.assertEqual(fired_on(run, bosses), [6, 10])
        # 同一串，要连着的：只有第 9、10 只是连着的两只，凑不够 3 只
        self.assertEqual(fired_on(self.run_of(When("timeout", count=3)), bosses), [])

    def test_a_stolen_or_uncertain_boss_breaks_a_streak(self) -> None:
        """任何一只打完的大怪都算一只：被抢的、不确定的也让「连续」断掉。"""
        for breaker in (stolen(), unsure(), escaped(), killed(None)):
            with self.subTest(breaker=breaker):
                run = self.run_of(When("gain", count=2))
                self.assertEqual(fired_on(run, [killed(300.0), breaker, killed(300.0), killed(300.0)]), [4])
        self.assertEqual(fired_on(self.run_of(When("gain", count=2)), [killed(300.0), killed(300.0)]), [2])
        # 累计的不断
        run = self.run_of(When("gain", count=2, streak=False))
        self.assertEqual(fired_on(run, [killed(300.0), stolen(), unsure(), killed(300.0)]), [4])

    def test_the_payout_at_least_or_at_most(self) -> None:
        at_least, at_most = When("payout", op="gte", value=300.0), When("payout", op="lte", value=50.0)
        cases = (
            (at_least, killed(300.0), True), (at_least, killed(1260.0), True), (at_least, killed(299.99), False),
            (at_most, killed(50.0), True), (at_most, killed(12.5), True), (at_most, killed(50.01), False),
            # 倍数不知道、不是我们打掉的：哪一种都不成立（「至多」也不成立）
            (at_least, killed(None), False), (at_most, killed(None), False),
            (at_least, escaped(), False), (at_most, escaped(), False), (at_most, stolen(), False),
            (at_least, BossResult(STOLEN, 100, 500.0), False), (at_most, BossResult(UNCERTAIN, 100, 10.0), False),
        )
        for when, boss, holds in cases:
            with self.subTest(op=when.op, boss=boss):
                self.assertIs(self.holds(when, boss), holds)

    def test_big_payouts_in_a_row(self) -> None:
        run = self.run_of(When("payout", count=2, op="gte", value=300.0))
        bosses = [killed(300.0), killed(100.0), killed(300.0), killed(None), killed(500.0), killed(300.0)]
        self.assertEqual(fired_on(run, bosses), [6])

    def test_lost_or_gained_goes_by_the_net_of_the_boss(self) -> None:
        cases = (
            (killed(100.0, 150), "loss"),  # 打掉了，倍数不够下数
            (killed(200.0, 150), "gain"),
            (killed(150.0, 150), None),  # 正好不赚不亏：哪个都不算
            (escaped(10), "loss"), (stolen(10), "loss"), (unsure(10), "loss"),  # 没打掉的，花了钱就是亏
            (killed(None, 10), "loss"),  # 倍数没读到：按 0 算
            (escaped(0), None),  # 一下都没扣钱
        )
        for boss, side in cases:
            with self.subTest(boss=boss):
                self.assertIs(self.holds(When("loss"), boss), side == "loss")
                self.assertIs(self.holds(When("gain"), boss), side == "gain")

    def test_the_taps(self) -> None:
        many, few = When("taps", op="gte", value=150.0), When("taps", op="lte", value=20.0)
        cases = (
            (many, escaped(150), True), (many, escaped(149), False), (many, killed(100.0, 151), True),
            (many, stolen(500), True),  # 怎么完的都算
            (few, killed(100.0, 20), True), (few, escaped(21), False), (few, unsure(0), True),
        )
        for when, boss, holds in cases:
            with self.subTest(op=when.op, boss=boss):
                self.assertIs(self.holds(when, boss), holds)

    def test_each_rule_counts_for_itself(self) -> None:
        run = RuleRun(plan(rule(When("timeout", count=2), UP, "streak"),
                           rule(When("timeout", count=3, streak=False), UP, "total")))
        fired = [[one.rule_id for one in run.settle(boss, 0)]
                 for boss in (escaped(), escaped(), killed(), escaped(), escaped())]
        self.assertEqual(fired, [[], ["streak"], [], ["total"], ["streak"]])
        self.assertEqual(run.fires, {"streak": 2, "total": 1})


class RunningTotalCase(unittest.TestCase):
    """看累计的条件：大怪盈亏（次）、本场盈亏（万）、回落、回到最高点。"""

    def run_of(self, when: When) -> RuleRun:
        return RuleRun(plan(rule(when)))

    def test_reaching_a_loss_fires_once(self) -> None:
        """亏到 300 次：到了触发一次；一直在线下不重复；回去再到再触发。"""
        run = self.run_of(When("net", side="loss", mode="reach", value=300.0))
        self.assertEqual(walk_net(run, -100, -299, -300, -450, -1000, -299, -200, -300, -301),
                         [0, 0, 1, 0, 0, 0, 0, 1, 0])
        self.assertEqual((run.net, run.fires), (-301.0, {"r1": 2}))
        # 赚了多少都不是「亏到」
        self.assertEqual(walk_net(self.run_of(When("net", side="loss", value=300.0)), 300, 1000), [0, 0])

    def test_reaching_a_gain_fires_once(self) -> None:
        run = self.run_of(When("net", side="gain", mode="reach", value=300.0))
        self.assertEqual(walk_net(run, 299, 300, 500, 100, 300, -500, 300), [0, 1, 0, 0, 1, 0, 1])
        self.assertEqual(walk_net(self.run_of(When("net", side="gain", value=300.0)), -300, -1000), [0, 0])

    def test_what_holds_from_the_start_does_not_fire_on_the_first_boss(self) -> None:
        """亏到 0 次：开场（盈亏是 0）就成立，要先不成立、再成立才触发。"""
        run = self.run_of(When("net", side="loss", mode="reach", value=0.0))
        self.assertEqual(walk_net(run, -5, 3, -1, 0, 1, 0), [0, 0, 1, 0, 0, 1])

    def test_coming_back_inside_fires_once(self) -> None:
        """亏损回到 100 次以内：开场就在里面，不触发；要先出去、再回来。"""
        run = self.run_of(When("net", side="loss", mode="back", value=100.0))
        self.assertEqual(walk_net(run, -50, -100, -101, -300, -100, -50, 200, -150, -99),
                         [0, 0, 0, 0, 1, 0, 0, 0, 1])
        # 盈利回落到 100 次以内
        run = self.run_of(When("net", side="gain", mode="back", value=100.0))
        self.assertEqual(walk_net(run, 50, 100, 101, 500, 100, -300, 200, 80), [0, 0, 0, 0, 1, 0, 0, 1])

    def test_each_new_step_of_a_ladder_fires(self) -> None:
        """每多亏 300 次：每走到一个新的最远的一格触发一次；退回去再回来不重复。"""
        run = self.run_of(When("net", side="loss", value=300.0, repeat=True))
        self.assertEqual(walk_net(run, -299, -300, -599, -650, -1500, -200, -1499, -1500, -1799, -1800, 500),
                         [0, 1, 0, 1, 3, 0, 0, 0, 0, 1, 0])
        self.assertEqual(run.fires, {"r1": 6})

    def test_a_ladder_crossed_two_steps_at_once_fires_twice(self) -> None:
        run = self.run_of(When("net", side="loss", value=300.0, repeat=True))
        self.assertEqual(move_net(run, -650), [Fired("r1", 2, 200_000)])  # 5 万起，一下升两档
        self.assertEqual(run.fires, {"r1": 2})

    def test_losing_and_gaining_ladders_keep_their_own_steps(self) -> None:
        """亏和赚各记各的：亏的阶梯走到过第 1 格，赚回去再亏回来不重复，要到第 2 格。"""
        run = RuleRun(plan(rule(When("net", side="loss", value=300.0, repeat=True), UP, "loss"),
                           rule(When("net", side="gain", value=300.0, repeat=True), DOWN, "gain")))
        steps = [move_net(run, to) for to in (-300, 300, -300, -600, 600, 300)]
        self.assertEqual(steps, [[Fired("loss", 1, 100_000)], [Fired("gain", 1, 50_000)], [],
                                 [Fired("loss", 1, 100_000)], [Fired("gain", 1, 50_000)], []])
        self.assertEqual(run.fires, {"loss": 2, "gain": 2})

    def test_the_session_pnl_is_in_wan(self) -> None:
        run = self.run_of(When("pnl", side="loss", value=2000.0))
        self.assertEqual(run.settle(NOTHING, -19_999_999), [])
        self.assertEqual(run.settle(NOTHING, -20_000_000), [Fired("r1", 1, 100_000)])
        self.assertEqual(run.settle(NOTHING, -30_000_000), [])
        # 不到一万的也行
        run = self.run_of(When("pnl", side="loss", value=0.5))
        self.assertEqual([len(run.settle(NOTHING, pnl)) for pnl in (-4_999, -5_000)], [0, 1])
        run = self.run_of(When("pnl", side="gain", mode="back", value=2000.0))
        self.assertEqual(walk_pnl(run, 1000, 2000, 2000.01, 5000, 2000, -3000, 2500, 1999), [0, 0, 0, 0, 1, 0, 0, 1])
        # 每多赚 1000 万
        run = self.run_of(When("pnl", side="gain", value=1000.0, repeat=True))
        self.assertEqual(walk_pnl(run, 999.99, 2500, 2999, -4000, 3000, 3000), [0, 2, 0, 0, 1, 0])

    def test_the_two_totals_are_not_mixed(self) -> None:
        """大怪盈亏看的是次，本场盈亏看的是金币：各看各的。"""
        run = RuleRun(plan(rule(When("net", side="loss", value=300.0), UP, "net"),
                           rule(When("pnl", side="loss", value=300.0), UP, "pnl")))
        self.assertEqual(run.settle(stolen(5000), 0), [Fired("net", 1, 100_000)])  # 亏了 5000 次，钱没少
        self.assertEqual(run.settle(killed(5000.0, 0), -3_000_000), [Fired("pnl", 1, 200_000)])  # 次回到 0，亏了 300 万
        self.assertEqual((run.net, run.fires), (0.0, {"net": 1, "pnl": 1}))

    def test_a_drawdown_fires_once_and_waits_again(self) -> None:
        """比最高点回落至少 3000 万：回落够了触发一次；一直在下面不重复；回落不够了（创了新高更是）就重新待命。"""
        run = self.run_of(When("drawdown", value=3000.0))
        self.assertEqual(walk_pnl(run, 1000, -1999, -2000, -5000, -1500, -2000, 1500, -1000, -1500),
                         [0, 0, 1, 0, 0, 1, 0, 0, 1])
        self.assertEqual((run.peak, run.fires), (1500 * WAN, {"r1": 3}))
        # 从没赚过：最高点是开场的 0
        self.assertEqual(walk_pnl(self.run_of(When("drawdown", value=3000.0)), -2999.99, -3000), [0, 1])
        # 开场没有回落，所以第一只就回落够了也触发
        self.assertEqual(walk_pnl(self.run_of(When("drawdown", value=3000.0)), -3000, -3000), [1, 0])

    def test_back_at_the_high(self) -> None:
        """回到最高点：一路创新高不触发；掉下去再回来才触发。"""
        run = self.run_of(When("high"))
        self.assertEqual(walk_pnl(run, 100, 200, 300, 250, 299, 300, 400, 100, 400, 400),
                         [0, 0, 0, 0, 0, 1, 0, 0, 1, 0])
        # 开场就亏：回到开场的 0 就是回到了最高点
        self.assertEqual(walk_pnl(self.run_of(When("high")), -100, -50, 0), [0, 0, 1])
        self.assertEqual(walk_pnl(self.run_of(When("high")), 0, 0), [0, 0])

    def test_the_high_is_kept_whatever_the_rules(self) -> None:
        """见过的最高盈亏每一只都更新：没有看它的规则时、规则中途说了停的那一只也一样。"""
        run = RuleRun(plan())
        peaks = []
        for pnl in (-3_000_000, 5_000_000, -2_000_000, 5_000_001):
            run.settle(NOTHING, pnl)
            peaks.append(run.peak)
        self.assertEqual(peaks, [0, 5_000_000, 5_000_000, 5_000_001])
        run = RuleRun(plan(rule(When("timeout"), Then("stop")), rule(When("high"), UP, "r2")))
        run.settle(escaped(), 7_000_000)
        self.assertEqual((run.stopped, run.peak), (True, 7_000_000))


class ActionCase(unittest.TestCase):
    """触发以后做什么。"""

    def test_a_step_stays_between_the_floor_and_the_cap(self) -> None:
        run = RuleRun(plan(rule(When("timeout"), UP), base=100_000))
        self.assertEqual([run.settle(escaped(), 0) for _ in range(3)], [[Fired("r1", 1, 200_000)]] * 3)
        self.assertEqual((run.stake, run.fires), (200_000, {"r1": 3}))  # 到顶再升不动，照样算触发了
        run = RuleRun(plan(rule(When("timeout"), DOWN)))
        self.assertEqual([run.settle(escaped(), 0)[0].stake for _ in range(3)], [10_000, 10_000, 10_000])
        # 一次好几档；最低档、最高档不是两头的档时也不出去
        run = RuleRun(plan(rule(When("timeout"), Then("step", by=2)), base=1_000, floor=100, cap=100_000))
        self.assertEqual([run.settle(escaped(), 0)[0].stake for _ in range(3)], [50_000, 100_000, 100_000])
        run = RuleRun(plan(rule(When("timeout"), Then("step", by=-5)), base=100_000, floor=1_000))
        self.assertEqual(run.settle(escaped(), 0), [Fired("r1", 1, 1_000)])
        run = RuleRun(plan(rule(When("timeout"), UP), base=50_000, floor=50_000, cap=50_000))
        self.assertEqual(run.settle(escaped(), 0), [Fired("r1", 1, 50_000)])

    def test_a_ladder_that_crosses_two_steps_moves_two_stakes(self) -> None:
        run = RuleRun(plan(rule(When("net", side="loss", value=300.0, repeat=True), UP), base=10_000))
        self.assertEqual(move_net(run, -650), [Fired("r1", 2, 100_000)])  # 1 万 → 5 万 → 10 万
        self.assertEqual(move_net(run, -1500), [Fired("r1", 3, 200_000)])  # 又跨了三格，只剩一档可升
        self.assertEqual((run.stake, run.fires), (200_000, {"r1": 5}))

    def test_set_and_back_to_base(self) -> None:
        run = RuleRun(plan(rule(When("timeout"), Then("set", stake=100_000)), rule(When("kill"), Then("base"), "r2")))
        self.assertEqual(run.settle(escaped(), 0), [Fired("r1", 1, 100_000)])
        self.assertEqual(run.settle(escaped(), 0), [Fired("r1", 1, 100_000)])  # 已经是这一档：照样算触发了
        self.assertEqual(run.settle(killed(), 0), [Fired("r2", 1, 50_000)])
        self.assertEqual(run.settle(killed(), 0), [Fired("r2", 1, 50_000)])
        self.assertEqual((run.stake, run.fires), (50_000, {"r1": 2, "r2": 2}))
        # 最低档到最高档之间的哪一档都能设，不管现在是哪一档
        for stake in (10_000, 50_000, 100_000, 200_000):
            with self.subTest(stake=stake):
                run = RuleRun(plan(rule(When("timeout"), Then("set", stake=stake)), base=100_000))
                self.assertEqual(run.settle(escaped(), 0), [Fired("r1", 1, stake)])
                self.assertEqual(run.stake, stake)

    def test_after_a_stop_nothing_more_happens(self) -> None:
        """说了「到此为止」：后面的规则这一次不看，之后的大怪也都不看。"""
        run = RuleRun(plan(rule(When("timeout"), UP, "up"), rule(When("timeout", count=2), Then("stop"), "halt"),
                           rule(When("timeout"), DOWN, "down")))
        self.assertEqual(run.settle(escaped(), -1_000_000), [Fired("up", 1, 100_000), Fired("down", 1, 50_000)])
        self.assertEqual((run.stopped, run.stopped_by), (False, None))
        # 停的那一次：档位留在前面的规则改成的那一档
        self.assertEqual(run.settle(escaped(), -2_000_000), [Fired("up", 1, 100_000), Fired("halt", 1, 100_000)])
        self.assertEqual((run.stopped, run.stopped_by, run.stake), (True, "halt", 100_000))
        self.assertEqual(run.fires, {"up": 2, "halt": 1, "down": 1})
        self.assertEqual(run.settle(killed(999.0), 99_000_000), [])
        self.assertEqual(run.settle(escaped(), -99_000_000), [])
        self.assertEqual((run.net, run.peak, run.stake, run.fires),
                         (-200.0, 0, 100_000, {"up": 2, "halt": 1, "down": 1}))

    def test_a_later_rule_overrides_an_earlier_one(self) -> None:
        """成立的都执行，后面的盖过前面的：返回的列表里每一条后面是执行完它以后的档。"""
        up, home = rule(When("timeout"), Then("step", by=2), "up"), rule(When("loss"), Then("base"), "home")
        run = RuleRun(plan(up, home))
        self.assertEqual(run.settle(escaped(), 0), [Fired("up", 1, 200_000), Fired("home", 1, 50_000)])
        self.assertEqual(run.stake, 50_000)
        run = RuleRun(plan(home, up))
        self.assertEqual(run.settle(escaped(), 0), [Fired("home", 1, 50_000), Fired("up", 1, 200_000)])
        self.assertEqual(run.stake, 200_000)

    def test_a_rule_that_is_off_is_not_there(self) -> None:
        """关着的规则完全跳过：不触发、不计数，也不碍着别的规则。"""
        run = RuleRun(plan(rule(When("timeout"), Then("stop"), "off", on=False),
                           rule(When("timeout", count=2), UP, "on")))
        self.assertEqual(fired_on(run, [escaped()] * 4), [2, 4])
        self.assertEqual((run.fires, run.stopped, run.stake), ({"off": 0, "on": 2}, False, 200_000))

    def test_a_plan_without_rules_keeps_its_base(self) -> None:
        run = RuleRun(plan())
        for boss in (escaped(), killed(1260.0), stolen(), killed(None)):
            self.assertEqual(run.settle(boss, -50_000_000), [])
        self.assertEqual((run.stake, run.stopped, run.net, run.fires), (50_000, False, -400.0 + 1260.0, {}))


class ExampleCase(unittest.TestCase):
    """示例方案跑起来就是它们名字说的那样。"""

    def stakes(self, example: Plan, bosses: Sequence[BossResult]) -> list[int]:
        run = RuleRun(plan_from_json(plan_to_json(example)))  # 像保存以后再读回来的那样
        stakes = []
        for boss in bosses:
            run.settle(boss, 0)
            stakes.append(run.stake)
        return stakes

    def test_up_a_stake_on_a_timeout_and_back_on_a_kill(self) -> None:
        bosses = [escaped(), escaped(), escaped(), killed(), stolen(), escaped()]
        self.assertEqual(self.stakes(EXAMPLE_PLANS[0], bosses),
                         [100_000, 200_000, 200_000, 50_000, 50_000, 100_000])

    def test_up_a_stake_for_every_300_lost(self) -> None:
        run = RuleRun(EXAMPLE_PLANS[1])
        stakes = []
        for to in (-299, -300, -600, -900, 300, 900):
            move_net(run, to)
            stakes.append(run.stake)
        # 亏到第 1、2 格各升一档，第 3 格已经到顶；赚到第 1 格降一档，一下到第 3 格再降两档
        self.assertEqual(stakes, [50_000, 100_000, 200_000, 200_000, 100_000, 10_000])
        self.assertEqual(run.fires, {"r1": 3, "r2": 3})

    def test_back_to_base_on_a_big_payout_and_down_after_two_timeouts(self) -> None:
        bosses = [escaped(), escaped(), escaped(), escaped(), escaped(), escaped(), killed(299.0), escaped(),
                  killed(300.0)]
        self.assertEqual(self.stakes(EXAMPLE_PLANS[2], bosses),
                         [100_000, 50_000, 50_000, 10_000, 10_000, 10_000, 10_000, 10_000, 100_000])

    def test_one_stake_all_along(self) -> None:
        bosses = [escaped(), killed(1260.0), stolen(), unsure(), killed(None), escaped(2000)]
        self.assertEqual(self.stakes(EXAMPLE_PLANS[3], bosses), [50_000] * 6)


# -- 余额够不够 ---------------------------------------------------------------------------------


def afford(want: int, balance: int | None, *, floor: int = 10_000, low: int = 1_000, bankroll: int = 100) -> int:
    return affordable(want, floor=floor, low=low, bankroll=bankroll, balance=balance)


class AffordableCase(unittest.TestCase):
    """余额至少是倍率的 bankroll 倍才用这一档；不够就往下退。"""

    def test_enough_for_the_stake_wanted(self) -> None:
        self.assertEqual(afford(100_000, 10_000_000), 100_000)  # 正好 100 倍
        self.assertEqual(afford(200_000, 500_000_000), 200_000)
        self.assertEqual(afford(50_000, 500_000_000), 50_000)  # 余额再多也不超过规则要的

    def test_down_to_the_first_stake_it_is_enough_for(self) -> None:
        self.assertEqual(afford(100_000, 9_999_999), 50_000)
        self.assertEqual(afford(100_000, 5_000_000), 50_000)
        self.assertEqual(afford(100_000, 4_999_999), 10_000)  # 一下退两档
        self.assertEqual(afford(200_000, 1_000_000), 10_000)

    def test_not_enough_for_any(self) -> None:
        """连最低档都不够：用那一场平时的倍率，但不高过最低档。"""
        self.assertEqual(afford(100_000, 999_999), 1_000)
        self.assertEqual(afford(100_000, 0), 1_000)
        self.assertEqual(afford(100_000, -5_000_000), 1_000)
        self.assertEqual(afford(100_000, 999_999, low=100), 100)
        self.assertEqual(afford(100_000, 50_000, floor=1_000, low=10_000), 1_000)  # 平时的倍率比最低档还高
        # 最低档以下的档不用，哪怕余额够它
        self.assertEqual(afford(50_000, 4_000_000, floor=50_000), 1_000)
        self.assertEqual(afford(50_000, 4_000_000, floor=50_000, low=100_000), 50_000)
        # 规则要的档比最低档还低（RuleRun 给的档不会这样）：从它往下到最低档一档都没有，和都不够一样
        self.assertEqual(afford(1_000, 500_000_000, floor=10_000, low=100), 100)

    def test_the_same_as_looking_at_every_stake(self) -> None:
        """和老老实实的写法对一遍：规则要的档往下到最低档，一档一档看余额够不够。"""

        def plainly(want: int, floor: int, low: int, bankroll: int, balance: int | None) -> int:
            if bankroll <= 0 or balance is None:
                return want
            for stake in sorted(stake_rules.STAKES, reverse=True):
                if floor <= stake <= want and balance >= stake * bankroll:
                    return stake
            return min(floor, low)

        stakes = stake_rules.STAKES
        for bankroll in (-1, 0, 1, 30, 100):
            # 余额：每一档的门槛上、差一个金币、多一个金币，再加上没读到的、负的、多得用不完的
            balances = [None, -1, 0, 10**12, *[stake * bankroll + off for stake in stakes for off in (-1, 0, 1)]]
            for want, floor, low, balance in itertools.product(stakes, stakes, (100, 10_000, 200_000), balances):
                case = (want, floor, low, bankroll, balance)
                got = affordable(want, floor=floor, low=low, bankroll=bankroll, balance=balance)
                self.assertEqual(got, plainly(*case), case)

    def test_no_bankroll_or_no_balance(self) -> None:
        """余额倍数是 0（不管余额），或者余额没读到：规则要哪一档就是哪一档。"""
        self.assertEqual(afford(200_000, 0, bankroll=0), 200_000)
        self.assertEqual(afford(200_000, -5_000_000, bankroll=0), 200_000)  # 余额是负的也不管
        self.assertEqual(afford(200_000, 5, bankroll=-3), 200_000)
        self.assertEqual(afford(200_000, None), 200_000)
        self.assertEqual(afford(200_000, None, bankroll=0), 200_000)

    def test_the_bankroll_is_how_many_stakes(self) -> None:
        self.assertEqual(afford(200_000, 200_000, bankroll=1), 200_000)
        self.assertEqual(afford(200_000, 199_999, bankroll=1), 100_000)
        self.assertEqual(afford(200_000, 100_000_000, bankroll=1_000), 100_000)



# -- 追分 ---------------------------------------------------------------------------------------


class ChaseCase(unittest.TestCase):
    """追分：离「赚了就停」越远，打大怪的档越高。算法和实时点击时的 hud.chased 是同一个，这里拿两边对。"""

    def test_the_same_as_the_live_one(self) -> None:
        """六档里每一档当底、每一档当「已经在用」（也有没有的），差的金币取每一档门槛和它的八成上、差一个、多一个，
        再加上没有的、到了的、远得用不完的：给的档和 hud.chased 一样。"""
        self.assertEqual(stake_rules.KEEP_SHARE, hud._KEEP_SHARE)
        stakes = stake_rules.STAKES
        for ratio in (-1, 0, 1, 30, 300, 800, 100_000):
            edges = [round(stake * ratio * share) + off for stake in stakes for share in (1, stake_rules.KEEP_SHARE)
                     for off in (-1, 0, 1)]
            gaps = [None, -5, 0, 1, 10**15, *edges]
            for boss, have, gap in itertools.product(stakes, (None, *stakes), gaps):
                case = (boss, gap, ratio, have)
                self.assertEqual(chased(boss, gap, ratio, have=have), hud.chased(boss, gap, ratio, have=have), case)

    def test_how_far_from_the_target(self) -> None:
        """5 万当底、800 倍：差 8000 万以上用 10 万，差 1.6 亿以上用 20 万。"""
        self.assertEqual([chased(50_000, gap * WAN, 800) for gap in (1, 7_999, 8_000, 15_999, 16_000, 50_000)],
                         [50_000, 50_000, 100_000, 100_000, 200_000, 200_000])
        # 底比追分要的还高：照底
        self.assertEqual(chased(200_000, 20_000 * WAN, 800), 200_000)
        # 没开、不知道差多少、到了或者过了：照底
        self.assertEqual([chased(50_000, gap, ratio) for gap, ratio in ((20_000 * WAN, 0), (None, 800), (0, 800),
                                                                        (-5 * WAN, 800))], [50_000] * 4)

    def test_the_stake_in_use_is_kept_a_little_longer(self) -> None:
        """已经在用 10 万：差的低到 8000 万的八成（6400 万）还用它；别的档不沾光。"""
        self.assertEqual(chased(50_000, 6_400 * WAN, 800, have=100_000), 100_000)
        self.assertEqual(chased(50_000, 6_399 * WAN, 800, have=100_000), 50_000)
        self.assertEqual(chased(50_000, 6_400 * WAN, 800, have=200_000), 50_000)
        self.assertEqual(chased(50_000, 12_800 * WAN, 800, have=200_000), 200_000)
        self.assertEqual(chased(50_000, 12_799 * WAN, 800, have=200_000), 100_000)  # 一档一档往下降


class GainLineCase(unittest.TestCase):
    """本场赚到多少就停：万和本金的百分之几，哪个先到按哪个。"""

    def test_either_line_or_the_nearer_one(self) -> None:
        self.assertEqual(gain_line(plan(), 200_000_000), 0)  # 都没设
        self.assertEqual(gain_line(plan(stop_gain_wan=3500), 200_000_000), 35_000_000)
        self.assertEqual(gain_line(plan(stop_gain_pct=18), 200_000_000), 36_000_000)
        self.assertEqual(gain_line(plan(stop_gain_wan=3500, stop_gain_pct=18), 200_000_000), 35_000_000)
        self.assertEqual(gain_line(plan(stop_gain_wan=3500, stop_gain_pct=18), 150_000_000), 27_000_000)

    def test_a_share_is_rounded_up_like_the_live_one(self) -> None:
        """实时的「赚了本金的 N % 就停」是 赚的 × 100 ≥ 本金 × N：这里给的是满足它的最小的金币数。"""
        self.assertEqual(gain_line(plan(stop_gain_pct=18), 1_234_567), 222_223)  # 222,222.06 往上取整
        for start, pct in itertools.product((1, 99, 100, 101, 1_234_567, 200_000_000), (1, 3, 18, 100, 10_000)):
            line = gain_line(plan(stop_gain_pct=pct), start)
            self.assertTrue(line * 100 >= start * pct > (line - 1) * 100, (start, pct, line))

    def test_without_the_principal_only_the_amount_counts(self) -> None:
        self.assertEqual(gain_line(plan(stop_gain_pct=18), None), 0)
        self.assertEqual(gain_line(plan(stop_gain_pct=18), 0), 0)
        self.assertEqual(gain_line(plan(stop_gain_wan=500, stop_gain_pct=18), None), 5_000_000)
        self.assertEqual(gain_line(plan(stop_gain_wan=500, stop_gain_pct=18), 0), 5_000_000)  # 本金 0 也不算百分比


if __name__ == "__main__":
    unittest.main()
