"""在飞书里和来财说话：和飞书的长连接怎么说话（app.clients.feishu_ws）、回话、往一个会话发消息和问名字怎么调接口
（app.clients.feishu.App）、一句话怎么认成指令和怎么做（app.services.whack.remote）、通知发到哪个会话和对话里改
通知设置的那几句话、页面用的几个接口。
这里从不真的连飞书：要连接、连上、回话、发消息、问名字那几步都换成了假的。"""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import queue
import socket
import ssl
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app.clients import feishu, feishu_ws
from app.clients.feishu import FeishuError
from app.clients.feishu_ws import CONTROL, DATA, BotMessage, Endpoint, Frame, WsClient, WsError
from app.services.whack.config import ConfigFiles
from app.services.whack.notify import PREFIX, NotifyConfig
from app.services.whack.remote import (
    COMMANDS,
    HELP,
    Command,
    Remote,
    RemoteConfig,
    RemoteUser,
    amount,
    chat_text,
    explain,
    notify_text,
    parse,
    remote_from_json,
    remote_problem,
)
from tests.test_whack_api import DOOR, ROOM_SWITCH, WhackCase
from tests.test_whack_notify import logs_on
from tests.test_whack_stake import LONG, StakeCase
from tests.whack_support import DOG, MOUSE, FakeGame, GameDetector, Spawn

SERVICE = 33554678
URL = ("wss://msg-frontier.feishu.cn/ws/v2?fpid=493&aid=552564&device_id=7000000000000000001&access_key=k"
       f"&service_id={SERVICE}&ticket=t")
MESSAGE_ID = "om_0123456789abcdef"

# 飞书送来的一条「接收消息」事件（照飞书文档里 im.message.receive_v1 的样子）
EVENT = {
    "schema": "2.0",
    "header": {"event_id": "ev-1", "event_type": "im.message.receive_v1", "create_time": "1700000000100",
               "token": "", "app_id": "cli_app", "tenant_key": "tenant"},
    "event": {
        "sender": {"sender_id": {"union_id": "on_boss", "user_id": "ou_boss", "open_id": "ou_boss"},
                   "sender_type": "user", "tenant_key": "tenant"},
        "message": {"message_id": MESSAGE_ID, "create_time": "1700000000000", "chat_id": "oc_chat", "chat_type": "p2p",
                    "message_type": "text", "content": json.dumps({"text": " 状态 "}, ensure_ascii=False)},
    },
}


def event(**message: object) -> dict:
    """EVENT，消息里的这几项换掉。"""
    changed = copy.deepcopy(EVENT)
    changed["event"]["message"].update(message)
    return changed


def packed(data: object) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def data_frame(payload: bytes, *, kind: str = "event", message_id: str = "m-1", total: int = 1, index: int = 0) -> bytes:
    """飞书送来的一帧数据。"""
    headers = [("type", kind), ("message_id", message_id), ("sum", str(total)), ("seq", str(index)), ("trace_id", "t")]
    return Frame(seq_id=7, log_id=9, service=SERVICE, method=DATA, headers=headers, payload_type="json",
                 payload=payload).encode()


def pong(config: object = None) -> bytes:
    return Frame(service=SERVICE, method=CONTROL, headers=[("type", "pong")],
                 payload=None if config is None else packed(config)).encode()


def http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(feishu.HOST, code, "x", None, io.BytesIO(body))  # type: ignore[arg-type]


def answers(*replies: bytes | BaseException):
    """假的请求：依次给出这些回答（是异常就抛），记下问了什么。"""
    asked: list[tuple[str, object, dict]] = []
    left = list(replies)

    def post(url: str, body: bytes | None, headers: dict[str, str], timeout: float) -> bytes:
        asked.append((url, None if body is None else json.loads(body), headers))
        reply = left.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    return asked, post


class FrameCase(unittest.TestCase):
    """长连接上的帧是 protobuf：对照的字节是用 google.protobuf 按同样的字段另外生成的（2026-12-19）。"""

    PING = "0800100018f681801020002a0c0a0474797065120470696e67"
    FULL = ("080110ffffffffffffffffff0118ffffffff0720012a0d0a047479706512056576656e742a110a0a6d6573736167655f6964"
            "12036d2d312a080a0373756d1201312a080a037365711201302a0d0a0874726163655f696412017432003a046a736f6e4222"
            "7b22736368656d61223a22322e30222c22e4b8ade69687223a22e78ab6e68081227d4a083230323631323139")
    HEADERS = [("type", "event"), ("message_id", "m-1"), ("sum", "1"), ("seq", "0"), ("trace_id", "t")]

    def test_written_as_protobuf_writes_them(self) -> None:
        self.assertEqual(feishu_ws.ping_frame(SERVICE).hex(), self.PING)
        full = Frame(seq_id=1, log_id=2**64 - 1, service=2**31 - 1, method=DATA, headers=list(self.HEADERS),
                     payload_encoding="", payload_type="json", payload='{"schema":"2.0","中文":"状态"}'.encode(),
                     log_id_new="20261219")
        self.assertEqual(full.encode().hex(), self.FULL)

    def test_read_back(self) -> None:
        ping = Frame.decode(bytes.fromhex(self.PING))
        self.assertEqual((ping.service, ping.method, ping.headers, ping.payload), (SERVICE, CONTROL, [("type", "ping")], None))
        full = Frame.decode(bytes.fromhex(self.FULL))
        self.assertEqual((full.seq_id, full.log_id, full.service, full.method), (1, 2**64 - 1, 2**31 - 1, DATA))
        self.assertEqual(full.headers, self.HEADERS)
        self.assertEqual((full.header("message_id"), full.header("nothing")), ("m-1", None))
        self.assertEqual((full.payload_encoding, full.payload_type, full.log_id_new), ("", "json", "20261219"))
        self.assertEqual(json.loads(full.payload), {"schema": "2.0", "中文": "状态"})
        self.assertEqual(full.encode().hex(), self.FULL)
        # 负的 int32：十个字节的补码
        self.assertEqual(Frame.decode(Frame(service=-7, method=-1).encode()).service, -7)

    def test_fields_that_are_not_known_are_kept(self) -> None:
        raw = bytes.fromhex(self.FULL) + bytes([0x50, 0x2A]) + bytes([0x5A, 0x02, 0x68, 0x69])
        self.assertEqual(Frame.decode(raw).encode(), raw)

    def test_what_is_not_a_frame(self) -> None:
        for raw in (b"\x08", b"\x2a\x05ab", b"\x0f", b"\xff" * 12, "不是帧".encode()):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                Frame.decode(raw)

    def test_the_receipt(self) -> None:
        got = Frame.decode(bytes.fromhex(self.FULL))
        back = Frame.decode(feishu_ws.receipt(got))
        self.assertEqual(back.payload, b'{"code":200}')
        self.assertEqual(back.headers, [*self.HEADERS, ("biz_rt", "0")])
        self.assertEqual((back.seq_id, back.log_id, back.service, back.method, back.payload_type, back.log_id_new),
                         (got.seq_id, got.log_id, got.service, got.method, got.payload_type, got.log_id_new))
        self.assertEqual(got.headers, self.HEADERS)  # 收到的那一帧没被改


