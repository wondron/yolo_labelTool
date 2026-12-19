"""用钉钉给打地鼠发指令：和钉钉的连接怎么说话（app.clients.dingtalk_stream）、一句话怎么认成指令和怎么做
（app.services.whack.remote）、页面用的两个接口。这里从不真的连钉钉：要连接、连上、回话那几步都换成了假的。"""

from __future__ import annotations

import io
import json
import queue
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from app.clients import dingtalk_stream
from app.clients.dingtalk import DingTalkError
from app.clients.dingtalk_stream import BOT_TOPIC, BotMessage, StreamClient, StreamError
from app.services.whack.config import ConfigFiles
from app.services.whack.remote import (
    COMMANDS,
    HELP,
    Command,
    Remote,
    RemoteConfig,
    RemoteUser,
    amount,
    explain,
    parse,
    remote_from_json,
    remote_problem,
)
from tests.test_whack_api import DOOR, ROOM_SWITCH, WhackCase
from tests.test_whack_notify import logs_on
from tests.test_whack_stake import LONG, StakeCase
from tests.whack_support import DOG, MOUSE, FakeGame, GameDetector, Spawn

ENDPOINT = "wss://wss-open-connection.dingtalk.com:443/connect"
SESSION = "https://oapi.dingtalk.com/robot/sendBySession?session=0123456789abcdef"
OK = b'{"errcode":0,"errmsg":"ok"}'

# 钉钉发来的一条机器人消息里的 data（照官方 SDK 认的那些字段）
BOT_DATA = {
    "conversationId": "cidABC==", "chatbotCorpId": "dingcorp", "chatbotUserId": "$:LWCP_v1:$bot", "msgId": "msg-1",
    "senderNick": "老板", "isAdmin": True, "senderStaffId": "manager42", "sessionWebhookExpiredTime": 1700005400000,
    "createAt": 1700000000000, "senderCorpId": "dingcorp", "conversationType": "1", "senderId": "$:LWCP_v1:$sender",
    "sessionWebhook": SESSION, "text": {"content": " 状态 "}, "robotCode": "dingrobot", "msgtype": "text",
}


def frame(kind: str, topic: str, data: object, message_id: str = "m-1") -> str:
    return json.dumps({"specVersion": "1.0", "type": kind,
                       "headers": {"appId": "app", "connectionId": "c", "contentType": "application/json",
                                   "messageId": message_id, "time": "1700000000000", "topic": topic},
                       "data": json.dumps(data)})


def http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(dingtalk_stream.OPEN_URL, code, "x", None, io.BytesIO(body))  # type: ignore[arg-type]


