"""把打地鼠的事发到钉钉：钉钉机器人的请求怎么写（app.clients.dingtalk）、设置和排队发送
（app.services.whack.notify）、页面用的三个接口，以及引擎什么时候发（自动停止了、点击中出了错）。
这里从不真的连钉钉：发送那一步都换成了记下来的假的。"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
import unittest
import urllib.error
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.clients import dingtalk
from app.clients.dingtalk import DingTalkError
from app.services.whack.config import ConfigFiles
from app.services.whack.notify import PREFIX, NotifyConfig, Notifier, notify_from_json, notify_problem
from tests.test_whack_api import WhackCase
from tests.test_whack_stake import LONG, StakeCase
from tests.whack_support import DOG, FAST_CONFIG, LION, SETTLED_NAMES, GameDetector, Spawn

WEBHOOK = dingtalk.WEBHOOK_PREFIX + "0123456789abcdef0123456789abcdef"
OTHER = dingtalk.WEBHOOK_PREFIX + "ffffffffffffffffffffffffffffffff"
OK = b'{"errcode":0,"errmsg":"ok"}'


@contextmanager
def logs_on() -> Iterator[None]:
    """tests.support 把 ERROR 及以下的日志都关了（那里的失败是故意记的）：要看日志写了什么的地方临时打开。"""
    before = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    try:
        yield
    finally:
        logging.disable(before)


class Outbox:
    """假的发送：记下要发的每一条；fail 不为空时，发的时候抛它。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.fail: str | None = None
        self.arrived = threading.Event()

    def __call__(self, webhook: str, secret: str, text: str) -> None:
        self.sent.append((webhook, secret, text))
        self.arrived.set()
        if self.fail is not None:
            raise DingTalkError(self.fail)

    def wait(self, count: int = 1, timeout: float = 5.0) -> list[tuple[str, str, str]]:
        deadline = time.monotonic() + timeout
        while len(self.sent) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.sent


class DingTalkCase(unittest.TestCase):
    def post(self, answer: bytes = OK):
        calls: list[tuple[str, dict, float]] = []

        def post(url: str, body: bytes, timeout: float) -> bytes:
            calls.append((url, json.loads(body.decode("utf-8")), timeout))
            return answer

        return calls, post

    def test_only_a_robot_webhook_of_dingtalk(self) -> None:
        self.assertIsNone(dingtalk.webhook_problem(WEBHOOK))
        for bad in ("", "abc", "http://oapi.dingtalk.com/robot/send?access_token=0123456789abcdef",
                    "https://example.com/robot/send?access_token=0123456789abcdef",
                    "https://oapi.dingtalk.com.example.com/robot/send?access_token=0123456789abcdef",
                    dingtalk.WEBHOOK_PREFIX, WEBHOOK + "&x=1", WEBHOOK + " ", WEBHOOK + "\nHost: example.com"):
            with self.subTest(bad=bad):
                self.assertIsNotNone(dingtalk.webhook_problem(bad))

    def test_the_message_as_dingtalk_wants_it(self) -> None:
        calls, post = self.post()
        dingtalk.send_text(WEBHOOK, "", "【打地鼠】测试", post=post)
        [(url, body, timeout)] = calls
        self.assertEqual(url, WEBHOOK)  # 没有加签：地址原样
        self.assertEqual(body, {"msgtype": "text", "text": {"content": "【打地鼠】测试"}})
        self.assertEqual(timeout, dingtalk.TIMEOUT_S)

    def test_signed_with_the_secret(self) -> None:
        """对照值是另外用 openssl 算的：HMAC-SHA256(密钥, "时间戳\\n密钥")，Base64，再做 URL 编码。"""
        sign = "N5P09a4%2Bp1AMJIJWnIvQd2Yxw9%2Bfu%2FoEBnPrjCcsLXk%3D"
        self.assertEqual(dingtalk.signed_url(WEBHOOK, "SECabc123", 1700000000000),
                         f"{WEBHOOK}&timestamp=1700000000000&sign={sign}")
        calls, post = self.post()
        dingtalk.send_text(WEBHOOK, "SECabc123", "x", post=post, now=lambda: 1700000000.0)
        self.assertEqual(calls[0][0], f"{WEBHOOK}&timestamp=1700000000000&sign={sign}")

    def test_what_dingtalk_refuses_says_where_to_look(self) -> None:
        for answer, said in (
            (b'{"errcode":310000,"errmsg":"keywords not in content"}', "关键词"),
            (b'{"errcode":310000,"errmsg":"sign not match"}', "加签"),
            (b'{"errcode":310000,"errmsg":"ip 1.2.3.4 not in whitelist"}', "IP 地址段"),
            (b'{"errcode":300001,"errmsg":"token is not exist"}', "access_token"),
            (b'{"errcode":130101,"errmsg":"send too fast, exceed 20 times per minute"}', "太频繁"),
            (b'{"errcode":130101,"errmsg":"robot send message too frequent"}', "太频繁"),
            (b'{"errcode":310000,"errmsg":"invalid timestamp"}', "加签"),
            (b'{"errcode":40035,"errmsg":"something new"}', "没有收下"),
        ):
            with self.subTest(answer=answer):
                _, post = self.post(answer)
                with self.assertRaises(DingTalkError) as raised:
                    dingtalk.send_text(WEBHOOK, "", "x", post=post)
                self.assertIn(said, raised.exception.detail)
                self.assertIn(json.loads(answer)["errmsg"], raised.exception.detail)  # 原话也在

    def test_no_way_through_and_answers_that_make_no_sense(self) -> None:
        def unreachable(url: str, body: bytes, timeout: float) -> bytes:
            raise urllib.error.URLError("timed out")

        def refused(url: str, body: bytes, timeout: float) -> bytes:
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", None, None)  # type: ignore[arg-type]

        for post, said in ((unreachable, "连不上钉钉"), (refused, "HTTP 503"), (self.post(b"<html>")[1], "看不懂"),
                           (self.post(b"[]")[1], "看不懂")):
            with self.subTest(said=said):
                with self.assertRaises(DingTalkError) as raised:
                    dingtalk.send_text(WEBHOOK, "", "x", post=post)
                self.assertIn(said, raised.exception.detail)

    def test_nothing_is_posted_to_another_address(self) -> None:
        calls, post = self.post()
        with self.assertRaises(DingTalkError):
            dingtalk.send_text("https://example.com/hook", "", "x", post=post)
        self.assertEqual(calls, [])


