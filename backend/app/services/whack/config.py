"""What can be tuned on the page, and where the holes are. Both are JSON files in the data directory.

Durations are milliseconds here and on the wire; the tracker works in seconds of time.perf_counter().
Stakes (倍率: what a tap costs) are the game's own coins.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Literal

from app.core.enums import ClassRole
from app.services.whack.flows import Flow, flows_from_json, flows_to_json
from app.services.whack.hud import DEFAULT_HUD, STAKES, Hud, hud_from_json

logger = logging.getLogger("whack")

KeyframeMode = Literal["all", "uncertain", "none"]
# How the loop changes the stake: by the arrows beside the number (one stake a tap), or by the panel a tap on
# the number opens (any stake in two taps)
StakeMethod = Literal["arrows", "panel"]
STAKE_METHODS: tuple[StakeMethod, ...] = ("arrows", "panel")

BOSSES = ("白熊", "龙龟", "狮子", "牛魔王", "火焰鸟", "腾蛇")

# A boss's own classes are named after it: 「狮子打掉」 is the lion knocked down, 「狮子奖励」 its reward,
# 「白熊被抢」 the white bear killed by somebody else. The tracker finds a class's boss by these endings.
BOSS_SUFFIXES: dict[ClassRole, str] = {
    ClassRole.BOSS_HIT: "打掉",
    ClassRole.BOSS_REWARD: "奖励",
    ClassRole.BOSS_STOLEN: "被抢",
}

# What each class does, by name: names survive retraining, ids may not. Unlisted classes are moles.
DEFAULT_ROLES: dict[str, ClassRole] = {
    "小怪打掉": ClassRole.KILL_SELF,
    "小怪被抢": ClassRole.KILL_OTHER,
    "龙": ClassRole.SKIP,  # the full-screen dragon: never labelled, cannot be hit
    **{boss: ClassRole.BOSS for boss in BOSSES},
    **{boss + BOSS_SUFFIXES[ClassRole.BOSS_HIT]: ClassRole.BOSS_HIT for boss in BOSSES},
    **{boss + BOSS_SUFFIXES[ClassRole.BOSS_REWARD]: ClassRole.BOSS_REWARD for boss in BOSSES},
    "白熊被抢": ClassRole.BOSS_STOLEN,  # only the white bear shows who stole it
    "钥匙奖励": ClassRole.BONUS,  # comes at random: no taps until it is gone
}

# How long an animal of each type stays up when nobody knocks it out, first seen → gone, by name. Measured on
# the recorded games: the escapes of a type all last this long, give or take 0.3 s. 0 or unlisted: not known.
DEFAULT_LIFETIMES_MS: dict[str, int] = {
    "老鼠": 10600, "鼹鼠": 10600, "小狗": 15600, "野猪": 15600, "猫头鹰": 18600, "狼人": 18600,
    "白头鹰": 20600, "牛战士": 25600,
    "白熊": 51300, "龙龟": 51000, "狮子": 51400, "牛魔王": 51300, "火焰鸟": 51600, "腾蛇": 52500,
}
MAX_LIFETIME_MS = 600_000

# (lowest, highest) of every number; the API and the JSON file are checked against the same table
LIMITS: dict[str, tuple[float, float]] = {
    "confidence": (0.01, 0.99),
    "effect_confidence": (0.01, 0.99),
    "tap_interval_ms": (30, 5000),
    "hole_interval_ms": (50, 10000),
    "press_ms": (10, 500),
    "max_clicks_per_mole": (1, 1000),
    "max_clicks_per_boss": (1, 2000),
    "appear_frames": (1, 30),
    "appear_ms": (0, 3000),
    "vanish_frames": (1, 60),
    "vanish_ms": (0, 5000),
    "switch_frames": (2, 120),
    "switch_ms": (100, 10000),
    "cooldown_ms": (0, 10000),
    "effect_wait_ms": (100, 10000),
    "effect_lead_ms": (0, 5000),
    "effect_margin": (0.0, 2.0),
    "reward_wait_ms": (500, 30000),
    "life_tolerance_ms": (100, 10000),
    "min_vote_share": (0.0, 1.0),
    "max_frame_gap_ms": (50, 10000),
    "stale_frame_ms": (30, 5000),
    "scene_change_holes": (2, 50),
    "scene_change_ms": (0, 5000),
    "preview_fps": (1, 30),
    "clip_seconds": (1, 60),
    "clip_fps": (1, 30),
    "lowconf_min": (0.01, 0.99),
    "lowconf_max": (0.02, 1.0),
    "lowconf_gap_s": (1, 600),
    "lowconf_max_frames": (1, 5000),
    "stake_bankroll": (10, 1_000_000),
}


@dataclass(frozen=True, slots=True)
class WhackConfig:
    # Detections below these are dropped: moles and bosses / the small kill-effect texts
    confidence: float = 0.35
    effect_confidence: float = 0.30
    # Between any two taps, and between two taps on the same hole (the game needs time to register a hit)
    tap_interval_ms: int = 150
    hole_interval_ms: int = 350
    press_ms: int = 40  # finger down → up
    # Safety: something that never dies is not an animal. A small mole gets this many taps at most, a boss
    # its own number (it takes many more: at four taps a second, 200 is its whole time up)
    max_clicks_per_mole: int = 80
    max_clicks_per_boss: int = 200
    # Debounce: a mole counts once seen in this many consecutive frames spanning this long; gone likewise
    appear_frames: int = 2
    appear_ms: int = 120
    vanish_frames: int = 3
    vanish_ms: int = 250
    # Another animal in the same hole without a gap: that long, and the old one was steady before
    switch_frames: int = 6
    switch_ms: int = 800
    cooldown_ms: int = 300  # after an outcome, the hole ignores what it shows for this long
    # Kill evidence of a small mole: its effect inside its last box (widened by effect_margin of its size),
    # first seen between effect_lead_ms before the mole was last seen and effect_wait_ms after it vanished
    effect_wait_ms: int = 1500
    effect_lead_ms: int = 600
    effect_margin: float = 0.25
    # A boss knocked down whose reward has not come this long after the last sign of it (itself, or its
    # 「X打掉」 floating away) was stolen; one gone without being knocked down timed out after as long
    reward_wait_ms: int = 3000
    # Every animal stays up the same time as the others of its type (class_life_ms, by name; 0: not known)
    # unless it is knocked out. Gone no earlier than life_tolerance_ms before that and no kill effect: timed
    # out. Gone well before without one: knocked out unseen, not counted
    life_tolerance_ms: int = 1000
    min_vote_share: float = 0.5  # the voted type must have at least this share of the frames
    max_frame_gap_ms: int = 500  # frames further apart than this: what happened in between is unknown
    stale_frame_ms: int = 300  # no taps on a frame older than this
    # This many holes emptying within scene_change_ms of each other is a scene change, not escapes
    scene_change_holes: int = 4
    scene_change_ms: int = 400
    keyframes: KeyframeMode = "all"
    preview_fps: int = 12
    # 保留数据: while a device is connected the last clip_seconds of the screen, clip_fps frames a second, stay
    # in memory; 「保留数据」 turns them into a video of the save directory, to be annotated
    clip_seconds: int = 10
    clip_fps: int = 10
    # 低置信度截图: while tapping, a frame with a box the model was unsure of (confidence lowconf_min to below
    # lowconf_max) goes into the save directory, to be annotated and trained on: one video per session, at most
    # one frame every lowconf_gap_s seconds and lowconf_max_frames of a session (app.services.whack.lowconf)
    lowconf: bool = True
    lowconf_min: float = 0.15
    lowconf_max: float = 0.50
    lowconf_gap_s: int = 2
    lowconf_max_frames: int = 500
    # 自动倍率 (app.services.whack.hud): the loop sets what a tap costs by itself, from what the game's own
    # controls show. Alone at the table with a boss to hit it plays at stake_boss, as far as the balance
    # allows: the balance must be at least stake_bankroll times the stake. Otherwise at stake_low: always
    # while another player is at the table, or while that cannot be told. At more than stake_low only bosses
    # are tapped; while the stake cannot be read, nothing is. stake_method: how the stake is changed
    stake_auto: bool = False
    stake_low: int = STAKES[0]
    stake_boss: int = STAKES[1]
    stake_bankroll: int = 500
    stake_method: StakeMethod = "arrows"
    class_roles: dict[str, ClassRole] = field(default_factory=lambda: dict(DEFAULT_ROLES))
    class_life_ms: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_LIFETIMES_MS))

    def role(self, name: str | None) -> ClassRole:
        return self.class_roles.get(name or "", ClassRole.MOLE)

    def life_ms(self, name: str | None) -> int:
        """How long an animal of this type stays up; 0: not known."""
        return self.class_life_ms.get(name or "", 0)

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["class_roles"] = {name: role.value for name, role in self.class_roles.items()}
        return data


def _number_ok(name: str, value: Any) -> bool:
    low, high = LIMITS[name]
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and low <= value <= high)


def lowconf_problem(config: WhackConfig) -> str | None:
    """Why the band of 低置信度截图 is no band; None when it is one."""
    if config.lowconf_min >= config.lowconf_max:
        return "低置信度截图：置信度的下限要小于上限"
    return None


def stake_problem(config: WhackConfig) -> str | None:
    """Why the stakes of 自动倍率 do not go together; None when they do."""
    if config.stake_low not in STAKES or config.stake_boss not in STAKES:
        return "自动倍率：倍率只能是 " + "、".join(f"{stake:,}" for stake in STAKES)
    if config.stake_boss < config.stake_low:
        return "自动倍率：打大怪的倍率不能低于平时的倍率"
    return None


def config_problem(config: WhackConfig) -> str | None:
    """Why these tunables cannot be saved together; None when they can."""
    return lowconf_problem(config) or stake_problem(config)


def with_default_roles(roles: dict[str, ClassRole]) -> dict[str, ClassRole]:
    """The roles given, and the default role of every class they do not name (a class the model gained
    after the roles were saved)."""
    return {**DEFAULT_ROLES, **roles}


def with_default_lifetimes(lifetimes: dict[str, int]) -> dict[str, int]:
    """The lifetimes given (0 among them: not known), and the default one of every type they do not name."""
    return {**DEFAULT_LIFETIMES_MS, **lifetimes}


def lifetime_ok(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and 0 <= value <= MAX_LIFETIME_MS)


def config_from_json(data: Any, base: WhackConfig | None = None) -> WhackConfig:
    """A config from a parsed JSON object; values that are missing or out of range keep base's."""
    base = base or WhackConfig()
    if not isinstance(data, dict):
        return base
    changes: dict[str, Any] = {}
    for item in fields(WhackConfig):
        if item.name not in data:
            continue
        value = data[item.name]
        if item.name == "class_roles":
            if isinstance(value, dict):
                roles = {}
                for name, role in value.items():
                    try:
                        roles[str(name)] = ClassRole(role)
                    except ValueError:
                        logger.warning("ignoring unknown role %r of class %r", role, name)
                changes["class_roles"] = with_default_roles(roles)
        elif item.name == "class_life_ms":
            if isinstance(value, dict):
                lifetimes = {}
                for name, life in value.items():
                    if lifetime_ok(life):
                        lifetimes[str(name)] = int(life)
                    else:
                        logger.warning("ignoring lifetime %r of class %r", life, name)
                changes["class_life_ms"] = with_default_lifetimes(lifetimes)
        elif item.name == "keyframes":
            if value in ("all", "uncertain", "none"):
                changes["keyframes"] = value
        elif item.name in ("lowconf", "stake_auto"):
            if isinstance(value, bool):
                changes[item.name] = value
            else:
                logger.warning("ignoring %s=%r in the whack config", item.name, value)
        elif item.name in ("stake_low", "stake_boss"):
            if not isinstance(value, bool) and value in STAKES:
                changes[item.name] = int(value)
            else:
                logger.warning("ignoring %s=%r in the whack config: not a stake of the game", item.name, value)
        elif item.name == "stake_method":
            if value in STAKE_METHODS:
                changes["stake_method"] = value
            else:
                logger.warning("ignoring stake_method=%r in the whack config", value)
        elif item.name in LIMITS and _number_ok(item.name, value):
            changes[item.name] = float(value) if isinstance(base.__getattribute__(item.name), float) else int(value)
        else:
            logger.warning("ignoring %s=%r in the whack config", item.name, value)
    config = replace(base, **changes)
    if lowconf_problem(config) is not None:  # each in range, but not a band together
        logger.warning("ignoring the band %s–%s of 低置信度截图", config.lowconf_min, config.lowconf_max)
        config = replace(config, lowconf_min=base.lowconf_min, lowconf_max=base.lowconf_max)
    if stake_problem(config) is not None:  # each a stake, but the boss one below the usual one
        logger.warning("ignoring the stakes %s and %s of 自动倍率", config.stake_low, config.stake_boss)
        config = replace(config, stake_low=base.stake_low, stake_boss=base.stake_boss)
    return config