class StreamWordsCase(unittest.TestCase):
    """要连接、认消息、回执、回话：每一步发出去和认回来的是什么。"""

    def test_asking_for_a_connection(self) -> None:
        asked: list[tuple[str, dict]] = []

        def post(url: str, body: bytes, timeout: float) -> bytes:
            asked.append((url, json.loads(body)))
            return json.dumps({"endpoint": ENDPOINT, "ticket": "t+k/=1"}).encode()

        url = dingtalk_stream.open_connection("dingapp", "s3cret", post=post)
        self.assertEqual(url, ENDPOINT + "?ticket=t%2Bk%2F%3D1")
        [(where, body)] = asked
        self.assertEqual(where, "https://api.dingtalk.com/v1.0/gateway/connections/open")
        self.assertEqual((body["clientId"], body["clientSecret"]), ("dingapp", "s3cret"))
        self.assertEqual(body["subscriptions"], [{"type": "CALLBACK", "topic": "/v1.0/im/bot/messages/get"}])
        self.assertNotIn("localIp", body)  # 官方 SDK 会带上本机地址；不是必须的，不往外说

    def test_a_connection_that_is_not_given(self) -> None:
        def refuses(error: BaseException):
            def post(url: str, body: bytes, timeout: float) -> bytes:
                raise error
            return post

        # 2026-12-18 用编的凭据实际问到的回答
        said = '{"requestid":"01A2","code":"authFailed","message":"鉴权失败"}'.encode()
        with self.assertRaises(StreamError) as caught:
            dingtalk_stream.open_connection("a", "b", post=refuses(http_error(401, said)))
        self.assertTrue(caught.exception.fatal)
        self.assertIn("Client ID 和 Client Secret", caught.exception.detail)
        self.assertIn("鉴权失败", caught.exception.detail)
        with self.assertRaises(StreamError) as caught:
            dingtalk_stream.open_connection("a", "b", post=refuses(http_error(403, b"not json")))
        self.assertTrue(caught.exception.fatal)
        self.assertIn("HTTP 403", caught.exception.detail)
        # 钉钉那边的毛病、路不通：过一会儿再试
        for code in (429, 503):
            with self.subTest(code=code), self.assertRaises(StreamError) as caught:
                dingtalk_stream.open_connection("a", "b", post=refuses(http_error(code)))
            self.assertFalse(caught.exception.fatal)
        with self.assertRaises(StreamError) as caught:
            dingtalk_stream.open_connection("a", "b", post=refuses(urllib.error.URLError("timed out")))
        self.assertFalse(caught.exception.fatal)
        self.assertIn("连不上钉钉（timed out）", caught.exception.detail)

    def test_an_answer_that_makes_no_sense(self) -> None:
        for raw in (b"<html>", b"[]", b'{"endpoint":"wss://x"}', b'{"endpoint":"https://x","ticket":"t"}',
                    b'{"endpoint":"wss://x","ticket":""}'):
            with self.subTest(raw=raw), self.assertRaises(StreamError) as caught:
                dingtalk_stream.open_connection("a", "b", post=lambda url, body, timeout, raw=raw: raw)
            self.assertFalse(caught.exception.fatal)

    def test_a_message_read(self) -> None:
        message = dingtalk_stream.bot_message(BOT_DATA)
        self.assertEqual(message, BotMessage(msg_id="msg-1", sender_id="manager42", sender_name="老板", kind="text",
                                             text="状态", group=False, created_ms=1700000000000, reply_to=SESSION))
        in_group = dingtalk_stream.bot_message({**BOT_DATA, "conversationType": "2", "text": {"content": " 开始"}})
        self.assertEqual((in_group.group, in_group.text), (True, "开始"))
        # 不是组织里的人：没有 senderStaffId，按 senderId 认
        outsider = dingtalk_stream.bot_message({key: value for key, value in BOT_DATA.items() if key != "senderStaffId"})
        self.assertEqual(outsider.sender_id, "$:LWCP_v1:$sender")
        picture = dingtalk_stream.bot_message({**BOT_DATA, "msgtype": "picture", "content": {"downloadCode": "x"}})
        self.assertEqual((picture.kind, picture.text), ("picture", ""))
        self.assertIsNone(dingtalk_stream.bot_message({**BOT_DATA, "sessionWebhook": ""}))
        self.assertIsNone(dingtalk_stream.bot_message({"text": {"content": "开始"}}))
        self.assertIsNone(dingtalk_stream.bot_message(["开始"]))

    def test_the_receipt(self) -> None:
        receipt = json.loads(dingtalk_stream.ack(json.loads(frame("CALLBACK", BOT_TOPIC, {}, "m-9")), {"response": "OK"}))
        self.assertEqual(receipt["code"], 200)
        self.assertEqual(receipt["headers"], {"contentType": "application/json", "messageId": "m-9"})
        self.assertEqual(json.loads(receipt["data"]), {"response": "OK"})  # data 又包了一层

    def test_answering(self) -> None:
        sent: list[tuple[str, dict]] = []

        def post(url: str, body: bytes, timeout: float) -> bytes:
            sent.append((url, json.loads(body)))
            return OK

        dingtalk_stream.reply_text(SESSION, "开始点击了。", post=post)
        self.assertEqual(sent, [(SESSION, {"msgtype": "text", "text": {"content": "开始点击了。"}})])
        # 只往钉钉自己的地址回
        for elsewhere in ("https://example.com/robot/sendBySession?session=1", "http://oapi.dingtalk.com/x",
                          "https://oapi.dingtalk.com.example.com/x", "https://notdingtalk.com/x", ""):
            with self.subTest(url=elsewhere), self.assertRaises(DingTalkError):
                dingtalk_stream.reply_text(elsewhere, "x", post=post)
        self.assertEqual(len(sent), 1)
        with self.assertRaises(DingTalkError) as caught:
            dingtalk_stream.reply_text(SESSION, "x", post=lambda url, body, timeout: b'{"errcode":300001,"errmsg":"session expired"}')
        self.assertIn("session expired", caught.exception.detail)


