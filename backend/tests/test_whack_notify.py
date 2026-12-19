"""把打地鼠的事发到飞书：飞书机器人的请求怎么写（app.clients.feishu）、设置和排队发送
（app.services.whack.notify）、页面用的三个接口，以及引擎什么时候发（大怪盈亏达标、自动停止、点击中出错）。
这里从不真的连飞书：发送那一步都换成了记下来的假的。"""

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

from app.clients import feishu
from app.clients.feishu import FeishuError
from app.services.whack.config import ConfigFiles
from app.services.whack.engine import WhackEngine, _Session
from app.services.whack.notify import PREFIX, BossNetAlerts, NotifyConfig, Notifier, notify_from_json, notify_problem
from tests.test_whack_api import WhackCase
from tests.test_whack_stake import LONG, StakeCase
from tests.whack_support import DOG, FAST_CONFIG, LION, SETTLED_NAMES, GameDetector, Spawn

WEBHOOK = feishu.WEBHOOK_PREFIX + "0123abcd-4567-89ab-cdef-0123456789ab"
OTHER = feishu.WEBHOOK_PREFIX + "ffffffff-ffff-ffff-ffff-ffffffffffff"
OK = b'{"StatusCode":0,"StatusMessage":"success","code":0,"data":{},"msg":"success"}'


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
            raise FeishuError(self.fail)

    def wait(self, count: int = 1, timeout: float = 5.0) -> list[tuple[str, str, str]]:
        deadline = time.monotonic() + timeout
        while len(self.sent) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.sent


