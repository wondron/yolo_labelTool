"""What can be tuned on the page, and where the holes are. Both are JSON files in the data directory.

Durations are milliseconds here and on the wire; the tracker works in seconds of time.perf_counter().
"""

from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Literal

from app.core.enums import ClassRole

logger = logging.getLogger("whack")

KeyframeMode = Literal["all", "uncertain", "none"]

# What each class does, by name: names survive retraining, ids may not. Unlisted classes are moles.
DEFAULT_ROLES: dict[str, ClassRole] = {
    "赚钱": ClassRole.KILL_SELF,
    "被抢": ClassRole.KILL_OTHER,
    "龙": ClassRole.SKIP,  # the full-screen dragon: never labelled, cannot be hit
    "白熊": ClassRole.BOSS,
    "龙龟": ClassRole.BOSS,
    "狮子": ClassRole.BOSS,
    "牛魔王": ClassRole.BOSS,
    "火焰鸟": ClassRole.BOSS,
    "腾蛇": ClassRole.BOSS,
}

# (lowest, highest) of every number; the API and the JSON file are checked against the same table
LIMITS: dict[str, tuple[float, float]] = {
    "confidence": (0.01, 0.99),
    "effect_confidence": (0.01, 0.99),
    "tap_interval_ms": (30, 5000),
    "hole_interval_ms": (50, 10000),
    "press_ms": (10, 500),
    "max_clicks_per_mole": (1, 1000),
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
    "min_vote_share": (0.0, 1.0),
    "max_frame_gap_ms": (50, 10000),
    "stale_frame_ms": (30, 5000),
    "scene_change_holes": (2, 50),
    "scene_change_ms": (0, 5000),
    "preview_fps": (1, 30),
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
    max_clicks_per_mole: int = 80  # safety: something that never dies is not a mole
    # Debounce: a mole counts once seen in this many consecutive frames spanning this long; gone likewise
    appear_frames: int = 2
    appear_ms: int = 120
    vanish_frames: int = 3
    vanish_ms: int = 250
    # Another animal in the same hole without a gap: that long, and the old one was steady before
    switch_frames: int = 6
    switch_ms: int = 800
    cooldown_ms: int = 300  # after an outcome, the hole ignores what it shows for this long
    # Kill evidence: an effect inside the mole's last box (widened by effect_margin of its size), first
    # seen between effect_lead_ms before the mole was last seen and effect_wait_ms after it vanished
    effect_wait_ms: int = 1500
    effect_lead_ms: int = 600
    effect_margin: float = 0.25
    min_vote_share: float = 0.5  # the voted type must have at least this share of the frames
    max_frame_gap_ms: int = 500  # frames further apart than this: what happened in between is unknown
    stale_frame_ms: int = 300  # no taps on a frame older than this
    # This many holes emptying within scene_change_ms of each other is a scene change, not escapes
    scene_change_holes: int = 4
    scene_change_ms: int = 400
    keyframes: KeyframeMode = "all"
    preview_fps: int = 12
    class_roles: dict[str, ClassRole] = field(default_factory=lambda: dict(DEFAULT_ROLES))

    def role(self, name: str | None) -> ClassRole:
        return self.class_roles.get(name or "", ClassRole.MOLE)

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["class_roles"] = {name: role.value for name, role in self.class_roles.items()}
        return data


def _number_ok(name: str, value: Any) -> bool:
    low, high = LIMITS[name]
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and low <= value <= high)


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
                changes["class_roles"] = roles
        elif item.name == "keyframes":
            if value in ("all", "uncertain", "none"):
                changes["keyframes"] = value
        elif item.name in LIMITS and _number_ok(item.name, value):
            changes[item.name] = float(value) if isinstance(base.__getattribute__(item.name), float) else int(value)
        else:
            logger.warning("ignoring %s=%r in the whack config", item.name, value)
    return replace(base, **changes)


@dataclass(frozen=True, slots=True)
class Hole:
    """Where the bottom middle of a mole standing in this hole is, as fractions of the frame."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class Holes:
    frame_width: int  # the frame they were calibrated on; another shape of screen needs a new calibration
    frame_height: int
    radius: float  # in frame heights: a mole belongs to the nearest hole within this distance
    points: tuple[Hole, ...]

    def aspect_matches(self, width: int, height: int, tolerance: float = 0.03) -> bool:
        if width <= 0 or height <= 0:
            return False
        ours = self.frame_width / self.frame_height
        return abs(width / height - ours) <= tolerance * ours

    def to_json(self) -> dict[str, Any]:
        return {
            "frame_width": self.frame_width, "frame_height": self.frame_height, "radius": self.radius,
            "points": [{"x": p.x, "y": p.y} for p in self.points],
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
    return holes


# The game as recorded in the training videos (2340 × 1080 phone, 3-4-3 holes); calibrate for other screens
DEFAULT_HOLES = Holes(
    frame_width=1280, frame_height=592, radius=0.09,
    points=(
        Hole(0.3203, 0.3699), Hole(0.5023, 0.3666), Hole(0.6859, 0.3666),
        Hole(0.2445, 0.5574), Hole(0.4141, 0.5557), Hole(0.5914, 0.5557), Hole(0.7617, 0.5557),
        Hole(0.2891, 0.7466), Hole(0.5023, 0.7416), Hole(0.7133, 0.7449),
    ),
)


class ConfigFiles:
    """config.json and holes.json in the data directory; written whole, then renamed (never half-written)."""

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
