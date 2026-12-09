"""whack.db: the sessions, every mole with its outcome (mole_events) and every tap on it (clicks).

Killed by us (打掉) and stolen (被抢) are both outcome killed, told apart by effect_role (kill_self /
kill_other); escaped is a time-out (超时). The reads below speak of the four results.

One writer thread owns the writing connection: the loop hands records over through a queue and never
waits for the disk. The keyframes (JPEG, next to the database) are written by the same thread. Readers
(the stats endpoints) open connections of their own; WAL lets them read while it writes.

Every t_* is time.perf_counter() seconds of the backend process that recorded it: comparable within a
session (sessions.t_start is on the same clock), not across restarts. started_at says when, for people.
Ids are handed out here, before the rows are written, so a keyframe can carry its mole's id.

A small mole (小怪) is recorded in a hole (slot 0, 1 …), a boss (大怪) in a boss place (slot -1, -2 …): the
kind of a record is what the tracker made of it then, whatever the roles of the classes are now.

Records can be taken out again (数据管理, cleanup.py). A span of time taken out of a session that stays is
written down in purges, and the reads here leave it out of the time spent tapping, so rates per minute stay
right. Ids are never handed out twice (meta keeps the highest ones): what was taken out can come back under
the ids it had, and its keyframes never meet those of later records.
"""

from __future__ import annotations

import json
import logging
import math
import queue
import re
import sqlite3
import statistics
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.core import errors
from app.core.enums import MoleOutcome
from app.services.whack.tracker import Box, Click, Settled

logger = logging.getLogger("whack.store")

DB_NAME = "whack.db"
KEYFRAME_DIR = "keyframes"
KEYFRAME_NAME = re.compile(r"^\d{1,12}_(appear|last|effect)\.jpg$")
# What the page calls a result → (outcome, effect_role) in mole_events
RESULTS: dict[str, tuple[str, str | None]] = {
    "killed": (MoleOutcome.KILLED.value, "kill_self"),
    "stolen": (MoleOutcome.KILLED.value, "kill_other"),
    "escaped": (MoleOutcome.ESCAPED.value, None),
    "uncertain": (MoleOutcome.UNCERTAIN.value, None),
}
_BATCH = 200

KIND_SMALL = "small"  # 小怪: one hole
KIND_BOSS = "boss"  # 大怪: a boss place
TREND_AXES = ("timeline", "hour")
# The timeline cuts every session into pieces of one width, from the session's start. Left to itself it
# takes the smallest of these that keeps the whole range to AUTO_PIECES pieces; past that, one per session.
NICE_PIECES_S = (60, 120, 300, 600, 900, 1800, 3600, 7200, 14400)
AUTO_PIECES = 30
MAX_PIECES = 1000
# A session's last piece shorter than this share of the width joins the piece before it: a few seconds
# would make a per-minute rate out of one or two moles
TAIL_SHARE = 1 / 3

