"""自动倍率 端到端：真实引擎在内存中玩一个带有游戏自身控件的游戏（带箭头和面板的
倍率、余额、其他玩家的座位：tests.whack_support.Table），通过页面使用的
同一套 HTTP。一次点击的花费取自游戏，而不是引擎所认为的。"""

from __future__ import annotations

import dataclasses
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app.core.enums import ClassRole, MoleOutcome
from app.services.whack import engine as engine_module
from app.services.whack.hud import DEFAULT_HUD
from app.services.whack.store import WhackStore
from app.services.whack.tracker import DRAGON_SLOT, Tracker
from tests.test_whack_api import WhackCase
from tests.test_whack_store import INFO, click, settled
from tests.whack_support import (
    BEAR,
    BOSS_BOXES,
    DOG,
    DRAGON_HEAD,
    DRAGON_HEAD_BOX,
    DRAGON_NAMES,
    FAST_CONFIG,
    FRAME,
    LION,
    MOLE,
    MOUSE,
    NAMES,
    PLAQUE_NAMES,
    SETTLED_NAMES,
    TABLE_HUD,
    FakeGame,
    GameDetector,
    Spawn,
    Table,
)

LONG = 12.0  # 测试说明动物何时结束时，它在场上的秒数


class StakeCase(WhackCase):
    def game(self, script: list[Spawn], **table) -> FakeGame:
        """带有 TABLE_HUD 控件的游戏，引擎被告知去读取它。"""
        self.engine.hud = TABLE_HUD
        return FakeGame(script=sorted(script, key=lambda spawn: spawn.at), size=FRAME, table=Table(**table))

    def auto(self, **changes) -> None:
        """开启 自动倍率，存活时长与测试长时间保持在场上的动物相匹配。余额规则定在 500 倍：
        假游戏的余额 843,000 够押 1,000（要 50 万）；默认的 1700 倍要 170 万才押 1,000。
        这里测的是什么时候切、切到哪一档，余额规则有自己的测试。"""
        lifetimes = {**FAST_CONFIG["class_life_ms"],
                     **{NAMES[class_id]: int(LONG * 1000) for class_id in (MOUSE, BEAR, LION)}}
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "class_life_ms": lifetimes,
                                                              "stake_auto": True, "stake_bankroll": 500, **changes})
        self.assertEqual(response.status_code, 200, response.text)

    def begin(self) -> int:
        started = self.client.post("/api/whack/start")
        self.assertEqual(started.status_code, 200, started.text)
        return started.json()["session"]["id"]

    def settle(self, game: FakeGame, timeout: float = 25.0) -> dict:
        """游戏玩完，每只动物的结果已知。"""
        return self.wait_for(lambda status: game.over and status["loop"]["pending"] == 0
                             and all(slot["state"] in ("empty", "cooldown") for slot in status["slots"]),
                             timeout=timeout)

    def stake(self) -> dict:
        return self.status()["stake"]


