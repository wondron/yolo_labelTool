"""来财复盘：拿库里一场对局真实的点击记录，按一个倍率方案（stake_rules.Plan）重放一遍，和实际对比。

规则只管「受控的点击」：点在六类大怪上、而且实际倍率比那一场平时的倍率（sessions.config 里的 stake_low，没有就按
1000）高的。它们当时是独自打大怪时点的，重放时换成规则要的档。别的一律照实际：小怪、龙头、桌上有别人时按平时
倍率点在大怪上的那些下。

受控的一下用哪一档，和实时点击时的先后一样（_replay）：先是规则给的档；方案开了追分（chase）时，按离「赚了就停」
还差多少往上加档（stake_rules.chased，看的是读到的余额，不超过最高档）；再按余额倍数往下退（affordable）；追分
加上去的档钱不够点、或者点了就亏到线时，往下退，最多退到规则给的档；规则给的档也不行才停。

重放假定：换了倍率，每一下还是原来的结果（扣没扣钱、打没打掉、倍数都不变）。这只是看不出差别，没有被证实。

钱用差额法算：规则下的盈亏 = 实际的余额曲线 + 差额，差额只来自受控的点击：

    成本    实扣的受控点击，成本从实际档 s 变成规则档 s′，差 s − s′
    奖励    我们打掉的大怪，打掉的那一下是受控的：奖励从「倍数 × s」变成「倍数 × s′」
    钥匙    受控的点击带来的、按倍数给的宝库：同样按那一下的档缩放

所以规则档和实际档一样时两条线完全重合，小怪、龙头、没记下的奖励都已经在实际的余额里。一笔余额都没读到的场次
没有可加差额的曲线，每一下扣没扣钱也无从对起：不重放，只出实际的那一半。

一场是这样准备的（_prepare）：

    标实扣  每一下扣没扣钱，拿余额来对（_Labels，和实时的 charge.Charges 是同一套规则）。算扣了钱的：对上了扣款
            的（PAID）、分不清的档（NA，不高于平时倍率的）、再加每只「打掉的那一下」。没扣的（FREE）和看不出的
            （UNREAD，大多是打倒以后还在点、被奖励盖住的那几下）都算没扣
    大怪    六类大怪里点过至少一下的。我们打掉的：打掉的那一下是最后一下对上扣款的受控点击，倍数 = 奖励 ÷ 那一下
            的倍率（库里的 payout 除的是最后一下点击的倍率，打中以后换了档就不对）；奖励没读到的按同类平均补
    进账    奖励页要放几秒到二十几秒，钱在那之后才出现在余额里：在余额的读数里找它是哪一刻进来的（_credit）
    钥匙    bonus_events 里有倍数的；带来它的那一下是受控的、倍率对得上、倍数在 20 到 150 之间的才随规则缩放

然后把点击、判定、进账、钥匙按时间过一遍（_replay），规则在每只大怪判定时看一次（RuleRun.settle）。

对外：

    connect / opened    打开库来读（只读，不建库）
    list_sessions       场次列表
    run_session         重放一场：接口 /api/whack/replay/run 的返回体
    run_all             全部场次各重放一遍
    shuffle             打乱大怪的先后顺序再算：规则多赚的是它看出了先后顺序里的什么，还是运气（block_run）

只依赖标准库、stake_rules 和 charge 里的几个常量：全部场次、整库的打乱对照是在后端之外的子进程里算的，这个模块在
那里单独加载，要轻。所以六类大怪的名字和龙头的槽位在这里自己写了一份，tests/test_whack_replay.py 里核对它们和产品
里的一样。读库用自己的连接，不经过 WhackStore。没有自己的线程；单场重放在后端进程里算，循环里隔一阵让一次
（time.sleep(0)），点击的循环插得进来。
"""

from __future__ import annotations

import json
import math
import random
import sqlite3
import time
from bisect import bisect_right
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from operator import itemgetter
from pathlib import Path
from typing import Any

from app.services.whack.charge import LAG_S, MIN_LAG_S, REVIVE_S, step_of
from app.services.whack.stake_rules import (
    KILL,
    STAKES,
    STOLEN,
    TIMEOUT,
    UNCERTAIN,
    BossResult,
    Plan,
    RuleRun,
    affordable,
    chased,
    gain_line,
)

# 六类大怪。和 app.services.whack.config.BOSSES 是同一份：那个模块带着整套设置，这里不引
BOSSES = ("白熊", "龙龟", "狮子", "牛魔王", "火焰鸟", "腾蛇")
# 龙头的槽位（app.services.whack.tracker.DRAGON_SLOT）：小于 0，但它不算大怪
DRAGON_SLOT = -100

# 一下点击扣没扣钱的结论
PAID = "paid"  # 对上了扣款
FREE = "free"  # 没扣
UNREAD = "unread"  # 看不出
NA = "na"  # 分不清的档：不高于平时的倍率，扣的钱里混着小怪的

# 规则提前停的原因
RULE = "rule"  # 有规则说了到此为止
GAIN = "gain"  # 赚到了设的数
LOSS = "loss"  # 再点一下就亏到设的数
BROKE = "broke"  # 余额不够点一下

DEFAULT_LOW = 1_000  # 场次的设置里没有平时的倍率时
DEFAULT_PAYOUT = 100.0  # 奖励没读到、同类又一只读到的都没有时补的倍数
# 奖励进余额：判定以后最多等这么久；余额比判定后的最低点高出奖励的这么大一份就算到了
CREDIT_WAIT_S = 40.0
CREDIT_SHARE = 0.5
# 随规则缩放的钥匙的倍数范围（常见的是 50 和 100 倍）：更大的是奖池的一成，不随倍率成比例
VAULT_PAYOUT_MIN = 20
VAULT_PAYOUT_MAX = 150
CURVE_POINTS = 1200  # 盈亏曲线最多给页面这么多个点
CURVE_PIECES = 300  # 更密的把时间均分成这么多段，每段留下头、尾、两条线各自的最低和最高
LANE_GAP_S = 3.0  # 连着同一档、相邻两下隔不超过这么久的点击并成一段
SHUFFLE_TIMES = 200  # 打乱对照默认打乱几次
SHUFFLE_TIMES_MAX = 2000
SHUFFLE_BINS = 24  # 打乱结果的分布最多分几格

_WAN = 10_000  # 一万金币
_YIELD = 2047  # 循环里每 2048 步让一次（time.sleep(0)）

# 事件的种类，也是同一时刻的先后：扣款出现在余额里 → 奖励进账（大怪的、钥匙的）→ 判定 → 钥匙出现 → 点击；
# 曲线的取样点排在最后。判定排在自己的点击后面、钥匙排在带来它的那一下后面：正好落在同一时刻的，挪到点击之后
# （_LATE_…）
_SEEN, _CREDIT, _OPENED, _DECIDE, _VAULT, _TAP, _LATE_DECIDE, _LATE_VAULT, _SAMPLE = range(9)

_Event = tuple[int, float, int, Any, Any]  # (种类, 时刻, 那一刻实际的本场盈亏, 是谁, 点击所在的大怪)
_Point = tuple[float, int, int | None]  # 曲线上的一个点：(时刻, 实际盈亏, 规则下盈亏)


# -- 读库 ---------------------------------------------------------------------------------------