class FakeSocket:
    """假的连接：frames 里的东西挨个被收走；收到 StreamError 就抛它（断了）。"""

    def __init__(self, *frames: str | StreamError) -> None:
        self.incoming: queue.Queue[str | StreamError] = queue.Queue()
        for one in frames:
            self.incoming.put(one)
        self.sent: list[dict] = []
        self.closed = threading.Event()

    def recv(self, timeout: float) -> str | None:
        try:
            item = self.incoming.get(timeout=min(timeout, 0.02))
        except queue.Empty:
            return None
        if isinstance(item, StreamError):
            raise item
        return item

    def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    def close(self) -> None:
        self.closed.set()


def wait_until(check, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return bool(check())


class StreamClientCase(unittest.TestCase):
    """一直连着的那个线程：收到的回执、交出去的消息，断了、被叫换连接、凭据不对时怎么办。"""

    def setUp(self) -> None:
        patcher = mock.patch.object(dingtalk_stream, "_RETRY_S", (0.02, 0.02, 0.02, 0.02))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.messages: list[BotMessage] = []
        self.states: list[tuple[str, str | None]] = []
        self.opened: list[tuple[str, str]] = []
        self.sockets: list[FakeSocket] = []
        self.client = StreamClient("dingapp", "s3cret", on_message=self.messages.append,
                                   on_state=lambda state, error: self.states.append((state, error)))
        self.addCleanup(self.client.stop)

    def serve(self, *sockets: FakeSocket | StreamError) -> None:
        """要连接时依次给出这些；用完了以后的每一次都连不上（不致命）。"""
        ready = list(sockets)

        def open_connection(client_id: str, client_secret: str) -> str:
            self.opened.append((client_id, client_secret))
            return ENDPOINT + "?ticket=t"

        def connect(url: str):
            item = ready.pop(0) if ready else StreamError("没有了")
            if isinstance(item, StreamError):
                raise item
            self.sockets.append(item)
            return item

        self.client.open, self.client.connect = open_connection, connect
        self.client.start()

    def test_a_message_is_acknowledged_and_handed_over(self) -> None:
        socket = FakeSocket(frame("SYSTEM", "ping", {"opaque": "abc"}, "m-1"), frame("CALLBACK", BOT_TOPIC, BOT_DATA, "m-2"),
                            frame("CALLBACK", "/v1.0/card/instances/callback", {"x": 1}, "m-3"), "not json", "[1]")
        self.serve(socket)
        self.assertTrue(wait_until(lambda: len(socket.sent) == 3))
        self.assertEqual(self.opened[0], ("dingapp", "s3cret"))
        self.assertEqual(self.states[:2], [("connecting", None), ("connected", None)])
        self.assertEqual([(ack["code"], ack["headers"]["messageId"]) for ack in socket.sent],
                         [(200, "m-1"), (200, "m-2"), (200, "m-3")])
        self.assertEqual(json.loads(socket.sent[0]["data"]), {"opaque": "abc"})  # ping 带的原样回去
        self.assertEqual([(message.sender_id, message.text) for message in self.messages], [("manager42", "状态")])

    def test_told_to_reconnect(self) -> None:
        first, second = FakeSocket(frame("SYSTEM", "disconnect", {"reason": "x"})), FakeSocket()
        self.serve(first, second)
        self.assertTrue(wait_until(lambda: len(self.sockets) == 2))
        self.assertTrue(first.closed.is_set())
        self.assertEqual(len(first.sent), 1)  # 叫换连接的那一帧也回执了
        self.assertEqual(self.states[-1], ("connected", None))

    def test_a_dropped_connection_is_made_again(self) -> None:
        first, second = FakeSocket(StreamError("和钉钉的连接断了")), FakeSocket(frame("CALLBACK", BOT_TOPIC, BOT_DATA))
        self.serve(StreamError("连不上钉钉"), first, second)
        self.assertTrue(wait_until(lambda: len(self.messages) == 1))
        self.assertEqual(self.states[:3], [("connecting", None), ("failed", "连不上钉钉"), ("connecting", None)])
        self.assertTrue(first.closed.is_set())

    def test_wrong_credentials_are_not_tried_again(self) -> None:
        self.serve(StreamError("钉钉不认这组 Client ID 和 Client Secret", fatal=True), FakeSocket())
        self.assertTrue(wait_until(lambda: ("failed", "钉钉不认这组 Client ID 和 Client Secret") in self.states))
        time.sleep(0.15)
        self.assertEqual((len(self.opened), self.sockets), (1, []))

    def test_a_handler_that_fails_does_not_end_it(self) -> None:
        def explode(message: BotMessage) -> None:
            self.messages.append(message)
            raise RuntimeError("boom")

        self.client._on_message = explode
        socket = FakeSocket(frame("CALLBACK", BOT_TOPIC, BOT_DATA, "m-1"), frame("CALLBACK", BOT_TOPIC, BOT_DATA, "m-2"))
        self.serve(socket)
        self.assertTrue(wait_until(lambda: len(self.messages) == 2))
        self.assertEqual(len(socket.sent), 2)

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
            "帮我看看": Command("unknown", "帮我看看"), "换 房间": Command("unknown", "换 房间"),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse(text, flows), command)

    def test_the_built_in_words_come_before_an_action_of_the_same_name(self) -> None:
        self.assertEqual(parse("停止", ["停止", "急停"]), Command("stop"))
        self.assertEqual(parse("急停", ["停止", "急停"]), Command("estop"))
        self.assertEqual(parse("动作 停止", ["停止"]), Command("flow", "停止"))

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