class FeishuCase(unittest.TestCase):
    def post(self, answer: bytes = OK):
        calls: list[tuple[str, dict, dict, float]] = []

        def post(url: str, body: bytes | None, headers: dict[str, str], timeout: float) -> bytes:
            calls.append((url, json.loads(body.decode("utf-8")), headers, timeout))
            return answer

        return calls, post

    def test_only_a_robot_webhook_of_feishu(self) -> None:
        self.assertIsNone(feishu.webhook_problem(WEBHOOK))
        for bad in ("", "abc", "http://open.feishu.cn/open-apis/bot/v2/hook/0123abcd-4567-89ab",
                    "https://example.com/open-apis/bot/v2/hook/0123abcd-4567-89ab",
                    "https://open.feishu.cn.example.com/open-apis/bot/v2/hook/0123abcd-4567-89ab",
                    "https://open.feishu.cn/open-apis/im/v1/messages/0123abcd-4567-89ab",
                    feishu.WEBHOOK_PREFIX, WEBHOOK + "?x=1", WEBHOOK + "/more", WEBHOOK + " ",
                    WEBHOOK + "\nHost: example.com"):
            with self.subTest(bad=bad):
                self.assertIsNotNone(feishu.webhook_problem(bad))

    def test_the_message_as_feishu_wants_it(self) -> None:
        calls, post = self.post()
        feishu.send_text(WEBHOOK, "", "【来财】测试", post=post)
        [(url, body, headers, timeout)] = calls
        self.assertEqual(url, WEBHOOK)
        self.assertEqual(body, {"msg_type": "text", "content": {"text": "【来财】测试"}})  # 没开签名校验：不带签名
        self.assertEqual((headers, timeout), ({}, feishu.TIMEOUT_S))

    def test_signed_with_the_secret(self) -> None:
        """对照值是另外用 openssl 算的：以「时间戳\\n密钥」为密钥，对空的内容算 HMAC-SHA256，再做 Base64。"""
        sign = "J0suvZQ7pBIXibHw5hyQvuZiXVa3ct5lilLN472FoLk="
        self.assertEqual(feishu.sign("abc123", 1700000000), sign)
        calls, post = self.post()
        feishu.send_text(WEBHOOK, "abc123", "x", post=post, now=lambda: 1700000000.9)
        [(url, body, _, _)] = calls
        self.assertEqual(url, WEBHOOK)  # 签名在请求体里，地址原样
        self.assertEqual(body, {"timestamp": "1700000000", "sign": sign, "msg_type": "text", "content": {"text": "x"}})

    def test_what_feishu_refuses_says_where_to_look(self) -> None:
        for answer, said in (
            (b'{"code":19024,"data":{},"msg":"Key Words Not Found"}', "把关键词设成「来财」"),
            (b'{"code":19021,"data":{},"msg":"sign match fail or timestamp is not within one hour from current time"}',
             "签名校验"),
            (b'{"code":19022,"data":{},"msg":"Ip Not Allowed"}', "IP 白名单"),
            # 2026-12-19 用编的地址实际问到的回答
            (b'{"code":19001,"data":{},"msg":"param invalid: incoming webhook access token invalid"}', "Webhook 地址不对"),
            (b'{"code":11232,"data":{},"msg":"frequency limited psm[lark.oapi.app_platform_runtime]appID[10]"}', "太频繁"),
            (b'{"code":9499,"data":{},"msg":"too many request"}', "太频繁"),
            (b'{"code":99999,"data":{},"msg":"key words not found in content"}', "关键词"),  # 没见过的 code：看那句话
            (b'{"code":9499,"data":{},"msg":"Bad Request"}', "没有收下"),
            (b'{"StatusCode":19024,"StatusMessage":"Key Words Not Found"}', "把关键词设成「来财」"),  # 旧的写法
        ):
            with self.subTest(answer=answer):
                _, post = self.post(answer)
                with self.assertRaises(FeishuError) as raised:
                    feishu.send_text(WEBHOOK, "", "x", post=post)
                self.assertIn(said, raised.exception.detail)
                told = json.loads(answer)
                self.assertIn(told.get("msg") or told["StatusMessage"], raised.exception.detail)  # 原话也在

    def test_an_answer_in_the_old_wording_is_still_a_yes(self) -> None:
        _, post = self.post(b'{"StatusCode":0,"StatusMessage":"success"}')
        feishu.send_text(WEBHOOK, "", "x", post=post)

    def test_no_way_through_and_answers_that_make_no_sense(self) -> None:
        def unreachable(url: str, body: bytes | None, headers: dict[str, str], timeout: float) -> bytes:
            raise urllib.error.URLError("timed out")

        def refused(url: str, body: bytes | None, headers: dict[str, str], timeout: float) -> bytes:
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", None, None)  # type: ignore[arg-type]

        for post, said in ((unreachable, "连不上飞书（timed out）"), (refused, "HTTP 503"), (self.post(b"<html>")[1], "看不懂"),
                           (self.post(b"[]")[1], "看不懂"), (self.post(b"{}")[1], "看不懂")):
            with self.subTest(said=said):
                with self.assertRaises(FeishuError) as raised:
                    feishu.send_text(WEBHOOK, "", "x", post=post)
                self.assertIn(said, raised.exception.detail)

    def test_nothing_is_posted_to_another_address(self) -> None:
        calls, post = self.post()
        with self.assertRaises(FeishuError):
            feishu.send_text("https://example.com/hook", "", "x", post=post)
        self.assertEqual(calls, [])


