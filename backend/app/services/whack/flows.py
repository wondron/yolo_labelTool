"""自动操作流程: when something shows on the screen (the dragon, say), a fixed series of operations is done on
the device, for example to switch rooms.

    trigger   seen     one of its classes seen (at least confidence) for hold_ms; gaps up to GAP_S (a frame
                       or two the model missed) do not start it over
              absent   none of its classes seen (no classes: no animal at all) for hold_ms, gaps as above
              manual   only run by hand
    steps     tap       (x, y), held ms (0: press_ms of the config)
              swipe     (x, y) → (x2, y2) over ms
              back      the Android back key
              wait      ms
              wait_for  until one of classes shows (gone: until none does) for SURE_S, at most ms; then the
                        next step, or with on_timeout=stop the flow fails

Points are fractions of the frame, so a flow fits any frame of the aspect it was set up on (frame_width ×
frame_height; none given: any). Triggers count only during a session, a flow that ran rests cooldown_ms, and
when several are due the first in the list runs. A flow that leaves the board (leaves_board, switching rooms
for one) settles the animals on it (left), and what shows on the next board was there before
(started_midway) unless it comes up later; one that does not only covers the board while it runs.

Pure: the flows as data, their JSON, and the watcher that tells frame by frame which flow is due. The engine
runs the steps (in its tap thread: never at the same time as a tap).
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("whack")

TRIGGER_KINDS = ("seen", "absent", "manual")
STEP_KINDS = ("tap", "swipe", "back", "wait", "wait_for")
ON_TIMEOUT = ("next", "stop")

MAX_FLOWS = 50
MAX_STEPS = 100
MAX_NAME = 40
MAX_NOTE = 60
MAX_CLASSES = 50
MAX_CLASS_NAME = 64
ID_PATTERN = r"^[A-Za-z0-9_-]{1,40}$"
_ID = re.compile(ID_PATTERN)

# (lowest, highest) of every number; the API checks against the same table
FLOW_LIMITS: dict[str, tuple[float, float]] = {
    "confidence": (0.05, 0.99),
    "hold_ms": (0, 600_000),
    "cooldown_ms": (0, 3_600_000),
    "frame": (16, 20_000),
}
# What a step's ms means depends on its kind (see above); its range, and what it is when not given
STEP_MS: dict[str, tuple[int, int]] = {
    "tap": (0, 10_000),
    "swipe": (50, 10_000),
    "back": (0, 0),
    "wait": (0, 600_000),
    "wait_for": (100, 600_000),
}
STEP_MS_DEFAULT: dict[str, int] = {"tap": 0, "swipe": 300, "back": 0, "wait": 1000, "wait_for": 5000}
MAX_STEP_MS = max(high for _, high in STEP_MS.values())

GAP_S = 0.3  # a trigger's condition may fail this long (a missed frame or two) and still hold on
SURE_S = 0.2  # wait_for: what it waits for must hold this long


class FlowError(ValueError):
    """A flow that cannot be; the message is for people."""


@dataclass(frozen=True, slots=True)
class FlowTrigger:
    kind: str = "seen"  # TRIGGER_KINDS
    classes: tuple[str, ...] = ()  # class names
    confidence: float = 0.5
    hold_ms: int = 500


@dataclass(frozen=True, slots=True)
class FlowStep:
    kind: str  # STEP_KINDS
    x: float = 0.5  # tap, swipe: where (from), fractions of the frame
    y: float = 0.5
    x2: float = 0.5  # swipe: to
    y2: float = 0.5
    ms: int = 0  # see STEP_MS
    classes: tuple[str, ...] = ()  # wait_for
    gone: bool = False  # wait_for: until none of them shows
    on_timeout: str = "next"  # wait_for: ON_TIMEOUT
    note: str = ""


@dataclass(frozen=True, slots=True)
class Flow:
    id: str
    name: str
    steps: tuple[FlowStep, ...]
    trigger: FlowTrigger = FlowTrigger()
    enabled: bool = True
    cooldown_ms: int = 10_000
    leaves_board: bool = True  # it switches rooms or the like: the animals on the board are not seen again
    frame_width: int | None = None  # the frame its points were picked on
    frame_height: int | None = None

    @property
    def automatic(self) -> bool:
        return self.enabled and self.trigger.kind != "manual" and bool(self.steps)

    def aspect_matches(self, width: int, height: int, tolerance: float = 0.03) -> bool:
        if self.frame_width is None or self.frame_height is None:
            return True
        if width <= 0 or height <= 0:
            return False
        ours = self.frame_width / self.frame_height
        return abs(width / height - ours) <= tolerance * ours


# -- JSON ---------------------------------------------------------------------------------------


def _trigger_to_json(trigger: FlowTrigger) -> dict[str, Any]:
    return {"kind": trigger.kind, "classes": list(trigger.classes), "confidence": trigger.confidence,
            "hold_ms": trigger.hold_ms}


def _step_to_json(step: FlowStep) -> dict[str, Any]:
    return {"kind": step.kind, "x": step.x, "y": step.y, "x2": step.x2, "y2": step.y2, "ms": step.ms,
            "classes": list(step.classes), "gone": step.gone, "on_timeout": step.on_timeout, "note": step.note}


def flow_to_json(flow: Flow) -> dict[str, Any]:
    return {
        "id": flow.id, "name": flow.name, "enabled": flow.enabled, "trigger": _trigger_to_json(flow.trigger),
        "steps": [_step_to_json(step) for step in flow.steps], "cooldown_ms": flow.cooldown_ms,
        "leaves_board": flow.leaves_board, "frame_width": flow.frame_width, "frame_height": flow.frame_height,
    }


def flows_to_json(flows: Sequence[Flow]) -> dict[str, Any]:
    return {"flows": [flow_to_json(flow) for flow in flows]}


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


def _trigger(data: Any, label: str) -> FlowTrigger:
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise FlowError(f"{label}的触发条件要是一个对象")
    kind = data.get("kind", "seen")
    if kind not in TRIGGER_KINDS:
        raise FlowError(f"{label}的触发方式不认识：{kind}")
    classes = _classes(data.get("classes", []), f"{label}的触发类别")
    if kind == "seen" and not classes:
        raise FlowError(f"{label}：「看到类别时」要选至少一个类别")
    return FlowTrigger(
        kind=kind, classes=classes,
        confidence=_number(data.get("confidence", 0.5), FLOW_LIMITS["confidence"], f"{label}的置信度下限"),
        hold_ms=_integer(data.get("hold_ms", 500), FLOW_LIMITS["hold_ms"], f"{label}的持续时间"),
    )


def step_from_json(data: Any, label: str = "这一步") -> FlowStep:
    """One step from parsed JSON; raises FlowError. Fields its kind does not use are left at their defaults."""
    if not isinstance(data, dict):
        raise FlowError(f"{label}要是一个对象")
    kind = data.get("kind")
    if kind not in STEP_KINDS:
        raise FlowError(f"{label}的操作不认识：{kind}")
    note = _text(data.get("note", ""), MAX_NOTE, f"{label}的备注")
    ms_value = data.get("ms", STEP_MS_DEFAULT[kind])
    if kind == "back":  # takes no time of its own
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
    """One flow from parsed JSON; raises FlowError, saying what is wrong, when it cannot be one."""
    if not isinstance(data, dict):
        raise FlowError("流程要是一个对象")
    flow_id = data.get("id")
    if not isinstance(flow_id, str) or not _ID.match(flow_id):
        raise FlowError("流程的 id 要是 1–40 个字母、数字、- 或 _")
    name = _text(data.get("name"), MAX_NAME, "流程的名字")
    if not name:
        raise FlowError("流程要有名字")
    label = f"流程「{name}」"
    trigger = _trigger(data.get("trigger"), label)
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
    return Flow(
        id=flow_id, name=name, steps=steps, trigger=trigger,
        enabled=_flag(data.get("enabled", True), f"{label}的「启用」"),
        cooldown_ms=_integer(data.get("cooldown_ms", 10_000), FLOW_LIMITS["cooldown_ms"], f"{label}的冷却时间"),
        leaves_board=_flag(data.get("leaves_board", True), f"{label}的「离开场景」"),
        frame_width=frame[0], frame_height=frame[1],
    )


def check_flows(flows: Sequence[Flow]) -> None:
    """The list as a whole: not too many, every id once. Raises FlowError."""
    if len(flows) > MAX_FLOWS:
        raise FlowError(f"最多 {MAX_FLOWS} 个流程")
    seen: set[str] = set()
    for flow in flows:
        if flow.id in seen:
            raise FlowError(f"流程 id 重复了：{flow.id}")
        seen.add(flow.id)


def flows_from_json(data: Any) -> list[Flow]:
    """The flows of flows.json; one that cannot be read is left out (and logged), the others stay."""
    entries = data.get("flows") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    flows: list[Flow] = []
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
    return flows


# -- triggers -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sighting:
    """Something the model found in a frame, as the triggers see it."""

    name: str
    confidence: float
    animal: bool  # a small mole or a boss


def _matches(trigger: FlowTrigger, sighting: Sighting) -> bool:
    if sighting.confidence < trigger.confidence:
        return False
    return sighting.name in trigger.classes if trigger.classes else sighting.animal


def holds(trigger: FlowTrigger, found: Sequence[Sighting]) -> bool:
    """Whether a frame showing found meets the trigger's condition (not how long it has)."""
    seen = any(_matches(trigger, sighting) for sighting in found)
    return seen if trigger.kind == "seen" else not seen


