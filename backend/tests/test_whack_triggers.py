"""读桌面的触发条件端到端：桌上有没有别的玩家、他们的倍率、自己的倍率和余额。真实引擎在内存中
玩一个带有游戏自身控件的游戏（tests.whack_support.Table），条件满足时执行绑定的动作，通过页面
使用的同一套 HTTP。"""

from __future__ import annotations

import time

from app.services.whack.tracker import DRAGON_SLOT
from tests.test_whack_api import DOOR
from tests.test_whack_stake import LONG, StakeCase
from tests.whack_support import BEAR, DRAGON_HEAD, DRAGON_NAMES, FAST_CONFIG, FRAME, MOUSE, TABLE_HUD, GameDetector, Spawn

ROOM = {  # 动作：点一下门，去另一个房间
    "id": "room", "name": "换房间", "leaves_board": True, "frame_width": FRAME[0], "frame_height": FRAME[1],
    "steps": [{"kind": "tap", "x": 0.95, "y": 0.05}, {"kind": "wait", "ms": 300}],
}
UP = {  # 动作：点一下倍率右边的箭头，升一档
    "id": "up", "name": "升一档", "leaves_board": False, "frame_width": FRAME[0], "frame_height": FRAME[1],
    "steps": [{"kind": "tap", "x": TABLE_HUD.up[0], "y": TABLE_HUD.up[1]}, {"kind": "wait", "ms": 200}],
}
NAP = {  # 动作：什么都不点，等一下（只看它执行了几次）
    "id": "nap", "name": "等一下", "leaves_board": False, "steps": [{"kind": "wait", "ms": 100}],
}


def _middle(rect: tuple[float, float, float, float]) -> tuple[float, float]:
    return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2


TOP = {  # 动作：像用户的「20W倍」，点倍率打开面板，等一下，点面板上的 200,000
    "id": "top", "name": "20W倍", "leaves_board": False, "frame_width": FRAME[0], "frame_height": FRAME[1],
    "steps": [{"kind": "tap", "x": _middle(TABLE_HUD.stake)[0], "y": _middle(TABLE_HUD.stake)[1]},
              {"kind": "wait", "ms": 200},
              {"kind": "tap", "x": _middle(TABLE_HUD.panel[-1])[0], "y": _middle(TABLE_HUD.panel[-1])[1]}],
}


def when(name: str, flow: str, *conditions: dict, hold_ms: int = 200, cooldown_ms: int = 60000, **more) -> dict:
    return {"id": name, "flow_id": flow, "conditions": list(conditions), "hold_ms": hold_ms, "cooldown_ms": cooldown_ms,
            **more}