BOSS = RemoteUser("manager42", "老板")
ON = RemoteConfig(enabled=True, client_id="dingapp", client_secret="s3cret", users=(BOSS,))


class RemoteConfigCase(unittest.TestCase):
    def test_off_and_empty_at_first(self) -> None:
        config = RemoteConfig()
        self.assertEqual((config.enabled, config.ready, config.users), (False, False, ()))
        self.assertFalse(config.allows("manager42"))
        self.assertTrue(ON.ready and ON.allows("manager42") and not ON.allows("someone"))
        self.assertFalse(RemoteConfig(client_id="a", client_secret="b").ready)  # 填了凭据但没开

    def test_what_can_be_saved(self) -> None:
        self.assertIsNone(remote_problem(RemoteConfig()))
        self.assertIsNone(remote_problem(ON))
        self.assertIsNone(remote_problem(RemoteConfig(client_id="dingapp")))  # 没开：填一半也行
        self.assertIn("先填", remote_problem(RemoteConfig(enabled=True, client_id="dingapp")))
        self.assertIn("Client ID", remote_problem(RemoteConfig(client_id="ding app")))
        self.assertIn("Client Secret", remote_problem(RemoteConfig(client_secret="s" * 201)))
        self.assertIn("重复", remote_problem(RemoteConfig(users=(BOSS, RemoteUser("manager42", "又一个")))))
        self.assertIn("ID", remote_problem(RemoteConfig(users=(RemoteUser(""),))))
        self.assertIn("最多", remote_problem(RemoteConfig(users=tuple(RemoteUser(str(i)) for i in range(21)))))

    def test_read_from_a_file_leniently(self) -> None:
        self.assertEqual(remote_from_json(None), RemoteConfig())
        self.assertEqual(remote_from_json([1]), RemoteConfig())
        read = remote_from_json({"enabled": True, "client_id": " dingapp\n", "client_secret": "s3cret", "more": 1,
                                 "users": [{"id": " manager42 ", "name": "老板"}, {"name": "没有 id"}, "x", {"id": 5}]})
        self.assertEqual(read, ON)
        self.assertEqual(remote_from_json(ON.to_json()), ON)
        # 开着却没有凭据、名单有重复：整份不要，遥控就是关着
        self.assertEqual(remote_from_json({"enabled": True}), RemoteConfig())
        self.assertEqual(remote_from_json({"enabled": "yes", "client_id": "a", "client_secret": "b"}),
                         RemoteConfig(client_id="a", client_secret="b"))
        self.assertEqual(remote_from_json({"users": [{"id": "a"}, {"id": "a"}]}), RemoteConfig())


class FakeStream:
    def __init__(self, client_id: str, client_secret: str, on_message, on_state) -> None:
        self.credentials = (client_id, client_secret)
        self.on_message, self.on_state = on_message, on_state
        self.stopped = False

    def stop(self, timeout: float = 5.0) -> None:
        self.stopped = True


