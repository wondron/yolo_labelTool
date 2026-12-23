"""whack.db：场次、每只地鼠及其结果（mole_events），以及落在它身上的每次点击（clicks）。
场次进行中读到的余额隔一会儿存一笔（balance_samples）：每一场的余额曲线从它来，每一场的盈亏（最后一笔 − 第一笔）也是。

我们打掉的（打掉）和被抢的（被抢）都是结果 killed，由 effect_role 区分（kill_self /
kill_other）；escaped 是超时（超时）。下面的读取按这四种结果来表述。

一个写入线程独占写入连接：循环通过队列交出记录，从不
等待磁盘。关键帧（JPEG，在数据库旁边）由同一个线程写入。循环说要拿去标注的动物（记成不确定、原因在设置里选了的），
它的原始画面（不带框：第一帧没看到它的那一张、确认出现时的那一张，带特效的再加特效那一张）在提交之后也由这个线程
交给 uncertain_sink，放进保存位置（app.services.keep_uncertain_frames）。
读取方（统计接口）打开自己的连接；WAL 使它们可以在写入的同时读取。

每个 t_* 都是记录它的后端进程的 time.perf_counter() 秒：在一个场次内可比较
（sessions.t_start 在同一个时钟上），跨重启则不可比较。started_at 说明是什么时候，供人阅读。
Id 在这里分配，在写入行之前，因此关键帧可以带上它的地鼠的 id。

小怪记录在一个洞中（slot 0, 1 …），大怪记录在一个大怪位置中（slot -1, -2 …）：
一条记录的种类是跟踪器当时对它的判断，与各类别现在的作用无关。

记录可以再次被移出（数据管理，cleanup.py）。从一个仍然保留的场次中移出的一段时间
会记入 purges，这里的读取会把它从点击所用的时间中排除，因此每分钟的比率保持
正确。Id 永远不会重复分配（meta 保存最大的那些）：被移出的内容可以带着它原来的
id 回来，它的关键帧永远不会与之后记录的关键帧冲突。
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
from app.services.whack.config import SMALL_PAYOUTS, small_payout
from app.services.whack.dayline import Played
from app.services.whack.tracker import Box, Click, Settled

logger = logging.getLogger("whack.store")

DB_NAME = "whack.db"
KEYFRAME_DIR = "keyframes"
KEYFRAME_NAME = re.compile(r"^\d{1,12}_(appear|last|effect)\.jpg$")
# 页面所称的结果 → mole_events 中的 (outcome, effect_role)
RESULTS: dict[str, tuple[str, str | None]] = {
    "killed": (MoleOutcome.KILLED.value, "kill_self"),
    "stolen": (MoleOutcome.KILLED.value, "kill_other"),
    "escaped": (MoleOutcome.ESCAPED.value, None),
    "uncertain": (MoleOutcome.UNCERTAIN.value, None),
}
_BATCH = 200

KIND_SMALL = "small"  # 小怪：一个洞
KIND_BOSS = "boss"  # 大怪：一个大怪位置
TREND_AXES = ("timeline", "hour")
# 时间线把每个场次从场次开始起切成相同宽度的片段。不指定时它
# 取这些值中能使整个范围保持在 AUTO_PIECES 个片段以内的最小值；超过时，每个场次一个片段。
NICE_PIECES_S = (60, 120, 300, 600, 900, 1800, 3600, 7200, 14400)
AUTO_PIECES = 30
MAX_PIECES = 1000
# 场次的最后一个片段若短于宽度的这个比例，就并入前一个片段：几秒钟
# 会让一两只地鼠算出一个每分钟速率
TAIL_SHARE = 1 / 3
# 余额曲线最多给页面这么多个点：更密的按时间分段，每段留下头、尾、最低和最高（涨跌的尖不会被抹掉）
CURVE_POINTS = 800
# 余额曲线下面的倍率最多给页面这么多段（连着用同一档点的算一段）：更多时按时间分格，每格算作点得最多的那一档
CURVE_STAKES = 1200
# 当日线认号（played_since）最多往回看这么多场：一天打不了这么多场
PLAYED_SESSIONS = 500
CURVE_SAMPLES = "samples"  # 曲线来自 balance_samples
CURVE_CLICKS = "clicks"  # 有这张表之前的场次：来自每一下点击前读到的余额（clicks.balance）
# mole_events 的条件：开始点击以后才认出的。开始时已经在场、被我们打掉的也计入，但它从出现到第一下、到被
# 打掉的时间里有一段还没开始点，这两个时间不算它
_SINCE_START = "t_confirm >= (SELECT s.t_start FROM sessions s WHERE s.id = mole_events.session_id)"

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
    reward INTEGER,                      -- 大怪：结算页上读到的赢得的金币（龙头加上结算页上的三块宝藏）；NULL：没有结算页，或没读出来
    reward_stake INTEGER,                -- 大怪：打倒它时的倍率；NULL：没读到
    payout REAL,                         -- 大怪：倍数 = reward ÷ reward_stake；reward 为空而它有值：按默认倍数记的
                                         -- （小怪的倍数固定，不存：读的时候按 config.SMALL_PAYOUTS 给出）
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
    key TEXT PRIMARY KEY,                -- last_session, last_mole, last_bonus: the highest ids ever handed out
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bonus_events (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    class_name TEXT NOT NULL,            -- 随机奖励的类别：钥匙奖励
    t_appear REAL NOT NULL,              -- 第一次被认出的那一帧（场次的时钟）
    stake INTEGER,                       -- 它来的时候的倍率；NULL：没读到
    reward INTEGER,                      -- 宝库开出的金币（结算牌子上读到的）；NULL：还没读到，或没读出来
    payout REAL,                         -- 倍数 = reward ÷ stake；NULL：算不出来
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bonus_events_by_session ON bonus_events (session_id, t_appear);
CREATE TABLE IF NOT EXISTS balance_samples (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t REAL NOT NULL,                     -- 读到它的那一帧（场次的时钟）
    balance INTEGER NOT NULL CHECK (balance >= 0),  -- 余额：那一帧确认的金币数
    PRIMARY KEY (session_id, t)
) WITHOUT ROWID;
"""
SCHEMA = "PRAGMA journal_mode = WAL;" + TABLES
# 在最早的数据库写出之后才出现的列：缺少某列的表会补上它
ADDED_COLUMNS = (("clicks", "stake", "INTEGER"), ("clicks", "balance", "INTEGER"),
                 ("mole_events", "reward", "INTEGER"), ("mole_events", "reward_stake", "INTEGER"),
                 ("mole_events", "payout", "REAL"))
