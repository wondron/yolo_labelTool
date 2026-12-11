"""动作和触发条件：在设备上执行的一串固定操作（比如切换房间、点一下倍率的箭头），以及
什么时候自动执行它。

动作（代码和接口里沿用 flow 这个名字，页面上叫「动作」）只管做什么：

    steps     tap       (x, y)，按住 ms（0：配置中的 press_ms）
              swipe     在 ms 内从 (x, y) → (x2, y2)
              back      Android 返回键
              wait      ms
              wait_for  直到 classes 中的一个出现（gone：直到一个都不出现）持续 SURE_S，最多 ms；然后进入
                        下一步，或在 on_timeout=stop 时动作失败
    button    页面的实时画面上，它的快捷按钮放在哪里（帧的比例）；None：不放

触发条件（trigger）只管什么时候做：它绑定一个动作（flow_id），它的条件（conditions）全部满足
并持续 hold_ms 时执行那个动作。一个动作可以绑定几个触发条件，也可以一个都不绑定（只手动
执行：页面上的按钮，或画面上的快捷按钮）。

    seen          看到 classes 中的某个类别（至少达到 confidence）
    absent        classes 中的类别一个都没看到（没有类别：没有任何动物）
    players       桌上有别的玩家
    alone         桌上只有自己
    player_stake  桌上某个别的玩家的倍率，与 value 相比满足 op（gte 至少、lte 至多、eq 等于、ne 不等于）
    stake         自己的倍率，与 value 相比满足 op
    balance       自己的余额，与 value 相比满足 op

后五种读的是游戏自己的控件（app.services.whack.hud）。控件看不见的帧（奖励让屏幕变暗，
或帧不是布局所量的形状）说明不了桌上的情况：那一帧上它们既不算满足也不算不满足，而是
看不出来（None）。

计时：条件要连续满足 hold_ms；最长 GAP_S 的间隔（模型漏掉的一两帧）不会让它重新开始计时，
看不出来的帧不算间隔也不算满足，所以动作只会在条件看得出来并且满足的那一帧开始。触发条件
只在场次期间计数；动作执行完之后（手动执行的也算），绑定它的每个触发条件各自休息自己的
cooldown_ms；多个同时到期时运行列表中的第一个。

只执行一次（once）：它的动作做完一次之后（手动执行的也算），条件一直满足就不再到期；要等条件
看得出来地不满足、并持续 hold_ms（至少 GAP_S），之后再满足才会再到期。看不出来的帧不算不满足。
开始点击时、执行了离开棋盘的动作之后都重新算：新的棋盘上一切重新看。不是只执行一次的（默认）：
冷却一过、条件还满足就再到期。

坐标点是帧的比例，因此动作适用于设置它时所基于的宽高比的任何帧（frame_width ×
frame_height；未给出：任意）。离开棋盘的动作（leaves_board，页面上叫「重新计数」，比如切换房间）会判定其上的
动物（left），下一个棋盘上显示的内容在之前就已经在那里（started_midway），除非它之后才
出现；不离开棋盘的动作只在运行期间遮住棋盘。

纯逻辑：作为数据的动作和触发条件、它们的 JSON，以及逐帧判断哪个触发条件到期的监视器。
引擎执行动作的步骤（在它的点击线程中：绝不与一次点击同时进行）。
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.services.whack.hud import STAKES

logger = logging.getLogger("whack")

CONDITION_KINDS = ("seen", "absent", "players", "alone", "player_stake", "stake", "balance")
CLASS_CONDITIONS = ("seen", "absent")  # 看模型找到的东西
NUMBER_CONDITIONS = ("player_stake", "stake", "balance")  # 拿一个数字与 value 比较
COMPARISONS = ("gte", "lte", "eq", "ne")
STEP_KINDS = ("tap", "swipe", "back", "wait", "wait_for")
ON_TIMEOUT = ("next", "stop")

MAX_FLOWS = 50
MAX_TRIGGERS = 100
MAX_CONDITIONS = 8
MAX_STEPS = 100
MAX_NAME = 40
MAX_NOTE = 60
MAX_CLASSES = 50
MAX_CLASS_NAME = 64
MAX_BALANCE = 10**12
ID_PATTERN = r"^[A-Za-z0-9_-]{1,40}$"
_ID = re.compile(ID_PATTERN)

# 每个数字的 (最低, 最高)；API 对照同一张表检查
FLOW_LIMITS: dict[str, tuple[float, float]] = {
    "confidence": (0.05, 0.99),
    "hold_ms": (0, 600_000),
    "cooldown_ms": (0, 3_600_000),
    "frame": (16, 20_000),
}
# 一个步骤的 ms 含义取决于它的种类（见上）；它的范围，以及未给出时的值
STEP_MS: dict[str, tuple[int, int]] = {
    "tap": (0, 10_000),
    "swipe": (50, 10_000),
    "back": (0, 0),
    "wait": (0, 600_000),
    "wait_for": (100, 600_000),
}
STEP_MS_DEFAULT: dict[str, int] = {"tap": 0, "swipe": 300, "back": 0, "wait": 1000, "wait_for": 5000}
MAX_STEP_MS = max(high for _, high in STEP_MS.values())

GAP_S = 0.3  # 触发条件可以这么长时间不满足（漏掉一两帧）而仍然成立
SURE_S = 0.2  # wait_for：它等待的内容必须持续这么久


class FlowError(ValueError):
    """不可能成立的动作或触发条件；消息是给人看的。"""


@dataclass(frozen=True, slots=True)
class FlowStep:
    kind: str  # STEP_KINDS
    x: float = 0.5  # tap, swipe：位置（起点），帧的比例
    y: float = 0.5
    x2: float = 0.5  # swipe：终点
    y2: float = 0.5
    ms: int = 0  # 见 STEP_MS
    classes: tuple[str, ...] = ()  # wait_for
    gone: bool = False  # wait_for：直到它们一个都不出现
    on_timeout: str = "next"  # wait_for: ON_TIMEOUT
    note: str = ""


@dataclass(frozen=True, slots=True)
class Flow:
    """一个动作。"""

    id: str
    name: str
    steps: tuple[FlowStep, ...]
    leaves_board: bool = True  # 它切换房间之类：棋盘上的动物不会再被看到
    frame_width: int | None = None  # 选取它的点时所在的帧
    frame_height: int | None = None
    button: tuple[float, float] | None = None  # 实时画面上它的快捷按钮摆在哪里，帧的比例

    def aspect_matches(self, width: int, height: int, tolerance: float = 0.03) -> bool:
        if self.frame_width is None or self.frame_height is None:
            return True
        if width <= 0 or height <= 0:
            return False
        ours = self.frame_width / self.frame_height
        return abs(width / height - ours) <= tolerance * ours


@dataclass(frozen=True, slots=True)
class Condition:
    kind: str  # CONDITION_KINDS
    classes: tuple[str, ...] = ()  # seen, absent：类别名
    confidence: float = 0.5  # seen, absent
    op: str = "gte"  # player_stake, stake, balance: COMPARISONS
    value: int = 0  # player_stake, stake：STAKES 中的一档；balance：金币


@dataclass(frozen=True, slots=True)
class Trigger:
    """什么时候自动执行一个动作：conditions 全部满足并持续 hold_ms。"""

    id: str
    flow_id: str  # 它执行的动作
    conditions: tuple[Condition, ...]
    enabled: bool = True
    hold_ms: int = 500
    cooldown_ms: int = 10_000  # 动作执行完之后，这么久内它不再启动那个动作
    once: bool = False  # 条件一直满足时只执行一次：要等条件不满足（持续 hold_ms）之后再满足才会再执行


# -- JSON ---------------------------------------------------------------------------------------


def _step_to_json(step: FlowStep) -> dict[str, Any]:
    return {"kind": step.kind, "x": step.x, "y": step.y, "x2": step.x2, "y2": step.y2, "ms": step.ms,
            "classes": list(step.classes), "gone": step.gone, "on_timeout": step.on_timeout, "note": step.note}


def flow_to_json(flow: Flow) -> dict[str, Any]:
    return {
        "id": flow.id, "name": flow.name, "steps": [_step_to_json(step) for step in flow.steps],
        "leaves_board": flow.leaves_board, "frame_width": flow.frame_width, "frame_height": flow.frame_height,
        "button": None if flow.button is None else {"x": flow.button[0], "y": flow.button[1]},
    }


def _condition_to_json(condition: Condition) -> dict[str, Any]:
    return {"kind": condition.kind, "classes": list(condition.classes), "confidence": condition.confidence,
            "op": condition.op, "value": condition.value}


def trigger_to_json(trigger: Trigger) -> dict[str, Any]:
    return {
        "id": trigger.id, "flow_id": trigger.flow_id, "enabled": trigger.enabled,
        "conditions": [_condition_to_json(condition) for condition in trigger.conditions],
        "hold_ms": trigger.hold_ms, "cooldown_ms": trigger.cooldown_ms, "once": trigger.once,
    }


def flows_to_json(flows: Sequence[Flow], triggers: Sequence[Trigger]) -> dict[str, Any]:
    return {"flows": [flow_to_json(flow) for flow in flows],
            "triggers": [trigger_to_json(trigger) for trigger in triggers]}


def _number(value: Any, limits: tuple[float, float], what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FlowError(f"{what}要是数字")
    low, high = limits
    if not low <= value <= high:
        raise FlowError(f"{what}要在 {low:g}–{high:g} 之间")
    return float(value)


def _integer(value: Any, limits: tuple[float, float], what: str) -> int:
    number = _number(value, limits, what)
    if number != int(number):
        raise FlowError(f"{what}要是整数")
    return int(number)


def _flag(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise FlowError(f"{what}要是 true 或 false")
    return value


def _text(value: Any, limit: int, what: str) -> str:
    if not isinstance(value, str):
        raise FlowError(f"{what}要是文字")
    text = value.strip()
    if len(text) > limit:
        raise FlowError(f"{what}最多 {limit} 个字")
    return text


def _classes(value: Any, what: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise FlowError(f"{what}要是类别名的列表")
    names: list[str] = []
    for entry in value:
        name = _text(entry, MAX_CLASS_NAME, what)
        if name and name not in names:
            names.append(name)
    if len(names) > MAX_CLASSES:
        raise FlowError(f"{what}最多 {MAX_CLASSES} 个")
    return tuple(names)


def _fraction(value: Any, what: str) -> float:
    return _number(value, (0.0, 1.0), what)


def _id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise FlowError(f"{what}要是 1–40 个字母、数字、- 或 _")
    return value


def step_from_json(data: Any, label: str = "这一步") -> FlowStep:
    """从解析后的 JSON 得到一个步骤；抛出 FlowError。它的种类不使用的字段保持默认值。"""
    if not isinstance(data, dict):
        raise FlowError(f"{label}要是一个对象")
    kind = data.get("kind")
    if kind not in STEP_KINDS:
        raise FlowError(f"{label}的操作不认识：{kind}")
    note = _text(data.get("note", ""), MAX_NOTE, f"{label}的备注")
    ms_value = data.get("ms", STEP_MS_DEFAULT[kind])
    if kind == "back":  # 本身不占用时间
        _integer(ms_value, (0, MAX_STEP_MS), f"{label}的时长")
        return FlowStep(kind=kind, note=note)
    ms = _integer(ms_value, STEP_MS[kind], f"{label}的时长")
    if kind == "wait":
        return FlowStep(kind=kind, ms=ms, note=note)
    if kind == "wait_for":
        classes = _classes(data.get("classes", []), f"{label}等待的类别")
        if not classes:
            raise FlowError(f"{label}：「等类别出现/消失」要选至少一个类别")
        on_timeout = data.get("on_timeout", "next")
        if on_timeout not in ON_TIMEOUT:
            raise FlowError(f"{label}超时后怎么办不认识：{on_timeout}")
        return FlowStep(kind=kind, ms=ms, classes=classes, gone=_flag(data.get("gone", False), f"{label}的「消失」"),
                        on_timeout=on_timeout, note=note)
    x = _fraction(data.get("x"), f"{label}的横坐标")
    y = _fraction(data.get("y"), f"{label}的纵坐标")
    if kind == "tap":
        return FlowStep(kind=kind, x=x, y=y, x2=x, y2=y, ms=ms, note=note)
    return FlowStep(kind=kind, x=x, y=y, x2=_fraction(data.get("x2"), f"{label}终点的横坐标"),
                    y2=_fraction(data.get("y2"), f"{label}终点的纵坐标"), ms=ms, note=note)


def flow_from_json(data: Any) -> Flow:
    """从解析后的 JSON 得到一个动作；它不能成为一个动作时抛出 FlowError，并说明哪里不对。
    （旧格式的流程里还有 trigger、enabled 和 cooldown_ms：这里不看它们，见 flows_from_json。）"""
    if not isinstance(data, dict):
        raise FlowError("动作要是一个对象")
    flow_id = _id(data.get("id"), "动作的 id ")
    name = _text(data.get("name"), MAX_NAME, "动作的名字")
    if not name:
        raise FlowError("动作要有名字")
    label = f"动作「{name}」"
    entries = data.get("steps")
    if not isinstance(entries, list) or not entries:
        raise FlowError(f"{label}至少要有一步")
    if len(entries) > MAX_STEPS:
        raise FlowError(f"{label}最多 {MAX_STEPS} 步")
    steps = tuple(step_from_json(entry, f"{label}第 {number} 步") for number, entry in enumerate(entries, 1))
    width, height = data.get("frame_width"), data.get("frame_height")
    if width is None and height is None:
        frame: tuple[int | None, int | None] = (None, None)
    else:
        frame = (_integer(width, FLOW_LIMITS["frame"], f"{label}的画面宽"),
                 _integer(height, FLOW_LIMITS["frame"], f"{label}的画面高"))
    place = data.get("button")
    if place is None:
        button = None
    elif isinstance(place, dict):
        button = (_fraction(place.get("x"), f"{label}的快捷按钮的横坐标"),
                  _fraction(place.get("y"), f"{label}的快捷按钮的纵坐标"))
    else:
        raise FlowError(f"{label}的快捷按钮要是一个位置，或者没有")
    return Flow(
        id=flow_id, name=name, steps=steps,
        leaves_board=_flag(data.get("leaves_board", True), f"{label}的「重新计数」"),
        frame_width=frame[0], frame_height=frame[1], button=button,
    )


def condition_from_json(data: Any, label: str = "这个条件") -> Condition:
    """从解析后的 JSON 得到一个条件；抛出 FlowError。它的种类不使用的字段保持默认值。"""
    if not isinstance(data, dict):
        raise FlowError(f"{label}要是一个对象")
    kind = data.get("kind")
    if kind not in CONDITION_KINDS:
        raise FlowError(f"{label}的种类不认识：{kind}")
    if kind in CLASS_CONDITIONS:
        classes = _classes(data.get("classes", []), f"{label}的类别")
        if kind == "seen" and not classes:
            raise FlowError(f"{label}：「看到类别」要选至少一个类别")
        return Condition(kind=kind, classes=classes, confidence=_number(
            data.get("confidence", 0.5), FLOW_LIMITS["confidence"], f"{label}的置信度下限"))
    if kind not in NUMBER_CONDITIONS:
        return Condition(kind=kind)
    op = data.get("op", "gte")
    if op not in COMPARISONS:
        raise FlowError(f"{label}的比较方式不认识：{op}")
    value = data.get("value")
    if isinstance(value, bool) or not isinstance(value, int):
        raise FlowError(f"{label}要比较的数要是整数")
    if kind == "balance":
        if not 0 <= value <= MAX_BALANCE:
            raise FlowError(f"{label}的余额要在 0–{MAX_BALANCE:,} 之间")
    elif value not in STAKES:
        raise FlowError(f"{label}的倍率要是游戏里有的一档：{'、'.join(f'{stake:,}' for stake in STAKES)}")
    return Condition(kind=kind, op=op, value=value)


def trigger_from_json(data: Any, label: str = "触发条件") -> Trigger:
    """从解析后的 JSON 得到一个触发条件；抛出 FlowError，并说明哪里不对。它绑定的动作是否存在
    由 check_flows 检查。"""
    if not isinstance(data, dict):
        raise FlowError(f"{label}要是一个对象")
    trigger_id = _id(data.get("id"), f"{label}的 id ")
    flow_id = data.get("flow_id")
    if not isinstance(flow_id, str) or not _ID.match(flow_id):
        raise FlowError(f"{label}要选一个动作")
    entries = data.get("conditions")
    if not isinstance(entries, list) or not entries:
        raise FlowError(f"{label}至少要有一个条件")
    if len(entries) > MAX_CONDITIONS:
        raise FlowError(f"{label}最多 {MAX_CONDITIONS} 个条件")
    conditions = tuple(condition_from_json(entry, f"{label}的第 {number} 个条件")
                       for number, entry in enumerate(entries, 1))
    return Trigger(
        id=trigger_id, flow_id=flow_id, conditions=conditions,
        enabled=_flag(data.get("enabled", True), f"{label}的「启用」"),
        hold_ms=_integer(data.get("hold_ms", 500), FLOW_LIMITS["hold_ms"], f"{label}的持续时间"),
        cooldown_ms=_integer(data.get("cooldown_ms", 10_000), FLOW_LIMITS["cooldown_ms"], f"{label}的冷却时间"),
        once=_flag(data.get("once", False), f"{label}的「只执行一次」"),
    )


def check_flows(flows: Sequence[Flow], triggers: Sequence[Trigger]) -> None:
    """整份列表：不能太多，每个 id 只出现一次，每个触发条件绑定的动作都在。抛出 FlowError。"""
    if len(flows) > MAX_FLOWS:
        raise FlowError(f"最多 {MAX_FLOWS} 个动作")
    if len(triggers) > MAX_TRIGGERS:
        raise FlowError(f"最多 {MAX_TRIGGERS} 个触发条件")
    ids: set[str] = set()
    for flow in flows:
        if flow.id in ids:
            raise FlowError(f"动作 id 重复了：{flow.id}")
        ids.add(flow.id)
    seen: set[str] = set()
    for trigger in triggers:
        if trigger.id in seen:
            raise FlowError(f"触发条件 id 重复了：{trigger.id}")
        seen.add(trigger.id)
        if trigger.flow_id not in ids:
            raise FlowError("有触发条件绑定的动作不存在（可能已经删掉了）：请给它另选一个动作，或者把它删掉")


def is_legacy(data: Any) -> bool:
    """第一版的 flows.json：触发条件写在每个流程里，没有单独的 triggers。"""
    return isinstance(data, dict) and isinstance(data.get("flows"), list) and "triggers" not in data


def _legacy_trigger(entry: dict[str, Any], flow: Flow) -> Trigger | None:
    """第一版的流程自带的触发条件，拆出来绑定在由它变成的动作上，沿用流程的 id。只手动
    运行的（manual）没有。"""
    old = entry.get("trigger")
    if not isinstance(old, dict) or old.get("kind", "seen") == "manual":
        return None
    try:
        return trigger_from_json({
            "id": flow.id, "flow_id": flow.id, "enabled": entry.get("enabled", True),
            "conditions": [{"kind": old.get("kind", "seen"), "classes": old.get("classes", []),
                            "confidence": old.get("confidence", 0.5)}],
            "hold_ms": old.get("hold_ms", 500), "cooldown_ms": entry.get("cooldown_ms", 10_000),
        }, f"动作「{flow.name}」原来的触发条件")
    except FlowError as exc:
        logger.warning("ignoring the trigger of an old flow of flows.json: %s", exc)
        return None


def flows_from_json(data: Any) -> tuple[list[Flow], list[Trigger]]:
    """flows.json 中的动作和触发条件；无法读取的会被略过（并记入日志），其余保留。第一版的
    文件（见 is_legacy）里每个流程变成一个动作，它自带的触发条件变成绑定这个动作的触发条件。"""
    entries = data.get("flows") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return [], []
    legacy = is_legacy(data)
    flows: list[Flow] = []
    triggers: list[Trigger] = []
    ids: set[str] = set()
    for entry in entries[:MAX_FLOWS]:
        try:
            flow = flow_from_json(entry)
        except FlowError as exc:
            logger.warning("ignoring a flow of flows.json: %s", exc)
            continue
        if flow.id in ids:
            logger.warning("ignoring a second flow with id %s", flow.id)
            continue
        ids.add(flow.id)
        flows.append(flow)
        if legacy:
            trigger = _legacy_trigger(entry, flow)
            if trigger is not None:
                triggers.append(trigger)
    listed = data.get("triggers")
    seen: set[str] = set()
    for entry in listed[:MAX_TRIGGERS] if isinstance(listed, list) else []:
        try:
            trigger = trigger_from_json(entry)
        except FlowError as exc:
            logger.warning("ignoring a trigger of flows.json: %s", exc)
            continue
        if trigger.id in seen or trigger.flow_id not in ids:
            logger.warning("ignoring trigger %s of flows.json: a second one with its id, or its flow is not there",
                           trigger.id)
            continue
        seen.add(trigger.id)
        triggers.append(trigger)
    return flows, triggers


# -- 触发条件 -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sighting:
    """模型在一帧中找到的东西，按触发条件所看到的样子。"""

    name: str
    confidence: float
    animal: bool  # 小怪或大怪


@dataclass(frozen=True, slots=True)
class Table:
    """游戏的控件在一帧上说明的桌上的情况（app.services.whack.hud），按触发条件所看到的样子。
    只有控件看得见的帧才有；其中每一项仍然可能是还不知道（None）。"""

    others: int | None = None  # 桌上别的玩家有几个
    alone: bool | None = None  # 桌上只有自己（要控件已经可见一会儿才知道）
    seats: tuple[int | None, ...] = ()  # 每个座位上玩家的倍率；None：那里没人
    stake: int | None = None  # 自己的倍率
    balance: int | None = None  # 自己的余额


def _matches(condition: Condition, sighting: Sighting) -> bool:
    if sighting.confidence < condition.confidence:
        return False
    return sighting.name in condition.classes if condition.classes else sighting.animal


def _compare(have: int, op: str, value: int) -> bool:
    if op == "gte":
        return have >= value
    if op == "lte":
        return have <= value
    return have == value if op == "eq" else have != value


def holds(condition: Condition, found: Sequence[Sighting], table: Table | None) -> bool | None:
    """显示 found、控件说明 table 的一帧是否满足一个条件（不看它已持续多久）。None：看不出来
    （控件看不见，或它要看的那一项还不知道）。"""
    kind = condition.kind
    if kind in CLASS_CONDITIONS:
        seen = any(_matches(condition, sighting) for sighting in found)
        return seen if kind == "seen" else not seen
    if table is None:
        return None
    if kind == "players":
        return None if table.others is None else table.others > 0
    if kind == "alone":
        return table.alone
    if kind == "player_stake":
        if table.others is None:
            return None
        return any(stake is not None and _compare(stake, condition.op, condition.value) for stake in table.seats)
    have = table.stake if kind == "stake" else table.balance
    return None if have is None else _compare(have, condition.op, condition.value)


def met(conditions: Sequence[Condition], found: Sequence[Sighting], table: Table | None) -> bool | None:
    """一帧是否满足全部条件。有一个不满足：False；否则有一个看不出来：None；否则 True。"""
    unsure = False
    for condition in conditions:
        state = holds(condition, found, table)
        if state is False:
            return False
        unsure = unsure or state is None
    return None if unsure else True


class FlowWatcher:
    """逐帧判断哪个触发条件到期：列表顺序中第一个启用的、条件已持续其 hold_ms、不在休息、
    也不是已经执行过的只执行一次的触发条件。reset() 让每个条件重新开始计时（场次开始了、动作运行了：
    屏幕已是另一个了）；rest() 让一个触发条件在某个时间之前不再到期（它的冷却）；spend() 记下一个
    只执行一次的触发条件已经执行过，rearm() 让它们重新算。"""

    def __init__(self) -> None:
        self._since: dict[str, float] = {}  # 触发条件 id -> 它的条件从何时起成立
        self._last: dict[str, float] = {}  # 触发条件 id -> 它上次成立的时间
        self._ready_at: dict[str, float] = {}  # 触发条件 id -> 这个时间之前不到期
        self._spent: set[str] = set()  # 已经执行过的只执行一次的触发条件
        self._off_since: dict[str, float] = {}  # 其中条件从何时起（看得出来地）不满足

    def reset(self) -> None:
        """每个条件重新开始计时；已经执行过的只执行一次的照旧等条件变化。"""
        self._since.clear()
        self._last.clear()
        self._off_since.clear()

    def rest(self, trigger_id: str, until: float) -> None:
        self._ready_at[trigger_id] = max(self._ready_at.get(trigger_id, -math.inf), until)

    def resting(self, trigger_id: str, t: float) -> float:
        """一个触发条件还要休息多少秒；0：不在休息。"""
        return max(0.0, self._ready_at.get(trigger_id, -math.inf) - t)

    def spend(self, trigger_id: str) -> None:
        """一个只执行一次的触发条件执行过了：条件变化之前它不再到期。"""
        self._spent.add(trigger_id)
        self._off_since.pop(trigger_id, None)

    def spent(self, trigger_id: str) -> bool:
        return trigger_id in self._spent

    def rearm(self, keep: Iterable[str] = ()) -> None:
        """只执行一次的触发条件都重新算（keep 里的除外）：条件满足够久就又会到期。"""
        kept = set(keep)
        self._spent &= kept
        for trigger_id in [key for key in self._off_since if key not in kept]:
            del self._off_since[trigger_id]

    def due(self, triggers: Iterable[Trigger], t: float, states: Mapping[str, bool | None]) -> Trigger | None:
        """states：每个触发条件在这一帧上满不满足（met）。"""
        chosen: Trigger | None = None
        for trigger in triggers:
            if not trigger.enabled:
                continue
            key = trigger.id
            state = states.get(key)
            last = self._last.get(key)
            if state is None:
                # 看不出来（奖励遮住了控件）：不算满足，也不算间隔，正在计的时接着计；也不算不满足
                if last is not None and t - last <= GAP_S:
                    self._last[key] = t
                continue
            if not state:
                # since 保留：短暂的间隔不会让它重新开始，长的会（见下）。执行过的只执行一次的，不满足
                # 持续得和满足一样久（至少 GAP_S）才算条件变了
                if key in self._spent:
                    off = self._off_since.setdefault(key, t)
                    if t - off >= max(trigger.hold_ms / 1000, GAP_S):
                        self._spent.discard(key)
                        del self._off_since[key]
                continue
            self._off_since.pop(key, None)
            if last is None or t - last > GAP_S:
                self._since[key] = t
            self._last[key] = t
            if (chosen is None and key not in self._spent and t - self._since[key] >= trigger.hold_ms / 1000
                    and t >= self._ready_at.get(key, -math.inf)):
                chosen = trigger
        return chosen
