"""A whack-a-mole game in memory, for the engine and the API: it streams frames and reacts to taps.

FakeGame is a Controller: moles come up in holes as scripted, a tap inside a mole takes one of its hits,
a mole without hits left goes down and its kill effect (小怪打掉) shows where it was a moment later; a
boss knocked down shows its 「X打掉」 where it stood, then its reward (「X奖励」) big in the middle; an
animal that is not knocked out goes back after its lifetime (LIFETIME unless the script says otherwise).
A tap on the door (when there is one) leaves the room: everything in it is gone, the screen shows nothing
while the next room loads, then the next room's script plays from then on (switching rooms, for flows).
GameDetector plays the model: it answers, for a frame, what the game showed in it (the frame number is
written into its first pixels).
"""

from __future__ import annotations

import dataclasses
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from app.clients.controller import Controller, ControllerError, Frame, FrameSlot, TapTiming
from app.clients.detector import Detection
from app.services.whack.config import DEFAULT_HOLES, Holes

# As in the real model
NAMES = {0: "老鼠", 1: "鼹鼠", 2: "小狗", 8: "白熊", 10: "狮子", 14: "龙", 15: "小怪打掉", 16: "小怪被抢",
         17: "狮子打掉", 18: "狮子奖励", 19: "白熊被抢", 20: "白熊奖励", 29: "白熊打掉", 30: "钥匙奖励"}
MOUSE, MOLE, DOG, BEAR, LION, DRAGON = 0, 1, 2, 8, 10, 14
KNOCKED, STOLEN = 15, 16  # a small mole's kill effects: ours, somebody else's
LION_HIT, LION_REWARD, BEAR_STOLEN, BEAR_REWARD, BEAR_HIT = 17, 18, 19, 20, 29
KEY = 30  # a bonus that comes at random
BOSS_EFFECTS = {LION: (LION_HIT, LION_REWARD), BEAR: (BEAR_HIT, BEAR_REWARD)}
FRAME = (1280, 592)

# A boss standing in each place of DEFAULT_HOLES (left: holes 1·4·5, middle: 2·5·6, right: 3·6·7), by slot
BOSS_BOXES = {
    -2: (0.22, 0.22, 0.44, 0.58),
    -3: (0.39, 0.22, 0.61, 0.58),
    -4: (0.57, 0.22, 0.79, 0.58),
}
REWARD_BOX = (0.25, 0.30, 0.75, 0.95)  # big, in the middle, wherever the boss stood
LIFETIME = 4.0  # how long an animal stays up when nobody knocks it out


def mole_box(holes: Holes, hole: int, *, width: float = 0.1, height: float = 0.28) -> tuple[float, float, float, float]:
    """A mole standing in a hole: the bottom middle of its box on the hole."""
    point = holes.points[hole]
    return (point.x - width / 2, point.y - height, point.x + width / 2, point.y)


def effect_box(box: tuple[float, float, float, float], *, width: float = 0.04, height: float = 0.05) -> tuple[float, float, float, float]:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)


def detection(class_id: int, box: tuple[float, float, float, float], confidence: float = 0.9) -> Detection:
    return Detection(class_id, confidence, *box)


@dataclass(frozen=True, slots=True)
class Spawn:
    at: float  # seconds after the game started
    hole: int  # a boss: its place (-2 left, -3 middle, -4 right; -1 middle too)
    class_id: int
    hits: int
    lifetime: float = LIFETIME


@dataclass(slots=True)
class _Animal:
    spawn: Spawn
    box: tuple[float, float, float, float]
    born: float
    hits: int
    taps: int = 0


@dataclass(slots=True)
class _Effect:
    class_id: int
    box: tuple[float, float, float, float]
    start: float
    end: float


@dataclass(slots=True)
class Kill:
    class_id: int
    taps: int