class NotifyConfigCase(unittest.TestCase):
    def test_off_until_there_is_a_webhook(self) -> None:
        config = NotifyConfig()
        self.assertEqual((config.on_stop, config.on_error), (True, True))
        self.assertFalse(config.wants("stop") or config.wants("error") or config.wants("test"))
        config = NotifyConfig(feishu_webhook=WEBHOOK, on_error=False)
        self.assertEqual((config.wants("stop"), config.wants("error"), config.wants("test")), (True, False, True))
        self.assertFalse(config.wants("boss_net"))
        self.assertFalse(NotifyConfig(boss_net_threshold=100).wants("boss_net"))
        self.assertTrue(NotifyConfig(feishu_webhook=WEBHOOK, boss_net_threshold=100).wants("boss_net"))

    def test_what_cannot_be_saved(self) -> None:
        self.assertIsNone(notify_problem(NotifyConfig()))
        self.assertIsNone(notify_problem(NotifyConfig(feishu_webhook=WEBHOOK, feishu_secret="k3yabc")))
        self.assertIn("open.feishu.cn", notify_problem(NotifyConfig(feishu_webhook="https://example.com/x")))
        self.assertIn("签名密钥", notify_problem(NotifyConfig(feishu_webhook=WEBHOOK, feishu_secret="k3y abc")))
        self.assertIn("签名密钥", notify_problem(NotifyConfig(feishu_secret="S" * 201)))

    def test_read_from_the_file(self) -> None:
        self.assertEqual(notify_from_json(None), NotifyConfig())
        self.assertEqual(notify_from_json([1]), NotifyConfig())
        read = notify_from_json({"feishu_webhook": f"  {WEBHOOK}\n", "on_stop": False, "on_error": "yes", "more": 1})
        self.assertEqual(read, NotifyConfig(feishu_webhook=WEBHOOK, on_stop=False, on_error=True))
        self.assertEqual(notify_from_json({"boss_net_threshold": True}, read), read)
        # 地址不是飞书的：整份不要，不往别处发
        self.assertEqual(notify_from_json({"feishu_webhook": "https://example.com/x", "on_stop": False}),
                         NotifyConfig())