# meta key → 它记录其 id 的表
ID_KEYS = (("last_session", "sessions"), ("last_mole", "mole_events"), ("last_bonus", "bonus_events"))


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def add_columns(connection: sqlite3.Connection) -> None:
    """旧版本写出的数据库会补上之后出现的列（ADDED_COLUMNS）；已有的行
    在这些列中没有内容。"""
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
    stake: int | None = None  # 我们打掉的大怪：打倒它时的倍率
    payout: float | None = None  # 没有结算页的大怪：按默认倍数记的倍数
    to_label: bool = False  # 它的原始画面交给 uncertain_sink，放进保存位置去标注


@dataclass(frozen=True, slots=True)
class SessionClock:
    """一个场次的开始：它的 t_* 从哪里算起。"""

    session_id: int
    started_at: str  # sessions.started_at：本地时间，ISO 8601
    t_start: float


@dataclass(frozen=True, slots=True)
class UncertainShots:
    """一只记成不确定的动物的原始画面（不带框），交给 uncertain_sink。"""

    session: SessionClock
    # (场次时钟上的时间, BGR 画面)：第一帧没看到它时（有的话）、确认出现时、特效（有的话）
    shots: tuple[tuple[float, np.ndarray], ...]


@dataclass(frozen=True, slots=True)
class UncertainKeyframe:
    """数据库里一只记成不确定的动物「确认出现时」的关键帧（这一张没有画框）。"""

    session: SessionClock
    mole_id: int
    t: float  # t_confirm
    path: Path
    reason: str | None = None  # 为什么记成不确定（mole_events.reason）


@dataclass(frozen=True, slots=True)
class _Reward:
    """一只大怪的结算页读完了：它赢了多少，以及由此得出的倍数。"""

    mole_id: int
    amount: int
    stake: int | None
    payout: float | None


@dataclass(frozen=True, slots=True)
class _Bonus:
    """一次随机奖励（钥匙）：它来的时候的倍率；宝库开出多少之后补上（_BonusReward）。"""

    bonus_id: int
    session_id: int
    class_name: str
    t_appear: float
    stake: int | None
    created_at: str


@dataclass(frozen=True, slots=True)
class _BonusReward:
    """一次随机奖励的宝库开奖读完了：开出多少金币，以及由此得出的倍数。"""

    bonus_id: int
    amount: int
    payout: float | None


@dataclass(frozen=True, slots=True)
class _Balance:
    """场次进行中某一帧确认的余额。"""

    session_id: int
    t: float
    balance: int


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


# -- 预期 -----------------------------------------------------------------------------

# 某类型最近被打掉的那些说明下一只要多少次点击。在录制的游戏中，它们的中位数
# 偏差小到与全部的中位数一样（30 到 50 个时略小，10 个时更大），并且一半的
# 下一只落在它们的四分位数之间，十分之九低于它们的第九十分位数
FORECAST_WINDOW = 30
FORECAST_MIN = 5  # 样本少于这个数说明不了什么
# 窗口是否与它之前的不同：最多取窗口之前这么多样本，
# 每边至少 TREND_MIN 个，并且只有当偶然本身产生这么明显的偏移的频率低于 TREND_P 时
# （百分之一：同时查看十几个类型，二十分之一会隔一次就误报一次）
TREND_BEFORE = 90
TREND_MIN = 10
TREND_P = 0.01


def rank_shift(after: Sequence[float], before: Sequence[float]) -> tuple[float, float] | None:
    """`after` 是否比 `before` 更高或更低，按秩判断（Mann–Whitney U 检验，修正并列，
    正态近似）：差多少，-1 … 1（`after` 的那个更大的配对比例，
    减去它更小的配对比例），以及双侧 p 值。任一方为空时为 None。"""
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
        # 相等的值共享秩 start + 1 … end 的平均值
        rank_sum += (start + 1 + end) / 2 * sum(1 for index in range(start, end) if pooled[index][1] == 0)
        ties += (end - start) ** 3 - (end - start)
        start = end
    u = rank_sum - n1 * (n1 + 1) / 2
    variance = n1 * n2 / 12 * (total + 1 - ties / (total * (total - 1)))
    if variance <= 0:  # 所有值都相同
        return 0.0, 1.0
    z = max(0.0, abs(u - n1 * n2 / 2) - 0.5) / math.sqrt(variance)
    return 2 * u / (n1 * n2) - 1, math.erfc(z / math.sqrt(2))


def forecast(samples: Sequence[int]) -> dict[str, Any] | None:
    """根据某类型被打掉的那些所用的点击数（最旧的在前），下一只要多少次点击：最近
    FORECAST_WINDOW 个的中位数（expected）、它们中间的一半（low … high），以及十分之九
    低于的值（p90）。trend：它们是否比之前的那些用了更多（up）或更少（down）的点击，
    或都不是（flat）；太少而无法判断时为 None。None：样本太少，无法预测。"""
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


# -- 随时间 --------------------------------------------------------------------------------