TABLES = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,            -- local time, ISO 8601
    ended_at TEXT,
    t_start REAL NOT NULL,               -- perf_counter at the start: the clock of every t_* of the session
    t_end REAL,
    device TEXT,
    model TEXT,
    frame_width INTEGER,
    frame_height INTEGER,
    config TEXT NOT NULL,                -- JSON: the tunables in force when it started
    holes TEXT NOT NULL                  -- JSON: the hole positions in force when it started
);
CREATE TABLE IF NOT EXISTS mole_events (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    slot INTEGER NOT NULL,               -- hole number from 0; boss places -2, -3 …; -1: a boss, no places
    class_id INTEGER,
    class_name TEXT,                     -- the type: the class seen in most of its frames
    vote_share REAL NOT NULL CHECK (vote_share BETWEEN 0 AND 1),
    votes TEXT NOT NULL,                 -- JSON: class name -> frames
    frames INTEGER NOT NULL CHECK (frames >= 0),
    outcome TEXT NOT NULL CHECK (outcome IN ('killed', 'escaped', 'uncertain')),
    reason TEXT,                         -- why uncertain
    effect_class TEXT,                   -- the evidence: 小怪打掉 / 小怪被抢, X奖励 / 白熊被抢, X打掉
    effect_role TEXT CHECK (effect_role IN ('kill_self', 'kill_other')),  -- by us / stolen
    clicks INTEGER NOT NULL CHECK (clicks >= 0),
    t_appear REAL NOT NULL,
    t_confirm REAL NOT NULL,
    t_first_click REAL,
    t_last_click REAL,
    t_last_seen REAL NOT NULL,
    t_vanish REAL,
    t_effect REAL,
    t_decided REAL NOT NULL,
    x1 REAL, y1 REAL, x2 REAL, y2 REAL,  -- its last box, fractions of the frame
    keyframe_appear TEXT,                -- paths relative to the data directory
    keyframe_last TEXT,
    keyframe_effect TEXT,
    created_at TEXT NOT NULL,
    CHECK ((outcome = 'uncertain') = (reason IS NOT NULL)),
    CHECK (outcome != 'killed' OR effect_role IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS mole_events_by_session ON mole_events (session_id, outcome, class_name);
CREATE INDEX IF NOT EXISTS mole_events_by_outcome ON mole_events (outcome, class_name, clicks);
CREATE TABLE IF NOT EXISTS clicks (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    mole_id INTEGER NOT NULL REFERENCES mole_events(id) ON DELETE CASCADE,
    n INTEGER NOT NULL CHECK (n >= 1),   -- 1, 2, 3 …: the how-manieth tap on this mole
    slot INTEGER NOT NULL,
    x REAL NOT NULL,                     -- pixels of the frame aimed at
    y REAL NOT NULL,
    frame_width INTEGER NOT NULL,
    frame_height INTEGER NOT NULL,
    frame_seq INTEGER NOT NULL,
    t_frame REAL NOT NULL,               -- when that frame arrived
    t_sent REAL NOT NULL,
    t_down REAL,
    t_up REAL,
    ok INTEGER NOT NULL CHECK (ok IN (0, 1)),
    error TEXT,
    stake INTEGER,                       -- 倍率: what the tap cost, as the game showed it; NULL: not read
    balance INTEGER,                     -- 余额: our coins as last read before the tap; NULL: not read
    UNIQUE (mole_id, n)
);
CREATE INDEX IF NOT EXISTS clicks_by_session ON clicks (session_id);
CREATE TABLE IF NOT EXISTS purges (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t_from REAL NOT NULL,                -- the session's clock: the moles first seen in [t_from, t_to) were
    t_to REAL NOT NULL,                  -- taken out, and that stretch no longer counts as time spent tapping
    trash TEXT,                          -- the trash entry that holds them; NULL once that is gone for good
    created_at TEXT NOT NULL,
    CHECK (t_to > t_from)
);
CREATE INDEX IF NOT EXISTS purges_by_session ON purges (session_id);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,                -- last_session, last_mole: the highest ids ever handed out
    value INTEGER NOT NULL
);
"""
SCHEMA = "PRAGMA journal_mode = WAL;" + TABLES
# Columns that came after the first databases were written: a table that lacks one gains it
ADDED_COLUMNS = (("clicks", "stake", "INTEGER"), ("clicks", "balance", "INTEGER"))
# meta key → the table whose ids it remembers
ID_KEYS = (("last_session", "sessions"), ("last_mole", "mole_events"))


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def add_columns(connection: sqlite3.Connection) -> None:
    """A database written by an older version gains the columns that came since (ADDED_COLUMNS); the rows
    there are have nothing in them."""
    for table, column, kind in ADDED_COLUMNS:
        have = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        if have and column not in have:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


@dataclass(frozen=True, slots=True)
class SessionInfo:
    device: str | None
    model: str | None
    frame_width: int | None
    frame_height: int | None
    config: dict[str, Any]
    holes: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _Session:
    session_id: int
    info: SessionInfo
    t_start: float
    started_at: str


@dataclass(frozen=True, slots=True)
class _End:
    session_id: int
    t_end: float
    ended_at: str


@dataclass(frozen=True, slots=True)
class _Mole:
    mole_id: int
    settled: Settled
    keyframes: bool
    created_at: str


_STOP = object()


def _draw(image: np.ndarray, box: Box | None, color: tuple[int, int, int], clicks: Iterable[Click] = ()) -> np.ndarray:
    out = image.copy()
    height, width = out.shape[:2]
    if box is not None:
        x1, y1, x2, y2 = box
        cv2.rectangle(out, (int(x1 * width), int(y1 * height)), (int(x2 * width), int(y2 * height)), color, 2)
    for click in clicks:
        x, y = int(click.x * width / max(click.width, 1)), int(click.y * height / max(click.height, 1))
        cv2.drawMarker(out, (x, y), (255, 255, 255), cv2.MARKER_TILTED_CROSS, 14, 2)
    return out


# -- what to expect -----------------------------------------------------------------------------

# The latest killed ones of a type say how many taps the next one takes. On the recorded games their median
# was off by as little as the median of all of them (30 to 50 of them a little less, 10 more), and half of
# the next ones fell between their quartiles, nine in ten under their ninth decile
FORECAST_WINDOW = 30
FORECAST_MIN = 5  # fewer samples than this say nothing
# Whether the window differs from what came before it: from this many samples before it at most, with at
# least TREND_MIN in each, and only when chance alone would give a shift this clear less often than TREND_P
# (one in a hundred: a dozen types are looked at together, and one in twenty would cry wolf every other time)
TREND_BEFORE = 90
TREND_MIN = 10
TREND_P = 0.01


def rank_shift(after: Sequence[float], before: Sequence[float]) -> tuple[float, float] | None:
    """Whether `after` runs higher or lower than `before`, by ranks (the Mann–Whitney U test, ties corrected,
    normal approximation): how far, -1 … 1 (the share of pairs in which the one of `after` is the greater,
    less the share in which it is the smaller), and the two-sided p-value. None when either is empty."""
    n1, n2 = len(after), len(before)
    if n1 == 0 or n2 == 0:
        return None
    pooled = sorted([(value, 0) for value in after] + [(value, 1) for value in before])
    total = n1 + n2
    rank_sum = ties = 0.0
    start = 0
    while start < total:
        end = start
        while end < total and pooled[end][0] == pooled[start][0]:
            end += 1
        # Equal values share the mean of the ranks start + 1 … end
        rank_sum += (start + 1 + end) / 2 * sum(1 for index in range(start, end) if pooled[index][1] == 0)
        ties += (end - start) ** 3 - (end - start)
        start = end
    u = rank_sum - n1 * (n1 + 1) / 2
    variance = n1 * n2 / 12 * (total + 1 - ties / (total * (total - 1)))
    if variance <= 0:  # every value the same
        return 0.0, 1.0
    z = max(0.0, abs(u - n1 * n2 / 2) - 0.5) / math.sqrt(variance)
    return 2 * u / (n1 * n2) - 1, math.erfc(z / math.sqrt(2))


def forecast(samples: Sequence[int]) -> dict[str, Any] | None:
    """How many taps the next one of a type will take, from the taps its killed ones took (oldest first): the
    median of the latest FORECAST_WINDOW of them (expected), their middle half (low … high) and what nine in
    ten of them stayed under (p90). trend: whether they took more (up) or fewer (down) than those before
    them, or neither (flat); None when there are too few to tell. None: too few samples for a forecast."""
    if len(samples) < FORECAST_MIN:
        return None
    recent = list(samples[-FORECAST_WINDOW:])
    before = list(samples[-FORECAST_WINDOW - TREND_BEFORE:-FORECAST_WINDOW])
    low, expected, high = statistics.quantiles(recent, n=4, method="inclusive")
    out: dict[str, Any] = {
        "expected": expected, "low": round(low, 2), "high": round(high, 2),
        "p90": round(statistics.quantiles(recent, n=10, method="inclusive")[8], 2),
        "recent": len(recent), "recent_mean": round(statistics.fmean(recent), 2),
        "before": len(before), "before_mean": None, "trend": None, "p_value": None,
    }
    shift = rank_shift(recent, before) if min(len(recent), len(before)) >= TREND_MIN else None
    if shift is not None:
        out["before_mean"] = round(statistics.fmean(before), 2)
        out["p_value"] = round(shift[1], 4)
        out["trend"] = "flat" if shift[1] >= TREND_P or shift[0] == 0 else ("up" if shift[0] > 0 else "down")
    return out


# -- over time --------------------------------------------------------------------------------


def _result(outcome: str, effect_role: str | None) -> str:
    """killed (打掉, by us), stolen (被抢), escaped (超时) or uncertain."""
    if outcome == MoleOutcome.KILLED.value:
        return "stolen" if effect_role == "kill_other" else "killed"
    return outcome


def pieces(duration: float, width: float) -> int:
    """Into how many pieces of `width` seconds the timeline cuts a session of `duration` seconds (width 0:
    the whole session is one); a short last piece joins the one before it."""
    if width <= 0:
        return 1
    count = max(1, math.ceil(duration / width))
    if count > 1 and duration - (count - 1) * width < width * TAIL_SHARE:
        count -= 1
    return count


def auto_width(durations: Iterable[float]) -> int:
    """The width the timeline takes when none is asked for: the smallest of NICE_PIECES_S that keeps it to
    AUTO_PIECES pieces, else 0 (one piece per session)."""
    durations = list(durations)
    for width in NICE_PIECES_S:
        if sum(pieces(duration, width) for duration in durations) <= AUTO_PIECES:
            return width
    return 0


def hours_covered(start: datetime, duration: float) -> dict[int, float]:
    """Seconds of [start, start + duration) in each hour of the day (local time of start)."""
    covered: dict[int, float] = {}
    at, end = start, start + timedelta(seconds=max(duration, 0.0))
    while at < end:
        stop = min(at.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1), end)
        covered[at.hour] = covered.get(at.hour, 0.0) + (stop - at).total_seconds()
        at = stop
    return covered


def kept(duration: float, cuts: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """What is left of a session of `duration` seconds once the stretches taken out of it are gone: the
    stretches that still count, in order. All in seconds from the session's start."""
    left: list[tuple[float, float]] = []
    at = 0.0
    for low, high in sorted((max(0.0, low), min(duration, high)) for low, high in cuts):
        if high <= low:
            continue
        if low > at:
            left.append((at, low))
        at = max(at, high)
    if at < duration:
        left.append((at, duration))
    return left


def overlap(spans: Iterable[tuple[float, float]], low: float, high: float) -> float:
    """Seconds of [low, high) that lie in the spans."""
    return sum(max(0.0, min(high, end) - max(low, start)) for start, end in spans)


def duration_of(row: sqlite3.Row) -> float:
    """How long a session went on: till it ended, or (never ended: the backend stopped) its last outcome.
    The row has t_start, t_end and last (its latest t_decided)."""
    return max([0.0, *(end - row["t_start"] for end in (row["t_end"], row["last"]) if end is not None)])


def cuts_of(connection: sqlite3.Connection, session_id: int | None = None) -> dict[int, list[tuple[float, float]]]:
    """The stretches taken out of each session (purges), in seconds from its start."""
    where, params = ("WHERE p.session_id = ?", [session_id]) if session_id is not None else ("", [])
    cuts: dict[int, list[tuple[float, float]]] = {}
    for sid, low, high in connection.execute(
            "SELECT p.session_id, p.t_from - s.t_start, p.t_to - s.t_start FROM purges p"
            f" JOIN sessions s ON s.id = p.session_id {where}", params):
        cuts.setdefault(sid, []).append((low, high))
    return cuts


def last_id(connection: sqlite3.Connection, table: str, key: str) -> int:
    """The highest id ever handed out in `table`, also when the row that had it was taken out since."""
    highest = connection.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0]
    noted = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return max(highest, noted[0] if noted else 0)


