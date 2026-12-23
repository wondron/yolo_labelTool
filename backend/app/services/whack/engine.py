"""打地鼠引擎：一台设备、一个模型，以及负责观察和点击的循环。

    connect()      adb → scrcpy（画面和触摸）→ 模型；循环启动：对帧进行检测和
                   跟踪，页面能看到它们，但还不点击
    start()        一个场次：循环开始点击，其中每只地鼠都被记录
    stop()         场次在正在进行的点击之后结束；仍在场上的地鼠记为不确定。到了自动停止的条件时，循环自己
                   这样停下（_auto_stop）：点满 stop_minutes 分钟；本次点击里大怪的「倍数 − 击打数」（读到的
                   倍数之和减去点在大怪上实际扣了钱的下数，按余额对出来：app.services.whack.charge；龙头、小怪
                   不算）达到 stop_profit；余额比本金（开始点击后第一次读到的余额）多出或少了设的金额、百分比；
                   余额比这个号今天的起点（app.services.whack.dayline）多出 day_gain_wan，或者少得再点一下就到
                   day_loss_wan（会让今天的净亏到它的点击不发：_line_room）；余额不够点一下
    estop()        紧急停止：手指立即抬起，场次结束并释放设备
    disconnect()   一切停止

    run_flow()     立即手动执行一个动作（app.services.whack.flows）；场次期间动作也会由绑定它的
                   触发条件启动。动作运行期间不点击地鼠；cancel_flow() 停止它
    operate()      手动进行一次点击、滑动或返回键，在场次之外（在页面上录制动作）

    set_stake()    立即手动设置游戏的倍率（倍率：一次点击的花费），在场次之外。场次
                   期间由 自动倍率 设置它（app.services.whack.hud）：每一帧都从游戏自身的控件读取
                   倍率、余额和桌上还有谁；独自一人且有大怪在场时，
                   循环以大怪倍率进行并只点击大怪，否则以低倍率进行；倍率
                   无法读取时什么都不点；stop() 恢复低倍率。自动倍率关着时只为龙头调倍率，
                   龙头走了调回原来的（_dragon_wanted）

    purge_records(), restore_records(), discard_records()
                   数据管理（app.services.whack.cleanup）：把记录从数据库移入回收站、移回，
                   或彻底删除。前两者只在场次之间进行，并且其中一个运行期间
                   不允许开始场次

线程：循环（最新的帧 → 检测 → 跟踪 → 挑选一只地鼠，或到期的动作或倍率更改 →
下令执行）、点击线程（一次只进行一次点击、一个动作或一次倍率更改，因此按压永远不会拖慢
检测）、预览（只在有人观看时绘制并编码 JPEG）、录制线程（为 保留数据 保留屏幕最近几秒的画面，见
app.services.whack.clip）和存储的写入线程。只有在持有引擎的锁时才触碰跟踪器。
"""

from __future__ import annotations

import logging
import math
import queue
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from app.clients import adb as adb_client
from app.clients.controller import Controller, ControllerError, Frame
from app.clients.detector import Detection
from app.clients.video_reader import encode_jpeg as encode_frame
from app.core import errors
from app.core.config.settings import AutoLabelSettings, WhackSettings
from app.core.enums import ClassRole, MoleOutcome, WhackState
from app.services.whack import dayline
from app.services.whack.calibrate import cluster_holes
from app.services.whack.charge import Charges
from app.services.whack.cleanup import Cleanup, Selection
from app.services.whack.clip import ClipBuffer, ClipFrame
from app.services.whack.config import (
    DEFAULT_HOLES,
    DRAGON_HEAD,
    DRAGON_TREASURES,
    NO_SETTLEMENT,
    ConfigFiles,
    Holes,
    WhackConfig,
    small_payout,
)
from app.services.whack.flows import SURE_S, Flow, FlowStep, FlowWatcher, Sighting, Table, Trigger, met
from app.services.whack.hud import (
    BACK,
    BOSSES,
    DRAGON,
    IDLE,
    MISFIT,
    NOTHING,
    OFF,
    STAKES,
    Digits,
    Hud,
    HudState,
    Point,
    Reading,
    Rect,
    chased,
    middle,
    tappable,
    wanted,
)
from app.services.whack.lowconf import HardFrame, HardFrameKeeper, UnsurePicker
from app.services.whack.notify import BossNetAlerts, Notifier
from app.services.whack.payout import Amounts, PayoutWatch, bonus_payout_of, payout_of
from app.services.whack.remote import Remote
from app.services.whack.render import encode_jpeg, render
from app.services.whack.scheduler import Scheduler
from app.services.whack.store import SessionInfo, WhackStore
from app.services.whack.tracker import (
    DRAGON_SLOT,
    EFFECT_ROLES,
    TARGET_ROLES,
    Bonus,
    Box,
    Click,
    Settled,
    SlotView,
    Tracker,
    regions_of,
)

logger = logging.getLogger("whack")

CALIBRATION_SECONDS = (5.0, 120.0)
_MISFIT_REST_S = 30.0  # 触发条件到期时动作不适合这一帧（另一种宽高比）：这么长时间内不再重试
_WAIT_POLL_S = 0.03  # wait_for 以这个频率查看最新的帧
_STAKE_SETTLE_S = 0.5  # 点击控件之前那里显示的倍率，这么短时间内不会再被采信
_STAKE_STABLE_S = 0.5  # 另一个倍率成为应使用的倍率这么久之后，才设置它
_STAKE_CHANGE_S = 8.0  # 一次倍率更改最多用这么长时间 ……
_STAKE_RESTORE_S = 20.0  # …… 点击结束时回到低倍率的那次更长：奖励可能遮住控件
# 一次更改失败后多久尝试下一次：连续的第一次之后、第二次之后 ……
_STAKE_RETRY_S = (5.0, 20.0, 60.0, 300.0)
_STAKE_MISSES = 3  # 连续这么多次点击箭头却没有任何变化：它不起作用
_STAKE_TAPS = 12  # 一次更改最多对控件点击这么多次（五次就能从最低倍率到最高倍率）
_PANEL_LOOK_S = 0.6  # 这么长时间用来看面板是否打开
_PANEL_MOVE_S = 1.5  # 面板在点击后这么长时间内打开或关闭，否则就不会了
_PANEL_FRAMES = 2  # 连续这么多帧显示面板打开（或关闭）之后，才算是那样


class Detector(Protocol):
    names: dict[int, str]
    device: str

    def detect(self, image: np.ndarray, confidence: float, classes: Mapping[int, int]) -> list[Detection]: ...


OpenDevice = Callable[[str | None], tuple[Controller, str]]
LoadDetector = Callable[[Path], Detector]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class PreviewBuffer:
    """最新的预览 JPEG。只有在有人观看（或刚请求过）时才绘制帧。"""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._jpeg: bytes | None = None
        self._seq = 0
        self._viewers = 0
        self._wanted_until = 0.0

    def publish(self, jpeg: bytes) -> None:
        with self._cond:
            self._jpeg = jpeg
            self._seq += 1
            self._cond.notify_all()

    def clear(self) -> None:
        with self._cond:
            self._jpeg = None
            self._cond.notify_all()

    def latest(self) -> tuple[int, bytes | None]:
        with self._cond:
            return self._seq, self._jpeg

    def wait(self, after: int, timeout: float) -> tuple[int, bytes | None]:
        with self._cond:
            self._cond.wait_for(lambda: self._seq > after, timeout)
            return self._seq, self._jpeg

    def attach(self) -> None:
        with self._cond:
            self._viewers += 1
            self._cond.notify_all()

    def detach(self) -> None:
        with self._cond:
            self._viewers = max(0, self._viewers - 1)

    def poke(self, seconds: float = 3.0) -> None:
        with self._cond:
            self._wanted_until = max(self._wanted_until, time.perf_counter() + seconds)
            self._cond.notify_all()

    def _wanted(self) -> bool:
        return self._viewers > 0 or time.perf_counter() < self._wanted_until

    def wanted(self) -> bool:
        with self._cond:
            return self._wanted()

    def wait_wanted(self, timeout: float) -> bool:
        with self._cond:
            return self._cond.wait_for(self._wanted, timeout)

    @property
    def viewers(self) -> int:
        with self._cond:
            return self._viewers


class _FlowFailed(Exception):
    """动作无法继续；消息是给人看的。"""


@dataclass(eq=False, slots=True)
class _FlowJob:
    """被下令运行的动作，由绑定它的一个触发条件（auto）或手动（manual）下达。"""

    flow: Flow
    trigger: str  # auto | manual
    started_at: str
    trigger_id: str | None = None  # auto：是哪个触发条件
    cancel: threading.Event = field(default_factory=threading.Event)
    why: str | None = None  # 它为何被取消
    t_start: float | None = None  # None：仍在等待正在进行的点击
    step: int = 0  # 正在进行的步骤，从 0 开始
    steps_done: int = 0
    stake_before: int | None = None  # 开始时游戏里的倍率（读准了的话）：做完后看它改没改倍率（_Run.home_recheck）


class _StakeFailed(Exception):
    """倍率更改无法继续；消息是给人看的。"""


@dataclass(eq=False, slots=True)
class _StakeJob:
    """被下令的倍率更改：由循环（auto）、手动（manual），或点击结束时回到低倍率
    （restore）。"""

    target: int
    origin: str  # auto | manual | restore
    method: str  # arrows | panel
    started_at: str
    cancel: threading.Event = field(default_factory=threading.Event)
    why: str | None = None  # 它为何被取消
    t_start: float | None = None  # None：仍在等待正在进行的点击
    before: int | None = None  # 它发现的倍率
    taps: int = 0  # 在控件上
    fell_back: bool = False  # 面板没能完成：改用箭头


@dataclass(frozen=True, slots=True)
class _Paid:
    """我们打掉的一只大怪，或者一次随机奖励（钥匙）：它的记录，和那时的倍率。结算牌子上的数读完后补到记录上。"""

    record_id: int  # 大怪：mole_events 的 id；随机奖励：bonus_events 的 id
    stake: int | None
    class_name: str | None
    bonus: bool = False  # 随机奖励：牌子上是宝库开出的
    plaque: bool = False  # 白熊、龙龟：赢了多少写在奖励之后左下角的「白熊龙龟结算」上，不在结算页上
    session_id: int | None = None  # 哪个场次的：读到的倍数记进它的「倍数 − 击打数」；龙头、随机奖励不记，为 None


_PAID_KEPT = 8  # 最多记着这么多个还没读到结算的：更早的，它们的奖励页早就过去了
# 最近判定：小怪、大怪各留这么多只。页面能按类型筛选，大怪不会被一大串小怪挤出去
_RECENT_KEPT = 30
_BONUSES_KEPT = 30  # 最近的随机奖励（钥匙）留这么多次
# 自动停止（_auto_stop）
_MINUTE_S = 60.0  # stop_minutes 的一分钟（测试里改短）
# 余额满足某一条停止的条件以后，这么久里读到的余额都满足才停：一两帧读错不算。确认的时候不点，余额不会因为
# 我们点而掉回线内
_STOP_HOLD_S = 2.0
# 该停的时候屏幕上有奖励页、或者正在执行动作：先等它们完，最多等这么久。确认的时候一直读不到余额（奖励页遮住了
# 控件）也最多等这么久，之后按最后读到的停
_STOP_DEFER_S = 20.0
# 余额曲线：场次进行中读到的余额变了就存一笔，最多每这么久一笔（每点一下余额都变，一秒好几下）
_BALANCE_SAMPLE_S = 1.0
# 当日线认号（_see_day）：上一场结束以后，游戏的控件没看到的时间最长不超过这么久，就是没换号（换号要退出牌桌、
# 重新登录；奖励页遮住控件只有几秒）
_SAME_ACCOUNT_S = 20.0
# 当日亏损线（_line_room）：发点击之前，这么久以内发出的点击都当成还没扣在读到的余额里，不管余额上对没对上。
# 平时扣款零点几秒就到画面上，对不上的过半秒就当成没扣钱的下（HudState.balance_left）；网络卡一下、扣款晚到时
# 那样会少算，线前就多点了几下
_LINE_LAG_S = 3.0


@dataclass(eq=False, slots=True)
class _Run:
    """一个连接：它的设备、它的模型、它的线程。"""

    controller: Controller
    detector: Detector
    tracker: Tracker
    names: dict[int, str]
    device_label: str
    model_label: str
    classes: dict[int, int] = field(default_factory=dict)
    stop: threading.Event = field(default_factory=threading.Event)
    # 循环下令的点击（一次一个：tap_busy）、动作（一次一个：flow）和倍率
    # 更改（一次一个：stake_job）
    orders: queue.Queue[Click | _FlowJob | _StakeJob] = field(default_factory=lambda: queue.Queue(maxsize=4))
    threads: list[threading.Thread] = field(default_factory=list)
    tap_busy: bool = False
    flow: _FlowJob | None = None  # 已下令或正在运行的动作；期间不点击地鼠
    # 最新一帧上每个触发条件的条件满不满足（flows.met；None：看不出来），按触发条件 id
    trigger_states: dict[str, bool | None] = field(default_factory=dict)
    # 游戏的控件（app.services.whack.hud）
    hud: HudState = field(default_factory=HudState)
    hud_fits: bool = False  # 最新的帧已读取：控件可能在布局所说的位置
    hud_broken: bool = False  # 读取失败（已记入日志）：这个连接上不再重试
    # 当日线认号（_see_day）：最近一次看到控件（读到倍率）的那一帧，和上一场结束以来控件最长有多久没看到
    # （inf：这个连接上还没结束过一场）
    t_controls: float | None = None
    away_s: float = math.inf
    panel_wanted: bool = False  # 通过面板的更改正在进行：循环也会查看面板
    panel_open: bool | None = None  # 最新的帧显示的关于它的内容；None：未查看
    panel_frames: int = 0  # …… 连续这么多帧
    stake_job: _StakeJob | None = None  # 已下令或正在运行；期间不点击地鼠
    stake_want: int | None = None  # 现在应使用的倍率；None：不改动它（自动倍率关着时只为龙头改动）
    stake_why: str = OFF
    stake_want_since: float = -math.inf  # 从什么时候起是那一个
    stake_may: str | None = None  # 在游戏显示的倍率下可以点击什么（hud.tappable）；None：任何东西
    # 自动倍率关着时，龙头出来那一刻游戏里的倍率：龙头走了调回它（_dragon_wanted）；None：没在管倍率
    stake_home: int | None = None
    # 记着 stake_home 时执行了一个动作：动作开始时游戏里的倍率（没读准时是 stake_dragon）。动作做完、倍率重新读准后，
    # 和它不一样，就是动作改了倍率（像开场的「20W倍」），stake_home 换成动作改成的那一档；None：不用核
    home_recheck: int | None = None
    stake_error: str | None = None  # 上一次更改失败的原因；有一次成功后消失
    stake_failures: int = 0  # 连续失败的更改次数
    stake_retry_at: float = -math.inf
    stake_changes: int = 0  # 这个连接上完成的更改次数
    # 大怪的倍数（app.services.whack.payout）：我们打掉、结算还没读完的大怪和随机奖励，按它在跟踪器里的
    # uid；屏幕上是其中某一个的奖励页时，到目前为止在它的结算牌子上读到的数；左下角是其中某只白熊或龙龟
    # 的「白熊龙龟结算」时，在那块牌子上读到的数
    paid: dict[int, _Paid] = field(default_factory=dict)
    payout: PayoutWatch | None = None
    plaque: PayoutWatch | None = None
    tap_stake: int | None = None  # 最后一下点在动物上的点击的倍率：随机奖励是那一下攻击带来的，按它记
    frames: int = 0
    fps: float = 0.0
    detect_ms: float = 0.0
    frame_age_ms: float = 0.0
    taps: int = 0
    tap_errors: int = 0
    holes_match: bool = True


