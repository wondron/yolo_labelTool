"""钉钉「企业内部应用」机器人的 Stream 模式：这台电脑主动连钉钉，收别人发给机器人的消息，再往消息带的地址回话。

群里的自定义机器人（app.clients.dingtalk）只能发、不能收。要收消息，得在钉钉开放平台建一个企业内部应用，给它加上
机器人，消息接收模式选「Stream 模式」：不用公网地址，连接是从这边连出去的。

做法照钉钉官方的 Python SDK（dingtalk-stream 0.24.3）：
1. POST https://api.dingtalk.com/v1.0/gateway/connections/open，带应用的 Client ID、Client Secret 和要收的主题，
   得到 endpoint 和 ticket（凭据不对时回 HTTP 401，code 是 authFailed）；
2. 连 WebSocket：endpoint?ticket=…；
3. 钉钉发来的每一帧是 JSON：type（SYSTEM / EVENT / CALLBACK）、headers（topic、messageId…）、data（又一层 JSON
   字符串）。每一帧都回一条 ack（code 200，headers.messageId 原样带回）。SYSTEM 的 disconnect：钉钉要换连接了，
   关掉重新连；
4. 发给机器人的消息是 CALLBACK，topic 为 /v1.0/im/bot/messages/get；回话 POST 到消息里带的 sessionWebhook。
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.clients import dingtalk
from app.clients.dingtalk import DingTalkError, Post

logger = logging.getLogger("dingtalk.stream")

OPEN_URL = "https://api.dingtalk.com/v1.0/gateway/connections/open"
BOT_TOPIC = "/v1.0/im/bot/messages/get"
TIMEOUT_S = 15.0
# 连不上、断了以后隔多久再连：一次比一次久，到头了就一直按最后一个
_RETRY_S = (3.0, 10.0, 30.0, 60.0)
_POLL_S = 1.0  # 没有东西来时，隔这么久看一眼要不要停


class StreamError(Exception):
    """连不上或断了，detail 是写给页面上的人看的原因。fatal：再试也没用（凭据不对），等人改了设置再说。"""

    def __init__(self, detail: str, *, fatal: bool = False) -> None:
        super().__init__(detail)
        self.detail = detail
        self.fatal = fatal


@dataclass(frozen=True, slots=True)
class BotMessage:
    """别人发给机器人的一条消息。"""

    msg_id: str
    sender_id: str  # 发的人在组织里的 userId（senderStaffId）；没有时是 senderId
    sender_name: str
    kind: str  # msgtype：text、picture、richText…
    text: str  # 文字消息的内容，去掉了前后的空白（群里 @机器人 的那一段钉钉已经去掉）；别的类型是空的
    group: bool  # 群里 @机器人 发的；False：和机器人单聊
    created_ms: int | None  # 发的时刻（毫秒时间戳）
    reply_to: str  # 回话往这里发（sessionWebhook）


class Socket(Protocol):
    """连上以后的那条连接。断了时三个方法都抛 StreamError。"""

    def recv(self, timeout: float) -> str | None:
        """下一帧；这么久没有东西来为 None。"""

    def send(self, text: str) -> None: ...

    def close(self) -> None: ...


def _said(exc: urllib.error.HTTPError) -> str:
    """钉钉拒绝时回答里的那句话（「鉴权失败」之类）；读不出来为空。"""
    try:
        answer = json.loads(exc.read().decode("utf-8"))
        return str(answer.get("message") or answer.get("code") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def open_connection(client_id: str, client_secret: str, *, timeout: float = TIMEOUT_S,
                    post: Post = dingtalk._post) -> str:
    """向钉钉要一条连接，得到要连的 WebSocket 地址（带着一次性的 ticket）。要不到抛 StreamError。"""
    body = json.dumps({
        "clientId": client_id, "clientSecret": client_secret,
        "subscriptions": [{"type": "CALLBACK", "topic": BOT_TOPIC}],
        "ua": "stream-client/1.0",
    }).encode("utf-8")
    try:
        raw = post(OPEN_URL, body, timeout)
    except urllib.error.HTTPError as exc:
        said = _said(exc)
        tail = f"（钉钉的回答：{said}）" if said else ""
        if exc.code == 401:
            raise StreamError("钉钉不认这组 Client ID 和 Client Secret：到开放平台的应用里「凭证与基础信息」重新复制"
                              + tail, fatal=True) from exc
        if exc.code in (400, 403, 404):
            raise StreamError(f"钉钉不接受这次连接（HTTP {exc.code}）：检查应用有没有加上机器人、消息接收模式是不是"
                              f"「Stream 模式」、应用有没有发布{tail}", fatal=True) from exc
        raise StreamError(f"钉钉返回了 HTTP {exc.code}{tail}") from exc
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise StreamError(f"连不上钉钉（{reason}）：检查这台电脑的网络和代理") from exc
    try:
        answer = json.loads(raw.decode("utf-8"))
        endpoint, ticket = answer["endpoint"], answer["ticket"]
    except (ValueError, KeyError, TypeError) as exc:
        raise StreamError("钉钉的回答看不懂，没有连上") from exc
    if not isinstance(endpoint, str) or not endpoint.startswith("wss://") or not isinstance(ticket, str) or not ticket:
        raise StreamError("钉钉给的连接地址看不懂，没有连上")
    return f"{endpoint}?ticket={urllib.parse.quote_plus(ticket)}"


class _WebSocket:
    """websockets 的同步连接，换成 Socket 的样子。"""

    def __init__(self, connection: Any, broken: tuple[type[BaseException], ...]) -> None:
        self._connection = connection
        self._broken = broken

    def recv(self, timeout: float) -> str | None:
        try:
            data = self._connection.recv(timeout=timeout)
        except TimeoutError:
            return None
        except self._broken as exc:
            raise StreamError(f"和钉钉的连接断了（{exc}）") from exc
        return data if isinstance(data, str) else bytes(data).decode("utf-8", "replace")

    def send(self, text: str) -> None:
        try:
            self._connection.send(text)
        except self._broken as exc:
            raise StreamError(f"和钉钉的连接断了（{exc}）") from exc

    def close(self) -> None:
        try:
            self._connection.close()
        except Exception:  # 关的时候出什么错都不要紧
            pass


def connect(url: str, *, timeout: float = TIMEOUT_S) -> Socket:
    """连上 open_connection 给的地址。先照系统的代理设置连；设了代理而它连不上时，直连再试一次。"""
    # 用到时才导入：没装 websockets 的环境里，别的功能不受影响
    try:
        from websockets.exceptions import InvalidStatus, WebSocketException
        from websockets.sync.client import connect as dial
    except ImportError as exc:
        raise StreamError("后端的环境里没有 websockets 这个包：pip install websockets", fatal=True) from exc

    def refused(exc: InvalidStatus) -> StreamError:
        # 钉钉回答了，只是不接受（ticket 过期之类）：不是路不通，重新要一条连接再来
        code = getattr(getattr(exc, "response", None), "status_code", "?")
        return StreamError(f"钉钉的消息通道没有接受这次连接（HTTP {code}）")

    broken = (OSError, TimeoutError, WebSocketException)
    try:
        return _WebSocket(dial(url, open_timeout=timeout, proxy=True), broken)
    except InvalidStatus as exc:
        raise refused(exc) from exc
    except broken as exc:
        if not urllib.request.getproxies():
            raise StreamError(f"连不上钉钉的消息通道（{exc}）：检查这台电脑的网络和代理") from exc
    try:
        return _WebSocket(dial(url, open_timeout=timeout, proxy=None), broken)
    except InvalidStatus as exc:
        raise refused(exc) from exc
    except broken as exc:
        raise StreamError(f"连不上钉钉的消息通道（{exc}）：检查这台电脑的网络和代理") from exc


def _data(frame: dict[str, Any]) -> Any:
    """一帧里的 data：又一层 JSON 字符串。空的、看不懂的为 {}。"""
    raw = frame.get("data")
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def ack(frame: dict[str, Any], data: Any) -> str:
    """对这一帧的回执：messageId 原样带回，data 又包成一层 JSON 字符串。"""
    headers = frame.get("headers")
    message_id = headers.get("messageId") if isinstance(headers, dict) else None
    return json.dumps({
        "code": 200, "headers": {"contentType": "application/json", "messageId": message_id},
        "message": "OK", "data": json.dumps(data),
    })


def bot_message(data: Any) -> BotMessage | None:
    """CALLBACK（BOT_TOPIC）里的 data → 一条消息；没有发的人、没有回话地址的不要。"""
    if not isinstance(data, dict):
        return None
    sender = data.get("senderStaffId") or data.get("senderId")
    reply_to = data.get("sessionWebhook")
    if not isinstance(sender, str) or not sender or not isinstance(reply_to, str) or not reply_to:
        return None
    kind = data.get("msgtype") if isinstance(data.get("msgtype"), str) else ""
    text = ""
    if kind == "text" and isinstance(data.get("text"), dict) and isinstance(data["text"].get("content"), str):
        text = data["text"]["content"].strip()
    try:
        created_ms = int(data["createAt"])
    except (KeyError, TypeError, ValueError):
        created_ms = None
    return BotMessage(
        msg_id=str(data.get("msgId") or ""), sender_id=sender, sender_name=str(data.get("senderNick") or ""),
        kind=kind, text=text, group=str(data.get("conversationType")) == "2", created_ms=created_ms,
        reply_to=reply_to,
    )


def reply_text(reply_to: str, text: str, *, timeout: float = TIMEOUT_S, post: Post = dingtalk._post) -> None:
    """往一条消息所在的会话回一句文字（reply_to 是那条消息的 sessionWebhook，过一阵会失效）。发不出去抛
    DingTalkError。只往钉钉自己的地址发。"""
    parts = urllib.parse.urlsplit(reply_to)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host == "dingtalk.com" or host.endswith(".dingtalk.com")):
        raise DingTalkError("这条消息带的回话地址不是钉钉的，没有回")
    dingtalk.post_text(reply_to, text, timeout=timeout, post=post)


OnMessage = Callable[[BotMessage], None]
# ("connecting" | "connected" | "failed", 原因)
OnState = Callable[[str, str | None], None]


class StreamClient:
    """一直连着钉钉收消息的线程：断了自己重连。凭据不对（StreamError.fatal）时停下，等人换一个新的来。"""

    def __init__(self, client_id: str, client_secret: str, *, on_message: OnMessage, on_state: OnState) -> None:
        self._client_id, self._client_secret = client_id, client_secret
        self._on_message, self._on_state = on_message, on_state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # 可替换（测试）：怎么要连接、怎么连上
        self.open: Callable[[str, str], str] = open_connection
        self.connect: Callable[[str], Socket] = connect

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="whack-remote-stream", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """不再收了；等线程走完，最多这么久（正在连的那一下要等它超时，线程是守护线程，不等也行）。"""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _run(self) -> None:
        failures = 0
        while not self._stop.is_set():
            self._on_state("connecting", None)
            try:
                socket = self.connect(self.open(self._client_id, self._client_secret))
            except StreamError as exc:
                logger.warning("dingtalk stream: not connected: %s", exc.detail)
                self._on_state("failed", exc.detail)
                if exc.fatal:
                    return
                self._stop.wait(_RETRY_S[min(failures, len(_RETRY_S) - 1)])
                failures += 1
                continue
            except Exception:
                logger.exception("dingtalk stream: connecting failed")
                self._on_state("failed", "连接钉钉时出错了，详情在后端日志里")
                self._stop.wait(_RETRY_S[-1])
                continue
            if self._stop.is_set():
                socket.close()
                return
            failures = 0
            logger.info("dingtalk stream: connected")
            self._on_state("connected", None)
            try:
                self._serve(socket)
            except StreamError as exc:
                logger.warning("dingtalk stream: %s", exc.detail)
            except Exception:
                logger.exception("dingtalk stream: receiving failed")
            finally:
                socket.close()
            self._stop.wait(_RETRY_S[0])

    def _serve(self, socket: Socket) -> None:
        """收到断开为止（钉钉叫换连接时正常返回，连接断了抛 StreamError）。"""
        while not self._stop.is_set():
            raw = socket.recv(_POLL_S)
            if raw is None:
                continue
            try:
                frame = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(frame, dict):
                continue
            kind = frame.get("type")
            headers = frame.get("headers")
            topic = headers.get("topic") if isinstance(headers, dict) else None
            data = _data(frame)
            if kind == "SYSTEM":
                socket.send(ack(frame, data))
                if topic == "disconnect":
                    logger.info("dingtalk stream: asked to reconnect")
                    return
            elif kind == "CALLBACK":
                # 先回执再干活：回执晚了钉钉会把同一条再发一遍
                socket.send(ack(frame, {"response": "OK"}))
                message = bot_message(data) if topic == BOT_TOPIC else None
                if message is not None:
                    try:
                        self._on_message(message)
                    except Exception:
                        logger.exception("dingtalk stream: handling a message failed")
            elif kind == "EVENT":
                socket.send(ack(frame, data))