class AutoCase(StakeCase):
    def test_a_boss_alone_is_played_at_the_boss_stake(self) -> None:
        game = self.game([
            Spawn(0.4, 0, MOUSE, 3),
            Spawn(2.6, -3, BEAR, 12, lifetime=LONG),  # 到那时桌上只剩自己：座位花了 2 s 才说明这一点
            Spawn(2.8, 9, DOG, 999, lifetime=2.5),  # 大怪旁边有一只小的在场：绝不用大怪倍率
            Spawn(8.0, 4, MOLE, 2),
        ])
        self.auto()
        self.connect(game)
        session = self.begin()
        self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["taps"] == "bosses")
        self.assertEqual(self.stake()["why"], "boss")
        self.settle(game)
        status = self.wait_for(lambda status: status["stake"]["current"] == 100 and status["stake"]["changing"] is None)
        table = game.table
        self.assertEqual((table.taps, table.stake), (["up", "down"], 100))
        small = [stake for class_id, stake in game.costs if class_id != BEAR]
        boss = [stake for class_id, stake in game.costs if class_id == BEAR]
        self.assertEqual(set(small), {100})  # 游戏收取的，而不是我们以为的
        self.assertEqual(len(boss), 12)
        self.assertEqual(boss, sorted(boss))  # 在大怪倍率被设置之前用低倍率，之后用那个
        self.assertGreaterEqual(boss.count(1000), 4)
        self.assertEqual(sorted((kill.class_id, kill.taps) for kill in game.kills), [(MOUSE, 3), (MOLE, 2), (BEAR, 12)])
        self.assertEqual((status["stake"]["why"], status["stake"]["taps"], status["stake"]["others"],
                          status["stake"]["balance"], status["stake"]["changes"], status["stake"]["error"]),
                         ("quiet", "all", 0, 843_000, 2, None))
        log = [(entry["origin"], entry["method"], entry["before"], entry["target"], entry["after"], entry["status"],
                entry["taps"]) for entry in reversed(status["stake"]["log"])]
        self.assertEqual(log, [("auto", "arrows", 100, 1000, 1000, "done", 1),
                               ("auto", "arrows", 1000, 100, 100, "done", 1)])

        # 记录在案的每次点击，附带它的花费和我们拥有的
        self.client.post("/api/whack/stop")
        taps = {}
        for event in self.events(session):
            detail = self.client.get(f"/api/whack/events/{event['id']}").json()["event"]
            taps[event["class_name"]] = [(tap["stake"], tap["balance"]) for tap in detail["taps"]]
        self.assertEqual([stake for stake, _ in taps["白熊"]], boss)
        self.assertEqual({stake for name in ("老鼠", "鼹鼠", "小狗") for stake, _ in taps[name]}, {100})
        self.assertEqual({balance for values in taps.values() for _, balance in values}, {843_000})
        self.assertEqual(sum(len(values) for values in taps.values()), len(game.taps) - len(table.taps))

    def test_somebody_else_at_the_table_keeps_the_low_stake(self) -> None:
        game = self.game([Spawn(0.4, 0, MOUSE, 3), Spawn(1.0, -3, BEAR, 8, lifetime=LONG)], seats=[None, 1000])
        self.auto()
        self.connect(game)
        self.begin()
        status = self.wait_for(lambda status: status["stake"]["why"] == "others")
        self.assertEqual((status["stake"]["wanted"], status["stake"]["others"], status["stake"]["seats"]),
                         (100, 1, [None, 1000]))
        self.settle(game)
        self.assertEqual(game.table.taps, [])
        self.assertEqual({stake for _, stake in game.costs}, {100})
        self.assertEqual(sorted((kill.class_id, kill.taps) for kill in game.kills), [(MOUSE, 3), (BEAR, 8)])

    def test_somebody_sitting_down_lowers_the_stake(self) -> None:
        game = self.game([Spawn(2.6, -3, BEAR, 999, lifetime=LONG), Spawn(2.6, 0, MOUSE, 999, lifetime=LONG)])
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["taps"] == "bosses")
        game.table.seats[1] = 10_000
        status = self.wait_for(lambda status: status["stake"]["current"] == 100 and status["stake"]["sure"]
                               and status["stake"]["changing"] is None)
        self.assertEqual((status["stake"]["why"], status["stake"]["others"], status["stake"]["seats"]),
                         ("others", 1, [None, 10_000]))
        since = len(game.costs)
        time.sleep(0.8)
        after = game.costs[since:]
        self.assertEqual({stake for _, stake in after}, {100})
        self.assertEqual({class_id for class_id, _ in after}, {BEAR, MOUSE})  # 两个都再来一次，用低倍率
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {100})
        # 他们离开：座位空了一会儿之后，回到大怪倍率
        game.table.seats[1] = None
        self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["sure"])
        self.assertEqual(game.table.taps, ["up", "down", "up"])
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {100})

    def test_a_reward_does_not_lower_the_stake_while_another_boss_is_up(self) -> None:
        """奖励后面没人能分辨桌上有谁。那不是先降再升的理由。"""
        game = self.game([Spawn(2.6, -2, BEAR, 8, lifetime=LONG), Spawn(2.6, -4, LION, 999, lifetime=LONG)])
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: any(kill.class_id == BEAR for kill in game.kills))
        self.assertEqual(game.table.stake, 1000)
        since = len(game.costs)
        # 它的奖励出现又消失（期间控件变暗），狮子在大怪倍率下继续被点击
        self.wait_for(lambda status: len(game.costs) >= since + 5 and not status["reward_showing"], timeout=15)
        self.assertEqual(game.table.taps, ["up"])
        self.assertEqual({stake for _, stake in game.costs[since:]}, {1000})
        self.assertEqual((self.stake()["why"], self.stake()["current"]), ("boss", 1000))

    def test_no_tap_while_the_stake_cannot_be_read(self) -> None:
        game = self.game([Spawn(0.3, 0, MOUSE, 3, lifetime=LONG)], hidden=True)
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["taps"] == "nothing"
                      and any(slot["state"] == "confirmed" for slot in status["slots"]))
        time.sleep(1.0)
        stake = self.stake()
        self.assertEqual((game.taps, stake["current"], stake["seen"], stake["sure"], stake["fits"]),
                         ([], None, False, False, True))
        game.table.hidden = False  # 控件再次显示：它被读取，点击开始
        self.settle(game)
        self.assertEqual([(kill.class_id, kill.taps) for kill in game.kills], [(MOUSE, 3)])
        self.assertEqual(game.costs, [(MOUSE, 100)] * 3)

    def test_a_stake_left_high_is_lowered_before_anything_is_tapped(self) -> None:
        game = self.game([Spawn(0.3, 0, MOUSE, 3, lifetime=LONG)], stake=10_000)
        self.auto()
        self.connect(game)
        self.begin()
        self.settle(game)
        self.assertEqual(game.table.taps, ["down", "down"])
        self.assertEqual(game.costs, [(MOUSE, 100)] * 3)

    def test_stopping_puts_the_low_stake_back(self) -> None:
        game = self.game([Spawn(2.6, -3, BEAR, 999, lifetime=LONG)])
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["taps"] == "bosses")
        stopped = self.client.post("/api/whack/stop").json()
        self.assertIsNone(stopped["session"])
        status = self.wait_for(lambda status: status["stake"]["changing"] is None and status["stake"]["current"] == 100)
        self.assertEqual((game.table.stake, game.table.taps), (100, ["up", "down"]))
        latest = status["stake"]["log"][0]
        self.assertEqual((latest["origin"], latest["before"], latest["after"], latest["status"]),
                         ("restore", 1000, 100, "done"))
        self.assertEqual((status["stake"]["why"], status["stake"]["wanted"], status["stake"]["taps"]), ("idle", None, None))
        taps = len(game.taps)
        time.sleep(0.4)
        self.assertEqual(len(game.taps), taps)  # 并且没有更多

    def test_switching_it_off_while_tapping_puts_the_low_stake_back_first(self) -> None:
        game = self.game([Spawn(2.6, -3, BEAR, 999, lifetime=LONG), Spawn(2.6, 0, MOUSE, 999, lifetime=LONG)])
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: (BEAR, 1000) in game.costs)
        off = self.client.put("/api/whack/config", json={"stake_auto": False})
        self.assertEqual(off.status_code, 200, off.text)
        status = self.wait_for(lambda status: status["stake"]["changing"] is None and status["stake"]["current"] == 100)
        self.assertEqual((status["stake"]["why"], status["stake"]["taps"]), ("off", None))
        since = len(game.costs)
        time.sleep(0.6)
        self.assertEqual({stake for _, stake in game.costs}, {100, 1000})
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {100})
        self.assertEqual({class_id for class_id, _ in game.costs[since:]}, {BEAR, MOUSE})  # 点击继续

    def test_a_balance_too_small_keeps_the_low_stake(self) -> None:
        game = self.game([Spawn(2.6, -3, BEAR, 8, lifetime=LONG)], balance=300_000)
        self.auto()
        self.connect(game)
        self.begin()
        status = self.wait_for(lambda status: status["stake"]["why"] == "poor")
        self.assertEqual((status["stake"]["wanted"], status["stake"]["balance"]), (100, 300_000))
        self.settle(game)
        self.assertEqual(game.table.taps, [])
        self.assertEqual(game.costs, [(BEAR, 100)] * 8)

    def test_a_smaller_share_of_the_balance_allows_more(self) -> None:
        """余额规则 30 倍：1 万要 30 万。余额 32 万：点出去还没扣在画面上的那几下也算进去，照样够。"""
        game = self.game([Spawn(2.6, -3, BEAR, 999, lifetime=LONG)], balance=320_000)
        self.auto(stake_boss=10_000, stake_bankroll=30)
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["current"] == 10_000 and status["stake"]["taps"] == "bosses")
        self.assertEqual(game.table.taps, ["up", "up"])

    def test_arrows_that_do_nothing(self) -> None:
        """倍率保持高档，因此什么都不点击，并告诉页面原因。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 3, lifetime=LONG)], stake=1000, arrows_dead=True)
        self.auto()
        self.connect(game)
        self.begin()
        status = self.wait_for(lambda status: status["stake"]["error"] is not None)
        self.assertIn("没有变", status["stake"]["error"])
        self.assertEqual((game.table.taps, game.costs), (["down"] * 3, []))
        self.assertEqual((status["stake"]["current"], status["stake"]["wanted"], status["stake"]["taps"]),
                         (1000, 100, "nothing"))
        latest = status["stake"]["log"][0]
        self.assertEqual((latest["status"], latest["taps"], latest["before"], latest["after"]), ("failed", 3, 1000, None))
        game.table.arrows_dead = False  # 它们又起作用了：几秒后的下一次尝试设置它
        self.settle(game)
        self.assertEqual(game.costs, [(MOUSE, 100)] * 3)
        self.assertIsNone(self.stake()["error"])

    def test_a_layout_of_another_screen_leaves_everything_as_it_was(self) -> None:
        game = FakeGame(script=[Spawn(0.3, 0, MOUSE, 3)])  # 320 × 148：不是控件被测量的形状
        self.assertEqual(self.engine.hud, DEFAULT_HUD)
        self.auto()
        self.connect(game)
        started = self.client.post("/api/whack/start").json()
        self.assertIn("自动倍率没有生效", started["notice"])
        self.settle(game)
        stake = self.stake()
        self.assertEqual((stake["fits"], stake["why"], stake["wanted"], stake["taps"], stake["current"]),
                         (False, "misfit", None, None, None))
        self.assertEqual([(kill.class_id, kill.taps) for kill in game.kills], [(MOUSE, 3)])

    def test_switched_off_the_stake_is_read_and_left_alone(self) -> None:
        game = self.game([Spawn(0.3, 0, MOUSE, 3), Spawn(0.5, -3, BEAR, 4)], stake=1000, seats=[100, None])
        self.fast()
        self.connect(game)
        session = self.begin()
        self.settle(game)
        stake = self.stake()
        self.assertEqual((stake["auto"], stake["why"], stake["current"], stake["others"], stake["taps"]),
                         (False, "off", 1000, 1, None))
        self.assertEqual((game.table.taps, {cost for _, cost in game.costs}), ([], {1000}))
        self.client.post("/api/whack/stop")
        [mouse] = [event for event in self.events(session) if event["class_name"] == "老鼠"]
        detail = self.client.get(f"/api/whack/events/{mouse['id']}").json()["event"]
        self.assertEqual({tap["stake"] for tap in detail["taps"]}, {1000})  # 仍然记录在案，附带每次点击


class BankrollCase(StakeCase):
    def test_a_balance_that_cannot_be_read_any_more_is_counted_down_by_our_taps(self) -> None:
        """升到大怪倍率以后余额读不出来了（点得快时数字一直在变，读不出两帧一样的）：判断押不押得起，要用最后读到的
        余额减去之后点出去的，而不是一直拿那个旧数押下去。12-14 第 69 场余额只剩 38.2 万时还按 10 万点了 6 下。
        这里 520,000、余额规则 50 倍：1 万要 50 万，已经在用时留到 40 万；每下扣 1 万，十几下以后就该退到 1,000。"""
        game = self.game([Spawn(0.3, -3, BEAR, 999, lifetime=LONG)], balance=520_000, charge=True)
        self.auto(stake_boss=10_000, stake_bankroll=50, stake_method="panel")
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["current"] == 10_000 and status["stake"]["taps"] == "bosses")
        game.table.balance_hidden = True
        status = self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["changing"] is None,
                               timeout=15)
        self.assertEqual(status["stake"]["why"], "boss")
        at_top = [stake for class_id, stake in game.costs if class_id == BEAR and stake == 10_000]
        self.assertLessEqual(len(at_top), 15)
        self.assertGreater(game.table.balance, 520_000 - 15 * 10_000 - 1000 * 20)


class ByHandCase(StakeCase):
    def set(self, stake: int, method: str | None = None) -> dict:
        """已下令并已结束：那时的状态，日志中第一条是它的结果。"""
        before = self.stake()["log"]
        body = {"stake": stake} if method is None else {"stake": stake, "method": method}
        response = self.client.post("/api/whack/stake", json=body)
        self.assertEqual(response.status_code, 202, response.text)
        stake_now = self.wait_for(lambda status: status["stake"]["changing"] is None and status["stake"]["sure"]
                                  and status["stake"]["log"] != before)["stake"]
        self.assertEqual(stake_now["log"][0]["target"], stake)
        return stake_now

    def test_by_the_arrows(self) -> None:
        game = self.game([])
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        stake = self.set(10_000)
        self.assertEqual((game.table.stake, game.table.taps, stake["current"]), (10_000, ["up", "up"], 10_000))
        entry = stake["log"][0]
        self.assertEqual((entry["origin"], entry["method"], entry["status"], entry["taps"], entry["before"],
                          entry["after"], entry["fell_back"]), ("manual", "arrows", "done", 2, 100, 10_000, False))
        stake = self.set(100)
        self.assertEqual((game.table.stake, game.table.taps), (100, ["up", "up", "down", "down"]))
        stake = self.set(100)  # 已经是了：不点击，并说明了
        self.assertEqual((len(game.table.taps), stake["log"][0]["taps"], stake["log"][0]["status"]), (4, 0, "done"))
        self.assertEqual(stake["changes"], 2)

    def test_by_the_panel(self) -> None:
        game = self.game([])
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        stake = self.set(200_000, "panel")
        self.assertEqual((game.table.stake, game.table.taps, game.table.panel_open), (200_000, ["box", "200000"], False))
        self.assertEqual((stake["log"][0]["method"], stake["log"][0]["taps"], stake["log"][0]["fell_back"]),
                         ("panel", 2, False))
        # 选择之后仍然打开的面板会被再次关闭
        game.table.panel_stays = True
        self.set(1000, "panel")
        self.assertEqual((game.table.stake, game.table.taps[2:], game.table.panel_open), (1000, ["box", "1000", "box"], False))

    def test_a_panel_that_does_not_open_leaves_it_to_the_arrows(self) -> None:
        game = self.game([], panel_dead=True)
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        stake = self.set(1000, "panel")
        self.assertEqual((game.table.stake, game.table.taps), (1000, ["box", "up"]))
        self.assertEqual((stake["log"][0]["status"], stake["log"][0]["fell_back"]), ("done", True))

    def test_a_stake_that_shows_late_is_not_tapped_twice(self) -> None:
        """点击之后紧接着的帧仍显示旧倍率：那不是再次点击的理由。"""
        game = self.game([], lag=0.3)
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        self.set(10_000)
        self.assertEqual((game.table.stake, game.table.taps), (10_000, ["up", "up"]))

    def test_the_default_method_is_the_one_set(self) -> None:
        game = self.game([])
        self.client.put("/api/whack/config", json={"stake_method": "panel"})
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        self.set(50_000)
        self.assertEqual(game.table.taps, ["box", "50000"])

    def test_when_it_cannot_be_done(self) -> None:
        self.assertFails(self.client.post("/api/whack/stake", json={"stake": 1000}), 409, "WHACK_NOT_CONNECTED")
        self.assertFails(self.client.post("/api/whack/stake", json={"stake": 123}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.post("/api/whack/stake", json={"stake": 1000, "method": "voice"}), 422,
                         "VALIDATION_ERROR")
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG)], arrows_dead=True)
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        self.assertEqual(self.client.post("/api/whack/stake", json={"stake": 1000}).status_code, 202)
        # 一次一个，期间不能手动做别的
        self.assertFails(self.client.post("/api/whack/stake", json={"stake": 100}), 409, "WHACK_BUSY")
        self.assertFails(self.client.post("/api/whack/operate", json={"kind": "back"}), 409, "WHACK_BUSY")
        stake = self.wait_for(lambda status: status["stake"]["changing"] is None)["stake"]
        self.assertEqual((stake["log"][0]["status"], stake["log"][0]["origin"]), ("failed", "manual"))
        self.assertIn("没有变", stake["error"])
        self.begin()
        self.assertFails(self.client.post("/api/whack/stake", json={"stake": 1000}), 409, "WHACK_BUSY")

    def test_a_screen_of_another_shape(self) -> None:
        game = FakeGame(script=[])
        self.connect(game)
        status = self.status()["stake"]
        self.assertEqual((status["ready"], status["fits"], status["current"], status["layout_width"],
                          status["layout_height"], status["panel"], status["stakes"]),
                         (True, False, None, 1280, 800, True, [100, 1000, 10_000, 50_000, 100_000, 200_000]))
        self.assertFails(self.client.post("/api/whack/stake", json={"stake": 1000}), 409, "WHACK_STAKE_UNREADABLE")
        self.assertEqual(game.taps, [])

    def test_stopped_by_starting(self) -> None:
        """点击开始时仍在进行的手动更改会被放弃：由场次负责倍率。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 3, lifetime=LONG)], arrows_dead=True)
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        self.client.post("/api/whack/stake", json={"stake": 1000})
        self.begin()
        self.settle(game)
        self.assertEqual(game.costs, [(MOUSE, 100)] * 3)
        self.assertEqual(self.stake()["log"][0]["status"], "cancelled")

    def test_a_tap_by_hand_makes_the_stake_be_read_again(self) -> None:
        game = self.game([])
        self.connect(game)
        self.wait_for(lambda status: status["stake"]["sure"])
        up = TABLE_HUD.up
        response = self.client.post("/api/whack/operate", json={"kind": "tap", "x": up[0], "y": up[1]})
        self.assertEqual(response.status_code, 200, response.text)
        stake = self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["sure"])["stake"]
        self.assertEqual((game.table.stake, stake["changes"], stake["log"]), (1000, 0, []))