class BossNetAlertsCase(unittest.TestCase):
    def test_first_crossing_of_each_multiple_in_both_directions(self) -> None:
        alerts = BossNetAlerts()
        for net in (0, 99.9, -99.9):
            self.assertIsNone(alerts.update(net, 100))
        self.assertIn("已达提醒线 +100", alerts.update(100, 100))
        for net in (100, 90, 110, 199.9):
            self.assertIsNone(alerts.update(net, 100))
        self.assertIn("已达提醒线 +200", alerts.update(201, 100))
        self.assertIn("已达提醒线 -100", alerts.update(-100, 100))
        self.assertIn("已达提醒线 -200", alerts.update(-200, 100))
        for net in (-50, -200, 0, 210):
            self.assertIsNone(alerts.update(net, 100))
        self.assertIn("已达提醒线 +300", alerts.update(300, 100))

    def test_multiple_levels_in_one_update_and_changes_of_threshold(self) -> None:
        alerts = BossNetAlerts()
        self.assertIsNone(alerts.update(500, 0))
        self.assertIn("跨过 3 条提醒线（+100 至 +300，每 100 次一档）", alerts.update(329, 100))
        self.assertIn("跨过 2 条提醒线（+400 至 +500，每 100 次一档）", alerts.update(500, 100))
        self.assertIn("跨过 2 条提醒线（-100 至 -200，每 100 次一档）", alerts.update(-205, 100))
        self.assertIn("已达提醒线 -150", alerts.update(-205, 150))
        self.assertIsNone(alerts.update(-205, 100))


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
        self.notifier.set_config(NotifyConfig(feishu_webhook=WEBHOOK, feishu_secret="k3yabc"))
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
        self.assertEqual(self.outbox.wait(2), [(WEBHOOK, "k3yabc", PREFIX + "第一条"), (WEBHOOK, "k3yabc", PREFIX + "第二条")])
        self.assertEqual(set(threads), {"whack-notify"})
        self.notifier.close(2.0)
        last = self.notifier.last
        self.assertEqual((last.kind, last.ok, last.error), ("error", True, None))

    def test_only_the_kinds_that_are_wanted(self) -> None:
        self.notifier.set_config(NotifyConfig(feishu_webhook=WEBHOOK, on_stop=False))
        self.assertFalse(self.notifier.post("stop", "停了"))
        self.assertTrue(self.notifier.post("error", "出错了"))
        self.assertEqual([text for _, _, text in self.outbox.wait()], [PREFIX + "出错了"])

    def test_a_message_that_fails_is_remembered_and_the_next_one_still_goes(self) -> None:
        self.notifier.set_config(NotifyConfig(feishu_webhook=WEBHOOK))
        self.outbox.fail = "连不上飞书"
        with logs_on(), self.assertLogs("whack.notify", level="WARNING") as logs:
            self.notifier.post("stop", "第一条")
            self.outbox.wait(1)
            self.notifier.close(2.0)
        self.assertIn("连不上飞书", "\n".join(logs.output))
        last = self.notifier.last
        self.assertEqual((last.kind, last.ok, last.error), ("stop", False, "连不上飞书"))
        self.outbox.fail = None
        self.notifier.post("stop", "第二条")
        self.assertEqual(len(self.outbox.wait(2)), 2)
        self.notifier.close(2.0)
        self.assertTrue(self.notifier.last.ok)

    def test_too_many_waiting_are_dropped_not_waited_for(self) -> None:
        self.notifier.set_config(NotifyConfig(feishu_webhook=WEBHOOK))
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.notifier.send = lambda webhook, secret, text: (gate.wait(5.0), self.outbox(webhook, secret, text))[1]
        started = time.monotonic()
        accepted = [self.notifier.post("stop", f"第 {index} 条") for index in range(40)]
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(accepted[0])
        self.assertFalse(accepted[-1])
        self.assertLessEqual(sum(accepted), 21)  # 正在发的一条，加上排着的 20 条

    def test_threshold_alerts_leave_room_for_a_stop_report(self) -> None:
        self.notifier.set_config(NotifyConfig(feishu_webhook=WEBHOOK, boss_net_threshold=1))
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.notifier.send = lambda *args: (gate.wait(5), self.outbox(*args))
        accepted = [self.notifier.post("boss_net", "提醒") for _ in range(40)]
        self.assertFalse(accepted[-1])
        self.assertTrue(self.notifier.post("stop", "本场总结"))
        gate.set()
        self.notifier.close()
        self.assertEqual(self.outbox.sent[-1][2], PREFIX + "本场总结")

    def test_a_test_message_goes_now_with_what_is_given(self) -> None:
        """「发一条测试」用页面上填的，不看存着的（这里存着的是空的），也不改它。"""
        self.notifier.test(WEBHOOK, "k3yabc")
        [(webhook, secret, text)] = self.outbox.sent
        self.assertEqual((webhook, secret), (WEBHOOK, "k3yabc"))
        self.assertTrue(text.startswith("【来财】测试消息"))
        self.assertEqual((self.notifier.last.kind, self.notifier.last.ok), ("test", True))
        self.assertEqual(self.notifier.config, NotifyConfig())
        self.outbox.fail = "关键词不对"
        with self.assertRaises(FeishuError):
            self.notifier.test(WEBHOOK, "")
        self.assertEqual((self.notifier.last.ok, self.notifier.last.error), (False, "关键词不对"))

    def test_the_settings_are_kept_in_their_own_file(self) -> None:
        config = NotifyConfig(feishu_webhook=WEBHOOK, feishu_secret="k3yabc", on_error=False, boss_net_threshold=100)
        with logs_on(), self.assertLogs("whack.notify", level="INFO") as logs:
            self.notifier.set_config(config)
        # 地址和密钥不进日志
        self.assertNotIn("0123abcd", "\n".join(logs.output))
        self.assertNotIn("k3yabc", "\n".join(logs.output))
        self.assertEqual(json.loads((self.directory / "notify.json").read_text(encoding="utf-8")), config.to_json())
        self.assertFalse((self.directory / "config.json").exists())
        self.assertEqual(self.make().config, config)  # 重启以后还在

    def test_closing_waits_for_what_is_already_queued(self) -> None:
        self.notifier.set_config(NotifyConfig(feishu_webhook=WEBHOOK))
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
        self.assertEqual(body["notify"], {"feishu_webhook": "", "feishu_secret": "", "on_stop": True,
                                          "on_error": True, "boss_net_threshold": 0})
        self.assertIsNone(body["last"])

    def test_saved_and_kept_apart_from_the_tunables(self) -> None:
        response = self.client.put("/api/whack/notify", json={"feishu_webhook": f" {WEBHOOK} ", "on_error": False,
                                                              "boss_net_threshold": 100})
        self.assertEqual(response.status_code, 200, response.text)
        saved = {"feishu_webhook": WEBHOOK, "feishu_secret": "", "on_stop": True, "on_error": False,
                 "boss_net_threshold": 100}
        self.assertEqual(response.json()["notify"], saved)
        # 只传要改的
        self.assertEqual(self.client.put("/api/whack/notify", json={"feishu_secret": "k3yabc"}).json()["notify"],
                         {**saved, "feishu_secret": "k3yabc"})
        # 恢复默认参数不动它；参数里也没有它
        reset = self.client.delete("/api/whack/config")
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertNotIn("feishu_webhook", reset.json()["config"])
        self.assertEqual(self.client.get("/api/whack/notify").json()["notify"], {**saved, "feishu_secret": "k3yabc"})
        # 地址清空：不发了
        cleared = self.client.put("/api/whack/notify", json={"feishu_webhook": ""})
        self.assertEqual(cleared.json()["notify"]["feishu_webhook"], "")

    def test_what_cannot_be_saved(self) -> None:
        for body in ({"feishu_webhook": "https://example.com/hook"}, {"feishu_webhook": "x" * 301},
                     {"feishu_secret": "k3y abc"}, {"on_stop": "maybe"}, {"webhook": WEBHOOK}):
            with self.subTest(body=body):
                self.assertFails(self.client.put("/api/whack/notify", json=body), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/whack/notify").json()["notify"]["feishu_webhook"], "")

    def test_threshold_is_a_nonnegative_integer(self) -> None:
        for value in (1_000_000, -1, 1.5, True, "100", 1_000_001, 0):
            with self.subTest(value=value):
                response = self.client.put("/api/whack/notify", json={"boss_net_threshold": value})
                if value in (1_000_000, 0):
                    self.assertEqual(response.json()["notify"]["boss_net_threshold"], value)
                else:
                    self.assertFails(response, 422, "VALIDATION_ERROR")
                    self.assertEqual(self.engine.notify.config.boss_net_threshold, 1_000_000)

    def test_a_test_message_with_what_is_typed_before_saving(self) -> None:
        response = self.client.post("/api/whack/notify/test", json={"feishu_webhook": WEBHOOK, "feishu_secret": "k3yabc"})
        self.assertEqual(response.status_code, 200, response.text)
        [(webhook, secret, text)] = self.outbox.sent
        self.assertEqual((webhook, secret), (WEBHOOK, "k3yabc"))
        self.assertIn("测试消息", text)
        last = response.json()["last"]
        self.assertEqual((last["kind"], last["ok"], last["error"]), ("test", True, None))
        self.assertEqual(response.json()["notify"]["feishu_webhook"], "")  # 试一下不等于保存

    def test_a_test_message_with_what_is_saved(self) -> None:
        self.client.put("/api/whack/notify", json={"feishu_webhook": WEBHOOK, "feishu_secret": "k3yabc"})
        self.assertEqual(self.client.post("/api/whack/notify/test").status_code, 200)
        self.assertEqual(self.client.post("/api/whack/notify/test", json={"feishu_webhook": OTHER}).status_code, 200)
        self.assertEqual([(webhook, secret) for webhook, secret, _ in self.outbox.sent],
                         [(WEBHOOK, "k3yabc"), (OTHER, "k3yabc")])

    def test_a_test_message_that_cannot_go(self) -> None:
        body = self.assertFails(self.client.post("/api/whack/notify/test"), 422, "VALIDATION_ERROR")
        self.assertIn("还没有填", body["detail"])
        self.assertFails(self.client.post("/api/whack/notify/test", json={"feishu_webhook": "https://example.com/x"}),
                         422, "VALIDATION_ERROR")
        self.assertEqual(self.outbox.sent, [])
        self.outbox.fail = "机器人的安全设置是「自定义关键词」"
        body = self.assertFails(self.client.post("/api/whack/notify/test", json={"feishu_webhook": WEBHOOK}),
                                502, "WHACK_NOTIFY_FAILED")
        self.assertEqual(body["detail"], "机器人的安全设置是「自定义关键词」")
        last = self.client.get("/api/whack/notify").json()["last"]
        self.assertEqual((last["kind"], last["ok"], last["error"]), ("test", False, "机器人的安全设置是「自定义关键词」"))


class StopReportCase(unittest.TestCase):
    def test_actual_time_across_midnight_and_balance_change(self) -> None:
        session = _Session(7, 20.0, "2026-12-18T23:20:00-07:00", t_end=3930.0,
                           ended_at="2026-12-19T00:25:10-07:00", balance_start=1_000_000, balance=1_123_456)
        report = WhackEngine._stop_report(session, "时间到", "平板")
        self.assertIn("本场用时 1 小时 5 分 10 秒", report)
        self.assertIn("本场盈亏 +123,456 金币（+12.35%）", report)
        self.assertIn("起止时间 12-18 23:20:00 → 12-19 00:25:10", report)

    def test_unknown_balance_is_not_break_even(self) -> None:
        session = _Session(8, 1.0, "2026-12-19T00:00:00-07:00", t_end=61.0, ended_at="2026-12-19T00:01:00-07:00")
        self.assertIn("未读到余额", WhackEngine._stop_report(session, "时间到", "平板"))
        session.balance_start = session.balance = 0
        self.assertIn("本场盈亏 0 金币（持平）", WhackEngine._stop_report(session, "时间到", "平板"))
        session.balance = 10
        self.assertIn("本场盈亏 +10 金币\n", WhackEngine._stop_report(session, "时间到", "平板"))


class NotifyEngineCase(StakeCase):
    """引擎什么时候发：大怪盈亏达标、自动停止、点击中出错。自己按的停止、没在点击时断开的不发。"""

    def setUp(self) -> None:
        super().setUp()
        self.engine.notify.send = self.outbox = Outbox()
        response = self.client.put("/api/whack/notify", json={"feishu_webhook": WEBHOOK})
        self.assertEqual(response.status_code, 200, response.text)

    def play(self, script: list[Spawn], **config) -> tuple:
        game = self.game(script, stake=1000)
        game.settlements = {LION: 123_400}
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, **config})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game, GameDetector(game, names=SETTLED_NAMES))
        return game, self.begin()

    LION_AND_DOG = [Spawn(0.3, -2, LION, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)]

    def test_boss_net_notifies_both_ways_and_keeps_tapping(self) -> None:
        """先到 −3，再跳到 +119.4，继续点小狗。关闭另外两种通知不影响提醒。"""
        self.client.put("/api/whack/notify", json={"boss_net_threshold": 3, "on_stop": False, "on_error": False})
        _, session = self.play(self.LION_AND_DOG)
        self.wait_for(lambda status: status["session"]["boss_paid"] == 1, timeout=15)
        [(_, _, loss), (_, _, gain)] = self.outbox.wait(2)
        self.assertEqual(loss.splitlines()[0], "【来财】大怪盈亏提醒：当前 -3，已达提醒线 -3")
        self.assertEqual(gain.splitlines()[0], "【来财】大怪盈亏提醒：当前 +119，跨过 39 条提醒线（+3 至 +117，每 3 次一档）")
        self.assertIn("大怪盈亏 +119（倍数 123 − 击打 4）", gain)
        taps = self.status()["session"]["taps"]
        status = self.wait_for(lambda status: status["session"]["taps"] > taps)
        self.assertEqual(status["session"]["id"], session)
        self.assertEqual(len(self.outbox.sent), 2)
        self.assertEqual(self.client.get("/api/whack/notify").json()["last"]["kind"], "boss_net")

    def test_boss_net_uses_live_settings_and_starts_fresh_each_session(self) -> None:
        self.client.put("/api/whack/notify", json={"boss_net_threshold": 2})
        self.play([Spawn(0.3, -2, LION, 999, lifetime=LONG)])
        sent = self.outbox.wait(2)
        self.assertIn("已达提醒线 -2", sent[0][2])
        self.assertIn("已达提醒线 -4", sent[1][2])
        self.client.put("/api/whack/notify", json={"boss_net_threshold": 0})
        self.wait_for(lambda status: status["session"]["boss_taps"] >= 7)
        self.assertEqual(self.client.post("/api/whack/stop").status_code, 200)
        self.assertEqual(len(self.outbox.sent), 2)
        self.client.put("/api/whack/notify", json={"boss_net_threshold": 2})
        self.begin()
        self.assertEqual(len(self.outbox.wait(3)), 3)
        self.assertIn("已达提醒线 -2", self.outbox.sent[-1][2])

    def test_boss_net_and_auto_stop_together_send_one_message(self) -> None:
        self.client.put("/api/whack/notify", json={"boss_net_threshold": 100})
        self.play(self.LION_AND_DOG, stop_profit=119)
        self.wait_for(lambda status: status["session"] is None, timeout=15)
        self.engine.notify.close()
        [(_, _, text)] = self.outbox.sent
        self.assertIn("已自动停止点击", text)
        self.assertIn("大怪盈亏 +119", text)

    def test_an_automatic_stop_is_told(self) -> None:
        """狮子 4 下赢回 123.4 倍，设 119 就停：消息里是页面上的那句提示，和这次点击的数。"""
        self.play(self.LION_AND_DOG, stop_profit=119)
        status = self.wait_for(lambda status: status["session"] is None, timeout=15)
        [(webhook, secret, text)] = self.outbox.wait()
        self.assertEqual((webhook, secret), (WEBHOOK, ""))
        lines = text.split("\n")
        ended = status["last_session"]
        self.assertEqual(lines[0], f"【来财】自动停止 · 第 {ended['id']} 场总结")
        self.assertRegex(lines[1], r"^本场用时 \d+ 秒$")
        self.assertIn("本场盈亏", lines[2])
        self.assertEqual(lines[3], f"余额 {ended['balance_start']:,} → {ended['balance']:,} 金币")
        self.assertEqual(lines[5], f"共点击 {ended['taps']:,} 下，打掉 {ended['killed']:,} 只")
        self.assertEqual(lines[6], "大怪盈亏 +119（倍数 123 − 击打 4）")
        self.assertEqual(lines[7], "停止原因 " + status["notice"])
        self.assertEqual(lines[8], "设备 fake phone")
        time.sleep(0.3)
        self.assertEqual(len(self.outbox.sent), 1)  # 只发一条
        last = self.client.get("/api/whack/notify").json()["last"]
        self.assertEqual((last["kind"], last["ok"]), ("stop", True))

    def test_auto_stop_reports_a_loss_in_coins_without_a_boss(self) -> None:
        game, _ = self.play([], stop_loss_pct=20)
        self.wait_for(lambda status: status["session"]["balance_start"] == 843_000)
        game.table.balance = 600_000
        self.wait_for(lambda status: status["session"] is None)
        [(_, _, report)] = self.outbox.wait()
        self.assertIn("本场盈亏 -243,000 金币（-28.83%）", report)
        self.assertIn("余额 843,000 → 600,000 金币", report)
        self.assertNotIn("大怪盈亏", report)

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
        self.assertEqual(lines[0], f"【来财】点击中出错，已经停下：{status['error']}")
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
        self.outbox.fail = "连不上飞书"
        self.play(self.LION_AND_DOG, stop_profit=119)
        status = self.wait_for(lambda status: status["session"] is None, timeout=15)
        self.outbox.wait()
        time.sleep(0.2)
        self.assertEqual((status["state"], status["error"]), ("connected", None))  # 照常停下，照常连着
        last = self.client.get("/api/whack/notify").json()["last"]
        self.assertEqual((last["kind"], last["ok"], last["error"]), ("stop", False, "连不上飞书"))