class Streams:
    """假的「连钉钉」：记下开过的每一条连接。"""

    def __init__(self) -> None:
        self.opened: list[FakeStream] = []

    def __call__(self, client_id: str, client_secret: str, on_message, on_state) -> FakeStream:
        stream = FakeStream(client_id, client_secret, on_message, on_state)
        self.opened.append(stream)
        return stream


class Replies:
    """假的回话：记下回的每一句；fail 不为空时回的时候抛它。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail: str | None = None

    def __call__(self, reply_to: str, text: str) -> None:
        self.sent.append((reply_to, text))
        if self.fail is not None:
            raise DingTalkError(self.fail)

    def wait(self, count: int = 1, timeout: float = 10.0) -> list[str]:
        wait_until(lambda: len(self.sent) >= count, timeout)
        return [text for _, text in self.sent]


def said(text: str, *, sender: str = "manager42", name: str = "老板", kind: str = "text", msg_id: str = "",
         age: float = 0.0) -> BotMessage:
    return BotMessage(msg_id=msg_id, sender_id=sender, sender_name=name, kind=kind, text=text, group=False,
                      created_ms=round((time.time() - age) * 1000), reply_to=SESSION)


class Idle:
    """什么都不做的引擎：只看设置、连接那一部分时用。"""

    flows: list = []

    def brief(self) -> str:
        return "没有连接设备"


class RemoteLinkCase(unittest.TestCase):
    """设置存在哪、什么时候连钉钉、连接的状态。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 remote ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"
        self.remote = self.make()

    def make(self) -> Remote:
        remote = Remote(ConfigFiles(self.directory), Idle())
        remote.open_stream = self.streams = Streams()
        remote.reply = self.replies = Replies()
        self.addCleanup(remote.close)
        return remote

    def test_off_until_switched_on(self) -> None:
        self.remote.start()
        self.assertEqual(self.streams.opened, [])
        self.assertEqual(self.remote.status()["link"]["state"], "off")
        self.remote.set_config(RemoteConfig(client_id="dingapp", client_secret="s3cret"))  # 填了没开
        self.assertEqual(self.streams.opened, [])
        self.remote.set_config(ON)
        [stream] = self.streams.opened
        self.assertEqual(stream.credentials, ("dingapp", "s3cret"))
        self.assertEqual(self.remote.status()["link"]["state"], "connecting")
        stream.on_state("connected", None)
        self.assertEqual(self.remote.status()["link"]["state"], "connected")
        stream.on_state("failed", "和钉钉的连接断了")
        link = self.remote.status()["link"]
        self.assertEqual((link["state"], link["error"]), ("failed", "和钉钉的连接断了"))

    def test_kept_in_its_own_file_and_read_at_the_next_start(self) -> None:
        with logs_on(), self.assertLogs("whack.remote", level="INFO") as logs:
            self.remote.set_config(ON)
        self.assertNotIn("s3cret", "\n".join(logs.output))  # Client Secret 不进日志
        self.assertEqual(json.loads((self.directory / "remote.json").read_text(encoding="utf-8")), ON.to_json())
        self.assertFalse((self.directory / "config.json").exists())
        again = self.make()
        self.assertEqual(again.config, ON)
        self.assertEqual(self.streams.opened, [])  # 建出来还不连
        again.start()
        self.assertEqual(len(self.streams.opened), 1)

    def test_a_new_connection_only_when_the_switch_or_the_app_changes(self) -> None:
        self.remote.set_config(ON)
        [first] = self.streams.opened
        first.on_state("connected", None)
        someone = RemoteUser("staff7", "小王")
        self.remote.set_config(RemoteConfig(enabled=True, client_id="dingapp", client_secret="s3cret", users=(BOSS, someone)))
        self.assertEqual((len(self.streams.opened), first.stopped), (1, False))  # 只改了名单：连接不动
        self.assertEqual(self.remote.status()["link"]["state"], "connected")
        self.remote.set_config(RemoteConfig(enabled=True, client_id="dingapp", client_secret="another", users=(BOSS,)))
        self.assertTrue(first.stopped)
        second = self.streams.opened[1]
        self.assertEqual(second.credentials, ("dingapp", "another"))
        first.on_state("failed", "旧连接晚到的一句")  # 不算
        self.assertEqual(self.remote.status()["link"]["state"], "connecting")
        self.remote.set_config(RemoteConfig(client_id="dingapp", client_secret="another", users=(BOSS,)))  # 关掉
        self.assertTrue(second.stopped)
        self.assertEqual((len(self.streams.opened), self.remote.status()["link"]["state"]), (2, "off"))

    def test_connecting_again_when_asked(self) -> None:
        self.remote.reconnect()  # 关着：什么都不做
        self.assertEqual(self.streams.opened, [])
        self.remote.set_config(ON)
        [first] = self.streams.opened
        first.on_state("failed", "钉钉不认这组 Client ID 和 Client Secret")
        self.remote.reconnect()
        self.assertTrue(first.stopped)
        self.assertEqual(len(self.streams.opened), 2)
        link = self.remote.status()["link"]
        self.assertEqual((link["state"], link["error"]), ("connecting", None))

    def test_settings_that_cannot_be_written_change_nothing(self) -> None:
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        self.directory.write_text("这里是个文件，建不了目录", encoding="utf-8")
        with self.assertRaises(OSError):
            self.remote.set_config(ON)
        self.assertEqual(self.remote.config, RemoteConfig())
        self.assertEqual(self.streams.opened, [])

    def test_closing_stops_listening(self) -> None:
        self.remote.set_config(ON)
        self.remote.close()
        self.assertTrue(self.streams.opened[0].stopped)
        self.assertEqual(self.remote.status()["link"]["state"], "off")


