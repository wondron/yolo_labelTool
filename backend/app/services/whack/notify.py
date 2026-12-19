"""把打地鼠的事发到手机上：现在只有钉钉群的自定义机器人（app.clients.dingtalk）。

发什么由引擎定（自动停止了、点击中出了错），这里管设置和发送。设置在数据目录的 notify.json 里，和可调参数
（config.json）分开存：恢复默认参数不会把地址清掉，改参数的日志里也不会出现地址和密钥。发送：消息进队列，
一个线程挨个发，循环的线程从不等网络；发不出去只记日志和「最近一次」的结果，不影响点击。
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from typing import Any, Literal

from app.clients import dingtalk
from app.clients.dingtalk import DingTalkError
from app.services.whack.config import ConfigFiles

logger = logging.getLogger("whack.notify")

# 每条消息都以它开头：机器人的安全设置选「自定义关键词」时，关键词填「打地鼠」就行
PREFIX = "【打地鼠】"
MAX_WEBHOOK = 300
MAX_SECRET = 200
_QUEUED = 20  # 最多排这么多条没发的：再多的不要（钉钉每分钟也只收 20 条）

# stop：自动停止了；error：点击中出了错、设备断开了；test：页面上点的「发一条测试」
Kind = Literal["stop", "error", "test"]
Send = Callable[[str, str, str], None]  # (Webhook 地址, 加签密钥, 消息)，发不出去抛 DingTalkError


@dataclass(frozen=True, slots=True)
class NotifyConfig:
    dingtalk_webhook: str = ""  # 钉钉群自定义机器人的 Webhook 地址；空的：不发
    dingtalk_secret: str = ""  # 机器人的安全设置选了「加签」时的密钥（SEC 开头）；没选就空着
    on_stop: bool = True  # 自动停止了发一条
    on_error: bool = True  # 点击中出了错、设备断开了发一条

    def wants(self, kind: Kind) -> bool:
        if not self.dingtalk_webhook:
            return False
        return {"stop": self.on_stop, "error": self.on_error}.get(kind, True)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def notify_problem(config: NotifyConfig) -> str | None:
    """这份设置为什么不能保存；可以时为 None。地址空着是「不发」，可以。"""
    if len(config.dingtalk_webhook) > MAX_WEBHOOK:
        return "钉钉机器人的 Webhook 地址太长了"
    if config.dingtalk_webhook:
        problem = dingtalk.webhook_problem(config.dingtalk_webhook)
        if problem is not None:
            return problem
    if len(config.dingtalk_secret) > MAX_SECRET or any(char.isspace() for char in config.dingtalk_secret):
        return "加签密钥是 SEC 开头的一串字母和数字，中间没有空格"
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
        if isinstance(value, type(getattr(base, item.name))):
            changes[item.name] = value.strip() if isinstance(value, str) else value
        else:
            logger.warning("ignoring %s in the whack notify settings: not a %s", item.name,
                           type(getattr(base, item.name)).__name__)
    config = replace(base, **changes)
    problem = notify_problem(config)
    if problem is not None:
        logger.warning("ignoring the whack notify settings: %s", problem)
        return base
    return config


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
        self._lock = threading.Lock()
        self._config = notify_from_json(files.load_notify())
        self._last: Sent | None = None
        self._queue: queue.Queue[tuple[Kind, str, str, str] | None] = queue.Queue(maxsize=_QUEUED)
        self._thread: threading.Thread | None = None
        # 可替换（测试）：怎么把一条消息发出去
        self.send: Send = dingtalk.send_text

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
        with self._lock:
            before = self._config
            self._files.save_notify(config.to_json())
            self._config = config
        # 地址和密钥不进日志
        logger.info("whack notify settings changed: dingtalk %s%s, on_stop %s, on_error %s",
                    "set" if config.dingtalk_webhook else "not set",
                    " (signed)" if config.dingtalk_secret else "", config.on_stop, config.on_error)
        if before.dingtalk_webhook and not config.dingtalk_webhook:
            logger.info("whack notify: no webhook any more, nothing will be sent")

    def post(self, kind: Kind, text: str) -> bool:
        """排一条消息去发，马上返回（从不等网络）：设置里要这一种、也排得上为 True。text 不用带开头的「【打地鼠】」。"""
        with self._lock:
            config = self._config
            if not config.wants(kind):
                return False
            try:
                self._queue.put_nowait((kind, config.dingtalk_webhook, config.dingtalk_secret, PREFIX + text))
            except queue.Full:
                logger.warning("whack notify: too many messages are waiting, this one is dropped: %s",
                               text.splitlines()[0] if text else "")
                return False
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="whack-notify", daemon=True)
                self._thread.start()
        return True

    def test(self, webhook: str, secret: str) -> None:
        """现在就往这个地址发一条测试消息，等它发完；发不出去抛 DingTalkError。用给的地址和密钥，不看也不改
        存着的设置：页面上填好了可以先试再保存。"""
        text = (f"{PREFIX}测试消息\n收到这一条，说明通知已经配好了。之后自动停止点击、点击中出错或设备断开时，"
                "会往这个群里发一条。")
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

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            kind, webhook, secret, text = item
            try:
                self._send(kind, webhook, secret, text)
            except DingTalkError:
                pass  # 记过了（_send）：发不出去不影响别的
            except Exception:
                logger.exception("whack notify: sending failed")

    def _send(self, kind: Kind, webhook: str, secret: str, text: str) -> None:
        try:
            self.send(webhook, secret, text)
        except DingTalkError as exc:
            logger.warning("whack notify: the %s message was not sent: %s", kind, exc.detail)
            with self._lock:
                self._last = Sent(_now(), kind, False, exc.detail)
            raise
        logger.info("whack notify: sent the %s message", kind)
        with self._lock:
            self._last = Sent(_now(), kind, True)
