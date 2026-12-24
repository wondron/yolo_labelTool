"""飞书「企业自建应用」机器人的长连接：这台电脑主动连飞书，收别人发给机器人的消息。

要收消息，得在飞书开放平台建一个企业自建应用，给它加上「机器人」能力，在「事件与回调」里把订阅方式选成
「使用长连接接收事件」、订阅「接收消息」（im.message.receive_v1）：不用公网地址，连接是从这边连出去的。回话、
主动发消息不走这条连接，走开放接口（app.clients.feishu.App）。

做法照飞书官方的 Python SDK（lark-oapi 的 lark_oapi/ws/client.py，2026-12-19 读的 v2_main 分支）：
1. POST https://open.feishu.cn/callback/ws/endpoint，带应用的 App ID、App Secret，得到 data.URL（要连的 WebSocket
   地址，查询串里有 service_id）和 data.ClientConfig（PingInterval：隔多少秒发一次 ping）。凭据不对时也是 HTTP 200，
   只是 code 不是 0；
2. 连 WebSocket。飞书不接受时在握手的回答头里说原因（handshake-status、handshake-msg）；
3. 每一帧是 protobuf（pbbp2.Frame，见下面的 Frame）。method 0 是控制帧（ping / pong），1 是数据帧。这边每隔
   PingInterval 秒发一帧 ping；飞书回的 pong 里可能带着新的 ClientConfig；
4. 数据帧的头里有 type（event：事件）、message_id、sum 和 seq（一条消息太长时拆成 sum 帧，seq 从 0 起）。收齐后把
   同一帧送回去当回执：payload 换成 {"code": 200}。三秒内不回执，飞书会把同一条再发一遍；
5. 事件的 payload 是 JSON：header.event_type 为 im.message.receive_v1 的，是别人发给机器人的消息。

同一个应用同时连着好几条长连接时，一条消息飞书只送给其中一条。
"""

from __future__ import annotations

import functools
import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

from app.clients import feishu
from app.clients.feishu import FeishuError, Post

logger = logging.getLogger("feishu.ws")

ENDPOINT_URL = feishu.HOST + "/callback/ws/endpoint"
MESSAGE_EVENT = "im.message.receive_v1"
TIMEOUT_S = 15.0
PING_S = 120.0  # 飞书没说隔多久发一次 ping 时用它（官方 SDK 的默认值）
_PING_RANGE_S = (5.0, 600.0)
# 连不上、断了以后隔多久再连：一次比一次久，到头了就一直按最后一个
_RETRY_S = (3.0, 10.0, 30.0, 60.0)
_POLL_S = 1.0  # 没有东西来时，隔这么久看一眼要不要停、该不该发 ping
_PART_S = 5.0  # 拆开送来的消息，隔这么久还没收齐就不要了
_MAX_PARTS = 64
_WRITTEN_S = 5.0  # 升级请求这么久还没写出去，收的线程也不再等（见 _connection_type）

CONTROL, DATA = 0, 1  # Frame.method
# 要连接时飞书回的 code：那边忙，过一会儿再试（官方 SDK 也是这么分的）
_BUSY = (1, 1000040343)
# 凭据不对（2026-12-19 用编的凭据实际问到的三种）
_BAD_APP = (1000040344, 1000040345, 1000040346)
# 握手被拒时回答头里的 handshake-status，和连接数到上限时的 handshake-autherrcode
_FORBIDDEN, _AUTH_FAILED, _TOO_MANY = 403, 514, 1000040350


class WsError(Exception):
    """连不上或断了，detail 是写给页面上的人看的原因。fatal：再试也没用（凭据不对），等人改了设置再说。"""

    def __init__(self, detail: str, *, fatal: bool = False) -> None:
        super().__init__(detail)
        self.detail = detail
        self.fatal = fatal


# -- 帧 ----------------------------------------------------------------------------------------


def _varint(value: int) -> bytes:
    value &= 0xFFFFFFFFFFFFFFFF  # 负的 int32 按 64 位补码写，和 protobuf 一样
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _read_varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if at >= len(data) or shift > 63:
            raise ValueError("bad varint")
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value & 0xFFFFFFFFFFFFFFFF, at
        shift += 7