class RemoteCase(WhackCase):
    """指令到了引擎那里：谁的才做，做了什么，回了什么。"""

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.engine.remote
        self.remote.open_stream = self.streams = Streams()
        self.remote.reply = self.replies = Replies()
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
        reply = self.tell("连接", sender="staff7", name="小王")
        self.assertIn("还没有允许你", reply)
        self.assertEqual(self.status()["state"], "idle")  # 什么都没做
        status = self.remote.status()
        self.assertEqual((status["pending"]["id"], status["pending"]["name"]), ("staff7", "小王"))
        self.assertEqual(status["recent"], [])  # 他说了什么不记
        # 页面上点了「允许」：名单里有他了，待允许的那一条也没了
        users = [BOSS.to_json(), {"id": "staff7", "name": "小王"}]
        response = self.client.put("/api/whack/remote", json={"users": users})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["pending"])
        self.assertTrue(self.tell("连接", sender="staff7", name="小王").startswith("设备连上了。"))
        self.assertEqual(self.status()["state"], "connected")

    def test_nobody_is_allowed_at_first(self) -> None:
        self.remote.set_config(RemoteConfig(enabled=True, client_id="dingapp", client_secret="s3cret"))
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
        self.assertEqual((recent[1]["text"], recent[1]["reply"]), ("急停", "已急停：点击停了，设备断开了。要再用先发「连接」。"))
        self.assertEqual(recent[-1]["text"], "状态")  # 最新的在前
        for _ in range(30):
            self.tell("帮助")
        self.assertEqual(len(self.remote.status()["recent"]), 20)  # 只留最近的

    def test_an_action_by_its_name_and_the_word_when_it_is_done(self) -> None:
        self.assertEqual(self.tell("动作"), "还没有建动作：在电脑上打地鼠页面的「动作」里建。")
        game = FakeGame(script=[Spawn(0.2, 0, MOUSE, 999, lifetime=30)], door=DOOR, next_room=[])
        self.put_flows([ROOM_SWITCH])
        self.connect(game)
        self.assertEqual(self.tell("动作"), "有这些动作（发名字就执行）：\n换房间")
        self.assertEqual(self.tell("动作 回大厅"), "没有叫「回大厅」的动作，有这些：换房间。")
        # 走一遍真的路：收消息的线程交进来，另一个线程做，做完再回一句
        self.remote.receive(said("换房间", msg_id="msg-1"))
        self.remote.receive(said("换房间", msg_id="msg-1"))  # 钉钉把同一条又发了一遍
        replies = self.replies.wait(2)
        self.assertEqual(replies[0], "开始执行动作「换房间」，做完告诉你。")
        self.assertRegex(replies[1], r"^动作「换房间」做完了（[\d.]+ 秒）。$")
        self.assertEqual(self.replies.sent[0][0], SESSION)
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
        self.replies.fail = "连不上钉钉"
        self.plug(FakeGame(script=[]))
        self.remote.receive(said("连接", msg_id="a"))
        self.wait_for(lambda status: status["state"] == "connected")
        self.remote.receive(said("断开", msg_id="b"))
        self.wait_for(lambda status: status["state"] == "idle")
        self.assertEqual(len(self.replies.wait(2)), 2)  # 两句都试着回了，回不出去也照做下一条


