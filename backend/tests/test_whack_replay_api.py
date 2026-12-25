"""来财复盘的接口（/api/whack/replay）和替它算重活的那个进程（replay_worker）。不用连设备。

对局用 tests.test_whack_replay 的 Scene 造，经应用自己的 WhackStore 写进库；接口回来的数和直接调 replay 里的
函数对。
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from app.core import errors
from app.services.whack import replay, replay_worker
from app.services.whack.config import DEFAULT_HOLES, ConfigFiles
from app.services.whack.stake_rules import EXAMPLE_PLANS, MAX_PLANS, plan_from_json, plan_to_json
from tests.support import AppCase
from tests.test_whack_replay import Scene, three

BACKEND = Path(__file__).resolve().parents[1]
URL = "/api/whack/replay"


def plan_json(plan_id: str = "p1", name: str = "超时升一档", base: int = 50_000, **more: Any) -> dict[str, Any]:
    """一个合格的方案，规范形式（接口读回来就是这个样子）。"""
    return {"id": plan_id, "name": name, "base": base, "floor": 10_000, "cap": 200_000, "bankroll": 0,
            "stop_gain_wan": 0, "stop_gain_pct": 0, "stop_loss_wan": 0, "chase": 0,
            "rules": [{"id": "r1", "on": True, "when": {"kind": "timeout", "count": 1, "streak": True},
                       "then": {"kind": "step", "by": 1}}], **more}


class ReplayApiCase(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.engine = self.client.app.state.runtime.whack
        self.path = self.engine.store.path

    def play(self, scene: Scene | None = None, **options: Any) -> int:
        """往库里写一场，返回它的编号。"""
        return (scene or three(Scene())).write(self.engine.store, **options)

    def post(self, name: str, body: dict[str, Any]):
        return self.client.post(f"{URL}/{name}", json=body)

    def ok(self, response) -> dict[str, Any]:
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIs(body.pop("ok"), True)
        return body

    def as_json(self, value: Any) -> Any:
        """直接调函数得到的结果，过一遍 JSON：和接口回来的才比得了。"""
        return json.loads(json.dumps(value))


class PlansCase(ReplayApiCase):
    def test_nothing_saved_yet(self) -> None:
        book = self.ok(self.client.get(f"{URL}/plans"))
        self.assertEqual(book["plans"], [])
        self.assertEqual([plan["id"] for plan in book["examples"]], ["ex-timeout", "ex-net", "ex-payout", "ex-flat"])
        self.assertEqual(book["examples"], [plan_to_json(plan) for plan in EXAMPLE_PLANS])
        self.assertFalse((self.temp / "whack" / "replay_plans.json").exists())  # 读不建文件

    def test_plans_are_saved_whole_and_survive_a_restart(self) -> None:
        plans = [plan_json(), plan_json("p2", "一直用 10 万档", 100_000, rules=[], bankroll=100, stop_gain_wan=500,
                                        stop_gain_pct=18, stop_loss_wan=3000, chase=300)]
        saved = self.ok(self.client.put(f"{URL}/plans", json={"plans": plans}))
        self.assertEqual(saved["plans"], plans)
        self.assertEqual(len(saved["examples"]), 4)
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], plans)
        stored = json.loads((self.temp / "whack" / "replay_plans.json").read_text(encoding="utf-8"))
        self.assertEqual(stored, {"plans": plans})

        self.client.__exit__(None, None, None)
        self.client = self.start()
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], plans)
        # 整份替换：换成一个，原来的两个就没有了；清空也行
        only = [plan_json("p3", "另一个")]
        self.assertEqual(self.ok(self.client.put(f"{URL}/plans", json={"plans": only}))["plans"], only)
        self.assertEqual(self.ok(self.client.put(f"{URL}/plans", json={"plans": []}))["plans"], [])

    def test_fields_left_out_get_their_defaults(self) -> None:
        """没写的用默认值；条件里它的种类用不上的字段不看；名字去掉首尾空白；3.0 当 3。"""
        sent = {"id": "p1", "name": "  超时升一档  ", "base": 50_000.0, "floor": 10_000, "cap": 200_000,
                "rules": [{"id": "r1", "on": True, "when": {"kind": "timeout", "op": "lte", "value": 7},
                           "then": {"kind": "step", "by": 1.0, "stake": 100}}]}
        saved = self.ok(self.client.put(f"{URL}/plans", json={"plans": [sent]}))
        self.assertEqual(saved["plans"], [plan_json(bankroll=100)])

    def test_a_plan_that_breaks_the_rules_is_refused_with_the_sentence(self) -> None:
        good = plan_json()
        cases = [
            ([plan_json(name="   ")], "方案要有名字"),
            ([plan_json(base=30_000)], "起始档要是游戏里有的档"),
            ([plan_json(base=10_000, floor=50_000)], "最低档不能高于起始档"),
            ([plan_json(stop_gain_pct=-1)], "赚到本金的百分之几就停要在 0 到 10000 之间"),
            ([plan_json(chase=100_001)], "追分的倍数要在 0 到 100000 之间"),
            ([plan_json(chase=2.5)], "追分的倍数要在 0 到 100000 之间"),
            ([good, plan_json("p2", base=5)], "第 2 个方案：起始档要是游戏里有的档"),
            ([good, plan_json("p2", rules=[{"id": "r1", "on": True, "when": {"kind": "nope"},
                                            "then": {"kind": "stop"}}])], "第 2 个方案：第 1 条规则：不认识的条件"),
            ([plan_json(rules=[{"id": "r1", "on": True, "when": {"kind": "payout", "value": 0},
                                "then": {"kind": "base"}}])], "第 1 条规则：倍数要在 1 到 5000 之间"),
            ([good, plan_json()], "方案的 id 重复了"),
            ([plan_json(f"p{number}") for number in range(MAX_PLANS + 1)], f"方案最多 {MAX_PLANS} 个"),
        ]
        self.ok(self.client.put(f"{URL}/plans", json={"plans": [good]}))
        for plans, sentence in cases:
            with self.subTest(sentence=sentence):
                body = self.assertFails(self.client.put(f"{URL}/plans", json={"plans": plans}), 422, "VALIDATION_ERROR")
                self.assertEqual(body["detail"], sentence)
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], [good])  # 不合格的一个都没存

    def test_a_body_of_the_wrong_shape_is_refused(self) -> None:
        for body in ({"plans": [plan_json(extra=1)]}, {"plans": [plan_json()], "more": 1}, {},
                     {"plans": [plan_json(base=True)]}, {"plans": [plan_json(base="50000")]},
                     {"plans": [plan_json(chase=True)]}, {"plans": [plan_json(stop_gain_pct="18")]},
                     {"plans": [{**plan_json(), "rules": [{"id": "r1", "on": 1, "when": {"kind": "high"},
                                                          "then": {"kind": "stop"}}]}]},
                     {"plans": [{**plan_json(), "rules": [{"id": "r1", "on": True, "when": {"kind": "high", "x": 1},
                                                          "then": {"kind": "stop"}}]}]}):
            with self.subTest(body=body):
                self.assertFails(self.client.put(f"{URL}/plans", json=body), 422, "VALIDATION_ERROR")
        self.assertFalse((self.temp / "whack" / "replay_plans.json").exists())

    def test_a_damaged_file_reads_as_what_can_be_read(self) -> None:
        file = self.temp / "whack" / "replay_plans.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{不是 JSON", encoding="utf-8")
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], [])
        file.write_text(json.dumps({"plans": [plan_json(), {"id": "坏的"}, plan_json(), plan_json("p2", "第二个")]},
                                   ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], [plan_json(), plan_json("p2", "第二个")])
        file.write_text("[1, 2]", encoding="utf-8")
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], [])

    def test_a_file_that_cannot_be_read_right_now(self) -> None:
        """文件在、但这一刻读不了（被别的程序占着）：报出来，不当成一个方案都没有。页面存方案是读出来、改一个、整份存
        回去，当成没有就把原来的都冲掉了。"""
        plans = [plan_json(), plan_json("p2", "第二个")]
        self.ok(self.client.put(f"{URL}/plans", json={"plans": plans}))
        busy = mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied"))
        with busy:
            body = self.assertFails(self.client.get(f"{URL}/plans"), 500, "STORAGE_ERROR")
        self.assertEqual(body["detail"], "读写保存目录失败：Permission denied")
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], plans)  # 能读了就又有了
        # 存好以后回的就是存下来的那一份，不再去读一遍文件
        with busy:
            self.assertEqual(self.ok(self.client.put(f"{URL}/plans", json={"plans": plans[:1]}))["plans"], plans[:1])
        self.assertEqual(self.ok(self.client.get(f"{URL}/plans"))["plans"], plans[:1])

    def test_the_other_settings_still_fall_back_when_they_cannot_be_read(self) -> None:
        """只有方案这样报出来：别的设置文件读不了时照旧用默认值。"""
        files = ConfigFiles(self.temp / "whack")
        files.save_holes(replace(DEFAULT_HOLES, radius=0.12))
        self.assertEqual(files.load_holes().radius, 0.12)
        with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(files.load_holes(), DEFAULT_HOLES)
            with self.assertRaises(PermissionError):
                files.load_replay_plans()

    def test_a_disk_that_cannot_be_written(self) -> None:
        with mock.patch("app.services.whack.config.ConfigFiles.save_replay_plans", side_effect=OSError(28, "磁盘满了")):
            self.assertFails(self.client.put(f"{URL}/plans", json={"plans": [plan_json()]}), 500, "STORAGE_ERROR")


class SessionsCase(ReplayApiCase):
    def test_nothing_recorded_yet(self) -> None:
        self.assertEqual(self.ok(self.client.get(f"{URL}/sessions")), {"running": None, "sessions": []})

    def test_the_sessions_newest_first(self) -> None:
        first = self.play()
        second = self.play(end=None)
        listed = self.ok(self.client.get(f"{URL}/sessions"))
        self.assertIsNone(listed["running"])  # 引擎没在打：库里没结束的那一场是上次中途停的
        self.assertEqual([row["id"] for row in listed["sessions"]], [second, first])
        with replay.opened(self.path) as connection:
            self.assertEqual(listed["sessions"], self.as_json(replay.list_sessions(connection)))
        row = listed["sessions"][1]
        self.assertEqual((row["bosses"], row["kills"], row["timeouts"], row["start"], row["end"], row["lasted_s"]),
                         (3, 2, 1, 50_000_000, 50_200_000, 70.0))
        self.assertIsNone(listed["sessions"][0]["ended_at"])

    def test_the_session_being_played(self) -> None:
        session = self.play(end=None)
        with mock.patch.object(self.engine, "snapshot", return_value={"session": {"id": session, "ended_at": None}}):
            self.assertEqual(self.ok(self.client.get(f"{URL}/sessions"))["running"], session)
        with mock.patch.object(self.engine, "snapshot",
                               return_value={"session": {"id": session, "ended_at": "2026-12-24T10:00:00+08:00"}}):
            self.assertIsNone(self.ok(self.client.get(f"{URL}/sessions"))["running"])

    def test_a_database_that_cannot_be_read(self) -> None:
        self.play()
        with mock.patch("app.services.whack.replay.list_sessions", side_effect=sqlite3.OperationalError("locked")):
            body = self.assertFails(self.client.get(f"{URL}/sessions"), 500, "WHACK_REPLAY_FAILED")
        self.assertEqual(body["detail"], "读不了对局的记录，过一会儿再试")


class RunCase(ReplayApiCase):
    def test_no_such_session(self) -> None:
        body = self.assertFails(self.post("run", {"session_id": 7, "plan": None}), 404, "NOT_FOUND")
        self.assertEqual(body["detail"], "没有这一场的记录")
        session = self.play()
        self.assertFails(self.post("run", {"session_id": session + 1, "plan": plan_json()}), 404, "NOT_FOUND")
        self.assertFails(self.post("run", {"session_id": 0, "plan": None}), 422, "VALIDATION_ERROR")

    def test_a_session_without_a_plan(self) -> None:
        session = self.play()
        out = self.ok(self.post("run", {"session_id": session, "plan": None}))
        with replay.opened(self.path) as connection:
            self.assertEqual(out, self.as_json(replay.run_session(connection, session, None)))
        self.assertEqual(set(out), {"session", "actual", "base", "rule", "diff", "fires", "stopped", "bosses", "bonuses",
                                    "curve", "lanes", "notes"})
        self.assertEqual((out["base"], out["rule"], out["diff"], out["fires"], out["lanes"]["rule"]),
                         (None, None, None, [], None))
        self.assertEqual(out["actual"]["gain"], 200_000)
        # 请求里不带 plan 也一样
        self.assertEqual(self.ok(self.post("run", {"session_id": session})), out)

    def test_a_session_with_a_plan(self) -> None:
        scene = three(Scene())
        scene.key(32.4375, 100_000, 50)
        session = self.play(scene)
        sent = plan_json()
        out = self.ok(self.post("run", {"session_id": session, "plan": sent}))
        with replay.opened(self.path) as connection:
            self.assertEqual(out, self.as_json(replay.run_session(connection, session, plan_from_json(sent))))
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 1}])
        self.assertEqual(set(out["bosses"][0]), {
            "id", "class_name", "slot", "result", "reason", "ours", "t_appear", "t_first", "t_last", "t_decided", "sent",
            "paid", "controlled", "payout", "payout_note", "net", "actual", "rule", "fired", "stake_after"})
        self.assertEqual(out["bonuses"], [{"id": out["bonuses"][0]["id"], "t": 32.44, "stake": 100_000, "payout": 50.0,
                                           "reward": 5_000_000, "scaled": True, "rule_reward": 2_500_000}])
        self.assertEqual(set(out["notes"]), {"labels", "estimated", "odd", "refigured", "uncredited", "vaults",
                                             "vaults_scaled", "ledger_gap"})

    def test_the_chase_of_the_plan_is_used(self) -> None:
        """方案里的追分和「赚到本金的百分之几就停」接口照传：一只狮子 12 下超时（实际 10 万档），起始档 5 万、
        赚 20 万就停、追分 5 倍：5 万 6 下、10 万 5 下、20 万 1 下；不追分时 12 下都是 5 万。"""
        scene = Scene()
        scene.add(10.125, 12, stake=100_000, name="狮子", slot=-3)
        session = self.play(scene)
        sent = plan_json(rules=[], stop_gain_wan=20, chase=5)
        out = self.ok(self.post("run", {"session_id": session, "plan": sent}))
        with replay.opened(self.path) as connection:
            self.assertEqual(out, self.as_json(replay.run_session(connection, session, plan_from_json(sent))))
        self.assertEqual([(lane[2], lane[3]) for lane in out["lanes"]["rule"]], [(50_000, 6), (100_000, 5), (200_000, 1)])
        self.assertEqual((out["rule"]["gain"], out["base"]["gain"]), (-1_000_000, -1_000_000))
        plain = self.ok(self.post("run", {"session_id": session, "plan": plan_json(rules=[], stop_gain_wan=20)}))
        self.assertEqual(plain["rule"]["gain"], -600_000)
        # 赚到本金（5000 万）的 1% 就停：目标 50 万，比 20 万远，追得更早
        share = self.ok(self.post("run", {"session_id": session, "plan": plan_json(rules=[], stop_gain_pct=1, chase=5)}))
        self.assertEqual([(lane[2], lane[3]) for lane in share["lanes"]["rule"]][0], (100_000, 5))

    def test_a_stop_is_reported(self) -> None:
        session = self.play()
        stop = plan_json(base=100_000, rules=[{"id": "r9", "on": True, "when": {"kind": "timeout"},
                                               "then": {"kind": "stop"}}])
        out = self.ok(self.post("run", {"session_id": session, "plan": stop}))
        self.assertEqual((out["stopped"]["why"], out["stopped"]["rule_id"], out["rule"]["gain"]),
                         ("rule", "r9", 400_000))
        self.assertIsNone(out["curve"][-1][2])

    def test_a_plan_that_breaks_the_rules(self) -> None:
        session = self.play()
        body = self.assertFails(self.post("run", {"session_id": session, "plan": plan_json(cap=10_000)}),
                                422, "VALIDATION_ERROR")
        self.assertEqual(body["detail"], "最高档不能低于起始档")
        self.assertFails(self.post("run", {"session_id": session, "plan": plan_json(), "more": 1}),
                         422, "VALIDATION_ERROR")

    def test_a_database_that_cannot_be_read(self) -> None:
        session = self.play()
        with mock.patch("app.services.whack.replay.run_session", side_effect=sqlite3.DatabaseError("malformed")):
            self.assertFails(self.post("run", {"session_id": session, "plan": None}), 500, "WHACK_REPLAY_FAILED")


class RunAllCase(ReplayApiCase):
    def test_every_session_in_another_process(self) -> None:
        """真的起一次子进程：数和直接调 replay.run_all 一样。"""
        first = self.play()
        idle = Scene()
        idle.add(10.125, 4, stake=1_000, name="老鼠", slot=3)
        second = self.play(idle)
        sent = plan_json()
        out = self.ok(self.post("run-all", {"plan": sent}))
        with replay.opened(self.path) as connection:
            direct = self.as_json(replay.run_all(connection, plan_from_json(sent)))
        self.assertGreaterEqual(out.pop("took_ms"), 0)
        direct.pop("took_ms")
        self.assertEqual(out, direct)
        self.assertEqual([row["id"] for row in out["sessions"]], [first])
        self.assertEqual(out["skipped"], [{"id": second, "why": "empty"}])
        self.assertEqual((out["total"]["sessions"], out["total"]["rule"]["gain"], out["worse"]), (1, 0, 1))

    def test_the_job_that_is_handed_over(self) -> None:
        session = self.play(end=None)
        sent = plan_json()
        answer = {"sessions": [], "total": {"sessions": 0, **dict.fromkeys(("actual", "base", "rule"), {
            "gain": None, "boss_cost": 0, "boss_reward": 0, "taps": 0, "kills": 0, "timeouts": 0})},
            "better": 0, "worse": 0, "same": 0, "fires": [{"rule_id": "r1", "count": 0}],
            "skipped": [{"id": session, "why": "running"}], "took_ms": 3}
        with mock.patch.object(self.engine, "snapshot", return_value={"session": {"id": session, "ended_at": None}}), \
                mock.patch.object(replay_worker, "call", return_value=answer) as call:
            out = self.ok(self.post("run-all", {"plan": sent}))
        self.assertEqual(out, answer)
        call.assert_called_once_with({"db": str(self.path), "job": "run_all", "plan": sent, "skip": [session]})
        with mock.patch.object(replay_worker, "call", return_value=answer) as call:
            self.ok(self.post("run-all", {"plan": sent}))
        self.assertEqual(call.call_args.args[0]["skip"], [])  # 没在打：一场都不跳

    def test_the_other_process_fails(self) -> None:
        with mock.patch.object(replay_worker, "call", side_effect=replay_worker.WorkerError("算了太久，已经停了")):
            body = self.assertFails(self.post("run-all", {"plan": plan_json()}), 500, "WHACK_REPLAY_FAILED")
        self.assertEqual(body["detail"], "算了太久，已经停了")
        # 出过错以后还能再算
        self.assertEqual(self.ok(self.post("run-all", {"plan": plan_json()}))["sessions"], [])

    def test_a_plan_is_required_and_checked_before_anything_is_started(self) -> None:
        with mock.patch.object(replay_worker, "call") as call:
            self.assertFails(self.post("run-all", {}), 422, "VALIDATION_ERROR")
            self.assertFails(self.post("run-all", {"plan": None}), 422, "VALIDATION_ERROR")
            body = self.assertFails(self.post("run-all", {"plan": plan_json(name="")}), 422, "VALIDATION_ERROR")
        self.assertEqual(body["detail"], "方案要有名字")
        call.assert_not_called()

    def test_nothing_recorded_yet(self) -> None:
        out = self.ok(self.post("run-all", {"plan": plan_json()}))
        self.assertEqual((out["sessions"], out["skipped"], out["total"]["sessions"]), ([], [], 0))


class ShuffleCase(ReplayApiCase):
    def test_one_session_is_shuffled_in_this_process(self) -> None:
        session = self.play()
        sent = plan_json()
        with mock.patch.object(replay_worker, "call") as call:
            out = self.ok(self.post("shuffle", {"plan": sent, "session_id": session, "times": 50, "seed": 7}))
        call.assert_not_called()
        with replay.opened(self.path) as connection:
            direct = replay.shuffle(connection, plan_from_json(sent), session_id=session, times=50, seed=7)
        self.assertEqual(out, self.as_json(direct))
        self.assertEqual((out["session_id"], out["times"], out["seed"], out["sessions"], out["bosses"], out["real"]),
                         (session, 50, 7, 1, 3, -100_000))
        self.assertEqual(set(out["bins"][0]), {"from", "to", "count"})
        # 次数和种子不给：200 次、种子 1
        plain = self.ok(self.post("shuffle", {"plan": sent, "session_id": session}))
        self.assertEqual((plain["times"], plain["seed"]), (200, 1))

    def test_every_session_goes_to_the_other_process(self) -> None:
        self.play()
        running = self.play(end=None)
        sent = plan_json()
        answer = {"session_id": None, "times": 20, "seed": 3, "sessions": 1, "bosses": 3, "real": -100_000,
                  "mean": 1, "sd": 2, "p5": -3, "p50": 4, "p95": 5, "low": -6, "high": 7, "rank": 12.5,
                  "bins": [{"from": -6, "to": 7, "count": 20}]}
        with mock.patch.object(self.engine, "snapshot", return_value={"session": {"id": running, "ended_at": None}}), \
                mock.patch.object(replay_worker, "call", return_value=answer) as call:
            out = self.ok(self.post("shuffle", {"plan": sent, "session_id": None, "times": 20, "seed": 3}))
        self.assertEqual(out, answer)
        call.assert_called_once_with({"db": str(self.path), "job": "shuffle", "plan": sent, "skip": [running],
                                      "session_id": None, "times": 20, "seed": 3})

    def test_every_session_for_real(self) -> None:
        first = self.play()
        self.play()
        sent = plan_json()
        out = self.ok(self.post("shuffle", {"plan": sent, "times": 20, "seed": 3}))
        with replay.opened(self.path) as connection:
            direct = replay.shuffle(connection, plan_from_json(sent), session_id=None, times=20, seed=3)
        self.assertEqual(out, self.as_json(direct))
        self.assertEqual((out["session_id"], out["sessions"], out["bosses"], out["real"]), (None, 2, 6, -200_000))
        self.assertNotEqual(first, None)

    def test_no_such_session_and_numbers_out_of_range(self) -> None:
        session = self.play()
        sent = plan_json()
        body = self.assertFails(self.post("shuffle", {"plan": sent, "session_id": session + 3}), 404, "NOT_FOUND")
        self.assertEqual(body["detail"], "没有这一场的记录")
        for more in ({"times": 0}, {"times": replay.SHUFFLE_TIMES_MAX + 1}, {"seed": -1}, {"seed": 2**31},
                     {"session_id": 0}, {"more": 1}):
            with self.subTest(more=more):
                self.assertFails(self.post("shuffle", {"plan": sent, "session_id": session, **more}),
                                 422, "VALIDATION_ERROR")
        self.assertFails(self.post("shuffle", {"session_id": session}), 422, "VALIDATION_ERROR")


class WorkerCase(ReplayApiCase):
    """替后端算重活的那个进程。"""

    def child(self, stdin: bytes) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "app.services.whack.replay_worker"],
                              input=stdin, capture_output=True, cwd=BACKEND, timeout=120)

    def job(self, **more: Any) -> dict[str, Any]:
        return {"db": str(self.path), "job": "run_all", "plan": plan_json(), "skip": [], **more}

    def test_a_job_done_in_this_process(self) -> None:
        first = self.play()
        second = self.play()
        with replay.opened(self.path) as connection:
            direct = replay.run_all(connection, plan_from_json(plan_json()), skip=[second])
            shuffled = replay.shuffle(connection, plan_from_json(plan_json()), session_id=None, times=10, seed=5)
            one = replay.shuffle(connection, plan_from_json(plan_json()), session_id=first, times=10, seed=5)
        done = replay_worker.run(self.job(skip=[second]))
        self.assertEqual({**done, "took_ms": 0}, {**direct, "took_ms": 0})
        self.assertEqual(done["skipped"], [{"id": second, "why": "running"}])
        self.assertEqual(replay_worker.run(self.job(job="shuffle", times=10, seed=5)), shuffled)
        self.assertEqual(replay_worker.run(self.job(job="shuffle", session_id=first, times=10, seed=5)), one)

    def test_a_job_that_cannot_be_done(self) -> None:
        self.play()
        for job, sentence in ((self.job(job="nope"), "不认识的活"), ("不是一件活", "交过来的活不完整"),
                              ({"job": "run_all", "plan": plan_json()}, "交过来的活不完整"),
                              (self.job(skip=["x"]), "交过来的活不完整"),
                              (self.job(job="shuffle", session_id=99), "没有这一场的记录"),
                              (self.job(job="shuffle", times=0), "打乱的次数要在 1 到 2000 之间")):
            with self.subTest(sentence=sentence):
                with self.assertRaises(replay_worker.WorkerError) as raised:
                    replay_worker.run(job)
                self.assertEqual(str(raised.exception), sentence)
        with self.assertRaises(replay_worker.PlanError) as raised:
            replay_worker.run(self.job(plan=plan_json(name="")))
        self.assertEqual(str(raised.exception), "方案要有名字")

    def test_the_process_speaks_json_in_utf8(self) -> None:
        session = self.play()
        done = self.child(json.dumps(self.job(), ensure_ascii=False).encode("utf-8"))
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        result = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual([row["id"] for row in result["sessions"]], [session])
        self.assertEqual(result["fires"], [{"rule_id": "r1", "count": 1}])

    def test_the_process_says_what_went_wrong_on_its_last_line(self) -> None:
        self.play()
        for stdin, code, sentence in (
                (b"\xff\xfe not json", 2, "交过来的活读不懂"),
                (json.dumps(self.job(plan=plan_json(base=7))).encode("utf-8"), 3, "起始档要是游戏里有的档"),
                (json.dumps(self.job(job="shuffle", session_id=99)).encode("utf-8"), 2, "没有这一场的记录")):
            with self.subTest(sentence=sentence):
                done = self.child(stdin)
                self.assertEqual((done.returncode, done.stdout), (code, b""))
                self.assertEqual(done.stderr.decode("utf-8").strip().splitlines()[-1], sentence)

    def test_an_unexpected_error_leaves_its_trace_and_a_sentence(self) -> None:
        """库文件坏了（不是 SQLite）：出错的位置写在标准错误里，最后一行是给用户看的那句。"""
        broken = self.temp / "坏的.db"
        broken.write_bytes(b"this is not a database" * 100)
        done = self.child(json.dumps(self.job(db=str(broken)), ensure_ascii=False).encode("utf-8"))
        said = done.stderr.decode("utf-8")
        self.assertEqual((done.returncode, done.stdout), (2, b""))
        self.assertIn("Traceback", said)
        self.assertEqual(said.strip().splitlines()[-1], "重放时出错了（DatabaseError）")
        with self.assertRaises(replay_worker.WorkerError) as raised:
            replay_worker.call(self.job(db=str(broken)))
        self.assertEqual(str(raised.exception), "重放时出错了（DatabaseError）")

    def test_calling_it(self) -> None:
        session = self.play()
        result = replay_worker.call(self.job())
        self.assertEqual([row["id"] for row in result["sessions"]], [session])
        with self.assertRaises(replay_worker.WorkerError) as raised:
            replay_worker.call(self.job(plan=plan_json(cap=10_000)))
        self.assertEqual(str(raised.exception), "最高档不能低于起始档")

    def test_a_call_that_takes_too_long_or_cannot_start(self) -> None:
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("python", 180.0)) as run:
            with self.assertRaises(replay_worker.WorkerError) as raised:
                replay_worker.call(self.job(), timeout=9.0)
        self.assertEqual(str(raised.exception), "算了太久，已经停了")
        options = run.call_args.kwargs
        self.assertEqual((options["timeout"], options["cwd"], options["capture_output"]), (9.0, BACKEND, True))
        self.assertEqual(json.loads(options["input"].decode("utf-8")), self.job())
        if sys.platform == "win32":
            self.assertEqual(options["creationflags"],
                             subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        command = run.call_args.args[0]
        self.assertEqual((command[0], command[-2:]), (sys.executable, ["-m", "app.services.whack.replay_worker"]))
        with mock.patch("subprocess.run", side_effect=OSError(2, "找不到文件")):
            with self.assertRaises(replay_worker.WorkerError) as raised:
                replay_worker.call(self.job())
        self.assertEqual(str(raised.exception), "起不了重放的进程：找不到文件")

    def test_an_answer_that_is_not_a_result(self) -> None:
        for stdout in (b"", b"[1, 2]", b"{broken"):
            with self.subTest(stdout=stdout):
                finished = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=b"")
                with mock.patch("subprocess.run", return_value=finished):
                    with self.assertRaises(replay_worker.WorkerError) as raised:
                        replay_worker.call(self.job())
                self.assertEqual(str(raised.exception), "重放的进程交回来的结果读不懂")
        died = subprocess.CompletedProcess(args=[], returncode=-9, stdout=b"", stderr=b"")
        with mock.patch("subprocess.run", return_value=died):
            with self.assertRaises(replay_worker.WorkerError) as raised:
                replay_worker.call(self.job())
        self.assertEqual(str(raised.exception), "重放的进程中途退出了（退出码 -9）")

    def test_the_process_stays_light(self) -> None:
        """它是另起的一个进程：不能把图像库、接口框架和整个引擎带进来。"""
        heavy = ("numpy", "cv2", "onnxruntime", "fastapi", "pydantic", "app.services.whack.store",
                 "app.services.whack.engine", "app.services.whack.hud", "app.services.whack.tracker",
                 "app.services.whack.config")
        code = ("import sys; import app.services.whack.replay_worker; "
                f"print([name for name in {heavy!r} if name in sys.modules])")
        done = subprocess.run([sys.executable, "-X", "utf8", "-B", "-c", code], capture_output=True, text=True,
                              encoding="utf-8", cwd=BACKEND, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr.strip()), (0, "[]", ""))


class WiringCase(ReplayApiCase):
    def test_the_error_code_and_the_routes_are_registered(self) -> None:
        self.assertEqual(errors.ERROR_CODES["WHACK_REPLAY_FAILED"].http_status, 500)
        failed = errors.whack_replay_failed("算了太久，已经停了")
        self.assertEqual((failed.code, failed.http_status, errors.client_detail(failed)),
                         ("WHACK_REPLAY_FAILED", 500, "算了太久，已经停了"))
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertEqual({path: sorted(paths[path]) for path in paths if path.startswith(URL)}, {
            f"{URL}/plans": ["get", "put"], f"{URL}/sessions": ["get"], f"{URL}/run": ["post"],
            f"{URL}/run-all": ["post"], f"{URL}/shuffle": ["post"]})

    def test_replaying_does_not_touch_the_engine_or_the_records(self) -> None:
        session = self.play()
        before = self.path.read_bytes()
        status = self.client.get("/api/whack/status").json()
        self.ok(self.post("run", {"session_id": session, "plan": plan_json()}))
        self.ok(self.post("shuffle", {"plan": plan_json(), "session_id": session, "times": 5}))
        self.assertEqual(self.path.read_bytes(), before)
        after = self.client.get("/api/whack/status").json()
        self.assertEqual((after["state"], after["session"]), (status["state"], status["session"]))


if __name__ == "__main__":
    import unittest

    unittest.main()