def _chunk(number: int, content: bytes) -> bytes:
    """一个「长度 + 内容」的字段。"""
    return _varint(number << 3 | 2) + _varint(len(content)) + content


def _fields(data: bytes) -> list[tuple[int, int, int | bytes, bytes]]:
    """一段 protobuf → [(字段号, 线上的类型, 值, 这个字段的原文)]。读不通抛 ValueError。"""
    found: list[tuple[int, int, int | bytes, bytes]] = []
    at = 0
    while at < len(data):
        start = at
        tag, at = _read_varint(data, at)
        number, wire = tag >> 3, tag & 7
        value: int | bytes
        if wire == 0:
            value, at = _read_varint(data, at)
        elif wire == 2:
            size, at = _read_varint(data, at)
            value, at = data[at:at + size], at + size
            if len(value) != size:
                raise ValueError("cut short")
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            value, at = data[at:at + size], at + size
            if len(value) != size:
                raise ValueError("cut short")
        else:
            raise ValueError(f"wire type {wire}")
        found.append((number, wire, value, data[start:at]))
    return found


def _int32(value: int) -> int:
    return value - (1 << 64) if value >= 1 << 63 else value


@dataclass(slots=True)
class Frame:
    """长连接上的一帧（官方 SDK 的 pbbp2.Frame；注释里的数字是 protobuf 的字段号）。"""

    seq_id: int = 0  # 1，uint64
    log_id: int = 0  # 2，uint64
    service: int = 0  # 3，int32：连接地址里的 service_id
    method: int = 0  # 4，int32：CONTROL 或 DATA
    headers: list[tuple[str, str]] = field(default_factory=list)  # 5，每个是 Header {1: key, 2: value}
    payload_encoding: str | None = None  # 6
    payload_type: str | None = None  # 7
    payload: bytes | None = None  # 8
    log_id_new: str | None = None  # 9
    unknown: bytes = b""  # 不认得的字段：原样带着，送回去时还在

    def header(self, key: str) -> str | None:
        return next((value for name, value in self.headers if name == key), None)

    def encode(self) -> bytes:
        out = bytearray()
        for number, value in ((1, self.seq_id), (2, self.log_id), (3, self.service), (4, self.method)):
            out += _varint(number << 3) + _varint(value)
        for key, value in self.headers:
            out += _chunk(5, _chunk(1, key.encode("utf-8")) + _chunk(2, value.encode("utf-8")))
        for number, text in ((6, self.payload_encoding), (7, self.payload_type)):
            if text is not None:
                out += _chunk(number, text.encode("utf-8"))
        if self.payload is not None:
            out += _chunk(8, self.payload)
        if self.log_id_new is not None:
            out += _chunk(9, self.log_id_new.encode("utf-8"))
        return bytes(out + self.unknown)

    @classmethod
    def decode(cls, data: bytes) -> Frame:
        """读不通（不是这种帧、被截断了）抛 ValueError。"""
        frame = cls()
        for number, wire, value, raw in _fields(data):
            if wire == 0 and isinstance(value, int) and number in (1, 2, 3, 4):
                if number == 1:
                    frame.seq_id = value
                elif number == 2:
                    frame.log_id = value
                elif number == 3:
                    frame.service = _int32(value)
                else:
                    frame.method = _int32(value)
            elif wire == 2 and isinstance(value, bytes) and number in (5, 6, 7, 8, 9):
                if number == 5:
                    pair = {part: text for part, kind, text, _ in _fields(value) if kind == 2}
                    key, said = pair.get(1, b""), pair.get(2, b"")
                    if isinstance(key, bytes) and isinstance(said, bytes):
                        frame.headers.append((key.decode("utf-8"), said.decode("utf-8")))
                elif number == 6:
                    frame.payload_encoding = value.decode("utf-8")
                elif number == 7:
                    frame.payload_type = value.decode("utf-8")
                elif number == 8:
                    frame.payload = value
                else:
                    frame.log_id_new = value.decode("utf-8")
            else:
                frame.unknown += raw
        return frame