class NotifyConfigCase(unittest.TestCase):
    def test_off_until_there_is_a_webhook(self) -> None:
        config = NotifyConfig()
        self.assertEqual((config.on_stop, config.on_error), (True, True))
        self.assertFalse(config.wants("stop") or config.wants("error") or config.wants("test"))
        config = NotifyConfig(dingtalk_webhook=WEBHOOK, on_error=False)
        self.assertEqual((config.wants("stop"), config.wants("error"), config.wants("test")), (True, False, True))

    def test_what_cannot_be_saved(self) -> None:
        self.assertIsNone(notify_problem(NotifyConfig()))
        self.assertIsNone(notify_problem(NotifyConfig(dingtalk_webhook=WEBHOOK, dingtalk_secret="SECabc")))
        self.assertIn("oapi.dingtalk.com", notify_problem(NotifyConfig(dingtalk_webhook="https://example.com/x")))
        self.assertIn("加签密钥", notify_problem(NotifyConfig(dingtalk_webhook=WEBHOOK, dingtalk_secret="SEC abc")))
        self.assertIn("加签密钥", notify_problem(NotifyConfig(dingtalk_secret="S" * 201)))

    def test_read_from_the_file(self) -> None:
        self.assertEqual(notify_from_json(None), NotifyConfig())
        self.assertEqual(notify_from_json([1]), NotifyConfig())
        read = notify_from_json({"dingtalk_webhook": f"  {WEBHOOK}\n", "on_stop": False, "on_error": "yes", "more": 1})
        self.assertEqual(read, NotifyConfig(dingtalk_webhook=WEBHOOK, on_stop=False, on_error=True))
        # 地址不是钉钉的：整份不要，不往别处发
        self.assertEqual(notify_from_json({"dingtalk_webhook": "https://example.com/x", "on_stop": False}),
                         NotifyConfig())


class NotifierCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.notifier = self.make()

    def make(self) -> Notifier:
        notifier = Notifier(ConfigFiles(self.directory))
        notifier.send = self.outbox = Outbox()
        self.addCleanup(notifier.close, 2.0)
        return notifier

    def test_nothing_is_sent_without_a_webhook(self) -> None:
        self.assertFalse(self.notifier.post("stop", "停了"))
        time.sleep(0.1)
        self.assertEqual(self.outbox.sent, [])
        self.assertIsNone(self.notifier.last)

    def test_posted_messages_are_sent_in_order_by_another_thread(self) -> None:
        self.notifier.set_config(NotifyConfig(dingtalk_webhook=WEBHOOK, dingtalk_secret="SECabc"))
        gate = threading.Event()
        threads: list[str] = []

        def slow(webhook: str, secret: str, text: str) -> None:
            threads.append(threading.current_thread().name)
            gate.wait(5.0)
            self.outbox(webhook, secret, text)

        self.notifier.send = slow
        started = time.monotonic()
        self.assertTrue(self.notifier.post("stop", "第一条"))
        self.assertTrue(self.notifier.post("error", "第二条"))
        self.assertLess(time.monotonic() - started, 0.5)  # 没有等发送
        gate.set()
        self.assertEqual(self.outbox.wait(2), [(WEBHOOK, "SECabc", PREFIX + "第一条"), (WEBHOOK, "SECabc", PREFIX + "第二条")])
        self.assertEqual(set(threads), {"whack-notify"})
        self.notifier.close(2.0)
        last = self.notifier.last
        self.assertEqual((last.kind, last.ok, last.error), ("error", True, None))

    def test_only_the_kinds_that_are_wanted(self) -> None:
        self.notifier.set_config(NotifyConfig(dingtalk_webhook=WEBHOOK, on_stop=False))
        self.assertFalse(self.notifier.post("stop", "停了"))
        self.assertTrue(self.notifier.post("error", "出错了"))
        self.assertEqual([text for _, _, text in self.outbox.wait()], [PREFIX + "出错了"])

    def test_a_message_that_fails_is_remembered_and_the_next_one_still_goes(self) -> None:
        self.notifier.set_config(NotifyConfig(dingtalk_webhook=WEBHOOK))
        self.outbox.fail = "连不上钉钉"
        with logs_on(), self.assertLogs("whack.notify", level="WARNING") as logs:
            self.notifier.post("stop", "第一条")
            self.outbox.wait(1)
            self.notifier.close(2.0)
        self.assertIn("连不上钉钉", "\n".join(logs.output))
        last = self.notifier.last
        self.assertEqual((last.kind, last.ok, last.error), ("stop", False, "连不上钉钉"))
        self.outbox.fail = None
        self.notifier.post("stop", "第二条")
        self.assertEqual(len(self.outbox.wait(2)), 2)
        self.notifier.close(2.0)
        self.assertTrue(self.notifier.last.ok)

    def test_too_many_waiting_are_dropped_not_waited_for(self) -> None:
        self.notifier.set_config(NotifyConfig(dingtalk_webhook=WEBHOOK))
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.notifier.send = lambda webhook, secret, text: (gate.wait(5.0), self.outbox(webhook, secret, text))[1]
        started = time.monotonic()
        accepted = [self.notifier.post("stop", f"第 {index} 条") for index in range(40)]
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(accepted[0])
        self.assertFalse(accepted[-1])
        self.assertLessEqual(sum(accepted), 21)  # 正在发的一条，加上排着的 20 条

    def test_a_test_message_goes_now_with_what_is_given(self) -> None:
        """「发一条测试」用页面上填的，不看存着的（这里存着的是空的），也不改它。"""
        self.notifier.test(WEBHOOK, "SECabc")
        [(webhook, secret, text)] = self.outbox.sent
        self.assertEqual((webhook, secret), (WEBHOOK, "SECabc"))
        self.assertTrue(text.startswith(PREFIX + "测试消息"))
        self.assertEqual((self.notifier.last.kind, self.notifier.last.ok), ("test", True))
        self.assertEqual(self.notifier.config, NotifyConfig())
        self.outbox.fail = "关键词不对"
        with self.assertRaises(DingTalkError):
            self.notifier.test(WEBHOOK, "")
        self.assertEqual((self.notifier.last.ok, self.notifier.last.error), (False, "关键词不对"))

    def test_the_settings_are_kept_in_their_own_file(self) -> None:
        config = NotifyConfig(dingtalk_webhook=WEBHOOK, dingtalk_secret="SECabc", on_error=False)
        with logs_on(), self.assertLogs("whack.notify", level="INFO") as logs:
            self.notifier.set_config(config)
        # 地址和密钥不进日志
        self.assertNotIn("0123456789abcdef", "\n".join(logs.output))
        self.assertNotIn("SECabc", "\n".join(logs.output))
        self.assertEqual(json.loads((self.directory / "notify.json").read_text(encoding="utf-8")), config.to_json())
        self.assertFalse((self.directory / "config.json").exists())
        self.assertEqual(self.make().config, config)  # 重启以后还在

    def test_closing_waits_for_what_is_already_queued(self) -> None:
        self.notifier.set_config(NotifyConfig(dingtalk_webhook=WEBHOOK))
        self.notifier.send = lambda webhook, secret, text: (time.sleep(0.2), self.outbox(webhook, secret, text))[1]
        self.notifier.post("stop", "第一条")
        self.notifier.post("stop", "第二条")
        self.notifier.close(5.0)
        self.assertEqual(len(self.outbox.sent), 2)


