"""当日线：一个号一天净亏多少就不能再打、净赚多少就收，都和「这个号今天的起点」比。

游戏的规矩（2026-12-22 用户说的）：一个号一天的净亏损到 2 亿，号里的分数就用不了了。净亏损从这个号这一天的
起点算：今天先赢了 4000 万，就要再亏 2.4 亿才到线。一天按东八区（北京时间）零点分。

程序不知道登录的是哪个号（所有的号都在同一台设备上轮流登录）。认号有两个办法：

    没换号看得出来    同一次连接上，上一场结束以后游戏的控件一直看得见（换号要退出牌桌）：就是同一个号，直接沿用上一场
                      的起点，余额差多少都不管。这是引擎的事（engine._see_day），不在这里
    按余额接          这一场开始时的余额，和今天更早某一场结束时的余额差不多，就是同一个号接着打，起点沿着一场一场
                      往回找；接不上，这一场就是这个号今天的第一场，起点是它开始时的余额。这里做的是这个

按余额接会认错，两种错的后果不一样：

    把起点认低了（把别的、今天赢过的号当成了它，或者没接上它今天亏过的一场）    线往后挪，号可能真的过线
    把起点认高了（把别的、今天亏过的号当成了它，或者没接上它今天赢过的一场）    线往前挪，只是停得早

所以只有接得准的才全信：余额差不到 NEAR。差得多一些的说不准，只有接上以后起点更高（线更靠前）才接，几场都
说不准时取起点最高的那一场，否则当成没接上。说不准的有两种：

    差 WIDE 以内                                      不管是哪一场
    最近一场停下不到 SOON_S 就开始，差 SOON 以内      来不及换号；急停会断开设备，还在路上的点击让余额少一截

2026-12-23 用库里第 86–210 场核对：同一个号前后两场的余额 74 对一分不差，相隔几分钟以上还差着的最多三十几万；
刚停下就开始的差过 244 万（第 156 场急停后 12 秒开始的第 157 场，少了）。

认不出来的：断开设备（或者重启后端）以后，在程序外面动过余额（手动打、充值、转出、停下以后才到账的奖励），
差得比上面说的还多。页面和通知里写着认出来的起点，对不上时这条线就不准。

这里没有 I/O：今天打过的场次由 WhackStore.played_since 读出来，现在几点由调用的一方给。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

CST = timezone(timedelta(hours=8), "UTC+8")  # 游戏按它分天

NEAR = 300_000  # 余额差不到这么多：同一个号接着打
WIDE = 1_000_000  # 差这么多以内的说不准：只在起点会更高时才接
SOON_S = 180.0  # 最近一场停下不到这么久就开始的 ……
SOON = 5_000_000  # …… 差这么多以内：也说不准


def now() -> datetime:
    return datetime.now(CST)


def day_of(moment: datetime) -> date:
    """这个时刻（带时区）在北京时间是哪一天。"""
    return moment.astimezone(CST).date()


def midnight(moment: datetime) -> datetime:
    """这个时刻（带时区）所在的那一天，北京时间零点。"""
    return moment.astimezone(CST).replace(hour=0, minute=0, second=0, microsecond=0)


@dataclass(frozen=True, slots=True)
class Played:
    """今天打过的一场，只算零点以后的那一段。"""

    session_id: int
    opened: int  # 这一段开头的余额
    closed: int  # 最后读到的余额
    t_open: datetime
    t_close: datetime
    midnight: bool = False  # 零点前就开始了：opened 是零点那一刻的余额，这个号今天的起点就是它


@dataclass(frozen=True, slots=True)
class Origin:
    """这个号今天的起点。"""

    start: int
    first: int | None = None  # 它是今天哪一场开头的余额；None：就是现在这一场的
    midnight: bool = False  # 它是零点那一刻的余额（那一场零点前就开始了）


def _resolve(balance: int, before: datetime, earlier: Sequence[Played], origins: Sequence[Origin]) -> Origin:
    """余额是 balance、在 before 开始的一段，它的号今天的起点。earlier：今天打过的场次，按结束时间排；origins：
    其中排在这一段前面的那几场各自的号今天的起点（一样的顺序；只看这几场）。谁在前谁在后按这个顺序，不比时刻：
    场次是一场接一场打的，而库里场次开始的时刻只记到秒，刚停下就开始的两场比时刻会比反。"""
    known = range(len(origins))
    if not known:
        return Origin(balance)
    # 余额最接近的一场；一样近的取最近的
    best = min(known, key=lambda index: (abs(balance - earlier[index].closed), -index))
    if abs(balance - earlier[best].closed) <= NEAR:
        return origins[best]
    maybe = [index for index in known if abs(balance - earlier[index].closed) <= WIDE]
    last = known[-1]
    if (before - earlier[last].t_close).total_seconds() <= SOON_S and abs(balance - earlier[last].closed) <= SOON:
        maybe.append(last)
    if not maybe:
        return Origin(balance)
    # 说不准：只在起点更高（线更靠前）时才接，几场里取起点最高的
    back = origins[max(maybe, key=lambda index: (origins[index].start, index))]
    return back if back.start > balance else Origin(balance)


def origin(opening: int, at: datetime, played: Iterable[Played]) -> Origin:
    """在 at 开始、开始时余额是 opening 的一场，它的号今天的起点。played：今天更早打过的场次。"""
    earlier = sorted(played, key=lambda session: (session.t_close, session.session_id))
    origins: list[Origin] = []
    for session in earlier:  # 从早到晚：每一场的起点只看它前面的
        if session.midnight:
            origins.append(Origin(session.opened, session.session_id, True))
            continue
        back = _resolve(session.opened, session.t_open, earlier, origins)
        origins.append(Origin(back.start, session.session_id) if back.first is None else back)
    return _resolve(opening, at, earlier, origins)
