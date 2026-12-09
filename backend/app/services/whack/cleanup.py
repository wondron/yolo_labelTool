"""数据管理: taking records out of whack.db, and bringing them back.

What is taken out is not thrown away. It goes to the trash, one entry each time:

    <data>/trash/<name>/whack.db      the rows, in tables like those they left, and which sessions went whole
    <data>/trash/<name>/keyframes/    their keyframes, under the paths they had
    <data>/trash/<name>/info.json     what was asked for and how much it came to, for the page

and stays there until it is brought back (restore) or thrown away for good (discard): only that frees the
space.

Three things can be asked for: sessions by their ids, everything, or a stretch of time, which means the
moles first seen in it with the taps on them. A moment of the day becomes a moment on a session's clock
through the session's started_at and t_start; a mole that was up already when its session began belongs to
the session's start, as on the timeline of the statistics. A session that a stretch leaves without a mole
goes whole; one that keeps some has the stretch written down in purges, and it no longer counts as time
spent tapping (see store.py).

A crash loses nothing: the rows are copied into the entry and committed there before they are deleted
here, and the keyframes move last. An entry whose rows are still in the database (the crash came in
between) does no harm, since bringing it back skips what is there. info.json can always be made again.

Only one of these runs at a time, and neither taking out nor bringing back while a session is under way:
the engine sees to both.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.core import errors
from app.services.whack.store import (
    DB_NAME,
    KEYFRAME_DIR,
    TABLES,
    WhackStore,
    cuts_of,
    duration_of,
    keep_ids,
    kept,
    local_time,
)

logger = logging.getLogger("whack.cleanup")

TRASH_DIR = "trash"
INFO_NAME = "info.json"
ENTRY_NAME = re.compile(r"^[0-9A-Za-z_-]{1,64}$")
SCOPES = ("sessions", "range", "all")
SCOPE_UNKNOWN = "unknown"  # an entry nobody wrote an info.json for
MAX_LISTED = 100_000  # sessions on the page
# An entry's database: the tables of whack.db, and which of its sessions left whole (1) or only lost some
# of their moles (0). A session that is not in `taken` (an entry put there by hand) counts as whole.
ENTRY_TABLES = TABLES + """
CREATE TABLE IF NOT EXISTS taken (
    session_id INTEGER PRIMARY KEY,
    whole INTEGER NOT NULL CHECK (whole IN (0, 1))
);
"""
# The moles a plan takes, read from temp.picked: those of a session in it that were first seen within its
# bounds (NULL: no bound). {m} is the table or alias of mole_events.
_PICKED = ("EXISTS (SELECT 1 FROM temp.picked p WHERE p.session_id = {m}.session_id"
           " AND (p.low IS NULL OR {m}.t_appear >= p.low) AND (p.high IS NULL OR {m}.t_appear < p.high))")
_WHOLE = ("(SELECT s.id FROM trash.sessions s LEFT JOIN trash.taken t ON t.session_id = s.id"
          " WHERE COALESCE(t.whole, 1) = 1)")
_SESSIONS = (
    "SELECT s.id, s.started_at, s.t_start, s.t_end,"
    " (SELECT MAX(m.t_decided) FROM mole_events m WHERE m.session_id = s.id) AS last,"
    " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id) AS moles"
    " FROM sessions s ORDER BY s.id"
)
_KEYFRAME_PATH = re.compile(rf"^{KEYFRAME_DIR}/(\d{{1,12}})/(\d{{1,12}}_(?:appear|last|effect)\.jpg)$")
_MOVE_TRIES = 3  # a picture somebody is just reading cannot be moved: tried again a moment later


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat(timespec="seconds")


# -- what to take out ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Selection:
    """What to take out: sessions by id, the moles first seen from `start` to before `end` (either may be
    left open), or all there is."""

    scope: str
    session_ids: tuple[int, ...] = ()
    start: datetime | None = None
    end: datetime | None = None


def selection(scope: str, *, session_ids: Iterable[int] = (), start: datetime | None = None,
              end: datetime | None = None) -> Selection:
    """A selection that makes sense, or VALIDATION_ERROR. A moment without a zone is local time."""
    if scope not in SCOPES:
        raise errors.validation_error(f"scope 只能是 {' / '.join(SCOPES)}")
    ids = tuple(sorted(set(session_ids)))
    if scope != "sessions" and ids:
        raise errors.validation_error("只有按场次清理（scope=sessions）才给 session_ids")
    if scope != "range" and (start is not None or end is not None):
        raise errors.validation_error("只有按时间段清理（scope=range）才给 start / end")
    if scope == "sessions":
        if not ids:
            raise errors.validation_error("请选择要清理的场次")
        return Selection(scope, ids)
    if scope == "all":
        return Selection(scope)
    if start is None and end is None:
        raise errors.validation_error("请给出时间段的开始或结束")
    start, end = (moment if moment is None or moment.tzinfo is not None else moment.astimezone()
                  for moment in (start, end))
    if start is not None and end is not None and end <= start:
        raise errors.validation_error("时间段的结束要晚于开始")
    return Selection(scope, (), start, end)


@dataclass(frozen=True, slots=True)
class Part:
    """What a selection takes of one session."""

    session_id: int
    started_at: str
    whole: bool  # the session goes with its moles
    low: float | None  # the session's clock: the moles first seen in [low, high) go; None: no bound
    high: float | None
    moles: int
    clicks: int
    keyframes: int  # how many pictures those moles have, by the database
    seconds: float  # how much of the time that still counted goes with them
    cuts: tuple[tuple[float, float], ...]  # a session that stays: the stretches to write down in purges


def _count(connection: sqlite3.Connection, session_id: int, low: float | None, high: float | None) -> tuple[int, int, int]:
    """The moles of a session first seen in [low, high): how many, their taps and their pictures."""
    where, params = "session_id = ?", [session_id]
    if low is not None:
        where, params = where + " AND t_appear >= ?", [*params, low]
    if high is not None:
        where, params = where + " AND t_appear < ?", [*params, high]
    return tuple(connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(clicks), 0), COALESCE(SUM((keyframe_appear IS NOT NULL)"
        " + (keyframe_last IS NOT NULL) + (keyframe_effect IS NOT NULL)), 0)"
        f" FROM mole_events WHERE {where}", params).fetchone())


def plan(connection: sqlite3.Connection, picked: Selection) -> list[Part]:
    """What `picked` takes of each session, by the database as it is now. Sessions it leaves alone (and
    ids there are no sessions for) are not in it."""
    cuts = cuts_of(connection)
    wanted = set(picked.session_ids)
    parts: list[Part] = []
    for row in connection.execute(_SESSIONS).fetchall():
        sid, t_start = row["id"], row["t_start"]
        low = high = None
        if picked.scope == "sessions":
            if sid not in wanted:
                continue
        elif picked.scope == "range":
            started = local_time(row["started_at"])
            if started is None:
                continue  # no telling when it was: it can only go whole, by its id
            if picked.start is not None:
                low = t_start + (picked.start - started).total_seconds()
            if picked.end is not None:
                high = t_start + (picked.end - started).total_seconds()
            if high is not None and high <= t_start:
                continue  # the stretch was over before it began
            if low is not None and low <= t_start:
                low = None  # from its very start: also the moles that were up already when it began
        moles, clicks, keyframes = _count(connection, sid, low, high)
        whole = True
        if picked.scope == "range":
            # A session without a mole is in the stretch when its start is
            if moles == 0 and not (row["moles"] == 0 and low is None):
                continue
            whole = moles == row["moles"]
        duration = duration_of(row)
        still = kept(duration, cuts.get(sid, ()))  # what counted until now, in seconds from its start
        if whole:
            low = high = None
            gone = still
        else:
            first = max(0.0, low - t_start) if low is not None else 0.0
            last = min(duration, high - t_start) if high is not None else duration
            gone = [(max(first, a), min(last, b)) for a, b in still if min(last, b) > max(first, a)]
        parts.append(Part(
            session_id=sid, started_at=row["started_at"], whole=whole, low=low, high=high, moles=moles,
            clicks=clicks, keyframes=keyframes, seconds=round(sum(b - a for a, b in gone), 1),
            cuts=() if whole else tuple((t_start + a, t_start + b) for a, b in gone),
        ))
    return parts


def summary(parts: list[Part]) -> dict[str, Any]:
    """A plan in numbers, for the page to show before anything is taken out."""
    return {
        "sessions": len(parts), "whole_sessions": sum(part.whole for part in parts),
        "moles": sum(part.moles for part in parts), "clicks": sum(part.clicks for part in parts),
        "keyframes": sum(part.keyframes for part in parts),
        "seconds": round(sum(part.seconds for part in parts), 1),
        "parts": [{"session_id": part.session_id, "started_at": part.started_at, "whole": part.whole,
                   "moles": part.moles, "clicks": part.clicks, "keyframes": part.keyframes,
                   "seconds": part.seconds} for part in parts],
    }


def _pick(connection: sqlite3.Connection, parts: list[Part]) -> None:
    """The plan as a table (temp.picked) the statements of this connection can read."""
    connection.execute("CREATE TEMP TABLE picked (session_id INTEGER PRIMARY KEY, whole INTEGER NOT NULL,"
                       " low REAL, high REAL)")
    connection.executemany("INSERT INTO temp.picked VALUES (?, ?, ?, ?)",
                           [(part.session_id, int(part.whole), part.low, part.high) for part in parts])


# -- databases and files ---------------------------------------------------------------------------


@contextmanager
def _failing(what: str) -> Iterator[None]:
    """What goes wrong with a database or a file while `what` is done, as the service's errors."""
    try:
        yield
    except errors.AppError:
        raise
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc) or "busy" in str(exc):
            raise errors.whack_busy(f"数据库正忙，{what}没有完成，请稍后再试") from exc
        logger.exception("%s failed", what)
        raise errors.internal_error(f"{what}: {exc}") from exc
    except sqlite3.Error as exc:
        logger.exception("%s failed", what)
        raise errors.internal_error(f"{what}: {exc}") from exc
    except OSError as exc:
        raise errors.storage_error(exc) from exc


