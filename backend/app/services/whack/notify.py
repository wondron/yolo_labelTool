"""把打地鼠的事发到手机上：现在只有飞书群的自定义机器人（app.clients.feishu）。

发什么由引擎定（大怪盈亏达标、自动停止、点击中出错），遥控收到指令后的回话由 app.services.whack.remote
交过来（「遥控的回话」开着时），这里管设置和发送。设置在数据目录的 notify.json 里，和可调参数
（config.json）分开存：恢复默认参数不会把地址清掉，改参数的日志里也不会出现地址和密钥。发送：消息进队列，
一个线程挨个发，循环的线程从不等网络，也不等磁盘（存设置时不占它要拿的那把锁）；发不出去只记日志和「最近一次」
的结果，不影响点击。那个线程从填了地址起就开着，连飞书要用的东西它先备好，不留到点击中第一条消息时才做。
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

# 每条通知和测试消息都带上飞书机器人的自定义关键词。
PREFIX = f"【{feishu.WEBHOOK_KEYWORD}】"
MAX_WEBHOOK = 300
MAX_SECRET = 200
MAX_BOSS_NET_THRESHOLD = 1_000_000
_QUEUED = 20  # 最多排这么多条没发的：再多的不要

# boss_net：大怪盈亏达标；stop：自动停止；error：点击中出错、设备断开；reply：遥控收到指令后回的话；
# test：页面上点的「发一条测试」
Kind = Literal["boss_net", "stop", "error", "reply", "test"]
# 写日志用的说法
_KIND_TEXT: dict[str, str] = {
    "boss_net": "大怪盈亏提醒", "stop": "自动停止总结", "error": "出错通知", "reply": "遥控的回话", "test": "测试消息",
}
# 这两种可能一下子来很多条：排的时候给本场总结、出错通知留一个位置
_SPARING: tuple[Kind, ...] = ("boss_net", "reply")
Send = Callable[[str, str, str], None]  # (Webhook 地址, 签名密钥, 消息)，发不出去抛 FeishuError
Done = Callable[[str | None], None]  # 一条消息发完以后：发出去了为 None，没发出去是原因


@dataclass(frozen=True, slots=True)
class NotifyConfig:
    feishu_webhook: str = ""  # 飞书群自定义机器人的 Webhook 地址；空的：不发
    feishu_secret: str = ""  # 机器人的安全设置开了「签名校验」时的密钥；没开就空着
    on_stop: bool = True  # 自动停止后发本场总结
    on_error: bool = True  # 点击中出了错、设备断开了发一条
    boss_net_threshold: int = 0  # 本次大怪盈亏每多赚或多亏这么多就提醒一次，0 关闭
    on_reply: bool = True  # 遥控收到指令后，回话发到这个群里（这时不在飞书的对话里回）

    def wants(self, kind: Kind) -> bool:
        if not self.feishu_webhook:
            return False
        if kind == "boss_net":
            return self.boss_net_threshold > 0
        return {"stop": self.on_stop, "error": self.on_error, "reply": self.on_reply}.get(kind, True)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def notify_problem(config: NotifyConfig) -> str | None:
    """这份设置为什么不能保存；可以时为 None。地址空着是「不发」，可以。"""
    if len(config.feishu_webhook) > MAX_WEBHOOK:
        return "飞书机器人的 Webhook 地址太长了"
    if config.feishu_webhook:
        problem = feishu.webhook_problem(config.feishu_webhook)
        if problem is not None:
            return problem
    if len(config.feishu_secret) > MAX_SECRET or any(char.isspace() for char in config.feishu_secret):
        return "签名密钥是一串字母和数字，中间没有空格"
    if type(config.boss_net_threshold) is not int or not 0 <= config.boss_net_threshold <= MAX_BOSS_NET_THRESHOLD:
        return f"大怪盈亏提醒阈值要填 0 到 {MAX_BOSS_NET_THRESHOLD:,} 之间的整数"
    return None


def notify_from_json(data: Any, base: NotifyConfig | None = None) -> NotifyConfig:
    """从解析后的 JSON 对象得到的设置；缺的、类型不对的保留 base 的，合起来存不了的整份不要。"""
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


class Notifier:
    def __init__(self, files: ConfigFiles) -> None:
        self._files = files
        # 护着内存里的设置、最近一次的结果和发消息的线程。循环的线程每一帧都要拿它（读设置、排消息），所以持有时
        # 不读写文件、不发请求
        self._lock = threading.Lock()
        self._saving = threading.Lock()  # 存设置一次只做一个
        self._config = notify_from_json(files.load_notify())
        self._last: Sent | None = None
        self._queue: queue.Queue[tuple[Kind, str, str, str, Done | None] | None] = queue.Queue(maxsize=_QUEUED)
        self._thread: threading.Thread | None = None
        # 可替换（测试）：怎么把一条消息发出去；发消息的线程一开起来先备好什么
        self.send: Send = feishu.send_text
        self.warm_up: Callable[[], object] = feishu.tls_context
        if self._config.feishu_webhook:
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

    def set_config(self, config: NotifyConfig) -> None:
        """换成这份设置并存下；存不了时抛 OSError，设置不变。之后排进来的消息按新的发。"""
        with self._saving:
            # 写文件时不占 _lock：循环的线程每一帧都要读设置，不能让它等磁盘
            self._files.save_notify(config.to_json())
            with self._lock:
                before, self._config = self._config, config
                if config.feishu_webhook:
                    self._start()  # 现在就开：等点击中来了第一条消息再开，循环的线程要等它起来
        # 地址和密钥不进日志
        logger.info("通知设置已更改：飞书地址%s%s，自动停止时%s，出错时%s，遥控的回话%s",
                    "已填" if config.feishu_webhook else "没填", "（带签名）" if config.feishu_secret else "",
                    "通知" if config.on_stop else "不通知", "通知" if config.on_error else "不通知",
                    "发到群里" if config.on_reply else "不发到群里")
        if before.feishu_webhook and not config.feishu_webhook:
            logger.info("通知：飞书地址清空了，之后不再发")

    def post(self, kind: Kind, text: str, done: Done | None = None) -> bool:
        """排一条消息去发，马上返回（从不等网络，也不等磁盘）：设置里要这一种、也排得上为 True。text 不用带消息前缀。
        done：发完以后在发消息的线程里告诉它结果（发出去了为 None，没发出去是原因）；没排上、返回 False 时不调它。
        循环的线程是在引擎的锁里调它的。"""
        with self._lock:
            config = self._config
            if not config.wants(kind):
                return False
            # 盈亏提醒、遥控的回话可能密集到达，留一个位置给本场总结或异常通知。
            queued = not (kind in _SPARING and self._queue.qsize() >= _QUEUED - 1)
            if queued:
                try:
                    self._queue.put_nowait((kind, config.feishu_webhook, config.feishu_secret, PREFIX + text, done))
                except queue.Full:
                    queued = False
            if queued:
                self._start()  # 平时早就开着（__init__、set_config）：只有它被 close 停掉以后，这里才真的开
        if not queued:
            logger.warning("通知：排着的消息太多，这一条不发了：%s",
                           text.splitlines()[0] if text else "")
        return queued

    def test(self, webhook: str, secret: str) -> None:
        """现在就往这个地址发一条测试消息，等它发完；发不出去抛 FeishuError。用给的地址和密钥，不看也不改
        存着的设置：页面上填好了可以先试再保存。"""
        text = f"{PREFIX}测试消息\n飞书群已连通。保存后，机器人会按通知设置向这个群发送消息。"
        self._send("test", webhook, secret, text)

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
            kind, webhook, secret, text, done = item
            error: str | None = None
            try:
                self._send(kind, webhook, secret, text)
            except FeishuError as exc:
                error = exc.detail  # 记过了（_send）：发不出去不影响别的
            except Exception:
                logger.exception("通知：发消息时出错")
                error = "发消息时出错，详情在后端日志里"
            if done is not None:
                try:
                    done(error)
                except Exception:
                    logger.exception("通知：发完以后告诉交来这条消息的一方时出错")

    def _send(self, kind: Kind, webhook: str, secret: str, text: str) -> None:
        try:
            self.send(webhook, secret, text)
        except FeishuError as exc:
            logger.warning("通知：%s没发出去：%s", _KIND_TEXT.get(kind, kind), exc.detail)
            with self._lock:
                self._last = Sent(_now(), kind, False, exc.detail)
            raise
        logger.info("通知：%s已发出", _KIND_TEXT.get(kind, kind))
        with self._lock:
            self._last = Sent(_now(), kind, True)
