"""点在大怪上的每一下到底扣没扣钱：拿画面上的余额来对。

「大怪盈亏」（倍数 − 击打数）里的击打数以前是发出去的下数。大怪超时退场的那一小段、刚被打倒还站着的那一小段，
画面上和平常一样，照样在点，游戏却不收钱，发出去的就比实际花的多（第 131 场一只火焰鸟发了 32 下，只扣了 24 下）。
这里按扣的钱算：确认的余额少了多少，就按先后对掉最早发出的那么多下（一下一个倍率）；等够了时间余额还是没少的，
是没扣钱的下。

只对分得清的下（readable）：倍率比平时的高、只点大怪的时候点的。和小怪同一档点的那些，扣的钱里混着小怪的点击和
小怪的奖励，分不出是谁的；余额过 1 亿后画面上只写到万，倍率不是整万的也看不出一下一下的扣款。这些照旧按发出去
的算（unread）。余额涨了（奖励到账）的那一段里等着的也一样：扣的钱被奖励盖住了。

不要求实时：一下点出去，最多等 LAG_S 就有结论；每帧只做几次加减，没有别的开销。没有自己的线程和 I/O，
每个场次一个（引擎在锁里用）。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

# 点下去到确认的余额里扣掉最多这么久（点击线程、按下、游戏、画面延迟、连续两帧一样才确认）。第 110–131 场只点大怪
# 的那些段里量的是 0.2–0.45 s；过了这么久余额还没少，这一下就是没扣钱
LAG_S = 0.6
# 点出去不到这么久的，确认的余额里一定还没有它
MIN_LAG_S = 0.15
# 判成没扣钱以后这么久之内，余额又少了一笔对不上任何一下的：是它的扣款来晚了，改回扣了钱
REVIVE_S = 2.0

_YI = 100_000_000
_YI_STEP = 10_000  # 余额过 1 亿后画面上写成「4.9885亿」，只写到万


def step_of(balance: int) -> int:
    """画面上的余额是多少时，最小能看出多少金币的变化。"""
    return _YI_STEP if balance >= _YI else 1


@dataclass(slots=True)
class _Tap:
    t: float  # 发出的时间
    stake: int
    boss: bool  # 点在大怪上的：要数的；别的只用来对掉它自己扣的钱


@dataclass(slots=True)
class Charges:
    """一个场次里点在大怪上的下数，按余额对出来的。tap() 记每一下发出的点击，balance() 记每一帧确认的余额。"""

    sent: int = 0  # 发出去的
    paid: int = 0  # 对上了扣款的
    free: int = 0  # 没扣钱的
    unread: int = 0  # 对不出来的：按扣了钱算
    _balance: int | None = None  # 最近确认的余额
    _waiting: deque[_Tap] = field(default_factory=deque)  # 还没有结论的，最早的在前
    _freed: deque[tuple[float, _Tap]] = field(default_factory=deque)  # (判定的时间, 刚判成没扣钱的大怪上的那一下)

    @property
    def waiting(self) -> int:
        """大怪上还没有结论的下数：刚点出去，在等余额。"""
        return sum(1 for tap in self._waiting if tap.boss)

    @property
    def taps(self) -> int:
        """击打数：扣了钱的下数。对不出来的、还没有结论的按扣了钱算。"""
        return self.paid + self.unread + self.waiting

    def tap(self, t: float, stake: int | None, *, boss: bool, readable: bool) -> None:
        """在 t 发出了一次按 stake 收钱的点击。boss：点在大怪上（要数的）。readable：这一下扣没扣钱从余额上分得清
        （倍率比平时的高、只点大怪的时候）；分不清、或者倍率不知道的，大怪上的直接按扣了钱算。"""
        if boss:
            self.sent += 1
        if stake is None or stake <= 0 or not readable:
            if boss:
                self.unread += 1
            return
        self._waiting.append(_Tap(t, stake, boss))

    def balance(self, t: float, balance: int) -> None:
        """在 t 这一帧确认的余额（和上一帧确认的是同一个数也要给：余额没少本身就是结论）。"""
        last, self._balance = self._balance, balance
        if last is None:
            # 第一笔：之前点出去的没有可比的余额
            self._expire(t, step=step_of(balance), rise=0, compared=False)
            return
        step = max(step_of(last), step_of(balance))
        drop = last - balance
        if drop > 0:
            drop = self._match(drop, step)
            if drop > 0:
                self._revive(t, drop, step)
        self._expire(t, step=step, rise=max(0, -drop), compared=True)

    def flush(self) -> None:
        """场次结束：还没有结论的不再等，按扣了钱算。"""
        for tap in self._waiting:
            if tap.boss:
                self.unread += 1
        self._waiting.clear()
        self._freed.clear()

    def _match(self, drop: int, step: int) -> int:
        """余额少了 drop：按先后对掉等着的点击，一下一个倍率，剩下不到半个倍率的零头不算（小怪的奖励、过 1 亿后
        万以下的进位会让它差一点）。第一个对不上的后面都不再对：后发出的不会先扣。返回没对掉的。"""
        left: deque[_Tap] = deque()
        matching = True
        for tap in self._waiting:
            if matching and tap.stake % step == 0:
                if drop * 2 >= tap.stake:
                    drop = max(0, drop - tap.stake)
                    if tap.boss:
                        self.paid += 1
                    continue
                matching = False
            left.append(tap)
        self._waiting = left
        # 还有等着的没对上：剩下的是零头
        return drop if matching else 0

    def _revive(self, t: float, drop: int, step: int) -> None:
        """等着的都对完了余额还多少了 drop：刚判成没扣钱的那些下里，最近的先改回扣了钱。"""
        while self._freed and self._freed[0][0] < t - REVIVE_S:
            self._freed.popleft()
        while self._freed:
            tap = self._freed[-1][1]
            if tap.stake % step or drop * 2 < tap.stake:
                return
            self._freed.pop()
            drop = max(0, drop - tap.stake)
            self.free -= 1
            self.paid += 1

    def _expire(self, t: float, *, step: int, rise: int, compared: bool) -> None:
        """这一帧的余额对完之后还等着的：发出超过 LAG_S 的，余额没少就是没扣钱。看不出来的按扣了钱算：没有可比的
        余额（compared 为 False）、倍率在画面上看不出一下的扣款、余额反而涨了 rise（奖励到账，扣的钱可能被它盖住；
        这时发出超过 MIN_LAG_S 的都算，它们的扣款可能已经在这一笔余额里）。"""
        left: deque[_Tap] = deque()
        for tap in self._waiting:
            hidden = not compared or rise * 2 >= tap.stake
            if tap.t > t - (MIN_LAG_S if hidden and compared else LAG_S):
                left.append(tap)
            elif not tap.boss:
                continue
            elif hidden or tap.stake % step:
                self.unread += 1
            else:
                self.free += 1
                self._freed.append((t, tap))
        self._waiting = left