@contextmanager
def _writing(connection: sqlite3.Connection) -> Iterator[None]:
    """One transaction that holds the database's write lock from the start: all of it, or none."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def _shared(connection: sqlite3.Connection, table: str, one: str, other: str, *, skip: tuple[str, ...] = ()) -> str:
    """The columns `table` has in both databases (an entry may be older than this version), for an INSERT
    that names them."""
    def columns(schema: str) -> list[str]:
        return [row[1] for row in connection.execute(f"PRAGMA {schema}.table_info({table})")]

    theirs = set(columns(other))
    return ", ".join(name for name in columns(one) if name in theirs and name not in skip)


def _scan(folder: Path) -> tuple[int, int]:
    """The files under a folder and their bytes (none when it is not there)."""
    files = size = 0
    stack = [folder]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        files += 1
                        size += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return files, size


def _move_file(source: Path, target: Path) -> int:
    """Moves one file into a folder that is there; 1 when it could not be moved (0 also when there is no
    such file)."""
    for attempt in range(_MOVE_TRIES):
        try:
            os.replace(source, target)
            return 0
        except FileNotFoundError:
            return 0
        except OSError as exc:
            if attempt + 1 == _MOVE_TRIES:
                logger.warning("%s stays where it is: %s", source, exc)
            else:
                time.sleep(0.05)
    return 1


def _move_folder(source: Path, target: Path) -> int:
    """Moves the files of a folder into another (at once when that one is not there yet); how many could
    not be moved."""
    if not source.is_dir():
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        try:
            os.rename(source, target)
            return 0
        except OSError:
            pass  # a file of it is open somewhere: one by one, then
    target.mkdir(exist_ok=True)
    with os.scandir(source) as entries:
        names = [entry.name for entry in entries if entry.is_file(follow_symlinks=False)]
    left = sum(_move_file(source / name, target / name) for name in names)
    try:
        source.rmdir()
    except OSError:
        pass
    return left


def _info_problem(info: Any, name: str) -> bool:
    """Whether an info.json is not what the page can be given."""
    if not isinstance(info, dict) or info.get("name") != name:
        return True
    for key, kind in (("created_at", str), ("scope", str), ("moles", int), ("clicks", int), ("keyframes", int),
                      ("bytes", int), ("left_behind", int)):
        if not isinstance(info.get(key), kind) or isinstance(info.get(key), bool):
            return True
    if info["scope"] not in (*SCOPES, SCOPE_UNKNOWN):
        return True
    for key in ("start", "end", "first_at", "last_at", "problem"):
        if info.get(key) is not None and not isinstance(info[key], str):
            return True
    return any(not isinstance(info.get(key), list) or any(type(item) is not int for item in info[key])
               for key in ("session_ids", "whole_session_ids"))


class Cleanup:
    def __init__(self, store: WhackStore) -> None:
        self.store = store
        self.directory = store.directory
        self.trash = store.directory / TRASH_DIR
        # session → (when its keyframe folder last changed, its files, their bytes)
        self._sizes: dict[int, tuple[int, int, int]] = {}
        # What is in the trash keeps its ids: new records go past them, or it could not come back
        store.id_floor = self.highest_ids

    def _live(self) -> sqlite3.Connection:
        """A connection to whack.db that commits when told to."""
        connection = sqlite3.connect(self.store.path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    # -- the trash ----------------------------------------------------------------------------

    def _folders(self) -> list[Path]:
        try:
            return sorted(folder for folder in self.trash.iterdir()
                          if ENTRY_NAME.match(folder.name) and (folder / DB_NAME).is_file())
        except OSError:
            return []

    def _entry(self, name: str) -> Path:
        folder = self.trash / name
        if not ENTRY_NAME.match(name) or not (folder / DB_NAME).is_file():
            raise errors.whack_trash_not_found("回收站里没有这一条（可能已经恢复或彻底删除了）")
        return folder

    def _new_entry(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for number in range(1, 1000):
            folder = self.trash / (stamp if number == 1 else f"{stamp}-{number}")
            try:
                folder.mkdir(parents=True)
                return folder
            except FileExistsError:
                continue
        raise errors.internal_error(f"no free name for a trash entry at {stamp}")

    def _drop_empty_trash(self) -> None:
        try:
            self.trash.rmdir()
        except OSError:
            pass  # not empty, or not there

    def highest_ids(self) -> tuple[int, int]:
        """The highest session and mole ids in the trash."""
        session = mole = 0
        for folder in self._folders():
            try:
                with closing(sqlite3.connect(folder / DB_NAME)) as entry:
                    session = max(session, entry.execute("SELECT COALESCE(MAX(id), 0) FROM sessions").fetchone()[0])
                    mole = max(mole, entry.execute("SELECT COALESCE(MAX(id), 0) FROM mole_events").fetchone()[0])
            except sqlite3.Error as exc:
                logger.warning("the trash entry %s cannot be read: %s", folder.name, exc)
        return session, mole

    def _describe(self, folder: Path, *, scope: str = SCOPE_UNKNOWN, start: datetime | None = None,
                  end: datetime | None = None, created_at: str | None = None, left_behind: int = 0) -> dict[str, Any]:
        """An entry as the page reads it, counted from what is in it."""
        with closing(sqlite3.connect(folder / DB_NAME)) as entry:
            entry.executescript(ENTRY_TABLES)  # one put there by hand may lack tables
            rows = entry.execute(
                "SELECT s.id, s.started_at, s.t_start, COALESCE(t.whole, 1),"
                " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id),"
                " (SELECT MIN(m.t_appear) FROM mole_events m WHERE m.session_id = s.id),"
                " (SELECT MAX(m.t_appear) FROM mole_events m WHERE m.session_id = s.id)"
                " FROM sessions s LEFT JOIN taken t ON t.session_id = s.id ORDER BY s.id").fetchall()
            clicks = entry.execute("SELECT COUNT(*) FROM clicks").fetchone()[0]
        moments: list[datetime] = []
        for _, started_at, t_start, _, _, first, last in rows:
            started = local_time(started_at)
            if started is None:
                continue
            if first is None:  # a session without a mole
                moments.append(started)
            else:
                moments += [started + timedelta(seconds=first - t_start), started + timedelta(seconds=last - t_start)]
        files, size = _scan(folder / KEYFRAME_DIR)
        if created_at is None:
            created_at = datetime.fromtimestamp(folder.stat().st_mtime).astimezone().isoformat(timespec="seconds")
        return {
            "name": folder.name, "created_at": created_at, "scope": scope, "start": _iso(start), "end": _iso(end),
            "session_ids": [row[0] for row in rows], "whole_session_ids": [row[0] for row in rows if row[3]],
            "moles": sum(row[4] for row in rows), "clicks": clicks, "keyframes": files,
            "bytes": size + (folder / DB_NAME).stat().st_size,
            "first_at": _iso(min(moments, default=None)), "last_at": _iso(max(moments, default=None)),
            "left_behind": left_behind, "problem": None,
        }

    @staticmethod
    def _write_info(folder: Path, info: dict[str, Any]) -> None:
        temporary = folder / (INFO_NAME + ".tmp")
        temporary.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, folder / INFO_NAME)

    def _info(self, folder: Path) -> dict[str, Any]:
        """An entry as the page reads it: its info.json, made again when it is missing or damaged."""
        try:
            info = json.loads((folder / INFO_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = None
        if isinstance(info, dict):
            info.setdefault("left_behind", 0)
            info.setdefault("problem", None)
        if not _info_problem(info, folder.name):
            return info
        try:
            info = self._describe(folder)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("the trash entry %s cannot be read: %s", folder.name, exc)
            files, size = _scan(folder)
            return {
                "name": folder.name, "created_at": _now(), "scope": SCOPE_UNKNOWN, "start": None, "end": None,
                "session_ids": [], "whole_session_ids": [], "moles": 0, "clicks": 0, "keyframes": 0, "bytes": size,
                "first_at": None, "last_at": None, "left_behind": 0,
                "problem": "读不出这一条里的记录（数据库损坏或打不开）：只能彻底删除",
            }
        try:
            self._write_info(folder, info)
        except OSError as exc:
            logger.warning("no info.json for the trash entry %s: %s", folder.name, exc)
        return info

    def entries(self) -> list[dict[str, Any]]:
        """What is in the trash, the latest first."""
        return sorted((self._info(folder) for folder in self._folders()),
                      key=lambda info: (info["created_at"], info["name"]), reverse=True)

    # -- what the page shows -------------------------------------------------------------------

    def _keyframes_of(self, session_id: int) -> tuple[int, int]:
        """The pictures of a session and their bytes; counted again only when its folder changed."""
        folder = self.directory / KEYFRAME_DIR / str(session_id)
        try:
            stamp = folder.stat().st_mtime_ns
        except OSError:
            self._sizes.pop(session_id, None)
            return 0, 0
        cached = self._sizes.get(session_id)
        if cached is None or cached[0] != stamp:
            cached = self._sizes[session_id] = (stamp, *_scan(folder))
        return cached[1], cached[2]

    def _db_bytes(self) -> int:
        size = 0
        for path in (self.store.path, self.store.path.with_name(DB_NAME + "-wal")):
            try:
                size += path.stat().st_size
            except OSError:
                pass
        return size

    def overview(self) -> dict[str, Any]:
        """The sessions (newest first) with what each takes on the disk, what there is in all, and the trash."""
        sessions = self.store.sessions(MAX_LISTED)
        moments: list[datetime] = []
        for row in sessions:
            row["keyframes"], row["keyframe_bytes"] = self._keyframes_of(row["id"])
            started = local_time(row["started_at"])
            until = None if started is None else started + timedelta(seconds=row["lasted_s"])
            row["until"] = _iso(until)
            if started is not None and until is not None:
                moments += [started, until]
        trash = self.entries()
        return {
            "totals": {
                "sessions": len(sessions), "moles": sum(row["moles"] for row in sessions),
                "clicks": sum(row["clicks"] for row in sessions),
                "keyframes": sum(row["keyframes"] for row in sessions),
                "keyframe_bytes": sum(row["keyframe_bytes"] for row in sessions),
                "db_bytes": self._db_bytes(),
                "first_at": _iso(min(moments, default=None)), "last_at": _iso(max(moments, default=None)),
            },
            "sessions": sessions,
            "trash": trash,
            "trash_bytes": sum(entry["bytes"] for entry in trash),
        }

    def preview(self, picked: Selection) -> dict[str, Any]:
        """What `picked` would take out, in numbers."""
        if not self.store.ensure_schema():
            return summary([])
        with _failing("查看要清理的记录"), closing(self._live()) as live:
            return summary(plan(live, picked))

    # -- taking out ---------------------------------------------------------------------------

    def _copy(self, folder: Path, parts: list[Part]) -> tuple[int, int, int, int]:
        """Copies what the plan takes into the entry's database and commits it there: the taps, moles,
        purges and sessions that are to leave whack.db."""
        with closing(sqlite3.connect(folder / DB_NAME, isolation_level=None)) as entry:
            entry.executescript(ENTRY_TABLES)
            entry.execute("ATTACH DATABASE ? AS live", (str(self.store.path),))
            _pick(entry, parts)
            whole = "(SELECT session_id FROM temp.picked WHERE whole = 1)"
            entry.execute("BEGIN")
            entry.execute("INSERT INTO main.taken (session_id, whole) SELECT session_id, whole FROM temp.picked")
            columns = _shared(entry, "sessions", "main", "live")
            entry.execute(f"INSERT INTO main.sessions ({columns}) SELECT {columns} FROM live.sessions"
                          " WHERE id IN (SELECT session_id FROM temp.picked)")
            columns = _shared(entry, "mole_events", "main", "live")
            moles = entry.execute(f"INSERT INTO main.mole_events ({columns}) SELECT {columns} FROM live.mole_events m"
                                  f" WHERE {_PICKED.format(m='m')}").rowcount
            columns = _shared(entry, "clicks", "main", "live")
            clicks = entry.execute(f"INSERT INTO main.clicks ({columns}) SELECT {columns} FROM live.clicks"
                                   " WHERE mole_id IN (SELECT id FROM main.mole_events)").rowcount
            columns = _shared(entry, "purges", "main", "live")
            purges = entry.execute(f"INSERT INTO main.purges ({columns}) SELECT {columns} FROM live.purges"
                                   f" WHERE session_id IN {whole}").rowcount
            sessions = entry.execute(f"SELECT COUNT(*) FROM main.sessions WHERE id IN {whole}").fetchone()[0]
            entry.execute("COMMIT")
        return clicks, moles, purges, sessions

    def _move_out(self, folder: Path, parts: list[Part]) -> int:
        """The keyframes of what was taken follow it into the entry; how many could not be moved."""
        left = 0
        with closing(sqlite3.connect(folder / DB_NAME)) as entry:
            for part in parts:
                source = self.directory / KEYFRAME_DIR / str(part.session_id)
                target = folder / KEYFRAME_DIR / str(part.session_id)
                if part.whole:
                    left += _move_folder(source, target)
                    continue
                paths = [path for row in entry.execute(
                    "SELECT keyframe_appear, keyframe_last, keyframe_effect FROM mole_events WHERE session_id = ?",
                    (part.session_id,)) for path in row if path]
                if not paths or not source.is_dir():
                    continue
                target.mkdir(parents=True, exist_ok=True)
                for path in paths:
                    match = _KEYFRAME_PATH.match(path)
                    if match is not None and int(match[1]) == part.session_id:
                        left += _move_file(source / match[2], target / match[2])
                self._sizes.pop(part.session_id, None)
        return left

    def _compact(self) -> None:
        """Gives the room the rows took back to the disk. Nothing depends on it."""
        try:
            with closing(sqlite3.connect(self.store.path, timeout=5.0, isolation_level=None)) as connection:
                connection.execute("VACUUM")
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            logger.info("whack.db was not compacted: %s", exc)

    def purge(self, picked: Selection) -> dict[str, Any]:
        """Takes what `picked` asks for out of the database, into a new entry of the trash: the entry, as
        the page reads it. VALIDATION_ERROR when it asks for nothing that is there."""
        nothing = errors.validation_error("这个范围里没有记录，没有可以清理的")
        if not self.store.ensure_schema():
            raise nothing
        with _failing("清理记录"):
            folder = self._new_entry()
            taken = False
            try:
                with closing(self._live()) as live, _writing(live):
                    parts = plan(live, picked)
                    if not parts:
                        raise nothing
                    _pick(live, parts)
                    copied = self._copy(folder, parts)  # in the trash, for good, before anything leaves
                    keep_ids(live)
                    whole = "(SELECT session_id FROM temp.picked WHERE whole = 1)"
                    deleted = (
                        live.execute("DELETE FROM clicks WHERE mole_id IN (SELECT m.id FROM mole_events m"
                                     f" WHERE {_PICKED.format(m='m')})").rowcount,
                        live.execute(f"DELETE FROM mole_events WHERE {_PICKED.format(m='mole_events')}").rowcount,
                        live.execute(f"DELETE FROM purges WHERE session_id IN {whole}").rowcount,
                        live.execute(f"DELETE FROM sessions WHERE id IN {whole}").rowcount,
                    )
                    if deleted != copied:
                        raise errors.internal_error(
                            f"purge: copied {copied} (taps, moles, purges, sessions) but would delete {deleted}")
                    now = _now()
                    live.executemany(
                        "INSERT INTO purges (session_id, t_from, t_to, trash, created_at) VALUES (?, ?, ?, ?, ?)",
                        [(part.session_id, low, high, folder.name, now) for part in parts for low, high in part.cuts])
                taken = True
            finally:
                if not taken:
                    shutil.rmtree(folder, ignore_errors=True)
                    self._drop_empty_trash()
            # The rows are in the trash and nowhere else: what follows only tidies up
            left = self._move_out(folder, parts)
            for part in parts:
                self._sizes.pop(part.session_id, None)
            info = self._describe(folder, scope=picked.scope, start=picked.start, end=picked.end, created_at=_now(),
                                  left_behind=left)
            try:
                self._write_info(folder, info)
            except OSError as exc:
                logger.warning("no info.json for the trash entry %s: %s", folder.name, exc)
            self._compact()
        logger.info("whack records taken out into %s: %d moles, %d taps, %d sessions whole", folder.name,
                    info["moles"], info["clicks"], len(info["whole_session_ids"]))
        return info

    # -- bringing back ------------------------------------------------------------------------

    @staticmethod
    def _check(live: sqlite3.Connection) -> None:
        """WHACK_DATA_CONFLICT when the entry attached as `trash` cannot go back into the database."""
        row = live.execute(
            "SELECT t.id FROM trash.sessions t JOIN main.sessions s ON s.id = t.id"
            " WHERE s.started_at != t.started_at OR s.t_start != t.t_start ORDER BY t.id LIMIT 1").fetchone()
        if row is not None:
            raise errors.whack_data_conflict(
                f"回收站里的第 {row[0]} 次和现在的第 {row[0]} 次编号相同，却不是同一次（开始时间不同），不能恢复")
        clashes = live.execute(
            "SELECT COUNT(*) FROM trash.mole_events t JOIN main.mole_events m ON m.id = t.id"
            " WHERE m.session_id != t.session_id OR m.t_appear != t.t_appear").fetchone()[0]
        if clashes:
            raise errors.whack_data_conflict(f"回收站里有 {clashes} 条记录的编号已经被别的记录用了，不能恢复")
        homeless = [row[0] for row in live.execute(
            "SELECT DISTINCT t.session_id FROM trash.mole_events t"
            f" WHERE t.session_id NOT IN {_WHOLE}"
            " AND NOT EXISTS (SELECT 1 FROM main.sessions s WHERE s.id = t.session_id) ORDER BY t.session_id")]
        if homeless:
            which = "、".join(str(sid) for sid in homeless[:5]) + (" 等" if len(homeless) > 5 else "")
            raise errors.whack_data_conflict(
                f"这些记录属于第 {which} 次，而它现在不在记录里：请先恢复回收站里整场的那一条；"
                "如果整场已经彻底删除，这些记录就恢复不了了")

    def restore(self, name: str) -> tuple[dict[str, Any], tuple[int, int]]:
        """Brings an entry of the trash back into the database and removes it from the trash: the entry
        as it was, and the highest session and mole ids that came back. WHACK_DATA_CONFLICT when it does
        not fit what is there now; nothing is changed then."""
        folder = self._entry(name)
        with _failing("恢复记录"):
            info = self._info(folder)
            if info["problem"] is not None:
                raise errors.whack_data_conflict(info["problem"])
            with closing(sqlite3.connect(folder / DB_NAME)) as entry:
                entry.executescript(ENTRY_TABLES)  # one put there by hand may lack tables
            self.store.ensure_schema(create=True)
            with closing(self._live()) as live:
                live.execute("ATTACH DATABASE ? AS trash", (str(folder / DB_NAME),))
                try:
                    with _writing(live):
                        self._check(live)
                        columns = _shared(live, "sessions", "main", "trash")
                        live.execute(f"INSERT OR IGNORE INTO main.sessions ({columns}) SELECT {columns}"
                                     f" FROM trash.sessions WHERE id IN {_WHOLE}")
                        columns = _shared(live, "mole_events", "main", "trash")
                        live.execute(f"INSERT OR IGNORE INTO main.mole_events ({columns}) SELECT {columns}"
                                     " FROM trash.mole_events")
                        # The taps get new ids (nothing refers to them): the old ones may be taken by now
                        columns = _shared(live, "clicks", "main", "trash", skip=("id",))
                        live.execute(f"INSERT OR IGNORE INTO main.clicks ({columns}) SELECT {columns} FROM trash.clicks")
                        # The stretches this entry stood for count again; those the whole sessions had come back
                        live.execute("DELETE FROM main.purges WHERE trash = ?", (name,))
                        columns = _shared(live, "purges", "main", "trash", skip=("id",))
                        live.execute(
                            f"INSERT INTO main.purges ({columns}) SELECT {columns} FROM trash.purges t"
                            f" WHERE t.session_id IN {_WHOLE} AND NOT EXISTS (SELECT 1 FROM main.purges p"
                            " WHERE p.session_id = t.session_id AND p.t_from = t.t_from AND p.t_to = t.t_to)")
                        # OR IGNORE passes over a row that breaks a rule of the table: none may be lost so
                        missing = sum(live.execute(statement).fetchone()[0] for statement in (
                            f"SELECT COUNT(*) FROM trash.sessions t WHERE t.id IN {_WHOLE}"
                            " AND NOT EXISTS (SELECT 1 FROM main.sessions s WHERE s.id = t.id)",
                            "SELECT COUNT(*) FROM trash.mole_events t"
                            " WHERE NOT EXISTS (SELECT 1 FROM main.mole_events m WHERE m.id = t.id)",
                            "SELECT COUNT(*) FROM trash.clicks t WHERE NOT EXISTS"
                            " (SELECT 1 FROM main.clicks c WHERE c.mole_id = t.mole_id AND c.n = t.n)",
                        ))
                        if missing:
                            raise errors.whack_data_conflict(
                                f"有 {missing} 条记录放不回数据库（和现在的表对不上），没有恢复")
                        keep_ids(live)
                        top = tuple(live.execute(f"SELECT COALESCE(MAX(id), 0) FROM trash.{table}").fetchone()[0]
                                    for table in ("sessions", "mole_events"))
                except sqlite3.IntegrityError as exc:
                    logger.warning("the trash entry %s does not fit the database: %s", name, exc)
                    raise errors.whack_data_conflict("回收站里的这一条和现在的记录对不上，没有恢复") from exc
            # The rows are back; their keyframes follow, and the entry is done with
            left = 0
            keyframes = folder / KEYFRAME_DIR
            if keyframes.is_dir():
                for source in sorted(keyframes.iterdir()):
                    if source.is_dir() and source.name.isdigit():
                        left += _move_folder(source, self.directory / KEYFRAME_DIR / source.name)
            self._sizes.clear()
            if left:
                raise errors.AppError(
                    "STORAGE_ERROR", f"记录已经恢复，但有 {left} 张关键帧正被占用、没能移回：请稍后再点一次恢复")
            shutil.rmtree(folder)
            self._drop_empty_trash()
        logger.info("whack records brought back from %s: %d moles, %d taps", name, info["moles"], info["clicks"])
        return info, (top[0], top[1])

    # -- for good ------------------------------------------------------------------------------

    def discard(self, name: str | None = None) -> int:
        """Throws an entry of the trash away for good (None: all of them); how many went. A stretch it
        stood for stays out of the time spent tapping, now for good too."""
        folders = [self._entry(name)] if name is not None else self._folders()
        with _failing("彻底删除"):
            for folder in folders:
                keyframes = folder / KEYFRAME_DIR
                if keyframes.is_dir():
                    shutil.rmtree(keyframes)  # the pictures first: while its rows are there it is still listed
                shutil.rmtree(folder)
                if self.store.ensure_schema():
                    with closing(self._live()) as live:
                        live.execute("UPDATE purges SET trash = NULL WHERE trash = ?", (folder.name,))
                logger.info("the trash entry %s is gone for good", folder.name)
            self._drop_empty_trash()
        return len(folders)