class TableTriggerCase(StakeCase):
    def done(self, runs: int = 1, timeout: float = 15.0) -> dict:
        """执行过这么多次动作，现在没有在执行的。"""
        return self.wait_for(lambda status: len(status["flow_runs"]) >= runs and status["flow"] is None,
                             timeout=timeout)

    def state(self, name: str) -> dict:
        return next(state for state in self.status()["triggers"] if state["id"] == name)

    def test_somebody_sitting_down_sends_us_to_another_room(self) -> None:
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG)])
        game.door, game.next_room = DOOR, [Spawn(0.0, 3, MOUSE, 999, lifetime=LONG)]
        self.fast()  # 自动倍率关着：桌上有谁照样读
        self.put_flows([ROOM], [when("crowd", "room", {"kind": "players"}, hold_ms=300)])
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["others"] == 0)  # 座位要过一会儿才说明没人
        time.sleep(0.5)
        self.assertEqual((game.rooms, self.status()["flow_runs"], self.state("crowd")["holds"]), (0, [], False))
        game.table.seats[1] = 1000
        [run] = self.done()["flow_runs"]
        self.assertEqual((run["flow_id"], run["trigger"], run["trigger_id"], run["status"]),
                         ("room", "auto", "crowd", "done"))
        self.assertEqual(game.rooms, 1)
        # 那个人还坐着（条件还成立），但触发条件在休息：只做一次
        self.wait_for(lambda status: status["triggers"][0]["holds"] is True)
        time.sleep(0.8)
        status = self.status()
        self.assertEqual((game.rooms, len(status["flow_runs"])), (1, 1))
        self.assertGreater(status["triggers"][0]["rest_s"], 50.0)

    def test_a_reward_over_the_controls_neither_counts_nor_breaks(self) -> None:
        """大怪的奖励让游戏的控件变暗，那时看不出桌上有谁：计时接着走，但动作等奖励过去、
        控件又看得见、那个人还在的时候才开始。"""
        hold = 3.0
        game = self.game([Spawn(0.3, -3, BEAR, 2, lifetime=LONG)], seats=[1000, None])
        game.door, game.next_room, game.reward_length = DOOR, [], 3.5
        self.fast()
        self.put_flows([ROOM], [when("crowd", "room", {"kind": "players"}, hold_ms=int(hold * 1000))])
        self.connect(game)
        self.begin()
        began = time.perf_counter() - game._t0
        self.done()
        shown_from = game.tapped_at[1] + game.hit_length + game.reward_delay  # 第二下打倒了白熊
        shown_until = shown_from + game.reward_length
        # 条件持续够久的那一刻，奖励正挡着控件
        self.assertLess(shown_from, began + hold - 0.2)
        self.assertGreater(shown_until, began + hold + 0.5)
        self.assertEqual((game.rooms, len(game.taps)), (1, 3))
        self.assertGreaterEqual(game.tapped_at[2], shown_until - 0.05)  # 不在奖励挡着的时候
        self.assertLess(game.tapped_at[2], shown_until + 1.0)  # 也不用从头再等 3 秒

    def test_the_stake_of_another_player(self) -> None:
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG)], seats=[1000, None])
        game.door, game.next_room = DOOR, []
        self.fast()
        self.put_flows([ROOM], [when("whale", "room", {"kind": "player_stake", "op": "gte", "value": 50_000})])
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["seats"] == [1000, None] and status["stake"]["others"] == 1)
        time.sleep(0.6)
        self.assertEqual((game.rooms, self.state("whale")["holds"]), (0, False))  # 有人，但倍率不够高
        game.table.seats[1] = 50_000
        [run] = self.done()["flow_runs"]
        self.assertEqual((run["trigger_id"], run["status"], game.rooms), ("whale", "done", 1))

    def test_our_stake_raised_once_when_the_balance_allows(self) -> None:
        """「余额够、倍率还在最低档、桌上只有自己 → 点一下升档的箭头」：升完条件就不成立了，
        冷却是 0 也只升一次。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG)])  # 余额 843,000
        conditions = [{"kind": "stake", "op": "lte", "value": 100}, {"kind": "alone"}]
        self.fast()
        self.put_flows([UP], [when("rich", "up", {"kind": "balance", "op": "gte", "value": 900_000}, *conditions,
                                   cooldown_ms=0)])
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["others"] == 0 and status["stake"]["balance"] == 843_000)
        time.sleep(0.6)
        self.assertEqual((game.table.taps, self.status()["flow_runs"], self.state("rich")["holds"]), ([], [], False))
        # 点击中改条件：马上生效
        self.put_flows([UP], [when("rich", "up", {"kind": "balance", "op": "gte", "value": 800_000}, *conditions,
                                   cooldown_ms=0)])
        [run] = self.done()["flow_runs"]
        self.assertEqual((run["flow_id"], run["trigger_id"], run["status"]), ("up", "rich", "done"))
        self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["sure"])
        time.sleep(1.0)
        status = self.status()
        self.assertEqual((game.table.taps, game.table.stake, len(status["flow_runs"])), (["up"], 1000, 1))
        self.assertEqual((status["triggers"][0]["holds"], status["triggers"][0]["rest_s"]), (False, 0.0))

    def test_a_flow_that_sets_the_stake_is_not_followed_by_taps_at_the_stake_it_left(self) -> None:
        """动作改了倍率（像开场的「20W倍」：点倍率打开面板，点 200,000），游戏写出的倍率要 0.4 s 才跟上：这段时间
        画面上还是旧的 100，不能把它当成现在的倍率去点小怪。12-14 第 67–69 场就这样按 20 万点了约 5 下小怪，记录里
        写成 1,000。要等画面写出 200,000、调回平时的 100 之后再点。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG), Spawn(0.3, 4, MOUSE, 999, lifetime=LONG)], lag=0.4)
        self.auto(stake_method="panel")
        self.put_flows([TOP], [when("alone", "top", {"kind": "alone"}, hold_ms=300, cooldown_ms=0, once=True)])
        self.connect(game)
        self.begin()
        [run] = self.done()["flow_runs"]
        self.assertEqual((run["flow_id"], run["status"]), ("top", "done"))
        self.wait_for(lambda status: game.table.stake == 100 and status["stake"]["current"] == 100
                      and status["stake"]["changing"] is None and status["stake"]["sure"], timeout=15)
        time.sleep(0.5)
        self.assertIn("200000", game.table.taps)  # 动作确实把游戏调到了 200,000
        self.assertEqual({stake for _, stake in game.costs}, {100})  # 小怪一下都没有按 200,000 点
        log = [(entry["before"], entry["target"], entry["status"]) for entry in reversed(self.stake()["log"])]
        self.assertEqual(log, [(200_000, 100, "done")])

    def test_a_flow_that_sets_the_stake_while_the_dragon_head_is_up_is_where_the_stake_goes_back_to(self) -> None:
        """自动倍率关着，开始点击时桌上已经有龙头（12-14 第 55 场那样）：程序先记下了游戏里当时的 1,000，接着开场的
        「20W倍」把倍率调到 200,000。龙头照样按 100 打；停止点击（或龙头走了）时要调回动作改成的 200,000，而不是
        动作之前的 1,000。"""
        game = self.game([Spawn(1.3, DRAGON_SLOT, DRAGON_HEAD, 999, lifetime=LONG)], stake=1000)
        game.banners = [0.2]
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "stake_auto": False, "stake_dragon": 100,
                                                              "stake_method": "panel", "class_wait_ms": {"龙头": 300}})
        self.assertEqual(response.status_code, 200, response.text)
        self.put_flows([TOP], [when("alone", "top", {"kind": "alone"}, hold_ms=300, cooldown_ms=0, once=True)])
        self.connect(game, GameDetector(game, names=DRAGON_NAMES))
        self.wait_for(lambda status: any(slot["slot"] == DRAGON_SLOT and slot["state"] != "empty"
                                         for slot in status["slots"]))
        self.begin()
        [run] = self.done()["flow_runs"]
        self.assertEqual((run["flow_id"], run["status"]), ("top", "done"))
        self.wait_for(lambda status: (DRAGON_HEAD, 100) in game.costs and game.table.stake == 100, timeout=15)
        self.client.post("/api/whack/stop")
        status = self.wait_for(lambda status: status["stake"]["changing"] is None and status["session"] is None
                               and status["stake"]["log"][0]["origin"] == "restore", timeout=15)
        latest = status["stake"]["log"][0]
        self.assertEqual((latest["before"], latest["target"], latest["status"]), (100, 200_000, "done"))
        self.assertEqual(game.table.stake, 200_000)
        self.assertEqual({stake for class_id, stake in game.costs if class_id == DRAGON_HEAD}, {100})

    def test_once_while_we_are_alone(self) -> None:
        """「只有自己 → 执行」只执行一次：一直只有自己就不再执行（冷却是 0 也一样）；来了人、又走了，
        才再执行一次。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG)])
        self.fast()
        self.put_flows([NAP], [when("alone", "nap", {"kind": "alone"}, hold_ms=300, cooldown_ms=0, once=True)])
        self.connect(game)
        self.begin()
        [run] = self.done()["flow_runs"]
        self.assertEqual((run["trigger_id"], run["status"]), ("alone", "done"))
        time.sleep(1.5)
        status = self.status()
        self.assertEqual((len(status["flow_runs"]), self.state("alone")["holds"], self.state("alone")["spent"]),
                         (1, True, True))
        game.table.seats[0] = 1000  # 有人坐下：不满足够 0.3 s，就算条件变了
        self.wait_for(lambda status: status["triggers"][0]["holds"] is False and not status["triggers"][0]["spent"])
        self.assertEqual(len(self.status()["flow_runs"]), 1)
        game.table.seats[0] = None  # 他又走了
        self.done(runs=2)
        time.sleep(1.0)
        self.assertEqual((len(self.status()["flow_runs"]), self.state("alone")["spent"]), (2, True))

    def test_once_counts_a_run_by_hand_and_starts_over_in_another_room(self) -> None:
        """手动执行它的动作也算执行过；执行了换房间（重新计数的动作）之后重新算：新房间里只有自己，再执行一次。"""
        game = self.game([Spawn(0.3, 0, MOUSE, 999, lifetime=LONG)])
        game.door, game.next_room = DOOR, [Spawn(0.0, 3, MOUSE, 999, lifetime=LONG)]
        self.fast()
        self.put_flows([NAP, ROOM], [when("alone", "nap", {"kind": "alone"}, hold_ms=300, cooldown_ms=0, once=True)])
        self.connect(game)
        self.begin()
        self.done()
        self.client.post("/api/whack/flows/nap/run")
        self.done(runs=2)
        time.sleep(1.0)
        self.assertEqual((len(self.status()["flow_runs"]), self.state("alone")["spent"]), (2, True))
        self.client.post("/api/whack/flows/room/run")
        runs = self.done(runs=4)["flow_runs"]  # 最新的在前
        self.assertEqual([(run["flow_id"], run["trigger"]) for run in runs],
                         [("nap", "auto"), ("room", "manual"), ("nap", "manual"), ("nap", "auto")])
        self.assertEqual(game.rooms, 1)

    def test_somebody_sitting_down_while_the_stake_is_up(self) -> None:
        """自动倍率 升着倍率打大怪时来了人，触发条件把我们带去另一个房间：那里的小怪只按最低档点。"""
        game = self.game([Spawn(2.6, -3, BEAR, 999, lifetime=LONG)])
        game.door, game.next_room = DOOR, [Spawn(0.0, 0, MOUSE, 999, lifetime=LONG)]
        self.auto()
        self.put_flows([ROOM], [when("crowd", "room", {"kind": "players"})])
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: (BEAR, 1000) in game.costs, timeout=15)
        game.table.seats[0] = 50_000
        self.done()
        self.wait_for(lambda status: (MOUSE, 100) in game.costs, timeout=15)
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {100})
        self.assertEqual((game.rooms, game.table.stake), (1, 100))