@dataclass(frozen=True, slots=True)
class Hole:
    """Where the bottom middle of a mole standing in this hole is, as fractions of the frame."""

    x: float
    y: float


BossRegions = tuple[tuple[int, ...], ...]

# Where a boss can stand on the 3-4-3 board, as the holes it covers (from 0; holes 1·4·5, 2·5·6 and 3·6·7
# on the page): left, middle, right. The middle one shares a hole with each side, so a boss there stands
# alone; one on the left and one on the right can stand at the same time.
DEFAULT_BOSS_REGIONS: BossRegions = ((0, 3, 4), (1, 4, 5), (2, 5, 6))
MAX_BOSS_REGIONS = 8


def default_boss_regions(holes: int) -> BossRegions:
    """The boss regions of a board of this many holes: the 3-4-3 ones for ten holes, else none (every boss
    then goes to one boss slot)."""
    return DEFAULT_BOSS_REGIONS if holes == len(DEFAULT_HOLE_POINTS) else ()


def boss_regions_problem(regions: Any, holes: int) -> str | None:
    """Why these boss regions do not fit a board of this many holes; None when they do."""
    if not isinstance(regions, (list, tuple)) or len(regions) > MAX_BOSS_REGIONS:
        return f"大怪位置最多 {MAX_BOSS_REGIONS} 个"
    for region in regions:
        if not isinstance(region, (list, tuple)) or not region:
            return "每个大怪位置要列出它占的洞"
        if not all(isinstance(hole, int) and not isinstance(hole, bool) and 0 <= hole < holes for hole in region):
            return f"大怪位置里的洞号要在 0–{holes - 1} 之间"
        if len(set(region)) != len(region):
            return "一个大怪位置里的洞号重复了"
    return None