def keep_ids(connection: sqlite3.Connection) -> None:
    """Writes down the highest ids there are, before rows leave the tables: see last_id."""
    for key, table in ID_KEYS:
        connection.execute(
            f"INSERT INTO meta (key, value) VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM {table}))"
            " ON CONFLICT (key) DO UPDATE SET value = MAX(value, excluded.value)", (key,))


def local_time(text: str) -> datetime | None:
    """A started_at as a moment with its zone (one without a zone is taken as local time)."""
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


@dataclass(slots=True)
class _Cell:
    """The moles of one series in one piece of time."""

    moles: int = 0
    killed: int = 0
    stolen: int = 0
    escaped: int = 0
    uncertain: int = 0
    taps: int = 0  # on all of them, whatever their outcome
    kills: list[int] = field(default_factory=list)  # taps of each one counted for 打掉要几下

    def add(self, result: str, clicks: int, counted: bool) -> None:
        self.moles += 1
        setattr(self, result, getattr(self, result) + 1)
        self.taps += clicks
        if counted:
            self.kills.append(clicks)

    def to_json(self) -> dict[str, Any]:
        kills = self.kills
        if len(kills) >= 2:
            low, _, high = statistics.quantiles(kills, n=4, method="inclusive")
            median, mean = statistics.median(kills), statistics.fmean(kills)
        elif kills:
            low = high = median = mean = float(kills[0])
        else:
            low = high = median = mean = None
        return {
            "moles": self.moles, "killed": self.killed, "stolen": self.stolen, "escaped": self.escaped,
            "uncertain": self.uncertain, "taps": self.taps, "samples": len(kills),
            "median": median, "p25": None if low is None else round(low, 2),
            "p75": None if high is None else round(high, 2), "mean": None if mean is None else round(mean, 2),
        }