def ping_frame(service_id: int) -> bytes:
    """这边发的心跳。"""
    return Frame(service=service_id, method=CONTROL, headers=[("type", "ping")]).encode()


def receipt(frame: Frame) -> bytes:
    """对一帧数据的回执：同一帧送回去，payload 换成 {"code": 200}，头里多一个 biz_rt（处理用了几毫秒：这边是
    先回执再干活，所以是 0）。"""
    return replace(frame, headers=[*frame.headers, ("biz_rt", "0")], payload=b'{"code":200}').encode()


# -- 要连接、连上 --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Endpoint:
    """飞书给的一条连接。"""

    url: str  # 要连的 WebSocket 地址（带着一次性的凭证）
    service_id: int  # 发 ping 时要带上
    ping_s: float  # 隔多久发一次 ping


class Socket(Protocol):
    """连上以后的那条连接。断了时三个方法都抛 WsError。"""

    def recv(self, timeout: float) -> bytes | None:
        """下一帧；这么久没有东西来为 None。"""

    def send(self, data: bytes) -> None: ...

    def close(self) -> None: ...


def _ping_s(config: Any, default: float = PING_S) -> float:
    """ClientConfig 里说的隔多久发一次 ping；没说、说得不像话的用 default。"""
    value = config.get("PingInterval") if isinstance(config, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return default
    return min(max(float(value), _PING_RANGE_S[0]), _PING_RANGE_S[1])


def open_connection(app_id: str, app_secret: str, *, timeout: float = TIMEOUT_S,
                    post: Post = feishu._post) -> Endpoint:
    """向飞书要一条连接。要不到抛 WsError。"""
    try:
        answer = feishu.call(ENDPOINT_URL, {"AppID": app_id, "AppSecret": app_secret}, headers={"locale": "zh"},
                             timeout=timeout, post=post)
    except FeishuError as exc:
        raise WsError(exc.detail) from exc
    code, said = answer.get("code"), str(answer.get("msg") or "")
    if isinstance(code, bool) or not isinstance(code, int):
        raise WsError("飞书的回答看不懂，没有连上")
    tail = f"（飞书的回答：{said or '没有说明'}，code {code}）"
    if code in _BUSY:
        raise WsError("飞书那边暂时连不了，过一会儿会再试" + tail)
    if code in _BAD_APP:
        raise WsError("飞书不认这组 App ID 和 App Secret：到开放平台的应用里「凭证与基础信息」重新复制" + tail, fatal=True)
    if code != 0:
        raise WsError("飞书不接受这次连接：检查应用有没有加上「机器人」能力、有没有被停用" + tail, fatal=True)
    data = answer.get("data")
    url = data.get("URL") if isinstance(data, dict) else None
    if not isinstance(url, str) or not url.startswith("wss://"):
        raise WsError("飞书给的连接地址看不懂，没有连上")
    try:
        service_id = int(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["service_id"][0])
    except (KeyError, IndexError, ValueError) as exc:
        raise WsError("飞书给的连接地址看不懂，没有连上") from exc
    return Endpoint(url, service_id, _ping_s(data.get("ClientConfig") if isinstance(data, dict) else None))


class _WebSocket:
    """websockets 的同步连接，换成 Socket 的样子。"""

    def __init__(self, connection: Any, broken: tuple[type[BaseException], ...]) -> None:
        self._connection = connection
        self._broken = broken

    def recv(self, timeout: float) -> bytes | None:
        try:
            data = self._connection.recv(timeout=timeout)
        except TimeoutError:
            return None
        except self._broken as exc:
            raise WsError(f"和飞书的连接断了（{exc}）") from exc
        return data.encode("utf-8") if isinstance(data, str) else bytes(data)

    def send(self, data: bytes) -> None:
        try:
            self._connection.send(data)
        except self._broken as exc:
            raise WsError(f"和飞书的连接断了（{exc}）") from exc

    def close(self) -> None:
        try:
            self._connection.close()
        except Exception:  # 关的时候出什么错都不要紧
            pass


def _number(text: Any) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def handshake_refusal(status: object, headers: Any) -> WsError:
    """握手时飞书回答了、只是不接受：照回答头里说的写出原因。连接数到上限、不让连的不用再试。"""
    get = headers.get if headers is not None and hasattr(headers, "get") else (lambda key: None)
    code, said = _number(get("handshake-status")), get("handshake-msg")
    tail = f"（飞书的回答：{said}，code {code}）" if said else ""
    if code == _AUTH_FAILED and _number(get("handshake-autherrcode")) == _TOO_MANY:
        return WsError("这个应用的长连接数到上限了：把别处用同一个应用连着的程序停掉" + tail, fatal=True)
    if code == _FORBIDDEN:
        return WsError("飞书的消息通道不让这个应用连" + tail, fatal=True)
    # 连接地址过期之类：不是路不通，重新要一条连接再来
    return WsError(f"飞书的消息通道没有接受这次连接（HTTP {status}）{tail}")


@functools.cache
def _connection_type() -> type:
    """websockets 的连接，改了一处：升级请求写出去以后，收的线程才开始读。

    websockets 的同步连接一建好就有一个线程在读，升级请求由调用的线程写，两边用的是同一条 TLS 连接。TLS 握手
    刚完，服务端会发来会话票据；读的线程处理它的那一下 OpenSSL 要动到写的那一头，这时另一个线程正好在写的话，
    写的东西会丢（飞书收不到请求，这边等到超时才知道），进程也可能直接崩掉。票据和请求隔得开就没事，所以平时
    碰不上；2026-12-19 在本机的假服务上（往返不到一毫秒，两样正好撞在一起）量过：原来的做法 1640 次连接里 109 次
    握手不成、进程崩了 2 回；像这里这样写完再读，600 次里一次都没有。
    用到时才建这个类：没装 websockets 的环境里，别的功能不受影响。
    """
    from websockets.sync.client import ClientConnection

    class Connection(ClientConnection):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._written = threading.Event()  # 父类的构造里就把读的线程开起来了：先有它
            super().__init__(*args, **kwargs)

        def recv_events(self) -> None:
            self._written.wait(_WRITTEN_S)  # 等不到也照常读：那就是 websockets 原来的做法
            super().recv_events()

        def send_data(self) -> None:
            try:
                super().send_data()
            finally:
                self._written.set()

        def close_socket(self) -> None:
            self._written.set()  # 请求还没写就不连了：读的线程别白等
            super().close_socket()

    return Connection


def connect(url: str, *, timeout: float = TIMEOUT_S) -> Socket:
    """连上 open_connection 给的地址。先照系统的代理设置连；设了代理而它连不上时，直连再试一次。"""
    # 用到时才导入：没装 websockets 的环境里，别的功能不受影响
    try:
        from websockets.exceptions import InvalidStatus, WebSocketException
        from websockets.sync.client import connect as dial
    except ImportError as exc:
        raise WsError("后端的环境里没有 websockets 这个包：pip install websockets", fatal=True) from exc

    def refused(exc: InvalidStatus) -> WsError:
        response = getattr(exc, "response", None)
        return handshake_refusal(getattr(response, "status_code", "?"), getattr(response, "headers", None))

    broken = (OSError, TimeoutError, WebSocketException)

    def attempt(proxy: Literal[True] | None) -> Socket:
        # TLS 上下文用留着的那个：不给的话 websockets 每连一次新建一个，那要把系统的证书库读一遍，期间别的线程
        # （打地鼠的循环、点击线程）都跑不了，见 feishu.tls_context
        context = feishu.tls_context("wss")
        try:
            return _WebSocket(dial(url, open_timeout=timeout, proxy=proxy, ssl=context,
                                   create_connection=_connection_type()), broken)
        except InvalidStatus as exc:
            raise refused(exc) from exc
        except broken as exc:
            feishu.tls_failed(context, exc)
            raise

    try:
        return attempt(True)
    except broken as exc:
        if not urllib.request.getproxies():
            raise WsError(f"连不上飞书的消息通道（{exc}）：检查这台电脑的网络和代理") from exc
    try:
        return attempt(None)
    except broken as exc:
        raise WsError(f"连不上飞书的消息通道（{exc}）：检查这台电脑的网络和代理") from exc


def warm_up() -> None:
    """连飞书要用、头一回用时别的线程得等一下的东西，现在就备好：两个 TLS 上下文（见 feishu.tls_context：要连接
    地址是 HTTPS 请求，连上去是 wss）和 websockets 这个包。收消息的线程一开起来就调，不等到真连上的那一刻：
    后端启动时网络不通的话，连上可能是在点击中。"""
    feishu.tls_context()
    feishu.tls_context("wss")
    try:
        import websockets.sync.client  # noqa: F401
    except ImportError:
        pass  # 缺这个包的事由 connect 来说


# -- 消息 --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BotMessage:
    """别人发给机器人的一条消息。"""

    msg_id: str  # 这条消息的 ID（message_id）；飞书重发的同一条 ID 一样
    sender_id: str  # 发的人在这个应用下的 open_id（换一个应用，同一个人的 open_id 不一样）
    kind: str  # message_type：text、post、image…
    text: str  # 文字消息的内容，去掉了 @ 谁的那几段和前后的空白；别的类型是空的
    group: bool  # 群里 @机器人 发的；False：和机器人单聊
    created_ms: int | None  # 发的时刻（毫秒时间戳）
    reply_to: str  # 回话回在哪一条消息下面（message_id）
    # 在哪个会话里发的（chat_id）：和机器人的单聊、机器人所在的群各有一个，往那里主动发消息用它；飞书没给是空的
    chat_id: str = ""


def _json(raw: bytes | None) -> Any:
    try:
        return json.loads((raw or b"").decode("utf-8"))
    except ValueError:
        return None


def bot_message(event: Any) -> BotMessage | None:
    """一个事件 → 一条消息。不是「接收消息」的、不是人发的、没有消息 ID 的不要；群里没有 @ 任何人的也不要
    （应用要是开了「获取群组中所有消息」，群里的每一句话都会送来：那些不是对机器人说的）。"""
    if not isinstance(event, dict):
        return None
    header, body = event.get("header"), event.get("event")
    if not isinstance(header, dict) or header.get("event_type") != MESSAGE_EVENT or not isinstance(body, dict):
        return None
    sender, message = body.get("sender"), body.get("message")
    if not isinstance(sender, dict) or not isinstance(message, dict) or sender.get("sender_type") != "user":
        return None
    ids = sender.get("sender_id")
    sender_id = ids.get("open_id") if isinstance(ids, dict) else None
    message_id = message.get("message_id")
    if not isinstance(sender_id, str) or not sender_id or not isinstance(message_id, str) or not message_id:
        return None
    listed = message.get("mentions")
    mentions = [entry for entry in listed if isinstance(entry, dict)] if isinstance(listed, list) else []
    group = message.get("chat_type") != "p2p"
    if group and not mentions:
        return None
    kind = message.get("message_type") if isinstance(message.get("message_type"), str) else ""
    text = ""
    if kind == "text" and isinstance(message.get("content"), str):
        content = _json(message["content"].encode("utf-8"))
        if isinstance(content, dict) and isinstance(content.get("text"), str):
            text = content["text"]
            # 文字里 @ 谁的地方是「@_user_1」这样的记号
            for entry in mentions:
                if isinstance(entry.get("key"), str) and entry["key"]:
                    text = text.replace(entry["key"], " ")
            text = " ".join(text.replace("@_all", " ").split())
    chat_id = message.get("chat_id")
    return BotMessage(msg_id=message_id, sender_id=sender_id, kind=kind, text=text, group=group,
                      created_ms=_number(message.get("create_time")), reply_to=message_id,
                      chat_id=chat_id.strip() if isinstance(chat_id, str) else "")


# -- 一直连着的线程 -------------------------------------------------------------------------------


OnMessage = Callable[[BotMessage], None]
# ("connecting" | "connected" | "failed", 原因)
OnState = Callable[[str, str | None], None]


class WsClient:
    """一直连着飞书收消息的线程：断了自己重连。凭据不对（WsError.fatal）时停下，等人换一个新的来。"""

    def __init__(self, app_id: str, app_secret: str, *, on_message: OnMessage, on_state: OnState) -> None:
        self._app_id, self._app_secret = app_id, app_secret
        self._on_message, self._on_state = on_message, on_state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # 拆开送来、还没收齐的消息：message_id → (等到什么时候, 各段)
        self._parts: dict[str, tuple[float, list[bytes | None]]] = {}
        # 可替换（测试）：怎么要连接、怎么连上、线程一开起来先备好什么
        self.open: Callable[[str, str], Endpoint] = open_connection
        self.connect: Callable[[str], Socket] = connect
        self.warm_up: Callable[[], object] = warm_up

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="whack-remote-link", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """不再收了；等线程走完，最多这么久（正在连的那一下要等它超时，线程是守护线程，不等也行）。"""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _run(self) -> None:
        try:
            self.warm_up()
        except Exception:
            logger.exception("飞书长连接：连接前的准备失败")
        failures = 0
        while not self._stop.is_set():
            self._on_state("connecting", None)
            try:
                endpoint = self.open(self._app_id, self._app_secret)
                socket = self.connect(endpoint.url)
            except WsError as exc:
                logger.warning("飞书长连接没连上：%s", exc.detail)
                self._on_state("failed", exc.detail)
                if exc.fatal:
                    return
                self._stop.wait(_RETRY_S[min(failures, len(_RETRY_S) - 1)])
                failures += 1
                continue
            except Exception:
                logger.exception("飞书长连接：连接时出错")
                self._on_state("failed", "连接飞书时出错了，详情在后端日志里")
                self._stop.wait(_RETRY_S[-1])
                continue
            if self._stop.is_set():
                socket.close()
                return
            failures = 0
            logger.info("飞书长连接已连上")
            self._on_state("connected", None)
            try:
                self._serve(socket, endpoint)
            except WsError as exc:
                logger.warning("飞书长连接：%s", exc.detail)
            except Exception:
                logger.exception("飞书长连接：接收消息时出错")
            finally:
                socket.close()
            self._stop.wait(_RETRY_S[0])

    def _serve(self, socket: Socket, endpoint: Endpoint) -> None:
        """收到断开为止（连接断了抛 WsError）。"""
        self._parts.clear()
        ping_s = endpoint.ping_s
        next_ping = time.monotonic()  # 连上就先发一帧
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_ping:
                socket.send(ping_frame(endpoint.service_id))
                next_ping = now + ping_s
            raw = socket.recv(_POLL_S)
            if raw is None:
                continue
            try:
                frame = Frame.decode(raw)
            except ValueError:
                continue
            kind = frame.header("type")
            if frame.method == CONTROL:
                if kind == "pong" and frame.payload:
                    told = _ping_s(_json(frame.payload), ping_s)
                    if told != ping_s:
                        ping_s = told
                        next_ping = min(next_ping, time.monotonic() + ping_s)
                continue
            if frame.method != DATA:
                continue
            payload = self._whole(frame)
            if payload is None or kind != "event":
                continue  # 还没收齐；或者不是事件（卡片回调之类，官方 SDK 也不回执）
            # 先回执再干活：回执晚了飞书会把同一条再发一遍
            socket.send(receipt(frame))
            message = bot_message(_json(payload))
            if message is not None:
                try:
                    self._on_message(message)
                except Exception:
                    logger.exception("飞书长连接：处理一条消息时出错")

    def _whole(self, frame: Frame) -> bytes | None:
        """这一帧所在的那条消息的全部内容；拆成了几帧、还没收齐时为 None。"""
        total, index = _number(frame.header("sum")), _number(frame.header("seq"))
        payload = frame.payload or b""
        if total is None or total <= 1:
            return payload
        key = frame.header("message_id")
        if key is None or index is None or total > _MAX_PARTS or not 0 <= index < total:
            return None
        now = time.monotonic()
        for stale in [name for name, (until, _) in self._parts.items() if until < now]:
            del self._parts[stale]
        _, parts = self._parts.get(key, (0.0, [None] * total))
        if len(parts) != total:
            parts = [None] * total
        parts[index] = payload
        if any(part is None for part in parts):
            self._parts[key] = (now + _PART_S, parts)
            return None
        self._parts.pop(key, None)
        return b"".join(part for part in parts if part is not None)
