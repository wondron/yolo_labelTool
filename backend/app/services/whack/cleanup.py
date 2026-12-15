"""数据管理：把记录从 whack.db 移出，以及把它们移回。

移出的内容不会被丢弃。它进入回收站，每次一个条目：

    <data>/trash/<name>/whack.db      这些行，存放在与它们离开时类似的表中，以及哪些场次是整个移出的
    <data>/trash/<name>/keyframes/    它们的关键帧，在它们原来的路径下
    <data>/trash/<name>/info.json     请求了什么以及结果有多少，供页面使用

并一直留在那里，直到被移回（restore）或被彻底丢弃（discard）：只有后者才会释放
空间。

可以请求三种内容：按 id 指定的场次、全部，或一段时间，即在这段时间内
首次出现的地鼠以及落在它们身上的点击（那段时间里读到的余额，即余额曲线的点，也随着走）。
一天中的某个时刻通过场次的 started_at 和 t_start
换算成场次时钟上的时刻；在其场次开始时就已经在场上的地鼠归到
场次开始时，与统计时间线上一样。被一段时间弄得一只地鼠都不剩的场次
整个移出；仍保留一些地鼠的场次会把这段时间记入 purges，并且它不再计入
点击所用的时间（见 store.py）。

崩溃不会丢失任何东西：这些行在从这里删除之前，先被复制进条目并在那里提交，
关键帧最后移动。其行仍在数据库中的条目（崩溃发生在
中间）没有害处，因为移回时会跳过已有的内容。info.json 总是可以重新生成。

这些操作一次只运行一个，并且在场次进行期间既不移出也不移回：
两者都由引擎负责。

另外可以只删关键帧（drop_keyframes）：记录全部留着，只是不再带图片。这个不进回收站，删了就没了；
写入线程先不再为这几场存关键帧（刚结束的那一场还会交出迟到的结果），数据库里指向这些图片的路径再清空，
图片最后删，所以中途出错最多剩下几张没删的图片，不会有指向不存在图片的记录。正在进行的那一场的关键帧
不能删，别的场次在点击时也可以删（由引擎负责）。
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
SCOPE_UNKNOWN = "unknown"  # 没有人为它写 info.json 的条目
MAX_LISTED = 100_000  # 页面上的场次
# 一个条目的数据库：whack.db 的各个表，以及其中哪些场次是整个移出的 (1)，或只失去了部分
# 地鼠 (0)。不在 `taken` 中的场次（手工放进去的条目）按整个计。
ENTRY_TABLES = TABLES + """
CREATE TABLE IF NOT EXISTS taken (
    session_id INTEGER PRIMARY KEY,
    whole INTEGER NOT NULL CHECK (whole IN (0, 1))
);
"""
# 一个计划要移出的地鼠，从 temp.picked 读取：其中某个场次里首次出现时间落在其
# 范围内的那些（NULL：不设边界）。{m} 是 mole_events 的表名或别名；随机奖励
# （bonus_events）也有 session_id 和 t_appear，按同样的规则随着走。
_PICKED = ("EXISTS (SELECT 1 FROM temp.picked p WHERE p.session_id = {m}.session_id"
           " AND (p.low IS NULL OR {m}.t_appear >= p.low) AND (p.high IS NULL OR {m}.t_appear < p.high))")
# 余额曲线的点（balance_samples）按读到它的时间随着走：场次整个移出时全部，只移出一段时间时落在那一段里的。
# {m} 是 balance_samples 的表名或别名。
_SAMPLED = ("EXISTS (SELECT 1 FROM temp.picked p WHERE p.session_id = {m}.session_id"
            " AND (p.low IS NULL OR {m}.t >= p.low) AND (p.high IS NULL OR {m}.t < p.high))")
_WHOLE = ("(SELECT s.id FROM trash.sessions s LEFT JOIN trash.taken t ON t.session_id = s.id"
          " WHERE COALESCE(t.whole, 1) = 1)")
_SESSIONS = (
    "SELECT s.id, s.started_at, s.t_start, s.t_end,"
    " (SELECT MAX(m.t_decided) FROM mole_events m WHERE m.session_id = s.id) AS last,"
    " (SELECT COUNT(*) FROM mole_events m WHERE m.session_id = s.id) AS moles"
    " FROM sessions s ORDER BY s.id"
)
_KEYFRAME_PATH = re.compile(rf"^{KEYFRAME_DIR}/(\d{{1,12}})/(\d{{1,12}}_(?:appear|last|effect)\.jpg)$")
_MOVE_TRIES = 3  # 有人正在读取的图片无法移动：稍后再试


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat(timespec="seconds")


# -- 要移出的内容 ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Selection:
    """要移出的内容：按 id 指定的场次、从 `start` 到 `end` 之前首次出现的地鼠（任一端都可
    不设），或全部。"""

    scope: str
    session_ids: tuple[int, ...] = ()
    start: datetime | None = None
    end: datetime | None = None


def selection(scope: str, *, session_ids: Iterable[int] = (), start: datetime | None = None,
              end: datetime | None = None) -> Selection:
    """一个合理的选择，否则 VALIDATION_ERROR。不带时区的时刻按本地时间。"""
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
    """一个选择会从一个场次中移出的内容。"""

    session_id: int
    started_at: str
    whole: bool  # 场次随它的地鼠一起移出
    low: float | None  # 场次的时钟：首次出现在 [low, high) 内的地鼠被移出；None：不设边界
    high: float | None
    moles: int
    clicks: int
    keyframes: int  # 按数据库统计，那些地鼠有多少张图片
    seconds: float  # 仍然计入的时间中有多少随它们一起移出
    cuts: tuple[tuple[float, float], ...]  # 保留下来的场次：要写入 purges 的时间段


def _count(connection: sqlite3.Connection, session_id: int, low: float | None, high: float | None) -> tuple[int, int, int]:
    """一个场次中首次出现在 [low, high) 内的地鼠：数量、它们的点击和它们的图片。"""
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
    """`picked` 会从每个场次中移出的内容，按数据库当前的样子。它不动的场次（以及
    不存在对应场次的 id）不在其中。"""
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
                continue  # 无法知道它是什么时候的：只能按它的 id 整个移出
            if picked.start is not None:
                low = t_start + (picked.start - started).total_seconds()
            if picked.end is not None:
                high = t_start + (picked.end - started).total_seconds()
            if high is not None and high <= t_start:
                continue  # 这一段在开始之前就结束了
            if low is not None and low <= t_start:
                low = None  # 从它最开始起：也包括它开始时已经在场上的地鼠
        moles, clicks, keyframes = _count(connection, sid, low, high)
        whole = True
        if picked.scope == "range":
            # 没有地鼠的场次，当它的开始时间在这一段内时也算在这一段内
            if moles == 0 and not (row["moles"] == 0 and low is None):
                continue
            whole = moles == row["moles"]
        duration = duration_of(row)
        still = kept(duration, cuts.get(sid, ()))  # 到目前为止计入的内容，从它开始起的秒数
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
    """用数字表示的计划，供页面在移出任何内容之前显示。"""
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
    """作为表（temp.picked）的计划，此连接的语句可以读取它。"""
    connection.execute("CREATE TEMP TABLE picked (session_id INTEGER PRIMARY KEY, whole INTEGER NOT NULL,"
                       " low REAL, high REAL)")
    connection.executemany("INSERT INTO temp.picked VALUES (?, ?, ?, ?)",
                           [(part.session_id, int(part.whole), part.low, part.high) for part in parts])


# -- 数据库和文件 ---------------------------------------------------------------------------


@contextmanager
def _failing(what: str) -> Iterator[None]:
    """执行 `what` 时数据库或文件出的问题，转换为服务的错误。"""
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
    """从一开始就持有数据库写锁的一个事务：要么全部完成，要么全不做。"""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def _shared(connection: sqlite3.Connection, table: str, one: str, other: str, *, skip: tuple[str, ...] = ()) -> str:
    """`table` 在两个数据库中都有的列（条目可能比这个版本旧），用于指名这些列的
    INSERT。"""
    def columns(schema: str) -> list[str]:
        return [row[1] for row in connection.execute(f"PRAGMA {schema}.table_info({table})")]

    theirs = set(columns(other))
    return ", ".join(name for name in columns(one) if name in theirs and name not in skip)


def _scan(folder: Path) -> tuple[int, int]:
    """一个文件夹下的文件及其字节数（文件夹不存在时没有）。"""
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


def _empty(folder: Path) -> tuple[int, int, int]:
    """删掉一个文件夹里的文件，再删掉这个文件夹（还有删不掉的东西时留着它）：删掉的张数、它们的字节数，
    以及有人正在读、删不掉的张数。文件夹不存在时都是 0。"""
    try:
        with os.scandir(folder) as entries:
            names = [entry.name for entry in entries if entry.is_file(follow_symlinks=False)]
    except FileNotFoundError:
        return 0, 0, 0
    removed = size = left = 0
    for name in names:
        path = folder / name
        for attempt in range(_MOVE_TRIES):
            try:
                bytes_ = path.stat().st_size
                os.remove(path)
            except FileNotFoundError:
                break  # 别处刚删掉了
            except OSError as exc:
                if attempt + 1 == _MOVE_TRIES:
                    logger.warning("%s stays where it is: %s", path, exc)
                    left += 1
                else:
                    time.sleep(0.05)
            else:
                removed, size = removed + 1, size + bytes_
                break
    try:
        folder.rmdir()
    except OSError:
        pass  # 还有删不掉的文件
    return removed, size, left


def _move_file(source: Path, target: Path) -> int:
    """把一个文件移入一个已存在的文件夹；无法移动时为 1（没有这个文件时也为 0）。"""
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
    """把一个文件夹的文件移入另一个文件夹（后者尚不存在时立即完成）；无法
    移动的数量。"""
    if not source.is_dir():
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        try:
            os.rename(source, target)
            return 0
        except OSError:
            pass  # 它的某个文件在某处被打开着：那就逐个移动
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
    """info.json 是否不是能交给页面的内容。"""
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
        # session → (它的关键帧文件夹最后变化的时间、它的文件、它们的字节数)
        self._sizes: dict[int, tuple[int, int, int]] = {}
        # 回收站里的内容保留它们的 id：新记录要越过这些 id，否则它无法恢复
        store.id_floor = self.highest_ids

    def _live(self) -> sqlite3.Connection:
        """到 whack.db 的连接，在被告知时提交。"""
        connection = sqlite3.connect(self.store.path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    # -- 回收站 ----------------------------------------------------------------------------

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
            pass  # 非空，或不存在

    def highest_ids(self) -> tuple[int, int, int]:
        """回收站中最大的场次 id、地鼠 id 和随机奖励 id。"""
        session = mole = bonus = 0
        for folder in self._folders():
            try:
                with closing(sqlite3.connect(folder / DB_NAME)) as entry:
                    session = max(session, entry.execute("SELECT COALESCE(MAX(id), 0) FROM sessions").fetchone()[0])
                    mole = max(mole, entry.execute("SELECT COALESCE(MAX(id), 0) FROM mole_events").fetchone()[0])
                    # 有随机奖励记录之前移出的条目没有这张表
                    if entry.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'bonus_events'"
                                     ).fetchone() is not None:
                        bonus = max(bonus, entry.execute("SELECT COALESCE(MAX(id), 0) FROM bonus_events").fetchone()[0])
            except sqlite3.Error as exc:
                logger.warning("the trash entry %s cannot be read: %s", folder.name, exc)
        return session, mole, bonus

    def _describe(self, folder: Path, *, scope: str = SCOPE_UNKNOWN, start: datetime | None = None,
                  end: datetime | None = None, created_at: str | None = None, left_behind: int = 0) -> dict[str, Any]:
        """页面读取的一个条目，根据其中的内容统计。"""
        with closing(sqlite3.connect(folder / DB_NAME)) as entry:
            entry.executescript(ENTRY_TABLES)  # 手工放进去的可能缺少表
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
            if first is None:  # 没有地鼠的场次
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
        """页面读取的一个条目：它的 info.json，缺失或损坏时重新生成。"""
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
        """回收站里的内容，最新的在前。"""
        return sorted((self._info(folder) for folder in self._folders()),
                      key=lambda info: (info["created_at"], info["name"]), reverse=True)

    # -- 页面显示的内容 -------------------------------------------------------------------

    def _keyframes_of(self, session_id: int) -> tuple[int, int]:
        """一个场次的图片及其字节数；只在它的文件夹变化时重新统计。"""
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
        """各个场次（最新的在前）及每个在磁盘上占用的空间、全部内容的总量，以及回收站。"""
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
        """`picked` 会移出的内容，用数字表示。"""
        if not self.store.ensure_schema():
            return summary([])
        with _failing("查看要清理的记录"), closing(self._live()) as live:
            return summary(plan(live, picked))

    # -- 移出 ---------------------------------------------------------------------------

    def _copy(self, folder: Path, parts: list[Part]) -> tuple[int, int, int, int, int, int]:
        """把计划要移出的内容复制到条目的数据库并在那里提交：要从 whack.db 离开的
        点击、地鼠、随机奖励、余额曲线的点、purges 和场次。"""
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
            columns = _shared(entry, "bonus_events", "main", "live")
            bonuses = entry.execute(f"INSERT INTO main.bonus_events ({columns}) SELECT {columns}"
                                    f" FROM live.bonus_events b WHERE {_PICKED.format(m='b')}").rowcount
            columns = _shared(entry, "balance_samples", "main", "live")
            samples = entry.execute(f"INSERT INTO main.balance_samples ({columns}) SELECT {columns}"
                                    f" FROM live.balance_samples b WHERE {_SAMPLED.format(m='b')}").rowcount
            columns = _shared(entry, "purges", "main", "live")
            purges = entry.execute(f"INSERT INTO main.purges ({columns}) SELECT {columns} FROM live.purges"
                                   f" WHERE session_id IN {whole}").rowcount
            sessions = entry.execute(f"SELECT COUNT(*) FROM main.sessions WHERE id IN {whole}").fetchone()[0]
            entry.execute("COMMIT")
        return clicks, moles, bonuses, samples, purges, sessions

    def _move_out(self, folder: Path, parts: list[Part]) -> int:
        """被移出内容的关键帧随之进入条目；无法移动的数量。"""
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
        """把这些行占用的空间归还给磁盘。没有任何东西依赖它。"""
        try:
            with closing(sqlite3.connect(self.store.path, timeout=5.0, isolation_level=None)) as connection:
                connection.execute("VACUUM")
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            logger.info("whack.db was not compacted: %s", exc)

    def purge(self, picked: Selection) -> dict[str, Any]:
        """把 `picked` 要求的内容从数据库移出，放入回收站的一个新条目：该条目，按
        页面读取的样子。它要求的内容都不存在时为 VALIDATION_ERROR。"""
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
                    copied = self._copy(folder, parts)  # 在任何东西离开之前，先确保已在回收站里
                    keep_ids(live)
                    whole = "(SELECT session_id FROM temp.picked WHERE whole = 1)"
                    deleted = (
                        live.execute("DELETE FROM clicks WHERE mole_id IN (SELECT m.id FROM mole_events m"
                                     f" WHERE {_PICKED.format(m='m')})").rowcount,
                        live.execute(f"DELETE FROM mole_events WHERE {_PICKED.format(m='mole_events')}").rowcount,
                        live.execute(f"DELETE FROM bonus_events WHERE {_PICKED.format(m='bonus_events')}").rowcount,
                        live.execute("DELETE FROM balance_samples"
                                     f" WHERE {_SAMPLED.format(m='balance_samples')}").rowcount,
                        live.execute(f"DELETE FROM purges WHERE session_id IN {whole}").rowcount,
                        live.execute(f"DELETE FROM sessions WHERE id IN {whole}").rowcount,
                    )
                    if deleted != copied:
                        raise errors.internal_error(
                            f"purge: copied {copied} (taps, moles, bonuses, balances, purges, sessions)"
                            f" but would delete {deleted}")
                    now = _now()
                    live.executemany(
                        "INSERT INTO purges (session_id, t_from, t_to, trash, created_at) VALUES (?, ?, ?, ?, ?)",
                        [(part.session_id, low, high, folder.name, now) for part in parts for low, high in part.cuts])
                taken = True
            finally:
                if not taken:
                    shutil.rmtree(folder, ignore_errors=True)
                    self._drop_empty_trash()
            # 这些行只在回收站里，别处都没有：接下来只是整理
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

    # -- 恢复 ------------------------------------------------------------------------

    @staticmethod
    def _check(live: sqlite3.Connection) -> None:
        """以 `trash` 附加的条目无法放回数据库时为 WHACK_DATA_CONFLICT。"""
        row = live.execute(
            "SELECT t.id FROM trash.sessions t JOIN main.sessions s ON s.id = t.id"
            " WHERE s.started_at != t.started_at OR s.t_start != t.t_start ORDER BY t.id LIMIT 1").fetchone()
        if row is not None:
            raise errors.whack_data_conflict(
                f"回收站里的第 {row[0]} 次和现在的第 {row[0]} 次编号相同，却不是同一次（开始时间不同），不能恢复")
        clashes = sum(live.execute(
            f"SELECT COUNT(*) FROM trash.{table} t JOIN main.{table} m ON m.id = t.id"
            " WHERE m.session_id != t.session_id OR m.t_appear != t.t_appear").fetchone()[0]
            for table in ("mole_events", "bonus_events"))
        if clashes:
            raise errors.whack_data_conflict(f"回收站里有 {clashes} 条记录的编号已经被别的记录用了，不能恢复")
        homeless = [row[0] for row in live.execute(
            "SELECT session_id FROM (SELECT session_id FROM trash.mole_events"
            " UNION SELECT session_id FROM trash.bonus_events) t"
            f" WHERE t.session_id NOT IN {_WHOLE}"
            " AND NOT EXISTS (SELECT 1 FROM main.sessions s WHERE s.id = t.session_id) ORDER BY t.session_id")]
        if homeless:
            which = "、".join(str(sid) for sid in homeless[:5]) + (" 等" if len(homeless) > 5 else "")
            raise errors.whack_data_conflict(
                f"这些记录属于第 {which} 次，而它现在不在记录里：请先恢复回收站里整场的那一条；"
                "如果整场已经彻底删除，这些记录就恢复不了了")

    def restore(self, name: str) -> tuple[dict[str, Any], tuple[int, int, int]]:
        """把回收站的一个条目放回数据库，并从回收站中移除它：条目
        原来的样子，以及恢复回来的最大场次 id、地鼠 id 和随机奖励 id。它与现在已有的内容
        不匹配时为 WHACK_DATA_CONFLICT；那时什么都不改。"""
        folder = self._entry(name)
        with _failing("恢复记录"):
            info = self._info(folder)
            if info["problem"] is not None:
                raise errors.whack_data_conflict(info["problem"])
            with closing(sqlite3.connect(folder / DB_NAME)) as entry:
                entry.executescript(ENTRY_TABLES)  # 手工放进去的可能缺少表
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
                        # 点击会得到新的 id（没有任何东西引用它们）：旧的 id 现在可能已被占用
                        columns = _shared(live, "clicks", "main", "trash", skip=("id",))
                        live.execute(f"INSERT OR IGNORE INTO main.clicks ({columns}) SELECT {columns} FROM trash.clicks")
                        columns = _shared(live, "bonus_events", "main", "trash")
                        live.execute(f"INSERT OR IGNORE INTO main.bonus_events ({columns}) SELECT {columns}"
                                     " FROM trash.bonus_events")
                        columns = _shared(live, "balance_samples", "main", "trash")
                        live.execute(f"INSERT OR IGNORE INTO main.balance_samples ({columns}) SELECT {columns}"
                                     " FROM trash.balance_samples")
                        # 这个条目所代表的时间段重新计入；整个场次的那些已随之恢复
                        live.execute("DELETE FROM main.purges WHERE trash = ?", (name,))
                        columns = _shared(live, "purges", "main", "trash", skip=("id",))
                        live.execute(
                            f"INSERT INTO main.purges ({columns}) SELECT {columns} FROM trash.purges t"
                            f" WHERE t.session_id IN {_WHOLE} AND NOT EXISTS (SELECT 1 FROM main.purges p"
                            " WHERE p.session_id = t.session_id AND p.t_from = t.t_from AND p.t_to = t.t_to)")
                        # OR IGNORE 会跳过违反表规则的行：不能这样丢掉任何一行
                        missing = sum(live.execute(statement).fetchone()[0] for statement in (
                            f"SELECT COUNT(*) FROM trash.sessions t WHERE t.id IN {_WHOLE}"
                            " AND NOT EXISTS (SELECT 1 FROM main.sessions s WHERE s.id = t.id)",
                            "SELECT COUNT(*) FROM trash.mole_events t"
                            " WHERE NOT EXISTS (SELECT 1 FROM main.mole_events m WHERE m.id = t.id)",
                            "SELECT COUNT(*) FROM trash.clicks t WHERE NOT EXISTS"
                            " (SELECT 1 FROM main.clicks c WHERE c.mole_id = t.mole_id AND c.n = t.n)",
                            "SELECT COUNT(*) FROM trash.bonus_events t"
                            " WHERE NOT EXISTS (SELECT 1 FROM main.bonus_events b WHERE b.id = t.id)",
                            "SELECT COUNT(*) FROM trash.balance_samples t WHERE NOT EXISTS"
                            " (SELECT 1 FROM main.balance_samples b WHERE b.session_id = t.session_id AND b.t = t.t)",
                        ))
                        if missing:
                            raise errors.whack_data_conflict(
                                f"有 {missing} 条记录放不回数据库（和现在的表对不上），没有恢复")
                        keep_ids(live)
                        top = tuple(live.execute(f"SELECT COALESCE(MAX(id), 0) FROM trash.{table}").fetchone()[0]
                                    for table in ("sessions", "mole_events", "bonus_events"))
                except sqlite3.IntegrityError as exc:
                    logger.warning("the trash entry %s does not fit the database: %s", name, exc)
                    raise errors.whack_data_conflict("回收站里的这一条和现在的记录对不上，没有恢复") from exc
            # 这些行已恢复；它们的关键帧随之恢复，条目就此处理完毕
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
        return info, (top[0], top[1], top[2])

    # -- 彻底删除 ------------------------------------------------------------------------------

    def discard(self, name: str | None = None) -> int:
        """彻底丢弃回收站的一个条目（None：全部）；丢弃了多少个。它所代表的时间段
        继续不计入点击所用的时间，现在也是永久的。"""
        folders = [self._entry(name)] if name is not None else self._folders()
        with _failing("彻底删除"):
            for folder in folders:
                keyframes = folder / KEYFRAME_DIR
                if keyframes.is_dir():
                    shutil.rmtree(keyframes)  # 先删图片：只要它的行还在，它仍会被列出
                shutil.rmtree(folder)
                if self.store.ensure_schema():
                    with closing(self._live()) as live:
                        live.execute("UPDATE purges SET trash = NULL WHERE trash = ?", (folder.name,))
                logger.info("the trash entry %s is gone for good", folder.name)
            self._drop_empty_trash()
        return len(folders)

    # -- 只删关键帧 ----------------------------------------------------------------------------

    def drop_keyframes(self, session_ids: Iterable[int]) -> dict[str, Any]:
        """彻底删除这些场次的关键帧，记录本身不动，也不进回收站。不存在的场次（包括还没开始的）不管，回收站里的
        图片不动。先让写入线程不再为它们存关键帧（刚结束的那一场还会交出迟到的结果：在等奖励的大怪；没有可删
        的也照样标记，要的就是这几次没有关键帧），等已经交出的写完，再在一个事务里清空数据库中指向它们的路径，
        最后删掉每个场次关键帧文件夹里的文件（库里没记着的也删）：删完不会又冒出新的，也不会有记录指向删掉的
        图片。返回真的删了东西的场次、不再带关键帧的动物数、删掉的张数和字节数，以及有人正在读、没删掉的张数
        （它们留在原处，再删一次就行）。这些场次都没有关键帧时为 VALIDATION_ERROR，已经交出的迟迟写不完时为
        WHACK_BUSY。"""
        wanted = set(session_ids)
        nothing = errors.validation_error("选中的场次没有关键帧，没有可以删的")
        if not wanted or not self.store.ensure_schema():
            raise nothing
        with _failing("删除关键帧"):
            with closing(self._live()) as live:
                ids = sorted(wanted.intersection(row[0] for row in live.execute("SELECT id FROM sessions")))
        if not ids:
            raise nothing
        self.store.forget_keyframes(ids)
        if not self.store.flush():
            raise errors.whack_busy("还有记录没写完，请稍后再试")
        with _failing("删除关键帧"):
            with closing(self._live()) as live, _writing(live):
                live.execute("CREATE TEMP TABLE wanted (session_id INTEGER PRIMARY KEY)")
                live.executemany("INSERT INTO temp.wanted VALUES (?)", [(sid,) for sid in ids])
                kept = ("session_id IN (SELECT session_id FROM temp.wanted) AND (keyframe_appear IS NOT NULL"
                        " OR keyframe_last IS NOT NULL OR keyframe_effect IS NOT NULL)")
                touched = {row[0] for row in live.execute(f"SELECT DISTINCT session_id FROM mole_events WHERE {kept}")}
                moles = live.execute("UPDATE mole_events SET keyframe_appear = NULL, keyframe_last = NULL,"
                                     f" keyframe_effect = NULL WHERE {kept}").rowcount
            # 路径已经清空：接下来只是删文件
            removed = size = left = 0
            for sid in ids:
                gone, freed, stuck = _empty(self.directory / KEYFRAME_DIR / str(sid))
                self._sizes.pop(sid, None)
                removed, size, left = removed + gone, size + freed, left + stuck
                if gone or stuck:
                    touched.add(sid)
        if not moles and not removed and not left:
            raise nothing
        done = {"session_ids": sorted(touched), "moles": moles, "keyframes": removed, "bytes": size, "left_behind": left}
        logger.info("the keyframes of sessions %s are gone for good: %d pictures, %d bytes, %d moles without them"
                    " now, %d left behind", done["session_ids"], removed, size, moles, left)
        return done