def payout_stats(read: Sequence[float], assumed: Sequence[float]) -> dict[str, Any] | None:
    """一类的倍数：算进来的只数、其中从牌子上读出来的只数、按默认倍数记而没算进来的只数，以及平均、中位数和
    范围。read 是从牌子上读出来的（结算页上的，白熊、龙龟头像旁的「白熊龙龟结算」），assumed 是按默认或固定
    倍数记的（模型还不认识「白熊龙龟结算」时的白熊、龙龟；小怪全是）。有读出来的就只算读出来的：默认的只是
    个估计，混进去就看不出实际的倍数了。一只都没有时为 None。"""
    values = read or assumed
    if not values:
        return None
    return {
        "samples": len(values), "read": len(read), "left_out": len(assumed) if read else 0,
        "mean": round(statistics.fmean(values), 2), "median": round(statistics.median(values), 2),
        "min": round(min(values), 2), "max": round(max(values), 2),
    }


def _result(outcome: str, effect_role: str | None) -> str:
    """killed（打掉，我们打掉的）、stolen（被抢）、escaped（超时）或 uncertain。"""
    if outcome == MoleOutcome.KILLED.value:
        return "stolen" if effect_role == "kill_other" else "killed"
    return outcome


def pieces(duration: float, width: float) -> int:
    """时间线把时长为 `duration` 秒的场次切成多少个 `width` 秒的片段（width 0：
    整个场次算一个）；短的最后一个片段并入前一个。"""
    if width <= 0:
        return 1
    count = max(1, math.ceil(duration / width))
    if count > 1 and duration - (count - 1) * width < width * TAIL_SHARE:
        count -= 1
    return count


def auto_width(durations: Iterable[float]) -> int:
    """未要求宽度时时间线采用的宽度：NICE_PIECES_S 中能使它保持在
    AUTO_PIECES 个片段以内的最小值，否则为 0（每个场次一个片段）。"""
    durations = list(durations)
    for width in NICE_PIECES_S:
        if sum(pieces(duration, width) for duration in durations) <= AUTO_PIECES:
            return width
    return 0


def hours_covered(start: datetime, duration: float) -> dict[int, float]:
    """[start, start + duration) 在一天中每个小时里的秒数（start 的本地时间）。"""
    covered: dict[int, float] = {}
    at, end = start, start + timedelta(seconds=max(duration, 0.0))
    while at < end:
        stop = min(at.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1), end)
        covered[at.hour] = covered.get(at.hour, 0.0) + (stop - at).total_seconds()
        at = stop
    return covered


