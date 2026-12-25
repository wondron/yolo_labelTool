"""用飞书给打地鼠发指令（遥控）：在飞书里给机器人发一句话，这边照着做，再回一句结果。

机器人是飞书「企业自建应用」的机器人，用长连接收消息（app.clients.feishu_ws）：连接是这台电脑连出去的，
不用公网地址。它和发通知用的群机器人（app.services.whack.notify）是两回事：那个只能发，这个能收。回话：通知那边填了
群机器人的地址、「遥控的回话」也开着（默认开）时交给群机器人发到群里，第一行写着回的是哪一句；不然走开放接口
（app.clients.feishu.App）回在那条消息下面。会改变状态的指令，回话最后接上现在的情况（和「状态」回的一样）。

谁的话才算数：设置里「允许的人」名单上的，按飞书给的 open_id 认人。名单外的人发来的一概不做，只记下
最近一个，页面上可以点「允许」把他加进名单。默认关着。隔了两分钟以上才送到的指令不做（后端没开时发的「开始」，
不该在它开起来以后突然执行）。

飞书的消息里没有发的人的名字：名字是另外问飞书的，应用有「获取用户基本信息」的权限才问得到，问不到就只有 ID。

设置在数据目录的 remote.json 里，和可调参数分开；App Secret 是凭据，不进日志。

收消息的线程只管把消息排进队列，另一个线程挨个做：连接设备要好几秒，不能让它挡住对飞书的回执。
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.clients import feishu
from app.clients.feishu import FeishuError
from app.clients.feishu_ws import BotMessage, WsClient
from app.core import errors
from app.services.whack.config import ConfigFiles, config_problem
from app.services.whack.hud import STAKES

logger = logging.getLogger("whack.remote")

MAX_APP = 200  # App ID、App Secret 最长
MAX_USERS = 20
MAX_USER_ID = 100
MAX_USER_NAME = 100
STALE_S = 120.0  # 发出去这么久才送到的指令不做
_QUEUED = 20  # 最多排这么多条没做的
_TICK_S = 0.5  # 等一个动作、一次调倍率做完时，隔这么久看一眼
_FLOW_WAIT_S = 180.0  # 动作最多等这么久，再久就不回结果了
_STAKE_WAIT_S = 60.0
_HEARD_TEXT = 100  # 「最近一条指令」里的原话最多留这么长
_NAME_RETRY_S = 600.0  # 一个人的名字没问到：隔这么久再问
_NAMES = 200  # 最多记这么多人的名字

_RECENT = 20  # 留最近这么多条指令给页面看

_STAKES_TEXT = "、".join(f"{stake:,}" for stake in STAKES)

# 会改变状态的指令：回话最后接上现在的情况（「状态」回的那几行），做没做成都看得出来。执行动作、调游戏里的倍率
# 要等结果：开始做了的，现在的情况接在做完的那一句后面
_CHANGES = frozenset({"connect", "disconnect", "start", "stop", "estop", "cancel", "flow", "stake", "config_stake",
                      "stake_auto"})
_STATUS_HEAD = "现在的情况："


@dataclass(frozen=True, slots=True)
class Spec:
    """能发的一种指令。页面上的指令表和机器人回的「帮助」都从 COMMANDS 来。

    加一种新指令：在 COMMANDS 里加一行，在 parse 里把那句话认出来，在 explain 里说它会做什么，在 Remote._do 里做它。"""

    group: str  # 归在哪一类
    usage: str  # 怎么写（一个例子）
    what: str  # 做什么

    def to_json(self) -> dict[str, Any]:
        return {"group": self.group, "usage": self.usage, "what": self.what}


COMMANDS: tuple[Spec, ...] = (
    Spec("查看", "状态", "现在在做什么、点了多久多少下、余额、倍率"),
    Spec("查看", "帮助", "列出能发的指令"),
    Spec("点击", "开始", "开始点击"),
    Spec("点击", "停止", "停止点击"),
    Spec("点击", "急停", "马上停下并断开设备"),
    Spec("设备", "连接", "连接设备"),
    Spec("设备", "断开", "断开设备"),
    Spec("动作", "动作", "列出有哪些动作"),
    Spec("动作", "动作 换房间", "执行名叫「换房间」的动作；直接发动作的名字也行"),
    Spec("动作", "停止动作", "停下正在执行的动作"),
    Spec("倍率", "倍率 5万", "把游戏里的倍率调到 50,000（没在点击时）"),
    Spec("倍率", "小怪倍率 1000", "改自动倍率平时用的那一档"),
    Spec("倍率", "大怪倍率 20万", "改自动倍率打大怪用的那一档"),
    Spec("倍率", "龙头倍率 100", "改龙头在场时用的那一档"),
    Spec("倍率", "自动倍率 开", "打开自动倍率；「自动倍率 关」关掉"),
)

HELP = "能发的指令：\n" + "\n".join(f"{spec.usage} —— {spec.what}" for spec in COMMANDS)


@dataclass(frozen=True, slots=True)
class RemoteUser:
    id: str  # 飞书给的 open_id（这个人在这个应用下的 ID）
    name: str = ""  # 当时问到的名字，只是给人看的；没问到是空的

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name}


@dataclass(frozen=True, slots=True)
class RemoteConfig:
    enabled: bool = False
    app_id: str = ""  # 飞书应用的 App ID（cli_ 开头）
    app_secret: str = ""  # 飞书应用的 App Secret
    users: tuple[RemoteUser, ...] = ()  # 允许发指令的人

    @property
    def ready(self) -> bool:
        """开着，凭据也填了：该连着飞书。"""
        return self.enabled and bool(self.app_id) and bool(self.app_secret)

    def allows(self, sender_id: str) -> bool:
        return any(user.id == sender_id for user in self.users)

    def to_json(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "app_id": self.app_id, "app_secret": self.app_secret,
                "users": [user.to_json() for user in self.users]}


def _spaced(text: str) -> bool:
    return any(char.isspace() for char in text)


def remote_problem(config: RemoteConfig) -> str | None:
    """这份设置为什么不能保存；可以时为 None。"""
    if len(config.app_id) > MAX_APP or _spaced(config.app_id):
        return "App ID 是一串字母和数字，中间没有空格"
    if len(config.app_secret) > MAX_APP or _spaced(config.app_secret):
        return "App Secret 是一串字母和数字，中间没有空格"
    if config.enabled and not (config.app_id and config.app_secret):
        return "要打开遥控，先填飞书应用的 App ID 和 App Secret"
    if len(config.users) > MAX_USERS:
        return f"允许的人最多 {MAX_USERS} 个"
    seen: set[str] = set()
    for user in config.users:
        if not user.id or len(user.id) > MAX_USER_ID or _spaced(user.id):
            return "允许的人里有一个的 ID 是空的或不对"
        if len(user.name) > MAX_USER_NAME:
            return "允许的人里有一个的名字太长了"
        if user.id in seen:
            return "允许的人里有重复的"
        seen.add(user.id)
    return None


def remote_from_json(data: Any) -> RemoteConfig:
    """从解析后的 JSON 对象得到的设置；缺的、类型不对的用默认的，合起来存不了的整份不要（遥控就是关着）。"""
    if not isinstance(data, dict):
        return RemoteConfig()
    users: list[RemoteUser] = []
    listed = data.get("users")
    for entry in listed if isinstance(listed, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            name = entry.get("name")
            users.append(RemoteUser(entry["id"].strip(), name.strip() if isinstance(name, str) else ""))
    app_id, app_secret = data.get("app_id"), data.get("app_secret")
    config = RemoteConfig(
        enabled=data.get("enabled") is True,
        app_id=app_id.strip() if isinstance(app_id, str) else "",
        app_secret=app_secret.strip() if isinstance(app_secret, str) else "",
        users=tuple(users),
    )
    problem = remote_problem(config)
    if problem is not None:
        logger.warning("忽略存着的遥控设置：%s", problem)
        return RemoteConfig()
    return config


# -- 指令 --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Command:
    """一句话被认成的指令。kind：help、status、connect、disconnect、start、stop、estop、flows、flow（arg 是动作的
    名字）、cancel、stake（arg 是倍率）、config_stake（arg 是（参数名, 倍率））、stake_auto（arg 是开还是关）、
    bad_amount（倍率没看懂）、unknown。"""

    kind: str
    arg: Any = None


# 写日志用的说法
_KIND_TEXT = {
    "help": "帮助", "status": "状态", "connect": "连接", "disconnect": "断开", "start": "开始", "stop": "停止",
    "estop": "急停", "flows": "列出动作", "flow": "执行动作", "cancel": "停止动作", "stake": "调倍率",
    "config_stake": "改自动倍率的一档", "stake_auto": "开关自动倍率", "bad_amount": "倍率没看懂", "unknown": "没看懂",
}
_WORDS = {
    "帮助": "help", "help": "help", "?": "help", "？": "help", "指令": "help", "菜单": "help",
    "状态": "status", "进度": "status",
    "连接": "connect", "连接设备": "connect",
    "断开": "disconnect", "断开设备": "disconnect",
    "开始": "start", "开始点击": "start", "点击": "start",
    "停止": "stop", "停止点击": "stop", "停": "stop",
    "急停": "estop",
    "停止动作": "cancel", "取消动作": "cancel",
    "动作": "flows", "动作列表": "flows",
}
# 自动倍率用的那几档：说法 → 参数名
STAKE_FIELDS = {"小怪倍率": "stake_low", "平时倍率": "stake_low", "大怪倍率": "stake_boss", "龙头倍率": "stake_dragon"}
_ON = ("开", "打开", "开启", "on")
_OFF = ("关", "关闭", "关掉", "off")
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(万|w|千|k)?", re.IGNORECASE)
_UNITS = {"万": 10_000, "w": 10_000, "千": 1_000, "k": 1_000}


def amount(text: str) -> int | None:
    """「5万」「20w」「1千」「50000」「50,000」→ 整数；看不懂、不是整数的为 None。"""
    cleaned = text.strip().lstrip("：:=到为 ").replace(",", "").replace("，", "")
    match = _AMOUNT.fullmatch(cleaned)
    if match is None:
        return None
    value = Decimal(match.group(1)) * _UNITS.get((match.group(2) or "").lower(), 1)
    return int(value) if value == value.to_integral_value() else None


def parse(text: str, flow_names: Sequence[str] = ()) -> Command:
    """一句话 → 指令。自带的词（「停止」「急停」…）先认，再看是不是哪个动作的名字，最后才当成「倍率 …」那几种：
    动作起了和自带的词一样的名字时，用「动作 名字」来叫。"""
    line = " ".join(text.split())
    if not line:
        return Command("help")
    word = _WORDS.get(line.lower())
    if word is not None:
        return Command(word)
    head, _, rest = line.partition(" ")
    if head in ("动作", "执行") and rest:
        return Command("flow", rest)
    if line in flow_names:
        return Command("flow", line)
    for said, name in STAKE_FIELDS.items():
        if line.startswith(said):
            value = amount(line[len(said):])
            return Command("bad_amount") if value is None else Command("config_stake", (name, value))
    if line.startswith("自动倍率"):
        flag = line[len("自动倍率"):].strip().lower()
        if flag in _ON:
            return Command("stake_auto", True)
        if flag in _OFF:
            return Command("stake_auto", False)
        return Command("unknown", line)
    if line.startswith("倍率"):
        value = amount(line[len("倍率"):])
        return Command("bad_amount") if value is None else Command("stake", value)
    return Command("unknown", line)


_MEANINGS = {
    "help": "列出能发的指令", "status": "回一段现在的情况：在做什么、余额、倍率",
    "connect": "连接设备", "disconnect": "断开设备",
    "start": "开始点击", "stop": "停止点击", "estop": "急停：马上停下并断开设备",
    "flows": "列出有哪些动作", "cancel": "停下正在执行的动作",
}


def explain(command: Command, flow_names: Sequence[str] = ()) -> tuple[bool, str]:
    """这条指令会做什么，一句话，不真的去做（页面上的「试一句」）：(认不认得, 会做什么或哪里不对)。做的时候还会
    再看当时的情况（连没连设备、是不是正在点击），这里说不了。"""
    kind, arg = command.kind, command.arg
    if kind in _MEANINGS:
        return True, _MEANINGS[kind]
    if kind == "flow":
        if arg in flow_names:
            return True, f"执行动作「{arg}」"
        return False, f"没有叫「{str(arg)[:30]}」的动作"
    if kind == "stake":
        if arg in STAKES:
            return True, f"把游戏里的倍率调到 {arg:,}（点击进行中调不了）"
        return False, f"倍率只能是 {_STAKES_TEXT}"
    if kind == "config_stake":
        name, value = arg
        if value in STAKES:
            return True, f"把{_said_field(name)}改成 {value:,}（自动倍率用的档位）"
        return False, f"倍率只能是 {_STAKES_TEXT}"
    if kind == "stake_auto":
        return True, "打开自动倍率" if arg else "关掉自动倍率"
    if kind == "bad_amount":
        return False, "没看懂倍率是多少：写成「倍率 5万」或「倍率 50000」这样"
    return False, "没看懂这一句"


# -- 收、做、回 ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Link:
    """和飞书的连接现在怎么样。state：off（没开）、connecting、connected、failed。"""

    state: str = "off"
    error: str | None = None
    since: str = ""  # 从什么时候起是这样（本地时间）

    def to_json(self) -> dict[str, Any]:
        return {"state": self.state, "error": self.error, "since": self.since}


@dataclass(frozen=True, slots=True)
class Pending:
    """名单外的人里最近发过消息的一个：页面上可以点「允许」。"""

    id: str
    name: str
    at: str

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "at": self.at}


@dataclass(frozen=True, slots=True)
class Heard:
    """一条指令和回的话（第一行）。"""

    at: str
    name: str
    text: str
    reply: str

    def to_json(self) -> dict[str, Any]:
        return {"at": self.at, "name": self.name, "text": self.text, "reply": self.reply}


@dataclass(frozen=True, slots=True)
class Unsent:
    """最近一句没回出去的话：指令照做了，只是发的人在飞书里看不到回答（多半是应用没有发消息的权限）。"""

    at: str
    error: str

    def to_json(self) -> dict[str, Any]:
        return {"at": self.at, "error": self.error}


@dataclass(slots=True)
class _Wait:
    """下了令、还在等结果的一件事：做完了再回一句。"""

    kind: str  # flow / stake
    key: Any  # 动作的 id，或要调到的倍率
    label: str  # 动作的名字
    since: str  # 下令的时刻（和引擎记的 started_at 同一种写法）
    deadline: float
    message: BotMessage


# (App ID, App Secret, 收到消息, 连接状态变了) → 已经在收的连接；可替换（测试）
OpenLink = Callable[[str, str, Callable[[BotMessage], None], Callable[[str, str | None], None]], Any]
Reply = Callable[[str, str], None]  # (回在哪一条消息下面, 文字)，发不出去抛 FeishuError
NameOf = Callable[[str], str]  # 发的人的 open_id → 名字（飞书没给为空）；问不了抛 FeishuError
Done = Callable[[str | None], None]  # 交给群机器人的一句发完了：发出去了为 None，没发出去是原因
# (要发到群里的话, 发完了告诉谁) → 群机器人接了没有：没填地址、「遥控的回话」关着、排不下时为 False，照旧回在消息下面
Relay = Callable[[str, Done], bool]


def _open_link(app_id: str, app_secret: str, on_message: Callable[[BotMessage], None],
               on_state: Callable[[str, str | None], None]) -> WsClient:
    link = WsClient(app_id, app_secret, on_message=on_message, on_state=on_state)
    link.start()
    return link


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ago(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes} 分钟" if minutes < 120 else f"{round(minutes / 60)} 小时"


class Remote:
    def __init__(self, files: ConfigFiles, engine: Any) -> None:
        self._files = files
        self._engine = engine  # WhackEngine：这里只调它对外的方法
        self._lock = threading.Lock()
        self._switch = threading.Lock()  # 换连接一次只做一个
        self._config = remote_from_json(files.load_remote())
        self._link = Link("off", None, _now())
        self._pending: Pending | None = None
        self._recent: deque[Heard] = deque(maxlen=_RECENT)  # 最近的指令，最新的在前
        self._client: Any = None
        self._token = 0  # 第几条连接：旧连接晚到的状态不算
        self._queue: queue.Queue[BotMessage | None] = queue.Queue(maxsize=_QUEUED)
        self._worker: threading.Thread | None = None
        self._seen: deque[str] = deque(maxlen=100)  # 做过的消息：飞书重发的不再做
        self._waits: list[_Wait] = []  # 只在做事的线程里动
        self._app: feishu.App | None = None  # 回话、问名字用的应用：跟着凭据换
        self._names: dict[str, tuple[str, float]] = {}  # open_id → (名字, 没问到的话什么时候再问)
        self._unsent: Unsent | None = None
        # 可替换（测试）：怎么连飞书、怎么回话、怎么问一个人的名字、现在几点
        self.open_link: OpenLink = _open_link
        self.reply: Reply = lambda reply_to, text: self._api().reply_text(reply_to, text)
        self.name_of: NameOf = lambda sender_id: self._api().user_name(sender_id)
        self.clock: Callable[[], float] = time.time
        # 回话交给发通知的群机器人（引擎接到 Notifier 上）；没接的时候都回在消息下面
        self.relay: Relay = lambda text, done: False

    # -- 设置和状态 --------------------------------------------------------------------------

    @property
    def config(self) -> RemoteConfig:
        with self._lock:
            return self._config

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "link": self._link.to_json(),
                "pending": None if self._pending is None else self._pending.to_json(),
                "recent": [heard.to_json() for heard in self._recent],
                "unsent": None if self._unsent is None else self._unsent.to_json(),
            }

    def start(self) -> None:
        """后端启动时：设置里开着就连上。"""
        with self._switch:
            self._reconnect(self.config)

    def set_config(self, config: RemoteConfig) -> None:
        """换成这份设置并存下；存不了时抛 OSError，设置不变。开关、凭据变了就换一条连接；只改名单的不用。"""
        with self._switch:
            with self._lock:
                before = self._config
                self._files.save_remote(config.to_json())
                self._config = config
                pending = self._pending
                if pending is not None and config.allows(pending.id):
                    self._pending = None
            # App Secret 不进日志
            logger.info("遥控设置已更改：%s，应用凭据%s，允许 %d 人", "开着" if config.enabled else "关着",
                        "已填" if config.app_id and config.app_secret else "没填全", len(config.users))
            same = (before.ready, before.app_id, before.app_secret) == (
                config.ready, config.app_id, config.app_secret)
            if not same:
                self._reconnect(config)

    def reconnect(self) -> None:
        """重新连一次飞书（页面上的「重新连接」）：凭据不对之类的拒绝之后不会自己再试，人去飞书那边改好了用它。
        关着时什么都不做。"""
        with self._switch:
            self._reconnect(self.config)

    def close(self, timeout: float = 5.0) -> None:
        """后端关闭时：不再收指令，正在做的那一条做完再走，最多等这么久。"""
        with self._switch:
            self._disconnect()
        with self._lock:
            worker = self._worker
        if worker is None or not worker.is_alive():
            return
        try:
            self._queue.put(None, timeout=timeout)
        except queue.Full:
            return
        worker.join(timeout)

    def _disconnect(self) -> None:
        """持 _switch。"""
        with self._lock:
            client, self._client = self._client, None
            self._token += 1
            self._link = Link("off", None, _now())
            self._unsent = None
        if client is not None:
            client.stop()

    def _reconnect(self, config: RemoteConfig) -> None:
        """持 _switch。"""
        self._disconnect()
        if not config.ready:
            return
        with self._lock:
            token = self._token
            self._link = Link("connecting", None, _now())
        client = self.open_link(config.app_id, config.app_secret, self.receive,
                                lambda state, error: self._linked(token, state, error))
        with self._lock:
            if self._token == token:
                self._client = client
                return
        client.stop()  # 开的这一下工夫又换了设置

    def _linked(self, token: int, state: str, error: str | None) -> None:
        with self._lock:
            if token != self._token:
                return
            if (state, error) != (self._link.state, self._link.error):
                self._link = Link(state, error, _now())

    # -- 收 ----------------------------------------------------------------------------------

    def receive(self, message: BotMessage) -> None:
        """收消息的线程调：排进队列就返回。飞书重发的同一条、排不下的不要。"""
        with self._lock:
            if message.msg_id:
                if message.msg_id in self._seen:
                    return
                self._seen.append(message.msg_id)
            try:
                self._queue.put_nowait(message)
            except queue.Full:
                logger.warning("遥控：排着的消息太多，丢掉一条")
                return
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, name="whack-remote", daemon=True)
                self._worker.start()

    def _work(self) -> None:
        while True:
            try:
                # 有在等结果的事时隔一会儿醒一次，没有就一直睡到下一条消息
                message = self._queue.get(timeout=_TICK_S if self._waits else None)
            except queue.Empty:
                message = None
            else:
                if message is None:
                    return
            try:
                if message is not None:
                    reply, head = self._handle(message)
                    self._say(message, reply, head)
                self._follow_up()
            except Exception:
                logger.exception("遥控：处理一条消息时出错")

    def _say(self, message: BotMessage, text: str, head: str) -> None:
        """把一句回话发出去。群机器人接（通知那边填了地址、「遥控的回话」开着）就发到群里：群里看不出回的是哪一条，
        所以第一行是 head，说回的是哪一句；不接就回在那条消息下面。发不出去只记下来给页面提醒，不影响别的。"""
        with self._lock:
            token = self._token
        if self.relay(f"遥控：{head}\n{text}", lambda error: self._relayed(token, error)):
            return
        try:
            self.reply(message.reply_to, text)
        except FeishuError as exc:
            logger.warning("遥控：回复没发出去：%s", exc.detail)
            with self._lock:
                self._unsent = Unsent(_now(), exc.detail)
            return
        with self._lock:
            self._unsent = None

    def _relayed(self, token: int, error: str | None) -> None:
        """群机器人发完了交过去的一句（在发通知的线程里调）：没发出去和回不出去一样给页面提醒，发出去了就不提了。
        没发出去的原因通知那边已经记进日志了。"""
        with self._lock:
            if token != self._token:
                return  # 这期间关掉过遥控或换了凭据：那时的提醒已经清掉，不再记旧连接的
            self._unsent = None if error is None else Unsent(_now(), error)

    def _api(self) -> feishu.App:
        """现在这组凭据的应用；凭据换了就换一个新的（调接口用的 token 跟着凭据走）。"""
        with self._lock:
            config = self._config
            if self._app is None or self._app.credentials != (config.app_id, config.app_secret):
                self._app = feishu.App(config.app_id, config.app_secret)
            return self._app

    def _name(self, sender_id: str) -> str:
        """这个人的名字；问不到为空。问到的一直记着，没问到的过一阵再问（每问一次要等网络）。"""
        now = time.monotonic()
        with self._lock:
            known = self._names.get(sender_id)
        if known is not None and (known[0] or now < known[1]):
            return known[0]
        try:
            name = self.name_of(sender_id).strip()[:MAX_USER_NAME]
        except FeishuError as exc:
            logger.info("遥控：没问到 %s 的名字：%s", sender_id, exc.detail)
            name = ""
        except Exception:
            logger.exception("遥控：问 %s 的名字时出错", sender_id)
            name = ""
        with self._lock:
            if len(self._names) >= _NAMES:
                self._names.clear()
            self._names[sender_id] = (name, now + _NAME_RETRY_S)
        return name

    # -- 做 ----------------------------------------------------------------------------------

    def handle(self, message: BotMessage) -> str:
        """照这条消息做，返回要回的话。名单外的人、隔得太久的、不是文字的不做。"""
        return self._handle(message)[0]

    def _handle(self, message: BotMessage) -> tuple[str, str]:
        """照这条消息做：(要回的话, 发到群里时第一行写的「回的是哪一句」)。"""
        config = self.config
        allowed = next((user for user in config.users if user.id == message.sender_id), None)
        # 名单上记着名字的不用再问
        name = allowed.name if allowed is not None and allowed.name else self._name(message.sender_id)
        who = name or message.sender_id
        said = _quoted(message)
        if allowed is None:
            with self._lock:
                self._pending = Pending(message.sender_id, name, _now())
            logger.info("遥控：%s 不在允许的人里，发来的消息没有执行", who)
            return ("还没有允许你给来财发指令。请在电脑上打开「来财飞书」页，在「允许的人」里点「允许」。",
                    f"{who} 发来{said}，不在允许的人里")
        # 允许的人问不到名字时不写那一串 ID：名单上多半只有自己
        head = f"{name} 发来{said}" if name else f"收到{said}"
        if message.kind != "text" or not message.text:
            return "只认文字指令。发「帮助」看有哪些。", head
        if message.created_ms is not None:
            age = self.clock() - message.created_ms / 1000
            if age > STALE_S:
                logger.info("遥控：%s 发来的 %r 晚到了 %d 秒，没有执行", who, message.text, age)
                return self._heard(who, message.text,
                                   f"这条指令是 {_ago(age)}前发的，隔得太久，没有执行；还要做的话再发一次。"), head
        engine = self._engine
        command = parse(message.text, [flow.name for flow in engine.flows])
        logger.info("遥控：%s 发来 %r（%s）", who, message.text, _KIND_TEXT.get(command.kind, command.kind))
        waits = len(self._waits)
        try:
            reply = self._do(command, message)
        except errors.AppError as exc:
            reply = f"没做成：{exc.detail}"
        except Exception:
            logger.exception("遥控：执行 %r 时出错", message.text)
            reply = "出错了，没做成；详情在后端日志里。"
        # 开始做了、要等结果的（动作、调游戏里的倍率），现在的情况接在做完的那一句后面
        if command.kind in _CHANGES and len(self._waits) == waits:
            reply = self._with_status(reply)
        return self._heard(who, message.text, reply), head

    def _with_status(self, text: str) -> str:
        """一句结果，后面接上现在的情况（「状态」回的那几行）。"""
        try:
            status = self._engine.brief()
        except Exception:
            logger.exception("遥控：写现在的情况时出错")
            return text
        return f"{text}\n{_STATUS_HEAD}\n{status}"

    def _heard(self, who: str, text: str, reply: str) -> str:
        with self._lock:
            self._recent.appendleft(Heard(_now(), who, text[:_HEARD_TEXT], reply.splitlines()[0] if reply else ""))
        return reply

    def _do(self, command: Command, message: BotMessage) -> str:
        engine = self._engine
        kind, arg = command.kind, command.arg
        if kind == "help":
            return HELP
        if kind == "status":
            return engine.brief()
        if kind == "connect":
            engine.connect()
            return "设备连上了。"
        if kind == "disconnect":
            engine.disconnect()
            return "设备已断开。"
        if kind == "start":
            engine.start()
            notice = engine.snapshot().get("notice")
            return "开始点击了。" + (f"\n提示：{notice}" if notice else "")
        if kind == "stop":
            tapping = engine.snapshot().get("session") is not None
            engine.stop()
            return "已停止点击。" if tapping else "本来就没在点击。"
        if kind == "estop":
            engine.estop()
            return "已急停：点击停了，设备断开了。要再用先发「连接」。"
        if kind == "flows":
            names = [flow.name for flow in engine.flows]
            if not names:
                return "还没有建动作：在电脑上打开「来财动作」页去建。"
            return "有这些动作（发名字就执行）：\n" + "\n".join(names)
        if kind == "flow":
            return self._run_flow(str(arg), message)
        if kind == "cancel":
            running = engine.snapshot().get("flow")
            engine.cancel_flow()
            return f"已让动作「{running['name']}」停下。" if running else "没有正在执行的动作。"
        if kind == "stake":
            return self._set_stake(int(arg), message)
        if kind == "config_stake":
            name, value = arg
            return self._set_config(f"已设置成功：{_said_field(name)}改成了 {value:,}。", **{name: value})
        if kind == "stake_auto":
            return self._set_config("已设置成功：自动倍率打开了。" if arg else "已设置成功：自动倍率关掉了。",
                                    stake_auto=bool(arg))
        if kind == "bad_amount":
            return f"没看懂倍率是多少。写成「倍率 5万」或「倍率 50000」这样；能用的档位：{_STAKES_TEXT}。"
        return f"没看懂「{str(arg)[:30]}」。发「帮助」看有哪些指令。"

    def _run_flow(self, name: str, message: BotMessage) -> str:
        engine = self._engine
        flow = next((entry for entry in engine.flows if entry.name == name), None)
        if flow is None:
            names = [entry.name for entry in engine.flows]
            listed = "有这些：" + "、".join(names) if names else "现在一个动作都没有"
            return f"没有叫「{name[:30]}」的动作，{listed}。"
        since = _now()
        engine.run_flow(flow.id)
        self._waits.append(_Wait("flow", flow.id, flow.name, since, time.monotonic() + _FLOW_WAIT_S, message))
        return f"开始执行动作「{flow.name}」，做完告诉你。"

    def _set_stake(self, stake: int, message: BotMessage) -> str:
        engine = self._engine
        if stake not in STAKES:
            return f"倍率只能是 {_STAKES_TEXT}。"
        if engine.snapshot().get("session") is not None:
            return ("点击进行中不能直接调游戏里的倍率。可以发「小怪倍率 …」「大怪倍率 …」改自动倍率用的档位，"
                    "或者发改倍率的那个动作的名字；也可以先「停止」再发「倍率 …」。")
        since = _now()
        engine.set_stake(stake)
        self._waits.append(_Wait("stake", stake, "", since, time.monotonic() + _STAKE_WAIT_S, message))
        return f"正在把游戏里的倍率调到 {stake:,}，调好告诉你。"

    def _set_config(self, done: str, **changes: Any) -> str:
        engine = self._engine
        config = replace(engine.config, **changes)
        problem = config_problem(config)
        if problem is not None:
            return f"没做成：{problem}"
        engine.set_config(config)
        if "stake_auto" not in changes and not config.stake_auto and "stake_dragon" not in changes:
            done += "（自动倍率现在关着，这一档暂时用不上；发「自动倍率 开」打开）"
        return done

    # -- 做完了再回一句 ------------------------------------------------------------------------

    def _follow_up(self) -> None:
        if not self._waits:
            return
        snapshot = self._engine.snapshot()
        waiting: list[_Wait] = []
        for wait in self._waits:
            outcome = _flow_outcome(wait, snapshot) if wait.kind == "flow" else _stake_outcome(wait, snapshot)
            if outcome is not None:
                self._say(wait.message, self._with_status(outcome), f"{_quoted(wait.message)}的结果")
            elif time.monotonic() < wait.deadline:
                waiting.append(wait)
        self._waits = waiting


def _said_field(name: str) -> str:
    return next(said for said, field in STAKE_FIELDS.items() if field == name)


def _quoted(message: BotMessage) -> str:
    """发到群里的那一行里怎么写收到的这一句：「原话」（太长的只留开头），不是文字的说一声。"""
    text = " ".join(message.text.split())
    if message.kind != "text" or not text:
        return "一条不是文字的消息"
    return f"「{text[:_HEARD_TEXT]}{'…' if len(text) > _HEARD_TEXT else ''}」"


def _flow_outcome(wait: _Wait, snapshot: dict[str, Any]) -> str | None:
    """这个动作的结果；还在做（或还在排队）为 None。"""
    running = snapshot.get("flow")
    if running is not None and running.get("flow_id") == wait.key:
        return None
    for entry in snapshot.get("flow_runs") or []:
        ours = entry.get("flow_id") == wait.key and entry.get("trigger") == "manual"
        if ours and entry.get("started_at", "") >= wait.since:
            if entry.get("status") == "done":
                return f"动作「{wait.label}」做完了（{entry.get('elapsed_s', 0):g} 秒）。"
            return f"动作「{wait.label}」没做完：{entry.get('error') or '被停下了'}"
    return f"动作「{wait.label}」没有做完。"


def _stake_outcome(wait: _Wait, snapshot: dict[str, Any]) -> str | None:
    """这次调倍率的结果；还在调（或还在排队）为 None。"""
    stake = snapshot.get("stake") or {}
    if stake.get("changing") is not None:
        return None
    for entry in stake.get("log") or []:
        ours = entry.get("origin") == "manual" and entry.get("target") == wait.key
        if ours and entry.get("started_at", "") >= wait.since:
            if entry.get("status") == "done":
                return f"已设置成功：游戏里的倍率调到 {wait.key:,} 了。"
            return f"倍率没调成：{entry.get('error') or '被停下了'}"
    return f"倍率没有调成 {wait.key:,}。"