class SettingsCase(WhackCase):
    def test_the_tunables(self) -> None:
        body = self.client.get("/api/whack/config").json()
        self.assertEqual({key: body["config"][key] for key in ("stake_auto", "stake_low", "stake_boss",
                                                               "stake_bankroll", "stake_method")},
                         {"stake_auto": False, "stake_low": 100, "stake_boss": 1000, "stake_bankroll": 1700,
                          "stake_method": "arrows"})
        self.assertEqual(body["limits"]["stake_bankroll"], [10, 1_000_000])
        changed = self.client.put("/api/whack/config", json={"stake_auto": True, "stake_low": 1000, "stake_boss": 50_000,
                                                              "stake_bankroll": 200, "stake_method": "panel"}).json()
        self.assertEqual((changed["config"]["stake_auto"], changed["config"]["stake_low"], changed["config"]["stake_boss"],
                          changed["config"]["stake_bankroll"], changed["config"]["stake_method"]),
                         (True, 1000, 50_000, 200, "panel"))
        for bad in ({"stake_low": 150}, {"stake_boss": 100}, {"stake_low": 100_000}, {"stake_bankroll": 5},
                    {"stake_method": "voice"}, {"stake_auto": "maybe"}):
            self.assertFails(self.client.put("/api/whack/config", json=bad), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/whack/config").json()["config"], changed["config"])
        self.client.__exit__(None, None, None)  # 后端重启之间保留
        self.client = self.start()
        self.assertEqual(self.client.get("/api/whack/config").json()["config"]["stake_boss"], 50_000)

    def test_the_status_before_anything(self) -> None:
        stake = self.client.get("/api/whack/status").json()["stake"]
        self.assertEqual((stake["ready"], stake["auto"], stake["fits"], stake["current"], stake["why"], stake["log"]),
                         (True, False, None, None, "off", []))


class RecordCase(unittest.TestCase):
    """一次点击的花费，随它一起保存；之前的数据库会补上这些列。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 stake ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"

    def test_kept_with_every_tap(self) -> None:
        store = WhackStore(self.directory)
        self.addCleanup(store.close)
        session = store.begin_session(INFO, 0.5)
        mole = settled(session, "老鼠", 0)
        taps = (click(1), click(2), click(3))
        taps[0].stake, taps[0].balance = 100, 843_000
        taps[1].stake, taps[1].balance = 1000, 842_900
        mole_id = store.record(dataclasses.replace(mole, clicks=taps), keyframes=False)
        self.assertTrue(store.flush())
        self.assertEqual([(tap["stake"], tap["balance"]) for tap in store.event(mole_id)["taps"]],
                         [(100, 843_000), (1000, 842_900), (None, None)])

    def test_a_database_of_before(self) -> None:
        store = WhackStore(self.directory)
        session = store.begin_session(INFO, 0.5)
        old = store.record(settled(session, "老鼠", 2), keyframes=False)
        self.assertTrue(store.flush())
        store.close()
        path = self.directory / "whack.db"
        connection = sqlite3.connect(path)
        try:  # 像旧版本留下的那样：没有倍率，没有余额，大怪也没有赢了多少和倍数
            connection.execute("ALTER TABLE clicks DROP COLUMN stake")
            connection.execute("ALTER TABLE clicks DROP COLUMN balance")
            for column in ("reward", "reward_stake", "payout"):
                connection.execute(f"ALTER TABLE mole_events DROP COLUMN {column}")
            connection.commit()
            self.assertNotIn("stake", {row[1] for row in connection.execute("PRAGMA table_info(clicks)")})
            self.assertNotIn("payout", {row[1] for row in connection.execute("PRAGMA table_info(mole_events)")})
        finally:
            connection.close()

        store = WhackStore(self.directory)
        self.addCleanup(store.close)
        self.assertEqual([(tap["n"], tap["stake"], tap["balance"]) for tap in store.event(old)["taps"]],
                         [(1, None, None), (2, None, None)])
        tap = click(1)
        tap.stake, tap.balance = 1000, 500_000
        new = store.record(dataclasses.replace(settled(session, "鼹鼠", 0, uid=2), clicks=(tap,)), keyframes=False)
        self.assertTrue(store.flush())
        self.assertEqual([(item["stake"], item["balance"]) for item in store.event(new)["taps"]], [(1000, 500_000)])
        self.assertEqual(len(store.event(old)["taps"]), 2)
        # 小怪的倍数是固定的，不存在记录里：旧记录也有
        self.assertEqual((store.event(old)["reward"], store.event(old)["payout"]), (None, 2.0))
        store.reward(new, 90_000, 1000, 90.0)
        self.assertTrue(store.flush())
        self.assertEqual((store.event(new)["reward"], store.event(new)["payout"]), (90_000, 90.0))

    def test_what_a_boss_paid_is_kept_with_it(self) -> None:
        """大怪赢了多少，在它的结算牌子读完之后补到记录上；没有结算页的在记下时就带着默认倍数。"""
        store = WhackStore(self.directory)
        self.addCleanup(store.close)
        session = store.begin_session(INFO, 0.5)
        lion = store.record(settled(session, "狮子", 40, slot=-2), keyframes=False, stake=1000)
        bear = store.record(settled(session, "白熊", 30, slot=-3, uid=2), keyframes=False, stake=100, payout=85.0)
        mouse = store.record(settled(session, "老鼠", 2, uid=3), keyframes=False)
        self.assertTrue(store.flush())

        def paid(mole_id: int) -> tuple[int | None, int | None, float | None]:
            event = store.event(mole_id)
            return event["reward"], event["reward_stake"], event["payout"]

        # 小怪没有赢了多少，倍数是固定的
        self.assertEqual([paid(lion), paid(bear), paid(mouse)],
                         [(None, 1000, None), (None, 100, 85.0), (None, None, 2.0)])
        store.reward(lion, 123_400, 1000, 123.4)
        self.assertTrue(store.flush())
        self.assertEqual(paid(lion), (123_400, 1000, 123.4))
        self.assertEqual({event["id"]: event["payout"] for event in store.events(session_id=session)},
                         {lion: 123.4, bear: 85.0, mouse: 2.0})
        by_name = {item["class_name"]: item["payout"] for item in store.stats()["classes"]}
        self.assertEqual(by_name["狮子"], {"samples": 1, "read": 1, "left_out": 0, "mean": 123.4, "median": 123.4,
                                         "min": 123.4, "max": 123.4})
        self.assertEqual((by_name["白熊"]["samples"], by_name["白熊"]["read"], by_name["白熊"]["mean"]), (1, 0, 85.0))
        self.assertEqual((by_name["老鼠"]["samples"], by_name["老鼠"]["read"], by_name["老鼠"]["mean"]), (1, 0, 2.0))
        # 再来两只狮子：平均、中位数和范围
        for uid, amount in ((4, 60_000), (5, 150_000)):
            another = store.record(settled(session, "狮子", 20, slot=-2, uid=uid, at=10.0 * uid), keyframes=False,
                                   stake=1000)
            store.reward(another, amount, 1000, amount / 1000)
        self.assertTrue(store.flush())
        lions = next(item["payout"] for item in store.stats(session_id=session)["classes"]
                     if item["class_name"] == "狮子")
        self.assertEqual(lions, {"samples": 3, "read": 3, "left_out": 0, "mean": 111.13, "median": 123.4, "min": 60.0,
                                 "max": 150.0})

    def test_what_was_read_leaves_the_defaults_out(self) -> None:
        """白熊以前按默认倍数记（模型还不认识它头像旁的「白熊龙龟结算」）；读到牌子以后，统计只算读出来的，
        按默认记的另外数一数（left_out）：混进去就看不出实际的倍数了。一只都没读出来的类别照旧按默认的算。"""
        store = WhackStore(self.directory)
        self.addCleanup(store.close)
        session = store.begin_session(INFO, 0.5)
        for uid in (1, 2, 3):
            store.record(settled(session, "白熊", 30, slot=-3, uid=uid, at=10.0 * uid), keyframes=False, stake=100,
                         payout=85.0)
        bears = [store.record(settled(session, "白熊", 30, slot=-3, uid=uid, at=10.0 * uid), keyframes=False,
                              stake=100) for uid in (4, 5)]
        store.record(settled(session, "龙龟", 30, slot=-2, uid=6, at=60.0), keyframes=False, stake=100, payout=85.0)
        store.reward(bears[0], 16_500, 100, 165.0)
        store.reward(bears[1], 6_000, 100, 60.0)
        self.assertTrue(store.flush())
        by_name = {item["class_name"]: item["payout"] for item in store.stats()["classes"]}
        self.assertEqual(by_name["白熊"], {"samples": 2, "read": 2, "left_out": 3, "mean": 112.5, "median": 112.5,
                                         "min": 60.0, "max": 165.0})
        self.assertEqual(by_name["龙龟"], {"samples": 1, "read": 0, "left_out": 0, "mean": 85.0, "median": 85.0,
                                         "min": 85.0, "max": 85.0})
        # 每一只照旧带着它记下的倍数
        self.assertEqual(sorted(event["payout"] for event in store.events(session_id=session)),
                         [60.0, 85.0, 85.0, 85.0, 85.0, 165.0])

    def test_the_small_ones_pay_what_the_rules_say(self) -> None:
        """小怪的倍数是固定的（游戏规则），记录里不存：我们打掉的（带着我们的击杀特效，记成不确定的也算）按类别
        给出；被抢的、超时的没有，倍数表里没有的类别也没有。统计照样按场次分开。"""
        store = WhackStore(self.directory)
        self.addCleanup(store.close)
        session = store.begin_session(INFO, 0.5)
        mouse = store.record(settled(session, "老鼠", 2), keyframes=False)
        bull = store.record(settled(session, "牛战士", 40, uid=2), keyframes=False)
        # 有一下点在奖励画面上：记成不确定，特效仍是我们的
        blocked = store.record(dataclasses.replace(settled(session, "小狗", 6, uid=3), outcome=MoleOutcome.UNCERTAIN,
                                                   reason="tap_blocked"), keyframes=False)
        stolen = store.record(settled(session, "老鼠", 3, role=ClassRole.KILL_OTHER, uid=4), keyframes=False)
        escaped = store.record(settled(session, "鼹鼠", 5, MoleOutcome.ESCAPED, uid=5), keyframes=False)
        unknown = store.record(settled(session, "刺猬", 4, uid=6), keyframes=False)
        later = store.begin_session(INFO, 100.0)
        store.record(settled(later, "老鼠", 1, uid=7, at=101.0), keyframes=False)
        self.assertTrue(store.flush())

        self.assertEqual({event["id"]: event["payout"] for event in store.events(session_id=session)},
                         {mouse: 2.0, bull: 50.0, blocked: 5.0, stolen: None, escaped: None, unknown: None})
        self.assertEqual((store.event(bull)["reward"], store.event(bull)["reward_stake"], store.event(bull)["payout"]),
                         (None, None, 50.0))
        by_name = {item["class_name"]: item["payout"] for item in store.stats(session_id=session)["classes"]}
        self.assertEqual(by_name["老鼠"], {"samples": 1, "read": 0, "left_out": 0, "mean": 2.0, "median": 2.0, "min": 2.0,
                                         "max": 2.0})
        self.assertEqual((by_name["牛战士"]["mean"], by_name["小狗"]["mean"]), (50.0, 5.0))
        self.assertEqual((by_name["鼹鼠"], by_name["刺猬"]), (None, None))
        everything = {item["class_name"]: item["payout"] for item in store.stats()["classes"]}
        self.assertEqual(everything["老鼠"]["samples"], 2)
        connection = sqlite3.connect(self.directory / "whack.db")
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM mole_events WHERE payout IS NOT NULL").fetchone(),
                             (0,))
        finally:
            connection.close()


class PayoutCase(StakeCase):
    """大怪的倍数，端到端：打倒 → 奖励 → 结算牌子上的数从 0 滚到头停住 → 读出来，除以打倒它时的倍率，
    记到它的记录上。游戏（tests.whack_support.FakeGame）把牌子画进每一帧。"""

    def play(self, script: list[Spawn], *, stake: int = 1000, settlements: dict[int, int] | None = None,
             keys: list[tuple[float, int]] | None = None, plaques: dict[int, int] | None = None,
             names: dict[int, str] = SETTLED_NAMES, **config) -> tuple[FakeGame, int]:
        """plaques：白熊、龙龟的奖励过后，左下角「白熊龙龟结算」上写着的金币（names 得认识这一类）。"""
        game = self.game(script, stake=stake)
        game.settlements = dict(settlements or {})
        game.keys = list(keys or [])
        game.plaques = dict(plaques or {})
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, **config})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game, GameDetector(game, names=names))
        return game, self.begin()

    def test_what_the_settlement_shows_over_the_stake(self) -> None:
        game, session = self.play([Spawn(0.3, -2, LION, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)],
                                  settlements={LION: 123_400})
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=15)
        [recent] = [item for item in status["recent"] if item["class_name"] == "狮子"]
        self.assertEqual((recent["reward"], recent["reward_stake"], recent["payout"]), (123_400, 1000, 123.4))
        self.client.post("/api/whack/stop")
        lion = next(event for event in self.events(session) if event["class_name"] == "狮子")
        self.assertEqual((lion["outcome"], lion["effect_class"], lion["clicks"]), ("killed", "狮子奖励", 4))
        self.assertEqual((lion["reward"], lion["reward_stake"], lion["payout"]), (123_400, 1000, 123.4))
        stats = self.client.get("/api/whack/stats", params={"session_id": session}).json()
        by_name = {item["class_name"]: item["payout"] for item in stats["classes"]}
        self.assertEqual(by_name["狮子"], {"samples": 1, "read": 1, "left_out": 0, "mean": 123.4, "median": 123.4,
                                         "min": 123.4, "max": 123.4})
        self.assertIsNone(by_name["小狗"])
        detail = self.client.get(f"/api/whack/events/{lion['id']}").json()["event"]
        self.assertEqual((detail["reward"], detail["payout"]), (123_400, 123.4))

    def test_a_small_one_we_knock_out_shows_its_fixed_payout(self) -> None:
        """最近判定、每一只和统计里，我们打掉的小怪带着它固定的倍数；大怪照旧等结算页。"""
        game, session = self.play([Spawn(0.3, 0, MOUSE, 2), Spawn(0.3, 9, DOG, 3)], stake=100)
        status = self.settle(game)
        by_name = {item["class_name"]: item for item in status["recent"]}
        self.assertEqual([(by_name[name]["outcome"], by_name[name]["effect_role"], by_name[name]["payout"])
                          for name in ("老鼠", "小狗")], [("killed", "kill_self", 2.0), ("killed", "kill_self", 5.0)])
        self.assertEqual((by_name["老鼠"]["reward"], by_name["老鼠"]["reward_stake"]), (None, None))
        self.client.post("/api/whack/stop")
        self.assertEqual(sorted(event["payout"] for event in self.events(session)), [2.0, 5.0])
        stats = self.client.get("/api/whack/stats", params={"session_id": session}).json()
        self.assertEqual({item["class_name"]: item["payout"]["mean"] for item in stats["classes"]},
                         {"老鼠": 2.0, "小狗": 5.0})

    def test_the_stake_is_the_one_the_boss_was_knocked_down_at(self) -> None:
        """打倒之后倍率变了（奖励页出来之前还来得及调）：倍数按打倒它的那一下的倍率算。"""
        game, session = self.play([Spawn(0.3, -2, LION, 4)], stake=100, settlements={LION: 12_300})
        self.wait_for(lambda status: len(game.kills) == 1)
        game.table.stake = 1000
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=15)
        [recent] = [item for item in status["recent"] if item["class_name"] == "狮子"]
        self.assertEqual((recent["reward"], recent["reward_stake"], recent["payout"]), (12_300, 100, 123.0))

    def test_what_the_vault_paid_for_a_key(self) -> None:
        """钥匙（随机奖励）来了：记下它和最后一下点击的倍率；宝库开奖后结算牌子上的数是它开出的，除以倍率是
        倍数。它单独列在 bonuses 里，不混进最近判定的动物，也不算进统计。"""
        game, session = self.play([Spawn(0.3, 0, MOUSE, 2), Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100,
                                  keys=[(1.5, 5000)])
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["bonuses"]),
                               timeout=15)
        [bonus] = status["bonuses"]
        self.assertEqual((bonus["session_id"], bonus["class_name"], bonus["stake"], bonus["reward"], bonus["payout"]),
                         (session, "钥匙奖励", 100, 5000, 50.0))
        self.assertNotIn("钥匙奖励", {item["class_name"] for item in status["recent"]})
        self.client.post("/api/whack/stop")
        self.assertTrue(self.engine.store.flush())
        connection = sqlite3.connect(self.engine.store.path)
        try:
            rows = connection.execute("SELECT id, session_id, class_name, stake, reward, payout FROM bonus_events"
                                      ).fetchall()
        finally:
            connection.close()
        self.assertEqual(rows, [(bonus["id"], session, "钥匙奖励", 100, 5000, 50.0)])
        stats = self.client.get("/api/whack/stats", params={"session_id": session}).json()
        self.assertNotIn("钥匙奖励", {item["class_name"] for item in stats["classes"]})
        self.assertEqual({event["class_name"] for event in self.events(session)}, {"老鼠", "小狗"})

    def test_a_key_and_a_boss_each_get_their_own_settlement(self) -> None:
        """狮子的奖励页和钥匙的宝库开奖前后脚：各自的结算牌子记到各自头上。"""
        game, session = self.play([Spawn(0.3, -2, LION, 3), Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100,
                                  settlements={LION: 12_300}, keys=[(6.0, 10_000)])
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["bonuses"])
                               and any(item["reward"] is not None for item in status["recent"]), timeout=20)
        [lion] = [item for item in status["recent"] if item["class_name"] == "狮子"]
        [bonus] = status["bonuses"]
        self.assertEqual((lion["reward"], lion["reward_stake"], lion["payout"]), (12_300, 100, 123.0))
        self.assertEqual((bonus["reward"], bonus["stake"], bonus["payout"]), (10_000, 100, 100.0))

    def test_a_boss_without_a_settlement_page_is_counted_at_the_default(self) -> None:
        game, session = self.play([Spawn(0.3, -3, BEAR, 4)], stake=100)
        self.settle(game)
        self.client.post("/api/whack/stop")
        [bear] = self.events(session)
        self.assertEqual((bear["effect_class"], bear["reward"], bear["reward_stake"], bear["payout"]),
                         ("白熊奖励", None, 100, 85.0))

    def test_a_white_bear_is_paid_what_its_plaque_says(self) -> None:
        """认识「白熊龙龟结算」的模型：白熊的奖励过后，左下角头像旁的牌子上写着它赢了多少（金色的字，下面就是
        余额的白字），除以打倒它时的倍率是它的倍数，不按默认倍数记。"""
        game, session = self.play([Spawn(0.3, -3, BEAR, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100,
                                  names=PLAQUE_NAMES, plaques={BEAR: 16_500})
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=15)
        [bear] = [item for item in status["recent"] if item["class_name"] == "白熊"]
        self.assertEqual((bear["reward"], bear["reward_stake"], bear["payout"]), (16_500, 100, 165.0))
        self.client.post("/api/whack/stop")
        [event] = [event for event in self.events(session) if event["class_name"] == "白熊"]
        self.assertEqual((event["effect_class"], event["reward"], event["reward_stake"], event["payout"]),
                         ("白熊奖励", 16_500, 100, 165.0))
        stats = self.client.get("/api/whack/stats", params={"session_id": session}).json()
        by_name = {item["class_name"]: item["payout"] for item in stats["classes"]}
        self.assertEqual(by_name["白熊"], {"samples": 1, "read": 1, "left_out": 0, "mean": 165.0, "median": 165.0,
                                         "min": 165.0, "max": 165.0})

    def test_a_lion_and_a_bear_each_get_their_own(self) -> None:
        """狮子赢了多少在它的结算页上，白熊的在之后头像旁的牌子上：各记各的。"""
        game, session = self.play([Spawn(0.3, -2, LION, 3), Spawn(4.0, -3, BEAR, 3)], stake=100, names=PLAQUE_NAMES,
                                  settlements={LION: 12_300}, plaques={BEAR: 8_000})
        status = self.wait_for(lambda status: sum(item["reward"] is not None for item in status["recent"]) == 2,
                               timeout=20)
        self.assertEqual({item["class_name"]: (item["reward"], item["payout"]) for item in status["recent"]},
                         {"狮子": (12_300, 123.0), "白熊": (8_000, 80.0)})

    def test_a_bear_whose_plaque_never_came_has_no_payout(self) -> None:
        """模型认识「白熊龙龟结算」，牌子却没出来（或没认出来）：白熊赢了多少不知道，也不按默认倍数记。"""
        game, session = self.play([Spawn(0.3, -3, BEAR, 4)], stake=100, names=PLAQUE_NAMES)
        self.settle(game)
        time.sleep(0.5)
        self.client.post("/api/whack/stop")
        [bear] = self.events(session)
        self.assertEqual((bear["effect_class"], bear["reward"], bear["reward_stake"], bear["payout"]),
                         ("白熊奖励", None, 100, None))

    def test_the_default_can_be_changed_or_left_out(self) -> None:
        game, session = self.play([Spawn(0.3, -3, BEAR, 4), Spawn(3.5, -3, BEAR, 4)], stake=100, plain_payout=60)
        self.wait_for(lambda status: any(item["class_name"] == "白熊" for item in status["recent"]), timeout=15)
        changed = self.client.put("/api/whack/config", json={"plain_payout": 0})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.settle(game)
        self.client.post("/api/whack/stop")
        self.assertEqual([event["payout"] for event in self.events(session)], [60.0, None])


class DragonCase(StakeCase):
    """龙头，端到端：「龙」的横幅 → 龙头出来 → 先等 → 按打龙头的倍率点 → 打掉后直接是「奖励结算」→ 牌子上的数
    加上结算页上的三块宝藏（倍率的 100 倍），除以那时的倍率，记到它的记录上。模型认识「龙头」（DRAGON_NAMES）。"""

    def dragon(self, *, hits: int = 6, at: float = 2.0, amount: int = 9_500, **table) -> FakeGame:
        """0.3 s 一只老鼠，1.0 s 横幅，at 秒龙头出来（要挨 hits 下），打掉后结算牌子上是 amount。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 2), Spawn(at, DRAGON_SLOT, DRAGON_HEAD, hits, lifetime=LONG)], **table)
        game.banners = [1.0]
        game.settlements = {DRAGON_HEAD: amount}
        return game

    def on_head(self, game: FakeGame) -> list[float]:
        """落在龙头上的点击的游戏时间。"""
        x1, y1, x2, y2 = DRAGON_HEAD_BOX
        return [at for (fx, fy), at in zip(list(game.taps), list(game.tapped_at), strict=False)
                if x1 <= fx <= x2 and y1 <= fy <= y2]

    def test_a_dragon_head_is_tapped_after_its_wait_and_paid_by_its_settlement(self) -> None:
        """自动倍率关着，游戏里本来就是打龙头的倍率 100：不用调。出来后先等（这里 0.6 s）；打掉后结算牌子上的
        9,500 加上三块宝藏 10,000（倍率的 100 倍）是 19,500，除以倍率 100 是 195 倍。它和大怪一样记：槽位 -100；
        大怪的「倍数 − 击打数」只算大怪，它的下数和倍数不算进去。"""
        game = self.dragon()
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "class_wait_ms": {"龙头": 600}})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game, GameDetector(game, names=DRAGON_NAMES))
        session = self.begin()
        status = self.wait_for(lambda status: any(slot["slot"] == DRAGON_SLOT and slot["state"] != "empty"
                                                  for slot in status["slots"]))
        [slot] = [slot for slot in status["slots"] if slot["slot"] == DRAGON_SLOT]
        self.assertEqual((slot["holes"], slot["class_name"]), ([], "龙头"))
        self.assertNotIn(DRAGON_SLOT, [region["slot"] for region in status["layout"]["regions"]])  # 不是大怪位置
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=15)
        [recent] = [item for item in status["recent"] if item["class_name"] == "龙头"]
        self.assertEqual((recent["slot"], recent["outcome"], recent["effect_role"], recent["effect_class"]),
                         (DRAGON_SLOT, "killed", "kill_self", "奖励结算"))
        self.assertEqual((recent["reward"], recent["reward_stake"], recent["payout"]), (19_500, 100, 195.0))
        self.assertEqual({name: status["session"][name]
                          for name in ("boss_taps", "boss_sent", "boss_kills", "boss_paid", "boss_payout")},
                         {"boss_taps": 0, "boss_sent": 0, "boss_kills": 0, "boss_paid": 0, "boss_payout": 0.0})
        taps = self.on_head(game)
        self.assertEqual(len(taps), 6)
        self.assertGreaterEqual(taps[0], 2.0 + 0.6 - 1e-6)  # 出来后先等
        self.assertEqual([(kill.class_id, kill.taps) for kill in game.kills], [(MOUSE, 2), (DRAGON_HEAD, 6)])
        self.client.post("/api/whack/stop")
        [head] = [event for event in self.events(session) if event["class_name"] == "龙头"]
        self.assertEqual((head["slot"], head["outcome"], head["effect_role"], head["effect_class"], head["clicks"]),
                         (DRAGON_SLOT, "killed", "kill_self", "奖励结算", 6))
        self.assertEqual((head["reward"], head["reward_stake"], head["payout"]), (19_500, 100, 195.0))
        bosses = self.client.get("/api/whack/events", params={"session_id": session, "kind": "boss"}).json()["events"]
        self.assertEqual([event["class_name"] for event in bosses], ["龙头"])  # 在记录里算大怪
        stats = self.client.get("/api/whack/stats", params={"session_id": session}).json()
        by_name = {item["class_name"]: item["payout"] for item in stats["classes"]}
        self.assertEqual(by_name["龙头"], {"samples": 1, "read": 1, "left_out": 0, "mean": 195.0, "median": 195.0,
                                         "min": 195.0, "max": 195.0})

    def test_a_dragon_head_out_before_tapping_starts_counts_when_we_knock_it_out(self) -> None:
        """龙头出来以后、还在先等的时候才开始点击（12-13 第 45 场那只）：照常从它出来算先等，打掉后记成打掉、
        倍数照读，算进这一场。"""
        game = self.dragon(at=2.0)
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "class_wait_ms": {"龙头": 1500}})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game, GameDetector(game, names=DRAGON_NAMES))
        self.wait_for(lambda status: any(slot["slot"] == DRAGON_SLOT and slot["state"] != "empty"
                                         for slot in status["slots"]))
        session = self.begin()
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=15)
        [recent] = [item for item in status["recent"] if item["class_name"] == "龙头"]
        self.assertEqual((recent["outcome"], recent["reason"], recent["effect_role"], recent["payout"]),
                         ("killed", None, "kill_self", 195.0))
        self.assertEqual((status["session"]["boss_kills"], status["session"]["boss_payout"]), (0, 0.0))  # 龙头不算大怪
        self.assertGreaterEqual(self.on_head(game)[0], 2.0 + 1.5 - 1e-6)  # 从它出来算先等
        self.client.post("/api/whack/stop")
        [event] = [event for event in self.events(session) if event["class_name"] == "龙头"]
        self.assertEqual((event["outcome"], event["reason"], event["clicks"]), ("killed", None, 6))

    def test_the_dragon_head_is_played_at_its_own_stake(self) -> None:
        """开着自动倍率，平时 1,000、打龙头 100，桌上还有别人：龙头在场就调到 100（不看桌上有没有别人），调下来
        之前一下都不点它；打掉以后调回 1,000。"""
        game = self.dragon(hits=8, at=2.6, stake=1000, seats=[None, 1000])
        self.auto(stake_low=1000, stake_boss=1000, stake_dragon=100, class_wait_ms={"龙头": 300})
        self.connect(game, GameDetector(game, names=DRAGON_NAMES))
        self.begin()
        status = self.wait_for(lambda status: status["stake"]["why"] == "dragon" and status["stake"]["current"] == 100)
        self.assertEqual((status["stake"]["wanted"], status["stake"]["others"]), (100, 1))
        status = self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=20)
        [recent] = [item for item in status["recent"] if item["class_name"] == "龙头"]
        self.assertEqual((recent["reward"], recent["reward_stake"], recent["payout"]), (19_500, 100, 195.0))
        self.assertEqual([stake for class_id, stake in game.costs if class_id == DRAGON_HEAD], [100] * 8)
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {1000})
        status = self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["changing"] is None
                               and status["stake"]["why"] != "dragon", timeout=15)
        self.assertEqual((game.table.taps, game.table.stake), (["down", "up"], 1000))
        self.assertEqual(status["stake"]["why"], "others")

    def test_a_dragon_stake_above_the_low_one_needs_the_balance(self) -> None:
        """打龙头的倍率比平时的高：和大怪的倍率一样要余额够（这里 500 倍），够就调上去只点它，不够就留在平时的。
        三块宝藏按打倒它时的倍率算：牌子上都是 9,500，倍率 1,000 时赢 9,500 + 100,000，倍率 100 时 9,500 + 10,000。"""
        for rounds, (balance, played, won) in enumerate(((843_000, 1000, 109_500), (300_000, 100, 19_500)), 1):
            with self.subTest(balance=balance):
                game = self.dragon(hits=6, at=2.6, balance=balance)
                self.auto(stake_dragon=1000, class_wait_ms={"龙头": 1200})
                self.connect(game, GameDetector(game, names=DRAGON_NAMES))
                self.begin()
                status = self.wait_for(lambda status: status["stake"]["why"] == "dragon"
                                       and status["stake"]["current"] == played and status["stake"]["sure"])
                self.assertEqual(status["stake"]["wanted"], played)
                self.wait_for(lambda status: any(kill.class_id == DRAGON_HEAD for kill in game.kills), timeout=20)
                self.assertEqual([stake for class_id, stake in game.costs if class_id == DRAGON_HEAD], [played] * 6)
                # 最近判定里留着前几轮的龙头：等这一轮的结算读完，看最新的那只
                status = self.wait_for(lambda status: rounds == sum(item["class_name"] == "龙头" and item["reward"]
                                                                    is not None for item in status["recent"]), timeout=20)
                recent = max((item for item in status["recent"] if item["class_name"] == "龙头"),
                             key=lambda item: item["id"])
                self.assertEqual((recent["reward"], recent["reward_stake"], recent["payout"]),
                                 (won, played, won / played))
                self.client.post("/api/whack/disconnect")
                self.wait_for(lambda status: status["state"] == "idle")

    def by_hand(self, game: FakeGame) -> None:
        """自动倍率关着（游戏里是 1,000），打龙头 100、先等 0.3 s，连上并开始点击。"""
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "stake_auto": False, "stake_dragon": 100,
                                                              "class_wait_ms": {"龙头": 300}})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game, GameDetector(game, names=DRAGON_NAMES))
        self.begin()

    def test_with_the_automatic_stake_off_the_dragon_head_still_gets_its_own_stake(self) -> None:
        """自动倍率关着也照「龙头在场时」打：老鼠照游戏里的 1,000 点；龙头出来就调到 100，调下来之前一下都不点它；
        打掉、结算过去以后调回龙头出来之前的 1,000，之后不再管倍率。"""
        game = self.dragon(hits=8, at=2.6, stake=1000)
        self.by_hand(game)
        status = self.wait_for(lambda status: status["stake"]["why"] == "dragon" and status["stake"]["current"] == 100)
        self.assertEqual((status["stake"]["auto"], status["stake"]["wanted"]), (False, 100))
        self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=20)
        status = self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["changing"] is None
                               and status["stake"]["why"] == "off", timeout=15)
        self.assertEqual((status["stake"]["wanted"], status["stake"]["taps"]), (None, None))
        [recent] = [item for item in status["recent"] if item["class_name"] == "龙头"]
        self.assertEqual((recent["reward"], recent["reward_stake"], recent["payout"]), (19_500, 100, 195.0))
        self.assertEqual([stake for class_id, stake in game.costs if class_id == DRAGON_HEAD], [100] * 8)
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {1000})
        self.assertEqual((game.table.taps, game.table.stake), (["down", "up"], 1000))
        log = [(entry["origin"], entry["before"], entry["after"], entry["status"])
               for entry in reversed(status["stake"]["log"])]
        self.assertEqual(log, [("auto", 1000, 100, "done"), ("auto", 100, 1000, "done")])

    def test_with_the_automatic_stake_off_the_dragon_head_waits_until_the_stake_is_read(self) -> None:
        """自动倍率关着，龙头出来时游戏里是哪一档还读不出来（这里是控件被挡住；12-14 第 55 场是开场的「20W倍」刚
        点过、画面还没跟上）：不按说不准的倍率点它，也不把说不准的那一档记成龙头走后调回哪一档。读出是 1,000 以后，
        调到 100 打它，打掉后调回 1,000。"""
        game = self.dragon(hits=6, at=2.6, stake=1000, hidden=True)
        self.by_hand(game)
        self.wait_for(lambda status: any(slot["slot"] == DRAGON_SLOT and slot["state"] != "empty"
                                         for slot in status["slots"]))
        time.sleep(1.0)  # 早就过了先等的 0.3 s
        self.assertEqual(self.on_head(game), [])
        game.table.hidden = False
        self.wait_for(lambda status: any(item["reward"] is not None for item in status["recent"]), timeout=20)
        self.assertEqual([stake for class_id, stake in game.costs if class_id == DRAGON_HEAD], [100] * 6)
        status = self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["changing"] is None
                               and status["stake"]["why"] == "off", timeout=15)
        self.assertEqual(game.table.stake, 1000)
        log = [(entry["origin"], entry["before"], entry["after"], entry["status"])
               for entry in reversed(status["stake"]["log"])]
        self.assertEqual(log, [("auto", 1000, 100, "done"), ("auto", 100, 1000, "done")])

    def test_stopping_with_the_dragon_head_up_puts_the_stake_back(self) -> None:
        """自动倍率关着，为龙头调到了 100：这时停止点击，调回龙头出来之前的 1,000，龙头还在也不再点。"""
        game = self.dragon(hits=999, at=2.6, stake=1000)
        self.by_hand(game)
        self.wait_for(lambda status: (DRAGON_HEAD, 100) in game.costs)
        self.client.post("/api/whack/stop")
        status = self.wait_for(lambda status: status["stake"]["changing"] is None and status["stake"]["current"] == 1000)
        latest = status["stake"]["log"][0]
        self.assertEqual((latest["origin"], latest["before"], latest["after"], latest["status"]),
                         ("restore", 100, 1000, "done"))
        self.assertEqual((game.table.taps, status["stake"]["why"], status["stake"]["wanted"]), (["down", "up"], "off", None))
        taps = len(game.taps)
        time.sleep(0.4)
        self.assertEqual(len(game.taps), taps)

    def test_disconnecting_with_the_dragon_head_up_says_where_the_stake_was_left(self) -> None:
        """自动倍率关着，为龙头调到了 100 时断开：来不及调回，提示说游戏里停在 100。"""
        game = self.dragon(hits=999, at=2.6, stake=1000)
        self.by_hand(game)
        self.wait_for(lambda status: (DRAGON_HEAD, 100) in game.costs)
        self.client.post("/api/whack/disconnect")
        status = self.wait_for(lambda status: status["state"] == "idle")
        self.assertIn("断开时游戏里的倍率是 100，没有调回龙头出来之前的 1,000", status["notice"] or "")


