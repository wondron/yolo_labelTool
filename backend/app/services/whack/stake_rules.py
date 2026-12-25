"""倍率方案：重放一场对局时打大怪用哪一档，以及一串「什么时候 → 倍率怎么变」的规则。

「来财复盘」拿库里真实的点击记录，把一场对局按一个方案重放一遍，和实际对比（app.services.whack.replay）。
这里是方案本身：它的数据和 JSON、合不合格，以及规则在一场里怎么走。这一版只用于重放，不接到实时的打法上
（实时改倍率是真金白银，另议）。

一个方案（Plan）：

    base            起始档：每场开始时打大怪用的倍率
    floor, cap      最低档、最高档：规则怎么变，档位都不出这个范围
    bankroll        余额至少是倍率的这么多倍才用这一档，不够就往下退（affordable）；0：不管余额
    stop_gain_wan   本场赚到这么多万就停；0：不用
    stop_gain_pct   本场赚到本金的百分之这么多就停（18 是 18%）；0：不用。和 stop_gain_wan 都设了时，哪个先到按哪个
                    （gain_line）
    stop_loss_wan   本场亏到这么多万就停；0：不用
    chase           追分：离「赚了就停」（gain_line）还差的金币够得上「倍率 × 这个数」的最高一档，就是打大怪
                    用的倍率；只往规则给的档上面加，不超过最高档；0：不用。和实时点击时的追分（stake_chase）是
                    同一个算法（chased）
    rules           规则，从上到下依次看

每条规则是「条件 → 动作」。条件（when）十种。看这一只大怪的六种，满 count 只触发一次，然后重新数；streak：
要连着满足，中间有一只不满足就重数（被抢的、不确定的大怪也算一只）；不是 streak：累计，不满足的不清零：

    timeout     这只大怪超时了
    kill        这只被我们打掉了
    payout      打掉的倍数，与 value 相比满足 op（gte 至少、lte 至多）；倍数不知道的不算
    loss        这只亏了：倍数 − 实扣下数 < 0（没打掉的倍数按 0 算）
    gain        这只赚了：倍数 − 实扣下数 > 0
    taps        这只实扣的下数，与 value 相比满足 op

看累计的四种，都是「变成成立的那一次」才触发，一直成立不重复，要先不成立、再成立才有下一次：

    net         大怪盈亏（次：打完的每只「倍数 − 实扣下数」之和）在 side 这一边（loss 亏、gain 赚）：
                mode 是 reach：到了 value；是 back：回到了 value 以内。开场就成立的不触发。
                repeat（只有 reach）：改成阶梯，每走到一个新的最远的「value 的整数倍」触发一次，一下跨过几格
                就触发几次，退回去再回来不重复
    pnl         本场盈亏（万），同上
    drawdown    比本场最高点回落了至少 value 万
    high        回到了本场最高点（开场就在最高点，一路创新高不触发；掉下去再回来才触发）

动作（then）四种：step 升或降 by 档（正数升，负数降），set 设成 stake 这一档，base 回到起始档，stop 这一场
到此为止。

规则只在每只大怪打完时看（RuleRun.settle）：从上到下把规则看一遍，成立的都执行，后面的盖过前面的。档位不会
超出最低档和最高档。关着的规则当它不存在。

只依赖标准库：全部场次的重放、整库的打乱对照是在后端之外的子进程里算的，这个模块在那里单独加载，要轻。所以
游戏的六档（STAKES）在这里自己写了一份，tests/test_whack_stake_rules.py 里核对它和 hud.STAKES 一样。

纯逻辑：没有自己的线程和 I/O。
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("whack")

# 游戏里一下点击押多少金币，只有这六档。和 app.services.whack.hud.STAKES 是同一份：那个模块要 cv2 和 numpy，
# 这里不能引
STAKES = (100, 1_000, 10_000, 50_000, 100_000, 200_000)

# 每种条件用得上的字段，按写出去的先后。别的字段写的时候不带，读的时候不看
_WHEN_FIELDS: dict[str, tuple[str, ...]] = {
    "timeout": ("count", "streak"),
    "kill": ("count", "streak"),
    "payout": ("op", "value", "count", "streak"),
    "loss": ("count", "streak"),
    "gain": ("count", "streak"),
    "taps": ("op", "value", "count", "streak"),
    "net": ("side", "mode", "value", "repeat"),
    "pnl": ("side", "mode", "value", "repeat"),
    "drawdown": ("value",),
    "high": (),
}
# 每种动作用得上的字段
_THEN_FIELDS: dict[str, tuple[str, ...]] = {"step": ("by",), "set": ("stake",), "base": (), "stop": ()}

WHEN_KINDS = tuple(_WHEN_FIELDS)
COUNT_KINDS = ("timeout", "kill", "payout", "loss", "gain", "taps")  # 看这一只的：满 count 只触发一次
COMPARE_KINDS = ("payout", "taps")  # 其中拿一个数和 value 比的
TOTAL_KINDS = ("net", "pnl")  # 看累计的：到了 value，或者回到 value 以内
THEN_KINDS = tuple(_THEN_FIELDS)
OPS = ("gte", "lte")
SIDES = ("loss", "gain")
MODES = ("reach", "back")
_OPTIONS: dict[str, tuple[str, ...]] = {"op": OPS, "side": SIDES, "mode": MODES}  # 几选一的字段

MAX_PLANS = 20
MAX_RULES = 20
NAME_MAX = 40
ID_PATTERN = r"^[A-Za-z0-9_-]{1,40}$"
_ID = re.compile(ID_PATTERN)

COUNT_MAX = 50  # 满几只
PAYOUT_MAX = 5000  # 倍数
TAPS_MAX = 2000  # 实扣的下数
NET_MAX = 1_000_000  # 大怪盈亏（次）
WAN_MAX = 10_000_000  # 金额（万）：本场盈亏、回落、止盈止损
STEP_MAX = 5  # 一次升降几档
BANKROLL_MAX = 1_000_000  # 余额倍数
GAIN_PCT_MAX = 10_000  # 赚到本金的百分之几就停：和实时设置里的 stop_gain_pct 一样
CHASE_MAX = 100_000  # 追分的倍数：和实时设置里的 stake_chase 一样

# 条件里的 value 能填多少：种类 -> (最低, 最高, 出了范围时说的话)
_VALUE_LIMITS: dict[str, tuple[int, int, str]] = {
    "payout": (1, PAYOUT_MAX, f"倍数要在 1 到 {PAYOUT_MAX} 之间"),
    "taps": (1, TAPS_MAX, f"下数要在 1 到 {TAPS_MAX} 之间"),
    "net": (0, NET_MAX, f"次数要在 0 到 {NET_MAX} 之间"),
    "pnl": (0, WAN_MAX, f"金额要在 0 到 {WAN_MAX} 万之间"),
    "drawdown": (1, WAN_MAX, f"金额要在 1 到 {WAN_MAX} 万之间"),
}

_WAN = 10_000  # 一万金币


class PlanError(ValueError):
    """方案不合格；消息是能直接给用户看的一句中文。"""


@dataclass(frozen=True, slots=True)
class When:
    """一条规则的条件。它的种类用不上的字段保持默认值（_WHEN_FIELDS）。"""

    kind: str  # WHEN_KINDS
    count: int = 1  # 看这一只的：满几只触发一次
    streak: bool = True  # 看这一只的：要连着满足，中间有一只不满足就重数；False：累计
    op: str = "gte"  # payout, taps：和 value 怎么比（OPS）
    value: float = 0.0  # payout：倍数；taps：下数；net：次；pnl, drawdown：万
    side: str = "loss"  # net, pnl：看亏的一边还是赚的一边（SIDES）
    mode: str = "reach"  # net, pnl：到了 value，还是回到了 value 以内（MODES）
    repeat: bool = False  # net, pnl（只有 reach）：每多 value 再触发一次


@dataclass(frozen=True, slots=True)
class Then:
    """一条规则的动作。"""

    kind: str  # THEN_KINDS
    by: int = 1  # step：升（正数）或降（负数）几档
    stake: int = 0  # set：设成哪一档


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    on: bool  # 关着的规则当它不存在
    when: When
    then: Then


@dataclass(frozen=True, slots=True)
class Plan:
    """一个倍率方案。"""

    id: str
    name: str
    base: int  # 起始档：每场开始时打大怪用的倍率
    floor: int  # 最低档
    cap: int  # 最高档
    bankroll: int = 100  # 余额至少是倍率的这么多倍才用这一档；0：不管余额
    stop_gain_wan: int = 0  # 本场赚到这么多万就停；0：不用
    stop_gain_pct: int = 0  # 本场赚到本金的百分之这么多就停；0：不用
    stop_loss_wan: int = 0  # 本场亏到这么多万就停；0：不用
    chase: int = 0  # 追分：离「赚了就停」还差的金币够得上「倍率 × 这个数」的最高一档；0：不用
    rules: tuple[Rule, ...] = ()  # 从上到下依次看


# 没写的字段用数据类里的默认值：从这三个全是默认值的里面取
_BLANK_WHEN = When(kind="")
_BLANK_THEN = Then(kind="")
_BLANK_PLAN = Plan(id="", name="", base=0, floor=0, cap=0)


# -- JSON ---------------------------------------------------------------------------------------


def _plain(value: float) -> float:
    """写进 JSON 的数：是整数就写成整数（300.0 写成 300）。"""
    return int(value) if float(value).is_integer() else value


def _when_to_json(when: When) -> dict[str, Any]:
    data: dict[str, Any] = {"kind": when.kind}
    for key in _WHEN_FIELDS.get(when.kind, ()):
        data[key] = _plain(when.value) if key == "value" else getattr(when, key)
    return data


def _then_to_json(then: Then) -> dict[str, Any]:
    return {"kind": then.kind, **{key: getattr(then, key) for key in _THEN_FIELDS.get(then.kind, ())}}


def plan_to_json(plan: Plan) -> dict[str, Any]:
    """规范形式：条件和动作只带它们的种类用得上的字段。"""
    return {
        "id": plan.id, "name": plan.name, "base": plan.base, "floor": plan.floor, "cap": plan.cap,
        "bankroll": plan.bankroll, "stop_gain_wan": plan.stop_gain_wan, "stop_gain_pct": plan.stop_gain_pct,
        "stop_loss_wan": plan.stop_loss_wan, "chase": plan.chase,
        "rules": [{"id": rule.id, "on": rule.on, "when": _when_to_json(rule.when), "then": _then_to_json(rule.then)}
                  for rule in plan.rules],
    }


def plans_to_json(plans: Sequence[Plan]) -> dict[str, Any]:
    return {"plans": [plan_to_json(plan) for plan in plans]}


class _Misshapen(Exception):
    """不是预期的形状：不是对象、缺键、类型不对。接住它的地方换成「格式不对」那句话。"""


def _mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _Misshapen
    return value


def _text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise _Misshapen
    return value


def _number(data: dict[str, Any], key: str, default: float | None = None) -> float:
    """data[key]，要是一个数；布尔不算（True 不是 1）。没有这个键时用 default；default 也没有就是缺键。"""
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _Misshapen
    return value


def _flag(data: dict[str, Any], key: str, default: bool | None = None) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise _Misshapen
    return value


def _fields(data: dict[str, Any], keys: tuple[str, ...], blank: When | Then) -> dict[str, Any]:
    """data 里 keys 这几项，形状都对（内容还没看）：没写的用 blank 里的默认值；写了的要和默认值是同一种东西：
    布尔就得是布尔，几选一的就得是其中一个，数就得是数。别的项不看。"""
    found: dict[str, Any] = {}
    for key in keys:
        default = getattr(blank, key)
        if isinstance(default, bool):
            found[key] = _flag(data, key, default)
        elif isinstance(default, str):
            value = data.get(key, default)
            if not isinstance(value, str) or value not in _OPTIONS[key]:
                raise _Misshapen
            found[key] = value
        else:
            found[key] = _number(data, key, default)
    return found


def _whole(value: float, low: int, high: int, problem: str) -> int:
    """value 要是 low 到 high 之间的整数：JSON 里的 3.0 当 3，3.5 不行。不是就抛 PlanError(problem)。"""
    if isinstance(value, float):
        if not value.is_integer():  # NaN 和无穷大也不是
            raise PlanError(problem)
        value = int(value)
    if not low <= value <= high:
        raise PlanError(problem)
    return value


def _amount(value: float, low: float, high: float, problem: str) -> float:
    """value 要在 low 到 high 之间，整数、小数都行（NaN 哪里都不在）。不是就抛 PlanError(problem)。"""
    if not low <= value <= high:
        raise PlanError(problem)
    return float(value)


def _stake(value: float, problem: str) -> int:
    """value 要是游戏里有的一档。"""
    stake = _whole(value, STAKES[0], STAKES[-1], problem)
    if stake not in STAKES:
        raise PlanError(problem)
    return stake


def _when(kind: str, got: dict[str, Any]) -> When:
    """一个条件：got 是它用得上的字段（_fields 给的，形状已经对了），这里看内容，并把数换成检查过的。抛的
    PlanError 不带「第 N 条规则：」。"""
    if "count" in got:
        got["count"] = _whole(got["count"], 1, COUNT_MAX, f"满几只要在 1 到 {COUNT_MAX} 之间")
    if "value" in got:
        low, high, problem = _VALUE_LIMITS[kind]
        got["value"] = _amount(got["value"], low, high, problem)
    if got.get("repeat"):
        # 阶梯是往远处一格一格走的，「回到…以内」没有这回事；一格不到 1 的阶梯走不完（0 还会除不了）
        if got["mode"] == "back":
            raise PlanError("「回到…以内」不能和「每多这么多再触发一次」一起用")
        if got["value"] < 1:
            raise PlanError("「每多这么多再触发一次」的数不能小于 1")
    return When(kind=kind, **got)


def _then(kind: str, got: dict[str, Any], floor: int, cap: int) -> Then:
    """一个动作：同上。floor、cap：方案的最低档和最高档（已经是合格的档）。"""
    if "by" in got:
        problem = f"升降的档数要在 1 到 {STEP_MAX} 之间"
        got["by"] = _whole(got["by"], -STEP_MAX, STEP_MAX, problem)
        if got["by"] == 0:
            raise PlanError(problem)
    if "stake" in got:
        problem = "要设成的档不在最低档和最高档之间"
        got["stake"] = _whole(got["stake"], floor, cap, problem)
        if got["stake"] not in STAKES:
            raise PlanError(problem)
    return Then(kind=kind, **got)


_RuleParts = tuple[str, bool, dict[str, Any], dict[str, Any]]  # id、开没开、条件、动作


def _rule_parts(entry: Any) -> _RuleParts:
    """一条规则的四样东西，形状都对：id、开没开、条件和动作（各是一个写着 kind 的对象）。"""
    data = _mapping(entry)
    rule_id, on = _text(data, "id"), _flag(data, "on")
    when, then = _mapping(data.get("when")), _mapping(data.get("then"))
    _text(when, "kind")
    _text(then, "kind")
    if not _ID.fullmatch(rule_id):  # 规则的 id 没有自己的那句话：算形状不对
        raise _Misshapen
    return rule_id, on, when, then


def _rule(parts: _RuleParts, floor: int, cap: int) -> Rule:
    """一条规则的内容：先认种类，再看字段的形状，再看条件的内容，最后看动作的内容。"""
    rule_id, on, when, then = parts
    when_kind, then_kind = when["kind"], then["kind"]
    if when_kind not in _WHEN_FIELDS:
        raise PlanError("不认识的条件")
    if then_kind not in _THEN_FIELDS:
        raise PlanError("不认识的动作")
    when_got = _fields(when, _WHEN_FIELDS[when_kind], _BLANK_WHEN)
    then_got = _fields(then, _THEN_FIELDS[then_kind], _BLANK_THEN)
    return Rule(id=rule_id, on=on, when=_when(when_kind, when_got), then=_then(then_kind, then_got, floor, cap))


def _numbered(number: int, problem: str) -> PlanError:
    return PlanError(f"第 {number} 条规则：{problem}")


def _rules(listed: list[Any], floor: int, cap: int) -> tuple[Rule, ...]:
    """方案的规则。先看每一条的形状，再看 id 有没有重复，最后一条一条看内容。"""
    shaped: list[_RuleParts] = []
    for number, entry in enumerate(listed, 1):
        try:
            shaped.append(_rule_parts(entry))
        except _Misshapen:
            raise _numbered(number, "格式不对") from None
    if len({rule_id for rule_id, *_ in shaped}) < len(shaped):
        raise PlanError("规则的 id 重复了")
    rules: list[Rule] = []
    for number, parts in enumerate(shaped, 1):
        try:
            rules.append(_rule(parts, floor, cap))
        except _Misshapen:
            raise _numbered(number, "格式不对") from None
        except PlanError as exc:
            raise _numbered(number, str(exc)) from None
    return tuple(rules)


def plan_from_json(data: Any) -> Plan:
    """从解析后的 JSON 得到一个方案；不合格时抛 PlanError，消息是第一处不对的那句话。

    看的先后是固定的（页面上的检查照同一个先后，两边说的才是同一句）：方案的形状（不是对象、缺键、类型不对）
    → 名字 → id → 起始档、最低档、最高档 → 三个档的大小 → 余额倍数 → 止盈（万）、止盈（本金的百分之几）、止损
    → 追分 → 规则的条数 → 每条规则的形状 → 规则的 id 重复 → 一条一条看内容（见 _rule）。

    没写的字段用数据类里的默认值（id、name、base、floor、cap 和规则的 id、on、when、then 没有默认值，必须写）；
    条件和动作里它的种类用不上的字段不看。整数的字段接受 3.0，不接受 3.5 和布尔。"""
    try:
        entry = _mapping(data)
        plan_id, name = _text(entry, "id"), _text(entry, "name").strip()
        base, floor, cap = _number(entry, "base"), _number(entry, "floor"), _number(entry, "cap")
        bankroll = _number(entry, "bankroll", _BLANK_PLAN.bankroll)
        stop_gain = _number(entry, "stop_gain_wan", _BLANK_PLAN.stop_gain_wan)
        gain_pct = _number(entry, "stop_gain_pct", _BLANK_PLAN.stop_gain_pct)
        stop_loss = _number(entry, "stop_loss_wan", _BLANK_PLAN.stop_loss_wan)
        chase = _number(entry, "chase", _BLANK_PLAN.chase)
        listed = entry.get("rules", [])
        if not isinstance(listed, list):
            raise _Misshapen
    except _Misshapen:
        raise PlanError("方案的格式不对") from None
    if not name:
        raise PlanError("方案要有名字")
    if len(name) > NAME_MAX:
        raise PlanError(f"方案名最多 {NAME_MAX} 个字")
    if not _ID.fullmatch(plan_id):  # fullmatch：match 会放过末尾多一个换行的
        raise PlanError("方案的 id 不合格")
    base = _stake(base, "起始档要是游戏里有的档")
    floor = _stake(floor, "最低档要是游戏里有的档")
    cap = _stake(cap, "最高档要是游戏里有的档")
    if floor > base:
        raise PlanError("最低档不能高于起始档")
    if cap < base:
        raise PlanError("最高档不能低于起始档")
    bankroll = _whole(bankroll, 0, BANKROLL_MAX, f"余额倍数要在 0 到 {BANKROLL_MAX} 之间")
    stop_gain = _whole(stop_gain, 0, WAN_MAX, f"赚到多少万就停要在 0 到 {WAN_MAX} 之间")
    gain_pct = _whole(gain_pct, 0, GAIN_PCT_MAX, f"赚到本金的百分之几就停要在 0 到 {GAIN_PCT_MAX} 之间")
    stop_loss = _whole(stop_loss, 0, WAN_MAX, f"亏到多少万就停要在 0 到 {WAN_MAX} 之间")
    chase = _whole(chase, 0, CHASE_MAX, f"追分的倍数要在 0 到 {CHASE_MAX} 之间")
    if len(listed) > MAX_RULES:
        raise PlanError(f"规则最多 {MAX_RULES} 条")
    return Plan(id=plan_id, name=name, base=base, floor=floor, cap=cap, bankroll=bankroll, stop_gain_wan=stop_gain,
                stop_gain_pct=gain_pct, stop_loss_wan=stop_loss, chase=chase, rules=_rules(listed, floor, cap))


def check_plans(plans: Sequence[Plan]) -> None:
    """整份列表：不能太多，每个 id 只出现一次。抛出 PlanError。"""
    if len(plans) > MAX_PLANS:
        raise PlanError(f"方案最多 {MAX_PLANS} 个")
    if len({plan.id for plan in plans}) < len(plans):
        raise PlanError("方案的 id 重复了")


def plans_from_json(data: Any) -> list[Plan]:
    """replay_plans.json 里的方案（{"plans": [...]}），读文件用：读得出来的都留下。不合格的、id 和前面重复的、
    满了 MAX_PLANS 个以后的略过并记入日志，所以给出的一定过得了 check_plans。整份不是这个形状：[]
    （None 是没有这个文件，不记日志）。"""
    if data is None:
        return []
    entries = data.get("plans") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        logger.warning("replay_plans.json 不是一份方案的列表，当成一个方案都没有")
        return []
    plans: list[Plan] = []
    ids: set[str] = set()
    for number, entry in enumerate(entries, 1):
        if len(plans) >= MAX_PLANS:
            logger.warning("replay_plans.json 里的方案超过 %d 个，从第 %d 个起没有读", MAX_PLANS, number)
            break
        try:
            plan = plan_from_json(entry)
        except PlanError as exc:
            logger.warning("略过 replay_plans.json 里的第 %d 个方案：%s", number, exc)
            continue
        if plan.id in ids:
            logger.warning("略过 replay_plans.json 里的第 %d 个方案：它的 id %s 和前面的重复了", number, plan.id)
            continue
        ids.add(plan.id)
        plans.append(plan)
    return plans


# -- 示例 ---------------------------------------------------------------------------------------

# 用户说的三句话（大怪超时后怎么样、盈亏次数到多少怎么样、出了大倍数怎么样）各一个，再加一个什么规则都没有的
EXAMPLE_PLANS: tuple[Plan, ...] = (
    Plan(
        id="ex-timeout", name="超时升一档，打掉回起始档", base=50_000, floor=10_000, cap=200_000,
        rules=(
            Rule(id="r1", on=True, when=When(kind="timeout"), then=Then(kind="step", by=1)),
            Rule(id="r2", on=True, when=When(kind="kill"), then=Then(kind="base")),
        ),
    ),
    Plan(
        id="ex-net", name="大怪盈亏每多亏 300 次升一档，每多赚 300 次降一档", base=50_000, floor=10_000, cap=200_000,
        rules=(
            Rule(id="r1", on=True, when=When(kind="net", side="loss", mode="reach", value=300.0, repeat=True),
                 then=Then(kind="step", by=1)),
            Rule(id="r2", on=True, when=When(kind="net", side="gain", mode="reach", value=300.0, repeat=True),
                 then=Then(kind="step", by=-1)),
        ),
    ),
    Plan(
        id="ex-payout", name="打出 300 倍以上回起始档，连着 2 只超时降一档", base=100_000, floor=10_000, cap=200_000,
        rules=(
            Rule(id="r1", on=True, when=When(kind="payout", op="gte", value=300.0), then=Then(kind="base")),
            Rule(id="r2", on=True, when=When(kind="timeout", count=2, streak=True), then=Then(kind="step", by=-1)),
        ),
    ),
    Plan(id="ex-flat", name="一直用 5 万档", base=50_000, floor=10_000, cap=200_000),
)


# -- 规则在一场里怎么走 ---------------------------------------------------------------------------

KILL, TIMEOUT, STOLEN, UNCERTAIN = "kill", "timeout", "stolen", "uncertain"  # 一只大怪是怎么完的


@dataclass(frozen=True, slots=True)
class BossResult:
    """一只大怪打完时交给规则的东西。"""

    kind: str  # KILL 我们打掉的、TIMEOUT 超时了、STOLEN 别人打掉的、UNCERTAIN 说不准
    taps: int  # 实扣下数
    payout: float | None  # 我们打掉的倍数；不是 KILL 时为 None。KILL 而倍数不知道也可以是 None

    @property
    def net(self) -> float:
        """这只的盈亏（次）：我们打掉、而且知道倍数时是「倍数 − 实扣下数」；否则倍数按 0 算，是「−实扣下数」。"""
        if self.kind == KILL and self.payout is not None:
            return float(self.payout - self.taps)
        return float(-self.taps)


@dataclass(frozen=True, slots=True)
class Fired:
    """一条规则触发了一次（阶梯一下跨过几格时算几次）。"""

    rule_id: str
    times: int  # 这次算触发了几次
    stake: int  # 执行完它以后的档


class _RuleState:
    """一条开着的规则在这一场里走到哪了。"""

    __slots__ = ("rule", "when", "then", "n", "was", "far", "level")

    def __init__(self, rule: Rule, *, was: bool, level: int) -> None:
        self.rule = rule
        self.when = rule.when
        self.then = rule.then
        self.n = 0  # 计数：「看这一只」的条件已经满足了几只
        self.was = was  # 上一次看的时候条件成不成立（从不成立变成成立的那一次才触发）
        self.far = 0  # 阶梯走到过的最远一格
        self.level = level  # 动作是 set 时：要设成的档是 STAKES 里的第几个


_PER_BOSS = frozenset(COUNT_KINDS)
_RUNNING = frozenset(TOTAL_KINDS)


def _holds(when: When, boss: BossResult, net: float) -> bool:
    """这只大怪（它的盈亏是 net 次）满不满足一个「看这一只」的条件。"""
    kind = when.kind
    if kind == "timeout":
        return boss.kind == TIMEOUT
    if kind == "kill":
        return boss.kind == KILL
    if kind == "loss":
        return net < 0
    if kind == "gain":
        return net > 0
    if kind == "payout":
        if boss.kind != KILL or boss.payout is None:
            return False
        have: float = boss.payout
    else:
        have = boss.taps
    return have >= when.value if when.op == "gte" else have <= when.value


def _reached(when: When, x: float) -> bool:
    """累计到了 x（大怪盈亏的次，或者本场盈亏的万）时，一个 net / pnl 条件成不成立。"""
    v = when.value
    if when.mode == "reach":
        return x <= -v if when.side == "loss" else x >= v
    return x >= -v if when.side == "loss" else x <= v  # back：亏损回到 v 以内、盈利回落到 v 以内


class RuleRun:
    """一场里规则的状态。只在每只大怪打完时调一次 settle()；别的时候只读。一场一个，没有自己的线程和 I/O。

    plan 要是合格的方案：plan_from_json 给的、EXAMPLE_PLANS 里的，或者拿它们用 dataclasses.replace 改出来的。
    这里只挡住会让档位出格、或者算不下去的那几样（抛 PlanError），不把 plan_from_json 的检查重做一遍：打乱
    对照时一个方案要建几万个 RuleRun，建一个不能贵。"""

    __slots__ = ("plan", "stake", "stopped", "stopped_by", "net", "peak", "fires",
                 "_base", "_low", "_high", "_level", "_states")

    def __init__(self, plan: Plan) -> None:
        stakes = (plan.base, plan.floor, plan.cap)
        if any(stake not in STAKES for stake in stakes) or not plan.floor <= plan.base <= plan.cap:
            raise PlanError("起始档、最低档、最高档都要是游戏里有的档，而且起始档要在最低档和最高档之间")
        self.plan = plan
        # 档位在里面记成它是 STAKES 里的第几个：升降几档就是加减
        self._base, self._low, self._high = (STAKES.index(stake) for stake in stakes)
        self._level = self._base
        self.stake: int = STAKES[self._level]  # 现在规则要的档（金币）：起始是 plan.base，永远在 [floor, cap] 里
        self.stopped = False  # 有规则说了「到此为止」
        self.stopped_by: str | None = None  # 是哪条规则
        self.net = 0.0  # 大怪盈亏（次）：已经打完的大怪的 net 之和
        self.peak = 0  # 到现在为止见过的最高的本场盈亏（金币）
        # 规则 id -> 触发次数。方案里每条规则都有：没触发过的、关着的是 0
        self.fires: dict[str, int] = {rule.id: 0 for rule in plan.rules}
        self._states = [self._state(number, rule) for number, rule in enumerate(plan.rules, 1) if rule.on]

    def _state(self, number: int, rule: Rule) -> _RuleState:
        """一条开着的规则开场时的状态。"""
        when, then = rule.when, rule.then
        if when.kind not in _WHEN_FIELDS:
            raise _numbered(number, "不认识的条件")
        if then.kind not in _THEN_FIELDS:
            raise _numbered(number, "不认识的动作")
        level = 0
        if then.kind == "set":
            if then.stake not in STAKES or not self.plan.floor <= then.stake <= self.plan.cap:
                raise _numbered(number, "要设成的档不在最低档和最高档之间")
            level = STAKES.index(then.stake)
        if when.kind in _RUNNING:
            if when.repeat and not when.value >= 1:
                raise _numbered(number, "「每多这么多再触发一次」的数不能小于 1")
            # 开场（累计是 0）就成立的条件不在第一只就触发：要先不成立、再成立
            was = _reached(when, 0.0)
        else:
            # high：开场就在最高点。drawdown：开场没有回落。看这一只的用不上
            was = when.kind == "high"
        return _RuleState(rule, was=was, level=level)

    def settle(self, boss: BossResult, pnl: int) -> list[Fired]:
        """一只大怪打完了。pnl：这时的本场盈亏（金币，含这只的奖励）。返回这次触发的规则，按执行顺序。
        stopped 以后再调：什么都不做，返回 []。

        从上到下看每条开着的规则，成立就马上执行它的动作，再看下一条（条件不看档位，所以和「先全看完再执行」
        是一回事）：后面的盖过前面的。说了「到此为止」，后面的规则这一次就不看了。"""
        if self.stopped:
            return []
        own = boss.net
        self.net += own
        # 最高点只有 drawdown、high 看，而且都是「先把这一只算进去再看」，所以在看规则之前更新一次就够了；
        # 没有这两种规则、或者中途停了，它也照样是更新过的
        if pnl > self.peak:
            self.peak = pnl
        fired: list[Fired] = []
        for state in self._states:
            times = self._times(state, boss, own, pnl)
            if times <= 0:
                continue
            rule, then = state.rule, state.then
            self.fires[rule.id] += times
            if then.kind == "step":
                self._level = min(max(self._level + then.by * times, self._low), self._high)
            elif then.kind == "set":
                self._level = state.level
            elif then.kind == "base":
                self._level = self._base
            else:  # stop：档位不动
                self.stopped, self.stopped_by = True, rule.id
            self.stake = STAKES[self._level]
            fired.append(Fired(rule.id, times, self.stake))
            if self.stopped:
                break
        return fired

    def _times(self, state: _RuleState, boss: BossResult, own: float, pnl: int) -> int:
        """一条规则这一次触发几次（0：没触发），并把它的状态往前走一步。own：这只大怪的盈亏（次）。"""
        when = state.when
        kind = when.kind
        if kind in _PER_BOSS:
            # 满 count 只触发一次，然后重新数。不满足的那一只：要连着的（streak）清零，累计的不动
            if _holds(when, boss, own):
                state.n += 1
                if state.n >= when.count:
                    state.n = 0
                    return 1
            elif when.streak:
                state.n = 0
            return 0
        if kind in _RUNNING:
            x = self.net if kind == "net" else pnl / _WAN
            if when.repeat:
                # 阶梯：走到了第几格（value 的整数倍）；比走到过的最远一格多几格，就触发几次
                gone = -x if when.side == "loss" else x
                step = math.floor(gone / when.value) if gone > 0 else 0
                times = max(0, step - state.far)
                state.far = max(state.far, step)
                return times
            holds = _reached(when, x)
        elif kind == "drawdown":
            holds = self.peak - pnl >= when.value * _WAN
        else:  # high：这时正好在最高点
            holds = pnl >= self.peak
        # 边沿：从不成立变成成立的那一次才触发
        was, state.was = state.was, holds
        return 1 if holds and not was else 0


_DOWNWARD = STAKES[::-1]


def affordable(want: int, *, floor: int, low: int, bankroll: int, balance: int | None) -> int:
    """规则要 want 这一档，余额 balance 够不够：余额至少是倍率的 bankroll 倍才用这一档。从 want 往下到 floor，
    取第一个够的；一个都不够，给 min(floor, low)（low 是那一场平时的倍率）。bankroll ≤ 0 或 balance 为 None：
    不管余额，给 want。"""
    if bankroll <= 0 or balance is None:
        return want
    if want >= floor and balance >= want * bankroll:  # 重放时每一下点击都要问一次，绝大多数时候是够的
        return want
    for stake in _DOWNWARD:
        if floor <= stake < want and balance >= stake * bankroll:
            return stake
    return min(floor, low)


# -- 追分 ---------------------------------------------------------------------------------------

# 已经在用的那一档，离目标还差的低到它门槛的这么大一份时继续用，免得在门槛上来回切换。和 hud._KEEP_SHARE 是同一个
# 数：那个模块要 cv2 和 numpy，这里不能引
KEEP_SHARE = 0.8


def gain_line(plan: Plan, start: int | None) -> int:
    """本场赚到多少金币就停：stop_gain_wan 万和本金的 stop_gain_pct %，两条都设了时取近的那一条（实时的「赚了就停」
    也是哪个先到按哪个）。百分比向上取整，和实时一样：赚的 × 100 ≥ 本金 × 百分比 就算到了。一条都没设，或者只设了
    百分比、本金又不知道：0（不用）。"""
    lines = []
    if plan.stop_gain_wan > 0:
        lines.append(plan.stop_gain_wan * _WAN)
    if plan.stop_gain_pct > 0 and start is not None and start > 0:
        lines.append(-(-start * plan.stop_gain_pct // 100))
    return min(lines) if lines else 0


def chased(boss: int, gap: int | None, ratio: int, *, have: int | None = None) -> int:
    """追分：离「赚了就停」的目标还差 gap 金币时，打大怪用的倍率。平时是 boss（重放里是规则给的档）；差得越多押得
    越大：比 boss 高的档里，gap 够得上「倍率 × ratio」的最高一档。已经在用的那一档（have）多保留一会儿：gap 低至它
    门槛的 KEEP_SHARE 也接着用。ratio 为 0（不用）、gap 不知道、或者已经到了目标：boss。

    和实时点击时的 hud.chased 是同一个算法，一处改了另一处也要改（tests/test_whack_stake_rules.py 里拿两边对）。
    为什么这样押、800 这个数是怎么来的，见 hud.chased。"""
    if ratio <= 0 or gap is None or gap <= 0:
        return boss
    best = boss
    for stake in STAKES:
        if stake <= boss:
            continue
        need = stake * ratio
        if gap >= need or (stake == have and gap >= need * KEEP_SHARE):
            best = stake
    return best