@dataclass(frozen=True, slots=True)
class _Latest:
    frame: Frame
    detections: list[Detection]
    view: list[SlotView]
    reward_showing: bool  # 屏幕上有奖励页（大怪的奖励、像钥匙这样的奖励，或它们后面的「奖励结算」）：不点击
    reward_due: bool  # 我们点过的大怪被打倒了，它的奖励还没出来：不点击


@dataclass(slots=True)
class _Session:
    id: int
    t_start: float
    started_at: str
    ended_at: str | None = None
    t_end: float | None = None
    taps: int = 0
    killed: int = 0  # 我们打掉的
    stolen: int = 0  # 被别人打掉
    escaped: int = 0  # 超时
    uncertain: int = 0
    # 大怪的「倍数 − 击打数」（stop_profit），只算大怪，龙头、小怪不算。击打数是点在大怪上实际扣了钱的下数，按余额
    # 对出来（charges：发出去的每一下记给它，每一帧确认的余额也给它）；我们打掉的大怪（奖励是我们的，记成不确定的
    # 也算），其中读到了倍数的只数，和它们的倍数之和
    charges: Charges = field(default_factory=Charges)
    boss_kills: int = 0
    boss_paid: int = 0
    boss_payout: float = 0.0
    boss_net_alerts: BossNetAlerts = field(default_factory=BossNetAlerts)
    # 自动停止：本金（开始点击后第一次读到的余额）和最近读到的余额；余额从何时起满足某一条停止的条件、最近读到的
    # 满足的是哪一条（在确认，_STOP_HOLD_S）；确认了的停止，(写进日志的, 页面上的提示)，和从何时起（等奖励页、
    # 动作完，_STOP_DEFER_S）
    balance_start: int | None = None
    balance: int | None = None
    t_balance: float | None = None  # 最近读到余额的那一帧
    # 余额曲线（store.balance）：最近存下的一笔，和它是哪一帧的
    sampled: int | None = None
    t_sampled: float = -math.inf
    t_holding: float | None = None
    holding: tuple[str, str] | None = None
    due: tuple[str, str] | None = None
    t_due: float | None = None
    # 当日线（app.services.whack.dayline）：开始点击时库里今天（北京时间）更早打过的场次（按余额认号用）、上一场
    # 认出来的起点（上一场结束以后控件一直看得见，没换号：直接沿用；否则 None），和那时是哪一天；
    # 这个号今天的起点（读到本金时定下来，过了零点换成那时的余额；还没读到余额为 None）、它是今天哪一场开头的余额
    # （None：就是这一场的）、是不是零点那一刻的余额
    played: tuple[dayline.Played, ...] = ()
    carried: dayline.Origin | None = None
    day: date | None = None
    day_start: int | None = None
    day_first: int | None = None
    day_midnight: bool = False
    # 最近 _LINE_LAG_S 发出的点击，(发出的时刻, 倍率)：当日亏损线把它们都当成还在路上（_line_room）
    sent: deque[tuple[float, int]] = field(default_factory=deque)

    @property
    def stopping(self) -> bool:
        """在确认要不要自动停，或者确认了、在等奖励页和动作完：不点，也不开始新的动作、倍率更改。"""
        return self.t_holding is not None or self.due is not None

    @property
    def boss_taps(self) -> int:
        """击打数：点在大怪上实际扣了钱的下数（对不出来的、刚点出去还在等余额的按扣了钱算）。"""
        return self.charges.taps

    @property
    def boss_net(self) -> float:
        """大怪赚了多少个倍率：读到的倍数之和减去击打数。"""
        return self.boss_payout - self.boss_taps


@dataclass(slots=True)
class _Calibration:
    seconds: float
    t_start: float
    started_at: str
    anchors: list[tuple[float, float]] = field(default_factory=list)
    frames: int = 0
    size: tuple[int, int] | None = None
    status: str = "running"  # running | computing | done | failed
    error: str | None = None
    holes: int | None = None