class BalanceCurveCase(StakeCase):
    """每一场的余额曲线，端到端：场次进行中读到的余额变了就存一笔（最多每 _BALANCE_SAMPLE_S 秒一笔），停止时补上
    最后读到的；页面从 GET /api/whack/sessions/{id}/balance 读它。假游戏的余额一开始是 843,000。"""

    play = PayoutCase.play

    def tapping(self) -> tuple[FakeGame, int]:
        """一只一直在、打不死的小狗，一直有得点。读到本金以后才返回。"""
        game, session = self.play([Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100)
        self.wait_for(lambda status: (status["session"] or {}).get("balance_start") == 843_000)
        return game, session

    def curve(self, session: int) -> dict:
        self.assertTrue(self.engine.store.flush())
        self.assertIsNone(self.engine.store.error)
        response = self.client.get(f"/api/whack/sessions/{session}/balance")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def balances(self, session: int) -> list[int]:
        return [point["balance"] for point in self.curve(session)["points"]]

    def rows(self, session: int) -> int:
        """库里为这一场存了多少笔余额（读曲线时余额没变的不重复给，这里数的是存下的）。"""
        self.assertTrue(self.engine.store.flush())
        connection = sqlite3.connect(self.engine.store.path)
        try:
            return connection.execute("SELECT COUNT(*) FROM balance_samples WHERE session_id = ?",
                                      (session,)).fetchone()[0]
        finally:
            connection.close()

    def test_the_balance_is_kept_while_tapping(self) -> None:
        """每点一下游戏扣一个倍率：曲线从本金一路往下，每秒最多一笔，最后一笔是停止时读到的余额。"""
        game, session = self.tapping()
        game.table.charge = True
        time.sleep(2.6)
        self.client.post("/api/whack/stop")
        last = self.status()["last_session"]
        curve = self.curve(session)
        points = curve["points"]
        balances = [point["balance"] for point in points]
        self.assertEqual((curve["source"], curve["session_id"]), ("samples", session))
        self.assertEqual((balances[0], balances[-1]), (843_000, last["balance"]))
        self.assertLess(last["balance"], 843_000)
        self.assertEqual(balances, sorted(set(balances), reverse=True))  # 只扣不加，没变的不重复
        self.assertGreaterEqual(len(points), 3)
        self.assertLessEqual(len(points), 5)  # 约 3 秒：每秒最多一笔，加上停止时补的
        # 停止时补的那一笔可以离上一笔很近，其余的至少隔 _BALANCE_SAMPLE_S
        gaps = [later["t"] - earlier["t"] for earlier, later in zip(points, points[1:-1])]
        self.assertTrue(all(gap >= 0.99 for gap in gaps), gaps)
        self.assertEqual((curve["start"], curve["end"], curve["low"], curve["high"], curve["samples"]),
                         (843_000, last["balance"], last["balance"], 843_000, len(points)))
        self.assertLess(points[0]["t"], 0.5)  # 第一笔在开始点击时就存下
        self.assertGreaterEqual(curve["duration_s"], points[-1]["t"])
        self.assertIsNotNone(curve["ended_at"])

    def test_a_balance_that_does_not_move_is_kept_once(self) -> None:
        """余额没变就不再存：过了 _BALANCE_SAMPLE_S 不存，停止时也不补。"""
        _, session = self.tapping()
        time.sleep(1.5)
        self.assertEqual(self.rows(session), 1)
        self.client.post("/api/whack/stop")
        self.assertEqual((self.rows(session), self.balances(session)), (1, [843_000]))

    def test_the_last_balance_read_is_kept_when_tapping_stops(self) -> None:
        """余额在上一笔之后不到 _BALANCE_SAMPLE_S 就变了、接着就停了：最后读到的照样补上。"""
        with mock.patch.object(engine_module, "_BALANCE_SAMPLE_S", 60.0):  # 这一场里轮不到下一笔
            game, session = self.tapping()
            game.table.balance = 900_000
            self.wait_for(lambda status: status["session"]["balance"] == 900_000)
            self.assertEqual(self.balances(session), [843_000])
            game.table.balance = None  # 之后读不到余额了（比如奖励页遮住了控件）
            time.sleep(1.0)
            self.client.post("/api/whack/stop")
        curve = self.curve(session)
        self.assertEqual([point["balance"] for point in curve["points"]], [843_000, 900_000])
        # 记在读到它的那一帧上，不是停止的时候
        self.assertGreaterEqual(curve["duration_s"] - curve["points"][-1]["t"], 0.8)

    def test_the_curve_of_a_session_still_running(self) -> None:
        game, session = self.tapping()
        game.table.balance = 700_000
        deadline = time.monotonic() + 5.0
        while self.balances(session) != [843_000, 700_000] and time.monotonic() < deadline:
            time.sleep(0.05)
        curve = self.curve(session)
        self.assertEqual([point["balance"] for point in curve["points"]], [843_000, 700_000])
        self.assertIsNone(curve["ended_at"])
        self.assertEqual(self.status()["session"]["id"], session)  # 还在点

    def test_each_session_has_its_own_curve(self) -> None:
        game, first = self.tapping()
        self.client.post("/api/whack/stop")
        game.table.balance = 500_000
        self.wait_for(lambda status: status["stake"]["balance"] == 500_000)
        second = self.begin()
        self.wait_for(lambda status: (status["session"] or {}).get("balance_start") == 500_000)
        self.client.post("/api/whack/stop")
        self.assertEqual((self.balances(first), self.balances(second)), ([843_000], [500_000]))

    def test_the_stake_of_the_taps_comes_with_the_curve(self) -> None:
        """曲线带着点击时的倍率：老鼠是用 100 打掉的，之后游戏里换成 1,000 再打小狗，就是先 100 后 1,000 两段；
        每一档点了几下加起来是这一次记下的全部点击。"""
        game, session = self.play([Spawn(0.3, 0, MOUSE, 3), Spawn(3.0, 9, DOG, 3)], stake=100)
        self.wait_for(lambda status: len(game.kills) == 1)
        game.table.stake = 1000
        self.wait_for(lambda status: status["stake"]["current"] == 1000)
        self.settle(game)
        self.client.post("/api/whack/stop")
        curve = self.curve(session)
        self.assertEqual([(kill.class_id, kill.taps) for kill in game.kills], [(MOUSE, 3), (DOG, 3)])
        self.assertEqual(game.costs, [(MOUSE, 100)] * 3 + [(DOG, 1000)] * 3)  # 游戏那边每一下收的是哪一档

        runs = curve["stakes"]
        self.assertEqual(([run["stake"] for run in runs], curve["stake_runs"]), ([100, 1000], 2))
        self.assertEqual([level["stake"] for level in curve["stake_levels"]], [100, 1000])
        # 打掉以后还在路上的那一两下也记着，所以每一档至少是游戏收下的那 3 下
        taps = {level["stake"]: level["taps"] for level in curve["stake_levels"]}
        self.assertGreaterEqual(min(taps.values()), 3)
        self.assertEqual([run["taps"] for run in runs], [taps[100], taps[1000]])
        self.assertEqual(sum(taps.values()), sum(event["clicks"] for event in self.events(session)))
        # 每一段从它的第一下算起：老鼠 0.3 秒出来，小狗 3 秒
        self.assertLess(runs[0]["t"], runs[1]["t"])
        self.assertGreaterEqual(runs[1]["t"] - runs[0]["t"], 2.0)
        self.assertLessEqual(runs[1]["t"], curve["duration_s"])

    def test_no_such_session(self) -> None:
        response = self.client.get("/api/whack/sessions/99/balance")
        self.assertEqual((response.status_code, response.json()["error"]), (404, "NOT_FOUND"))

    def gains(self) -> list[dict]:
        self.assertTrue(self.engine.store.flush())
        self.assertIsNone(self.engine.store.error)
        response = self.client.get("/api/whack/gains")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["sessions"]

    def test_what_each_session_won_or_lost(self) -> None:
        """GET /api/whack/gains：每一次的本金和最后一笔，最早的在前，和它的余额曲线、状态里的本金和余额是同一个数；
        两次之间余额变了多少不在任何一次里。"""
        self.assertEqual(self.client.get("/api/whack/gains").json(), {"ok": True, "sessions": []})
        game, first = self.tapping()
        game.table.balance = 900_000  # 第一次赚了 57,000
        self.wait_for(lambda status: status["session"]["balance"] == 900_000)
        self.client.post("/api/whack/stop")
        game.table.balance = 500_000  # 两次之间少了 400,000：不算在哪一次里
        self.wait_for(lambda status: status["stake"]["balance"] == 500_000)
        second = self.begin()
        self.wait_for(lambda status: (status["session"] or {}).get("balance_start") == 500_000)
        game.table.balance = 380_000  # 第二次还在进行，眼下亏了 120,000
        self.wait_for(lambda status: status["session"]["balance"] == 380_000)
        deadline = time.monotonic() + 5.0
        while self.balances(second) != [500_000, 380_000] and time.monotonic() < deadline:
            time.sleep(0.05)

        won, losing = self.gains()
        self.assertEqual((won["session_id"], won["start"], won["end"], won["source"]),
                         (first, 843_000, 900_000, "samples"))
        self.assertEqual((losing["session_id"], losing["start"], losing["end"], losing["source"]),
                         (second, 500_000, 380_000, "samples"))
        self.assertEqual((won["ended_at"] is None, losing["ended_at"] is None), (False, True))
        self.assertEqual((won["purged_s"], losing["purged_s"]), (0.0, 0.0))
        for row in (won, losing):
            curve = self.curve(row["session_id"])
            self.assertEqual((row["start"], row["end"], row["started_at"]),
                             (curve["start"], curve["end"], curve["started_at"]))
            self.assertGreater(row["lasted_s"], 0.0)

        self.client.post("/api/whack/stop")
        last = self.status()["last_session"]
        _, lost = self.gains()
        self.assertEqual((lost["start"], lost["end"], lost["ended_at"] is None),
                         (last["balance_start"], last["balance"], False))


class ProfitStopCase(StakeCase):
    """大怪的「倍数 − 击打数」：本次点击里我们打掉的大怪读到的倍数之和，减去点在大怪上的下数；达到 stop_profit
    就自动停止点击，和按「停止」一样。这里自动倍率关着，大怪和小怪按同一档点：扣的钱分不出是谁的，击打数就是
    发出去的下数（按扣的钱算的见 ChargedTapsCase）。"""

    BOSS_FIGURES = ("boss_taps", "boss_kills", "boss_paid", "boss_payout")
    play = PayoutCase.play

    def test_the_bosses_of_the_session_are_counted(self) -> None:
        game, session = self.play([Spawn(0.3, -2, LION, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)],
                                  settlements={LION: 123_400})
        status = self.wait_for(lambda status: status["session"]["boss_paid"] == 1, timeout=15)
        self.assertEqual({key: status["session"][key] for key in self.BOSS_FIGURES},
                         {"boss_taps": 4, "boss_kills": 1, "boss_paid": 1, "boss_payout": 123.4})
        self.assertEqual((status["session"]["boss_sent"], status["session"]["boss_unread"]), (4, 4))
        self.assertEqual(sum(1 for class_id, _ in game.costs if class_id == LION), 4)
        self.assertGreater(status["session"]["taps"], 4)  # 点小狗的不算
        time.sleep(0.3)
        self.assertEqual(self.status()["session"]["id"], session)  # 没设 stop_profit：照常点

    def test_stopped_when_the_bosses_have_paid_enough(self) -> None:
        """狮子 4 下赢回 123.4 倍：+119.4，设 119 就停；正在点的小狗不再点。"""
        game, session = self.play([Spawn(0.3, -2, LION, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)],
                                  settlements={LION: 123_400}, stop_profit=119)
        status = self.wait_for(lambda status: status["session"] is None, timeout=15)
        last = status["last_session"]
        self.assertEqual((last["id"], last["boss_taps"], last["boss_paid"], last["boss_payout"]), (session, 4, 1, 123.4))
        self.assertEqual(status["notice"], "大怪的「倍数 − 击打数」到了 +119（设的是 119），已自动停止点击")
        self.assertEqual(status["stop_profit"], 119)  # 页面拿它写「达到 +119 自动停」
        taps = len(game.taps)
        time.sleep(0.5)
        self.assertEqual(len(game.taps), taps)

    def test_not_stopped_short_of_it(self) -> None:
        game, session = self.play([Spawn(0.3, -2, LION, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)],
                                  settlements={LION: 123_400}, stop_profit=120)
        self.wait_for(lambda status: status["session"]["boss_paid"] == 1, timeout=15)
        time.sleep(0.3)
        status = self.status()
        self.assertEqual((status["session"]["id"], status["notice"]), (session, None))

    def test_a_boss_counted_at_the_default_counts_too(self) -> None:
        """白熊没有结算页、模型又不认识「白熊龙龟结算」：按默认倍数（85）算赢回来的。"""
        game, session = self.play([Spawn(0.3, -3, BEAR, 4), Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100,
                                  stop_profit=81)
        status = self.wait_for(lambda status: status["session"] is None, timeout=15)
        self.assertEqual({key: status["last_session"][key] for key in self.BOSS_FIGURES},
                         {"boss_taps": 4, "boss_kills": 1, "boss_paid": 1, "boss_payout": 85.0})

    def test_the_setting(self) -> None:
        body = self.client.get("/api/whack/config").json()
        self.assertEqual((body["config"]["stop_profit"], body["limits"]["stop_profit"]), (0, [0, 1_000_000]))
        self.assertEqual(self.status()["stop_profit"], 0)
        changed = self.client.put("/api/whack/config", json={"stop_profit": 500})
        self.assertEqual(changed.json()["config"]["stop_profit"], 500)
        self.assertEqual(self.status()["stop_profit"], 500)
        for bad in (-1, 1_000_001, 2.5):
            self.assertFails(self.client.put("/api/whack/config", json={"stop_profit": bad}), 422, "VALIDATION_ERROR")


class ChargedTapsCase(StakeCase):
    """击打数按扣的钱算，端到端：自动倍率开着、升到打大怪的倍率（只点大怪）以后，点在大怪上的每一下扣没扣钱拿
    画面上的余额对（app.services.whack.charge）。假游戏的大怪被打倒、或者到了出场时长以后还照原样站一会儿
    （FakeGame.linger），这段时间点它不收钱：真机上大怪刚被打倒、超时退场时就是这样，画面上和平常分不出来。"""

    def counted(self, game: FakeGame, class_id: int) -> dict:
        """等这只大怪的每一下都有了结论：击打数等于游戏真收了钱的下数。"""
        charged = sum(1 for cost, _ in game.costs if cost == class_id)
        status = self.wait_for(lambda status: (status["session"] or status["last_session"])["boss_taps"] == charged
                               and len(game.free) > 0, timeout=20)
        return status["session"] or status["last_session"]

    def test_taps_on_a_boss_already_knocked_out_are_not_counted(self) -> None:
        """白熊 14 下打倒，倒下以后还站 1.2 秒：这段时间照样在点（发出去的多出好几下），余额不再少，不算击打。
        升倍率之前按平时的倍率点的那几下分不清，按发出去的算（那时它还活着，游戏也都收了钱）。"""
        game = self.game([Spawn(0.3, -3, BEAR, 14, lifetime=LONG)], charge=True)
        game.linger = 1.2
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["session"]["boss_kills"] == 1, timeout=20)
        session = self.counted(game, BEAR)
        stakes = [stake for cost, stake in game.costs if cost == BEAR]
        self.assertEqual((len(stakes), stakes[-1]), (14, 1000))  # 打倒它的那一下已经是打大怪的倍率
        self.assertGreaterEqual(len(game.free), 3)
        self.assertEqual(session["boss_taps"], 14)
        self.assertGreaterEqual(session["boss_sent"], 14 + len(game.free))
        self.assertEqual(session["boss_unread"], stakes.count(100))

    def test_taps_on_a_boss_that_is_leaving_are_not_counted(self) -> None:
        """白熊到了出场时长，退场的那 1 秒还看得见、照样在点：游戏不收钱，不算击打。"""
        game = self.game([Spawn(0.3, -3, BEAR, 999, lifetime=3.0)], charge=True)
        game.linger = 1.0
        self.auto()
        self.connect(game)
        self.begin()
        self.settle(game)
        session = self.counted(game, BEAR)
        charged = sum(1 for cost, _ in game.costs if cost == BEAR)
        self.assertGreaterEqual(len(game.free), 3)
        self.assertEqual((session["boss_taps"], session["boss_kills"]), (charged, 0))
        self.assertGreaterEqual(session["boss_sent"], charged + len(game.free))
        self.assertEqual(game.table.balance, 843_000 - sum(stake for _, stake in game.costs))

    def test_the_stop_goes_by_the_taps_that_were_charged(self) -> None:
        """狮子 14 下打倒、赢回 20 倍，倒下以后又白点了 1.2 秒：按扣的钱算是 20 − 14 = +6，设 5 就停；按发出去的
        下数算是亏的，到不了。"""
        game = self.game([Spawn(0.3, -2, LION, 14, lifetime=LONG)], charge=True)
        game.linger, game.settlements = 1.2, {LION: 20_000}
        self.auto(stop_profit=5)
        self.connect(game, GameDetector(game, names=SETTLED_NAMES))
        self.begin()
        status = self.wait_for(lambda status: status["session"] is None, timeout=20)
        last = status["last_session"]
        self.assertEqual((last["boss_taps"], last["boss_kills"], last["boss_paid"], last["boss_payout"]), (14, 1, 1, 20.0))
        self.assertLess(last["boss_payout"] - last["boss_sent"], 5)  # 按发出去的下数算还没到
        self.assertEqual(status["notice"], "大怪的「倍数 − 击打数」到了 +6（设的是 5），已自动停止点击")


class BossWaitCase(StakeCase):
    """大怪从第一次被看到起，按它这一类等 class_wait_ms 才点；等的时候照常点小怪。"""

    play = PayoutCase.play
    SCRIPT = (Spawn(0.3, -2, LION, 4, lifetime=LONG), Spawn(0.3, 9, DOG, 999, lifetime=LONG))

    def taps(self, game: FakeGame) -> tuple[list[float], list[float]]:
        """落在左边大怪位置上的、落在别处的点击的游戏时间。"""
        x1, y1, x2, y2 = BOSS_BOXES[-2]
        boss, other = [], []
        for (fx, fy), at in zip(list(game.taps), list(game.tapped_at), strict=False):
            (boss if x1 <= fx <= x2 and y1 <= fy <= y2 else other).append(at)
        return boss, other

    def first_boss_tap(self, **config) -> tuple[float, list[float]]:
        """狮子被打掉以后：落在它身上的第一下的游戏时间，和落在别处的点击的游戏时间。"""
        game, _ = self.play(list(self.SCRIPT), settlements={LION: 123_400}, **config)
        self.wait_for(lambda status: any(kill.class_id == LION for kill in game.kills), timeout=15)
        boss, other = self.taps(game)
        self.assertEqual(len(boss), 4)
        return boss[0], other

    def test_the_boss_is_tapped_after_the_wait_of_its_class(self) -> None:
        """狮子 0.3 s 出来，狮子等 1.5 s：第一下不早于 1.8 s；小狗照常点。"""
        first, other = self.first_boss_tap(class_wait_ms={"狮子": 1500})
        self.assertGreaterEqual(first, 1.8 - 1e-6)
        self.assertLess(first, 2.8)
        self.assertTrue(any(at < 1.8 for at in other))

    def test_by_default_a_lion_waits_too(self) -> None:
        """没给的类别用默认的：狮子等 1.5 s。"""
        first, _ = self.first_boss_tap(class_wait_ms={})
        self.assertGreaterEqual(first, 1.8 - 1e-6)
        self.assertLess(first, 2.8)

    def test_the_wait_of_another_class_does_not_hold_it(self) -> None:
        """只有白熊要等：狮子一出来就点。"""
        first, _ = self.first_boss_tap(class_wait_ms={"狮子": 0, "白熊": 3000})
        self.assertLess(first, 1.0)

    def test_without_a_wait_it_is_tapped_at_once(self) -> None:
        """FAST_CONFIG 里各类大怪都不等。"""
        first, _ = self.first_boss_tap()
        self.assertLess(first, 1.0)

    def test_the_waits_go_into_the_log_when_tapping_starts(self) -> None:
        """每场开始时写下各类大怪等多久（不等的不写），分析时对得上。"""
        with mock.patch.object(engine_module.logger, "info") as info:
            _, session = self.play(list(self.SCRIPT), class_wait_ms={"狮子": 1500})
        info.assert_any_call("whack session %d: bosses wait %s before they are tapped", session,
                             "牛魔王 2000 ms, 狮子 1500 ms, 腾蛇 2000 ms, 龙头 3000 ms")

    def test_the_log_leaves_out_classes_that_are_no_bosses(self) -> None:
        """设了等待、作用却不是大怪的类（小怪、不参与的）不会等，日志里也不写。"""
        with mock.patch.object(engine_module.logger, "info") as info:
            _, session = self.play(list(self.SCRIPT), class_wait_ms={"老鼠": 800}, class_roles={"腾蛇": "ignore"})
        info.assert_any_call("whack session %d: bosses wait %s before they are tapped", session,
                             "牛魔王 2000 ms, 狮子 1500 ms, 龙头 3000 ms")

    def test_the_stake_goes_up_while_the_boss_waits(self) -> None:
        """开着自动倍率：狮子等的时候照常先把倍率调到大怪倍率，等够了第一下就按大怪倍率点。（座位要约 2 秒
        才看得清，所以狮子 2.6 秒才出来。）"""
        game = self.game([Spawn(2.6, -2, LION, 4, lifetime=LONG)])
        game.settlements = {LION: 123_400}
        self.auto(class_wait_ms={"狮子": 1500})
        self.connect(game, GameDetector(game, names=SETTLED_NAMES))
        self.begin()
        self.wait_for(lambda status: any(kill.class_id == LION for kill in game.kills), timeout=20)
        boss, _ = self.taps(game)
        self.assertGreaterEqual(boss[0], 2.6 + 1.5 - 1e-6)
        self.assertEqual([stake for class_id, stake in game.costs if class_id == LION], [1000] * 4)
        self.assertEqual(game.table.taps[:1], ["up"])  # 打掉以后可能已经调回去了

    def test_a_wait_changed_while_tapping_holds_the_next_boss(self) -> None:
        """点击中改了出来后先等，之后出来的大怪立即按新的等（改参数交给了追踪器）。"""
        game, _ = self.play([Spawn(3.0, -2, LION, 4, lifetime=LONG), Spawn(0.3, 9, DOG, 999, lifetime=LONG)],
                            settlements={LION: 123_400})  # FAST_CONFIG：各类大怪都不等
        response = self.client.put("/api/whack/config", json={"class_wait_ms": {"狮子": 2000}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertLess(game.clock(), 3.0)  # 改的时候狮子还没出来
        self.wait_for(lambda status: any(kill.class_id == LION for kill in game.kills), timeout=20)
        boss, _ = self.taps(game)
        self.assertGreaterEqual(boss[0], 3.0 + 2.0 - 1e-6)


class AutoStopCase(StakeCase):
    """自动停止的另外几种：点满几分钟；余额比本金（开始点击后第一次读到的余额）多出、少了设的金额或百分比；
    余额不够点一下。假游戏的余额一开始是 843,000，测试中途改它。看余额的几种要确认 _STOP_HOLD_S，确认的时候不点。"""

    play = PayoutCase.play

    def tapping(self, *, stake: int = 100, **config) -> tuple[FakeGame, int]:
        """一只一直在、打不死的小狗，一直有得点。读到本金以后才返回。"""
        game, session = self.play([Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=stake, **config)
        self.wait_for(lambda status: (status["session"] or {}).get("balance_start") == 843_000)
        return game, session

    def stopped(self) -> dict:
        return self.wait_for(lambda status: status["session"] is None, timeout=10)

    def test_stopped_after_the_minutes(self) -> None:
        with mock.patch.object(engine_module, "_MINUTE_S", 0.02):  # 50 分钟算 1 秒
            game, session = self.play([Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100, stop_minutes=50)
            status = self.stopped()
        self.assertEqual(status["notice"], "点击满 50 分钟，已自动停止点击")
        self.assertEqual(status["last_session"]["id"], session)
        self.assertGreaterEqual(status["last_session"]["elapsed_s"], 1.0)
        self.assertEqual(status["stop_minutes"], 50)  # 页面拿它写「满 50 分钟停」
        taps = len(game.taps)
        time.sleep(0.5)
        self.assertEqual(len(game.taps), taps)

    def test_the_minutes_running_out_behind_a_reward_wait_for_it(self) -> None:
        """点满的时候奖励页（钥匙的宝库开奖）在屏幕上：等它走了才停，奖励照常记上，调回平时的倍率时控件看得见。"""
        with mock.patch.object(engine_module, "_MINUTE_S", 0.02):  # 100 分钟算 2 秒
            game, session = self.play([Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=100, stop_minutes=100)
            game.cover(4.0)  # 一开始就遮住 4 秒：点满的时候还遮着
            covered = []
            stop = self.engine.stop

            def stopping() -> None:
                covered.append(game.covered())
                stop()

            with mock.patch.object(self.engine, "stop", stopping):
                status = self.stopped()
        self.assertEqual(covered, [False])
        self.assertEqual((status["last_session"]["id"], status["notice"]), (session, "点击满 100 分钟，已自动停止点击"))
        self.assertGreaterEqual(status["last_session"]["elapsed_s"], 4.0)

    def test_stopped_when_the_balance_fell_by_the_share(self) -> None:
        game, session = self.tapping(stop_loss_pct=20)
        time.sleep(0.5)
        self.assertEqual(self.status()["session"]["id"], session)  # 还没亏
        game.table.balance = 600_000
        status = self.stopped()
        self.assertEqual(status["notice"], "余额 60万，本金 84.3万，亏了本金的 28.8%（设的是亏 20%），已自动停止点击")
        last = status["last_session"]
        self.assertEqual((last["id"], last["balance_start"], last["balance"]), (session, 843_000, 600_000))

    def test_stopped_when_the_balance_fell_by_the_amount(self) -> None:
        game, _ = self.tapping(stop_loss_wan=30, stop_gain_pct=50)
        game.table.balance = 543_000
        self.assertEqual(self.stopped()["notice"],
                         "余额 54.3万，本金 84.3万，亏了 30万（设的是亏 30 万），已自动停止点击")

    def test_stopped_when_the_balance_rose_by_the_amount(self) -> None:
        game, _ = self.tapping(stop_gain_wan=10, stop_loss_pct=20)
        game.table.balance = 943_000
        self.assertEqual(self.stopped()["notice"],
                         "余额 94.3万，本金 84.3万，赚了 10万（设的是赚 10 万），已自动停止点击")

    def test_stopped_when_the_balance_rose_by_the_share(self) -> None:
        game, _ = self.tapping(stop_gain_pct=50)
        game.table.balance = 1_264_500
        self.assertEqual(self.stopped()["notice"],
                         "余额 126.45万，本金 84.3万，赚了本金的 50.0%（设的是赚 50%），已自动停止点击")

    def test_a_moment_of_a_lower_balance_does_not_stop(self) -> None:
        """余额低于亏损线只有一会儿（不到 _STOP_HOLD_S，比如读错了几帧）：不停。确认的那一会儿不点，读到对的
        余额接着点。"""
        game, session = self.tapping(stop_loss_pct=20)
        game.table.balance = 600_000
        self.wait_for(lambda status: status["session"]["balance"] == 600_000)
        taps = len(game.taps)
        time.sleep(0.8)
        self.assertLessEqual(len(game.taps) - taps, 1)  # 至多一下已经在路上
        game.table.balance = 843_000
        back = game.clock()
        time.sleep(1.5)
        status = self.status()
        self.assertEqual((status["session"]["id"], status["notice"], status["session"]["balance"]),
                         (session, None, 843_000))
        self.assertTrue(any(at > back for at in list(game.tapped_at)))

    def test_not_tapped_while_making_sure(self) -> None:
        """余额到了线上就不再点，确认的时候余额不会因为我们点而掉回线下。游戏从余额里扣点击的倍率，余额比本金
        多 10.5 万、一下 1,000：接着点的话不到 1 秒就掉回 10 万以下，再也停不下来。"""
        game, session = self.tapping(stake=1000, stop_gain_wan=10)
        game.table.balance = 948_000
        self.wait_for(lambda status: status["session"]["balance"] == 948_000)
        game.table.charge = True
        taps = len(game.taps)
        status = self.stopped()
        self.assertEqual((status["last_session"]["id"], status["notice"]),
                         (session, "余额 94.8万，本金 84.3万，赚了 10.5万（设的是赚 10 万），已自动停止点击"))
        self.assertLessEqual(len(game.taps) - taps, 1)

    def test_making_sure_outlasts_a_long_reward(self) -> None:
        """余额到了线下，确认的时候钥匙的宝库开奖遮住控件 4 秒（读不到余额；第 32 场有 18 次钥匙）：确认不因此
        作废、也不用重来，奖励页一走就停，中间一下都没再点。"""
        game, session = self.tapping(stop_loss_pct=20)
        game.table.balance = 600_000
        self.wait_for(lambda status: status["session"]["balance"] == 600_000)
        taps = len(game.taps)
        clear = game.cover(4.0)
        status = self.stopped()
        late = game.clock() - clear  # 跟踪器在钥匙走后还会等结算页最多 1 秒
        self.assertEqual((status["last_session"]["id"], status["notice"]),
                         (session, "余额 60万，本金 84.3万，亏了本金的 28.8%（设的是亏 20%），已自动停止点击"))
        self.assertLessEqual(len(game.taps) - taps, 1)
        self.assertLess(late, 1.8)  # 不是走了以后重新确认 2 秒

    def test_a_balance_read_before_a_reward_does_not_stand_for_after_it(self) -> None:
        """余额到了线下，奖励页接着遮住控件 3 秒，走了以后余额回到线内（遮住之前读的不对，或者奖励补回来了）：
        遮住的时候不拿遮住之前读到的余额确认，奖励页走了接着点。"""
        game, session = self.tapping(stop_loss_pct=20)
        game.table.balance = 600_000
        self.wait_for(lambda status: status["session"]["balance"] == 600_000)
        clear = game.cover(3.0)
        game.table.balance = 843_000
        status = self.wait_for(lambda status: status["session"] is None or status["session"]["balance"] == 843_000)
        self.assertEqual((status["session"] or {}).get("id"), session, status["notice"])
        self.wait_for(lambda status: status["session"] is None or any(at > clear for at in list(game.tapped_at)))
        status = self.status()
        self.assertEqual(((status["session"] or {}).get("id"), status["notice"]), (session, None))

    def test_once_made_sure_it_stops_even_if_the_balance_comes_back(self) -> None:
        """确认了要停，在等奖励页走的时候（白熊、狮子的奖励页上余额照样读得到）余额又回到线内（奖励补回来了）：
        确认了就算数，奖励页走了照样停。"""
        game, session = self.tapping(stop_loss_pct=20)
        game.table.balance = 600_000
        self.wait_for(lambda status: status["session"]["balance"] == 600_000)
        with mock.patch.object(Tracker, "reward_showing", new_callable=mock.PropertyMock, return_value=True):
            time.sleep(2.5)  # 确认了，在等奖励页走
            self.assertEqual(self.status()["session"]["id"], session)
            game.table.balance = 843_000
            self.wait_for(lambda status: status["session"]["balance"] == 843_000)
        status = self.stopped()
        self.assertEqual((status["last_session"]["id"], status["notice"]),
                         (session, "余额 60万，本金 84.3万，亏了本金的 28.8%（设的是亏 20%），已自动停止点击"))

    def test_stopped_when_the_balance_stays_out_of_sight(self) -> None:
        """余额到了线下，接着控件一直看不见（读不到余额）：不确认，等 _STOP_DEFER_S 以后按最后读到的停。"""
        with mock.patch.object(engine_module, "_STOP_DEFER_S", 3.0):
            game, session = self.tapping(stop_loss_pct=20)
            game.table.balance = 600_000
            self.wait_for(lambda status: status["session"]["balance"] == 600_000)
            game.table.hidden = True
            time.sleep(2.5)
            self.assertEqual(self.status()["session"]["id"], session)  # 过了 _STOP_HOLD_S，但读不到：还在等
            status = self.stopped()
        self.assertEqual((status["last_session"]["id"], status["notice"]),
                         (session, "余额 60万，本金 84.3万，亏了本金的 28.8%（设的是亏 20%），已自动停止点击"))

    def test_stopped_when_the_balance_cannot_pay_a_tap(self) -> None:
        """自动倍率关着：余额低于游戏里现在的倍率就停，什么都不用设。"""
        game, session = self.tapping(stake=1000)
        game.table.balance = 800
        status = self.stopped()
        self.assertEqual(status["notice"], "余额只剩 800，不够点一下（倍率 1,000），已自动停止点击")
        self.assertEqual(status["last_session"]["id"], session)

    def test_stopped_when_the_balance_cannot_pay_the_low_stake(self) -> None:
        """自动倍率开着：余额低于平时的倍率（它总能退到这一档）才算不够点一下。"""
        game, session = self.tapping(stake=100, stake_auto=True)
        game.table.balance = 50
        status = self.stopped()
        self.assertEqual((status["last_session"]["id"], status["notice"]),
                         (session, "余额只剩 50，不够点一下（倍率 100），已自动停止点击"))

    def test_told_when_the_balance_cannot_be_read(self) -> None:
        """控件的位置不是在这种比例的画面上量的：读不了余额，赚了多少就停管不了，开始时说一声。（设了亏了多少就停
        时不让开始：tests.test_whack_lossline。）"""
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "stop_gain_pct": 20})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(FakeGame(script=[Spawn(0.3, 9, DOG, 999, lifetime=LONG)]))  # 不画控件，引擎用默认的布局
        self.begin()
        self.assertTrue(self.status()["notice"].startswith("赚了多少就停没有生效："), self.status()["notice"])

    def test_the_settings(self) -> None:
        names = ("stop_minutes", "stop_gain_wan", "stop_gain_pct", "stop_loss_wan", "stop_loss_pct")
        body = self.client.get("/api/whack/config").json()
        self.assertEqual({name: body["config"][name] for name in names}, dict.fromkeys(names, 0))
        self.assertEqual({name: body["limits"][name] for name in names},
                         {"stop_minutes": [0, 1440], "stop_gain_wan": [0, 10_000_000],
                          "stop_gain_pct": [0, 10000], "stop_loss_wan": [0, 10_000_000], "stop_loss_pct": [0, 100]})
        # 大怪出来后先等，按类：默认狮子 1.5 秒、牛魔王和腾蛇 2 秒，另三类不等；龙头 3 秒
        self.assertEqual(body["defaults"]["class_wait_ms"],
                         {"白熊": 0, "龙龟": 0, "狮子": 1500, "牛魔王": 2000, "火焰鸟": 0, "腾蛇": 2000, "龙头": 3000})
        self.assertEqual(body["config"]["class_wait_ms"], body["defaults"]["class_wait_ms"])
        # 改了什么写进日志，分析时对得上（测试里日志关着：看它记了什么）；按类的表只写改了的那几类
        with mock.patch.object(engine_module.logger, "info") as info:
            changed = self.client.put("/api/whack/config", json={"stop_minutes": 90, "stop_loss_pct": 30})
            self.assertEqual(changed.status_code, 200, changed.text)
            waits = self.client.put("/api/whack/config", json={"class_wait_ms": {"狮子": 1750, "新怪": 300}})
            self.assertEqual(waits.status_code, 200, waits.text)
        info.assert_any_call("whack config changed%s: %s", "", "stop_minutes 0 → 90, stop_loss_pct 0 → 30")
        info.assert_any_call("whack config changed%s: %s", "", "class_wait_ms {新怪 - → 300, 狮子 1500 → 1750}")
        # 整张表替换，没列出的类别用默认的
        self.assertEqual(waits.json()["config"]["class_wait_ms"],
                         {**body["defaults"]["class_wait_ms"], "狮子": 1750, "新怪": 300})
        status = self.status()
        self.assertEqual((status["stop_minutes"], status["stop_loss_pct"], status["stop_gain_wan"]), (90, 30, 0))
        for change in ({"stop_minutes": -1}, {"stop_loss_pct": 101}, {"stop_gain_wan": 2.5}, {"stop_gain_pct": 10001},
                       {"class_wait_ms": {"狮子": 30001}}, {"class_wait_ms": {"狮子": -1}},
                       {"class_wait_ms": {"": 100}}, {"class_wait_ms": {"狮子": 1.5}},
                       {"boss_wait_ms": 1500}):  # 12-12 以前所有大怪一个值的等待：不认了
            self.assertFails(self.client.put("/api/whack/config", json=change), 422, "VALIDATION_ERROR")


if __name__ == "__main__":
    unittest.main()