class NotifyApiCase(WhackCase):
    def setUp(self) -> None:
        super().setUp()
        self.engine.notify.send = self.outbox = Outbox()

    def test_off_at_first(self) -> None:
        body = self.client.get("/api/whack/notify").json()
        self.assertEqual(body["notify"], {"dingtalk_webhook": "", "dingtalk_secret": "", "on_stop": True, "on_error": True})
        self.assertIsNone(body["last"])

    def test_saved_and_kept_apart_from_the_tunables(self) -> None:
        response = self.client.put("/api/whack/notify", json={"dingtalk_webhook": f" {WEBHOOK} ", "on_error": False})
        self.assertEqual(response.status_code, 200, response.text)
        saved = {"dingtalk_webhook": WEBHOOK, "dingtalk_secret": "", "on_stop": True, "on_error": False}
        self.assertEqual(response.json()["notify"], saved)
        # 只传要改的
        self.assertEqual(self.client.put("/api/whack/notify", json={"dingtalk_secret": "SECabc"}).json()["notify"],
                         {**saved, "dingtalk_secret": "SECabc"})
        # 恢复默认参数不动它；参数里也没有它
        reset = self.client.delete("/api/whack/config")
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertNotIn("dingtalk_webhook", reset.json()["config"])
        self.assertEqual(self.client.get("/api/whack/notify").json()["notify"], {**saved, "dingtalk_secret": "SECabc"})
        # 地址清空：不发了
        cleared = self.client.put("/api/whack/notify", json={"dingtalk_webhook": ""})
        self.assertEqual(cleared.json()["notify"]["dingtalk_webhook"], "")

    def test_what_cannot_be_saved(self) -> None:
        for body in ({"dingtalk_webhook": "https://example.com/hook"}, {"dingtalk_webhook": "x" * 301},
                     {"dingtalk_secret": "SEC abc"}, {"on_stop": "maybe"}, {"webhook": WEBHOOK}):
            with self.subTest(body=body):
                self.assertFails(self.client.put("/api/whack/notify", json=body), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/whack/notify").json()["notify"]["dingtalk_webhook"], "")

    def test_a_test_message_with_what_is_typed_before_saving(self) -> None:
        response = self.client.post("/api/whack/notify/test", json={"dingtalk_webhook": WEBHOOK, "dingtalk_secret": "SECabc"})
        self.assertEqual(response.status_code, 200, response.text)
        [(webhook, secret, text)] = self.outbox.sent
        self.assertEqual((webhook, secret), (WEBHOOK, "SECabc"))
        self.assertIn("测试消息", text)
        last = response.json()["last"]
        self.assertEqual((last["kind"], last["ok"], last["error"]), ("test", True, None))
        self.assertEqual(response.json()["notify"]["dingtalk_webhook"], "")  # 试一下不等于保存

    def test_a_test_message_with_what_is_saved(self) -> None:
        self.client.put("/api/whack/notify", json={"dingtalk_webhook": WEBHOOK, "dingtalk_secret": "SECabc"})
        self.assertEqual(self.client.post("/api/whack/notify/test").status_code, 200)
        self.assertEqual(self.client.post("/api/whack/notify/test", json={"dingtalk_webhook": OTHER}).status_code, 200)
        self.assertEqual([(webhook, secret) for webhook, secret, _ in self.outbox.sent],
                         [(WEBHOOK, "SECabc"), (OTHER, "SECabc")])

    def test_a_test_message_that_cannot_go(self) -> None:
        body = self.assertFails(self.client.post("/api/whack/notify/test"), 422, "VALIDATION_ERROR")
        self.assertIn("还没有填", body["detail"])
        self.assertFails(self.client.post("/api/whack/notify/test", json={"dingtalk_webhook": "https://example.com/x"}),
                         422, "VALIDATION_ERROR")
        self.assertEqual(self.outbox.sent, [])
        self.outbox.fail = "机器人的安全设置是「自定义关键词」"
        body = self.assertFails(self.client.post("/api/whack/notify/test", json={"dingtalk_webhook": WEBHOOK}),
                                502, "WHACK_NOTIFY_FAILED")
        self.assertEqual(body["detail"], "机器人的安全设置是「自定义关键词」")
        last = self.client.get("/api/whack/notify").json()["last"]
        self.assertEqual((last["kind"], last["ok"], last["error"]), ("test", False, "机器人的安全设置是「自定义关键词」"))


class NotifyEngineCase(StakeCase):
    """引擎什么时候发：自动停止了发一条，点击中出了错发一条；自己按的停止、没在点击时断开的不发。"""

    def setUp(self) -> None:
        super().setUp()
        self.engine.notify.send = self.outbox = Outbox()
        response = self.client.put("/api/whack/notify", json={"dingtalk_webhook": WEBHOOK})
        self.assertEqual(response.status_code, 200, response.text)

    def play(self, script: list[Spawn], **config) -> tuple:
        game = self.game(script, stake=1000)
        game.settlements = {LION: 123_400}
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, **config})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game, GameDetector(game, names=SETTLED_NAMES))
        return game, self.begin()

    LION_AND_DOG = [Spawn(0.3, -2, LION, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)]

    def test_an_automatic_stop_is_told(self) -> None:
        """狮子 4 下赢回 123.4 倍，设 119 就停：消息里是页面上的那句提示，和这次点击的数。"""
        self.play(self.LION_AND_DOG, stop_profit=119)
        status = self.wait_for(lambda status: status["session"] is None, timeout=15)
        [(webhook, secret, text)] = self.outbox.wait()
        self.assertEqual((webhook, secret), (WEBHOOK, ""))
        lines = text.split("\n")
        self.assertEqual(lines[0], PREFIX + status["notice"])
        self.assertEqual(lines[0], "【打地鼠】大怪的「倍数 − 击打数」到了 +119（设的是 119），已自动停止点击")
        self.assertRegex(lines[1], rf"^这次点了 \d+ 秒，{status['last_session']['taps']:,} 下$")
        self.assertRegex(lines[2], r"^余额 .+ → .+（[赚亏]了 .+）$")
        self.assertEqual(lines[3], "大怪盈亏 +119（倍数 123 − 击打 4）")
        self.assertRegex(lines[4], r"^设备 fake phone，\d\d-\d\d \d\d:\d\d$")
        self.assertEqual(len(lines), 5)
        time.sleep(0.3)
        self.assertEqual(len(self.outbox.sent), 1)  # 只发一条
        last = self.client.get("/api/whack/notify").json()["last"]
        self.assertEqual((last["kind"], last["ok"]), ("stop", True))

    def test_stopping_by_hand_is_not_told(self) -> None:
        self.play(self.LION_AND_DOG)
        self.wait_for(lambda status: status["session"]["boss_paid"] == 1, timeout=15)
        self.assertEqual(self.client.post("/api/whack/stop").status_code, 200)
        self.assertEqual(self.client.post("/api/whack/disconnect").status_code, 200)
        time.sleep(0.3)
        self.assertEqual(self.outbox.sent, [])

    def test_a_device_lost_while_tapping_is_told(self) -> None:
        game, _ = self.play(self.LION_AND_DOG)
        self.wait_for(lambda status: status["session"]["taps"] >= 2, timeout=15)
        game.close()
        status = self.wait_for(lambda status: status["state"] == "error", timeout=15)
        [(_, _, text)] = self.outbox.wait()
        lines = text.split("\n")
        self.assertEqual(lines[0], f"【打地鼠】点击中出错，已经停下：{status['error']}")
        self.assertRegex(lines[1], r"^这次点了 \d+ 秒，[\d,]+ 下$")
        self.assertTrue(lines[-1].startswith("设备 fake phone，"))

    def test_a_device_lost_while_not_tapping_is_not_told(self) -> None:
        game = self.game(self.LION_AND_DOG, stake=1000)
        self.connect(game)
        game.close()
        self.wait_for(lambda status: status["state"] == "error", timeout=15)
        time.sleep(0.3)
        self.assertEqual(self.outbox.sent, [])

    def test_only_what_is_ticked(self) -> None:
        self.client.put("/api/whack/notify", json={"on_stop": False})
        self.play(self.LION_AND_DOG, stop_profit=119)
        self.wait_for(lambda status: status["session"] is None, timeout=15)
        time.sleep(0.3)
        self.assertEqual(self.outbox.sent, [])

    def test_a_message_that_cannot_go_does_not_get_in_the_way(self) -> None:
        self.outbox.fail = "连不上钉钉"
        self.play(self.LION_AND_DOG, stop_profit=119)
        status = self.wait_for(lambda status: status["session"] is None, timeout=15)
        self.outbox.wait()
        time.sleep(0.2)
        self.assertEqual((status["state"], status["error"]), ("connected", None))  # 照常停下，照常连着
        last = self.client.get("/api/whack/notify").json()["last"]
        self.assertEqual((last["kind"], last["ok"], last["error"]), ("stop", False, "连不上钉钉"))