class RemoteStakeCase(StakeCase):
    """倍率的几种指令：游戏里的那一档，和自动倍率用的那几档（参数）。"""

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.engine.remote
        self.remote.open_stream = Streams()
        self.remote.reply = self.replies = Replies()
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
        self.engine.remote.open_stream = self.streams = Streams()

    def test_off_at_first(self) -> None:
        body = self.client.get("/api/whack/remote").json()
        self.assertEqual(body["remote"], {"enabled": False, "client_id": "", "client_secret": "", "users": []})
        self.assertEqual((body["link"]["state"], body["link"]["error"], body["pending"], body["recent"]),
                         ("off", None, None, []))
        self.assertEqual([(spec["group"], spec["usage"], spec["what"]) for spec in body["commands"]],
                         [(spec.group, spec.usage, spec.what) for spec in COMMANDS])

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
        response = self.client.put("/api/whack/remote", json={"client_id": " dingapp ", "client_secret": "s3cret\n"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["remote"], {"enabled": False, "client_id": "dingapp", "client_secret": "s3cret",
                                                     "users": []})
        self.assertEqual(self.streams.opened, [])
        # 只传要改的；打开了就去连
        body = self.client.put("/api/whack/remote", json={"enabled": True, "users": [{"id": " manager42 ", "name": " 老板 "}]}).json()
        self.assertEqual(body["remote"], ON.to_json())
        self.assertEqual(body["link"]["state"], "connecting")
        self.assertEqual(self.streams.opened[0].credentials, ("dingapp", "s3cret"))
        self.streams.opened[0].on_state("connected", None)
        self.assertEqual(self.client.get("/api/whack/remote").json()["link"]["state"], "connected")
        # 恢复默认参数不动它；参数里也没有它
        reset = self.client.delete("/api/whack/config")
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertNotIn("client_secret", reset.json()["config"])
        self.assertEqual(self.client.get("/api/whack/remote").json()["remote"], ON.to_json())
        saved = json.loads((self.temp / "whack" / "remote.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, ON.to_json())

    def test_what_cannot_be_saved(self) -> None:
        for body in ({"enabled": True}, {"client_id": "ding app"}, {"client_secret": "s" * 201},
                     {"users": [{"id": "a"}, {"id": "a"}]}, {"users": [{"id": ""}]}, {"users": [{"name": "没有 id"}]},
                     {"users": [{"id": str(i)} for i in range(21)]}, {"enabled": "maybe"}, {"secret": "x"},
                     {"users": [{"id": "a", "role": "admin"}]}):
            with self.subTest(body=body):
                self.assertFails(self.client.put("/api/whack/remote", json=body), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/whack/remote").json()["remote"]["users"], [])
        self.assertEqual(self.streams.opened, [])

    def test_connecting_again(self) -> None:
        self.assertEqual(self.client.post("/api/whack/remote/reconnect").json()["link"]["state"], "off")
        self.client.put("/api/whack/remote", json={"enabled": True, "client_id": "dingapp", "client_secret": "s3cret"})
        self.streams.opened[0].on_state("failed", "钉钉不认这组 Client ID 和 Client Secret")
        self.assertEqual(self.client.get("/api/whack/remote").json()["link"]["error"],
                         "钉钉不认这组 Client ID 和 Client Secret")
        body = self.client.post("/api/whack/remote/reconnect").json()
        self.assertEqual((body["link"]["state"], body["link"]["error"], len(self.streams.opened)), ("connecting", None, 2))

    def test_the_backend_going_down_stops_listening(self) -> None:
        self.client.put("/api/whack/remote", json={"enabled": True, "client_id": "dingapp", "client_secret": "s3cret"})
        [stream] = self.streams.opened
        self.engine.close()
        self.assertTrue(stream.stopped)