class WhackEngine:
    def __init__(self, *, settings: WhackSettings, auto_label: AutoLabelSettings,
                 get_auto_label_status: Callable[[], str | None] | None = None,
                 get_train_export_busy: Callable[[], bool] | None = None,
                 get_video_detect_busy: Callable[[], bool] | None = None,
                 jpeg_quality: int = 95) -> None:
        self._settings = settings
        self._auto_label = auto_label
        self._peers = (get_auto_label_status, get_train_export_busy, get_video_detect_busy)
        self._files = ConfigFiles(settings.data_dir)
        self.config: WhackConfig = self._files.load_config()
        self.holes: Holes = self._files.load_holes()
        # 把事情发到手机上（飞书）：自动停止了、点击中出了错。只排队，从不等网络
        self.notify = Notifier(self._files)
        # 用飞书发指令（遥控）：设置里开着就连着飞书收消息。这里只是建出来，等下面都备好了才开始收
        self.remote = Remote(self._files, self)
        # 动作，以及绑定它们的触发条件（列表的顺序是同时到期时的先后）
        self.flows: list[Flow]
        self.triggers: list[Trigger]
        self.flows, self.triggers = self._files.load_flows()
        self.store = WhackStore(settings.data_dir)
        self.cleanup = Cleanup(self.store)
        self.preview = PreviewBuffer()
        # 保留数据：屏幕最近几秒的画面，JPEG 质量与抽出的帧相同
        self.clip = ClipBuffer()
        self._jpeg_quality = jpeg_quality
        # 低置信度截图：保留一个场次的哪些帧（由循环的线程挑选，在锁下），以及
        # 写入它们的线程（通过 hard.sink：应用把它指向保存位置）
        self.unsure = UnsurePicker()
        self.hard = HardFrameKeeper()
        # 可替换（测试、离线回放）：如何打开设备和加载模型
        self.open_device: OpenDevice = self._open_scrcpy
        self.load_detector: LoadDetector = self._load_onnx
        # 可替换（测试）：现在是什么时刻（带时区）。当日线按它分天
        self.clock: Callable[[], datetime] = dayline.now
        self._lock = threading.RLock()
        self._state = WhackState.IDLE
        self._error: str | None = None
        self._notice: str | None = None
        self._run: _Run | None = None
        self._latest: _Latest | None = None
        self._session: _Session | None = None
        self._ended: _Session | None = None  # 上一个场次，仍在收集迟到的结果
        self._scheduler = Scheduler()
        self._abort = threading.Event()  # 提前截断按下
        self._cancel_connect = threading.Event()
        self._recent: deque[dict[str, Any]] = deque()  # 小怪、大怪各最多 _RECENT_KEPT 只，最新的在前
        self._bonus_recent: deque[dict[str, Any]] = deque(maxlen=_BONUSES_KEPT)  # 随机奖励，最新的在前
        self._taps_shown: deque[tuple[float, float, float]] = deque(maxlen=16)
        self._calibration: _Calibration | None = None
        self._names_cache: dict[int, str] | None = None
        self._watcher = FlowWatcher()
        self._flow_log: deque[dict[str, Any]] = deque(maxlen=20)
        # 自动倍率：游戏控件在哪里（数据目录中的 hud.json，启动时读取；否则为
        # 1280 × 800 桌面）以及读取它们的对象（None：它的数字无法加载，什么都不读取）
        self.hud: Hud = self._files.load_hud()
        self._digits: Digits | None = None
        try:
            self._digits = Digits.load()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.error("the digits for reading the game's controls could not be loaded: %s", exc)
        # 读结算牌子上的数的对象（None：它的数字无法加载，或者读取出过错：不读，大怪没有倍数）
        self._amounts: Amounts | None = None
        try:
            self._amounts = Amounts.load()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.error("the digits for reading the settlement could not be loaded: %s", exc)
        self._stake_log: deque[dict[str, Any]] = deque(maxlen=20)
        # 数据管理 正在进行："records"（移出或移回：不允许开始场次）或 "trash"
        self._tidying: str | None = None
        self.remote.start()

    # -- 打开 ------------------------------------------------------------------------------

    def _open_scrcpy(self, serial: str | None) -> tuple[Controller, str]:
        from app.clients.scrcpy_client import ScrcpyController, find_server_jar

        adb = adb_client.require_adb(self._settings.adb)
        device = adb_client.require_ready_device(adb, serial)
        jar = find_server_jar(self._settings.scrcpy_server)
        controller = ScrcpyController(serial=device.serial, adb=adb, server=jar, max_size=self._settings.max_size,
                                      video_bit_rate=self._settings.video_bit_rate, max_fps=self._settings.max_fps)
        controller.open()
        return controller, device.model or device.serial

    def _load_onnx(self, path: Path) -> Detector:
        from app.clients.detector import OnnxDetector

        return OnnxDetector(path, use_gpu=self._auto_label.use_gpu, device_id=self._auto_label.device_id)

    def _resolve_model(self, model_path: str | None) -> Path:
        if model_path:
            from app.services.train_export import require_allowed_existing

            path = require_allowed_existing(model_path, missing="找不到模型文件", kind="onnx")
        else:
            path = self._auto_label.model_path
            if not path.is_file():
                raise errors.model_not_found(f"没有默认模型文件 {path.name}：请把导出的 ONNX 放到 backend/config/model/，"
                                             "或在 config.yaml 的 AUTO_LABEL_CONFIG.model_path 指定")
        if path.suffix.lower() != ".onnx":
            raise errors.model_invalid("模型要是 ONNX 格式，扩展名 .onnx")
        return path

    def _refuse_if_peers_busy(self) -> None:
        auto_label, train_export, video_detect = self._peers
        if auto_label is not None and auto_label() is not None:
            raise errors.auto_label_busy("自动标注正在用显卡，请等它完成或先停止")
        if train_export is not None and train_export():
            raise errors.train_export_busy("正在训练或导出，请稍候再连接")
        if video_detect is not None and video_detect():
            raise errors.video_detect_busy("正在检测展示视频，请稍候再连接或先取消")

    def connect(self, *, serial: str | None = None, model_path: str | None = None) -> None:
        """阻塞直到屏幕开始推流且模型已加载（几秒）。"""
        with self._lock:
            if self._state is WhackState.CONNECTING:
                raise errors.whack_busy("正在连接设备，请稍候")
            if self._run is not None:
                raise errors.whack_busy("已经连接了设备；要换设备请先断开")
            self._refuse_if_peers_busy()
            self._state, self._error, self._notice = WhackState.CONNECTING, None, None
            self._cancel_connect.clear()
        try:
            path = self._resolve_model(model_path)
            detector = self.load_detector(path)
            controller, device_label = self.open_device(serial)
        except errors.AppError as exc:
            with self._lock:
                self._state, self._error = WhackState.ERROR, exc.detail
            raise
        except Exception as exc:
            logger.exception("connecting failed")
            with self._lock:
                self._state, self._error = WhackState.ERROR, "连接失败，请查看后端日志"
            raise errors.internal_error(f"whack connect failed: {exc!r}") from exc
        names = dict(detector.names)
        run = _Run(controller=controller, detector=detector, tracker=Tracker(self.config, self.holes, names),
                   names=names, device_label=device_label, model_label=path.name,
                   classes={class_id: class_id for class_id in names})
        with self._lock:
            if self._cancel_connect.is_set():  # 连接期间的紧急停止
                self._state, self._notice = WhackState.IDLE, "已急停：连接已取消"
                cancelled = True
            else:
                cancelled = False
                self._run, self._state, self._latest = run, WhackState.CONNECTED, None
                self._names_cache = names
                self._abort.clear()
                self._scheduler.reset()
                self._watcher = FlowWatcher()
                for target, name in ((self._loop, "whack-loop"), (self._tapper, "whack-tap"),
                                     (self._previewer, "whack-preview"), (self._recorder, "whack-clip")):
                    thread = threading.Thread(target=target, args=(run,), name=name, daemon=True)
                    run.threads.append(thread)
                    thread.start()
        if cancelled:
            controller.close()
            return
        logger.info("whack connected: %s, model %s on %s", device_label, path.name, detector.device)

    def disconnect(self) -> None:
        with self._lock:
            run = self._run
            if run is None:
                if self._state is WhackState.ERROR:
                    self._state, self._error = WhackState.IDLE, None
                return
        self._shutdown(run, error=None)

    def estop(self) -> None:
        """立即抬起手指，结束场次，释放设备。"""
        self._abort.set()
        self._cancel_connect.set()
        with self._lock:
            run = self._run
            if run is not None:
                if run.flow is not None:
                    self._cancel_job(run.flow, "急停")
                if run.stake_job is not None:
                    self._cancel_job(run.stake_job, "急停")
                self._drop_order(run)
            self._end_session(time.perf_counter())
            if run is None:
                self._notice = "已急停"
        if run is not None:
            self._shutdown(run, error=None, notice="已急停：点击已停止，设备已断开")

    def close(self) -> None:
        """后端关闭时。"""
        self.remote.close()  # 先不再收指令
        self.disconnect()
        self.notify.close()
        self.hard.close()
        self.store.close()

    def _shutdown(self, run: _Run, *, error: str | None, notice: str | None = None) -> None:
        """停止一个连接；从任何线程，包括它自己的线程，任意次数。"""
        with self._lock:
            if self._run is not run:
                return
            session = self._session
            self._end_session(time.perf_counter())
            if error and session is not None:
                # 点击中出的错：人多半不在电脑前。没在点击时断开的不发（多半是自己拔的线）
                self.notify.post("error", self._news(run, session, f"点击中出错，已经停下：{error}"))
            self._run, self._latest = None, None
            self._state = WhackState.ERROR if error else WhackState.IDLE
            # 自动倍率 没能恢复低倍率（关着时：为龙头调过，没调回龙头出来之前的）：游戏停留在它当时使用的倍率
            left, low, home = (run.hud.stake if run.hud_fits else None), self.config.stake_low, run.stake_home
            hint = None
            if self.config.stake_auto and left is not None and left > low:
                hint = f"断开时游戏里的倍率是 {left:,}，没有调回 {low:,}"
            elif not self.config.stake_auto and home is not None and left is not None and left != home:
                hint = f"断开时游戏里的倍率是 {left:,}，没有调回龙头出来之前的 {home:,}"
            if hint is not None:
                notice = f"{notice}；{hint}" if notice else hint
            self._error, self._notice = error, notice
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                calibration.status, calibration.error = "failed", "设备断开了，标定没有完成"
            if run.flow is not None:
                self._cancel_job(run.flow, "设备断开了")
            if run.stake_job is not None:
                self._cancel_job(run.stake_job, "设备断开了")
            run.stop.set()
            self._abort.set()
        if error:
            logger.warning("whack stopped: %s", error)
        run.controller.close()
        current = threading.current_thread()
        for thread in run.threads:
            if thread is not current:
                thread.join(5.0)
        with self._lock:
            for settled in run.tracker.flush(time.perf_counter()):
                self._record(settled)
        self.preview.clear()

    # -- 场次 -----------------------------------------------------------------------------

    def _played_today(self) -> tuple[date, tuple[dayline.Played, ...]]:
        """不持锁：今天（北京时间）是哪一天，和库里今天更早打过的场次：读到本金时拿它们认这个号今天的起点
        （_see_day）。上一场最后那笔余额可能还在排队，先等写完。读不出来就当今天没打过（起点是这一场的本金）。"""
        moment = self.clock()
        try:
            self.store.flush(2.0)
            played = tuple(self.store.played_since(dayline.midnight(moment)))
        except (sqlite3.Error, errors.AppError, OSError) as exc:
            logger.warning("the sessions played today could not be read (%s): this account's day starts with "
                           "this session", exc)
            played = ()
        return dayline.day_of(moment), played

    def start(self) -> None:
        today, played = self._played_today()
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("已经在点击了")
            if self._tidying == "records":
                raise errors.whack_busy("正在整理记录（清理或恢复），请等它做完再开始")
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                raise errors.whack_busy("正在标定洞位，请等标定结束再开始")
            latest = self._latest
            if latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            width, height = latest.frame.width, latest.frame.height
            if not self.holes.points:
                raise errors.whack_holes_missing("还没有洞位，请先标定")
            if not self.holes.aspect_matches(width, height):
                raise errors.whack_holes_missing(
                    f"洞位是在 {self.holes.frame_width}×{self.holes.frame_height} 的画面上标定的，"
                    f"现在的画面是 {width}×{height}：请重新标定洞位")
            unread = self._balance_unread(run, width, height)
            if self.config.day_loss_wan > 0 and unread is not None:
                # 过了这条线号里的分数就用不了：读不了余额就保证不了线前停下，不开始（别的几条只是提示一声）
                raise errors.whack_stake_unreadable(
                    f"设了当日亏损 {self.config.day_loss_wan:,} 万就停，可是{unread}，没法保证到线之前停下："
                    "先解决它，或者把当日亏损设成 0 再开始")
            t = time.perf_counter()
            ended, carried = self._ended, None
            if (ended is not None and ended.day == today and ended.day_start is not None
                    and run.t_controls is not None and max(run.away_s, t - run.t_controls) <= _SAME_ACCOUNT_S):
                # 上一场结束以后控件一直看得见：没换号，这个号今天的起点照旧，余额差多少都不管（停下以后才到账的
                # 奖励、手动点的几下都算在今天里）
                carried = dayline.Origin(ended.day_start, ended.id if ended.day_first is None else ended.day_first,
                                         ended.day_midnight)
            session_id = self.store.begin_session(SessionInfo(
                device=run.device_label, model=run.model_label, frame_width=width, frame_height=height,
                config=self.config.to_json(), holes=self.holes.to_json(),
            ), t)
            self._session = _Session(session_id, t, _now(), played=played, carried=carried, day=today)
            self._ended, self._notice = None, None
            self._abort.clear()
            self._scheduler.reset()
            self._watcher.reset()  # 触发条件从此刻开始计时，只执行一次的也重新算
            self._watcher.rearm()
            run.tracker.begin_session(session_id)
            if run.stake_job is not None:  # 手动，或回到低倍率：由场次现在来处理
                self._cancel_job(run.stake_job, "开始点击时取消了")
            run.stake_want, run.stake_want_since, run.stake_may, run.stake_home = None, -math.inf, None, None
            run.home_recheck = None
            run.stake_error, run.stake_failures, run.stake_retry_at = None, 0, -math.inf
            config = self.config
            if config.stake_auto:
                if self._digits is None or run.hud_broken:
                    self._notice = "自动倍率没有生效：读倍率用的数字模板没有加载，倍率保持游戏里现在的"
                elif not self.hud.aspect_matches(width, height):
                    self._notice = f"自动倍率没有生效：{self._hud_misfit(width, height)}，倍率保持游戏里现在的"
            if unread is not None and (config.stop_gain_wan or config.stop_gain_pct or config.stop_loss_wan
                                       or config.stop_loss_pct or config.day_gain_wan):
                # 赚、亏多少就停（和本金比的、和这个号今天的起点比的）靠读余额：读不了的话，别让人以为它在管着
                notice = f"赚、亏多少就停没有生效：{unread}"
                self._notice = f"{self._notice}；{notice}" if self._notice else notice
        logger.info("whack session %d started", session_id)
        # 只写这一场真会等的：作用是大怪的类（设了等待的小怪、不参与的都不等）。config 是上面在锁里取的，和场次存下的一致
        waits = ", ".join(f"{name} {ms} ms" for name, ms in sorted(config.class_wait_ms.items())
                          if ms > 0 and config.role(name) is ClassRole.BOSS)
        logger.info("whack session %d: bosses wait %s before they are tapped", session_id, waits or "not at all")

    def stop(self) -> None:
        """正在进行的点击会完成，之后不再有别的点击；正在运行的动作也会被停止，倍率
        更改也一样。启用 自动倍率 时，之后游戏会被恢复到低倍率；没启用、为龙头调过倍率还没调回去的，
        调回龙头出来之前的那一档。"""
        with self._lock:
            run, tapping = self._run, self._session is not None
            if run is not None:
                if run.flow is not None:
                    self._cancel_job(run.flow, "停止点击时取消了")
                if run.stake_job is not None:
                    self._cancel_job(run.stake_job, "停止点击时取消了")
                self._drop_order(run)
            self._end_session(time.perf_counter())
            if run is not None and tapping and self.config.stake_auto:
                self._restore_stake(run, self.config.stake_low)
            elif run is not None and tapping and run.stake_home is not None:
                self._restore_stake(run, run.stake_home, exact=True)
            if run is not None:
                run.stake_home = run.home_recheck = None

    def _drop_order(self, run: _Run) -> None:
        """尚未接手的命令会被丢弃：点击不会发出，动作不会开始，倍率保持不变。"""
        while True:
            try:
                order = run.orders.get_nowait()
            except queue.Empty:
                return
            if isinstance(order, _FlowJob):
                self._cancel_job(order, "停止时取消了")
                self._flow_over(run, order, "cancelled", order.why)
            elif isinstance(order, _StakeJob):
                self._cancel_job(order, "停止时取消了")
                self._stake_over(run, order, "cancelled", order.why)
            else:
                order.ok, order.error = False, "停止时取消"
                run.tap_busy = False

    def _end_session(self, t: float) -> None:
        session = self._session
        if session is None:
            return
        self._session, self._ended = None, session
        session.t_end, session.ended_at = t, _now()
        if self._run is not None:
            # 从现在起记着控件最长有多久没看到：一直看得见，下一场就是同一个号接着打（start）
            self._run.away_s, self._run.t_controls = 0.0, t
            for settled in self._run.tracker.end_session(t):
                self._record(settled)
        if session.balance is not None and session.t_balance is not None:
            # 最后读到的余额：这一场的曲线停在它上面，哪怕它离上一笔不到 _BALANCE_SAMPLE_S
            self._sample_balance(session, session.t_balance, session.balance, last=True)
        charges = session.charges
        charges.flush()  # 最后几下等不到余额了：按扣了钱算
        self.store.end_session(session.id, t)
        logger.info("whack session %d ended: %d taps, %d killed, %d stolen, %d escaped, %d uncertain, "
                    "balance %s → %s", session.id, session.taps, session.killed, session.stolen, session.escaped,
                    session.uncertain, session.balance_start, session.balance)
        logger.info("whack session %d: the bosses took %d taps: %d charged, %d free, %d not told from the balance "
                    "(counted as charged)", session.id, charges.sent, charges.paid, charges.free, charges.unread)

    def _record(self, settled: Settled) -> None:
        config = self.config
        mode, uncertain = config.keyframes, settled.outcome is MoleOutcome.UNCERTAIN
        keep = mode == "all" or (mode == "uncertain" and uncertain)
        # 不确定的画面：记成不确定、原因在设置里选了的，原始画面放进保存位置去标注；一个场次放几张由放的那一边数
        to_label = config.uncertain_frames and uncertain and settled.reason in config.uncertain_reasons
        # 我们打掉的大怪：打倒它时的倍率，和它的倍数。有结算页的等它的结算牌子读完再补（_pay）；白熊、龙龟
        # 没有结算页，等奖励之后左下角的「白熊龙龟结算」读完再补，模型不认识那一类时按默认倍数记
        run = self._run
        ours = settled.slot < 0 and settled.effect_role is ClassRole.KILL_SELF
        counted = ours and settled.slot != DRAGON_SLOT  # 「倍数 − 击打数」只算大怪：龙头的倍数照样读、照样存，不算进去
        plain = settled.class_name in NO_SETTLEMENT
        plaque = plain and run is not None and run.tracker.reads_plaques
        stake: int | None = None
        payout: float | None = None
        if ours:
            stake = next((click.stake for click in reversed(settled.clicks) if click.stake is not None), None)
            if stake is None and run is not None and run.hud_fits:
                stake = run.hud.stake
            if plain and not plaque and self.config.plain_payout > 0:
                payout = self.config.plain_payout
        mole_id = None
        try:
            mole_id = self.store.record(settled, keyframes=keep, to_label=to_label, stake=stake, payout=payout)
        except errors.AppError as exc:
            self.store.error = exc.detail
        if ours and (plaque or not plain) and mole_id is not None and run is not None:
            self._await_payout(run, settled.uid, _Paid(mole_id, stake, settled.class_name, plaque=plaque,
                                                       session_id=settled.session_id if counted else None))
        for session in (self._session, self._ended):
            if session is not None and session.id == settled.session_id:
                if settled.outcome is MoleOutcome.KILLED and settled.effect_role is ClassRole.KILL_OTHER:
                    session.stolen += 1
                elif settled.outcome is MoleOutcome.KILLED:
                    session.killed += 1
                elif settled.outcome is MoleOutcome.ESCAPED:
                    session.escaped += 1
                else:
                    session.uncertain += 1
                if counted:
                    session.boss_kills += 1
                    if payout is not None:  # 白熊、龙龟按默认倍数记的
                        session.boss_paid += 1
                        session.boss_payout += payout
                break
        role = settled.effect_role.value if settled.effect_role else None
        self._recent.appendleft({
            "id": mole_id, "session_id": settled.session_id, "slot": settled.slot,
            "class_name": settled.class_name, "outcome": settled.outcome.value, "reason": settled.reason,
            "clicks": len(settled.clicks), "effect_class": settled.effect_class, "effect_role": role, "at": _now(),
            # 小怪的倍数是固定的，不存进记录：和读记录时一样按类别给出
            "reward": None, "reward_stake": stake,
            "payout": payout if payout is not None else small_payout(settled.slot, settled.class_name, role),
        })
        boss = settled.slot < 0
        same = [item for item in self._recent if (item["slot"] < 0) == boss]
        if len(same) > _RECENT_KEPT:  # 同一类（小怪或大怪）里最旧的那只让位
            oldest = same[-1]
            self._recent = deque(item for item in self._recent if item is not oldest)

    @staticmethod
    def _await_payout(run: _Run, uid: int, paid: _Paid) -> None:
        """持锁：等着读 uid（大怪或随机奖励）的结算牌子。"""
        run.paid[uid] = paid
        while len(run.paid) > _PAID_KEPT:
            del run.paid[next(iter(run.paid))]

    def _record_bonus(self, run: _Run, bonus: Bonus) -> None:
        """持锁：跟踪器在场次中认出了一次随机奖励（钥匙）。记下它和那时的倍率：钥匙是一下攻击带来的，按最后
        一下点击的倍率（不知道时用游戏显示的）；宝库开奖那一页的结算牌子读完后补上开出了多少（_pay）。"""
        if bonus.session_id is None:
            return
        name = run.names.get(bonus.class_id, str(bonus.class_id))
        stake = run.tap_stake
        if stake is None and run.hud_fits:
            stake = run.hud.stake
        bonus_id = None
        try:
            bonus_id = self.store.record_bonus(bonus.session_id, name, bonus.t_first, stake)
        except errors.AppError as exc:
            self.store.error = exc.detail
        if bonus_id is not None:
            self._await_payout(run, bonus.uid, _Paid(bonus_id, stake, name, bonus=True))
        self._bonus_recent.appendleft({
            "id": bonus_id, "session_id": bonus.session_id, "class_name": name, "at": _now(), "stake": stake,
            "reward": None, "payout": None,
        })
        logger.info("a bonus (%s) came at stake %s: bonus %s", name, stake, bonus_id)

    def _follow_payout(self, run: _Run, frame: Frame) -> None:
        """持锁，跟踪器看过这一帧之后。屏幕上是我们打掉的某只大怪的奖励页，或者某次随机奖励（钥匙）的宝库
        开奖时，读结算牌子上的数；左下角是我们打掉的某只白熊或龙龟的「白熊龙龟结算」时，读那块牌子上的数。
        这一页（这块牌子）过去之后，把赢了多少记到它的记录上。"""
        tracker = run.tracker
        owner = tracker.paying
        if owner is None:
            owner = tracker.bonus_paying
        run.payout = self._watch(run, frame, run.payout, owner, tracker.settlement, plaque=False)
        run.plaque = self._watch(run, frame, run.plaque, tracker.plaque_paying, tracker.plaque, plaque=True)

    def _watch(self, run: _Run, frame: Frame, watch: PayoutWatch | None, owner: int | None, box: Box | None, *,
               plaque: bool) -> PayoutWatch | None:
        """持锁：读 owner 的牌子（plaque：左下角的「白熊龙龟结算」，只认金色的字；否则结算页上的）在这一帧的
        框 box 里写着的数。watch 是到目前为止读到的：它的主人变了（那一页、那块牌子过去了，或者换成了另一只
        的），就把它读到的记下来（_pay）。返回现在的。只读等着这种牌子的：白熊、龙龟的奖励页上没有结算，
        那一页过去时不能把它们记成没读到。"""
        if watch is not None and watch.uid != owner:
            self._pay(run, watch)
            watch = None
        paid = run.paid.get(owner) if owner is not None else None
        if paid is None or paid.plaque != plaque:
            return None
        if watch is None:
            watch = PayoutWatch(owner)
        amounts = self._amounts
        if box is None or amounts is None:
            return watch
        try:
            value = amounts.read(frame.image, box, gold=plaque)
        except Exception:  # noqa: BLE001 - 一个读数不值得赔上这个连接
            logger.exception("reading the settlement failed: not read again")
            self._amounts = None
            return watch
        if value is not None:
            watch.see(frame.t, value)
        return watch

    def _pay(self, run: _Run, watch: PayoutWatch) -> None:
        """持锁：一只大怪的奖励页（或一次随机奖励的宝库开奖、一块「白熊龙龟结算」）结束了。牌子上停住过的数里
        最大的那个就是赢的；龙头还要加上结算页上的三块宝藏（倍率的 DRAGON_TREASURES 倍；倍率不知道时加不了，
        只记牌子上的）。除以那时的倍率是倍数。"""
        paid = run.paid.pop(watch.uid, None)
        if paid is None:
            return
        what = "bonus" if paid.bonus else "mole"
        amount = watch.amount
        if amount is None:
            logger.info("the %s of %s (%s %d) was not read: %d readings, none of them held",
                        "plaque" if paid.plaque else "settlement", paid.class_name, what, paid.record_id, watch.reads)
            return
        plaque = amount
        if not paid.bonus and paid.class_name == DRAGON_HEAD and paid.stake:
            amount += DRAGON_TREASURES * paid.stake  # 牌子上方的三块宝藏：一起到账，牌子上没算进去
        try:
            if paid.bonus:
                payout = bonus_payout_of(amount, paid.stake)
                self.store.bonus_reward(paid.record_id, amount, payout)
            else:
                payout = payout_of(amount, paid.stake)
                self.store.reward(paid.record_id, amount, paid.stake, payout)
        except errors.AppError as exc:
            self.store.error = exc.detail
            return
        for session in (self._session, self._ended):
            if not paid.bonus and payout is not None and session is not None and session.id == paid.session_id:
                session.boss_paid += 1
                session.boss_payout += payout
                break
        for item in self._bonus_recent if paid.bonus else self._recent:
            if item["id"] == paid.record_id:
                item.update(reward=amount, payout=payout)
                if not paid.bonus:
                    item["reward_stake"] = paid.stake
                break
        treasures = f" (the plaque {plaque} + the treasures {amount - plaque})" if amount != plaque else ""
        logger.info("%s (%s %d) paid %d at stake %s: payout %s%s", paid.class_name, what, paid.record_id, amount,
                    paid.stake, payout, treasures)

    # -- 线程 --------------------------------------------------------------------------

    def _loop(self, run: _Run) -> None:
        last_seq, counted, since = 0, 0, time.perf_counter()
        try:
            while not run.stop.is_set():
                frame = run.controller.grab(last_seq, timeout=0.25)
                if frame is None:
                    if not run.controller.alive and not run.stop.is_set():
                        self._shutdown(run, error=run.controller.error or "设备连接断开了")
                        return
                    continue
                last_seq = frame.seq
                config = self.config
                # 跟踪器跟踪的内容从 `floor` 开始。点击期间，低置信度截图 还会要求不太确定的框
                # 也一样；它们不改变其他框（没有框会压制更确定的框），只有
                # _look_for_unsure 会拿到它们
                floor = min(config.confidence, config.effect_confidence)
                low = min(floor, config.lowconf_min) if config.lowconf and self._session is not None else floor
                started = time.perf_counter()
                found = run.detector.detect(frame.image, low, run.classes)
                detected = time.perf_counter()
                reading = self._read_hud(run, frame)
                done = time.perf_counter()
                self._step(run, frame, [item for item in found if item.confidence >= floor] if low < floor else found,
                           done, reading)
                if config.lowconf:
                    self._look_for_unsure(run, frame, found, config)
                took = detected - started
                run.detect_ms = took * 1000 if run.frames <= 1 else run.detect_ms * 0.9 + took * 100
                run.frame_age_ms = (done - frame.t) * 1000
                counted += 1
                if done - since >= 1.0:
                    run.fps, counted, since = counted / (done - since), 0, done
        except errors.AppError as exc:
            self._shutdown(run, error=exc.detail)
        except Exception:
            logger.exception("whack loop failed")
            self._shutdown(run, error="打地鼠循环出错，请查看后端日志")

    def _read_hud(self, run: _Run, frame: Frame) -> Reading | None:
        """这一帧中游戏控件显示的内容（循环的线程，不持锁）。None：不读取它们，
        因为这一帧不是布局所测量的形状，或读取不起作用。"""
        digits, hud = self._digits, self.hud
        if digits is None or run.hud_broken or not hud.aspect_matches(frame.width, frame.height):
            return None
        try:
            return digits.read(frame.image, hud, panel=run.panel_wanted)
        except Exception:  # noqa: BLE001 - 控件显示什么不值得赔上这个连接
            logger.exception("reading the game's controls failed: not read again on this connection")
            run.hud_broken = True
            return None

    @staticmethod
    def _see_controls(run: _Run, t: float, reading: Reading | None) -> None:
        """持锁：一帧显示的游戏控件内容，加入对它们已知的内容中。"""
        if reading is not None and reading.stake is not None:
            if run.t_controls is not None:
                run.away_s = max(run.away_s, t - run.t_controls)
            run.t_controls = t
        if reading is None:
            if run.hud_fits:
                run.hud.reset()
            run.hud_fits, run.panel_open, run.panel_frames = False, None, 0
            return
        run.hud.update(t, reading)
        run.hud_fits = True
        if reading.panel is None:
            run.panel_open, run.panel_frames = None, 0
        elif reading.panel == run.panel_open:
            run.panel_frames += 1
        else:
            run.panel_open, run.panel_frames = reading.panel, 1

    def _step(self, run: _Run, frame: Frame, found: list[Detection], now: float,
              reading: Reading | None = None) -> None:
        order: Click | _FlowJob | _StakeJob | None = None
        with self._lock:
            if self._run is not run:
                return
            found = run.tracker.dedupe(found)  # 被读到两次的大怪只算一只，对预览和触发条件也一样
            run.frames += 1
            config = self.config
            run.holes_match = self.holes.aspect_matches(frame.width, frame.height)
            self._see_controls(run, frame.t, reading)
            job = run.flow
            away = job is not None and job.t_start is not None and job.flow.leaves_board  # 不在棋盘上
            if run.holes_match and not away:
                for settled in run.tracker.update(t=frame.t, width=frame.width, height=frame.height,
                                                  detections=found, image=frame.image):
                    self._record(settled)
                for bonus in run.tracker.take_bonuses():
                    self._record_bonus(run, bonus)
                self._follow_payout(run, frame)
            self._gather(run, frame, found, now)
            self._latest = _Latest(frame, found, run.tracker.view(now), run.tracker.reward_showing,
                                   run.tracker.reward_due)
            session = self._session
            if session is not None:
                stopped = self._auto_stop(run, session, frame.t, now, config)
                # _auto_stop 已用本帧的余额核对过击打数，提醒不影响后续点击。
                self._notify_boss_net(run, session)
                if stopped:
                    session = None
            # 当日亏损线还让点多大的一下（None：没有这条线）：比它大的倍率不用，也不点
            room = self._line_room(run, session, frame.t, config) if session is not None else None
            # 自动倍率：应使用的倍率、游戏显示的倍率，以及在该倍率下可以点击什么
            want, why = self._stake_wanted(run, frame.t, config, room)
            if want != run.stake_want or not run.hud.seen:
                # 只有看得到控件的时间才计入：奖励遮住时没人知道桌上有谁，
                # 而低倍率一直是「想要的」并不能成为设置它的理由
                run.stake_want_since = frame.t
            have = run.hud.stake_at(frame.t) if run.hud_fits else None
            run.stake_want, run.stake_why = want, why
            # 自动倍率关着、龙头走了在调回原来的倍率（BACK）：点什么照旧不归它管
            run.stake_may = (None if want is None or why == BACK
                             else tappable(have, want, config.stake_low, only=why == DRAGON))
            run.trigger_states = self._trigger_states(run, frame, found)
            # 在自动停止（确认要不要停，或者等奖励页和动作完）：什么都不再开始，触发条件照常计时
            stopping = session is not None and session.stopping
            due = self._due_flow(run, frame) if session is not None and job is None else None
            if due is not None:
                # 否则先处理正在进行的，或者要停了，不做其他点击
                if not run.tap_busy and run.stake_job is None and not stopping:
                    trigger, flow = due
                    order = run.flow = _FlowJob(flow, "auto", _now(), trigger_id=trigger.id)
                    logger.info("flow %r is due (trigger %s)", flow.name, trigger.id)
            elif (session is not None and not stopping and job is None and run.stake_job is None and run.holes_match
                    and not run.tap_busy and (now - frame.t) * 1000 <= config.stale_frame_ms):
                if want is not None and self._stake_due(run, frame.t, now, want, have):
                    order = run.stake_job = _StakeJob(want, "auto", config.stake_method, _now())
                    logger.info("stake %s → %s (%s)", have, want, why)
                else:
                    # 大怪出来后按它这一类先等一会儿再点（class_wait_ms，见 Target.t_ready）
                    targets = [target for target in run.tracker.targets() if target.t_ready <= frame.t]
                    spare = self._line_room(run, session, frame.t, config, tap=True)
                    if run.stake_may == NOTHING or (spare is not None and (have is None or have > spare)):
                        # 后一种：这一下会让这个号今天的净亏到设的数（倍率、余额说不准时也当成会）
                        targets = []
                    elif run.stake_may == BOSSES:  # 大怪站在大怪位置上：小于 0 的槽位（龙头的槽位也是）
                        targets = [target for target in targets if target.slot < 0]
                    target = self._scheduler.pick(targets, now, config)
                    if target is not None:
                        x1, y1, x2, y2 = target.box
                        click = Click(slot=target.slot, x=(x1 + x2) / 2 * frame.width,
                                      y=(y1 + y2) / 2 * frame.height, width=frame.width, height=frame.height,
                                      frame_seq=frame.seq, t_frame=frame.t, t_sent=now, stake=have,
                                      balance=run.hud.balance_at(frame.t) if run.hud_fits else None)
                        if run.tracker.add_click(target.uid, click):
                            self._scheduler.record(target, now)
                            run.hud.spend(now, have)  # 读到之后的余额之前，押得起多少按扣了这一下算
                            if have is not None:
                                while session.sent and session.sent[0][0] <= now - _LINE_LAG_S:
                                    session.sent.popleft()
                                session.sent.append((now, have))
                            run.tap_busy = True
                            run.tap_stake = have
                            session.taps += 1
                            # 击打数按扣的钱算：倍率比平时的高、只点大怪的时候（BOSSES），这一下扣没扣钱从余额上分得清；
                            # 和小怪同一档点的分不清，照旧按发出去的算。龙头不算大怪，只用来对掉它自己扣的钱
                            session.charges.tap(now, have, boss=target.slot < 0 and target.slot != DRAGON_SLOT,
                                                readable=run.stake_may == BOSSES)
                            order = click
        if order is not None:
            run.orders.put(order)

    def _auto_stop(self, run: _Run, session: _Session, t: float, now: float, config: WhackConfig) -> bool:
        """持锁，每一帧：到了自动停止的条件（_stop_why）就和按「停止」一样停下，页面上说明为什么停了。屏幕上有
        奖励页（或者我们打倒的大怪的奖励还没出来）、正在执行动作时先不停，等它们完，最多等 _STOP_DEFER_S：
        奖励照常记上，动作不会做到一半，调回平时的倍率时控件看得见。确认了就算数：等的时候余额读不到、又回到
        线内也照样停。从确认要不要停起就不点了（session.stopping）。停了为 True。"""
        balance = self._see_balance(run, session, t)
        self._see_day(session)
        if balance is not None:
            self._sample_balance(session, t, balance)
            session.charges.balance(t, balance)  # 点在大怪上的哪几下扣了钱：按这一帧确认的余额对
        if session.due is None:
            why = self._stop_why(run, session, balance, t, now, config)
            if why is None:
                return False
            session.due, session.t_due = why, t
        busy = run.tracker.reward_showing or run.tracker.reward_due or run.flow is not None
        if busy and t - session.t_due < _STOP_DEFER_S:
            return False
        reason, notice = session.due
        logger.info("whack session %d: %s: stopping", session.id, reason)
        self.stop()
        self._notice = notice
        self.notify.post("stop", self._stop_report(session, notice, run.device_label))
        return True

    def _notify_boss_net(self, run: _Run, session: _Session) -> None:
        """持锁：每多赚或多亏一个阈值就提醒。已确定自动停且会发停止通知时，由停止消息一并告知。"""
        config = self.notify.config
        if not config.wants("boss_net") or (session.due is not None and config.on_stop):
            return
        head = session.boss_net_alerts.update(session.boss_net, config.boss_net_threshold)
        if head is not None:
            self.notify.post("boss_net", self._news(run, session, head))

    @staticmethod
    def _stop_report(session: _Session, notice: str, device: str) -> str:
        """自动停止后按结束时的场次快照汇报。发送排队的时间不计入用时。"""
        assert session.t_end is not None and session.ended_at is not None
        start = datetime.fromisoformat(session.started_at)
        end = datetime.fromisoformat(session.ended_at)
        lines = [
            f"自动停止 · 第 {session.id} 场总结",
            f"本场用时 {_duration(session.t_end - session.t_start)}",
        ]
        principal, balance = session.balance_start, session.balance
        if principal is None or balance is None:
            lines.append("本场盈亏 暂无法计算（未读到余额）")
        else:
            gain = balance - principal
            if gain == 0:
                lines.append("本场盈亏 0 金币（持平）")
            else:
                share = f"（{gain / principal:+.2%}）" if principal > 0 else ""
                lines.append(f"本场盈亏 {gain:+,} 金币{share}")
            lines.append(f"余额 {principal:,} → {balance:,} 金币")
            day = session.day_start
            if day is not None and day != principal:  # 这个号今天更早还打过，或者这一场跨了零点
                lines.append(f"这个号今天盈亏 {balance - day:+,} 金币（今天起点 {day:,}）")
        lines.append(f"起止时间 {start:%m-%d %H:%M:%S} → {end:%m-%d %H:%M:%S}")
        lines.append(f"共点击 {session.taps:,} 下，打掉 {session.killed:,} 只")
        if session.boss_kills or session.charges.sent:
            lines.append(WhackEngine._boss_line(session))
        lines.extend([f"停止原因 {notice}", f"设备 {device}"])
        return "\n".join(lines)

    @staticmethod
    def _news(run: _Run, session: _Session, head: str) -> str:
        """持锁：发到手机上的一条消息（app.services.whack.notify）。head 说出了什么事，下面是这次点击到这时的数：
        点了多久、多少下，余额从多少到多少，大怪盈亏。"""
        return "\n".join([head, *WhackEngine._tally(session),
                          f"设备 {run.device_label}，{datetime.now():%m-%d %H:%M}"])

    @staticmethod
    def _tally(session: _Session, done: str = "这次点了") -> list[str]:
        """持锁：一次点击到这时的数，几行字：点了多久、多少下，余额从多少到多少，大怪盈亏。"""
        end = session.t_end if session.t_end is not None else time.perf_counter()
        lines = [f"{done} {_duration(end - session.t_start)}，{session.taps:,} 下"]
        start, balance = session.balance_start, session.balance
        if start is not None and balance is not None:
            gain = balance - start
            lines.append(f"余额 {_money(start)} → {_money(balance)}（{'赚' if gain >= 0 else '亏'}了 {_money(abs(gain))}）")
            day = session.day_start
            if day is not None and day != start:  # 这个号今天更早还打过，或者这一场跨了零点
                lines.append(f"这个号今天{'赚' if balance >= day else '亏'}了 {_money(abs(balance - day))}"
                             f"（今天起点 {_money(day)}）")
        if session.boss_kills or session.charges.sent:
            lines.append(WhackEngine._boss_line(session))
        return lines

    @staticmethod
    def _boss_line(session: _Session) -> str:
        return (f"大怪盈亏 {session.boss_net:+,.0f}（倍数 {session.boss_payout:,.0f} − 击打 "
                f"{session.boss_taps:,}）")

    def brief(self) -> str:
        """现在的情况，几行字（飞书遥控的「状态」，app.services.whack.remote）：连没连设备、点没点，这一次（没在点时
        是上一次）点击的数，游戏里的倍率，正在做的动作，页面上的那句提示。"""
        with self._lock:
            run, session, latest, config = self._run, self._session, self._latest, self.config
            if run is None:
                if self._state is WhackState.CONNECTING:
                    lines = ["正在连接设备"]
                elif self._state is WhackState.ERROR:
                    lines = [f"出错了，设备没连着：{self._error}"]
                else:
                    lines = ["没有连接设备"]
            elif session is not None:
                lines = ["正在点击", *self._tally(session, "已经点了")]
            else:
                lines = ["设备连着，没在点击"]
            if session is None and self._ended is not None:
                lines.extend(self._tally(self._ended, "上一次点了"))
            if run is not None:
                if run.hud_fits and run.hud.stake is not None:
                    lines.append(f"游戏里的倍率 {run.hud.stake:,}，自动倍率{'开' if config.stake_auto else '关'}着")
                if session is None and run.hud_fits and latest is not None:
                    balance = run.hud.balance_at(latest.frame.t)
                    if balance is not None:
                        lines.append(f"余额 {_money(balance)}")
                if run.flow is not None:
                    lines.append(f"正在执行动作「{run.flow.flow.name}」")
                if run.stake_job is not None:
                    lines.append(f"正在把倍率调到 {run.stake_job.target:,}")
                lines.append(f"设备 {run.device_label}")
            if self._notice:
                lines.append(f"提示：{self._notice}")
            return "\n".join(lines)

    def _stop_why(self, run: _Run, session: _Session, balance: int | None, t: float, now: float,
                  config: WhackConfig) -> tuple[str, str] | None:
        """持锁：现在是不是该自动停了，是的话为 (写进日志的, 页面上的提示)。几种都设了的话，哪一种先到就按
        哪一种。balance：这一帧读到的余额（_see_balance），看余额的几种要确认（_balance_stop）。"""
        if config.stop_minutes > 0 and now - session.t_start >= config.stop_minutes * _MINUTE_S:
            return (f"tapped for {config.stop_minutes} minutes",
                    f"点击满 {config.stop_minutes:,} 分钟，已自动停止点击")
        if 0 < config.stop_profit <= session.boss_net:
            return (f"the bosses paid {session.boss_payout:.1f} for {session.boss_taps} taps "
                    f"({session.boss_net:+.1f}, at least {config.stop_profit})",
                    f"大怪的「倍数 − 击打数」到了 {session.boss_net:+,.0f}（设的是 {config.stop_profit:,}），"
                    "已自动停止点击")
        return self._balance_stop(run, session, balance, t, config)

    def _balance_stop(self, run: _Run, session: _Session, balance: int | None, t: float,
                      config: WhackConfig) -> tuple[str, str] | None:
        """持锁：看余额的几种（_balance_why）确认了没有。这一帧读到的余额满足某一条时开始确认，之后读到的都满足、
        过了 _STOP_HOLD_S 才算；读到一个不满足的就作废、接着点：一两帧读错的余额不会让它停。确认的时候读不到余额
        （奖励页遮住了控件、数字在滚），不确认也不作废，等读得到再说：遮住之前读到的不能替遮住之后作证。一直读不到
        的话，过了 _STOP_DEFER_S 按最后读到的停。"""
        if balance is None:
            if session.t_holding is not None and t - session.t_holding >= _STOP_DEFER_S:
                return session.holding
            return None
        why = self._balance_why(run, session, balance, t, config)
        if why is None:
            if session.t_holding is not None:
                logger.info("whack session %d: the balance %d is within the limits again: tapping on",
                            session.id, balance)
            session.t_holding = session.holding = None
            return None
        if session.t_holding is None:
            session.t_holding = t
            logger.info("whack session %d: %s: making sure for %.0f s, not tapping meanwhile", session.id,
                        why[0], _STOP_HOLD_S)
        session.holding = why
        return why if t - session.t_holding >= _STOP_HOLD_S else None

    @staticmethod
    def _see_balance(run: _Run, session: _Session, t: float) -> int | None:
        """持锁：这一帧读到的余额；奖励页遮住了控件、数字在滚（还没有连续两帧一样）时读不到，为 None。顺便
        记下本金（这个场次第一个读到的余额）和最近读到的余额。"""
        state = run.hud
        if not run.hud_fits or state.balance is None or state.t_balance < t:
            return None
        if session.balance_start is None:
            session.balance_start = state.balance
            logger.info("whack session %d: the balance at the start is %d", session.id, state.balance)
        session.balance, session.t_balance = state.balance, t
        return state.balance

    def _see_day(self, session: _Session) -> None:
        """持锁，每一帧：这个号今天的起点（app.services.whack.dayline）。读到本金的那一帧定下来：上一场结束以后
        没换号（start 看出来的），就是上一场的起点；否则按余额接，本金接得上今天更早某一场结束时的余额，就沿着
        往回找到今天最早的那一场，接不上就是本金。过了北京时间零点是新的一天：起点换成最近读到的余额。"""
        today = dayline.day_of(self.clock())
        if session.day_start is None:
            opening = session.balance_start
            if opening is None:
                return
            if today != session.day:  # 开始点击到读到本金之间过了零点：之前的那些是昨天的
                found = dayline.Origin(opening)
            elif session.carried is not None:
                found = session.carried
            else:
                found = dayline.origin(opening, datetime.fromisoformat(session.started_at), session.played)
            session.day, session.played, session.carried = today, (), None
            session.day_start, session.day_first, session.day_midnight = found.start, found.first, found.midnight
            logger.info("whack session %d: this account started the day (%s, UTC+8) with %d: %s", session.id, today,
                        found.start, "this session's first balance" if found.first is None
                        else f"session {found.first}'s {'balance at midnight' if found.midnight else 'first balance'}")
        elif today != session.day and session.balance is not None:
            session.day, session.day_start, session.day_first, session.day_midnight = today, session.balance, None, True
            logger.info("whack session %d: a new day (%s, UTC+8): this account starts it with %d", session.id, today,
                        session.balance)

    def _line_room(self, run: _Run, session: _Session, t: float, config: WhackConfig, *,
                   tap: bool = False) -> int | None:
        """持锁：当日亏损线（day_loss_wan）还让点多大的一下：点了它，这个号今天的净亏仍然不到设的数（到了就算过线）。
        按 balance_left 算：确认的余额减去之后点出去、还没扣在里面的；赢的钱要读到才算。None：没设这条线。余额
        或者今天的起点还不知道时（刚开始点击、控件被挡住太久、画面的比例变了）说不准：什么都不让点（0），读到了
        再说。

        tap：发点击之前问的，再保守一些：_LINE_LAG_S 以内发出的点击都当成还没扣在确认的余额里，不管余额上对没
        对上（balance_left 把过了半秒还对不上的当成没扣钱的下，扣款晚到时会少算）。所以离线只剩几下时点得慢：
        要等前面的几下过了 _LINE_LAG_S、余额上确实没有再少。选倍率不按它（那样剩下的会跟着点击一会儿少一会儿多，
        倍率来回切）。"""
        limit = config.day_loss_wan * 10_000
        if limit <= 0:
            return None
        left = run.hud.balance_left(t) if run.hud_fits else None
        if left is None or session.day_start is None:
            return 0
        balance = run.hud.balance_at(t)
        if tap and balance is not None:
            left = min(left, balance - sum(stake for when, stake in session.sent if when > t - _LINE_LAG_S))
        return max(0, left - (session.day_start - limit) - 1)

    @staticmethod
    def _gain_gap(run: _Run, session: _Session, t: float, config: WhackConfig) -> int | None:
        """持锁：离最近的一条「赚了就停」还差多少金币（追分 stake_chase 按它定打大怪的倍率）：和本金比的
        stop_gain_wan、stop_gain_pct，和这个号今天的起点比的 day_gain_wan，哪条先到算哪条。一条都没设、
        或者余额还没读到：None。"""
        balance, start = run.hud.balance_at(t), session.balance_start
        if balance is None or start is None:
            return None
        targets = []
        if config.stop_gain_wan > 0:
            targets.append(start + config.stop_gain_wan * 10_000)
        if config.stop_gain_pct > 0 and start > 0:
            targets.append(start + -(-start * config.stop_gain_pct // 100))
        if config.day_gain_wan > 0 and session.day_start is not None:
            targets.append(session.day_start + config.day_gain_wan * 10_000)
        return min(targets) - balance if targets else None

    def _sample_balance(self, session: _Session, t: float, balance: int, *, last: bool = False) -> None:
        """持锁：把在 t 读到的余额存进这一场的余额曲线。余额变了才存，而且最多每 _BALANCE_SAMPLE_S 秒一笔
        （每点一下它都变）；last：场次结束时补上最后读到的，不管离上一笔多近。"""
        if balance == session.sampled or (not last and t - session.t_sampled < _BALANCE_SAMPLE_S):
            return
        session.sampled, session.t_sampled = balance, t
        self.store.balance(session.id, t, balance)

    @staticmethod
    def _balance_why(run: _Run, session: _Session, balance: int, t: float,
                     config: WhackConfig) -> tuple[str, str] | None:
        """持锁：余额满足哪一条自动停止（不管满足了多久），(写进日志的, 页面上的提示)；都不满足为 None。赚、亏
        都和本金比，当日的两条和这个号今天的起点比；余额不够点一下的意思是低于平时的倍率（自动倍率开着时，它总能
        退到这一档），关着时低于游戏里现在的倍率。

        当日亏损线（day_loss_wan）：再点一下，今天的净亏就到设的数了，就停（净亏到了它算过线，_line_room 不让
        这样的点击发出去）。「一下」是打大怪的倍率（自动倍率开着时的 stake_boss；追分升了档、离线不够那一档时
        会先退到够得着的档，退到 stake_boss 也不够才停），自动倍率关着时是游戏里现在的倍率。"""
        start = session.balance_start
        if start is None:
            return None
        gain = balance - start
        head = f"余额 {_money(balance)}，本金 {_money(start)}"
        log = f"the balance is {balance}, {gain:+d} on {start}"
        if config.stop_gain_wan > 0 and gain >= config.stop_gain_wan * 10_000:
            return log, f"{head}，赚了 {_money(gain)}（设的是赚 {config.stop_gain_wan:,} 万），已自动停止点击"
        if config.stop_gain_pct > 0 and start > 0 and gain * 100 >= start * config.stop_gain_pct:
            return log, f"{head}，赚了本金的 {gain / start:.1%}（设的是赚 {config.stop_gain_pct}%），已自动停止点击"
        day = session.day_start
        if day is not None and (config.day_gain_wan > 0 or config.day_loss_wan > 0):
            today = balance - day
            day_head = f"余额 {_money(balance)}，这个号今天的起点 {_money(day)}"
            day_log = f"the balance is {balance}, {today:+d} on the {day} this account started the day with"
            if config.day_gain_wan > 0 and today >= config.day_gain_wan * 10_000:
                return day_log, (f"{day_head}，今天{_net(today)}（设的是当日赚 {config.day_gain_wan:,} 万），"
                                 "已自动停止点击")
            if config.day_loss_wan > 0:
                room = today + config.day_loss_wan * 10_000  # 再亏这么多就到线
                if room <= 0:
                    return day_log, (f"{day_head}，今天{_net(today)}，到了设的当日亏损 "
                                     f"{config.day_loss_wan:,} 万，已自动停止点击")
                # 自动倍率开着：打大怪最低也是平时的倍率（stake_boss 设得比它低时）
                one = max(config.stake_boss, config.stake_low) if config.stake_auto else run.hud.stake_at(t)
                if one is not None and room <= one:
                    return day_log, (f"{day_head}，今天{_net(today)}，离设的当日亏损 {config.day_loss_wan:,} 万"
                                     f"只差 {_money(room)}，再点一下（倍率 {one:,}）就到了，已自动停止点击")
        if config.stop_loss_wan > 0 and -gain >= config.stop_loss_wan * 10_000:
            return log, f"{head}，亏了 {_money(-gain)}（设的是亏 {config.stop_loss_wan:,} 万），已自动停止点击"
        if config.stop_loss_pct > 0 and start > 0 and -gain * 100 >= start * config.stop_loss_pct:
            return log, f"{head}，亏了本金的 {-gain / start:.1%}（设的是亏 {config.stop_loss_pct}%），已自动停止点击"
        floor = config.stake_low if config.stake_auto else run.hud.stake_at(t)
        if floor is not None and balance < floor:
            return (f"the balance {balance} is below the stake {floor}",
                    f"余额只剩 {_money(balance)}，不够点一下（倍率 {floor:,}），已自动停止点击")
        return None

    def _look_for_unsure(self, run: _Run, frame: Frame, found: list[Detection], config: WhackConfig) -> None:
        """低置信度截图：场次中模型对其中某些内容不确定的帧会被保留。只保留
        跟踪器所看到的棋盘的帧：洞与屏幕不匹配时不保留，动作
        离开了棋盘时也不保留。"""
        with self._lock:
            session, job = self._session, run.flow
            if (session is None or self._run is not run or not run.holes_match
                    or (job is not None and job.t_start is not None and job.flow.leaves_board)):
                return
            unsure = self.unsure.pick(session.id, frame.t, found, config, names=run.names)
            if not unsure:
                return
            hard = HardFrame(session_id=session.id, session_t0=session.t_start, t=frame.t, width=frame.width,
                             height=frame.height, image=frame.image, found=tuple(found), unsure=tuple(unsure),
                             names=run.names)
        self.hard.offer(hard)

    def _tapper(self, run: _Run) -> None:
        while not run.stop.is_set():
            try:
                order = run.orders.get(timeout=0.25)
            except queue.Empty:
                continue
            if isinstance(order, _FlowJob):
                if not self._play(run, order):
                    return
                continue
            if isinstance(order, _StakeJob):
                if not self._set_stake(run, order):
                    return
                continue
            click = order
            error = None
            try:
                timing = run.controller.tap(click.x, click.y, width=click.width, height=click.height,
                                            press_s=self.config.press_ms / 1000, abort=self._abort)
            except ControllerError as exc:
                timing, error = None, exc.detail
            with self._lock:
                if timing is not None:
                    click.t_down, click.t_up, click.ok = timing.t_down, timing.t_up, True
                    self._taps_shown.append((click.x / click.width, click.y / click.height, timing.t_down))
                    run.taps += 1
                else:
                    click.ok, click.error = False, error
                    run.tap_errors += 1
                run.tap_busy = False
            if error is not None:
                self._shutdown(run, error=f"点击失败：{error}")
                return

    # -- 动作和触发条件 --------------------------------------------------------------------------------

    @staticmethod
    def _table(run: _Run, t: float) -> Table | None:
        """持锁：游戏的控件现在说明的桌上的情况，给触发条件看。None：最新一帧上看不见控件
        （奖励让屏幕变暗，或帧不是布局所量的形状），桌上的情况这一帧看不出来。"""
        if not run.hud_fits or not run.hud.seen:
            return None
        state = run.hud
        return Table(others=state.others, alone=state.alone(t), seats=tuple(state.seat_stakes()),
                     stake=state.stake_at(t), balance=state.balance_at(t))

    def _trigger_states(self, run: _Run, frame: Frame, found: list[Detection]) -> dict[str, bool | None]:
        """持锁：这一帧上每个触发条件的条件满不满足（不看已持续多久；None：看不出来）。场次
        之外也算，页面上能看到正在设置的条件现在成不成立。"""
        if not self.triggers:
            return {}
        sightings = [Sighting(run.names.get(d.class_id, str(d.class_id)), float(d.confidence),
                              run.tracker.role(d.class_id) in TARGET_ROLES) for d in found]
        table = self._table(run, frame.t)
        return {trigger.id: met(trigger.conditions, sightings, table) for trigger in self.triggers}

    def _due_flow(self, run: _Run, frame: Frame) -> tuple[Trigger, Flow] | None:
        """条件已持续足够久的触发条件和它要执行的动作，如果动作适合这一帧（否则这个触发条件
        会休息一会儿）。"""
        due = self._watcher.due(self.triggers, frame.t, run.trigger_states)
        if due is None:
            return None
        flow = next((entry for entry in self.flows if entry.id == due.flow_id), None)
        if flow is None:  # 保存时检查过：不会发生
            return None
        if flow.aspect_matches(frame.width, frame.height):
            return due, flow
        self._watcher.rest(due.id, frame.t + max(due.cooldown_ms / 1000, _MISFIT_REST_S))
        self._log_flow(flow, "auto", due.id, "failed", self._misfit(flow, frame.width, frame.height), _now(), 0.0, 0)
        return None

    @staticmethod
    def _misfit(flow: Flow, width: int, height: int) -> str:
        return (f"动作是在 {flow.frame_width}×{flow.frame_height} 的画面上设置的，现在的画面是 {width}×{height}，"
                "比例不同：请在现在的画面上重新选点")

    @staticmethod
    def _cancel_job(job: _FlowJob | _StakeJob, why: str) -> None:
        if not job.cancel.is_set():
            job.why = why
            job.cancel.set()

    def _log_flow(self, flow: Flow, trigger: str, trigger_id: str | None, status: str, error: str | None,
                  started_at: str, elapsed_s: float, steps_done: int) -> None:
        self._flow_log.appendleft({
            "flow_id": flow.id, "name": flow.name, "trigger": trigger, "trigger_id": trigger_id, "status": status,
            "error": error,
            "started_at": started_at, "elapsed_s": round(elapsed_s, 1), "steps_done": steps_done,
            "steps": len(flow.steps),
        })
        log = logger.info if status == "done" else logger.warning
        log("flow %r (%s) %s after %d of %d steps%s", flow.name, trigger, status, steps_done, len(flow.steps),
            f": {error}" if error else "")

    def _flow_over(self, run: _Run, job: _FlowJob, status: str, error: str | None) -> None:
        """持锁。每个触发条件都重新开始计时（屏幕已是另一个了），绑定这个动作的触发条件各自
        休息自己的冷却时间（手动执行的也一样：它刚做过了）；其中只执行一次的，动作做完了就记为
        执行过。离开了棋盘的动作之后，只执行一次的都重新算：新的棋盘上一切重新看。"""
        t = time.perf_counter()
        if run.flow is job:
            run.flow = None
        left = job.t_start is not None and job.flow.leaves_board
        if job.t_start is not None:
            # 它在屏幕上做了事。在另一个棋盘上桌上可能坐着别人；在这个棋盘上
            # 它的一次点击可能落在了倍率控件上：倍率要重新读，而且点之前显示的那一档 _STAKE_SETTLE_S 之内照样不采信
            # （它的每一下点击都这样记过，见 _touch）。不能只是忘掉倍率：那会把这一条也清掉，画面上还没跟上的旧档
            # 就又被当真了
            if job.flow.leaves_board:
                run.hud.reset()
            else:
                run.hud.touched(t, _STAKE_SETTLE_S)
                if run.stake_home is not None:  # 自动倍率关着、为龙头管着倍率：看动作改没改它（_dragon_wanted）
                    run.home_recheck = job.stake_before if job.stake_before is not None else self.config.stake_dragon
        self._watcher.reset()
        if left:
            self._watcher.rearm()
        for trigger in self.triggers:
            if trigger.flow_id == job.flow.id:
                self._watcher.rest(trigger.id, t + trigger.cooldown_ms / 1000)
                if trigger.once and status == "done" and not left:
                    self._watcher.spend(trigger.id)
        self._log_flow(job.flow, job.trigger, job.trigger_id, status, error, job.started_at,
                       t - job.t_start if job.t_start is not None else 0.0, job.steps_done)

    def _play(self, run: _Run, job: _FlowJob) -> bool:
        """在点击线程中依次执行动作的步骤。False：设备失败（连接
        被关闭）。"""
        flow = job.flow
        with self._lock:
            latest = self._latest if self._run is run else None
            problem = None
            if job.cancel.is_set():
                problem = "cancelled"
            elif latest is None:
                problem = "还没有收到设备画面"
            elif not flow.aspect_matches(latest.frame.width, latest.frame.height):
                problem = self._misfit(flow, latest.frame.width, latest.frame.height)
            if problem is not None:
                if problem == "cancelled":
                    self._flow_over(run, job, "cancelled", job.why)
                else:
                    self._flow_over(run, job, "failed", problem)
                return True
            t = time.perf_counter()
            job.t_start = t
            job.stake_before = run.hud.stake_at(t) if run.hud_fits else None
            if flow.leaves_board:  # 棋盘上的动物不会再被看到
                for settled in run.tracker.leave(t):
                    self._record(settled)
                run.payout = None  # 读到一半的结算也一样：不知道它最后停在多少，不记
                if run.plaque is not None:  # 左下角的「白熊龙龟结算」上的数不滚：停住过的就是赢的
                    self._pay(run, run.plaque)
                    run.plaque = None
            else:
                run.tracker.hold(t)
        status, error, device_error = "done", None, None
        try:
            for index, step in enumerate(flow.steps):
                with self._lock:
                    job.step = index
                self._do(run, job, step, index)
                if job.cancel.is_set():
                    break
                with self._lock:
                    job.steps_done = index + 1
        except _FlowFailed as exc:
            status, error = "failed", str(exc)
        except ControllerError as exc:
            status, error, device_error = "failed", exc.detail, exc.detail
        if status == "done" and job.cancel.is_set():
            status, error = "cancelled", job.why
        with self._lock:
            if not flow.leaves_board:
                run.tracker.release(time.perf_counter())
            self._flow_over(run, job, status, error)
        if device_error is not None:
            self._shutdown(run, error=f"动作「{flow.name}」操作设备失败：{device_error}")
            return False
        return True

    def _screen(self, run: _Run) -> tuple[int, int]:
        """最新一帧的尺寸：触摸按它发送（设备会丢弃为其他尺寸生成的触摸）。"""
        with self._lock:
            latest = self._latest if self._run is run else None
        if latest is None:
            raise _FlowFailed("没有设备画面了")
        return latest.frame.width, latest.frame.height

    def _do(self, run: _Run, job: _FlowJob, step: FlowStep, index: int) -> None:
        if step.kind == "wait":
            job.cancel.wait(step.ms / 1000)
        elif step.kind == "wait_for":
            self._wait_for(run, job, step, index)
        elif step.kind == "back":
            run.controller.back()
        else:
            self._touch(run, step, job.cancel)

    def _touch(self, run: _Run, step: FlowStep, abort: threading.Event) -> None:
        """动作的一次点击或滑动，或手动完成的。它可能落在倍率控件上（像「20W倍」那样点开面板选一档），所以和调倍率
        时一样（_tap_control）：从发送之前起倍率就不再已知，点之前显示的那一档在这一下按完后 _STAKE_SETTLE_S 之内
        不再采信。只是忘掉它不够：画面比游戏晚一点才跟上，点完之后的几帧还写着旧的那一档，会被重新读成现在的倍率，
        按它去点小怪（12-14 第 67–69 场就这样按 20 万点了约 5 下小怪，记录里写的是 1,000）。"""
        width, height = self._screen(run)
        busy_s = ((step.ms / 1000 if step.ms > 0 else self.config.press_ms / 1000) if step.kind == "tap"
                  else step.ms / 1000)
        with self._lock:
            run.hud.touched(time.perf_counter(), _STAKE_SETTLE_S + busy_s)
        if step.kind == "tap":
            press = busy_s
            timing = run.controller.tap(step.x * width, step.y * height, width=width, height=height, press_s=press,
                                        abort=abort)
            shown = [(step.x, step.y)]
        else:
            timing = run.controller.swipe(step.x * width, step.y * height, step.x2 * width, step.y2 * height,
                                          width=width, height=height, duration_s=step.ms / 1000, abort=abort)
            shown = [(step.x, step.y), (step.x2, step.y2)]
        with self._lock:
            for x, y in shown:
                self._taps_shown.append((x, y, timing.t_down))

    def _wait_for(self, run: _Run, job: _FlowJob, step: FlowStep, index: int) -> None:
        """直到步骤的某个类别出现（gone：一个都不出现）并持续 SURE_S，最多 step.ms。"""
        deadline = time.perf_counter() + step.ms / 1000
        since: float | None = None
        seq = -1
        while not job.cancel.is_set():
            with self._lock:
                latest = self._latest if self._run is run else None
                if latest is not None and latest.frame.seq != seq:
                    seq = latest.frame.seq
                    config = self.config
                    seen = any(
                        run.names.get(d.class_id) in step.classes and d.confidence >= (
                            config.effect_confidence if run.tracker.role(d.class_id) in EFFECT_ROLES
                            else config.confidence)
                        for d in latest.detections)
                    if seen != step.gone:
                        since = latest.frame.t if since is None else since
                        if latest.frame.t - since >= SURE_S:
                            return
                    else:
                        since = None
            if time.perf_counter() >= deadline:
                if step.on_timeout == "stop":
                    names = "、".join(step.classes)
                    raise _FlowFailed(f"第 {index + 1} 步等了 {step.ms / 1000:g} 秒，{names}还没有"
                                      f"{'消失' if step.gone else '出现'}")
                return
            job.cancel.wait(_WAIT_POLL_S)

    def run_flow(self, flow_id: str) -> None:
        """现在手动执行一个动作（页面上的按钮，或画面上的快捷按钮），场次期间也可以；它在
        正在进行的点击之后开始。"""
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            flow = next((entry for entry in self.flows if entry.id == flow_id), None)
            if flow is None:
                raise errors.whack_flow_not_found("没有这个动作，可能已经删掉了")
            if run.flow is not None:
                raise errors.whack_busy(f"动作「{run.flow.flow.name}」正在执行，请等它结束或先停止它")
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                raise errors.whack_busy("正在标定洞位，请等标定结束")
            latest = self._latest
            if latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            if not flow.aspect_matches(latest.frame.width, latest.frame.height):
                raise errors.whack_flow_misfit(self._misfit(flow, latest.frame.width, latest.frame.height))
            job = run.flow = _FlowJob(flow, "manual", _now())
            run.orders.put_nowait(job)  # 给它留位置：最多只有一个点击在等待
        logger.info("flow %r ordered by hand", flow.name)

    def cancel_flow(self) -> None:
        """停止正在运行的动作（正在进行的按下会被提前截断）；没有动作在运行时什么都不做。"""
        with self._lock:
            run = self._run
            if run is not None and run.flow is not None:
                self._cancel_job(run.flow, "手动停止")

    def set_flows(self, flows: Sequence[Flow], triggers: Sequence[Trigger]) -> None:
        """整份动作和触发条件（已由 flows.check_flows 检查过）；存不下来就不换。正在运行的动作
        照原样继续；触发条件重新开始计时（条件可能改了），正在休息的接着休息；已经执行过的只执行
        一次的，没改过的接着等条件变化，改过的（包括关了又开的）重新算。"""
        with self._lock:
            try:
                self._files.save_flows(flows, triggers)
            except OSError as exc:
                raise errors.storage_error(exc) from exc
            before = {trigger.id: trigger for trigger in self.triggers}
            self.flows, self.triggers = list(flows), list(triggers)
            self._watcher.reset()
            self._watcher.rearm(keep=[trigger.id for trigger in triggers if before.get(trigger.id) == trigger])

    def operate(self, step: FlowStep) -> None:
        """现在手动执行一次点击、滑动或返回键：用于在页面上录制动作。不在点击期间或
        动作运行期间执行，那会妨碍它们。"""
        if step.kind not in ("tap", "swipe", "back"):
            raise errors.validation_error("只能手动点击、滑动或按返回键")
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能手动操作，请先停止")
            if run.flow is not None:
                raise errors.whack_busy(f"动作「{run.flow.flow.name}」正在执行，请等它结束")
            if run.stake_job is not None:
                raise errors.whack_busy("正在切换倍率，请等它结束")
            if self._latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            # 点击可能落在倍率控件上：要重新读取，点之前显示的那一档一会儿之内不再采信（见 _touch）
            run.hud.touched(time.perf_counter(), _STAKE_SETTLE_S)
        try:
            if step.kind == "back":
                run.controller.back()
            else:
                self._touch(run, step, self._abort)
        except _FlowFailed as exc:
            raise errors.whack_not_connected(str(exc)) from exc
        except ControllerError as exc:
            self._shutdown(run, error=f"手动操作失败：{exc.detail}")
            raise errors.whack_not_connected(f"手动操作失败：{exc.detail}") from exc
        finally:
            with self._lock:
                run.hud.touched(time.perf_counter(), _STAKE_SETTLE_S)  # …… 手指按下期间读到的内容不算

    # -- 自动倍率 (app.services.whack.hud) ------------------------------------------------------

    def _hud_misfit(self, width: int, height: int) -> str:
        return (f"倍率控件的位置是在 {self.hud.frame_width}×{self.hud.frame_height} 的画面上量的，"
                f"现在的画面是 {width}×{height}，比例不同，读不了倍率")

    def _balance_unread(self, run: _Run, width: int, height: int) -> str | None:
        """持锁：这种画面上为什么读不了余额（赚、亏多少就停都靠它）；读得了为 None。"""
        if self._digits is None or run.hud_broken:
            return "读余额用的数字模板没有加载"
        if not self.hud.aspect_matches(width, height):
            return (f"控件的位置是在 {self.hud.frame_width}×{self.hud.frame_height} 的画面上量的，"
                    f"现在的画面是 {width}×{height}，比例不同，读不了余额")
        return None

    def _stake_wanted(self, run: _Run, t: float, config: WhackConfig,
                      room: int | None = None) -> tuple[int | None, str]:
        """在持有锁的情况下：自动倍率 现在使用的倍率，以及原因。None：它不改动倍率，
        点击什么也不取决于它。自动倍率关着时只管龙头（_dragon_wanted）。room：当日亏损线还让点多大的一下
        （_line_room；None：没有这条线）。打大怪的倍率平时是 stake_boss，开了追分（stake_chase）时离「赚了就停」
        的目标越远越高（hud.chased）。"""
        if not config.stake_auto:
            return self._dragon_wanted(run, t, config, room)
        session = self._session
        if session is None:
            return None, IDLE
        if not run.hud_fits:
            return None, MISFIT
        boss = config.stake_boss
        if config.stake_chase > 0:
            boss = chased(boss, self._gain_gap(run, session, t, config), config.stake_chase, have=run.hud.stake)
        return wanted(run.hud, t, low=config.stake_low, boss=boss, bankroll=config.stake_bankroll,
                      boss_up=run.tracker.boss_up(),
                      dragon=config.stake_dragon if run.tracker.dragon_up() else None, room=room)

    def _dragon_wanted(self, run: _Run, t: float, config: WhackConfig,
                       room: int | None = None) -> tuple[int | None, str]:
        """持锁，自动倍率关着：平时不动倍率，只有龙头按它自己的倍率（stake_dragon）打。龙头在场时调到它，
        调之前游戏里的倍率记在 stake_home；龙头走了调回 stake_home（BACK），调回去了就不再管。不在点击、读不了
        控件时不管。

        龙头在场、游戏里现在是哪一档还说不准时（刚执行完点过控件的动作、控件被挡住、正在调倍率），先不记 stake_home，
        也什么都不点（倍率未知时 tappable 什么都不给点），等读准了再记。不然会把画面上还没跟上的那一档当成它：12-14
        第 55 场开场的「20W倍」刚点完，把还写着的 100 记成了它，龙头走后调回 100，而游戏里本来是 20 万；倍率说不准时
        也会照点龙头。倍率一直读不出时，龙头在场的整段时间都不点：龙头在场时场上没有别的动物，按说不准的倍率去点它，
        可能就是按 20 万在点。

        记下 stake_home 之后执行了动作（像开始点击时龙头已经在场，接着开场的「20W倍」把倍率调到 20 万）：动作做完、
        倍率读准以后，和动作开始时不一样，就以动作改成的那一档为准（home_recheck）。龙头还在，它就是龙头走后调回的
        那一档；龙头已经走了，就不再调回去。"""
        if self._session is None or not run.hud_fits:
            return None, OFF
        if run.home_recheck is not None and run.flow is None and run.stake_job is None:
            known = run.hud.stake_at(t)
            if known is not None:
                before, run.home_recheck = run.home_recheck, None
                if known != before and run.stake_home is not None:
                    run.stake_home = known if run.tracker.dragon_up() else None
        if run.tracker.dragon_up():
            if run.stake_home is None:
                known = run.hud.stake_at(t)
                if known is None or run.flow is not None or run.stake_job is not None:
                    return config.stake_dragon, DRAGON
                run.stake_home = known
            # 「平时的倍率」是龙头出来之前游戏里的那一档：比它高的打龙头倍率同样要余额够
            return wanted(run.hud, t, low=run.stake_home, boss=config.stake_boss, bankroll=config.stake_bankroll,
                          boss_up=False, dragon=config.stake_dragon, room=room)
        if run.stake_home is not None and run.hud.stake_at(t) == run.stake_home:
            run.stake_home = run.home_recheck = None
        if run.stake_home is None:
            return None, OFF
        return run.stake_home, BACK

    @staticmethod
    def _stake_due(run: _Run, t: float, now: float, want: int, have: int | None) -> bool:
        """持锁：现在要更改倍率。倍率已知且不是应使用的那个，那个
        已持续一会儿（每次奖励之后的一瞬间，桌上有谁是不确定的），
        控件可见且有效，不在等被打倒的大怪的奖励（那时什么都不点），并且上一次失败的更改已经过去了一会儿。"""
        return (have is not None and have != want and t - run.stake_want_since >= _STAKE_STABLE_S
                and run.hud.seen and not run.tracker.reward_showing and not run.tracker.reward_due
                and now >= run.stake_retry_at)

    def _restore_stake(self, run: _Run, low: int, *, exact: bool = False) -> None:
        """持锁，点击已结束：把游戏调回低倍率，除非它显示的就是那个
        （或更低），或它的控件完全无法读取。exact：调回的就是 low 这一档（自动倍率关着时龙头出来之前的
        倍率），比它低也要调上去。"""
        stake = run.hud.stake
        if not run.hud_fits or (stake is not None and (stake == low if exact else stake <= low)):
            return
        job = run.stake_job = _StakeJob(low, "restore", self.config.stake_method, _now())
        run.orders.put_nowait(job)  # 给它留位置：最多一个点击和一个动作在等待
        logger.info("stake back to %s", low)

    def set_stake(self, stake: int, method: str | None = None) -> None:
        """现在手动设置游戏的倍率：用于查看它的控件是否在布局所说的位置，以及
        对它们的点击是否有效。不在点击期间，也不在动作运行期间。结果在状态中：
        运行时为 stake.changing，之后是 stake.log 的第一条。"""
        if stake not in STAKES:
            raise errors.validation_error("倍率只能是 " + "、".join(f"{value:,}" for value in STAKES))
        with self._lock:
            run = self._run
            if run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能手动切换倍率，请先停止")
            if run.flow is not None:
                raise errors.whack_busy(f"动作「{run.flow.flow.name}」正在执行，请等它结束")
            if run.stake_job is not None:
                raise errors.whack_busy("正在切换倍率，请等它结束")
            latest = self._latest
            if latest is None:
                raise errors.whack_not_connected("还没有收到设备画面，请稍候再试")
            if self._digits is None or run.hud_broken:
                raise errors.whack_stake_unreadable("读倍率用的数字模板没有加载，请查看后端日志")
            if not self.hud.aspect_matches(latest.frame.width, latest.frame.height):
                raise errors.whack_stake_unreadable(self._hud_misfit(latest.frame.width, latest.frame.height))
            job = run.stake_job = _StakeJob(stake, "manual", method or self.config.stake_method, _now())
            run.orders.put_nowait(job)
        logger.info("stake %s ordered by hand", stake)

    def _set_stake(self, run: _Run, job: _StakeJob) -> bool:
        """在点击线程中更改倍率：点击游戏的控件，每一次都对照之后帧
        显示的内容检查。False：设备失败（连接被关闭）。"""
        with self._lock:
            if job.cancel.is_set():
                self._stake_over(run, job, "cancelled", job.why)
                return True
            job.t_start = time.perf_counter()
        status, error, device_error = "done", None, None
        try:
            self._change_stake(run, job, job.t_start)
        except _StakeFailed as exc:
            status, error = "failed", str(exc)
        except ControllerError as exc:
            status, error, device_error = "failed", exc.detail, exc.detail
        if status == "done" and job.cancel.is_set():
            status, error = "cancelled", job.why
        with self._lock:
            self._stake_over(run, job, status, error)
        if device_error is not None:
            self._shutdown(run, error=f"切换倍率时操作设备失败：{device_error}")
            return False
        return True

    def _change_stake(self, run: _Run, job: _StakeJob, t_start: float) -> None:
        """倍率达到 job.target 或被取消时返回；否则抛出 _StakeFailed。"""
        deadline = t_start + (_STAKE_RESTORE_S if job.origin == "restore" else _STAKE_CHANGE_S)
        hud = self.hud
        if job.method == "panel" and hud.panel:
            if self._stake_by_panel(run, job, hud, deadline):
                return
            with self._lock:
                job.fell_back = True
            logger.warning("the stake's panel did not set %s: by the arrows", job.target)
        # 用箭头：一次点击一档，从帧显示的当前倍率朝目标方向
        have = self._await_stake(run, job, deadline)
        misses = 0
        while have is not None and have != job.target:
            if job.taps >= _STAKE_TAPS:
                raise _StakeFailed(f"点了 {job.taps} 次控件，倍率是 {have:,}，还不是 {job.target:,}")
            self._tap_control(run, job, hud.up if job.target > have else hud.down)
            after = self._await_stake(run, job, deadline)
            if after == have:
                misses += 1
                if misses >= _STAKE_MISSES:
                    raise _StakeFailed(f"点了 {misses} 次箭头，倍率一直是 {have:,}，没有变：箭头的位置可能不对")
            else:
                misses = 0
            have = after

    def _stake_by_panel(self, run: _Run, job: _StakeJob, hud: Hud, deadline: float) -> bool:
        """用面板设置倍率：点击倍率框打开面板，点击想要的倍率的按钮
        设置那一档，如果面板不自行关闭，再点击一次倍率框关闭它。True：没有剩余的事
        （倍率已是想要的，或更改被取消）；False：
        面板没能完成。"""
        have = self._await_stake(run, job, deadline)
        if have is None or have == job.target:
            return True
        with self._lock:
            run.panel_wanted, run.panel_open, run.panel_frames = True, None, 0
        try:
            opened = self._await_panel(run, job, None, _PANEL_LOOK_S)
            if opened is None:
                return job.cancel.is_set()
            if not opened:
                self._tap_control(run, job, middle(hud.stake))
                if not self._await_panel(run, job, True, _PANEL_MOVE_S):
                    return job.cancel.is_set()
            self._tap_control(run, job, middle(hud.panel[STAKES.index(job.target)]))
            after = self._await_stake(run, job, deadline)
            if after is None:
                return True
            if self._await_panel(run, job, False, _PANEL_MOVE_S) is None and not job.cancel.is_set():
                self._tap_control(run, job, middle(hud.stake))  # 仍然打开
                self._await_panel(run, job, False, _PANEL_MOVE_S)
                after = self._await_stake(run, job, deadline)
            return after is None or after == job.target
        finally:
            with self._lock:
                run.panel_wanted, run.panel_open, run.panel_frames = False, None, 0

    def _await_stake(self, run: _Run, job: _StakeJob, deadline: float) -> int | None:
        """直到帧说明倍率是多少（控件可见），最晚到 deadline：那时
        更改已失败。None：已取消。"""
        while not job.cancel.is_set():
            with self._lock:
                latest = self._latest if self._run is run else None
                if latest is not None and run.hud_fits and run.hud.seen:
                    have = run.hud.stake_at(latest.frame.t)
                    if have is not None:
                        if job.before is None:
                            job.before = have
                        return have
            if time.perf_counter() >= deadline:
                raise _StakeFailed("读不出倍率：控件被挡住了，或者画面上不是打地鼠的桌面")
            job.cancel.wait(_WAIT_POLL_S)
        return None

    def _await_panel(self, run: _Run, job: _StakeJob, opened: bool | None, timeout_s: float) -> bool | None:
        """直到连续几帧显示面板打开或关闭（opened：直到它们显示成那样），
        最多 timeout_s。它们显示的内容；None：及时没有这种情况，或已取消。"""
        deadline = time.perf_counter() + timeout_s
        while not job.cancel.is_set():
            with self._lock:
                if (self._run is run and run.panel_open is not None and run.panel_frames >= _PANEL_FRAMES
                        and (opened is None or run.panel_open == opened)):
                    return run.panel_open
            if time.perf_counter() >= deadline:
                return None
            job.cancel.wait(_WAIT_POLL_S)
        return None

    def _tap_control(self, run: _Run, job: _StakeJob, point: Point) -> None:
        """对倍率控件的一次点击。从发送之前起倍率就不再已知：只有之后帧
        显示的内容才能说明它是多少。"""
        press = self.config.press_ms / 1000
        with self._lock:
            latest = self._latest if self._run is run else None
            if latest is None:
                raise _StakeFailed("没有设备画面了")
            width, height = latest.frame.width, latest.frame.height
            run.hud.touched(time.perf_counter(), _STAKE_SETTLE_S + press)
            job.taps += 1
        timing = run.controller.tap(point[0] * width, point[1] * height, width=width, height=height, press_s=press,
                                    abort=job.cancel)
        with self._lock:
            self._taps_shown.append((point[0], point[1], timing.t_down))

    def _stake_over(self, run: _Run, job: _StakeJob, status: str, error: str | None) -> None:
        """持锁。"""
        t = time.perf_counter()
        if run.stake_job is job:
            run.stake_job = None
        elapsed = t - job.t_start if job.t_start is not None else 0.0
        if status == "done":
            run.stake_error, run.stake_failures = None, 0
            if job.taps:
                run.stake_changes += 1
        elif status == "failed":
            run.stake_error = error
            run.stake_retry_at = t + _STAKE_RETRY_S[min(run.stake_failures, len(_STAKE_RETRY_S) - 1)]
            run.stake_failures += 1
            if job.origin == "restore" and self._session is None:
                self._notice = f"没能把倍率调回 {job.target:,}（{error}），请在游戏里手动调回"
        if not job.taps and job.origin != "manual" and status != "failed":
            return  # 什么都没做，也没人要求：不值得记一行
        self._stake_log.appendleft({
            "target": job.target, "origin": job.origin, "method": job.method, "fell_back": job.fell_back,
            "status": status, "error": error, "started_at": job.started_at, "elapsed_s": round(elapsed, 1),
            "taps": job.taps, "before": job.before, "after": run.hud.stake if status == "done" else None,
        })
        log = logger.info if status == "done" else logger.warning
        log("stake %s → %s (%s, %s) %s after %d taps in %.1f s%s", job.before, job.target, job.origin, job.method,
            status, job.taps, elapsed, f": {error}" if error else "")

    def _hud_overlay(self, run: _Run, t: float) -> tuple[list[tuple[Rect, str, bool]], str | None]:
        """持锁，供预览用：游戏控件被读取成的内容，每个为（框、文字、是否
        可信），以及正在进行的倍率更改在做什么。"""
        job = run.stake_job
        doing = None
        if job is not None:
            doing = (f"正在把倍率调到 {job.target:,}：不点地鼠" if job.t_start is not None
                     else f"等着把倍率调到 {job.target:,}")
        if not run.hud_fits:
            return [], doing
        hud, state = self.hud, run.hud
        stake = state.stake_at(t)
        boxes = [(hud.stake, f"倍率 {stake:,}" if stake is not None else "倍率 ?", stake is not None)]
        balance = state.balance_at(t)
        if balance is not None:
            boxes.append((hud.balance, f"余额 {balance:,}", True))
        for rect, seat in zip(hud.seats, state.seat_stakes(), strict=False):
            if seat is not None:
                boxes.append((rect, f"玩家 {seat:,}", True))
        return boxes, doing

    def _previewer(self, run: _Run) -> None:
        drawn = -1
        while not run.stop.is_set():
            if not self.preview.wait_wanted(0.5):
                continue
            started = time.perf_counter()
            with self._lock:
                latest = self._latest if self._run is run else None
                holes, taps, fps = self.holes, list(self._taps_shown), self.config.preview_fps
                roles = {class_id: run.tracker.role(class_id) for class_id in run.names}
                job = run.flow
                flow_text = None if job is None else (
                    f"动作「{job.flow.name}」第 {job.step + 1}/{len(job.flow.steps)} 步：不点地鼠"
                    if job.t_start is not None else f"动作「{job.flow.name}」等着开始")
                controls, stake_text = self._hud_overlay(run, latest.frame.t) if latest is not None else ([], None)
            if latest is not None and latest.frame.seq != drawn:
                drawn = latest.frame.seq
                try:
                    image = render(latest.frame.image, detections=latest.detections, names=run.names, roles=roles,
                                   holes=holes, slots=latest.view, taps=taps, now=time.perf_counter(),
                                   reward_showing=latest.reward_showing, reward_due=latest.reward_due,
                                   flow_text=flow_text, controls=controls, stake_text=stake_text)
                    self.preview.publish(encode_jpeg(image))
                except Exception:  # noqa: BLE001 - 一张坏的预览不能终止连接
                    logger.exception("whack preview failed")
            run.stop.wait(max(0.005, 1.0 / fps - (time.perf_counter() - started)))

    def _recorder(self, run: _Run) -> None:
        """保留数据：每隔 1 / clip_fps 秒的一个时刻，把循环最后处理的那一帧以 JPEG 形式放入片段
        缓冲区；已经在其中的帧不会再次加入（屏幕静止不动，循环停滞）。
        用原始帧，而不是预览：它是用来标注的。在这里编码使它不占用循环。"""
        kept, due = -1, time.perf_counter()
        while not run.stop.is_set():
            config = self.config
            period, now = 1.0 / config.clip_fps, time.perf_counter()
            if now < due:
                run.stop.wait(due - now)
                continue
            tick = due
            due = tick + period * (math.floor((now - tick) / period) + 1)  # 期间错过的节拍就保持错过
            with self._lock:
                latest = self._latest if self._run is run else None
            if latest is None or latest.frame.seq == kept:
                continue
            kept = latest.frame.seq
            frame = latest.frame
            try:
                jpeg = encode_frame(frame.image, self._jpeg_quality)
            except Exception:  # noqa: BLE001 - 一帧无法保留不能终止连接
                logger.exception("keeping a frame for 保留数据 failed")
                continue
            self.clip.add(ClipFrame(t=tick, width=frame.width, height=frame.height, jpeg=jpeg),
                          keep_seconds=config.clip_seconds)

    # -- 洞与校准 -----------------------------------------------------------------

    def _gather(self, run: _Run, frame: Frame, found: list[Detection], now: float) -> None:
        calibration = self._calibration
        if calibration is None or calibration.status != "running":
            return
        calibration.frames += 1
        calibration.size = (frame.width, frame.height)
        calibration.anchors.extend(run.tracker.anchors(found))
        if now - calibration.t_start >= calibration.seconds:
            calibration.status = "computing"
            threading.Thread(target=self._finish_calibration, args=(calibration,), name="whack-calibrate",
                             daemon=True).start()

    def start_calibration(self, seconds: float) -> None:
        with self._lock:
            if self._run is None or self._state is not WhackState.CONNECTED:
                raise errors.whack_not_connected("请先连接设备")
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能标定洞位，请先停止")
            if self._run.flow is not None:
                raise errors.whack_busy("动作正在执行，请等它结束再标定")
            calibration = self._calibration
            if calibration is not None and calibration.status in ("running", "computing"):
                raise errors.whack_busy("已经在标定了")
            self._calibration = _Calibration(seconds=seconds, t_start=time.perf_counter(), started_at=_now())

    def _finish_calibration(self, calibration: _Calibration) -> None:
        with self._lock:
            anchors, size, radius = list(calibration.anchors), calibration.size, self.holes.radius
        try:
            if size is None:
                raise errors.whack_calibration_empty("标定期间没有收到画面")
            holes = cluster_holes(anchors, width=size[0], height=size[1], radius=radius)
            self.set_holes(holes)
        except errors.AppError as exc:
            with self._lock:
                calibration.status, calibration.error = "failed", exc.detail
            return
        except Exception:
            logger.exception("hole calibration failed")
            with self._lock:
                calibration.status, calibration.error = "failed", "标定出错，请查看后端日志"
            return
        with self._lock:
            calibration.status, calibration.holes = "done", len(holes.points)
        logger.info("calibrated %d holes from %d anchors", len(holes.points), len(anchors))

    def set_holes(self, holes: Holes) -> None:
        with self._lock:
            if self._session is not None:
                raise errors.whack_busy("点击进行中不能改洞位，请先停止")
            self.holes = holes
            if self._run is not None:
                self._run.tracker.set_holes(holes)
            try:
                self._files.save_holes(holes)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    def reset_holes(self) -> None:
        self.set_holes(DEFAULT_HOLES)

    def set_config(self, config: WhackConfig) -> None:
        with self._lock:
            before, self.config = self.config, config
            changes = _config_changes(before, config)
            if changes:
                logger.info("whack config changed%s: %s", " while tapping" if self._session is not None else "",
                            changes)
            run = self._run
            if run is not None:
                run.tracker.configure(config)
                if before.stake_auto and not config.stake_auto and self._session is not None:
                    # 点击期间关闭了 自动倍率：从现在起，一切都按
                    # 游戏显示的内容，因此先恢复低倍率
                    if run.stake_job is not None:
                        self._cancel_job(run.stake_job, "关掉了自动倍率")
                    self._restore_stake(run, before.stake_low)
                if config.stake_auto:
                    run.stake_home = run.home_recheck = None  # 自动倍率接手：龙头走了按它的规则调，不再调回龙头出来之前的
            try:
                self._files.save_config(config)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    # -- 数据管理：记录移出、移回和彻底删除 ---------------------------------------------------

    @contextmanager
    def _quiet(self, *, records: bool = True) -> Iterator[None]:
        """期间没有别的东西整理记录。带 `records` 时它们也保持不动：没有场次
        在进行，在这结束之前也不会开始新的，循环交出的内容会被写入。"""
        with self._lock:
            if self._tidying is not None:
                raise errors.whack_busy("正在整理记录，请等它做完")
            if records and self._session is not None:
                raise errors.whack_busy("点击进行中不能清理或恢复记录，请先停止")
            self._tidying = "records" if records else "trash"
        try:
            if records and not self.store.flush():
                raise errors.whack_busy("还有记录没写完，请稍后再试")
            yield
        finally:
            with self._lock:
                self._tidying = None

    def purge_records(self, picked: Selection) -> dict[str, Any]:
        """把记录从数据库移出到回收站：回收站的新条目。"""
        with self._quiet():
            entry = self.cleanup.purge(picked)
            whole = set(entry["whole_session_ids"])
            self.store.forget_sessions(whole)
            with self._lock:
                if self._ended is not None and self._ended.id in whole:
                    self._ended = None
                shown = [item["id"] for item in self._recent if item["id"] is not None]
                bonuses = [item["id"] for item in self._bonus_recent if item["id"] is not None]
            known = self.store.known(shown)
            known_bonuses = self.store.known_bonuses(bonuses)
            with self._lock:  # 页面不再列出它无法打开的结果
                self._recent = deque(item for item in self._recent if item["id"] is None or item["id"] in known)
                self._bonus_recent = deque(
                    (item for item in self._bonus_recent if item["id"] is None or item["id"] in known_bonuses),
                    maxlen=self._bonus_recent.maxlen)
        return entry

    def restore_records(self, name: str) -> dict[str, Any]:
        """把回收站的一个条目放回数据库：条目原来的样子。"""
        with self._quiet():
            entry, (session_id, mole_id, bonus_id) = self.cleanup.restore(name)
            self.store.raise_ids(session_id, mole_id, bonus_id)
            self.store.recall_sessions(entry["session_ids"])
        return entry

    def discard_records(self, name: str | None = None) -> int:
        """彻底丢弃回收站的一个条目（None：全部）；丢弃了多少个。场次进行中也可以：
        数据库中的记录不会被改动。"""
        with self._quiet(records=False):
            return self.cleanup.discard(name)

    def drop_keyframes(self, session_ids: Sequence[int]) -> dict[str, Any]:
        """彻底删除这些场次的关键帧，记录不动（见 Cleanup.drop_keyframes）：删了多少。场次进行中也可以，
        只是不能删正在进行的那一场的：它的关键帧还在一张张地存。"""
        wanted = sorted(set(session_ids))
        with self._quiet(records=False):
            with self._lock:
                running = self._session.id if self._session is not None else None
            if running is not None and running in wanted:
                raise errors.whack_busy(f"第 {running} 次还在进行，它的关键帧还在存，不能删：先停止，或者不选它")
            # 刚结束的那一场迟到的结果：由 drop_keyframes 先让写入线程不再为它们存关键帧，再等已经交出的写完
            return self.cleanup.drop_keyframes(wanted)

    def records_overview(self) -> dict[str, Any]:
        """给页面的记录和回收站，以及它们现在能否被更改。"""
        overview = self.cleanup.overview()
        with self._lock:
            running = self._session.id if self._session is not None else None
            tidying = self._tidying is not None
        for row in overview["sessions"]:
            row["running"] = row["id"] == running
        overview["busy"] = "tapping" if running is not None else "tidying" if tidying else None
        return overview

    # -- 页面读取的内容 ------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._run is not None

    @property
    def holds_model(self) -> bool:
        """连着设备，或者正在连：模型加载了（或正在加载），显卡在用。"""
        with self._lock:
            return self._run is not None or self._state is WhackState.CONNECTING

    def frame_size(self) -> tuple[int, int] | None:
        with self._lock:
            latest = self._latest
            return (latest.frame.width, latest.frame.height) if latest else None

    def class_names(self) -> dict[int, str]:
        """模型的类别：已连接模型的，否则是默认模型的（只读取一次）。"""
        with self._lock:
            if self._run is not None:
                return dict(self._run.names)
            cached = self._names_cache
        if cached is not None:
            return dict(cached)
        from app.clients.detector import read_class_names

        try:
            names = dict(enumerate(read_class_names(self._auto_label.model_path)))
        except errors.AppError:
            return {}
        with self._lock:
            self._names_cache = names
        return dict(names)

    def devices(self) -> dict[str, Any]:
        from app.clients.scrcpy_client import find_server_jar

        server, server_error = None, None
        try:
            jar = find_server_jar(self._settings.scrcpy_server)
            server = {"version": jar.version, "source": jar.source}
        except errors.AppError as exc:
            server_error = exc.detail
        adb = adb_client.find_adb(self._settings.adb)
        with self._lock:
            current = self._run.controller.info().get("serial") if self._run is not None else None
        if adb is None:
            return {"adb": False, "adb_error": adb_client.NOT_FOUND_MESSAGE, "devices": [], "connected_serial": current,
                    "scrcpy_server": server, "scrcpy_error": server_error}
        return {
            "adb": True, "adb_error": None, "connected_serial": current,
            "devices": [{"serial": d.serial, "state": d.state, "transport": d.transport, "model": d.model,
                         "product": d.product} for d in adb_client.list_devices(adb)],
            "scrcpy_server": server, "scrcpy_error": server_error,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            run, latest, now = self._run, self._latest, time.perf_counter()
            names = run.names if run is not None else {}
            slots = []
            for view in latest.view if latest is not None else []:
                slots.append({
                    "slot": view.slot, "holes": list(view.holes), "state": view.state.value,
                    "class_name": names.get(view.class_id) if view.class_id is not None else None,
                    "clicks": view.clicks,
                    "confidence": round(view.seen.confidence, 3) if view.seen is not None else None,
                    "last_outcome": view.last_outcome.value if view.last_outcome else None,
                    "last_effect_role": view.last_effect_role.value if view.last_effect_role else None,
                    "last_class_name": names.get(view.last_class_id) if view.last_class_id is not None else None,
                    "last_clicks": view.last_clicks,
                })
            holes = self.holes
            calibration = self._calibration
            config = self.config
            clip = self.clip.stats()
            return {
                "state": self._state.value, "error": self._error, "notice": self._notice,
                "device": {**run.controller.info(), "label": run.device_label} if run is not None else None,
                "model": ({"name": run.model_label, "device": run.detector.device, "classes": len(run.names)}
                          if run is not None else None),
                "loop": ({
                    "fps": round(run.fps, 1), "detect_ms": round(run.detect_ms, 1),
                    "frame_age_ms": round(run.frame_age_ms, 1), "frames": run.frames, "taps": run.taps,
                    "tap_errors": run.tap_errors, "pending": run.tracker.pending,
                    "orphan_effects": run.tracker.orphan_effects,
                } if run is not None else None),
                "frame": {"width": latest.frame.width, "height": latest.frame.height} if latest is not None else None,
                "holes_match": run.holes_match if run is not None and latest is not None else None,
                "session": self._session_json(self._session, now),
                "last_session": self._session_json(self._ended, now),
                "stop_profit": config.stop_profit,
                "stop_minutes": config.stop_minutes,
                "stop_gain_wan": config.stop_gain_wan,
                "stop_gain_pct": config.stop_gain_pct,
                "stop_loss_wan": config.stop_loss_wan,
                "stop_loss_pct": config.stop_loss_pct,
                "day_gain_wan": config.day_gain_wan,
                "day_loss_wan": config.day_loss_wan,
                "slots": slots,
                "reward_showing": latest.reward_showing if latest is not None else False,
                "reward_due": latest.reward_due if latest is not None else False,
                "layout": {
                    "points": [{"x": point.x, "y": point.y} for point in holes.points],
                    "regions": [{"slot": region.slot, "holes": list(region.holes)} for region in regions_of(holes)],
                },
                "recent": list(self._recent),
                "bonuses": list(self._bonus_recent),
                "calibration": ({
                    "status": calibration.status, "seconds": calibration.seconds,
                    "elapsed_s": round(min(now - calibration.t_start, calibration.seconds), 1),
                    "frames": calibration.frames, "samples": len(calibration.anchors),
                    "holes": calibration.holes, "error": calibration.error,
                } if calibration is not None else None),
                "clip": {
                    # 每一帧代表一个节拍：100 帧每帧 0.1 s 是 10 s，不是 9.9
                    "frames": clip.frames, "seconds": round(clip.span + 1 / config.clip_fps, 1) if clip.frames else 0.0,
                    "bytes": clip.bytes, "keep_seconds": config.clip_seconds, "fps": config.clip_fps,
                },
                "flow": self._flow_json(run, now),
                "flow_runs": list(self._flow_log),
                "triggers": self._triggers_json(run, now),
                "store_error": self.store.error,
                "lowconf": self._lowconf_json(config),
                "stake": self._stake_json(run, latest, now, config),
            }

    def _stake_json(self, run: _Run | None, latest: _Latest | None, now: float, config: WhackConfig) -> dict[str, Any]:
        """游戏显示的 倍率 和 自动倍率 想要的倍率（在锁下）。"""
        out: dict[str, Any] = {
            "ready": self._digits is not None and not (run is not None and run.hud_broken),
            "auto": config.stake_auto, "stakes": list(STAKES), "panel": bool(self.hud.panel),
            "layout_width": self.hud.frame_width, "layout_height": self.hud.frame_height,
            "fits": None, "current": None, "sure": False, "seen": False, "wanted": None,
            "why": OFF if not config.stake_auto else IDLE, "taps": None, "others": None, "seats": [],
            "balance": None, "changing": None, "error": None, "changes": 0, "log": list(self._stake_log),
        }
        if run is None or latest is None:
            return out
        t, state, job = latest.frame.t, run.hud, run.stake_job
        out.update({
            "fits": run.hud_fits, "wanted": run.stake_want, "why": run.stake_why, "taps": run.stake_may,
            "error": run.stake_error, "changes": run.stake_changes,
            "changing": ({
                "target": job.target, "origin": job.origin, "method": job.method,
                "status": "running" if job.t_start is not None else "waiting", "taps": job.taps,
                "elapsed_s": round(now - job.t_start, 1) if job.t_start is not None else 0.0,
                "cancelling": job.cancel.is_set(),
            } if job is not None else None),
        })
        if run.hud_fits:
            out.update({
                "current": state.stake, "sure": state.stake_at(t) is not None, "seen": state.seen,
                "others": state.others, "seats": state.seat_stakes(), "balance": state.balance_at(t),
            })
        return out

    def _lowconf_json(self, config: WhackConfig) -> dict[str, Any]:
        """保留了任何低置信度截图的最近一个场次，其 低置信度截图 的结果（在锁下）。"""
        kept = self.hard.status()
        picker = self.unsure
        return {**kept, "full": kept["session_id"] is not None and picker.session_id == kept["session_id"]
                and picker.full(config)}

    def _triggers_json(self, run: _Run | None, now: float) -> list[dict[str, Any]]:
        """每个触发条件现在的情况（在锁下）：最新一帧上它的条件满不满足（None：看不出来，或没有
        连接），它还要休息多少秒，以及（只执行一次的）是不是已经执行过、在等条件变化。"""
        states = run.trigger_states if run is not None else {}
        return [{"id": trigger.id, "holds": states.get(trigger.id),
                 "rest_s": round(self._watcher.resting(trigger.id, now), 1),
                 "spent": self._watcher.spent(trigger.id)} for trigger in self.triggers]

    @staticmethod
    def _flow_json(run: _Run | None, now: float) -> dict[str, Any] | None:
        job = run.flow if run is not None else None
        if job is None:
            return None
        flow = job.flow
        step = flow.steps[min(job.step, len(flow.steps) - 1)]
        return {
            "flow_id": flow.id, "name": flow.name, "trigger": job.trigger, "trigger_id": job.trigger_id,
            "status": "running" if job.t_start is not None else "waiting", "leaves_board": flow.leaves_board,
            "step": job.step, "steps": len(flow.steps), "step_kind": step.kind, "step_note": step.note or None,
            "elapsed_s": round(now - job.t_start, 1) if job.t_start is not None else 0.0,
            "cancelling": job.cancel.is_set(),
        }

    @staticmethod
    def _session_json(session: _Session | None, now: float) -> dict[str, Any] | None:
        if session is None:
            return None
        end = session.t_end if session.t_end is not None else now
        return {
            "id": session.id, "started_at": session.started_at, "ended_at": session.ended_at,
            "elapsed_s": round(end - session.t_start, 1), "taps": session.taps, "killed": session.killed,
            "stolen": session.stolen, "escaped": session.escaped, "uncertain": session.uncertain,
            "boss_taps": session.boss_taps, "boss_sent": session.charges.sent,
            "boss_unread": session.charges.unread, "boss_kills": session.boss_kills,
            "boss_paid": session.boss_paid, "boss_payout": round(session.boss_payout, 1),
            "balance_start": session.balance_start, "balance": session.balance,
            "day_start": session.day_start, "day_first": session.day_first, "day_midnight": session.day_midnight,
        }


def _duration(seconds: float) -> str:
    """「1 小时 5 分 10 秒」「12 分 30 秒」「45 秒」。"""
    whole = max(0, round(seconds))
    hours, minutes, rest = whole // 3600, whole % 3600 // 60, whole % 60
    if hours:
        return f"{hours} 小时 {minutes} 分 {rest} 秒"
    return f"{minutes} 分 {rest} 秒" if minutes else f"{rest} 秒"


def _money(coins: int) -> str:
    """金币，照游戏的写法：上亿写「1.0345亿」，上万写「767.76万」，再少写整数。"""
    sign, value = ("-" if coins < 0 else ""), abs(coins)
    if value >= 100_000_000:
        return f"{sign}{value / 100_000_000:.4f}".rstrip("0").rstrip(".") + "亿"
    if value >= 10_000:
        return f"{sign}{value / 10_000:.2f}".rstrip("0").rstrip(".") + "万"
    return f"{sign}{value:,}"


def _net(coins: int) -> str:
    """一天下来的盈亏：「净赚 1.2万」「净亏 300万」「不赚不亏」。"""
    if coins == 0:
        return "不赚不亏"
    return f"净{'赚' if coins > 0 else '亏'} {_money(abs(coins))}"


def _config_changes(before: WhackConfig, after: WhackConfig) -> str:
    """两份设置不一样的地方，写进日志：「名字 旧 → 新」；类别的作用、出场时长、等待时间这样的表只写改了的那几类：
    「名字 {类别 旧 → 新, …}」（没有的写 -）。一样为空。"""
    out = []
    for item in fields(WhackConfig):
        old, new = getattr(before, item.name), getattr(after, item.name)
        if old == new:
            continue
        if isinstance(new, dict):
            entries = [f"{name} {old.get(name, '-')} → {new.get(name, '-')}"
                       for name in sorted({*old, *new}) if old.get(name) != new.get(name)]
            out.append(f"{item.name} {{{', '.join(entries)}}}")
        else:
            out.append(f"{item.name} {old} → {new}")
    return ", ".join(out)


def build_engine(*, settings: WhackSettings, auto_label: AutoLabelSettings,
                 get_auto_label_status: Callable[[], str | None] | None = None,
                 get_train_export_busy: Callable[[], bool] | None = None,
                 get_video_detect_busy: Callable[[], bool] | None = None,
                 jpeg_quality: int = 95) -> WhackEngine:
    return WhackEngine(settings=settings, auto_label=auto_label, get_auto_label_status=get_auto_label_status,
                       get_train_export_busy=get_train_export_busy, get_video_detect_busy=get_video_detect_busy,
                       jpeg_quality=jpeg_quality)