def kept(duration: float, cuts: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """时长为 `duration` 秒的场次在去掉从中移出的时间段之后剩下的部分：仍然
    计入的时间段，按顺序。全部为从场次开始起的秒数。"""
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
    """[low, high) 中位于这些时间段内的秒数。"""
    return sum(max(0.0, min(high, end) - max(low, start)) for start, end in spans)


def thin(points: Sequence[tuple[float, int]], limit: int) -> list[tuple[float, int]]:
    """按时间排好的 (时间, 值) 最多留下约 limit 个：把时间均分成 limit // 4 段，每段留下它的头、尾、最低
    和最高。不超过 limit 个时原样返回。"""
    if len(points) <= limit or limit < 4:
        return list(points)
    first, last = points[0][0], points[-1][0]
    width = (last - first) / (limit // 4) or 1.0
    out: list[tuple[float, int]] = []
    start = 0
    while start < len(points):
        piece = min(int((points[start][0] - first) / width), limit // 4 - 1)
        end = start
        while end < len(points) and min(int((points[end][0] - first) / width), limit // 4 - 1) == piece:
            end += 1
        chunk = range(start, end)
        keep = {start, end - 1, min(chunk, key=lambda index: points[index][1]),
                max(chunk, key=lambda index: points[index][1])}
        out.extend(points[index] for index in sorted(keep))
        start = end
    return out


def stake_runs(taps: Iterable[tuple[float, int | None]]) -> list[tuple[float, int | None, int]]:
    """按时间排好的点击 (时间, 倍率) 并成段 (第一下的时间, 倍率, 点了几下)：连着用同一档点的算一段。
    倍率没读到（None）的那些下也成段，不并进前后的档里。"""
    runs: list[tuple[float, int | None, int]] = []
    for t, stake in taps:
        if runs and runs[-1][1] == stake:
            runs[-1] = (runs[-1][0], stake, runs[-1][2] + 1)
        else:
            runs.append((t, stake, 1))
    return runs


def thin_stakes(runs: Sequence[tuple[float, int | None, int]], limit: int) -> list[tuple[float, int | None, int]]:
    """按时间排好的倍率段最多留下 limit 段：更多时把时间均分成 limit 格，每格算作这一格里点得最多的那一档
    （一样多时取高的），相邻同档的再并起来。下数都留着：各段的下数之和不变。不超过 limit 段时原样返回。"""
    if len(runs) <= limit or limit < 1:
        return list(runs)
    first, last = runs[0][0], runs[-1][0]
    width = (last - first) / limit or 1.0
    out: list[tuple[float, int | None, int]] = []
    start = 0
    while start < len(runs):
        piece = min(int((runs[start][0] - first) / width), limit - 1)
        end = start
        taps: dict[int | None, int] = {}
        while end < len(runs) and min(int((runs[end][0] - first) / width), limit - 1) == piece:
            taps[runs[end][1]] = taps.get(runs[end][1], 0) + runs[end][2]
            end += 1
        stake = max(taps, key=lambda value: (taps[value], value or 0))
        total = sum(taps.values())
        if out and out[-1][1] == stake:
            out[-1] = (out[-1][0], stake, out[-1][2] + total)
        else:
            out.append((runs[start][0], stake, total))
        start = end
    return out


def duration_of(row: sqlite3.Row) -> float:
    """一个场次持续了多久：直到它结束，或（从未结束：后端停止了）它的最后一个结果。
    该行有 t_start、t_end 和 last（它最新的 t_decided）。"""
    return max([0.0, *(end - row["t_start"] for end in (row["t_end"], row["last"]) if end is not None)])


def cuts_of(connection: sqlite3.Connection, session_id: int | None = None) -> dict[int, list[tuple[float, float]]]:
    """从每个场次中移出的时间段（purges），从场次开始起的秒数。"""
    where, params = ("WHERE p.session_id = ?", [session_id]) if session_id is not None else ("", [])
    cuts: dict[int, list[tuple[float, float]]] = {}
    for sid, low, high in connection.execute(
            "SELECT p.session_id, p.t_from - s.t_start, p.t_to - s.t_start FROM purges p"
            f" JOIN sessions s ON s.id = p.session_id {where}", params):
        cuts.setdefault(sid, []).append((low, high))
    return cuts


def last_id(connection: sqlite3.Connection, table: str, key: str) -> int:
    """`table` 中曾经分配过的最大 id，即使拥有它的行之后被移出也算。"""
    highest = connection.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0]
    noted = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return max(highest, noted[0] if noted else 0)


def keep_ids(connection: sqlite3.Connection) -> None:
    """在行离开表之前记下现有的最大 id：见 last_id。"""
    for key, table in ID_KEYS:
        connection.execute(
            f"INSERT INTO meta (key, value) VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM {table}))"
            " ON CONFLICT (key) DO UPDATE SET value = MAX(value, excluded.value)", (key,))


def local_time(text: str) -> datetime | None:
    """带时区的时刻形式的 started_at（不带时区的按本地时间）。"""
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


@dataclass(slots=True)
class _Cell:
    """一段时间中某个系列的地鼠。"""

    moles: int = 0
    killed: int = 0
    stolen: int = 0
    escaped: int = 0
    uncertain: int = 0
    taps: int = 0  # 对所有的，无论它们的结果如何
    kills: list[int] = field(default_factory=list)  # 每一只所用的点击数，计入 打掉要几下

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
        self._next_bonus = 0
        self.error: str | None = None  # 最后一次失败的写入，供页面显示
        self.written = 0
        self._schema_lock = threading.Lock()
        self._schema_ready = False
        # 被整个移出的场次（数据管理）：它的迟到结果没有可归属的场次，会被丢弃
        self._gone: frozenset[int] = frozenset()
        # 关键帧被删掉了的场次（数据管理）：它的迟到结果照常写入，只是不再存关键帧
        self._bare: frozenset[int] = frozenset()
        # 在数据库之外（回收站）保存的最大场次 id、地鼠 id 和随机奖励 id：新的也要越过它们
        self.id_floor: Callable[[], tuple[int, int, int]] | None = None
        # 要拿去标注的动物（record 的 to_label）的原始画面交给它（由应用接线）；None：不交
        self.uncertain_sink: Callable[[UncertainShots], object] | None = None
        self._handed: list[UncertainShots] = []  # 只有写入线程用：这一批提交之后交出去
        self._sink_logged: str | None = None  # 上次记录的交付失败：重复的只记一次

    # -- 写入 ------------------------------------------------------------------------------

    def ensure_schema(self, *, create: bool = False) -> bool:
        """数据库拥有所有表：新的会被创建（create），旧版本写出的会补上
        它缺少的表。False：没有数据库，也不要求创建。每个进程一次。"""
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
                # 绝不重复使用 id：越过现有的最大 id，也越过之后被移出的那些
                self._next_session = max(self._next_session, last_id(connection, "sessions", "last_session"))
                self._next_mole = max(self._next_mole, last_id(connection, "mole_events", "last_mole"))
                self._next_bonus = max(self._next_bonus, last_id(connection, "bonus_events", "last_bonus"))
            finally:
                connection.close()
        except sqlite3.Error as exc:
            logger.exception("cannot open %s", self.path)
            raise errors.internal_error(f"cannot open {self.path}: {exc}") from exc
        if self.id_floor is not None:
            session_floor, mole_floor, bonus_floor = self.id_floor()
            self._next_session = max(self._next_session, session_floor)
            self._next_mole = max(self._next_mole, mole_floor)
            self._next_bonus = max(self._next_bonus, bonus_floor)
        self._thread = threading.Thread(target=self._run, name="whack-store", daemon=True)
        self._thread.start()

    def raise_ids(self, session_id: int, mole_id: int, bonus_id: int = 0) -> None:
        """记录被移回（数据管理）时带来的 id 最大到这些：接下来的 id 排在它们之后。"""
        with self._lock:
            self._next_session = max(self._next_session, session_id)
            self._next_mole = max(self._next_mole, mole_id)
            self._next_bonus = max(self._next_bonus, bonus_id)

    def forget_sessions(self, session_ids: Iterable[int]) -> None:
        """这些场次被整个移出了：循环仍为它们交出的内容会被丢弃。"""
        self._gone = self._gone | frozenset(session_ids)

    def recall_sessions(self, session_ids: Iterable[int]) -> None:
        """这些场次回来了。"""
        self._gone = self._gone - frozenset(session_ids)

    def forget_keyframes(self, session_ids: Iterable[int]) -> None:
        """这些场次的关键帧要删掉了：循环仍为它们交出的动物（刚结束的那一场在等奖励的大怪）照常写入，
        只是不再存关键帧。场次编号不重用，所以不用撤回。"""
        self._bare = self._bare | frozenset(session_ids)

    def begin_session(self, info: SessionInfo, t_start: float) -> int:
        with self._lock:
            self._open_locked()
            self._next_session += 1
            session_id = self._next_session
        self._queue.put(_Session(session_id, info, t_start, _now()))
        return session_id

    def end_session(self, session_id: int, t_end: float) -> None:
        self._queue.put(_End(session_id, t_end, _now()))

    def record(self, settled: Settled, *, keyframes: bool, to_label: bool = False, stake: int | None = None,
               payout: float | None = None) -> int:
        """stake、payout：我们打掉的大怪，打倒它时的倍率，以及（没有结算页的那些）按默认倍数记的倍数。
        to_label：写入之后把它的原始画面交给 uncertain_sink（记成不确定、要拿去标注的）。"""
        with self._lock:
            self._open_locked()
            self._next_mole += 1
            mole_id = self._next_mole
        self._queue.put(_Mole(mole_id, settled, keyframes, _now(), stake, payout, to_label))
        return mole_id

    def reward(self, mole_id: int, amount: int, stake: int | None, payout: float | None) -> None:
        """一只已经记下的大怪赢了多少（结算页上读到的金币）、打倒它时的倍率和倍数。"""
        with self._lock:
            self._open_locked()
        self._queue.put(_Reward(mole_id, amount, stake, payout))

    def record_bonus(self, session_id: int, class_name: str, t_appear: float, stake: int | None) -> int:
        """一次随机奖励（钥匙）：它第一次被认出的时间和那时的倍率。返回它的 id；宝库开出多少之后用 bonus_reward 补上。"""
        with self._lock:
            self._open_locked()
            self._next_bonus += 1
            bonus_id = self._next_bonus
        self._queue.put(_Bonus(bonus_id, session_id, class_name, t_appear, stake, _now()))
        return bonus_id

    def bonus_reward(self, bonus_id: int, amount: int, payout: float | None) -> None:
        """一次已经记下的随机奖励，宝库开出了多少金币（结算牌子上读到的），以及倍数。"""
        with self._lock:
            self._open_locked()
        self._queue.put(_BonusReward(bonus_id, amount, payout))

    def balance(self, session_id: int, t: float, balance: int) -> None:
        """场次进行中在 t（场次的时钟）确认的余额：余额曲线的一个点。"""
        with self._lock:
            self._open_locked()
        self._queue.put(_Balance(session_id, t, balance))

    def flush(self, timeout: float = 10.0) -> bool:
        """等待到目前为止交出的一切都已写入。"""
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
                handed, self._handed = self._handed, []
                for shots in handed:
                    self._hand(shots)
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
            elif isinstance(item, _Reward):
                connection.execute("UPDATE mole_events SET reward = ?, reward_stake = ?, payout = ? WHERE id = ?",
                                   (item.amount, item.stake, item.payout, item.mole_id))
            elif isinstance(item, _Bonus):
                if item.session_id in self._gone:
                    logger.info("a late bonus of session %d is dropped: the session was taken out", item.session_id)
                else:
                    connection.execute(
                        "INSERT INTO bonus_events (id, session_id, class_name, t_appear, stake, created_at)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (item.bonus_id, item.session_id, item.class_name, item.t_appear, item.stake, item.created_at))
            elif isinstance(item, _BonusReward):
                connection.execute("UPDATE bonus_events SET reward = ?, payout = ? WHERE id = ?",
                                   (item.amount, item.payout, item.bonus_id))
            elif isinstance(item, _Balance):
                if item.session_id not in self._gone:  # 场次被整个移出了：它的余额没有可归属的场次
                    connection.execute(
                        "INSERT OR REPLACE INTO balance_samples (session_id, t, balance) VALUES (?, ?, ?)",
                        (item.session_id, item.t, item.balance))
            elif isinstance(item, _Mole):
                if item.settled.session_id in self._gone:
                    logger.info("a late record of session %d is dropped: the session was taken out",
                                item.settled.session_id)
                else:
                    self._write_mole(connection, item)
                    self._collect_uncertain(connection, item)
        except (sqlite3.Error, OSError) as exc:
            self._failed(f"写入打地鼠记录失败：{exc}")

    def _collect_uncertain(self, connection: sqlite3.Connection, item: _Mole) -> None:
        """要拿去标注的动物：它的原始画面留到这一批提交之后交给 uncertain_sink。第一帧没看到它的那一张排在
        最前面：和别的落在同一个 0.1 秒里时只放得下一张，留模型没认出的那张。最后看到时的那一张不交：它是
        第一帧没看到它的前一帧，几乎一样。"""
        settled = item.settled
        if self.uncertain_sink is None or not item.to_label:
            return
        shots = tuple((t, image) for t, image in ((settled.t_vanish, settled.image_vanish),
                                                  (settled.t_confirm, settled.image_appear),
                                                  (settled.t_effect, settled.image_effect))
                      if t is not None and image is not None)
        row = connection.execute("SELECT started_at, t_start FROM sessions WHERE id = ?",
                                 (settled.session_id,)).fetchone()
        if shots and row is not None:
            self._handed.append(UncertainShots(SessionClock(settled.session_id, row[0], row[1]), shots))

    def _hand(self, shots: UncertainShots) -> None:
        sink, error = self.uncertain_sink, None
        if sink is None:
            return
        try:
            sink(shots)
        except errors.AppError as exc:
            error = exc.detail
        except Exception:  # noqa: BLE001 - 放不进保存位置不能影响记录
            logger.exception("handing 不确定的画面 over failed")
            error = "放进保存位置失败，请查看后端日志"
        if error is not None and error != self._sink_logged:
            logger.warning("不确定的画面 not kept: %s", error)
        self._sink_logged = error

    def _keyframes(self, item: _Mole) -> dict[str, str | None]:
        settled = item.settled
        paths: dict[str, str | None] = {"appear": None, "last": None, "effect": None}
        if not item.keyframes or settled.session_id in self._bare:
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
                " keyframe_appear, keyframe_last, keyframe_effect, created_at, reward_stake, payout)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item.mole_id, settled.session_id, settled.slot, settled.class_id, settled.class_name,
                 round(settled.vote_share, 4), json.dumps(settled.votes, ensure_ascii=False), settled.frames,
                 settled.outcome.value, settled.reason, settled.effect_class,
                 settled.effect_role.value if settled.effect_role else None, len(settled.clicks),
                 settled.t_appear, settled.t_confirm, min(downs) if downs else None, max(downs) if downs else None,
                 settled.t_last_seen, settled.t_vanish, settled.t_effect, settled.t_decided, *settled.box,
                 keyframes["appear"], keyframes["last"], keyframes["effect"], item.created_at, item.stake,
                 item.payout),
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

    # -- 读取 ------------------------------------------------------------------------------

    def _reader(self) -> sqlite3.Connection | None:
        if not self.ensure_schema():
            return None
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        return connection

    def stats(self, *, session_id: int | None = None, effect_role: str | None = None) -> dict[str, Any]:
        """按类型：打掉它用了多少次点击（众数、它的占比、样本量和完整
        分布）、下一只要多少次（预测）、被打掉的那些在场上多久（开始点击时已经在场的不算），加上
        逃脱或仍不确定的数量、它得到的所有点击（以及它们落在哪些结果上），以及
        它是否是大怪。不确定的地鼠从不进入样本。

        summary：范围内有记录的场次、其中点击持续的时间（从中移出的
        时间段除外），以及从动物首次出现到我们第一次点击落在它身上的时间
        （中位数；不确定的、开始点击时已经在场的除外）。"""
        connection = self._reader()
        if connection is None:
            return {"classes": [], "total_samples": 0, "total_moles": 0, "reasons": {},
                    "summary": {"sessions": 0, "seconds": 0.0, "first_tap_ms": None}}
        where, params = "1 = 1", []
        if session_id is not None:
            where, params = "session_id = ?", [session_id]
        try:
            killed = connection.execute(
                f"SELECT class_name, effect_role, clicks, CASE WHEN {_SINCE_START} THEN t_last_seen - t_appear END"
                f" AS up FROM mole_events WHERE {where} AND outcome = 'killed' ORDER BY session_id, t_appear, id",
                params,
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
                f" AND t_first_click IS NOT NULL AND {_SINCE_START}", params,
            ).fetchall()
            paid = connection.execute(
                f"SELECT class_name, payout, reward FROM mole_events WHERE {where} AND payout IS NOT NULL", params,
            ).fetchall()
            # 我们打掉的小怪（条件同 small_payout）：倍数固定，记录里不存，按类别数一数有几只
            fixed = connection.execute(
                f"SELECT class_name, COUNT(*) AS n FROM mole_events WHERE {where} AND slot >= 0"
                f" AND effect_role = 'kill_self' AND payout IS NULL GROUP BY class_name", params,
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
                "payouts_read": [], "payouts_assumed": [],
            })

        for row in outcomes:
            item = entry(row["class_name"])
            item[row["outcome"]] += row["n"]
            item["taps"] += row["taps"] or 0
            item["bosses"] += row["bosses"] or 0
            item["tap_split"][_result(row["outcome"], row["effect_role"])] += row["taps"] or 0
            if row["outcome"] == MoleOutcome.KILLED.value and row["effect_role"] in ("kill_self", "kill_other"):
                item[row["effect_role"]] += row["n"]
        for row in killed:  # 最旧的在前：预测读取最近的那些
            if effect_role is not None and row["effect_role"] != effect_role:
                continue
            item = entry(row["class_name"])
            item["samples"].append(row["clicks"])
            if row["up"] is not None:
                item["ups"].append(row["up"])
        for row in paid:  # 我们打掉的大怪的倍数：不看 effect_role 的筛选，也不管下数算不算样本
            item = entry(row["class_name"])
            # 赢了多少（reward）为空的是按默认倍数记的
            item["payouts_read" if row["reward"] is not None else "payouts_assumed"].append(row["payout"])
        for row in fixed:
            odds = SMALL_PAYOUTS.get(row["class_name"] or "")
            if odds is not None:
                entry(row["class_name"])["payouts_assumed"].extend([float(odds)] * row["n"])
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
                "payout": payout_stats(item["payouts_read"], item["payouts_assumed"]),
            })
        out.sort(key=lambda item: (-item["samples"], item["class_name"]))
        # 点击持续了多久：每个场次按它持续的时长，减去从中移出的时间段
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
        """把地鼠切成时间片段，按种类（小怪 / 大怪）和按类型计数。

        axis timeline：每个（有记录的）场次从它开始起，按 `width` 秒的片段划分（0：
        整个场次算一个片段；None：auto_width），场次一个接一个。axis hour：一天中的
        小时（本地时间），所有场次合在一起。地鼠归入它首次出现的片段。

        每个片段：它有多长（span_s，仅 timeline：它的宽度，或场次剩下的部分）、
        其中点击持续了多久（秒，用于速率：从场次中移出的时间段不计入），
        以及每个系列按结果划分的地鼠、落在它们身上的所有点击，以及被打掉的那些用了多少次点击
        （给出 effect_role 时为其中该 effect_role 的那些）。"""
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
        # 每一个仍然计入的部分：全部，减去移出的时间段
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
                    end = durations[sid] if k == counts[sid] - 1 else offset + width  # 最后一个取剩余部分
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
        bosses: dict[str, list[int]] = {}  # type -> [洞中的地鼠, 大怪位置中的地鼠]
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
        """场次，最新的在前。lasted_s：每个场次持续了多久（直到它结束，或它从未结束时的
        最后一个结果）；purged_s：此后其中有多少被移出（数据管理）。"""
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

    def balance_curve(self, session_id: int, *, max_points: int = CURVE_POINTS,
                      max_stakes: int = CURVE_STAKES) -> dict[str, Any] | None:
        """一个场次的余额曲线：points 是 (从场次开始起的秒数, 余额)，按时间排；余额没变的点不重复给，超过
        max_points 个时按时间分段、每段留下头、尾、最低和最高。source：来自场次进行中存下的余额
        （samples），或者（有这张表之前的场次）每一下点击前读到的余额（clicks，其中的 0 当没读到：见
        hud.py 的 _BALANCE_SHRINK_S）。start / end / low / high：第一笔、最后一笔、最低和最高；一笔都没有时
        为 None。没有这个场次时返回 None。

        stakes：点击时的倍率，按时间排的段 (这一段第一下在第几秒, 倍率, 点了几下)，连着用同一档点的算一段，
        倍率没读到的那些下也成段（stake 为 None）；超过 max_stakes 段时按时间分格并起来（见 thin_stakes），
        stake_runs 是并之前的段数。stake_levels：这一场里每一档一共点了几下（没读到的不在里面），从低到高，
        不受并段影响。"""
        connection = self._reader()
        if connection is None:
            return None
        try:
            row = connection.execute(
                "SELECT s.id, s.started_at, s.ended_at, s.t_start, s.t_end,"
                " (SELECT MAX(m.t_decided) FROM mole_events m WHERE m.session_id = s.id) AS last"
                " FROM sessions s WHERE s.id = ?", (session_id,)).fetchone()
            if row is None:
                return None
            source = CURVE_SAMPLES
            rows = connection.execute(
                "SELECT t, balance FROM balance_samples WHERE session_id = ? ORDER BY t", (session_id,)).fetchall()
            if not rows:
                source = CURVE_CLICKS
                rows = connection.execute(
                    "SELECT t_sent, balance FROM clicks WHERE session_id = ? AND balance > 0 ORDER BY t_sent, id",
                    (session_id,)).fetchall()
            # 每一下点击时的倍率：读成 0 或负数的当没读到
            taps = connection.execute(
                "SELECT t_sent, CASE WHEN stake > 0 THEN stake END FROM clicks WHERE session_id = ?"
                " ORDER BY t_sent, id", (session_id,)).fetchall()
        finally:
            connection.close()
        points: list[tuple[float, int]] = []
        for t, balance in rows:
            if not points or points[-1][1] != balance:
                points.append((max(0.0, t - row["t_start"]), balance))
        values = [balance for _, balance in points]
        runs = stake_runs((max(0.0, t - row["t_start"]), stake) for t, stake in taps)
        levels: dict[int, int] = {}
        for _, stake, count in runs:
            if stake is not None:
                levels[stake] = levels.get(stake, 0) + count
        # 曲线画到最后一笔为止还是画到场次结束：页面要知道场次有多长
        duration = max([duration_of(row), *(t for t, _ in points[-1:])])
        return {
            "session_id": row["id"], "started_at": row["started_at"], "ended_at": row["ended_at"],
            "duration_s": round(duration, 1), "source": source, "samples": len(points),
            "start": values[0] if values else None, "end": values[-1] if values else None,
            "low": min(values, default=None), "high": max(values, default=None),
            "points": [{"t": round(t, 2), "balance": balance} for t, balance in thin(points, max_points)],
            "stake_runs": len(runs),
            "stakes": [{"t": round(t, 2), "stake": stake, "taps": count}
                       for t, stake, count in thin_stakes(runs, max_stakes)],
            "stake_levels": [{"stake": stake, "taps": levels[stake]} for stake in sorted(levels)],
        }

    def gains(self) -> list[dict[str, Any]]:
        """每个场次的本金和最后一笔余额，最早的在前，不限个数：盈亏 = 最后一笔 − 本金，页面按范围把它们加起来。

        start / end 就是这一场余额曲线（balance_curve）的第一笔和最后一笔：来自场次进行中存下的余额
        （source 为 samples），有这张表之前的场次用每一下点击前读到的余额（clicks，其中的 0 当没读到）；
        一笔都没读到时为 None。两场之间余额的变化（充值、转出、在别处玩）不在任何一场里，所以不算盈亏。
        lasted_s：这一场持续了多久（到结束为止；没结束的到最后一条记录或最后一笔余额为止）；
        purged_s：其中已被移出（数据管理）的秒数。"""
        connection = self._reader()
        if connection is None:
            return []
        try:
            rows = connection.execute(
                "SELECT s.id, s.started_at, s.ended_at, s.t_start, s.t_end,"
                " (SELECT MAX(m.t_decided) FROM mole_events m WHERE m.session_id = s.id) AS last,"
                " (SELECT b.balance FROM balance_samples b WHERE b.session_id = s.id ORDER BY b.t LIMIT 1) AS opening,"
                " (SELECT b.balance FROM balance_samples b WHERE b.session_id = s.id ORDER BY b.t DESC LIMIT 1)"
                "  AS closing,"
                " (SELECT MAX(b.t) FROM balance_samples b WHERE b.session_id = s.id) AS t_closing"
                " FROM sessions s ORDER BY s.id").fetchall()
            # 没存过余额的场次（有余额曲线之前的）：每一下点击前读到的余额里最早和最晚的一笔，和 balance_curve 一样排
            tapped: dict[int, tuple[int, int, float]] = {}
            for row in rows:
                if row["opening"] is not None:
                    continue
                first = connection.execute(
                    "SELECT balance FROM clicks WHERE session_id = ? AND balance > 0 ORDER BY t_sent, id LIMIT 1",
                    (row["id"],)).fetchone()
                if first is None:
                    continue
                last = connection.execute(
                    "SELECT balance, t_sent FROM clicks WHERE session_id = ? AND balance > 0"
                    " ORDER BY t_sent DESC, id DESC LIMIT 1", (row["id"],)).fetchone()
                tapped[row["id"]] = (first[0], last[0], last[1])
            cuts = cuts_of(connection)
        finally:
            connection.close()

        def entry(row: sqlite3.Row) -> dict[str, Any]:
            if row["opening"] is not None:
                source, start, end, t_last = CURVE_SAMPLES, row["opening"], row["closing"], row["t_closing"]
            else:
                source, (start, end, t_last) = CURVE_CLICKS, tapped.get(row["id"], (None, None, None))
            # 和余额曲线一样：没结束的场次至少算到最后一笔余额
            duration = max([duration_of(row), *([t_last - row["t_start"]] if t_last is not None else [])])
            purged = duration - sum(high - low for low, high in kept(duration, cuts.get(row["id"], ())))
            return {
                "session_id": row["id"], "started_at": row["started_at"], "ended_at": row["ended_at"],
                "lasted_s": round(duration, 1), "purged_s": round(purged, 1), "source": source,
                "start": start, "end": end,
            }

        return [entry(row) for row in rows]

    def played_since(self, since: datetime) -> list[Played]:
        """当日线（app.services.whack.dayline）认号用：since（带时区的时刻：今天北京时间零点）以后读到过余额的
        场次，每场只算 since 以后的那一段，按最后一笔余额的时间排。时间是实际的时刻：场次开始的时刻（started_at）
        加上场内过了多久（t_* 是场内可比的时钟）。since 之前就读到过余额的场次，那一段开头的余额是 since 那一刻的
        （它之前最后读到的一笔），midnight 为 True。只看 since 前一天以内开始的场次；余额只看场次进行中存下的
        （balance_samples）。"""
        connection = self._reader()
        if connection is None:
            return []
        played: list[Played] = []
        try:
            rows = connection.execute(
                "SELECT id, started_at, t_start FROM sessions ORDER BY id DESC LIMIT ?", (PLAYED_SESSIONS,)).fetchall()
            for row in rows:
                started = local_time(row["started_at"])
                if started is None or started < since - timedelta(days=1):
                    continue
                # since 在这一场的时钟上是几
                cut = row["t_start"] + (since - started).total_seconds()
                last = connection.execute(
                    "SELECT t, balance FROM balance_samples WHERE session_id = ? ORDER BY t DESC LIMIT 1",
                    (row["id"],)).fetchone()
                if last is None or last["t"] < cut:
                    continue  # 没读到过余额，或者 since 之前就读完了最后一笔
                before = connection.execute(
                    "SELECT balance FROM balance_samples WHERE session_id = ? AND t < ? ORDER BY t DESC LIMIT 1",
                    (row["id"], cut)).fetchone()
                if before is not None:
                    opened, t_open = before["balance"], since
                else:
                    first = connection.execute(
                        "SELECT t, balance FROM balance_samples WHERE session_id = ? ORDER BY t LIMIT 1",
                        (row["id"],)).fetchone()
                    opened, t_open = first["balance"], started + timedelta(seconds=first["t"] - row["t_start"])
                played.append(Played(
                    session_id=row["id"], opened=opened, closed=last["balance"], t_open=t_open,
                    t_close=started + timedelta(seconds=last["t"] - row["t_start"]), midnight=before is not None))
        finally:
            connection.close()
        return sorted(played, key=lambda session: (session.t_close, session.session_id))

    def events(self, *, session_id: int | None = None, class_name: str | None = None, kind: str | None = None,
               result: str | None = None, before_id: int | None = None, limit: int = 100,
               from_s: float | None = None, to_s: float | None = None,
               with_keyframes: bool = False) -> list[dict[str, Any]]:
        """kind：small（小怪）或 boss（大怪），按它被记录的位置区分，与统计的区分方式一样。
        result：killed（我们打掉的）、stolen、escaped 或 uncertain。from_s / to_s：只取在其场次开始后这么
        多秒或更晚 / 在那之前首次出现的那些（时间线的一段）。
        with_keyframes：只取保留了关键帧的那些（自动截图）。"""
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

    def uncertain_keyframes(self) -> list[UncertainKeyframe]:
        """每只记成不确定、保留了「确认出现时」关键帧的动物的那一张，按场次和时间排。"""
        connection = self._reader()
        if connection is None:
            return []
        try:
            rows = connection.execute(
                "SELECT m.id, m.session_id, m.t_confirm, m.keyframe_appear, m.reason, s.started_at, s.t_start"
                " FROM mole_events m JOIN sessions s ON s.id = m.session_id"
                " WHERE m.outcome = 'uncertain' AND m.keyframe_appear IS NOT NULL"
                " ORDER BY m.session_id, m.t_confirm, m.id").fetchall()
        finally:
            connection.close()
        return [UncertainKeyframe(SessionClock(row["session_id"], row["started_at"], row["t_start"]), row["id"],
                                  row["t_confirm"], self.directory / row["keyframe_appear"], row["reason"])
                for row in rows]

    def known(self, mole_ids: Iterable[int]) -> set[int]:
        """这些地鼠中哪些在数据库里（少量 id：页面显示为最近的那些）。"""
        return self._known("mole_events", mole_ids)

    def known_bonuses(self, bonus_ids: Iterable[int]) -> set[int]:
        """这些随机奖励中哪些在数据库里（少量 id：页面显示为最近的那些）。"""
        return self._known("bonus_events", bonus_ids)

    def _known(self, table: str, record_ids: Iterable[int]) -> set[int]:
        ids = sorted(set(record_ids))
        connection = self._reader() if ids else None
        if connection is None:
            return set()
        try:
            marks = ", ".join("?" * len(ids))
            return {row[0] for row in connection.execute(f"SELECT id FROM {table} WHERE id IN ({marks})", ids)}
        finally:
            connection.close()

    def event(self, mole_id: int) -> dict[str, Any] | None:
        """一只地鼠及其点击。"""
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
            # 它首次出现之后的毫秒数
            "confirm_ms": since(row["t_confirm"]), "first_click_ms": since(row["t_first_click"]),
            "last_click_ms": since(row["t_last_click"]), "last_seen_ms": since(row["t_last_seen"]),
            "vanish_ms": since(row["t_vanish"]), "effect_ms": since(row["t_effect"]),
            "decided_ms": since(row["t_decided"]),
            "keyframes": {kind: url(row[f"keyframe_{kind}"]) for kind in ("appear", "last", "effect")},
            # 我们打掉的大怪：赢得的金币、打倒它时的倍率、倍数；我们打掉的小怪只有倍数（固定的，记录里不存）
            "reward": row["reward"], "reward_stake": row["reward_stake"],
            "payout": row["payout"] if row["payout"] is not None
            else small_payout(row["slot"], row["class_name"], row["effect_role"]),
        }

    def keyframe(self, session_id: int, name: str) -> Path:
        if not KEYFRAME_NAME.match(name):
            raise errors.keyframe_not_found("没有这张关键帧")
        path = self.directory / KEYFRAME_DIR / str(session_id) / name
        if not path.is_file():
            raise errors.keyframe_not_found("没有这张关键帧（可能已被删除，或这只地鼠没有保存关键帧）")
        return path