@dataclass(frozen=True, slots=True)
class Holes:
    frame_width: int  # the frame they were calibrated on; another shape of screen needs a new calibration
    frame_height: int
    radius: float  # in frame heights: a mole belongs to the nearest hole within this distance
    points: tuple[Hole, ...]
    boss_regions: BossRegions = ()  # the holes each place a boss can stand in covers

    def aspect_matches(self, width: int, height: int, tolerance: float = 0.03) -> bool:
        if width <= 0 or height <= 0:
            return False
        ours = self.frame_width / self.frame_height
        return abs(width / height - ours) <= tolerance * ours

    def to_json(self) -> dict[str, Any]:
        return {
            "frame_width": self.frame_width, "frame_height": self.frame_height, "radius": self.radius,
            "points": [{"x": p.x, "y": p.y} for p in self.points],
            "boss_regions": [list(region) for region in self.boss_regions],
        }


def holes_from_json(data: Any) -> Holes | None:
    try:
        points = tuple(Hole(float(p["x"]), float(p["y"])) for p in data["points"])
        holes = Holes(int(data["frame_width"]), int(data["frame_height"]), float(data["radius"]), points)
    except (KeyError, TypeError, ValueError):
        return None
    if holes.frame_width <= 0 or holes.frame_height <= 0 or not 0 < holes.radius <= 1:
        return None
    if not all(0 <= p.x <= 1 and 0 <= p.y <= 1 for p in points):
        return None
    regions = data.get("boss_regions") if isinstance(data, dict) else None
    if regions is None:  # written before there were boss regions
        return replace(holes, boss_regions=default_boss_regions(len(points)))
    problem = boss_regions_problem(regions, len(points))
    if problem is not None:
        logger.warning("ignoring the boss regions of the holes: %s", problem)
        return replace(holes, boss_regions=default_boss_regions(len(points)))
    return replace(holes, boss_regions=tuple(tuple(region) for region in regions))