class WsWordsCase(unittest.TestCase):
    """要连接、认消息：每一步发出去和认回来的是什么。"""

    def test_asking_for_a_connection(self) -> None:
        config = {"ReconnectCount": -1, "ReconnectInterval": 120, "ReconnectNonce": 30, "PingInterval": 90}
        asked, post = answers(packed({"code": 0, "msg": "ok", "data": {"URL": URL, "ClientConfig": config}}),
                              packed({"code": 0, "data": {"URL": URL}}),
                              packed({"code": 0, "data": {"URL": URL, "ClientConfig": {"PingInterval": 1}}}))
        self.assertEqual(feishu_ws.open_connection("cli_app", "s3cret", post=post), Endpoint(URL, SERVICE, 90.0))
        [(where, body, headers)] = asked
        self.assertEqual(where, "https://open.feishu.cn/callback/ws/endpoint")
        self.assertEqual(body, {"AppID": "cli_app", "AppSecret": "s3cret"})
        self.assertEqual(headers, {"locale": "zh"})
        # 飞书没说隔多久发一次 ping：按官方 SDK 的两分钟；说得太短的不照办
        self.assertEqual(feishu_ws.open_connection("cli_app", "s3cret", post=post).ping_s, 120.0)
        self.assertEqual(feishu_ws.open_connection("cli_app", "s3cret", post=post).ping_s, 5.0)

    def test_a_connection_that_is_not_given(self) -> None:
        def refused(code: int, msg: str) -> bytes:
            return packed({"code": code, "msg": msg, "data": {"URL": ""}})

        # 2026-12-19 用编的凭据实际问到的三种回答（都是 HTTP 200）
        for code, msg in ((1000040345, "app_id or app_secret is invalid"), (1000040346, "app_id is invalid"),
                          (1000040344, "app_id or app_secret is null")):
            with self.subTest(code=code), self.assertRaises(WsError) as caught:
                feishu_ws.open_connection("a", "b", post=answers(refused(code, msg))[1])
            self.assertTrue(caught.exception.fatal)
            self.assertIn("App ID 和 App Secret", caught.exception.detail)
            self.assertIn(msg, caught.exception.detail)
        with self.assertRaises(WsError) as caught:
            feishu_ws.open_connection("a", "b", post=answers(refused(1000040399, "something new"))[1])
        self.assertTrue(caught.exception.fatal)
        self.assertIn("something new", caught.exception.detail)
        # 飞书那边的毛病、路不通：过一会儿再试
        for reply in (refused(1000040343, "internal error"), refused(1, "system busy"), http_error(503),
                      http_error(429, b"slow down")):
            with self.subTest(reply=reply), self.assertRaises(WsError) as caught:
                feishu_ws.open_connection("a", "b", post=answers(reply)[1])
            self.assertFalse(caught.exception.fatal)
        with self.assertRaises(WsError) as caught:
            feishu_ws.open_connection("a", "b", post=answers(urllib.error.URLError("timed out"))[1])
        self.assertFalse(caught.exception.fatal)
        self.assertIn("连不上飞书（timed out）", caught.exception.detail)

    def test_an_answer_that_makes_no_sense(self) -> None:
        for raw in (b"<html>", b"[]", b"{}", b'{"code":"0","data":{"URL":"wss://x?service_id=1"}}', b'{"code":0}',
                    b'{"code":0,"data":{"URL":"https://x?service_id=1"}}', b'{"code":0,"data":{"URL":"wss://x"}}',
                    b'{"code":0,"data":{"URL":"wss://x?service_id=abc"}}', b'{"code":0,"data":[1]}'):
            with self.subTest(raw=raw), self.assertRaises(WsError) as caught:
                feishu_ws.open_connection("a", "b", post=answers(raw)[1])
            self.assertFalse(caught.exception.fatal)
            self.assertIn("看不懂", caught.exception.detail)

    def test_a_handshake_that_is_refused(self) -> None:
        many = feishu_ws.handshake_refusal(400, {"handshake-status": "514", "handshake-msg": "too many connections",
                                                 "handshake-autherrcode": "1000040350"})
        self.assertTrue(many.fatal)
        self.assertIn("长连接数到上限了", many.detail)
        self.assertIn("too many connections", many.detail)
        forbidden = feishu_ws.handshake_refusal(403, {"handshake-status": "403", "handshake-msg": "forbidden"})
        self.assertTrue(forbidden.fatal)
        # 别的：重新要一条连接再来
        expired = feishu_ws.handshake_refusal(400, {"handshake-status": "514", "handshake-msg": "ticket expired",
                                                    "handshake-autherrcode": "1000040351"})
        self.assertFalse(expired.fatal)
        self.assertIn("ticket expired", expired.detail)
        plain = feishu_ws.handshake_refusal(502, None)
        self.assertEqual((plain.fatal, plain.detail), (False, "飞书的消息通道没有接受这次连接（HTTP 502）"))

    def test_a_message_read(self) -> None:
        message = feishu_ws.bot_message(EVENT)
        self.assertEqual(message, BotMessage(msg_id=MESSAGE_ID, sender_id="ou_boss", kind="text", text="状态",
                                             group=False, created_ms=1700000000000, reply_to=MESSAGE_ID,
                                             chat_id="oc_chat"))
        # 群里 @机器人：@ 的那一段是个记号，去掉
        mentions = [{"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "打地鼠"}]
        in_group = feishu_ws.bot_message(event(chat_type="group", mentions=mentions,
                                               content=json.dumps({"text": "@_user_1 倍率  5万"}, ensure_ascii=False)))
        self.assertEqual((in_group.group, in_group.text, in_group.chat_id), (True, "倍率 5万", "oc_chat"))
        # 飞书没给会话的 ID：消息照收，只是往那个会话主动发不了
        self.assertEqual(feishu_ws.bot_message(event(chat_id=None)).chat_id, "")
        # 群里没有 @ 任何人的话不是对机器人说的
        self.assertIsNone(feishu_ws.bot_message(event(chat_type="group")))
        picture = feishu_ws.bot_message(event(message_type="image", content='{"image_key":"img_1"}'))
        self.assertEqual((picture.kind, picture.text), ("image", ""))
        self.assertEqual(feishu_ws.bot_message(event(content="不是 JSON")).text, "")
        self.assertIsNone(feishu_ws.bot_message(event(create_time="很久以前")).created_ms)
        self.assertIsNone(feishu_ws.bot_message(event(message_id="")))
        by_app = copy.deepcopy(EVENT)
        by_app["event"]["sender"]["sender_type"] = "app"
        self.assertIsNone(feishu_ws.bot_message(by_app))
        nobody = copy.deepcopy(EVENT)
        del nobody["event"]["sender"]["sender_id"]["open_id"]
        self.assertIsNone(feishu_ws.bot_message(nobody))
        other = copy.deepcopy(EVENT)
        other["header"]["event_type"] = "im.chat.updated_v1"
        self.assertIsNone(feishu_ws.bot_message(other))
        self.assertIsNone(feishu_ws.bot_message(["状态"]))
        self.assertIsNone(feishu_ws.bot_message(None))


@unittest.skipUnless(importlib.util.find_spec("websockets"), "这个环境里没有 websockets 这个包")
class WsConnectCase(unittest.TestCase):
    """连上长连接的那一步（feishu_ws.connect）：websockets 的 connect 换成假的，看交给它的是什么。"""

    def setUp(self) -> None:
        self.proxies = {"https": "http://127.0.0.1:1"}  # 系统里设着代理
        patcher = mock.patch("websockets.sync.client.connect")
        self.dial = patcher.start()
        self.addCleanup(patcher.stop)
        for patcher in (mock.patch.object(urllib.request, "getproxies", lambda: self.proxies),
                        # 从还没建过 TLS 上下文的样子开始；完了把原来留着的放回去
                        mock.patch.dict(feishu._tls, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_kept_tls_context_is_handed_over(self) -> None:
        """不给的话 websockets 每连一次新建一个 TLS 上下文：那要把系统的证书库读一遍，期间别的线程（打地鼠的
        循环、点击线程）都跑不了。代理连不上时直连再试，用的还是留着的那一个。"""
        connection = mock.Mock()
        self.dial.side_effect = [OSError("proxy down"), connection]
        link = feishu_ws.connect(URL, timeout=3.0)
        context = feishu.tls_context("wss")
        self.assertIsInstance(context, ssl.SSLContext)
        kind = feishu_ws._connection_type()
        self.assertEqual(self.dial.call_args_list, [
            mock.call(URL, open_timeout=3.0, proxy=True, ssl=context, create_connection=kind),
            mock.call(URL, open_timeout=3.0, proxy=None, ssl=context, create_connection=kind)])
        self.assertIsNot(context, feishu.tls_context())  # HTTPS 请求用的是另一个
        link.send(b"x")
        connection.send.assert_called_once_with(b"x")
        self.dial.side_effect = None
        feishu_ws.connect(URL)  # 断了再连：还是它
        self.assertIs(self.dial.call_args.kwargs["ssl"], context)

    def test_a_certificate_that_fails_has_them_read_again_for_the_next_attempt(self) -> None:
        self.dial.side_effect = [ssl.SSLCertVerificationError(1, "certificate verify failed"), mock.Mock()]
        feishu_ws.connect(URL)
        first, second = (call.kwargs["ssl"] for call in self.dial.call_args_list)
        self.assertIsNot(second, first)
        self.assertIs(feishu.tls_context("wss"), second)

    def test_the_connection_that_writes_before_it_reads_is_asked_for(self) -> None:
        self.dial.return_value = mock.Mock()
        feishu_ws.connect(URL)
        kind = self.dial.call_args.kwargs["create_connection"]
        self.assertIs(kind, feishu_ws._connection_type())
        from websockets.sync.client import ClientConnection

        self.assertTrue(issubclass(kind, ClientConnection))

    def test_no_way_through(self) -> None:
        self.dial.side_effect = OSError("refused")
        with self.assertRaises(WsError) as caught:
            feishu_ws.connect(URL)
        self.assertEqual((caught.exception.fatal, self.dial.call_count), (False, 2))  # 走代理一次，直连一次
        self.assertIn("连不上飞书的消息通道（refused）", caught.exception.detail)
        self.dial.reset_mock()
        self.proxies = {}  # 没设代理：试一次就知道了
        with self.assertRaises(WsError) as caught:
            feishu_ws.connect(URL)
        self.assertEqual((caught.exception.fatal, self.dial.call_count), (False, 1))

    def test_a_refusal_is_not_tried_again_around_the_proxy(self) -> None:
        """握手时飞书回答了、只是不接受：不是路不通，原因照回答头里说的写。"""
        from websockets.datastructures import Headers
        from websockets.exceptions import InvalidStatus
        from websockets.http11 import Response

        headers = Headers({"handshake-status": "403", "handshake-msg": "forbidden"})
        self.dial.side_effect = InvalidStatus(Response(400, "Bad Request", headers))
        with self.assertRaises(WsError) as caught:
            feishu_ws.connect(URL)
        self.assertEqual((caught.exception.fatal, self.dial.call_count), (True, 1))
        self.assertIn("forbidden", caught.exception.detail)


class _Watched:
    """套接字，记下先读还是先写。写得慢一点：读的线程要抢先的话，有的是时间。"""

    def __init__(self, sock: socket.socket, seen: list[str]) -> None:
        self._sock, self._seen = sock, seen

    def recv(self, size: int) -> bytes:
        self._seen.append("read")
        return self._sock.recv(size)

    def sendall(self, data: bytes) -> None:
        time.sleep(0.05)
        self._sock.sendall(data)
        self._seen.append("written")

    def __getattr__(self, name: str) -> object:
        return getattr(self._sock, name)


@unittest.skipUnless(importlib.util.find_spec("websockets"), "后端的环境里没有 websockets")
class WsConnectionCase(unittest.TestCase):
    """连长连接用的那种 websockets 连接（feishu_ws._connection_type）：升级请求写出去以后，收的线程才开始读。
    websockets 原来的连接一建好就有一个线程在读，请求由另一个线程写；TLS 握手刚完、服务端的会话票据到的那一刻
    两边撞上的话，请求会丢，进程也可能崩。这里用本机上一个不加密的 WebSocket 服务和一对连着的套接字来试。"""

    def unconnected(self) -> tuple[object, socket.socket]:
        """一条建好了、升级请求还没写的连接，和它的对端。"""
        from websockets.client import ClientProtocol
        from websockets.uri import parse_uri

        near, far = socket.socketpair()
        self.addCleanup(far.close)
        connection = feishu_ws._connection_type()(near, ClientProtocol(parse_uri("ws://127.0.0.1/")))
        self.addCleanup(connection.close_socket)
        return connection, far

    def test_the_request_is_written_before_anything_is_read(self) -> None:
        from websockets.sync.client import connect
        from websockets.sync.server import serve

        def quiet(connection: object) -> None:  # 连上了就等对方走
            for _ in connection:  # type: ignore[attr-defined]
                pass

        server = serve(quiet, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.socket.getsockname()[1]
        seen: list[str] = []
        began = time.monotonic()
        connection = connect(f"ws://127.0.0.1:{port}", open_timeout=5.0, create_connection=feishu_ws._connection_type(),
                             sock=_Watched(socket.create_connection(("127.0.0.1", port), timeout=5.0), seen))
        self.addCleanup(connection.close)
        self.assertEqual(seen[:2], ["written", "read"])
        self.assertLess(time.monotonic() - began, 2.0)  # 写完就读，没有干等
        connection.send(b"x")  # 连上以后照常用

    def test_giving_up_before_the_request_is_written_does_not_leave_the_reader_waiting(self) -> None:
        connection, _far = self.unconnected()
        connection.close_socket()
        connection.recv_events_thread.join(2.0)
        self.assertFalse(connection.recv_events_thread.is_alive())

    def test_a_request_that_is_never_written_does_not_keep_the_reader_waiting_for_ever(self) -> None:
        """等一阵还没写（比如 websockets 以后换了写请求的办法）：照常读，那就是 websockets 原来的做法。"""
        with mock.patch.object(feishu_ws, "_WRITTEN_S", 0.05):
            connection, far = self.unconnected()
            far.close()  # 对端走了：读的线程一开始读就知道
            connection.recv_events_thread.join(2.0)
            self.assertFalse(connection.recv_events_thread.is_alive())


TOKEN = packed({"code": 0, "msg": "ok", "tenant_access_token": "t-1", "expire": 7200})
SENT = packed({"code": 0, "msg": "success", "data": {"message_id": "om_reply"}})


class AppCase(unittest.TestCase):
    """拿着应用的凭据调开放接口：换 token、回一句话、往一个会话发一句、问一个人的名字。"""

    def test_answering(self) -> None:
        asked, post = answers(TOKEN, SENT, SENT)
        app = feishu.App("cli_app", "s3cret", post=post)
        app.reply_text(MESSAGE_ID, "开始点击了。")
        app.reply_text(MESSAGE_ID, "已停止点击。")
        self.assertEqual(asked[0], ("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                                    {"app_id": "cli_app", "app_secret": "s3cret"}, {}))
        where, body, headers = asked[1]
        self.assertEqual(where, f"https://open.feishu.cn/open-apis/im/v1/messages/{MESSAGE_ID}/reply")
        self.assertEqual(body, {"msg_type": "text", "content": '{"text": "开始点击了。"}'})  # content 又包了一层
        self.assertEqual(headers, {"Authorization": "Bearer t-1"})
        self.assertEqual(len(asked), 3)  # token 只换了一次
        self.assertEqual(json.loads(asked[2][1]["content"]), {"text": "已停止点击。"})

    def test_telling_a_chat(self) -> None:
        """主动发一句（通知走它）：发到一个会话，不是回在哪条消息下面。"""
        asked, post = answers(TOKEN, SENT, SENT)
        app = feishu.App("cli_app", "s3cret", post=post)
        app.send_text("oc_chat", "【来财】自动停止 · 第 7 场总结\n本场用时 5 分")
        app.reply_text(MESSAGE_ID, "开始点击了。")
        where, body, headers = asked[1]
        self.assertEqual(where, "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id")
        self.assertEqual(set(body), {"receive_id", "msg_type", "content"})
        self.assertEqual((body["receive_id"], body["msg_type"]), ("oc_chat", "text"))
        self.assertEqual(json.loads(body["content"]), {"text": "【来财】自动停止 · 第 7 场总结\n本场用时 5 分"})
        self.assertEqual(headers, {"Authorization": "Bearer t-1"})
        self.assertEqual(len(asked), 3)  # 和回话用的是同一个 token

    def test_what_stops_a_message(self) -> None:
        """飞书不收时说的是英文：常见的几种写成该去改哪里，原话也在。"""
        for code, msg, said in (
            (230002, "The bot can not be outside the group.", "机器人不在那个群里了"),
            (232009, "Your request specifies a chat which has already been dissolved.", "已经解散"),
            (230006, "Bot ability is not activated.", "「机器人」能力"),
            (230013, "Bot has NO availability to this user.", "可用范围"),
            (230018, "These operations are NOT allowed at current group settings.", "不让机器人发言"),
            (230035, "Send Message Permission deny.", "发不了言"),
            (230053, "The user has stopped the bot from sending messages.", "不再接收"),
            (230020, "This operation triggers the frequency limit.", "太频繁"),
            (230027, "Lack of necessary permissions.", "权限"),
            (230034, "The receive_id is invalid.", "会话的 ID"),
            (99991672, "Access denied. One of the following scopes is required: [im:message:send_as_bot].",
             "以应用的身份发消息"),
            (230001, "Your request contains an invalid request parameter.", "没有收下这条消息"),
        ):
            with self.subTest(code=code), self.assertRaises(FeishuError) as caught:
                refusal = http_error(400, packed({"code": code, "msg": msg}))
                feishu.App("cli_app", "s3cret", post=answers(TOKEN, refusal)[1]).send_text("oc_chat", "x")
            self.assertIn(said, caught.exception.detail)
            self.assertIn(msg, caught.exception.detail)
            self.assertIn(str(code), caught.exception.detail)

    def test_a_token_that_feishu_will_not_give(self) -> None:
        """2026-12-24 实际遇到的回答：凭据是对的（长连接连得上），换 token 时被飞书按平台的规定拦下。说成「凭据不对」
        会让人白改一遍凭据。"""
        barred = packed({"code": 21001, "msg": "Access denied due to platform policy. If you have questions, "
                                               "contact customer support for help."})
        for call in (lambda app: app.send_text("oc_chat", "x"), lambda app: app.reply_text(MESSAGE_ID, "x"),
                     lambda app: app.user_name("ou_boss")):
            asked, post = answers(barred)
            with self.assertRaises(FeishuError) as caught:
                call(feishu.App("cli_app", "s3cret", post=post))
            self.assertIn("飞书拒绝给这个应用发调接口用的 token", caught.exception.detail)
            self.assertNotIn("飞书不认这组", caught.exception.detail)
            self.assertIn("Access denied due to platform policy", caught.exception.detail)
            self.assertIn("21001", caught.exception.detail)
            self.assertEqual(len(asked), 1)  # 没有 token：消息那一步没去问

    def test_the_message_id_cannot_lead_elsewhere(self) -> None:
        asked, post = answers(TOKEN, SENT)
        feishu.App("cli_app", "s3cret", post=post).reply_text("om/../../x?y=1", "x")
        self.assertEqual(asked[1][0], "https://open.feishu.cn/open-apis/im/v1/messages/om%2F..%2F..%2Fx%3Fy%3D1/reply")

    def test_a_token_is_kept_until_it_is_about_to_run_out(self) -> None:
        now = [1000.0]
        asked, post = answers(TOKEN, SENT, SENT, packed({"code": 0, "tenant_access_token": "t-2", "expire": 7200}), SENT)
        app = feishu.App("cli_app", "s3cret", post=post, clock=lambda: now[0])
        app.reply_text(MESSAGE_ID, "一")
        now[0] += 6800  # 还剩六分多钟
        app.reply_text(MESSAGE_ID, "二")
        now[0] += 200  # 剩不到五分钟：换新的
        app.reply_text(MESSAGE_ID, "三")
        self.assertEqual([headers.get("Authorization") for _, _, headers in asked],
                         [None, "Bearer t-1", "Bearer t-1", None, "Bearer t-2"])

    def test_a_token_that_is_no_longer_taken_is_changed_once(self) -> None:
        # 2026-12-19 用编的 token 实际问到的回答：HTTP 400，JSON 里带着 code
        gone = http_error(400, packed({"code": 99991663, "msg": "Invalid access token for authorization."}))
        asked, post = answers(TOKEN, gone, packed({"code": 0, "tenant_access_token": "t-2", "expire": 7200}), SENT)
        feishu.App("cli_app", "s3cret", post=post).reply_text(MESSAGE_ID, "x")
        self.assertEqual([headers.get("Authorization") for _, _, headers in asked], [None, "Bearer t-1", None, "Bearer t-2"])
        # 换了还是不认：不再试，照实说
        again = http_error(400, packed({"code": 99991663, "msg": "Invalid access token for authorization."}))
        asked, post = answers(TOKEN, again, TOKEN, http_error(400, packed({"code": 99991663, "msg": "still"})))
        with self.assertRaises(FeishuError) as caught:
            feishu.App("cli_app", "s3cret", post=post).reply_text(MESSAGE_ID, "x")
        self.assertIn("99991663", caught.exception.detail)
        self.assertEqual(len(asked), 4)

    def test_what_stops_an_answer(self) -> None:
        denied = http_error(400, packed({
            "code": 99991672,
            "msg": "Access denied. One of the following scopes is required: [im:message, im:message:send_as_bot]." + "x" * 500,
        }))
        with self.assertRaises(FeishuError) as caught:
            feishu.App("cli_app", "s3cret", post=answers(TOKEN, denied)[1]).reply_text(MESSAGE_ID, "x")
        self.assertIn("以应用的身份发消息", caught.exception.detail)
        self.assertIn("im:message:send_as_bot", caught.exception.detail)
        self.assertLess(len(caught.exception.detail), 400)  # 飞书那句很长的原话只抄开头
        with self.assertRaises(FeishuError) as caught:
            feishu.App("cli_app", "s3cret", post=answers(TOKEN, packed({"code": 230001, "msg": "invalid request parameter"}))[1]
                       ).reply_text(MESSAGE_ID, "x")
        self.assertIn("没有收下这句回话", caught.exception.detail)
        self.assertIn("230001", caught.exception.detail)
        with self.assertRaises(FeishuError) as caught:  # 认得的那几种和主动发消息时说的一样
            feishu.App("cli_app", "s3cret", post=answers(TOKEN, packed({"code": 230002, "msg": "The bot can not be outside the group."}))[1]
                       ).reply_text(MESSAGE_ID, "x")
        self.assertIn("机器人不在那个群里了", caught.exception.detail)
        # 2026-12-19 用编的凭据实际问到的回答
        with self.assertRaises(FeishuError) as caught:
            feishu.App("cli_x", "y", post=answers(packed({"code": 10014, "msg": "app id not exists"}))[1]).reply_text(MESSAGE_ID, "x")
        self.assertIn("飞书不认这组 App ID 和 App Secret", caught.exception.detail)
        self.assertIn("app id not exists", caught.exception.detail)
        for reply, said in ((urllib.error.URLError("timed out"), "连不上飞书（timed out）"),
                            (http_error(502, b"<html>"), "HTTP 502"), (b"{}", "看不懂"), (b"<html>", "看不懂"),
                            (b"[]", "看不懂")):
            with self.subTest(said=said), self.assertRaises(FeishuError) as caught:
                feishu.App("cli_app", "s3cret", post=answers(reply)[1]).reply_text(MESSAGE_ID, "x")
            self.assertIn(said, caught.exception.detail)

    def test_asking_for_a_name(self) -> None:
        asked, post = answers(TOKEN, packed({"code": 0, "data": {"user": {"open_id": "ou_boss", "name": " 老板 "}}}),
                              packed({"code": 0, "data": {"user": {"open_id": "ou_boss"}}}),
                              http_error(400, packed({"code": 41050, "msg": "no user authority error"})))
        app = feishu.App("cli_app", "s3cret", post=post)
        self.assertEqual(app.user_name("ou_boss"), "老板")
        where, body, headers = asked[1]
        self.assertEqual(where, "https://open.feishu.cn/open-apis/contact/v3/users/ou_boss?user_id_type=open_id")
        self.assertEqual((body, headers), (None, {"Authorization": "Bearer t-1"}))  # 没有请求体：GET
        self.assertEqual(app.user_name("ou_boss"), "")  # 飞书没给名字
        with self.assertRaises(FeishuError) as caught:
            app.user_name("ou_boss")
        self.assertIn("no user authority error", caught.exception.detail)


class FakeSocket:
    """假的连接：frames 里的东西挨个被收走；收到 WsError 就抛它（断了）。发出去的帧记在 sent 里。"""

    def __init__(self, *frames: bytes | WsError) -> None:
        self.incoming: queue.Queue[bytes | WsError] = queue.Queue()
        for one in frames:
            self.incoming.put(one)
        self.sent: list[Frame] = []
        self.closed = threading.Event()

    def recv(self, timeout: float) -> bytes | None:
        try:
            item = self.incoming.get(timeout=min(timeout, 0.02))
        except queue.Empty:
            return None
        if isinstance(item, WsError):
            raise item
        return item

    def send(self, data: bytes) -> None:
        self.sent.append(Frame.decode(data))

    def close(self) -> None:
        self.closed.set()

    @property
    def pings(self) -> list[Frame]:
        return [frame for frame in self.sent if frame.method == CONTROL]

    @property
    def receipts(self) -> list[Frame]:
        return [frame for frame in self.sent if frame.method == DATA]


def wait_until(check, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return bool(check())


class WsClientCase(unittest.TestCase):
    """一直连着的那个线程：发的心跳、回的回执、交出去的消息，断了、凭据不对时怎么办。"""

    def setUp(self) -> None:
        patcher = mock.patch.object(feishu_ws, "_RETRY_S", (0.02, 0.02, 0.02, 0.02))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.messages: list[BotMessage] = []
        self.states: list[tuple[str, str | None]] = []
        self.opened: list[tuple[str, str]] = []
        self.sockets: list[FakeSocket] = []
        self.client = WsClient("cli_app", "s3cret", on_message=self.messages.append,
                               on_state=lambda state, error: self.states.append((state, error)))
        self.addCleanup(self.client.stop)
        self.ready: list[int] = []  # 每备一次记一个：那时已经要过几次连接
        self.client.warm_up = lambda: self.ready.append(len(self.opened))

    def serve(self, *sockets: FakeSocket | WsError, ping_s: float = 120.0) -> None:
        """要连接时依次给出这些；用完了以后的每一次都连不上（不致命）。"""
        ready = list(sockets)

        def open_connection(app_id: str, app_secret: str) -> Endpoint:
            self.opened.append((app_id, app_secret))
            return Endpoint(URL, SERVICE, ping_s)

        def connect(url: str):
            self.assertEqual(url, URL)
            item = ready.pop(0) if ready else WsError("没有了")
            if isinstance(item, WsError):
                raise item
            self.sockets.append(item)
            return item

        self.client.open, self.client.connect = open_connection, connect
        self.client.start()

    def test_a_message_is_acknowledged_and_handed_over(self) -> None:
        other = copy.deepcopy(EVENT)
        other["header"]["event_type"] = "im.chat.updated_v1"
        socket = FakeSocket(pong(), data_frame(packed(EVENT), message_id="m-2"),
                            data_frame(packed({"x": 1}), kind="card", message_id="m-3"), b"\xff\xff",
                            data_frame(b"not json", message_id="m-4"), data_frame(packed(other), message_id="m-5"))
        self.serve(socket)
        self.assertTrue(wait_until(lambda: len(socket.receipts) == 3))
        self.assertEqual(self.opened[0], ("cli_app", "s3cret"))
        self.assertEqual(self.states[:2], [("connecting", None), ("connected", None)])
        # 连上就先发一帧心跳
        first = socket.sent[0]
        self.assertEqual((first.method, first.service, first.headers), (CONTROL, SERVICE, [("type", "ping")]))
        # 事件都回执（卡片回调不回）：同一帧送回去，内容换成 code 200
        self.assertEqual([frame.header("message_id") for frame in socket.receipts], ["m-2", "m-4", "m-5"])
        receipt = socket.receipts[0]
        self.assertEqual((receipt.payload, receipt.header("biz_rt"), receipt.header("type")), (b'{"code":200}', "0", "event"))
        self.assertEqual((receipt.seq_id, receipt.log_id, receipt.service), (7, 9, SERVICE))
        # 只有发给机器人的消息交出去
        self.assertEqual([(message.sender_id, message.text) for message in self.messages], [("ou_boss", "状态")])

    def test_a_message_that_comes_in_pieces(self) -> None:
        whole = packed(event(content=json.dumps({"text": "倍率 5万"}, ensure_ascii=False)))
        cut = [whole[:40], whole[40:200], whole[200:]]
        socket = FakeSocket(data_frame(cut[2], message_id="m-1", total=3, index=2),
                            data_frame(cut[0], message_id="m-1", total=3, index=0),
                            data_frame(packed(EVENT), message_id="m-2"),  # 中间夹着另一条
                            data_frame(cut[1], message_id="m-1", total=3, index=1),
                            data_frame(cut[1], message_id="m-9", total=3, index=7))  # 不像话的：不要
        self.serve(socket)
        self.assertTrue(wait_until(lambda: len(self.messages) == 2))
        self.assertEqual([message.text for message in self.messages], ["状态", "倍率 5万"])
        time.sleep(0.1)
        self.assertEqual([frame.header("message_id") for frame in socket.receipts], ["m-2", "m-1"])  # 收齐了才回执，只回一次

    def test_pings_go_on_and_the_pace_is_what_feishu_says(self) -> None:
        socket = FakeSocket()
        self.serve(socket, ping_s=0.05)
        self.assertTrue(wait_until(lambda: len(socket.pings) >= 4))
        self.assertEqual(socket.receipts, [])
        # 飞书在 pong 里说了新的间隔：照新的来
        socket.incoming.put(pong({"ReconnectCount": -1, "ReconnectInterval": 120, "ReconnectNonce": 30, "PingInterval": 300}))
        time.sleep(0.3)
        count = len(socket.pings)
        time.sleep(0.4)
        self.assertEqual(len(socket.pings), count)

    def test_a_dropped_connection_is_made_again(self) -> None:
        first, second = FakeSocket(WsError("和飞书的连接断了")), FakeSocket(data_frame(packed(EVENT)))
        self.serve(WsError("连不上飞书"), first, second)
        self.assertTrue(wait_until(lambda: len(self.messages) == 1))
        self.assertEqual(self.states[:3], [("connecting", None), ("failed", "连不上飞书"), ("connecting", None)])
        self.assertTrue(first.closed.is_set())
        self.assertEqual(len(self.opened), 3)  # 每次都重新要一条连接

    def test_ready_to_connect_before_the_first_attempt(self) -> None:
        """头一回用时别的线程得等一下的东西（TLS 上下文之类）线程一开起来就备好，只备一次：这时连不上也一样，
        不留到后来连上的那一刻。"""
        self.serve(WsError("连不上飞书"), WsError("连不上飞书"), FakeSocket())
        self.assertTrue(wait_until(lambda: self.states[-1:] == [("connected", None)]))
        self.assertEqual((self.ready, len(self.opened)), ([0], 3))

    def test_what_cannot_be_made_ready_does_not_stop_the_connecting(self) -> None:
        self.client.warm_up = mock.Mock(side_effect=RuntimeError("boom"))
        with logs_on(), self.assertLogs("feishu.ws", level="ERROR"):
            self.serve(FakeSocket())
            self.assertTrue(wait_until(lambda: self.states[-1:] == [("connected", None)]))

    def test_the_things_made_ready(self) -> None:
        with mock.patch.dict(feishu._tls, clear=True):
            feishu_ws.warm_up()
            self.assertEqual(set(feishu._tls), {"https", "wss"})

    def test_wrong_credentials_are_not_tried_again(self) -> None:
        self.serve(WsError("飞书不认这组 App ID 和 App Secret", fatal=True), FakeSocket())
        self.assertTrue(wait_until(lambda: ("failed", "飞书不认这组 App ID 和 App Secret") in self.states))
        time.sleep(0.15)
        self.assertEqual((len(self.opened), self.sockets), (1, []))

    def test_a_handler_that_fails_does_not_end_it(self) -> None:
        def explode(message: BotMessage) -> None:
            self.messages.append(message)
            raise RuntimeError("boom")

        self.client._on_message = explode
        socket = FakeSocket(data_frame(packed(EVENT), message_id="m-1"), data_frame(packed(EVENT), message_id="m-2"))
        self.serve(socket)
        self.assertTrue(wait_until(lambda: len(self.messages) == 2))
        self.assertEqual(len(socket.receipts), 2)

    def test_stopping(self) -> None:
        socket = FakeSocket()
        self.serve(socket)
        self.assertTrue(wait_until(lambda: self.states[-1:] == [("connected", None)]))
        self.client.stop()
        self.assertTrue(socket.closed.is_set())
        self.assertFalse(self.client._thread.is_alive())
        self.assertEqual(len(self.opened), 1)


class ParseCase(unittest.TestCase):
    def test_what_each_sentence_means(self) -> None:
        flows = ["换房间", "倍率加一档"]
        for text, command in {
            "状态": Command("status"), " 进度 ": Command("status"), "帮助": Command("help"), "HELP": Command("help"),
            "": Command("help"), "？": Command("help"),
            "开始": Command("start"), "点击": Command("start"), "开始点击": Command("start"),
            "停止": Command("stop"), "停": Command("stop"), "急停": Command("estop"),
            "连接": Command("connect"), "断开": Command("disconnect"),
            "动作": Command("flows"), "停止动作": Command("cancel"),
            "换房间": Command("flow", "换房间"), "动作 换房间": Command("flow", "换房间"),
            "执行  换房间": Command("flow", "换房间"), "动作 没有的": Command("flow", "没有的"),
            "倍率加一档": Command("flow", "倍率加一档"),  # 动作的名字先于「倍率 …」
            "倍率 5万": Command("stake", 50_000), "倍率5万": Command("stake", 50_000), "倍率 50,000": Command("stake", 50_000),
            "倍率：20w": Command("stake", 200_000), "倍率 1千": Command("stake", 1_000), "倍率 1K": Command("stake", 1_000),
            "倍率 123": Command("stake", 123),  # 是不是能用的档位由做的时候说
            "倍率": Command("bad_amount"), "倍率 很大": Command("bad_amount"), "倍率 1.5": Command("bad_amount"),
            "大怪倍率 20万": Command("config_stake", ("stake_boss", 200_000)),
            "小怪倍率 1000": Command("config_stake", ("stake_low", 1_000)),
            "平时倍率1000": Command("config_stake", ("stake_low", 1_000)),
            "龙头倍率 100": Command("config_stake", ("stake_dragon", 100)),
            "大怪倍率 多少": Command("bad_amount"),
            "自动倍率 开": Command("stake_auto", True), "自动倍率关": Command("stake_auto", False),
            "自动倍率": Command("unknown", "自动倍率"),
            "通知": Command("notify"), "通知设置": Command("notify"),
            "通知 开": Command("notify_on", True), "通知开": Command("notify_on", True), "打开通知": Command("notify_on", True),
            "通知 关": Command("notify_on", False), "通知 OFF": Command("notify_on", False),
            "关闭通知": Command("notify_on", False),
            "测试通知": Command("notify_test"), "通知 测试": Command("notify_test"), "通知测试": Command("notify_test"),
            "通知 一下": Command("unknown", "通知 一下"),
            "盈亏提醒 300": Command("notify_boss_net", 300), "盈亏提醒300": Command("notify_boss_net", 300),
            "大怪盈亏提醒 1千": Command("notify_boss_net", 1_000), "盈亏提醒 0": Command("notify_boss_net", 0),
            "盈亏提醒 关": Command("notify_boss_net", 0), "盈亏提醒 关闭": Command("notify_boss_net", 0),
            "盈亏提醒 200万": Command("notify_boss_net", 2_000_000),  # 太大的由做的时候说
            "盈亏提醒": Command("bad_threshold"), "盈亏提醒 开": Command("bad_threshold"),
            "盈亏提醒 1.5": Command("bad_threshold"),
            "停止通知 开": Command("notify_kind", ("on_stop", True)), "停止通知关": Command("notify_kind", ("on_stop", False)),
            "自动停止通知 关": Command("notify_kind", ("on_stop", False)),
            "出错通知 开": Command("notify_kind", ("on_error", True)), "错误通知 关": Command("notify_kind", ("on_error", False)),
            "停止通知": Command("unknown", "停止通知"), "出错通知 也许": Command("unknown", "出错通知 也许"),
            "帮我看看": Command("unknown", "帮我看看"), "换 房间": Command("unknown", "换 房间"),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse(text, flows), command)

    def test_the_built_in_words_come_before_an_action_of_the_same_name(self) -> None:
        self.assertEqual(parse("停止", ["停止", "急停"]), Command("stop"))
        self.assertEqual(parse("急停", ["停止", "急停"]), Command("estop"))
        self.assertEqual(parse("动作 停止", ["停止"]), Command("flow", "停止"))
        self.assertEqual(parse("通知", ["通知", "测试通知"]), Command("notify"))
        self.assertEqual(parse("测试通知", ["通知", "测试通知"]), Command("notify_test"))
        # 「通知 …」「盈亏提醒 …」那几种排在动作的名字后面
        self.assertEqual(parse("通知 开", ["通知 开"]), Command("flow", "通知 开"))

    def test_no_sentence_about_notices_starts_or_stops_the_tapping(self) -> None:
        """「停止通知 关」「开始通知」里有「停止」「开始」：这两个词要整句才算数。"""
        for text in ("停止通知 关", "停止通知", "停止 通知", "开始通知", "开始 通知", "通知 开始", "通知 停止"):
            with self.subTest(text=text):
                self.assertNotIn(parse(text).kind, ("start", "stop", "estop", "connect", "disconnect"))

    def test_every_command_listed_is_understood_as_it_is_written(self) -> None:
        """指令表里写的每个例子，照抄着发过去都认得：表和认话的地方没有对不上的。"""
        flows = ["换房间"]
        for spec in COMMANDS:
            with self.subTest(usage=spec.usage):
                understood, meaning = explain(parse(spec.usage, flows), flows)
                self.assertTrue(understood, meaning)
                self.assertIn(f"{spec.usage} —— {spec.what}", HELP)
        self.assertEqual(len(HELP.split("\n")), len(COMMANDS) + 1)

    def test_what_a_sentence_would_do(self) -> None:
        flows = ["换房间"]
        for text, answer in {
            "开始": (True, "开始点击"), "急停": (True, "急停：马上停下并断开设备"),
            "换房间": (True, "执行动作「换房间」"), "动作 回大厅": (False, "没有叫「回大厅」的动作"),
            "倍率 5万": (True, "把游戏里的倍率调到 50,000（点击进行中调不了）"),
            "倍率 123": (False, "倍率只能是 100、1,000、10,000、50,000、100,000、200,000"),
            "大怪倍率 20万": (True, "把大怪倍率改成 200,000（自动倍率用的档位）"),
            "龙头倍率 7": (False, "倍率只能是 100、1,000、10,000、50,000、100,000、200,000"),
            "自动倍率 关": (True, "关掉自动倍率"),
            "倍率 很大": (False, "没看懂倍率是多少：写成「倍率 5万」或「倍率 50000」这样"),
            "通知": (True, "回一段通知的设置：开没开、发到哪个会话、哪几种会发"),
            "通知 开": (True, "打开通知，之后发到说这句话的会话"), "通知 关": (True, "关掉通知：之后什么都不发"),
            "测试通知": (True, "往通知的会话发一条测试消息"),
            "盈亏提醒 300": (True, "大怪盈亏每多赚或多亏 300 提醒一次"), "盈亏提醒 关": (True, "关掉大怪盈亏提醒"),
            "盈亏提醒 200万": (False, "每多少提醒一次要是 1 到 1,000,000 之间的整数（「盈亏提醒 关」关掉）"),
            "盈亏提醒 很多": (False, "没看懂每多少提醒一次：写成「盈亏提醒 300」这样，「盈亏提醒 关」关掉"),
            "停止通知 开": (True, "自动停止后发本场总结"), "停止通知 关": (True, "自动停止后不发总结"),
            "出错通知 开": (True, "点击中出错、设备断开时发一条"), "出错通知 关": (True, "点击中出错、设备断开时不发"),
            "今天天气怎么样": (False, "没看懂这一句"),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(explain(parse(text, flows), flows), answer)

    def test_amounts(self) -> None:
        for text, value in {"5万": 50_000, "0.5万": 5_000, "20W": 200_000, "1千": 1_000, "100": 100, " 到 1万": 10_000,
                            "50，000": 50_000, "1.5": None, "0.00001万": None, "": None, "万": None, "-100": None,
                            "5万5": None}.items():
            with self.subTest(text=text):
                self.assertEqual(amount(text), value)


BOSS = RemoteUser("ou_boss", "老板")
ON = RemoteConfig(enabled=True, app_id="cli_app", app_secret="s3cret", users=(BOSS,))


class RemoteConfigCase(unittest.TestCase):
    def test_off_and_empty_at_first(self) -> None:
        config = RemoteConfig()
        self.assertEqual((config.enabled, config.ready, config.users), (False, False, ()))
        self.assertFalse(config.allows("ou_boss"))
        self.assertTrue(ON.ready and ON.allows("ou_boss") and not ON.allows("someone"))
        self.assertFalse(RemoteConfig(app_id="a", app_secret="b").ready)  # 填了凭据但没开

    def test_what_can_be_saved(self) -> None:
        self.assertIsNone(remote_problem(RemoteConfig()))
        self.assertIsNone(remote_problem(ON))
        self.assertIsNone(remote_problem(RemoteConfig(app_id="cli_app")))  # 没开：填一半也行
        self.assertIn("先填", remote_problem(RemoteConfig(enabled=True, app_id="cli_app")))
        self.assertIn("App ID", remote_problem(RemoteConfig(app_id="cli app")))
        self.assertIn("App Secret", remote_problem(RemoteConfig(app_secret="s" * 201)))
        self.assertIn("重复", remote_problem(RemoteConfig(users=(BOSS, RemoteUser("ou_boss", "又一个")))))
        self.assertIn("ID", remote_problem(RemoteConfig(users=(RemoteUser(""),))))
        self.assertIn("最多", remote_problem(RemoteConfig(users=tuple(RemoteUser(str(i)) for i in range(21)))))

    def test_read_from_a_file_leniently(self) -> None:
        self.assertEqual(remote_from_json(None), RemoteConfig())
        self.assertEqual(remote_from_json([1]), RemoteConfig())
        read = remote_from_json({"enabled": True, "app_id": " cli_app\n", "app_secret": "s3cret", "more": 1,
                                 "users": [{"id": " ou_boss ", "name": "老板"}, {"name": "没有 id"}, "x", {"id": 5}]})
        self.assertEqual(read, ON)
        self.assertEqual(remote_from_json(ON.to_json()), ON)
        # 开着却没有凭据、名单有重复：整份不要，机器人就是关着
        self.assertEqual(remote_from_json({"enabled": True}), RemoteConfig())
        self.assertEqual(remote_from_json({"enabled": "yes", "app_id": "a", "app_secret": "b"}),
                         RemoteConfig(app_id="a", app_secret="b"))
        self.assertEqual(remote_from_json({"users": [{"id": "a"}, {"id": "a"}]}), RemoteConfig())


class FakeLink:
    def __init__(self, app_id: str, app_secret: str, on_message, on_state) -> None:
        self.credentials = (app_id, app_secret)
        self.on_message, self.on_state = on_message, on_state
        self.stopped = False

    def stop(self, timeout: float = 5.0) -> None:
        self.stopped = True


class Links:
    """假的「连飞书」：记下开过的每一条连接。"""

    def __init__(self) -> None:
        self.opened: list[FakeLink] = []

    def __call__(self, app_id: str, app_secret: str, on_message, on_state) -> FakeLink:
        link = FakeLink(app_id, app_secret, on_message, on_state)
        self.opened.append(link)
        return link


class Replies:
    """假的回话：记下回的每一句；fail 不为空时回的时候抛它。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail: str | None = None

    def __call__(self, reply_to: str, text: str) -> None:
        self.sent.append((reply_to, text))
        if self.fail is not None:
            raise FeishuError(self.fail)

    def wait(self, count: int = 1, timeout: float = 10.0) -> list[str]:
        wait_until(lambda: len(self.sent) >= count, timeout)
        return [text for _, text in self.sent]


class Names:
    """假的「问名字」：known 里有的给名字，没有的问不到；记下问过谁。"""

    def __init__(self, known: dict[str, str] | None = None) -> None:
        self.known = known or {}
        self.asked: list[str] = []

    def __call__(self, sender_id: str) -> str:
        self.asked.append(sender_id)
        if sender_id not in self.known:
            raise FeishuError("查不到这个人的名字")
        return self.known[sender_id]


def said(text: str, *, sender: str = "ou_boss", kind: str = "text", msg_id: str = "", age: float = 0.0,
         chat: str = "", group: bool = False) -> BotMessage:
    """一条发给机器人的消息。chat：在哪个会话里发的（空着：消息里没带会话的 ID，通知的会话不会跟着它定）。"""
    return BotMessage(msg_id=msg_id, sender_id=sender, kind=kind, text=text, group=group,
                      created_ms=round((time.time() - age) * 1000), reply_to=MESSAGE_ID, chat_id=chat)


class Idle:
    """什么都不做的引擎：只看设置、连接那一部分时用。"""

    flows: list = []

    def brief(self) -> str:
        return "没有连接设备"


class RemoteLinkCase(unittest.TestCase):
    """设置存在哪、什么时候连飞书、连接的状态。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 remote ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"
        self.remote = self.make()

    def make(self) -> Remote:
        remote = Remote(ConfigFiles(self.directory), Idle())
        remote.open_link = self.links = Links()
        remote.reply = self.replies = Replies()
        remote.name_of = self.names = Names()
        self.addCleanup(remote.close)
        return remote

    def test_off_until_switched_on(self) -> None:
        self.remote.start()
        self.assertEqual(self.links.opened, [])
        self.assertEqual(self.remote.status()["link"]["state"], "off")
        self.remote.set_config(RemoteConfig(app_id="cli_app", app_secret="s3cret"))  # 填了没开
        self.assertEqual(self.links.opened, [])
        self.remote.set_config(ON)
        [link] = self.links.opened
        self.assertEqual(link.credentials, ("cli_app", "s3cret"))
        self.assertEqual(self.remote.status()["link"]["state"], "connecting")
        link.on_state("connected", None)
        self.assertEqual(self.remote.status()["link"]["state"], "connected")
        link.on_state("failed", "和飞书的连接断了")
        link = self.remote.status()["link"]
        self.assertEqual((link["state"], link["error"]), ("failed", "和飞书的连接断了"))

    def test_kept_in_its_own_file_and_read_at_the_next_start(self) -> None:
        with logs_on(), self.assertLogs("whack.remote", level="INFO") as logs:
            self.remote.set_config(ON)
        self.assertNotIn("s3cret", "\n".join(logs.output))  # App Secret 不进日志
        self.assertEqual(json.loads((self.directory / "remote.json").read_text(encoding="utf-8")), ON.to_json())
        self.assertFalse((self.directory / "config.json").exists())
        again = self.make()
        self.assertEqual(again.config, ON)
        self.assertEqual(self.links.opened, [])  # 建出来还不连
        again.start()
        self.assertEqual(len(self.links.opened), 1)

    def test_a_new_connection_only_when_the_switch_or_the_app_changes(self) -> None:
        self.remote.set_config(ON)
        [first] = self.links.opened
        first.on_state("connected", None)
        someone = RemoteUser("ou_wang", "小王")
        self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_app", app_secret="s3cret", users=(BOSS, someone)))
        self.assertEqual((len(self.links.opened), first.stopped), (1, False))  # 只改了名单：连接不动
        self.assertEqual(self.remote.status()["link"]["state"], "connected")
        self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_app", app_secret="another", users=(BOSS,)))
        self.assertTrue(first.stopped)
        second = self.links.opened[1]
        self.assertEqual(second.credentials, ("cli_app", "another"))
        first.on_state("failed", "旧连接晚到的一句")  # 不算
        self.assertEqual(self.remote.status()["link"]["state"], "connecting")
        self.remote.set_config(RemoteConfig(app_id="cli_app", app_secret="another", users=(BOSS,)))  # 关掉
        self.assertTrue(second.stopped)
        self.assertEqual((len(self.links.opened), self.remote.status()["link"]["state"]), (2, "off"))

    def test_connecting_again_when_asked(self) -> None:
        self.remote.reconnect()  # 关着：什么都不做
        self.assertEqual(self.links.opened, [])
        self.remote.set_config(ON)
        [first] = self.links.opened
        first.on_state("failed", "飞书不认这组 App ID 和 App Secret")
        self.remote.reconnect()
        self.assertTrue(first.stopped)
        self.assertEqual(len(self.links.opened), 2)
        link = self.remote.status()["link"]
        self.assertEqual((link["state"], link["error"]), ("connecting", None))

    def test_settings_that_cannot_be_written_change_nothing(self) -> None:
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        self.directory.write_text("这里是个文件，建不了目录", encoding="utf-8")
        with self.assertRaises(OSError):
            self.remote.set_config(ON)
        self.assertEqual(self.remote.config, RemoteConfig())
        self.assertEqual(self.links.opened, [])

    def test_closing_stops_listening(self) -> None:
        self.remote.set_config(ON)
        self.remote.close()
        self.assertTrue(self.links.opened[0].stopped)
        self.assertEqual(self.remote.status()["link"]["state"], "off")


class RemoteCase(WhackCase):
    """指令到了引擎那里：谁的才做，做了什么，回了什么。"""

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.engine.remote
        self.remote.open_link = self.links = Links()
        self.remote.reply = self.replies = Replies()
        self.remote.name_of = self.names = Names({"ou_wang": "小王"})
        self.remote.set_config(ON)

    def plug(self, game: FakeGame) -> None:
        """有一台能连的设备（还没连）。"""
        def open_device(serial):
            game.open()
            return game, "fake phone"

        self.engine.open_device = open_device
        self.engine.load_detector = lambda path: GameDetector(game)
        self.addCleanup(game.close)

    def tell(self, text: str, **more) -> str:
        return self.remote.handle(said(text, **more))

    def test_only_the_allowed_are_obeyed(self) -> None:
        self.plug(FakeGame(script=[]))
        reply = self.tell("连接", sender="ou_wang")
        self.assertIn("还没有允许你", reply)
        self.assertIn("「来财飞书」页", reply)
        self.assertEqual(self.status()["state"], "idle")  # 什么都没做
        status = self.remote.status()
        self.assertEqual((status["pending"]["id"], status["pending"]["name"]), ("ou_wang", "小王"))
        self.assertEqual(status["recent"], [])  # 他说了什么不记
        # 页面上点了「允许」：名单里有他了，待允许的那一条也没了
        users = [BOSS.to_json(), {"id": "ou_wang", "name": "小王"}]
        response = self.client.put("/api/whack/remote", json={"users": users})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["pending"])
        self.assertTrue(self.tell("连接", sender="ou_wang").startswith("设备连上了。"))
        self.assertEqual(self.status()["state"], "connected")

    def test_names_are_asked_of_feishu_and_remembered(self) -> None:
        """飞书的消息里没有名字：名单上记着的不问，别的问一次记住；问不到的就用 ID，过一阵才再问。"""
        self.tell("帮助")
        self.assertEqual(self.names.asked, [])  # 名单上记着名字
        self.assertEqual(self.remote.status()["recent"][0]["name"], "老板")
        self.tell("帮助", sender="ou_wang")
        self.tell("帮助", sender="ou_wang")
        self.assertEqual(self.names.asked, ["ou_wang"])
        # 问不到名字（应用没有那个权限）：照样能允许，只是显示的是 ID
        self.tell("帮助", sender="ou_li")
        self.tell("帮助", sender="ou_li")
        self.assertEqual(self.names.asked, ["ou_wang", "ou_li"])
        pending = self.remote.status()["pending"]
        self.assertEqual((pending["id"], pending["name"]), ("ou_li", ""))
        self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_app", app_secret="s3cret",
                                            users=(BOSS, RemoteUser("ou_li"), RemoteUser("ou_wang"))))
        self.tell("帮助", sender="ou_li")
        self.assertEqual(self.remote.status()["recent"][0]["name"], "ou_li")
        # 允许的时候没记下名字、后来问到了的：用问到的
        self.tell("帮助", sender="ou_wang")
        self.assertEqual(self.remote.status()["recent"][0]["name"], "小王")
        self.assertEqual(self.names.asked, ["ou_wang", "ou_li"])
        # 问名字出了别的错也不碍事
        self.remote.name_of = mock.Mock(side_effect=RuntimeError("boom"))
        self.assertIn("还没有允许你", self.tell("帮助", sender="ou_zhao"))

    def test_nobody_is_allowed_at_first(self) -> None:
        self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_app", app_secret="s3cret"))
        self.assertIn("还没有允许你", self.tell("状态"))

    def test_an_order_that_came_late_is_not_carried_out(self) -> None:
        self.plug(FakeGame(script=[]))
        reply = self.tell("连接", age=600)
        self.assertEqual(reply, "这条指令是 10 分钟前发的，隔得太久，没有执行；还要做的话再发一次。")
        self.assertEqual(self.status()["state"], "idle")
        self.assertTrue(self.tell("连接", age=60).startswith("设备连上了。"))

    def test_only_words(self) -> None:
        self.assertEqual(self.tell("", kind="picture"), "只认文字指令。发「帮助」看有哪些。")
        self.assertEqual(self.tell("帮助"), HELP)
        self.assertEqual(self.tell("今天天气怎么样"), "没看懂「今天天气怎么样」。发「帮助」看有哪些指令。")

    def test_connecting_tapping_and_stopping(self) -> None:
        self.assertEqual(self.tell("状态"), "没有连接设备")
        self.assertEqual(self.tell("开始"), "没做成：请先连接设备")
        game = FakeGame(script=[Spawn(0.3, 0, MOUSE, 2), Spawn(0.5, 9, DOG, 999, lifetime=LONG)])
        self.plug(game)
        self.fast()
        self.assertEqual(self.tell("连接").split("\n")[:2], ["设备连上了。", "设备连着，没在点击"])
        self.wait_for(lambda status: status["frame"] is not None)
        self.assertEqual(self.tell("停止"), "本来就没在点击。")
        self.assertEqual(self.tell("开始"), "开始点击了。")
        self.assertEqual(self.tell("开始"), "没做成：已经在点击了")
        self.wait_for(lambda status: status["session"]["killed"] == 1)
        lines = self.tell("状态").split("\n")
        self.assertEqual(lines[0], "正在点击")
        self.assertRegex(lines[1], r"^已经点了 \d+ 秒，[\d,]+ 下$")
        self.assertEqual(lines[-1], "设备 fake phone")
        self.assertEqual(self.tell("停止"), "已停止点击。")
        status = self.status()
        self.assertEqual((status["state"], status["session"]), ("connected", None))
        lines = self.tell("状态").split("\n")
        self.assertEqual(lines[0], "设备连着，没在点击")
        self.assertRegex(lines[1], r"^上一次点了 \d+ 秒，[\d,]+ 下$")
        self.assertEqual(self.tell("急停"), "已急停：点击停了，设备断开了。要再用先发「连接」。")
        self.assertEqual(self.status()["state"], "idle")
        self.assertEqual(self.tell("断开"), "设备已断开。")
        recent = self.remote.status()["recent"]
        self.assertEqual((recent[0]["name"], recent[0]["text"], recent[0]["reply"]), ("老板", "断开", "设备已断开。"))
        self.assertEqual(self.names.asked, [])
        self.assertEqual((recent[1]["text"], recent[1]["reply"]), ("急停", "已急停：点击停了，设备断开了。要再用先发「连接」。"))
        self.assertEqual(recent[-1]["text"], "状态")  # 最新的在前
        for _ in range(30):
            self.tell("帮助")
        self.assertEqual(len(self.remote.status()["recent"]), 20)  # 只留最近的

    def test_an_action_by_its_name_and_the_word_when_it_is_done(self) -> None:
        self.assertEqual(self.tell("动作"), "还没有建动作：在电脑上打开「来财动作」页去建。")
        game = FakeGame(script=[Spawn(0.2, 0, MOUSE, 999, lifetime=30)], door=DOOR, next_room=[])
        self.put_flows([ROOM_SWITCH])
        self.connect(game)
        self.assertEqual(self.tell("动作"), "有这些动作（发名字就执行）：\n换房间")
        self.assertEqual(self.tell("动作 回大厅"), "没有叫「回大厅」的动作，有这些：换房间。")
        # 走一遍真的路：收消息的线程交进来，另一个线程做，做完再回一句
        self.remote.receive(said("换房间", msg_id="msg-1"))
        self.remote.receive(said("换房间", msg_id="msg-1"))  # 飞书把同一条又发了一遍
        replies = self.replies.wait(2)
        self.assertEqual(replies[0], "开始执行动作「换房间」，做完告诉你。")
        self.assertRegex(replies[1], r"^动作「换房间」做完了（[\d.]+ 秒）。$")
        self.assertEqual(self.replies.sent[0][0], MESSAGE_ID)
        self.assertEqual(game.rooms, 1)
        time.sleep(0.3)
        self.assertEqual(len(self.replies.sent), 2)  # 重发的那一条没有再做
        self.assertEqual(len(self.status()["flow_runs"]), 1)

    def test_an_action_that_is_stopped(self) -> None:
        slow = {**ROOM_SWITCH, "id": "slow", "name": "慢慢等", "leaves_board": False,
                "steps": [{"kind": "wait", "ms": 5000}]}
        self.put_flows([slow])
        self.connect(FakeGame(script=[]))
        self.assertEqual(self.tell("停止动作"), "没有正在执行的动作。")
        self.remote.receive(said("慢慢等", msg_id="a"))
        self.assertEqual(self.replies.wait(1), ["开始执行动作「慢慢等」，做完告诉你。"])
        self.wait_for(lambda status: status["flow"] is not None and status["flow"]["status"] == "running")
        self.remote.receive(said("慢慢等", msg_id="b"))  # 它还在做
        self.remote.receive(said("停止动作", msg_id="c"))
        replies = self.replies.wait(4)
        self.assertEqual(replies[1], "没做成：动作「慢慢等」正在执行，请等它结束或先停止它")
        self.assertEqual(replies[2], "已让动作「慢慢等」停下。")
        self.assertEqual(replies[3], "动作「慢慢等」没做完：手动停止")

    def test_an_answer_that_cannot_go_does_not_get_in_the_way(self) -> None:
        self.assertIsNone(self.remote.status()["unsent"])
        self.replies.fail = "应用没有发消息的权限"
        self.plug(FakeGame(script=[]))
        self.remote.receive(said("连接", msg_id="a"))
        self.wait_for(lambda status: status["state"] == "connected")
        self.remote.receive(said("断开", msg_id="b"))
        self.wait_for(lambda status: status["state"] == "idle")
        self.assertEqual(len(self.replies.wait(2)), 2)  # 两句都试着回了，回不出去也照做下一条
        # 页面上看得到：指令照做了，只是回话没发出去
        self.assertTrue(wait_until(lambda: self.remote.status()["unsent"] is not None))
        unsent = self.client.get("/api/whack/remote").json()["unsent"]
        self.assertEqual(unsent["error"], "应用没有发消息的权限")
        self.assertRegex(unsent["at"], r"^\d{4}-\d\d-\d\dT")
        # 之后回成了一句：那条提醒就没了
        self.replies.fail = None
        self.remote.receive(said("帮助", msg_id="c"))
        self.assertEqual(len(self.replies.wait(3)), 3)
        self.assertTrue(wait_until(lambda: self.remote.status()["unsent"] is None))


P2P = "oc_boss_p2p"  # 老板和机器人的单聊
GROUP = "oc_team_group"  # 机器人所在的一个群
NOTE = "\n\n之后来财的通知也发到这个会话（发「通知」看都发什么，「通知 关」关掉）。"
KINDS = ("自动停止后的本场总结：发（「停止通知 关」改）\n点击中出错、设备断开：发（「出错通知 关」改）\n"
         "大怪盈亏提醒：关着（「盈亏提醒 300」打开）")


class NotifyWordsCase(unittest.TestCase):
    """通知的设置怎么说给人听。"""

    def test_the_chat_in_words(self) -> None:
        self.assertEqual(chat_text(NotifyConfig(chat_id=P2P, chat_by="老板")), "和「老板」的单聊")
        self.assertEqual(chat_text(NotifyConfig(chat_id=GROUP, chat_group=True, chat_by="老板")), "「老板」定的一个群")
        self.assertEqual(chat_text(NotifyConfig(chat_id=P2P)), "和机器人的单聊")
        self.assertEqual(chat_text(NotifyConfig(chat_id=GROUP, chat_group=True)), "一个群")

    def test_the_settings_in_words(self) -> None:
        here = NotifyConfig(chat_id=P2P, chat_by="老板")
        self.assertEqual(notify_text(here, P2P), "通知开着，发到这个会话。\n" + KINDS)
        self.assertEqual(notify_text(here, GROUP).split("\n")[0],
                         "通知开着，发到另一个会话（和「老板」的单聊）。要改到这里，在这里发「通知 开」。")
        self.assertEqual(notify_text(NotifyConfig(), P2P).split("\n")[0], "通知开着，还没定发到哪个会话。发「通知 开」定在这里。")
        off = NotifyConfig(enabled=False, chat_id=P2P, on_stop=False, on_error=False, boss_net_threshold=1500)
        self.assertEqual(notify_text(off, P2P).split("\n"), [
            "通知关着，什么都不发。发「通知 开」打开。",
            "自动停止后的本场总结：不发（「停止通知 开」改）",
            "点击中出错、设备断开：不发（「出错通知 开」改）",
            "大怪盈亏提醒：每多赚或多亏 1,500 提醒一次（「盈亏提醒 关」关掉）",
        ])


class RemoteNotifyCase(WhackCase):
    """通知和指令是同一个机器人、同一个对话：通知发到哪个会话、哪几种要发，都是在飞书里对它说的。"""

    def setUp(self) -> None:
        super().setUp()
        self.remote, self.notify = self.engine.remote, self.engine.notify
        self.remote.open_link = self.links = Links()
        self.remote.reply = self.replies = Replies()
        self.remote.send = self.told = Replies()  # 机器人主动发的：(发到哪个会话, 文字)
        self.remote.name_of = self.names = Names({"ou_wang": "小王"})
        self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_app", app_secret="s3cret",
                                            users=(BOSS, RemoteUser("ou_li"))))

    def tell(self, text: str, **more) -> str:
        return self.remote.handle(said(text, **{"chat": P2P, **more}))

    def test_the_first_chat_an_allowed_person_writes_from_gets_the_notices(self) -> None:
        self.assertEqual(self.notify.config, NotifyConfig())
        # 名单外的人、隔了太久才到的、不是文字的：不算数，会话也不跟着定
        self.assertIn("还没有允许你", self.tell("状态", sender="ou_wang", chat="oc_wang"))
        self.assertIn("隔得太久", self.tell("状态", age=600))
        self.assertIn("只认文字指令", self.tell("", kind="image"))
        self.assertEqual(self.notify.config, NotifyConfig())
        with logs_on(), self.assertLogs("whack", level="INFO") as logs:
            self.assertEqual(self.tell("状态"), "没有连接设备" + NOTE)
        self.assertIn("飞书机器人：通知的会话定在 老板 发指令的这个单聊", "\n".join(logs.output))
        self.assertEqual(self.notify.config, NotifyConfig(chat_id=P2P, chat_by="老板"))
        self.assertEqual(self.remote.status()["recent"][0]["reply"], "没有连接设备")  # 页面上只留第一行
        # 定了以后不再提，别的会话来的指令也不动它
        self.assertEqual(self.tell("状态"), "没有连接设备")
        self.assertEqual(self.tell("状态", chat=GROUP, group=True), "没有连接设备")
        self.assertEqual(self.notify.config.chat_id, P2P)
        # 重启以后还在
        saved = json.loads((self.temp / "whack" / "notify.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["chat_id"], saved["chat_group"], saved["chat_by"]), (P2P, False, "老板"))

    def test_the_first_sentence_may_itself_be_about_the_notices(self) -> None:
        """第一句就是「通知」「通知 关」：回答自己说了发到哪里，不再多一句。"""
        self.assertEqual(self.tell("通知"), "通知开着，发到这个会话。\n" + KINDS)
        self.assertEqual(self.notify.config.chat_id, P2P)
        self.notify.forget_chat()
        self.assertEqual(self.tell("通知 关"), "通知关掉了，之后什么都不发。要再开，发「通知 开」。")
        self.assertEqual((self.notify.config.enabled, self.notify.config.chat_id), (False, P2P))
        # 关着的时候，别的会话来的指令不会把它定过去，也不提
        self.notify.forget_chat()
        self.assertEqual(self.tell("状态", chat=GROUP, group=True), "没有连接设备")
        self.assertEqual(self.notify.config, NotifyConfig(enabled=False))

    def test_a_message_without_a_chat_changes_nothing(self) -> None:
        self.assertEqual(self.tell("状态", chat=""), "没有连接设备")
        self.assertEqual(self.tell("通知 开", chat=""), "没做成：这条消息里没有会话的 ID，定不了通知发到哪里。")
        self.assertEqual(self.notify.config, NotifyConfig())
        self.assertEqual(self.tell("通知", chat="").split("\n")[0], "通知开着，还没定发到哪个会话。发「通知 开」定在这里。")

    def test_someone_whose_name_is_not_known_is_told_by_the_id(self) -> None:
        self.tell("帮助", sender="ou_li")
        self.assertEqual(self.notify.config, NotifyConfig(chat_id=P2P, chat_by="ou_li"))
        self.assertEqual(self.tell("通知", chat=GROUP).split("\n")[0],
                         "通知开着，发到另一个会话（和「ou_li」的单聊）。要改到这里，在这里发「通知 开」。")

    def test_switching_on_brings_them_here(self) -> None:
        self.tell("帮助")
        self.assertEqual(self.tell("通知 开", chat=GROUP, group=True), "通知打开了，之后发到这个会话。\n" + KINDS)
        self.assertEqual(self.notify.config, NotifyConfig(chat_id=GROUP, chat_group=True, chat_by="老板"))
        self.assertEqual(self.tell("通知").split("\n")[0],
                         "通知开着，发到另一个会话（「老板」定的一个群）。要改到这里，在这里发「通知 开」。")
        self.assertEqual(self.tell("通知", chat=GROUP, group=True).split("\n")[0], "通知开着，发到这个会话。")
        self.assertEqual(self.tell("通知 关"), "通知关掉了，之后什么都不发。要再开，发「通知 开」。")
        self.assertEqual((self.notify.config.enabled, self.notify.config.chat_id), (False, GROUP))  # 关了不动会话
        self.assertEqual(self.tell("通知").split("\n")[0], "通知关着，什么都不发。发「通知 开」打开。")
        self.assertEqual(self.tell("打开通知").split("\n")[0], "通知打开了，之后发到这个会话。")
        self.assertEqual(self.notify.config, NotifyConfig(chat_id=P2P, chat_by="老板"))

    def test_what_is_told_and_how_often(self) -> None:
        self.tell("帮助")
        self.assertEqual(self.tell("盈亏提醒 300"), "改好了：大怪盈亏每多赚或多亏 300 提醒一次。")
        self.assertEqual(self.tell("停止通知 关"), "改好了：自动停止后不发总结。")
        self.assertEqual(self.tell("出错通知 关"), "改好了：点击中出错、设备断开时不发。")
        self.assertEqual(self.notify.config, NotifyConfig(chat_id=P2P, chat_by="老板", on_stop=False, on_error=False,
                                                          boss_net_threshold=300))
        self.assertEqual(self.tell("通知").split("\n")[1:], [
            "自动停止后的本场总结：不发（「停止通知 开」改）",
            "点击中出错、设备断开：不发（「出错通知 开」改）",
            "大怪盈亏提醒：每多赚或多亏 300 提醒一次（「盈亏提醒 关」关掉）",
        ])
        self.assertEqual(self.tell("停止通知 开"), "改好了：自动停止后发本场总结。")
        self.assertEqual(self.tell("出错通知 开"), "改好了：点击中出错、设备断开时发一条。")
        self.assertEqual(self.tell("盈亏提醒 关"), "大怪盈亏提醒关掉了。")
        self.assertEqual(self.tell("大怪盈亏提醒 1千"), "改好了：大怪盈亏每多赚或多亏 1,000 提醒一次。")
        self.assertEqual(self.notify.config, NotifyConfig(chat_id=P2P, chat_by="老板", boss_net_threshold=1_000))
        # 看不懂的、太大的：不改
        self.assertEqual(self.tell("盈亏提醒 很多"), "没看懂每多少提醒一次。写成「盈亏提醒 300」这样；「盈亏提醒 关」关掉。")
        self.assertEqual(self.tell("盈亏提醒 200万"),
                         "没做成：每多少提醒一次要是 1 到 1,000,000 之间的整数（「盈亏提醒 关」关掉）。")
        self.assertEqual(self.notify.config.boss_net_threshold, 1_000)
        # 通知关着时照样能改，只是提一句
        self.tell("通知 关")
        self.assertEqual(self.tell("盈亏提醒 500"),
                         "改好了：大怪盈亏每多赚或多亏 500 提醒一次。（通知现在关着，发「通知 开」打开才会发）")
        self.assertEqual(self.notify.config.boss_net_threshold, 500)
        recent = self.remote.status()["recent"][0]
        self.assertEqual((recent["name"], recent["text"]), ("老板", "盈亏提醒 500"))

    def test_notices_go_out_through_this_robot_to_that_chat(self) -> None:
        """引擎那头排一条通知：由收指令的这个机器人发到定下的会话，带着「【来财】」。机器人关了就不发。"""
        self.assertFalse(self.notify.post("stop", "自动停止 · 第 1 场总结"))  # 还没定发到哪个会话
        self.tell("帮助")
        self.assertTrue(self.notify.post("stop", "自动停止 · 第 1 场总结"))
        self.assertEqual(self.told.wait(1), [PREFIX + "自动停止 · 第 1 场总结"])
        self.assertEqual(self.told.sent[0][0], P2P)
        self.assertEqual(self.replies.sent, [])  # 不是回在哪条消息下面
        self.assertTrue(wait_until(lambda: self.notify.last is not None))
        body = self.client.get("/api/whack/remote").json()
        self.assertEqual(body["notify"]["chat"], {"group": False, "by": "老板"})
        self.assertEqual((body["notified"]["kind"], body["notified"]["ok"]), ("stop", True))
        # 页面上把机器人关了：通知也不发了
        response = self.client.put("/api/whack/remote", json={"enabled": False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(self.notify.post("stop", "自动停止 · 第 2 场总结"))
        self.assertFails(self.client.post("/api/whack/remote/notify/test"), 422, "VALIDATION_ERROR")
        time.sleep(0.2)
        self.assertEqual(len(self.told.sent), 1)
        self.assertEqual(self.notify.config.chat_id, P2P)  # 关了不忘会话：再打开接着发
        self.client.put("/api/whack/remote", json={"enabled": True})
        self.assertTrue(self.notify.post("error", "点击中出错，已经停下：设备断开了"))
        self.assertEqual(self.told.wait(2)[1], PREFIX + "点击中出错，已经停下：设备断开了")

    def test_a_test_notice(self) -> None:
        self.tell("帮助")
        self.assertEqual(self.tell("测试通知"), "测试通知发出去了，发到这个会话。")
        [(chat_id, text)] = self.told.sent
        self.assertEqual(chat_id, P2P)
        self.assertTrue(text.startswith("【来财】测试消息"))
        self.assertEqual(self.tell("通知 测试", chat=GROUP, group=True), "测试通知发出去了，发到和「老板」的单聊。")
        self.assertEqual([chat_id for chat_id, _ in self.told.sent], [P2P, P2P])
        self.told.fail = "机器人不在那个群里了"
        self.assertEqual(self.tell("测试通知"), "测试通知没发出去：机器人不在那个群里了")
        self.told.fail = None
        self.tell("通知 关")
        self.assertEqual(self.tell("测试通知"), "通知现在关着，先发「通知 开」。")
        self.assertEqual(len(self.told.sent), 3)
        # 页面上的按钮走的是同一条路
        self.tell("通知 开")
        response = self.client.post("/api/whack/remote/notify/test")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.told.sent[-1][0], P2P)

    def test_another_app_does_not_inherit_the_chat(self) -> None:
        """会话是原来那个机器人的：换了一个应用，新的机器人发不进去。不再往那里发，等新的机器人收到第一条指令。"""
        self.tell("帮助")
        config = self.remote.config
        self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_app", app_secret="another", users=config.users))
        self.assertEqual(self.notify.config.chat_id, P2P)  # 只换了 App Secret：还是那个机器人
        with logs_on(), self.assertLogs("whack", level="INFO") as logs:
            self.remote.set_config(RemoteConfig(enabled=True, app_id="cli_other", app_secret="another",
                                                users=config.users))
        self.assertIn("换了一个飞书应用", "\n".join(logs.output))
        self.assertEqual(self.notify.config, NotifyConfig())
        self.assertFalse(self.notify.post("stop", "停了"))
        self.assertEqual(self.tell("状态", chat="oc_new"), "没有连接设备" + NOTE)
        self.assertEqual(self.notify.config.chat_id, "oc_new")

    def test_settings_that_cannot_be_written_are_said_and_change_nothing(self) -> None:
        self.notify._files.save_notify = mock.Mock(side_effect=OSError("disk full"))  # type: ignore[method-assign]
        self.assertEqual(self.tell("状态"), "没有连接设备")  # 会话没记下来：指令照做，下一条再记
        self.assertEqual(self.tell("通知 开"), "没做成：通知的设置没存下，详情在后端日志里。")
        self.assertEqual(self.tell("盈亏提醒 300"), "没做成：通知的设置没存下，详情在后端日志里。")
        self.assertEqual(self.notify.config, NotifyConfig())

    def test_saving_the_robot_does_not_keep_the_loop_waiting_for_the_disk(self) -> None:
        """循环的线程每排一条通知都要问一句机器人开没开着：存机器人设置的人卡在磁盘上的时候，这一问照样马上回来。"""
        self.tell("帮助")
        files = self.remote._files
        writing, go_on = threading.Event(), threading.Event()
        write = files.save_remote

        def slow(data: dict) -> None:
            writing.set()
            go_on.wait(3.0)
            write(data)

        files.save_remote = slow  # type: ignore[method-assign]
        users = (BOSS, RemoteUser("ou_li"), RemoteUser("ou_wang", "小王"))
        changed = RemoteConfig(enabled=True, app_id="cli_app", app_secret="s3cret", users=users)
        saver = threading.Thread(target=self.remote.set_config, args=(changed,))
        saver.start()
        self.addCleanup(saver.join, 5.0)
        self.addCleanup(go_on.set)
        self.assertTrue(writing.wait(2.0))
        started = time.monotonic()
        self.assertTrue(self.notify.post("stop", "停了"))
        self.assertLess(time.monotonic() - started, 0.5)
        go_on.set()
        saver.join(5.0)
        self.assertEqual(self.remote.config, changed)


class RemoteStakeCase(StakeCase):
    """倍率的几种指令：游戏里的那一档，和自动倍率用的那几档（参数）。"""

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.engine.remote
        self.remote.open_link = Links()
        self.remote.reply = self.replies = Replies()
        self.remote.name_of = Names()
        self.remote.set_config(ON)

    def tell(self, text: str) -> str:
        return self.remote.handle(said(text))

    def test_the_stake_of_the_game(self) -> None:
        self.assertEqual(self.tell("倍率 1万"), "没做成：请先连接设备")
        game = self.game([Spawn(0.5, 9, DOG, 999, lifetime=LONG)])
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        self.assertEqual(self.tell("倍率 123"), "倍率只能是 100、1,000、10,000、50,000、100,000、200,000。")
        self.assertIn("没看懂倍率是多少", self.tell("倍率 很大"))
        self.remote.receive(said("倍率 1万", msg_id="a"))
        replies = self.replies.wait(2)
        self.assertEqual(replies, ["正在把游戏里的倍率调到 10,000，调好告诉你。", "游戏里的倍率调到 10,000 了。"])
        self.assertEqual(game.table.stake, 10_000)
        lines = self.tell("状态").split("\n")
        self.assertIn("游戏里的倍率 10,000，自动倍率关着", lines)
        self.assertTrue(any(line.startswith("余额 ") for line in lines), lines)
        # 点击中：不能直接调，说了该怎么办
        self.fast()
        self.begin()
        self.assertIn("点击进行中不能直接调游戏里的倍率", self.tell("倍率 100"))
        time.sleep(0.3)
        self.assertEqual(game.table.stake, 10_000)

    def test_the_stakes_that_the_automatic_stake_uses(self) -> None:
        self.assertEqual(self.tell("大怪倍率 1万"),
                         "大怪倍率改成了 10,000。（自动倍率现在关着，这一档暂时用不上；发「自动倍率 开」打开）")
        self.assertEqual(self.engine.config.stake_boss, 10_000)
        self.assertEqual(self.tell("自动倍率 开"), "自动倍率打开了。")
        self.assertEqual(self.tell("小怪倍率 1000"), "小怪倍率改成了 1,000。")
        self.assertEqual(self.tell("龙头倍率 1千"), "龙头倍率改成了 1,000。")
        config = self.client.get("/api/whack/config").json()["config"]
        self.assertEqual((config["stake_auto"], config["stake_low"], config["stake_boss"], config["stake_dragon"]),
                         (True, 1_000, 10_000, 1_000))
        # 参数那边不让存的，这边也不让
        self.assertTrue(self.tell("大怪倍率 100").startswith("没做成："))
        self.assertTrue(self.tell("小怪倍率 123").startswith("没做成："))
        self.assertEqual(self.engine.config.stake_boss, 10_000)
        self.assertEqual(self.tell("自动倍率 关"), "自动倍率关掉了。")
        self.assertFalse(self.engine.config.stake_auto)


class RemoteApiCase(WhackCase):
    def setUp(self) -> None:
        super().setUp()
        self.engine.remote.open_link = self.links = Links()

    def test_off_at_first(self) -> None:
        body = self.client.get("/api/whack/remote").json()
        self.assertEqual(body["remote"], {"enabled": False, "app_id": "", "app_secret": "", "users": []})
        self.assertEqual((body["link"]["state"], body["link"]["error"], body["pending"], body["recent"], body["unsent"]),
                         ("off", None, None, [], None))
        self.assertEqual([(spec["group"], spec["usage"], spec["what"]) for spec in body["commands"]],
                         [(spec.group, spec.usage, spec.what) for spec in COMMANDS])
        self.assertEqual([spec["group"] for spec in body["commands"]][-6:], ["通知"] * 6)

    def test_trying_a_sentence_does_nothing(self) -> None:
        self.put_flows([ROOM_SWITCH])
        self.assertEqual(self.client.post("/api/whack/remote/try", json={"text": " 换房间 "}).json(),
                         {"ok": True, "understood": True, "meaning": "执行动作「换房间」"})
        self.assertEqual(self.client.post("/api/whack/remote/try", json={"text": "开始"}).json()["meaning"], "开始点击")
        answer = self.client.post("/api/whack/remote/try", json={"text": "帮我看看"}).json()
        self.assertEqual((answer["understood"], answer["meaning"]), (False, "没看懂这一句"))
        self.assertFails(self.client.post("/api/whack/remote/try", json={"text": "开" * 201}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.post("/api/whack/remote/try", json={}), 422, "VALIDATION_ERROR")
        status = self.status()
        self.assertEqual((status["state"], status["session"], status["flow_runs"]), ("idle", None, []))  # 只认不做
        self.assertEqual(self.client.get("/api/whack/remote").json()["recent"], [])

    def test_saved_and_kept_apart_from_the_tunables(self) -> None:
        response = self.client.put("/api/whack/remote", json={"app_id": " cli_app ", "app_secret": "s3cret\n"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["remote"], {"enabled": False, "app_id": "cli_app", "app_secret": "s3cret",
                                                     "users": []})
        self.assertEqual(self.links.opened, [])
        # 只传要改的；打开了就去连
        body = self.client.put("/api/whack/remote", json={"enabled": True, "users": [{"id": " ou_boss ", "name": " 老板 "}]}).json()
        self.assertEqual(body["remote"], ON.to_json())
        self.assertEqual(body["link"]["state"], "connecting")
        self.assertEqual(self.links.opened[0].credentials, ("cli_app", "s3cret"))
        self.links.opened[0].on_state("connected", None)
        self.assertEqual(self.client.get("/api/whack/remote").json()["link"]["state"], "connected")
        # 恢复默认参数不动它；参数里也没有它
        reset = self.client.delete("/api/whack/config")
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertNotIn("app_secret", reset.json()["config"])
        self.assertEqual(self.client.get("/api/whack/remote").json()["remote"], ON.to_json())
        saved = json.loads((self.temp / "whack" / "remote.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, ON.to_json())

    def test_what_cannot_be_saved(self) -> None:
        for body in ({"enabled": True}, {"app_id": "cli app"}, {"app_secret": "s" * 201},
                     {"users": [{"id": "a"}, {"id": "a"}]}, {"users": [{"id": ""}]}, {"users": [{"name": "没有 id"}]},
                     {"users": [{"id": str(i)} for i in range(21)]}, {"enabled": "maybe"}, {"secret": "x"},
                     {"users": [{"id": "a", "role": "admin"}]}):
            with self.subTest(body=body):
                self.assertFails(self.client.put("/api/whack/remote", json=body), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/whack/remote").json()["remote"]["users"], [])
        self.assertEqual(self.links.opened, [])

    def test_connecting_again(self) -> None:
        self.assertEqual(self.client.post("/api/whack/remote/reconnect").json()["link"]["state"], "off")
        self.client.put("/api/whack/remote", json={"enabled": True, "app_id": "cli_app", "app_secret": "s3cret"})
        self.links.opened[0].on_state("failed", "飞书不认这组 App ID 和 App Secret")
        self.assertEqual(self.client.get("/api/whack/remote").json()["link"]["error"],
                         "飞书不认这组 App ID 和 App Secret")
        body = self.client.post("/api/whack/remote/reconnect").json()
        self.assertEqual((body["link"]["state"], body["link"]["error"], len(self.links.opened)), ("connecting", None, 2))

    def test_the_backend_going_down_stops_listening(self) -> None:
        self.client.put("/api/whack/remote", json={"enabled": True, "app_id": "cli_app", "app_secret": "s3cret"})
        [link] = self.links.opened
        self.engine.close()
        self.assertTrue(link.stopped)