class WhackStore:
    def __init__(self, directory: Path, *, jpeg_quality: int = 80) -> None:
        self.directory = directory
        self.path = directory / DB_NAME
        self._jpeg_quality = jpeg_quality
        self._queue: queue.Queue[Any] = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._next_session = 0
        self._next_mole = 0
        self.error: str | None = None  # the last write that failed, for the page
        self.written = 0
        self._schema_lock = threading.Lock()
        self._schema_ready = False
        # Sessions taken out whole (数据管理): a late outcome of one has no session to go to, and is dropped
        self._gone: frozenset[int] = frozenset()
        # The highest session and mole ids kept outside the database (the trash): new ones go past them too
        self.id_floor: Callable[[], tuple[int, int]] | None = None

    # -- writing ------------------------------------------------------------------------------

    def ensure_schema(self, *, create: bool = False) -> bool:
        """The database has every table: a new one is made (create), one written by an older version gains
        the tables it lacks. False: there is no database, and none was to be made. Once per process."""
        with self._schema_lock:
            if not self.path.is_file():
                self._schema_ready = False
                if not create:
                    return False
            if self._schema_ready:
                return True
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                connection = sqlite3.connect(self.path, timeout=10.0)
                try:
                    connection.executescript(SCHEMA)
                    add_columns(connection)
                    connection.commit()
                finally:
                    connection.close()
            except OSError as exc:
                raise errors.storage_error(exc) from exc
            except sqlite3.Error as exc:
                logger.exception("cannot open %s", self.path)
                raise errors.internal_error(f"cannot open {self.path}: {exc}") from exc
            self._schema_ready = True
            return True

    def _open_locked(self) -> None:
        if self._thread is not None:
            return
        self.ensure_schema(create=True)
        try:
            connection = sqlite3.connect(self.path, timeout=10.0)
            try:
                # Never an id twice: past the highest there is, and past those taken out since
                self._next_session = max(self._next_session, last_id(connection, "sessions", "last_session"))
                self._next_mole = max(self._next_mole, last_id(connection, "mole_events", "last_mole"))
            finally:
                connection.close()
        except sqlite3.Error as exc:
            logger.exception("cannot open %s", self.path)
            raise errors.internal_error(f"cannot open {self.path}: {exc}") from exc
        if self.id_floor is not None:
            session_floor, mole_floor = self.id_floor()
            self._next_session = max(self._next_session, session_floor)
            self._next_mole = max(self._next_mole, mole_floor)
        self._thread = threading.Thread(target=self._run, name="whack-store", daemon=True)
        self._thread.start()

    def raise_ids(self, session_id: int, mole_id: int) -> None:
        """Records came back (数据管理) with ids up to these: the next ones go past them."""
        with self._lock:
            self._next_session = max(self._next_session, session_id)
            self._next_mole = max(self._next_mole, mole_id)

    def forget_sessions(self, session_ids: Iterable[int]) -> None:
        """These sessions were taken out whole: what the loop still hands over for them is dropped."""
        self._gone = self._gone | frozenset(session_ids)

    def recall_sessions(self, session_ids: Iterable[int]) -> None:
        """These sessions are back."""
        self._gone = self._gone - frozenset(session_ids)

    def begin_session(self, info: SessionInfo, t_start: float) -> int:
        with self._lock:
            self._open_locked()
            self._next_session += 1
            session_id = self._next_session
        self._queue.put(_Session(session_id, info, t_start, _now()))
        return session_id

    def end_session(self, session_id: int, t_end: float) -> None:
        self._queue.put(_End(session_id, t_end, _now()))

    def record(self, settled: Settled, *, keyframes: bool) -> int:
        with self._lock:
            self._open_locked()
            self._next_mole += 1
            mole_id = self._next_mole
        self._queue.put(_Mole(mole_id, settled, keyframes, _now()))
        return mole_id

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until everything handed over so far is written."""
        if self._thread is None:
            return True
        done = threading.Event()
        self._queue.put(done)
        return done.wait(timeout)

    def close(self) -> None:
        thread = self._thread
        if thread is None:
            return
        self._queue.put(_STOP)
        thread.join(15.0)
        with self._lock:
            self._thread = None

    def _run(self) -> None:
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = NORMAL")
        try:
            stop = False
            while not stop:
                batch = [self._queue.get()]
                while len(batch) < _BATCH:
                    try:
                        batch.append(self._queue.get_nowait())
                    except queue.Empty:
                        break
                waiting: list[threading.Event] = []
                for item in batch:
                    if item is _STOP:
                        stop = True
                    elif isinstance(item, threading.Event):
                        waiting.append(item)
                    else:
                        self._write(connection, item)
                try:
                    connection.commit()
                except sqlite3.Error as exc:
                    self._failed(f"提交数据库失败：{exc}")
                for event in waiting:
                    event.set()
        finally:
            connection.close()

    def _failed(self, message: str) -> None:
        logger.error("%s (%s)", message, self.path)
        self.error = message

    def _write(self, connection: sqlite3.Connection, item: Any) -> None:
        try:
            if isinstance(item, _Session):
                info = item.info
                connection.execute(
                    "INSERT INTO sessions (id, started_at, t_start, device, model, frame_width, frame_height, config, holes)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.session_id, item.started_at, item.t_start, info.device, info.model, info.frame_width,
                     info.frame_height, json.dumps(info.config, ensure_ascii=False),
                     json.dumps(info.holes, ensure_ascii=False)),
                )
            elif isinstance(item, _End):
                connection.execute("UPDATE sessions SET ended_at = ?, t_end = ? WHERE id = ?",
                                   (item.ended_at, item.t_end, item.session_id))
            elif isinstance(item, _Mole):
                if item.settled.session_id in self._gone:
                    logger.info("a late record of session %d is dropped: the session was taken out",
                                item.settled.session_id)
                else:
                    self._write_mole(connection, item)
        except (sqlite3.Error, OSError) as exc:
            self._failed(f"写入打地鼠记录失败：{exc}")

    def _keyframes(self, item: _Mole) -> dict[str, str | None]:
        settled = item.settled
        paths: dict[str, str | None] = {"appear": None, "last": None, "effect": None}
        if not item.keyframes:
            return paths
        folder = self.directory / KEYFRAME_DIR / str(settled.session_id)
        images = {
            "appear": (settled.image_appear, None, ()),
            "last": (settled.image_last, settled.box, settled.clicks),
            "effect": (settled.image_effect, settled.effect_box, ()),
        }
        for kind, (image, box, clicks) in images.items():
            if image is None:
                continue
            drawn = _draw(image, box if kind != "appear" else None, (0, 0, 255) if kind == "last" else (0, 200, 0), clicks)
            ok, data = cv2.imencode(".jpg", drawn, [cv2.IMWRITE_JPEG_QUALITY, self._jpeg_quality])
            if not ok:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            name = f"{item.mole_id}_{kind}.jpg"
            (folder / name).write_bytes(data.tobytes())
            paths[kind] = f"{KEYFRAME_DIR}/{settled.session_id}/{name}"
        return paths

    def _write_mole(self, connection: sqlite3.Connection, item: _Mole) -> None:
        settled = item.settled
        keyframes = self._keyframes(item)
        downs =[click.t_down for click in settled.clicks if click.t_down is not None]
        connection.execute("SAVEPOINT mole")
        try:
            connection.execute(
                "INSERT INTO mole_events (id, session_id, slot, class_id, class_name, vote_share, votes, frames,"
                " outcome, reason, effect_class, effect_role, clicks, t_appear, t_confirm, t_first_click,"
                " t_last_click, t_last_seen, t_vanish, t_effect, t_decided, x1, y1, x2, y2,"
                " keyframe_appear, keyframe_last, keyframe_effect, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item.mole_id, settled.session_id, settled.slot, settled.class_id, settled.class_name,
                 round(settled.vote_share, 4), json.dumps(settled.votes, ensure_ascii=False), settled.frames,
                 settled.outcome.value, settled.reason, settled.effect_class,
                 settled.effect_role.value if settled.effect_role else None, len(settled.clicks),
                 settled.t_appear, settled.t_confirm, min(downs) if downs else None, max(downs) if downs else None,
                 settled.t_last_seen, settled.t_vanish, settled.t_effect, settled.t_decided, *settled.box,
                 keyframes["appear"], keyframes["last"], keyframes["effect"], item.created_at),
            )
            connection.executemany(
                "INSERT INTO clicks (session_id, mole_id, n, slot, x, y, frame_width, frame_height, frame_seq,"
                " t_frame, t_sent, t_down, t_up, ok, error, stake, balance)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (settled.session_id, item.mole_id, number, click.slot, click.x, click.y, click.width,
                     click.height, click.frame_seq, click.t_frame, click.t_sent, click.t_down, click.t_up,
                     0 if click.ok is False else 1, click.error, click.stake, click.balance)
                    for number, click in enumerate(settled.clicks, start=1)
                ],
            )
            connection.execute("RELEASE mole")
        except sqlite3.Error:
            connection.execute("ROLLBACK TO mole")
            connection.execute("RELEASE mole")
            raise
        self.written += 1

    # -- reading ------------------------------------------------------------------------------

    def _reader(self) -> sqlite3.Connection | None:
        if not self.ensure_schema():
            return None
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        return connection

    def stats(self, *, session_id: int | None = None, effect_role: str | None = None) -> dict[str, Any]:
        """Per type: how many taps knocked it out (the mode, its share, the sample size and the whole
        distribution), how many the next one will take (forecast), how long the killed ones were up, plus
        how many escaped or stayed uncertain, all the taps it got (and on which results they went) and
        whether it is a boss. Uncertain moles are never in a sample.

        summary: the sessions with records in the range, how long tapping went on in them (the stretches
        taken out of them left out), and how long after an animal was first seen our first tap fell on it
        (the median; uncertain ones left out)."""
        connection = self._reader()
        if connection is None:
            return {"classes": [], "total_samples": 0, "total_moles": 0, "reasons": {},
                    "summary": {"sessions": 0, "seconds": 0.0, "first_tap_ms": None}}
        where, params = "1 = 1", []
        if session_id is not None:
            where, params = "session_id = ?", [session_id]
        try:
            killed = connection.execute(
                f"SELECT class_name, effect_role, clicks, t_last_seen - t_appear AS up FROM mole_events"
                f" WHERE {where} AND outcome = 'killed' ORDER BY session_id, t_appear, id", params,
            ).fetchall()
            outcomes = connection.execute(
                f"SELECT class_name, outcome, effect_role, COUNT(*) AS n, SUM(clicks) AS taps,"
                f" SUM(slot < 0) AS bosses FROM mole_events WHERE {where}"
                f" GROUP BY class_name, outcome, effect_role", params,
            ).fetchall()
            reasons = connection.execute(
                f"SELECT reason, COUNT(*) AS n FROM mole_events WHERE {where} AND outcome = 'uncertain'"
                f" GROUP BY reason", params,
            ).fetchall()
            spans = connection.execute(
                "SELECT s.id, s.t_start, s.t_end, MAX(m.t_decided) AS last FROM sessions s"
                " JOIN mole_events m ON m.session_id = s.id"
                f" {'WHERE s.id = ?' if session_id is not None else ''} GROUP BY s.id", params,
            ).fetchall()
            cuts = cuts_of(connection, session_id)
            delays = connection.execute(
                f"SELECT t_first_click - t_appear FROM mole_events WHERE {where} AND outcome != 'uncertain'"
                f" AND t_first_click IS NOT NULL", params,
            ).fetchall()
        finally:
            connection.close()
        classes: dict[str, dict[str, Any]] = {}

        def entry(name: str | None) -> dict[str, Any]:
            key = name or "?"
            return classes.setdefault(key, {
                "class_name": key, "samples": [], "ups": [], "killed": 0, "escaped": 0, "uncertain": 0,
                "kill_self": 0, "kill_other": 0, "taps": 0, "bosses": 0,
                "tap_split": {"killed": 0, "stolen": 0, "escaped": 0, "uncertain": 0},
            })

        for row in outcomes:
            item = entry(row["class_name"])
            item[row["outcome"]] += row["n"]
            item["taps"] += row["taps"] or 0
            item["bosses"] += row["bosses"] or 0
            item["tap_split"][_result(row["outcome"], row["effect_role"])] += row["taps"] or 0
            if row["outcome"] == MoleOutcome.KILLED.value and row["effect_role"] in ("kill_self", "kill_other"):
                item[row["effect_role"]] += row["n"]
        for row in killed:  # oldest first: the forecast reads the latest ones
            if effect_role is not None and row["effect_role"] != effect_role:
                continue
            item = entry(row["class_name"])
            item["samples"].append(row["clicks"])
            item["ups"].append(row["up"])
        total = sum(len(item["samples"]) for item in classes.values())
        out = []
        for item in classes.values():
            values: list[int] = item["samples"]
            histogram: dict[int, int] = {}
            for clicks in values:
                histogram[clicks] = histogram.get(clicks, 0) + 1
            samples = len(values)
            mode = min(histogram, key=lambda clicks: (-histogram[clicks], clicks)) if histogram else None
            moles = item["killed"] + item["escaped"] + item["uncertain"]
            out.append({
                "class_name": item["class_name"],
                "kind": KIND_BOSS if item["bosses"] * 2 > moles else KIND_SMALL,
                "taps": item["taps"],
                "tap_split": item["tap_split"],
                "samples": samples,
                "mode": mode,
                "mode_share": round(histogram[mode] / samples, 4) if mode is not None else None,
                "share_of_samples": round(samples / total, 4) if total else None,
                "mean": round(statistics.fmean(values), 3) if values else None,
                "median": statistics.median(values) if values else None,
                "min": min(values) if values else None,
                "max": max(values) if values else None,
                "histogram": [{"clicks": clicks, "count": histogram[clicks]} for clicks in sorted(histogram)],
                "forecast": forecast(values),
                "kill_seconds": round(statistics.median(item["ups"]), 2) if item["ups"] else None,
                "killed": item["killed"], "kill_self": item["kill_self"], "kill_other": item["kill_other"],
                "escaped": item["escaped"], "uncertain": item["uncertain"],
            })
        out.sort(key=lambda item: (-item["samples"], item["class_name"]))
        # How long tapping went on: each session as long as it lasted, less the stretches taken out of it
        seconds = sum(high - low for row in spans for low, high in kept(duration_of(row), cuts.get(row["id"], ())))
        waits = [row[0] for row in delays if row[0] is not None]
        return {
            "classes": out,
            "total_samples": total,
            "total_moles": sum(item["killed"] + item["escaped"] + item["uncertain"] for item in out),
            "reasons": {row["reason"]: row["n"] for row in reasons},
            "summary": {
                "sessions": len(spans), "seconds": round(seconds, 1),
                "first_tap_ms": round(statistics.median(waits) * 1000) if waits else None,
            },
        }

    def trend(self, *, session_id: int | None = None, effect_role: str | None = None, axis: str = "timeline",
              width: int | None = None) -> dict[str, Any]:
        """The moles cut into pieces of time, counted per kind (small / boss) and per type.

        axis timeline: every session (with records) from its start, in pieces of `width` seconds (0: the
        whole session is one piece; None: auto_width), sessions one after the other. axis hour: the hours
        of the day (local time), all sessions together. A mole is in the piece it was first seen in.

        Per piece: how long it is (span_s, timeline only: its width, or what was left of the session), how
        long tapping went on in it (seconds, for rates: a stretch taken out of the session does not count),
        and per series the moles by result, all the taps on them, and how many taps the killed ones took
        (the effect_role ones when given)."""
        if axis not in TREND_AXES:
            raise errors.validation_error(f"axis 只能是 {' / '.join(TREND_AXES)}")
        empty: dict[str, Any] = {"axis": axis, "width": None, "buckets": [], "kinds": [], "classes": []}
        connection = self._reader()
        if connection is None:
            return empty
        where, params = ("WHERE s.id = ?", [session_id]) if session_id is not None else ("", [])
        try:
            sessions = connection.execute(
                "SELECT s.id, s.started_at, s.t_start, s.t_end, MAX(m.t_decided) AS last FROM sessions s"
                f" JOIN mole_events m ON m.session_id = s.id {where} GROUP BY s.id ORDER BY s.id", params,
            ).fetchall()
            moles = connection.execute(
                "SELECT m.session_id, m.t_appear - s.t_start, m.slot < 0, m.class_name, m.outcome,"
                f" m.effect_role, m.clicks FROM mole_events m JOIN sessions s ON s.id = m.session_id {where}",
                params,
            ).fetchall()
            cuts = cuts_of(connection, session_id)
        finally:
            connection.close()
        if not sessions:
            return empty
        durations = {row["id"]: duration_of(row) for row in sessions}
        # What still counts of each one: all of it, less the stretches taken out
        spans = {sid: kept(duration, cuts.get(sid, ())) for sid, duration in durations.items()}
        buckets: list[dict[str, Any]] = []
        if axis == "timeline":
            width = auto_width(durations.values()) if width is None else width
            counts = {sid: pieces(duration, width) for sid, duration in durations.items()}
            total = sum(counts.values())
            if total > MAX_PIECES:
                raise errors.validation_error(
                    f"按每段 {width} 秒会分成 {total} 段，最多 {MAX_PIECES} 段：请选大一点的时间粒度")
            first: dict[int, int] = {}
            for row in sessions:
                sid, start = row["id"], local_time(row["started_at"])
                first[sid] = len(buckets)
                for k in range(counts[sid]):
                    offset = k * width
                    end = durations[sid] if k == counts[sid] - 1 else offset + width  # the last one takes the rest
                    buckets.append({
                        "session_id": sid,
                        "start": start and (start + timedelta(seconds=offset)).isoformat(timespec="seconds"),
                        "offset_s": float(offset), "hour": None, "span_s": round(end - offset, 1),
                        "seconds": round(overlap(spans[sid], offset, end), 1),
                    })

            def place(sid: int, rel: float) -> int | None:
                if width == 0:
                    return first[sid]
                return first[sid] + min(counts[sid] - 1, max(0, int(rel // width)))
        else:
            starts = {row["id"]: start for row in sessions if (start := local_time(row["started_at"])) is not None}
            covered: dict[int, float] = {}
            for sid, start in starts.items():
                for low, high in spans[sid]:
                    for hour, seconds in hours_covered(start + timedelta(seconds=low), high - low).items():
                        covered[hour] = covered.get(hour, 0.0) + seconds

            def hour_of(sid: int, rel: float) -> int | None:
                start = starts.get(sid)
                if start is None:
                    return None
                return (start + timedelta(seconds=min(max(rel, 0.0), max(durations[sid] - 0.001, 0.0)))).hour

            hours = sorted(set(covered) | {hour for sid, rel, *_ in moles if (hour := hour_of(sid, rel)) is not None})
            index = {hour: position for position, hour in enumerate(hours)}
            buckets = [{"session_id": None, "start": None, "offset_s": None, "hour": hour, "span_s": None,
                        "seconds": round(covered.get(hour, 0.0), 1)} for hour in hours]

            def place(sid: int, rel: float) -> int | None:
                hour = hour_of(sid, rel)
                return None if hour is None else index[hour]

        kinds: dict[str, list[_Cell]] = {}
        classes: dict[str, list[_Cell]] = {}
        bosses: dict[str, list[int]] = {}  # type -> [moles in a hole, moles in a boss place]
        for sid, rel, boss, name, outcome, role, clicks in moles:
            position = place(sid, rel)
            if position is None:
                continue
            result = _result(outcome, role)
            counted = outcome == MoleOutcome.KILLED.value and (effect_role is None or role == effect_role)
            key = name or "?"
            for table, series in ((kinds, KIND_BOSS if boss else KIND_SMALL), (classes, key)):
                cells = table.get(series)
                if cells is None:
                    cells = table[series] = [_Cell() for _ in buckets]
                cells[position].add(result, clicks, counted)
            bosses.setdefault(key, [0, 0])[1 if boss else 0] += 1

        def series(key: str, kind: str, class_name: str | None, cells: list[_Cell]) -> dict[str, Any]:
            return {"key": key, "kind": kind, "class_name": class_name, "cells": [cell.to_json() for cell in cells]}

        return {
            "axis": axis,
            "width": width if axis == "timeline" else None,
            "buckets": buckets,
            "kinds": [series(kind, kind, None, kinds[kind]) for kind in (KIND_SMALL, KIND_BOSS) if kind in kinds],
            "classes": [series(name, KIND_BOSS if tally[1] > tally[0] else KIND_SMALL, name, classes[name])
                        for name, tally in bosses.items()],
        }

    def sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        """The sessions, newest first. lasted_s: how long each went on (till it ended, or its last outcome
        when it never did); purged_s: how much of that was taken out since (数据管理)."""
        connection = self._reader()
        if connection is None:
            return []
        try:
            rows = connection.execute(
                "SELECT s.id, s.started_at, s.ended_at, s.t_start, s.t_end, s.device, s.model, s.frame_width,"
                " s.frame_height,"
                " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id) AS moles,"
                " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id AND m.outcome = 'killed'"
                "  AND m.effect_role = 'kill_self') AS killed,"
                " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id AND m.outcome = 'killed'"
                "  AND m.effect_role = 'kill_other') AS stolen,"
                " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id AND m.outcome = 'escaped') AS escaped,"
                " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id AND m.outcome = 'uncertain') AS uncertain,"
                " (SELECT COUNT(*) FROM clicks c WHERE c.session_id = s.id) AS clicks,"
                " (SELECT MAX(m.t_decided) FROM mole_events m WHERE m.session_id = s.id) AS last"
                " FROM sessions s ORDER BY s.id DESC LIMIT ?", (limit,),
            ).fetchall()
            cuts = cuts_of(connection)
        finally:
            connection.close()

        def purged(row: sqlite3.Row) -> float:
            duration = duration_of(row)
            return round(duration - sum(high - low for low, high in kept(duration, cuts.get(row["id"], ()))), 1)

        return [
            {
                "id": row["id"], "started_at": row["started_at"], "ended_at": row["ended_at"],
                "duration_s": round(row["t_end"] - row["t_start"], 1) if row["t_end"] is not None else None,
                "lasted_s": round(duration_of(row), 1), "purged_s": purged(row),
                "device": row["device"], "model": row["model"], "frame_width": row["frame_width"],
                "frame_height": row["frame_height"], "moles": row["moles"], "killed": row["killed"],
                "stolen": row["stolen"], "escaped": row["escaped"], "uncertain": row["uncertain"],
                "clicks": row["clicks"],
            }
            for row in rows
        ]

    def events(self, *, session_id: int | None = None, class_name: str | None = None, kind: str | None = None,
               result: str | None = None, before_id: int | None = None, limit: int = 100,
               from_s: float | None = None, to_s: float | None = None,
               with_keyframes: bool = False) -> list[dict[str, Any]]:
        """kind: small (小怪) or boss (大怪), told by where it was recorded, as the statistics tell them.
        result: killed (by us), stolen, escaped or uncertain. from_s / to_s: only those first seen this
        many seconds after their session started, or later / before that (a piece of the timeline).
        with_keyframes: only those with a keyframe kept (自动截图)."""
        connection = self._reader()
        if connection is None:
            return []
        conditions, params = [], []
        outcome, role = RESULTS[result] if result is not None else (None, None)
        for column, value in (("session_id", session_id), ("class_name", class_name), ("outcome", outcome),
                              ("effect_role", role)):
            if value is not None:
                conditions.append(f"{column} = ?")
                params.append(value)
        if kind is not None:
            conditions.append({KIND_SMALL: "slot >= 0", KIND_BOSS: "slot < 0"}[kind])
        for operator, seconds in ((">=", from_s), ("<", to_s)):
            if seconds is not None:
                conditions.append(
                    f"t_appear {operator} (SELECT t_start FROM sessions s WHERE s.id = mole_events.session_id) + ?")
                params.append(seconds)
        if with_keyframes:
            conditions.append("(keyframe_appear IS NOT NULL OR keyframe_last IS NOT NULL OR keyframe_effect IS NOT NULL)")
        if before_id is not None:
            conditions.append("id < ?")
            params.append(before_id)
        where = " AND ".join(conditions) or "1 = 1"
        try:
            rows = connection.execute(
                f"SELECT * FROM mole_events WHERE {where} ORDER BY id DESC LIMIT ?", (*params, limit),
            ).fetchall()
        finally:
            connection.close()
        return [self._event(row) for row in rows]

    def known(self, mole_ids: Iterable[int]) -> set[int]:
        """Which of these moles are in the database (a few ids: what the page shows as the latest ones)."""
        ids = sorted(set(mole_ids))
        connection = self._reader() if ids else None
        if connection is None:
            return set()
        try:
            marks = ", ".join("?" * len(ids))
            return {row[0] for row in connection.execute(f"SELECT id FROM mole_events WHERE id IN ({marks})", ids)}
        finally:
            connection.close()

    def event(self, mole_id: int) -> dict[str, Any] | None:
        """One mole with its taps."""
        connection = self._reader()
        if connection is None:
            return None
        try:
            row = connection.execute("SELECT * FROM mole_events WHERE id = ?", (mole_id,)).fetchone()
            taps = connection.execute("SELECT * FROM clicks WHERE mole_id = ? ORDER BY n", (mole_id,)).fetchall()
        finally:
            connection.close()
        if row is None:
            return None
        event = self._event(row)
        event["taps"] = [
            {key: tap[key] for key in ("n", "x", "y", "frame_width", "frame_height", "frame_seq", "t_frame",
                                       "t_sent", "t_down", "t_up", "error", "stake", "balance")}
            | {"ok": bool(tap["ok"])}
            for tap in taps
        ]
        return event

    @staticmethod
    def _event(row: sqlite3.Row) -> dict[str, Any]:
        def url(path: str | None) -> str | None:
            return f"/api/whack/{path}" if path else None

        def since(value: float | None) -> float | None:
            return None if value is None else round((value - row["t_appear"]) * 1000)

        return {
            "id": row["id"], "session_id": row["session_id"], "slot": row["slot"], "class_name": row["class_name"],
            "vote_share": row["vote_share"], "votes": json.loads(row["votes"]), "frames": row["frames"],
            "outcome": row["outcome"], "reason": row["reason"], "effect_class": row["effect_class"],
            "effect_role": row["effect_role"], "clicks": row["clicks"], "created_at": row["created_at"],
            # milliseconds after it was first seen
            "confirm_ms": since(row["t_confirm"]), "first_click_ms": since(row["t_first_click"]),
            "last_click_ms": since(row["t_last_click"]), "last_seen_ms": since(row["t_last_seen"]),
            "vanish_ms": since(row["t_vanish"]), "effect_ms": since(row["t_effect"]),
            "decided_ms": since(row["t_decided"]),
            "keyframes": {kind: url(row[f"keyframe_{kind}"]) for kind in ("appear", "last", "effect")},
        }

    def keyframe(self, session_id: int, name: str) -> Path:
        if not KEYFRAME_NAME.match(name):
            raise errors.keyframe_not_found("没有这张关键帧")
        path = self.directory / KEYFRAME_DIR / str(session_id) / name
        if not path.is_file():
            raise errors.keyframe_not_found("没有这张关键帧（可能已被删除，或这只地鼠没有保存关键帧）")
        return path