@dataclass(slots=True)
class FakeGame(Controller):
    script: list[Spawn]
    holes: Holes = DEFAULT_HOLES
    size: tuple[int, int] = (320, 148)  # the shape of DEFAULT_HOLES' frames, smaller
    fps: float = 30.0
    effect_delay: float = 0.3
    effect_length: float = 0.5
    hit_length: float = 0.5  # a boss's 「X打掉」 where it stood
    reward_delay: float = 0.3  # then nothing for this long
    reward_length: float = 0.8
    door: tuple[float, float, float, float] | None = None  # a tap in here goes to the next room
    next_room: list[Spawn] = field(default_factory=list)  # its script, from when it has loaded
    loading: float = 0.2
    rooms: int = 0  # rooms left
    taps: list[tuple[float, float]] = field(default_factory=list)
    tapped_at: list[float] = field(default_factory=list)  # game time of each tap
    swipes: list[tuple[float, float, float, float]] = field(default_factory=list)
    backs: int = 0
    kills: list[Kill] = field(default_factory=list)
    escapes: list[Kill] = field(default_factory=list)
    shown: dict[int, list[Detection]] = field(default_factory=dict)
    _slot: FrameSlot = field(default_factory=FrameSlot)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None
    _animals: list[_Animal] = field(default_factory=list)
    _effects: list[_Effect] = field(default_factory=list)
    _next: int = 0
    _t0: float = 0.0
    _alive: bool = False

    def open(self) -> None:
        self._t0 = time.perf_counter()
        self._alive = True
        self._thread = threading.Thread(target=self._run, name="fake-game", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._alive = False
        self._slot.close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    @property
    def alive(self) -> bool:
        return self._alive

    def info(self) -> dict:
        width, height = self.size
        return {"serial": "fake", "name": "fake game", "width": width, "height": height}

    def grab(self, after_seq: int = 0, timeout: float = 0.0) -> Frame | None:
        return self._slot.wait(after_seq, timeout)

    @property
    def over(self) -> bool:
        with self._lock:
            return self._next >= len(self.script) and not self._animals and not self._effects

    def _box(self, spawn: Spawn) -> tuple[float, float, float, float]:
        if spawn.hole < 0:
            return BOSS_BOXES.get(spawn.hole, BOSS_BOXES[-3])
        return mole_box(self.holes, spawn.hole)

    def _run(self) -> None:
        period, number = 1.0 / self.fps, 0
        width, height = self.size
        while not self._stop.is_set():
            now = time.perf_counter() - self._t0
            with self._lock:
                while self._next < len(self.script) and self.script[self._next].at <= now:
                    spawn = self.script[self._next]
                    self._animals.append(_Animal(spawn, self._box(spawn), now, spawn.hits))
                    self._next += 1
                for animal in [a for a in self._animals if now - a.born >= a.spawn.lifetime]:
                    self._animals.remove(animal)
                    self.escapes.append(Kill(animal.spawn.class_id, animal.taps))
                self._effects = [e for e in self._effects if e.end > now]
                shown = [detection(a.spawn.class_id, a.box) for a in self._animals]
                shown += [detection(e.class_id, e.box, 0.8) for e in self._effects if e.start <= now]
                number += 1
                self.shown[number] = shown
                self.shown.pop(number - 300, None)
            image = np.zeros((height, width, 3), np.uint8)
            image[0, 0] = (number & 0xFF, (number >> 8) & 0xFF, (number >> 16) & 0xFF)
            self._slot.publish(image, lambda raw: raw)
            self._stop.wait(period)

    def tap(self, x: float, y: float, *, width: int, height: int, press_s: float,
            abort: threading.Event | None = None) -> TapTiming:
        if not self._alive:
            raise ControllerError("设备已断开")
        t_down = time.perf_counter()
        fx, fy = x / width, y / height
        now = t_down - self._t0
        with self._lock:
            self.taps.append((fx, fy))
            self.tapped_at.append(now)
            door = self.door
            if door is not None and door[0] <= fx <= door[2] and door[1] <= fy <= door[3]:
                self._leave(now)
            for animal in self._animals:
                x1, y1, x2, y2 = animal.box
                if x1 <= fx <= x2 and y1 <= fy <= y2:
                    animal.taps += 1
                    animal.hits -= 1
                    if animal.hits <= 0:
                        self._animals.remove(animal)
                        self.kills.append(Kill(animal.spawn.class_id, animal.taps))
                        boss = BOSS_EFFECTS.get(animal.spawn.class_id)
                        if boss is None:
                            self._effects.append(_Effect(KNOCKED, effect_box(animal.box), now + self.effect_delay,
                                                         now + self.effect_delay + self.effect_length))
                        else:
                            hit, reward = boss
                            at = now + self.hit_length + self.reward_delay
                            self._effects.append(_Effect(hit, animal.box, now, now + self.hit_length))
                            self._effects.append(_Effect(reward, REWARD_BOX, at, at + self.reward_length))
                    break
        if press_s > 0:
            (abort or self._stop).wait(press_s)
        return TapTiming(t_down, time.perf_counter())

    def _leave(self, now: float) -> None:
        """Through the door: the animals and effects of this room are never seen again."""
        self._animals.clear()
        self._effects.clear()
        self.script = [dataclasses.replace(spawn, at=now + self.loading + spawn.at)
                       for spawn in sorted(self.next_room, key=lambda spawn: spawn.at)]
        self._next, self.next_room = 0, []
        self.rooms += 1

    def swipe(self, x1: float, y1: float, x2: float, y2: float, *, width: int, height: int, duration_s: float,
              abort: threading.Event | None = None) -> TapTiming:
        if not self._alive:
            raise ControllerError("设备已断开")
        t_down = time.perf_counter()
        with self._lock:
            self.swipes.append((x1 / width, y1 / height, x2 / width, y2 / height))
        if duration_s > 0:
            (abort or self._stop).wait(duration_s)
        return TapTiming(t_down, time.perf_counter())

    def back(self) -> None:
        if not self._alive:
            raise ControllerError("设备已断开")
        with self._lock:
            self.backs += 1


class GameDetector:
    """The model, played by the game: what the frame showed. twice: classes it also reads as another class on
    the same box, and surer of that (a standing boss as its 「X打掉」, say)."""

    device = "CPU"

    def __init__(self, game: FakeGame, names: dict[int, str] | None = None, twice: dict[int, int] | None = None) -> None:
        self.names = dict(names or NAMES)
        self._game = game
        self._twice = dict(twice or {})

    def detect(self, image: np.ndarray, confidence: float, classes) -> list[Detection]:
        b, g, r = (int(v) for v in image[0, 0])
        number = b | (g << 8) | (r << 16)
        with self._game._lock:
            shown = list(self._game.shown.get(number, []))
        misread = [dataclasses.replace(d, class_id=self._twice[d.class_id], confidence=0.95)
                   for d in shown if d.class_id in self._twice]
        return [d for d in shown + misread if d.confidence >= confidence and d.class_id in classes]


# Fast enough for tests, strict enough to mean the same
FAST_CONFIG = {
    "appear_frames": 2, "appear_ms": 40, "vanish_frames": 2, "vanish_ms": 70, "tap_interval_ms": 40,
    "hole_interval_ms": 150, "press_ms": 10, "cooldown_ms": 100, "effect_wait_ms": 900, "effect_lead_ms": 300,
    "scene_change_ms": 60, "stale_frame_ms": 1000, "max_frame_gap_ms": 1500, "preview_fps": 15,
    "class_life_ms": {NAMES[class_id]: int(LIFETIME * 1000) for class_id in (MOUSE, MOLE, DOG, BEAR, LION)},
}