def connect(path: Path | str) -> sqlite3.Connection | None:
    """打开 whack.db 来读：只查询（query_only），不建库、不补表。没有这个文件、或者里面还没有场次的表：None，
    下面的查询拿到 None 都给空结果。用完要 close()（或者用 opened）。"""
    if not Path(path).is_file():
        return None
    connection = sqlite3.connect(path, timeout=5.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        tables = _tables(connection)
    except BaseException:
        connection.close()
        raise
    if not {"sessions", "mole_events", "clicks"} <= tables:
        connection.close()
        return None
    return connection


@contextmanager
def opened(path: Path | str) -> Iterator[sqlite3.Connection | None]:
    """with opened(path) as connection：connect() 给的连接，出去时关上。"""
    connection = connect(path)
    try:
        yield connection
    finally:
        if connection is not None:
            connection.close()


def _tables(connection: sqlite3.Connection) -> set[str]:
    """库里有哪些表。余额曲线和钥匙的表是后来才有的：旧版本写出的库里没有，当成空的。"""
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _rows(connection: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
    """查询的结果，一行一个元组（一场有几万下点击，不用 sqlite3.Row）。"""
    cursor = connection.cursor()
    cursor.row_factory = None
    try:
        return cursor.execute(sql, params).fetchall()
    finally:
        cursor.close()


def class_means(connection: sqlite3.Connection) -> dict[str, float]:
    """全库六类大怪里我们打掉、而且读到了奖励的，按类平均的倍数（奖励 ÷ 打倒它时的倍率）。奖励没读到的大怪用它
    补。六类都有：一只读到的都没有的那一类是 DEFAULT_PAYOUT。"""
    means = dict.fromkeys(BOSSES, DEFAULT_PAYOUT)
    for name, mean in connection.execute(
            "SELECT class_name, AVG(reward * 1.0 / reward_stake) FROM mole_events"
            " WHERE slot < 0 AND slot != ? AND effect_role = 'kill_self' AND outcome IN ('killed', 'uncertain')"
            " AND reward IS NOT NULL AND reward_stake > 0 GROUP BY class_name", (DRAGON_SLOT,)):
        if name is not None and mean is not None:
            means[name] = float(mean)
    return means


class _Means:
    """同类大怪的平均倍数，用到才查库：没读到奖励的大怪很少，大多数场次用不上。"""

    __slots__ = ("_connection", "_found")

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._found: dict[str, float] | None = None

    def of(self, class_name: str | None) -> float:
        if self._found is None:
            self._found = class_means(self._connection)
        return self._found.get(class_name or "", DEFAULT_PAYOUT)


# -- 每一下扣没扣钱 -------------------------------------------------------------------------------


class _Labels:
    """一场里每一下点击扣没扣钱，拿余额来对。和 charge.Charges 是同一套规则（下面每个方法对着它的同名方法），
    只是多记每一下各自的结论：Charges 只数个数，重放要知道是哪几下。只有点在大怪上的有结论；别的点击只用来
    对掉它们自己的扣款。

    多出来的只有几处「没有什么可做就直接回去」的近路（等着的是空的、最早的那一下都还没等够），结论不受影响：
    tests/test_whack_replay.py 里拿随机的点击和余额把它和 Charges 对过。"""

    __slots__ = ("label", "seen", "_balance", "_waiting", "_freed")

    def __init__(self) -> None:
        self.label: dict[int, str] = {}  # 点击的编号 -> 结论（PAID / FREE / UNREAD / NA）
        self.seen: dict[int, float] = {}  # 对上了扣款的：点击的编号 -> 它的扣款是在哪一刻的余额里出现的
        self._balance: int | None = None  # 最近确认的余额
        # 还没有结论的，最早的在前：(发出的时间, 倍率, 是不是点在大怪上, 点击的编号)
        self._waiting: deque[tuple[float, int, bool, int]] = deque()
        # 刚判成没扣钱的大怪上的那几下：(判定的时间, 倍率, 点击的编号)
        self._freed: deque[tuple[float, int, int]] = deque()

    def tap(self, t: float, stake: int | None, tap_id: int, *, boss: bool, readable: bool) -> None:
        """在 t 发出了一次按 stake 收钱的点击。boss：点在大怪上（要结论的）。readable：这一下扣没扣钱从余额上
        分得清（倍率比平时的高）；分不清、或者倍率不知道的，大怪上的记成 NA。"""
        if stake is None or stake <= 0 or not readable:
            if boss:
                self.label[tap_id] = NA
            return
        self._waiting.append((t, stake, boss, tap_id))

    def balance(self, t: float, balance: int) -> None:
        """在 t 确认的余额（和上一笔是同一个数也要给：余额没少本身就是结论）。"""
        last, self._balance = self._balance, balance
        if last is None:
            # 第一笔：之前点出去的没有可比的余额
            self._expire(t, step=step_of(balance), rise=0, compared=False)
            return
        drop = last - balance
        if not self._waiting and drop <= 0:
            return  # 没有等着的，余额也没少：没有可对的，也没有可改回来的
        step = max(step_of(last), step_of(balance))
        if drop > 0:
            drop = self._match(t, drop, step)
            if drop > 0:
                self._revive(t, drop, step)
        self._expire(t, step=step, rise=max(0, -drop), compared=True)

    def flush(self) -> None:
        """这一场的点击和余额都喂完了：还没有结论的不再等，记成看不出。"""
        for _, _, boss, tap_id in self._waiting:
            if boss:
                self.label[tap_id] = UNREAD
        self._waiting.clear()
        self._freed.clear()

    def _match(self, t: float, drop: int, step: int) -> int:
        """t 这一笔余额少了 drop：按先后对掉等着的点击，一下一个倍率，剩下不到半个倍率的零头不算。第一个对不上的
        后面都不再对：后发出的不会先扣。返回没对掉的。"""
        if not self._waiting:
            return drop
        left: deque[tuple[float, int, bool, int]] = deque()
        matching = True
        for tap in self._waiting:
            stake = tap[1]
            if matching and stake % step == 0:
                if drop * 2 >= stake:
                    drop = max(0, drop - stake)
                    if tap[2]:
                        self.label[tap[3]] = PAID
                        self.seen[tap[3]] = t
                    continue
                matching = False
            left.append(tap)
        self._waiting = left
        # 还有等着的没对上：剩下的是零头
        return drop if matching else 0

    def _revive(self, t: float, drop: int, step: int) -> None:
        """等着的都对完了余额还多少了 drop：刚判成没扣钱的那些下里，最近的先改回扣了钱。"""
        freed = self._freed
        while freed and freed[0][0] < t - REVIVE_S:
            freed.popleft()
        while freed:
            _, stake, tap_id = freed[-1]
            if stake % step or drop * 2 < stake:
                return
            freed.pop()
            drop = max(0, drop - stake)
            self.label[tap_id] = PAID
            self.seen[tap_id] = t

    def _expire(self, t: float, *, step: int, rise: int, compared: bool) -> None:
        """这一笔余额对完之后还等着的：发出超过 LAG_S 的，余额没少就是没扣钱。看不出来的：没有可比的余额
        （compared 为 False）、倍率在画面上看不出一下的扣款、余额反而涨了 rise（奖励到账，扣的钱可能被它盖住；
        这时发出超过 MIN_LAG_S 的都算）。"""
        waiting = self._waiting
        if not waiting:
            return
        if compared and rise <= 0 and waiting[0][0] > t - LAG_S:
            return  # 余额没涨，谁都没被盖住：最早的那一下都还没等够，后面的更没有
        left: deque[tuple[float, int, bool, int]] = deque()
        for tap in waiting:
            sent, stake, boss, tap_id = tap
            hidden = not compared or rise * 2 >= stake
            if sent > t - (MIN_LAG_S if hidden and compared else LAG_S):
                left.append(tap)
            elif not boss:
                continue
            elif hidden or stake % step:
                self.label[tap_id] = UNREAD
            else:
                self.label[tap_id] = FREE
                self._freed.append((t, stake, tap_id))
        self._waiting = left


# -- 一场：读出来，准备好重放 ----------------------------------------------------------------------


@dataclass(slots=True)
class _Vault:
    """一把钥匙（宝库）：bonus_events 里读到了奖励和倍率的一条。"""

    id: int
    index: int  # 这一场的第几把（按出现的先后）
    t: float  # 出现的时刻（场次的时钟）
    stake: int  # 它来的时候的倍率
    payout: float
    reward: int  # 宝库开出的金币
    trigger: float  # 带来它的那一下是什么时候发出的：全场点击里它出现之前的最后一下；之前没有点击就是它出现的时刻
    scaled: bool = False  # 随规则缩放：带来它的那一下是受控的、倍率对得上、倍数在常见的范围里
    t_credit: float = 0.0  # 奖励进余额的时刻；没找到的是出现后 CREDIT_WAIT_S
    credited: bool = False  # 在余额里找到了这笔进账


@dataclass(slots=True)
class _Tap:
    """点在六类大怪上的一下。"""

    id: int
    t: float  # 发出的时刻（场次的时钟）
    stake: int  # 实际的倍率；没读到是 0
    label: str  # PAID / FREE / UNREAD / NA
    controlled: bool  # 受规则管：倍率比那一场平时的高
    seen: float  # 它的扣款是在哪一刻的余额里出现的（对上了扣款的才晚于 t；别的就是 t）
    charged: bool = False  # 算扣了钱：PAID、NA，或者是这只「打掉的那一下」
    kill: bool = False  # 是这只「打掉的那一下」
    vaults: tuple[_Vault, ...] = ()  # 这一下带来的、随规则缩放的钥匙


@dataclass(slots=True)
class _Boss:
    """六类大怪里点过至少一下的一只。"""

    id: int
    class_name: str
    slot: int
    result: str  # 给页面的：killed 我们打掉 / stolen 被抢 / escaped 超时 / uncertain 不确定
    reason: str | None  # 不确定的原因
    kind: str  # 给规则的：KILL / TIMEOUT / STOLEN / UNCERTAIN
    ours: bool  # 我们打掉的（记成不确定、但奖励是我们的也算）
    t_appear: float
    t_decided: float  # 判定的时刻：不早于它的最后一下点击
    taps: list[_Tap]  # 它的点击，按发出的先后
    index: int = 0  # 这一场里按判定先后是第几只
    kill: _Tap | None = None  # 打掉的那一下（只有 ours）
    payout: float | None = None  # 倍数（只有 ours）
    note: str | None = None  # 倍数是怎么来的："estimated" 补的 / "odd" 不是整数 / "refigured" 和库里的不一样
    prize: int = 0  # 实际拿回的金币（只有 ours；没读到的是「倍数 × 打掉那一下的倍率」）
    t_credit: float = 0.0  # 奖励进余额的时刻（只有 ours）；没找到的是判定后 CREDIT_WAIT_S
    credited: bool = False  # 在余额里找到了这笔进账
    paid: int = 0  # 算扣了钱的下数
    controlled: int = 0  # 发出的下数里受规则管的
    cost: int = 0  # 实际扣的钱
    stake: int = 0  # 它的点击里用得最多的档（一样多取高的）
    mixed: bool = False  # 用了不止一档
    net: float = 0.0  # 这只的盈亏（次）：ours 是倍数 − 实扣下数，否则是 −实扣下数
    settled: BossResult | None = None  # 判定时交给规则的


@dataclass(slots=True)
class _Totals:
    """一场的合计（实际 / 只用起始档 / 规则下各一份）。"""

    gain: int | None  # 本场盈亏；没有余额时为 None
    low: int | None  # 曲线的最低点、最高点（相对本金，含 0）；没有余额时为 None
    high: int | None
    boss_cost: int  # 六类大怪上扣的钱
    boss_reward: int  # 我们打掉的六类大怪拿回的钱
    taps: int  # 六类大怪上扣了钱的下数
    kills: int  # 我们打掉的只数
    timeouts: int  # 超时的只数
    net: float  # 大怪盈亏（次）

    def to_json(self) -> dict[str, Any]:
        return {"gain": self.gain, "low": self.low, "high": self.high, "boss_cost": self.boss_cost,
                "boss_reward": self.boss_reward, "taps": self.taps, "kills": self.kills, "timeouts": self.timeouts,
                "net": round(self.net, 2)}


@dataclass(slots=True)
class _Game:
    """读出来、准备好重放的一场。"""

    id: int
    started_at: str
    ended_at: str | None
    t_start: float
    lasted_s: float  # 持续了多久：到结束为止；没结束的到最后一条记录或最后一笔余额为止
    stake_low: int | None  # 那一场开始时的设置；没有为 None
    stake_boss: int | None
    low: int  # 平时的倍率：设置里没有就按 DEFAULT_LOW
    start: int | None  # 本金：第一笔余额；一笔都没读到为 None（这样的场次不重放）
    end: int | None  # 最后一笔余额
    bosses: list[_Boss]  # 按判定的先后
    vaults: list[_Vault]  # 按出现的先后
    events: list[_Event]  # 按时间排好的事件
    marks: list[tuple[float, int]]  # 曲线的取样点：(时刻, 实际的本场盈亏)
    lanes: list[list[Any]]  # 实际的档位段
    labels: dict[str, int]  # 六类大怪上的点击，各种结论的下数
    controlled: int  # 受规则管的点击数
    actual: _Totals  # 实际的合计

    @property
    def replayable(self) -> bool:
        """有可重放的：有受规则管的点击，也读到了余额。"""
        return self.controlled > 0 and self.start is not None


def _setting(config: Any, key: str) -> int | None:
    """场次的设置里的一档倍率；没有、或者不是正整数：None。"""
    value = config.get(key) if isinstance(config, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _lasted(t_start: float, *ends: float | None) -> float:
    """一场持续了多久：到这几个时刻里最晚的一个为止（空的不参与），至少是 0。"""
    return round(max([0.0, *(end - t_start for end in ends if end is not None)]), 1)


def _lanes(taps: Iterable[tuple[float, int]]) -> list[list[Any]]:
    """按时间排好的点击 (时刻, 档) 并成段 [第一下, 最后一下, 档, 发出的下数]：连着同一档、而且相邻两下隔不超过
    LANE_GAP_S 的算一段。"""
    lanes: list[list[Any]] = []
    lane: list[Any] | None = None
    for t, stake in taps:
        if lane is not None and lane[2] == stake and t - lane[1] <= LANE_GAP_S:
            lane[1] = t
            lane[3] += 1
        else:
            lane = [t, t, stake, 1]
            lanes.append(lane)
    return lanes


def _most_used(used: dict[int, int]) -> int:
    """一只大怪的点击里用得最多的档；一样多取高的。used：档 -> 下数。"""
    return max(used, key=lambda stake: (used[stake], stake))


def _credit(prizes: Sequence[tuple[float, int]], readings: Sequence[tuple[float, int]]) -> list[tuple[float, bool]]:
    """每一笔奖励是哪一刻进余额的。prizes：按时间排好的奖励（什么时候知道有它的, 多少金币）：我们打掉的大怪在
    判定时、钥匙在出现时；readings：按时间排好的余额读数。返回和 prizes 一一对应的（进余额的时刻, 找到了没有）。

    奖励页要放几秒到二十几秒，钱在那之后才出现在余额里。奖励按知道的先后排队；余额比「队头知道以后的最低点」
    高出它的 CREDIT_SHARE，就是队头的到了，最低点跟着抬高一个奖励，再看下一笔。等了 CREDIT_WAIT_S 还没到的、
    读数完了还在等的：没找到，按知道以后 CREDIT_WAIT_S 算。

    认不准的一种：按平时的倍率打掉的，奖励只有几万，刚到就可能被后面高倍率点击的扣款盖住，要过一会儿才认出来，
    或者没找到。认出来之前，这笔小奖励在规则看的本场盈亏里算了两遍（余额里已经有它，又当它还在路上）：看本场盈亏的
    规则、赚到多少停、亏到多少停，可能早一两下或晚一两下才成立。"""
    found: list[tuple[float, bool]] = [(known + CREDIT_WAIT_S, False) for known, _ in prizes]
    waiting: deque[int] = deque()  # 在等的奖励是第几笔
    base = 0  # 队头知道那一刻的余额，之后跟着读数往下走
    last: int | None = None  # 上一笔读数
    upcoming, count = 0, len(prizes)
    for t, balance in readings:
        while upcoming < count and prizes[upcoming][0] <= t:
            waiting.append(upcoming)
            upcoming += 1
            if len(waiting) == 1:
                base = balance if last is None else last
        last = balance
        if not waiting:
            continue
        base = min(base, balance)
        while waiting:
            known, prize = prizes[waiting[0]]
            if t - known > CREDIT_WAIT_S:
                waiting.popleft()  # 没找到：留着知道以后 CREDIT_WAIT_S 那个数
            elif balance - base >= prize * CREDIT_SHARE:
                found[waiting.popleft()] = (t, True)
                base += prize
            else:
                break
    return found


def _boss(mole: tuple[Any, ...], taps: list[_Tap], means: _Means) -> _Boss:
    """一只大怪：它是怎么完的、打掉的那一下、倍数、实际的账。mole 是 mole_events 的一行，taps 是它的点击。"""
    mole_id, slot, class_name, outcome, reason, effect_role, t_appear, t_decided, reward, payout_db = mole
    ours = effect_role == "kill_self" and outcome in ("killed", "uncertain")
    if outcome == "killed":
        result = "killed" if effect_role == "kill_self" else "stolen"
    else:
        result = "escaped" if outcome == "escaped" else "uncertain"
    kind = KILL if ours else TIMEOUT if outcome == "escaped" else STOLEN if outcome == "killed" else UNCERTAIN
    last = taps[-1].t
    boss = _Boss(id=mole_id, class_name=class_name or "?", slot=slot, result=result, reason=reason, kind=kind,
                 ours=ours, t_appear=t_appear, t_decided=last if t_decided is None else max(t_decided, last),
                 taps=taps)
    if ours:
        # 打掉的那一下：最后一下对上扣款的受控点击；没有就取最后一下受控的；一下受控的都没有就取最后一下
        # （它是按平时的倍率打掉的，奖励照实际，不随规则变）
        held = [tap for tap in taps if tap.controlled]
        kill = next((tap for tap in reversed(held) if tap.label == PAID), held[-1] if held else taps[-1])
        kill.kill = kill.charged = True
        boss.kill = kill
        if reward is not None and kill.stake > 0:
            payout = reward / kill.stake
            if abs(payout - round(payout)) > 0.01:
                boss.note = "odd"  # 多半是记错了，比如宝库的钱记到了大怪头上
            elif payout_db is not None and abs(payout - payout_db) >= 0.5:
                boss.note = "refigured"  # 库里的倍数除的是最后一下点击的倍率
        else:
            payout, boss.note = means.of(class_name), "estimated"
        boss.payout = payout
        boss.prize = reward if reward is not None else round(payout * kill.stake)
    used: dict[int, int] = {}
    for tap in taps:
        used[tap.stake] = used.get(tap.stake, 0) + 1
        if tap.controlled:
            boss.controlled += 1
        if tap.charged:
            boss.paid += 1
            boss.cost += tap.stake
    boss.stake, boss.mixed = _most_used(used), len(used) > 1
    boss.settled = BossResult(kind, boss.paid, boss.payout)
    boss.net = boss.settled.net
    return boss


def _prepare(connection: sqlite3.Connection, session_id: int, means: _Means) -> _Game | None:
    """读一场，准备好重放：标出每一下扣没扣钱，建出每只大怪和每把钥匙，找到每笔奖励进余额的时刻，把事件按时间
    排好。没有这一场：None。"""
    session = connection.execute(
        "SELECT id, started_at, ended_at, t_start, t_end, config FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        return None
    tables = _tables(connection)
    try:
        config = json.loads(session["config"] or "{}")
    except ValueError:
        config = {}
    stake_low = _setting(config, "stake_low")
    low = stake_low or DEFAULT_LOW
    moles = _rows(connection,
                  "SELECT id, slot, class_name, outcome, reason, effect_role, t_appear, t_decided, reward, payout"
                  " FROM mole_events WHERE session_id = ?", (session_id,))
    # 必须按发出的时刻排：点击是每只怪判定时成批落库的，按 id 排是乱的
    clicks = _rows(connection, "SELECT id, mole_id, t_sent, stake, balance FROM clicks WHERE session_id = ?"
                               " ORDER BY t_sent, id", (session_id,))
    samples = _rows(connection, "SELECT t, balance FROM balance_samples WHERE session_id = ? AND balance > 0"
                                " ORDER BY t", (session_id,)) if "balance_samples" in tables else []
    bonuses = _rows(connection, "SELECT id, t_appear, stake, reward, payout FROM bonus_events WHERE session_id = ?"
                                " ORDER BY t_appear, id", (session_id,)) if "bonus_events" in tables else []

    # 六类大怪：站在大怪位置上的，龙头不算
    boss_ids = {mole[0] for mole in moles if mole[1] < 0 and mole[1] != DRAGON_SLOT}

    # 标实扣：这一场全部点击（含小怪、龙头）按时间喂一遍，中间插进余额。每一下带着的余额是它之前最后确认的
    # 那一笔；读成 0 或负数的当没读到
    labels = _Labels()
    feed, tapped = labels.balance, labels.tap
    sent: list[float] = []  # 每一下发出的时刻
    seen: list[tuple[float, int]] = []  # 点击带着的余额读数
    on_boss: list[tuple[int, int, float, int]] = []  # 大怪上的：(点击的编号, 大怪的编号, 时刻, 倍率)
    place: list[int] = []  # 每一下是大怪上的第几下；不是大怪上的是 -1
    upcoming, count = 0, len(samples)
    for number, (tap_id, mole_id, t, stake, balance) in enumerate(clicks):
        if not number & _YIELD:
            time.sleep(0)
        while upcoming < count and samples[upcoming][0] <= t:
            feed(*samples[upcoming])
            upcoming += 1
        if balance is not None and balance > 0:
            feed(t, balance)
            seen.append((t, balance))
        boss = mole_id in boss_ids
        tapped(t, stake, tap_id, boss=boss, readable=stake is not None and stake > low)
        sent.append(t)
        if boss:
            place.append(len(on_boss))
            on_boss.append((tap_id, mole_id, t, stake if stake is not None and stake > 0 else 0))
        else:
            place.append(-1)
    for sample in samples[upcoming:]:
        feed(*sample)
    labels.flush()

    # 每只大怪的点击
    label, seen_at = labels.label, labels.seen
    taps: list[_Tap] = []
    owner: list[int] = []  # 每一下是哪只大怪的
    of_mole: dict[int, list[_Tap]] = {}
    tally = {PAID: 0, FREE: 0, UNREAD: 0, NA: 0}
    for tap_id, mole_id, t, stake in on_boss:
        found = label[tap_id]
        tally[found] += 1
        tap = _Tap(tap_id, t, stake, found, stake > low, seen_at.get(tap_id, t), found == PAID or found == NA)
        taps.append(tap)
        owner.append(mole_id)
        of_mole.setdefault(mole_id, []).append(tap)
    bosses = [_boss(mole, of_mole[mole[0]], means) for mole in moles if mole[0] in of_mole]
    bosses.sort(key=lambda boss: (boss.t_decided, boss.id))
    by_id: dict[int, _Boss] = {}
    for index, boss in enumerate(bosses):
        boss.index = index
        by_id[boss.id] = boss

    # 钥匙：带来它的那一下是全场点击里它出现之前的最后一下
    vaults: list[_Vault] = []
    for bonus_id, t_appear, stake, reward, payout in bonuses:
        if payout is None or reward is None or stake is None or stake <= 0:
            continue  # 没读到奖励的多半是认错了的
        before = bisect_right(sent, t_appear) - 1
        vault = _Vault(bonus_id, len(vaults), t_appear, stake, float(payout), reward,
                       sent[before] if before >= 0 else t_appear)
        vaults.append(vault)
        tap = taps[place[before]] if before >= 0 and place[before] >= 0 else None
        if (tap is not None and tap.controlled and tap.stake == stake
                and VAULT_PAYOUT_MIN <= payout <= VAULT_PAYOUT_MAX):
            vault.scaled = True
            tap.vaults += (vault,)

    # 余额：读数是样本和每一下点击带着的合起来（同一时刻样本在后）。曲线在样本的时刻取点；没有样本的场次
    # （有余额曲线之前的）用点击带着的
    readings = sorted(seen + samples, key=itemgetter(0))
    curve = samples or seen
    start = curve[0][1] if curve else None
    end = curve[-1][1] if curve else None
    # 奖励进余额的时刻：我们打掉的大怪（判定时知道）和钥匙（出现时知道）排成一队来找
    prizes: list[tuple[float, int, int, Any]] = [(boss.t_decided, 0, boss.index, boss) for boss in bosses if boss.ours]
    prizes.extend((vault.t, 1, vault.index, vault) for vault in vaults)
    prizes.sort()
    credits = _credit([(known, who.prize if which == 0 else who.reward) for known, which, _, who in prizes], readings)
    for (_, _, _, who), (t_credit, credited) in zip(prizes, credits):
        who.t_credit, who.credited = t_credit, credited

    # 事件：先按 (时刻, 种类, 序号) 排，再给每个事件配上那一刻实际的本场盈亏。序号在同一种里不重复，所以排序
    # 比不到后面的对象
    keyed: list[tuple[float, int, int, Any, Any]] = [
        (tap.t, _TAP, number, tap, by_id[owner[number]]) for number, tap in enumerate(taps)]
    # 扣款晚于点击出现在余额里的：到那一刻才把它算进实际的余额里（这之前它只在账上）
    keyed.extend((tap.seen, _SEEN, number, tap, None) for number, tap in enumerate(taps)
                 if tap.charged and tap.seen > tap.t)
    for boss in bosses:
        late = boss.t_decided <= boss.taps[-1].t
        keyed.append((boss.t_decided, _LATE_DECIDE if late else _DECIDE, boss.index, boss, None))
        if boss.ours and boss.t_credit > boss.t_decided:  # 判定的那一刻就到了的：判定时一并算
            keyed.append((boss.t_credit, _CREDIT, boss.index, boss, None))
    for vault in vaults:
        keyed.append((vault.t, _VAULT if vault.t > vault.trigger else _LATE_VAULT, vault.index, vault, None))
        if vault.t_credit > vault.t:  # 出现的那一刻就到了的：出现时一并算
            keyed.append((vault.t_credit, _OPENED, vault.index, vault, None))
    keyed.extend((t, _SAMPLE, number, None, None) for number, (t, _) in enumerate(curve))
    keyed.sort()
    events: list[_Event] = []
    marks: list[tuple[float, int]] = []
    actual = 0  # 这一刻或之前最后一笔读数 − 本金
    upcoming, count = 0, len(readings)
    for t, kind, _, who, boss in keyed:
        while upcoming < count and readings[upcoming][0] <= t:
            actual = readings[upcoming][1] - start
            upcoming += 1
        events.append((kind, t, actual, who, boss))
        if kind == _SAMPLE:
            marks.append((t, actual))

    gain = None if start is None else end - start
    lowest = min([0, *(value for _, value in marks)])
    highest = max([0, *(value for _, value in marks)])
    totals = _Totals(
        gain=gain, low=None if start is None else lowest, high=None if start is None else highest,
        boss_cost=sum(boss.cost for boss in bosses), boss_reward=sum(boss.prize for boss in bosses),
        taps=sum(boss.paid for boss in bosses), kills=sum(1 for boss in bosses if boss.ours),
        timeouts=sum(1 for boss in bosses if boss.kind == TIMEOUT),
        net=math.fsum(boss.net for boss in bosses))
    return _Game(
        id=session["id"], started_at=session["started_at"], ended_at=session["ended_at"], t_start=session["t_start"],
        lasted_s=_lasted(session["t_start"], session["t_end"], max((mole[7] for mole in moles if mole[7] is not None),
                                                                   default=None), samples[-1][0] if samples else None),
        stake_low=stake_low, stake_boss=_setting(config, "stake_boss"), low=low, start=start, end=end, bosses=bosses,
        vaults=vaults, events=events, marks=marks, lanes=_lanes((tap.t, tap.stake) for tap in taps), labels=tally,
        controlled=sum(1 for tap in taps if tap.controlled), actual=totals)


# -- 重放 ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Stop:
    """规则提前停了：之后的大怪在规则下没打。"""

    t: float  # 场次的时钟
    why: str  # RULE / GAIN / LOSS / BROKE
    rule_id: str | None  # RULE：是哪条规则
    boss_id: int | None  # 是在哪只大怪判定时停的；发点击之前停的为 None


@dataclass(slots=True)
class _Detail:
    """重放时逐只、逐点记下来的：只有要给页面看的那一遍才记。"""

    used: list[dict[int, int] | None]  # 每只大怪规则下各档发出的下数；None：它的点击全在规则停了以后
    cost: list[int]  # 每只大怪规则下扣的钱
    won: list[int]  # 每只大怪规则下拿回的钱
    fired: list[tuple[str, ...]]  # 每只大怪判定时触发的规则
    after: list[int | None]  # 每只大怪判定后规则要用的档；判定在规则停了以后（或者就停在它这里）：None
    vaults: dict[int, int]  # 钥匙是第几把 -> 规则下的奖励（规则停之前带来的才有）
    curve: list[_Point]
    lanes: list[list[Any]]
    pinned: int | None = None  # 曲线上规则停的那个点是第几个


@dataclass(slots=True)
class _Outcome:
    """一场按一个方案重放出来的。"""

    totals: _Totals
    diff: int  # 规则下的最终盈亏 − 实际的
    fires: dict[str, int]  # 规则 id -> 触发次数
    stopped: _Stop | None
    detail: _Detail | None


def _replay(game: _Game, plan: Plan, *, detail: bool) -> _Outcome:
    """把一场（读到了余额的：game.start 不是 None）按方案重放一遍。detail：连逐只的账、曲线、档位段一起记
    （给页面看的那一遍）；否则只要合计。

    钱记在四个数上：
        dc      成本差之和：扣款已经出现在余额里的那些实扣的受控点击，「实际档 − 规则档」
        flying  发出去了、扣款还没出现在余额里的那些下，规则下一共要扣多少（余额的读数比点击晚一两下）
        dr      已经进账的奖励差之和：「规则下的奖励 − 实际的奖励」
        owed    知道了、钱还没进余额的那些奖励（规则下的）之和：判定了的大怪、出现了的钥匙
    画在曲线上的 = 实际的本场盈亏 + dc + dr：和实际的余额读数一样晚一两下，所以档一样时两条线重合；
    规则账上手里的钱 = 它 − flying：余额够不够看的是这个；
    再加上 owed，就是已经知道的本场盈亏：规则和止盈止损看的是这个（刚打掉的那只的奖励算在里面）。

    追分照实时的做法看画在曲线上的那个数（读到的余额）：离「赚了就停」还差 goal − 它。实时的追分把已经在用的那一档
    多留一会儿（stake_rules.chased 的 have），「已经在用」是游戏里现在的倍率；大怪走了、桌上没有大怪时游戏会调回平时
    的倍率，所以这里只认接着打同一只、或者上一只还没完下一只就出来了的那一下（prior）。"""
    start, gain = game.start, game.actual.gain
    if start is None or gain is None:
        raise ValueError("没有余额的场次重放不了")
    run = RuleRun(plan)
    settle = run.settle
    floor, cap, bankroll, low, chase = plan.floor, plan.cap, plan.bankroll, game.low, plan.chase
    goal, loss_line = gain_line(plan, start), plan.stop_loss_wan * _WAN
    prior: tuple[_Boss, int] | None = None  # 上一下受控的点击：点在哪一只上、用的哪一档；之后有不受控的为 None
    dc = dr = owed = flying = 0
    late: dict[int, int] = {}  # 扣款还没出现在余额里的：点击的编号 -> 规则档
    # 知道了还没进账的奖励：大怪是第几只（钥匙是 −1 − 第几把）-> (实际的奖励, 规则下的奖励)
    pending: dict[int, tuple[int, int]] = {}
    struck: dict[int, int] = {}  # 打掉的那一下已经发出、还没判定的：大怪是第几只 -> 规则下的奖励
    armed: dict[int, int] = {}  # 带来它的那一下已经发出、还没出现的随规则缩放的钥匙：是第几把 -> 规则下的奖励
    shown: set[int] = set()  # 已经出现的钥匙：是第几把
    cost = reward = taps = kills = timeouts = 0
    payouts = 0.0  # 打掉的那一下已经发出的大怪的倍数之和：大怪盈亏（次）= 它 − 扣了钱的下数
    lowest = highest = 0  # 规则下曲线的最低点、最高点
    money = 0  # 最后一个取样点上规则那条线的数
    stop: _Stop | None = None
    stopped_at = 0  # 停的那一刻实际的本场盈亏
    count = len(game.bosses)
    note = _Detail(used=[None] * count, cost=[0] * count, won=[0] * count, fired=[()] * count,
                   after=[None] * count, vaults={}, curve=[], lanes=[]) if detail else None
    lane: list[Any] | None = None
    events = game.events
    position = 0
    for position, (kind, t, actual, who, boss) in enumerate(events):
        if not position & _YIELD:
            time.sleep(0)
        if kind == _TAP:
            stake = who.stake
            if who.controlled:
                held = actual + dc + dr - flying
                tier = want = run.stake  # 规则给的档
                if chase and goal:
                    have = None if prior is None or (prior[0] is not boss and boss.t_appear > prior[0].t_decided) \
                        else prior[1]
                    want = min(chased(tier, goal - (actual + dc + dr), chase, have=have), cap)
                ruled = affordable(want, floor=floor, low=low, bankroll=bankroll, balance=start + held)
                # 追分加上去的档：钱不够点这一下、或者点了就亏到线时往下退，最多退到规则给的档（实时也是先退档，
                # 退到 stake_boss 也不够才停）
                while ruled > tier and (start + held < ruled or (loss_line and held + owed - ruled <= -loss_line)):
                    ruled = STAKES[STAKES.index(ruled) - 1]
                # 发出之前看要不要停：钱不够点这一下；点了就亏到线；已经赚到数
                if start + held < ruled:
                    stop = _Stop(t, BROKE, None, None)
                elif loss_line and held + owed - ruled <= -loss_line:
                    stop = _Stop(t, LOSS, None, None)
                elif goal and held + owed >= goal:
                    stop = _Stop(t, GAIN, None, None)
                if stop is not None:
                    stopped_at = actual
                    break
                prior = (boss, ruled)
            else:
                ruled = stake  # 不受控的照实际
                prior = None  # 按平时的倍率点了一下：游戏里的倍率已经调下来了
            if who.charged:
                if who.seen > t:
                    late[who.id] = ruled  # 它的扣款要到 seen 那一刻才出现在实际的余额里
                    flying += ruled
                else:
                    dc += stake - ruled
                cost += ruled
                taps += 1
            if who.kill:
                # 打掉的那一下的档决定奖励；它不受控时奖励照实际
                won = round(boss.payout * ruled) if who.controlled else boss.prize
                struck[boss.index] = won
                reward += won
                payouts += boss.payout
                kills += 1
            for vault in who.vaults:
                armed[vault.index] = round(vault.payout * ruled)
            if note is not None:
                index = boss.index
                used = note.used[index]
                if used is None:
                    used = note.used[index] = {}
                used[ruled] = used.get(ruled, 0) + 1
                if who.charged:
                    note.cost[index] += ruled
                if who.kill:
                    note.won[index] = struck[index]
                if lane is not None and lane[2] == ruled and t - lane[1] <= LANE_GAP_S:
                    lane[1] = t
                    lane[3] += 1
                else:
                    lane = [t, t, ruled, 1]
                    note.lanes.append(lane)
        elif kind == _SEEN:
            ruled = late.pop(who.id)
            flying -= ruled
            dc += who.stake - ruled
        elif kind == _SAMPLE:
            money = actual + dc + dr
            if money < lowest:
                lowest = money
            elif money > highest:
                highest = money
            if note is not None:
                note.curve.append((t, actual, money))
        elif kind == _DECIDE or kind == _LATE_DECIDE:
            index = who.index
            if who.ours:
                won = struck.pop(index)
                if who.t_credit > who.t_decided:
                    pending[index] = (who.prize, won)
                    owed += won
                else:
                    dr += won - who.prize  # 判定的这一刻钱已经在余额里了
            elif who.kind == TIMEOUT:
                timeouts += 1
            known = actual + dc + dr - flying + owed
            fired = settle(who.settled, known)
            if note is not None:
                note.fired[index] = tuple(one.rule_id for one in fired)
            if run.stopped:
                stop = _Stop(t, RULE, run.stopped_by, who.id)
            elif goal and known >= goal:
                stop = _Stop(t, GAIN, None, who.id)
            elif loss_line and known <= -loss_line:
                stop = _Stop(t, LOSS, None, who.id)
            if stop is not None:
                stopped_at = actual
                break
            if note is not None:
                note.after[index] = run.stake
        elif kind == _CREDIT:
            prize, won = pending.pop(who.index)
            dr += won - prize
            owed -= won
        elif kind == _OPENED:
            prize, won = pending.pop(-1 - who.index)
            dr += won - prize
            owed -= won
        else:  # 钥匙出现了：随规则缩放的按带来它的那一下的规则档，别的照实际
            index = who.index
            won = armed.pop(index) if who.scaled else who.reward
            shown.add(index)
            if who.t_credit > t:
                pending[-1 - index] = (who.reward, won)
                owed += won
            else:
                dr += won - who.reward  # 出现的这一刻钱已经在余额里了
            if note is not None:
                note.vaults[index] = won

    if stop is not None:
        # 停在这里：账上手里的钱（还没出现在余额里的扣款也扣掉），加上已经知道、钱还没到的奖励，加上打掉的那一下
        # 发出了还没判定的大怪的奖励，再加上带来它的那一下已经发出、还没出现的钥匙（照实际的钥匙：带来它的点击
        # 在停之前；停在一下点击之前的，那一下本身没有发出）。后面的事件不再看：后面的大怪在规则下没打
        sent_by = stop.t if stop.boss_id is not None else math.nextafter(stop.t, -math.inf)
        coming = dict(armed)
        coming.update((vault.index, vault.reward) for vault in game.vaults
                      if not vault.scaled and vault.index not in shown and vault.trigger <= sent_by)
        final = stopped_at + dc + dr - flying + owed + sum(struck.values()) + sum(coming.values())
        if note is not None:
            note.vaults.update(coming)
            note.pinned = len(note.curve)
            note.curve.append((stop.t, stopped_at, final))
            note.curve.extend((t, actual, None) for kind, t, actual, _, _ in events[position:] if kind == _SAMPLE)
    else:
        final = gain + dc + dr
        if note is not None and final != money:
            # 最后一笔余额之后还有点击或进账：补一个点，线的末端和合计是同一个数。没找到进账的奖励按知道以后
            # CREDIT_WAIT_S 算，可能落在这一场结束以后：这个点不画到结束以后去
            last = max(game.marks[-1][0], min(events[-1][1], game.t_start + game.lasted_s))
            note.curve.append((last, gain, final))
    totals = _Totals(final, min(lowest, final), max(highest, final), cost, reward, taps, kills, timeouts,
                     payouts - taps)
    return _Outcome(totals=totals, diff=final - gain, fires=dict(run.fires), stopped=stop, detail=note)


def _thin(points: list[_Point], pinned: int | None) -> list[_Point]:
    """按时间排好的曲线点最多留下 CURVE_POINTS 个：把时间均分成 CURVE_PIECES 段，每段留下头、尾、实际的最低和
    最高、规则下的最低和最高（涨跌的尖不会被抹掉）；pinned（规则停的那个点）一定留着。一段最多留 6 个，两条线
    的尖都错开时会超过，这时改分成少一些的段。不超过 CURVE_POINTS 个时原样返回。"""
    if len(points) <= CURVE_POINTS:
        return points
    kept: list[int] = []
    for pieces in (CURVE_PIECES, (CURVE_POINTS - 1) // 6):
        kept = _picked(points, pieces, pinned)
        if len(kept) <= CURVE_POINTS:
            break
    return [points[index] for index in kept]


def _picked(points: list[_Point], pieces: int, pinned: int | None) -> list[int]:
    """_thin 留下哪些点（下标，从小到大）。"""
    first, last = points[0][0], points[-1][0]
    width = (last - first) / pieces or 1.0
    kept: list[int] = []
    begin, total = 0, len(points)
    while begin < total:
        piece = min(int((points[begin][0] - first) / width), pieces - 1)
        end = begin + 1
        while end < total and min(int((points[end][0] - first) / width), pieces - 1) == piece:
            end += 1
        chunk = range(begin, end)
        keep = {begin, end - 1, min(chunk, key=lambda index: points[index][1]),
                max(chunk, key=lambda index: points[index][1])}
        ruled = [index for index in chunk if points[index][2] is not None]
        if ruled:
            keep.add(min(ruled, key=lambda index: points[index][2]))
            keep.add(max(ruled, key=lambda index: points[index][2]))
        if pinned is not None and begin <= pinned < end:
            keep.add(pinned)
        kept.extend(sorted(keep))
        begin = end
    return kept


# -- 重放一场：接口的返回体 ------------------------------------------------------------------------


def run_session(connection: sqlite3.Connection | None, session_id: int, plan: Plan | None) -> dict[str, Any] | None:
    """重放一场：接口 /api/whack/replay/run 的返回体（没有 ok 那一项）。plan 为 None、或者这一场一笔余额都没
    读到（重放不了）：只出实际那一半，规则的那些项是 None / 空的。没有这一场（或者没有库）：None。

    时刻都是场次开始后的秒数，保留两位；金额都是金币。base 是「只用起始档」：同一个方案去掉规则再放一遍。"""
    game = None if connection is None else _prepare(connection, session_id, _Means(connection))
    if game is None:
        return None
    if plan is None or game.start is None:
        ruled = base = None
    else:
        ruled = _replay(game, plan, detail=True)
        base = _replay(game, replace(plan, rules=()), detail=False)
    note = None if ruled is None else ruled.detail
    stop = None if ruled is None else ruled.stopped
    t0 = game.t_start

    def since(t: float) -> float:
        return round(t - t0, 2)

    def ledger(boss: _Boss) -> dict[str, Any] | None:
        """这只大怪规则下的账；没有方案、或者它的点击全在规则停了以后：None。"""
        used = None if note is None else note.used[boss.index]
        if note is None or used is None:
            return None
        return {"stake": _most_used(used), "mixed": len(used) > 1, "cost": note.cost[boss.index],
                "reward": note.won[boss.index]}

    def vault_reward(vault: _Vault) -> int | None:
        """这把钥匙规则下的奖励；没有方案、或者规则在带来它的那一下之前已经停了：None。"""
        return None if note is None else note.vaults.get(vault.index)

    if note is None:
        points = _thin([(t, actual, None) for t, actual in game.marks], None)
    else:
        points = _thin(note.curve, note.pinned)
    vault_total = sum(vault.reward for vault in game.vaults)
    gain = game.actual.gain
    return {
        "session": {"id": game.id, "started_at": game.started_at, "ended_at": game.ended_at,
                    "duration_s": game.lasted_s, "stake_low": game.stake_low, "stake_boss": game.stake_boss,
                    "start": game.start, "end": game.end},
        "actual": game.actual.to_json(),
        "base": None if base is None else base.totals.to_json(),
        "rule": None if ruled is None else ruled.totals.to_json(),
        "diff": None if ruled is None else ruled.diff,
        "fires": [] if ruled is None else [{"rule_id": rule_id, "count": times}
                                           for rule_id, times in ruled.fires.items()],
        "stopped": None if stop is None else {"t": since(stop.t), "why": stop.why, "rule_id": stop.rule_id,
                                               "boss_id": stop.boss_id},
        "bosses": [{
            "id": boss.id, "class_name": boss.class_name, "slot": boss.slot, "result": boss.result,
            "reason": boss.reason, "ours": boss.ours, "t_appear": since(boss.t_appear),
            "t_first": since(boss.taps[0].t), "t_last": since(boss.taps[-1].t), "t_decided": since(boss.t_decided),
            "sent": len(boss.taps), "paid": boss.paid, "controlled": boss.controlled,
            "payout": None if boss.payout is None else round(boss.payout, 2), "payout_note": boss.note,
            "net": round(boss.net, 2),
            "actual": {"stake": boss.stake, "mixed": boss.mixed, "cost": boss.cost, "reward": boss.prize},
            "rule": ledger(boss),
            "fired": [] if note is None else list(note.fired[boss.index]),
            "stake_after": None if note is None else note.after[boss.index],
        } for boss in sorted(game.bosses, key=lambda boss: (boss.taps[0].t, boss.id))],
        "bonuses": [{"id": vault.id, "t": since(vault.t), "stake": vault.stake, "payout": vault.payout,
                     "reward": vault.reward, "scaled": vault.scaled, "rule_reward": vault_reward(vault)}
                    for vault in game.vaults],
        "curve": [[since(t), actual, held] for t, actual, held in points],
        "lanes": {"actual": [[since(first), since(last), stake, taps] for first, last, stake, taps in game.lanes],
                  "rule": None if note is None else [[since(first), since(last), stake, taps]
                                                     for first, last, stake, taps in note.lanes]},
        "notes": {
            "labels": dict(game.labels),
            "estimated": sum(1 for boss in game.bosses if boss.note == "estimated"),
            "odd": sum(1 for boss in game.bosses if boss.note == "odd"),
            "refigured": sum(1 for boss in game.bosses if boss.note == "refigured"),
            "uncredited": sum(1 for boss in game.bosses if boss.ours and not boss.credited),
            "vaults": len(game.vaults),
            "vaults_scaled": sum(1 for vault in game.vaults if vault.scaled),
            "ledger_gap": None if gain is None else gain - (
                game.actual.boss_reward - game.actual.boss_cost + vault_total),
        },
    }


# -- 按只算的账：打乱顺序对照 ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Block:
    """一只大怪当成一整块：打乱顺序对照用的账（block_run）。"""

    kind: str  # KILL / TIMEOUT / STOLEN / UNCERTAIN
    taps: int  # 算扣了钱的下数（给规则看的）
    n: int  # 其中受控的下数（花钱的）
    payout: float | None  # 倍数（给规则看的）
    pay: float  # 拿回多少个倍率：打掉的那一下受控时是倍数，否则 0；再加上它的点击带来的、随规则缩放的钥匙的倍数


def _blocks(game: _Game) -> list[Block]:
    """一场的大怪，一只一块，按判定的先后。"""
    blocks = []
    for boss in game.bosses:
        pay = boss.payout if boss.kill is not None and boss.kill.controlled and boss.payout is not None else 0.0
        pay += sum(vault.payout for tap in boss.taps for vault in tap.vaults)
        blocks.append(Block(kind=boss.kind, taps=boss.paid, n=sum(1 for tap in boss.taps if tap.controlled and tap.charged),
                            payout=boss.payout, pay=pay))
    return blocks


def block_run(blocks: Iterable[Block], plan: Plan, *, low: int, start: int | None) -> int:
    """按只算的账：这些大怪照这个先后、按方案打下来的盈亏（金币）。这本账只有大怪，盈亏从 0 起；一只大怪从头到
    尾用它开打时的那一档（逐下重放里一只中途可能换档，这里简化了）。low：那一场平时的倍率；start：本金，
    None 是不管余额（「赚到本金的百分之几就停」也就不算）。

    开打时的那一档和逐下重放的定法一样：规则给的档，开了追分时按离「赚了就停」还差多少往上加（不超过最高档），
    再按余额倍数往下退；追分加上去的档钱不够点一下、或者点一下就亏到线时退回去，最多退到规则给的档。一只开打时
    游戏里是平时的倍率，所以追分不多留已经在用的那一档（chased 不给 have）。"""
    run = RuleRun(plan)
    settle = run.settle
    floor, cap, bankroll, chase = plan.floor, plan.cap, plan.bankroll, plan.chase
    goal, loss_line = gain_line(plan, start), plan.stop_loss_wan * _WAN
    pnl = 0
    for block in blocks:
        if run.stopped:
            break
        if goal and pnl >= goal:
            break
        if loss_line and pnl <= -loss_line:
            break
        tier = run.stake
        want = min(chased(tier, goal - pnl, chase), cap) if chase and goal else tier
        stake = affordable(want, floor=floor, low=low, bankroll=bankroll,
                           balance=None if start is None else start + pnl)
        while stake > tier and ((start is not None and start + pnl < stake)
                                or (loss_line and pnl - stake <= -loss_line)):
            stake = STAKES[STAKES.index(stake) - 1]
        if start is not None and start + pnl < stake:
            break
        pnl += round(block.pay * stake) - block.n * stake
        settle(BossResult(block.kind, block.taps, block.payout), pnl)
    return pnl


def _percentile(ordered: Sequence[int], percent: int) -> int:
    """排好序的数里第 percent 个百分位：第 ceil(percent ÷ 100 × 个数) 个，夹在范围里。"""
    return ordered[min(max(-(-percent * len(ordered) // 100) - 1, 0), len(ordered) - 1)]


def _bins(real: int, drawn: Sequence[int]) -> list[dict[str, int]]:
    """打乱结果的分布：把真实顺序和全部打乱结果的范围均分成几格（最多 SHUFFLE_BINS 格，也不多于打乱的次数），
    每格数落在里面的打乱结果。全部相等时一格。格的边界是整数金币；正好落在边界上的归右边那一格，最右边的
    边界归最后一格。"""
    lowest, highest = min(real, *drawn), max(real, *drawn)
    count = max(1, min(SHUFFLE_BINS, len(drawn), highest - lowest))
    edges = [lowest + (highest - lowest) * number // count for number in range(count + 1)]
    counts = [0] * count
    for value in drawn:
        counts[min(bisect_right(edges, value) - 1, count - 1)] += 1
    return [{"from": edges[number], "to": edges[number + 1], "count": counts[number]} for number in range(count)]


def shuffle(connection: sqlite3.Connection | None, plan: Plan, *, session_id: int | None,
            times: int = SHUFFLE_TIMES, seed: int = 1, skip: Iterable[int] = ()) -> dict[str, Any] | None:
    """打乱顺序对照：规则比只用起始档多赚的，是它看出了先后顺序里的什么，还是运气。接口
    /api/whack/replay/shuffle 的返回体（没有 ok 那一项）。

    session_id：打乱哪一场（没有这一场：None）；None 是全部有可重放的场次（skip 里的不算），各场在场内打乱。
    看的数是「按只算的账，规则下 − 只用起始档」，各场相加：real 是真实顺序的，另外把大怪的先后随机打乱 times 次
    （同一个 seed 结果相同），给出这些结果的平均、标准差、分位、最低最高、分布，以及真实顺序排在里面的百分位
    （rank，0–100：比它小的算一个、和它相等的算半个）。方案没有规则时全是 0。"""
    if not 1 <= times <= SHUFFLE_TIMES_MAX:
        raise ValueError(f"打乱的次数要在 1 到 {SHUFFLE_TIMES_MAX} 之间")
    games: list[tuple[list[Block], int, int | None]] = []  # 每一场：(大怪, 平时的倍率, 本金)
    if connection is not None:
        means = _Means(connection)
        if session_id is not None:
            game = _prepare(connection, session_id, means)
            if game is None:
                return None
            if game.replayable:
                games.append((_blocks(game), game.low, game.start))
        else:
            left_out = frozenset(skip)
            for (one,) in _rows(connection, "SELECT id FROM sessions ORDER BY id"):
                game = None if one in left_out else _prepare(connection, one, means)
                if game is not None and game.replayable:
                    games.append((_blocks(game), game.low, game.start))
    elif session_id is not None:
        return None
    bare = replace(plan, rules=())

    def edge(blocks: Sequence[Block], low: int, start: int | None) -> int:
        """这个先后下，规则比只用起始档多赚的。"""
        time.sleep(0)
        return block_run(blocks, plan, low=low, start=start) - block_run(blocks, bare, low=low, start=start)

    real = sum(edge(blocks, low, start) for blocks, low, start in games)
    rng = random.Random(seed)
    drawn = sorted(sum(edge(rng.sample(blocks, len(blocks)), low, start) for blocks, low, start in games)
                   for _ in range(times))
    mean = math.fsum(drawn) / times
    below = sum(1 for value in drawn if value < real)
    equal = sum(1 for value in drawn if value == real)
    return {
        "session_id": session_id, "times": times, "seed": seed, "sessions": len(games),
        "bosses": sum(len(blocks) for blocks, _, _ in games), "real": real, "mean": round(mean),
        "sd": round(math.sqrt(math.fsum((value - mean) ** 2 for value in drawn) / (times - 1))) if times > 1 else 0,
        "p5": _percentile(drawn, 5), "p50": _percentile(drawn, 50), "p95": _percentile(drawn, 95),
        "low": drawn[0], "high": drawn[-1], "rank": round((below + 0.5 * equal) / times * 100, 1),
        "bins": _bins(real, drawn),
    }


# -- 场次列表、全部场次 ----------------------------------------------------------------------------


def list_sessions(connection: sqlite3.Connection | None) -> list[dict[str, Any]]:
    """库里的场次，最新的在前；每场：什么时候、多久、六类大怪里点过的 / 我们打掉的 / 超时的只数、余额样本的
    第一笔和最后一笔（没有为 None）、那一场开始时平时的倍率和打大怪的倍率（没有为 None）。没有库：空的。"""
    if connection is None:
        return []
    if "balance_samples" in _tables(connection):
        one = "(SELECT b.{what} FROM balance_samples b WHERE b.session_id = s.id AND b.balance > 0 ORDER BY b.t{way} LIMIT 1)"
        opening, closing = one.format(what="balance", way=""), one.format(what="balance", way=" DESC")
        last_sample = one.format(what="t", way=" DESC")
    else:
        opening = closing = last_sample = "NULL"
    rows = connection.execute(
        "SELECT s.id, s.started_at, s.ended_at, s.t_start, s.t_end, s.config, m.last, m.bosses, m.kills, m.timeouts,"
        f" {opening} AS opening, {closing} AS closing, {last_sample} AS last_sample"
        " FROM sessions s LEFT JOIN ("
        "  SELECT session_id, MAX(t_decided) AS last, SUM(boss) AS bosses,"
        "   SUM(boss AND effect_role = 'kill_self' AND outcome IN ('killed', 'uncertain')) AS kills,"
        "   SUM(boss AND outcome = 'escaped') AS timeouts"
        "  FROM (SELECT *, slot < 0 AND slot != ? AND clicks > 0 AS boss FROM mole_events) GROUP BY session_id"
        " ) m ON m.session_id = s.id ORDER BY s.id DESC", (DRAGON_SLOT,)).fetchall()
    sessions = []
    for row in rows:
        try:
            config = json.loads(row["config"] or "{}")
        except ValueError:
            config = {}
        sessions.append({
            "id": row["id"], "started_at": row["started_at"], "ended_at": row["ended_at"],
            "lasted_s": _lasted(row["t_start"], row["t_end"], row["last"], row["last_sample"]),
            "bosses": row["bosses"] or 0, "kills": row["kills"] or 0, "timeouts": row["timeouts"] or 0,
            "start": row["opening"], "end": row["closing"],
            "stake_low": _setting(config, "stake_low"), "stake_boss": _setting(config, "stake_boss"),
        })
    return sessions


_SUM_KEYS = ("boss_cost", "boss_reward", "taps", "kills", "timeouts")


def _sum(parts: Sequence[_Totals]) -> dict[str, Any]:
    """各场的合计相加：本场盈亏只加有余额的那些场（一场有余额的都没有：None）。"""
    gains = [part.gain for part in parts if part.gain is not None]
    return {"gain": sum(gains) if gains else None,
            **{key: sum(getattr(part, key) for part in parts) for key in _SUM_KEYS}}


def run_all(connection: sqlite3.Connection | None, plan: Plan, *, skip: Iterable[int] = ()) -> dict[str, Any]:
    """全部场次各重放一遍（场次从早到晚）：接口 /api/whack/replay/run-all 的返回体（没有 ok 那一项）。每一场按
    方案放一遍、按「只用起始档」（同一个方案去掉规则）放一遍，只要合计。skip 里的场次（正在打的那一场）不算，
    进 skipped（why 是 running）；没有受规则管的点击、或者一笔余额都没读到的场次没有可重放的，也进 skipped
    （why 是 empty）。没有库：空的。"""
    began = time.perf_counter()
    left_out = frozenset(skip)
    bare = replace(plan, rules=())
    sessions: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    actual: list[_Totals] = []
    based: list[_Totals] = []
    ruled: list[_Totals] = []
    fires = {rule.id: 0 for rule in plan.rules}
    better = worse = same = 0
    means = None if connection is None else _Means(connection)
    for (session_id,) in ([] if connection is None else _rows(connection, "SELECT id FROM sessions ORDER BY id")):
        if session_id in left_out:
            skipped.append({"id": session_id, "why": "running"})
            continue
        game = _prepare(connection, session_id, means)
        if game is None:
            continue  # 读的时候这一场正好被移走了
        if not game.replayable:
            skipped.append({"id": session_id, "why": "empty"})
            continue
        base = _replay(game, bare, detail=False)
        rule = _replay(game, plan, detail=False) if plan.rules else base  # 没有规则：两遍是一回事
        gain, plain = rule.totals.gain, base.totals.gain
        edge = gain - plain
        if edge > 0:
            better += 1
        elif edge < 0:
            worse += 1
        else:
            same += 1
        for rule_id, times in rule.fires.items():
            fires[rule_id] += times
        actual.append(game.actual)
        based.append(base.totals)
        ruled.append(rule.totals)
        sessions.append({
            "id": game.id, "started_at": game.started_at, "lasted_s": game.lasted_s, "bosses": len(game.bosses),
            "actual": game.actual.gain, "base": plain, "rule": gain, "edge": edge, "taps": rule.totals.taps,
            "fired": sum(rule.fires.values()), "stopped": None if rule.stopped is None else rule.stopped.why,
        })
    return {
        "sessions": sessions,
        "total": {"sessions": len(sessions), "actual": _sum(actual), "base": _sum(based), "rule": _sum(ruled)},
        "better": better, "worse": worse, "same": same,
        "fires": [{"rule_id": rule_id, "count": times} for rule_id, times in fires.items()],
        "skipped": skipped,
        "took_ms": round((time.perf_counter() - began) * 1000),
    }