class FlowWatcher:
    """Which flow is due, frame by frame: the first, in the order of the list, whose condition has held for its
    hold_ms and that is not resting. reset() starts every condition over (a session began, a flow ran: the
    screen is another one); rest() keeps a flow from coming again before a time (its cooldown)."""

    def __init__(self) -> None:
        self._since: dict[str, float] = {}  # flow id -> since when its condition holds
        self._last: dict[str, float] = {}  # flow id -> when it held last
        self._ready_at: dict[str, float] = {}  # flow id -> not due before this

    def reset(self) -> None:
        self._since.clear()
        self._last.clear()

    def rest(self, flow_id: str, until: float) -> None:
        self._ready_at[flow_id] = max(self._ready_at.get(flow_id, -math.inf), until)

    def due(self, flows: Iterable[Flow], t: float, found: Sequence[Sighting]) -> Flow | None:
        chosen: Flow | None = None
        for flow in flows:
            if not flow.automatic:
                continue
            key = flow.id
            if not holds(flow.trigger, found):
                continue  # since stays: a short gap does not start it over, a long one does (below)
            last = self._last.get(key)
            if last is None or t - last > GAP_S:
                self._since[key] = t
            self._last[key] = t
            if (chosen is None and t - self._since[key] >= flow.trigger.hold_ms / 1000
                    and t >= self._ready_at.get(key, -math.inf)):
                chosen = flow
        return chosen