# The game as recorded in the training videos (2340 × 1080 phone, 3-4-3 holes); calibrate for other screens
DEFAULT_HOLE_POINTS = (
    Hole(0.3203, 0.3699), Hole(0.5023, 0.3666), Hole(0.6859, 0.3666),
    Hole(0.2445, 0.5574), Hole(0.4141, 0.5557), Hole(0.5914, 0.5557), Hole(0.7617, 0.5557),
    Hole(0.2891, 0.7466), Hole(0.5023, 0.7416), Hole(0.7133, 0.7449),
)
DEFAULT_HOLES = Holes(frame_width=1280, frame_height=592, radius=0.09, points=DEFAULT_HOLE_POINTS,
                      boss_regions=DEFAULT_BOSS_REGIONS)


class ConfigFiles:
    """config.json, holes.json and flows.json in the data directory; written whole, then renamed (never
    half-written). hud.json, when somebody put one there, says where the game's controls are on a screen of
    another shape (see app.services.whack.hud); it is only read."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _read(self, name: str) -> Any:
        path = self.directory / name
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            logger.warning("cannot read %s: %s", path, exc)
            return None

    def _write(self, name: str, data: Any) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / name
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    def load_config(self) -> WhackConfig:
        return config_from_json(self._read("config.json"))

    def save_config(self, config: WhackConfig) -> None:
        self._write("config.json", config.to_json())

    def load_holes(self) -> Holes:
        data = self._read("holes.json")
        return DEFAULT_HOLES if data is None else (holes_from_json(data) or DEFAULT_HOLES)

    def save_holes(self, holes: Holes) -> None:
        self._write("holes.json", holes.to_json())

    def load_hud(self) -> Hud:
        data = self._read("hud.json")
        return DEFAULT_HUD if data is None else (hud_from_json(data) or DEFAULT_HUD)

    def load_flows(self) -> list[Flow]:
        return flows_from_json(self._read("flows.json"))

    def save_flows(self, flows: Sequence[Flow]) -> None:
        self._write("flows.json", flows_to_json(flows))
