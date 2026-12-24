"""把来财的事发到手机上：由飞书应用的机器人发到和它对话的那个会话里。

机器人就是收指令的那一个（app.services.whack.remote）——一个机器人，既听你说，也跟你说。发到哪个会话、哪几种要发，
都是在飞书里对它说出来的：名单上的人第一次给它发指令，那个会话就成了通知的会话；之后在哪个会话里说「通知 开」
就改发到哪个，「通知 关」「盈亏提醒 300」「停止通知 关」「出错通知 关」随时改。认这几句话的是 remote，这里只管
设置和发送；页面上只看不改。

发什么由引擎定（大怪盈亏达标、自动停止、点击中出错）。设置在数据目录的 notify.json 里，和可调参数（config.json）
分开存：恢复默认参数不会把它清掉。发送：消息进队列，一个线程挨个发，循环的线程从不等网络，也不等磁盘（存设置时
不占它要拿的那把锁）；发不出去只记日志和「最近一次」的结果，不影响点击。那个线程从定了发到哪个会话起就开着，
连飞书要用的东西它先备好，不留到点击中第一条消息时才做。
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime
from typing import Any, Literal

from app.clients import feishu
from app.clients.feishu import FeishuError
from app.services.whack.config import ConfigFiles

logger = logging.getLogger("whack.notify")

# 每条通知都以它开头：和机器人回的话分得开（回话是问了才有的，通知是它自己发的）
PREFIX = "【来财】"
MAX_CHAT_ID = 100
MAX_CHAT_BY = 100
MAX_BOSS_NET_THRESHOLD = 1_000_000
_QUEUED = 20  # 最多排这么多条没发的：再多的不要
NO_CHAT = "还没定通知发到哪个会话：在飞书里给机器人发一句「通知 开」"

# boss_net：大怪盈亏达标；stop：自动停止；error：点击中出错、设备断开；test：测试消息（飞书里的「测试通知」、页面上的按钮）
Kind = Literal["boss_net", "stop", "error", "test"]
# 写日志用的说法
_KIND_TEXT: dict[str, str] = {
    "boss_net": "大怪盈亏提醒", "stop": "自动停止总结", "error": "出错通知", "test": "测试消息",
}
Send = Callable[[str, str], None]  # (发到哪个会话：chat_id, 消息)，发不出去抛 FeishuError


@dataclass(frozen=True, slots=True)
class NotifyConfig:
    enabled: bool = True  # 通知开着；关了什么都不发（飞书里的「通知 开」「通知 关」）
    chat_id: str = ""  # 发到哪个会话（飞书的 chat_id）；空的：还没定，等名单上的人第一次给机器人发指令
    chat_group: bool = False  # 那个会话是群；False：和机器人的单聊
    chat_by: str = ""  # 是谁定在那里的（名字，没问到名字时是 open_id），只是给人看的
    on_stop: bool = True  # 自动停止后发本场总结
    on_error: bool = True  # 点击中出了错、设备断开了发一条
    boss_net_threshold: int = 0  # 本次大怪盈亏每多赚或多亏这么多就提醒一次，0 关闭

    @property
    def active(self) -> bool:
        """开着，也定了发到哪个会话：有事就发。"""
        return self.enabled and bool(self.chat_id)

    def wants(self, kind: Kind) -> bool:
        if not self.active:
            return False
        if kind == "boss_net":
            return self.boss_net_threshold > 0
        return {"stop": self.on_stop, "error": self.on_error}.get(kind, True)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def notify_problem(config: NotifyConfig) -> str | None:
    """这份设置为什么不能保存；可以时为 None。会话空着是「还没定」，可以。"""
    if len(config.chat_id) > MAX_CHAT_ID or any(char.isspace() for char in config.chat_id):
        return "通知的会话 ID 不对"
    if len(config.chat_by) > MAX_CHAT_BY:
        return "定下通知会话的人的名字太长了"
    if type(config.boss_net_threshold) is not int or not 0 <= config.boss_net_threshold <= MAX_BOSS_NET_THRESHOLD:
        return f"大怪盈亏提醒阈值要填 0 到 {MAX_BOSS_NET_THRESHOLD:,} 之间的整数"
    return None


def notify_from_json(data: Any, base: NotifyConfig | None = None) -> NotifyConfig:
    """从解析后的 JSON 对象得到的设置；缺的、类型不对的保留 base 的，合起来存不了的整份不要。不认识的项不看：
    第一版的文件里有往飞书群自定义机器人发用的 feishu_webhook、feishu_secret，现在用不着了。"""
    base = base or NotifyConfig()
    if not isinstance(data, dict):
        return base
    changes: dict[str, Any] = {}
    for item in fields(NotifyConfig):
        if item.name not in data:
            continue
        value = data[item.name]
        if type(value) is type(getattr(base, item.name)):
            changes[item.name] = value.strip() if isinstance(value, str) else value
        else:
            logger.warning("忽略通知设置里的 %s：类型不对，要的是 %s", item.name,
                           type(getattr(base, item.name)).__name__)
    config = replace(base, **changes)
    problem = notify_problem(config)
    if problem is not None:
        logger.warning("忽略存着的通知设置：%s", problem)
        return base
    return config


@dataclass(slots=True)
class BossNetAlerts:
    """每场从零开始。按带符号的阈值记录走到过的最远一档，回落再越线或改回原阈值都不会重发。"""

    _reached: dict[int, int] = field(default_factory=dict)

    def update(self, net: float, threshold: int) -> str | None:
        if threshold <= 0 or abs(net) < threshold:
            return None
        step = threshold if net > 0 else -threshold
        level = int(abs(net)) // threshold
        previous = self._reached.get(step, 0)
        if level <= previous:
            return None
        self._reached[step] = level
        # 一笔奖励可能连过很多档，合成一条，避免消息挤满发送队列。
        head = f"大怪盈亏提醒：当前 {net:+,.0f}，"
        if level == previous + 1:
            return head + f"已达提醒线 {level * step:+,}"
        return (head + f"跨过 {level - previous:,} 条提醒线"
                f"（{(previous + 1) * step:+,} 至 {level * step:+,}，每 {threshold:,} 次一档）")


@dataclass(frozen=True, slots=True)
class Sent:
    """最近一次发送的结果。"""

    at: str  # 本地时间，ISO 8601
    kind: Kind
    ok: bool
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _no_robot(chat_id: str, text: str) -> None:
    raise FeishuError("没有接上飞书机器人")


class Notifier:
    def __init__(self, files: ConfigFiles) -> None:
        self._files = files
        # 护着内存里的设置、最近一次的结果和发消息的线程。循环的线程每一帧都要拿它（读设置、排消息），所以持有时
        # 不读写文件、不发请求
        self._lock = threading.Lock()
        self._saving = threading.Lock()  # 改设置一次只做一个：读出来、改、存下是连着的
        self._config = notify_from_json(files.load_notify())
        self._last: Sent | None = None
        self._queue: queue.Queue[tuple[Kind, str, str] | None] = queue.Queue(maxsize=_QUEUED)
        self._thread: threading.Thread | None = None
        # 可替换（引擎把前两个接到收指令的那个机器人上，测试里换成假的）：怎么往一个会话发一句；现在发不发得出去
        # （机器人开没开着，循环的线程每排一条消息都要问，不能等网络和磁盘）；发消息的线程一开起来先备好什么
        self.send: Send = _no_robot
        self.ready: Callable[[], bool] = lambda: True
        self.warm_up: Callable[[], object] = feishu.tls_context
        if self._config.active:
            with self._lock:
                self._start()

    @property
    def config(self) -> NotifyConfig:
        with self._lock:
            return self._config

    @property
    def last(self) -> Sent | None:
        with self._lock:
            return self._last

    def update(self, **changes: Any) -> NotifyConfig:
        """改几项并存下，返回改完的设置；合起来不对的抛 ValueError，存不了抛 OSError，这两种设置都不变。之后排进来
        的消息按新的发。"""
        with self._saving:
            return self._change(replace(self.config, **changes))

    def adopt(self, chat_id: str, *, group: bool, by: str) -> bool:
        """通知开着、还没定发到哪个会话时，就定在这个会话（名单上的人第一次给机器人发指令时调）：定下了为 True。
        已经定了的、关着的不动；存不了抛 OSError。"""
        with self._saving:
            config = self.config
            if not config.enabled or config.chat_id or not chat_id:
                return False
            self._change(replace(config, chat_id=chat_id, chat_group=group, chat_by=by[:MAX_CHAT_BY]))
            return True

    def forget_chat(self) -> bool:
        """不再往原来定的会话发（换了一个飞书应用时调：那个会话是原来那个机器人的），等下一条指令重新定：清掉了为
        True，本来就没定为 False；存不了抛 OSError。"""
        with self._saving:
            config = self.config
            if not config.chat_id:
                return False
            self._change(replace(config, chat_id="", chat_group=False, chat_by=""))
            return True

    def _change(self, config: NotifyConfig) -> NotifyConfig:
        """持 _saving：换成这份设置并存下。"""
        problem = notify_problem(config)
        if problem is not None:
            raise ValueError(problem)
        # 写文件时不占 _lock：循环的线程每一帧都要读设置，不能让它等磁盘
        self._files.save_notify(config.to_json())
        with self._lock:
            self._config = config
            if config.active:
                self._start()  # 现在就开：等点击中来了第一条消息再开，循环的线程要等它起来
        logger.info("通知设置已更改：%s，%s，自动停止时%s，出错时%s，大怪盈亏%s",
                    "开着" if config.enabled else "关着",
                    ("发到一个群" if config.chat_group else "发到单聊") if config.chat_id else "还没定发到哪个会话",
                    "通知" if config.on_stop else "不通知", "通知" if config.on_error else "不通知",
                    f"每 {config.boss_net_threshold:,} 提醒一次" if config.boss_net_threshold else "不提醒")
        return config

    def post(self, kind: Kind, text: str) -> bool:
        """排一条消息去发，马上返回（从不等网络，也不等磁盘）：设置里要这一种、机器人开着、也排得上为 True。text
        不用带消息前缀。循环的线程是在引擎的锁里调它的。"""
        with self._lock:
            config = self._config
        if not config.wants(kind) or not self.ready():
            return False
        with self._lock:
            # 盈亏提醒可能密集到达，留一个位置给本场总结或异常通知。
            queued = not (kind == "boss_net" and self._queue.qsize() >= _QUEUED - 1)
            if queued:
                try:
                    self._queue.put_nowait((kind, config.chat_id, PREFIX + text))
                except queue.Full:
                    queued = False
            if queued:
                self._start()  # 平时早就开着（__init__、_change）：只有它被 close 停掉以后，这里才真的开
        if not queued:
            logger.warning("通知：排着的消息太多，这一条不发了：%s",
                           text.splitlines()[0] if text else "")
        return queued

    def test(self) -> None:
        """现在就往通知的会话发一条测试消息，等它发完；发不出去抛 FeishuError（还没定发到哪个会话也是）。通知关着、
        机器人没开着时该不该发，由调的人先看。"""
        chat_id = self.config.chat_id
        if not chat_id:
            raise FeishuError(NO_CHAT)
        self._send("test", chat_id, f"{PREFIX}测试消息\n这个会话收得到来财的通知。")

    def close(self, timeout: float = 5.0) -> None:
        """后端关闭时：已经排上的消息发完再走，最多等这么久。"""
        with self._lock:
            thread = self._thread
        if thread is None or not thread.is_alive():
            return
        try:
            self._queue.put(None, timeout=timeout)
        except queue.Full:
            return
        thread.join(timeout)

    def _start(self) -> None:
        """持 _lock：发消息的线程没在跑就开起来。"""
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, name="whack-notify", daemon=True)
            self._thread.start()

    def _work(self) -> None:
        try:
            # 第一条消息来之前先把连飞书要用的备好（TLS 上下文：建它的那一下别的线程都得等，见 feishu.tls_context），
            # 点击中发消息时就不用再建
            self.warm_up()
        except Exception:
            logger.exception("通知：发消息前的准备失败")
        while True:
            item = self._queue.get()
            if item is None:
                return
            kind, chat_id, text = item
            try:
                self._send(kind, chat_id, text)
            except FeishuError:
                pass  # 记过了（_send）：发不出去不影响别的
            except Exception:
                logger.exception("通知：发消息时出错")

    def _send(self, kind: Kind, chat_id: str, text: str) -> None:
        try:
            self.send(chat_id, text)
        except FeishuError as exc:
            logger.warning("通知：%s没发出去：%s", _KIND_TEXT.get(kind, kind), exc.detail)
            with self._lock:
                self._last = Sent(_now(), kind, False, exc.detail)
            raise
        logger.info("通知：%s已发出", _KIND_TEXT.get(kind, kind))
        with self._lock:
            self._last = Sent(_now(), kind, True)
