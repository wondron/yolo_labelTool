"""来财复盘的重放：读一场、标出每一下扣没扣钱、按倍率方案重放、打乱顺序对照。

用例里的对局都是 Scene 造出来的：给出本金和一串怪（什么时候开打、几下、哪一档、末尾几下不扣钱、怎么完的），它算出
每一下点击之前的余额、每秒的余额、奖励进余额的时刻，再经 WhackStore 写进库。数字都取得能手算，算法写在各用例的
docstring 里。
"""

from __future__ import annotations

import dataclasses
import itertools
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from app.core.enums import ClassRole, MoleOutcome
from app.services.whack import config as whack_config
from app.services.whack import replay, tracker
from app.services.whack.charge import Charges
from app.services.whack.stake_rules import KILL, STOLEN, TIMEOUT, UNCERTAIN, Plan, plan_from_json
from app.services.whack.store import SessionInfo, WhackStore
from app.services.whack.tracker import Click, Settled

T0 = 100.0  # 场次开始的时刻（场次的时钟）
GAP = 0.25  # 一只怪的点击隔多久一下：二进制里是整的，时刻加减没有舍入

TIMEOUT_UP = ({"kind": "timeout"}, {"kind": "step", "by": 1})  # 「大怪超时 → 升 1 档」


def plan(base: int, *rules: tuple[dict[str, Any], dict[str, Any]], floor: int = 10_000, cap: int = 200_000,
         bankroll: int = 0, gain: int = 0, loss: int = 0, pct: int = 0, chase: int = 0) -> Plan:
    """一个方案：起始档 base，规则是一串（条件, 动作），id 依次是 r1、r2…。缺省不管余额、不设止盈止损、不追分。
    gain、loss 是万；pct 是赚到本金的百分之几就停；chase 是追分的倍数。"""
    return plan_from_json({
        "id": "p", "name": "方案", "base": base, "floor": floor, "cap": cap, "bankroll": bankroll,
        "stop_gain_wan": gain, "stop_gain_pct": pct, "stop_loss_wan": loss, "chase": chase,
        "rules": [{"id": f"r{number}", "on": True, "when": when, "then": then}
                  for number, (when, then) in enumerate(rules, start=1)],
    })


@dataclasses.dataclass
class Foe:
    """剧本里的一只怪：从 at（开始后的秒）起每隔 GAP 点一下。"""

    at: float
    taps: int
    stake: int | tuple[int, ...] = 100_000  # 每一下的档；一个数：都用它
    free: int = 0  # 末尾几下不扣钱
    end: str = "escaped"  # killed 我们打掉 / stolen 被抢 / escaped 超时 / uncertain 不确定 / ours 记成不确定、奖励是我们的
    payout: float = 0.0  # 我们打掉的倍数：进余额的奖励 = 倍数 × 最后一下扣了钱的点击的档
    read: bool = True  # 奖励读到了没有（没读到：余额里照样进，库里没有）
    recorded: tuple[int, float] | None = None  # 库里记的（reward_stake, payout）；不给：打掉那一下的档和 payout
    name: str = "白熊"
    slot: int = -2
    decided: float = 0.5  # 最后一下之后多久判定
    credit: float = 7.0  # 判定之后多久奖励进余额

    @property
    def stakes(self) -> tuple[int, ...]:
        return (self.stake,) * self.taps if isinstance(self.stake, int) else tuple(self.stake)

    @property
    def times(self) -> list[float]:
        return [self.at + GAP * number for number in range(self.taps)]

    @property
    def paid(self) -> int:
        return self.taps - self.free

    @property
    def won(self) -> bool:
        return self.end in ("killed", "ours")

    @property
    def t_decided(self) -> float:
        return (self.times[-1] if self.taps else self.at) + self.decided

    @property
    def kill_stake(self) -> int:
        return self.stakes[self.paid - 1]

    @property
    def prize(self) -> int:
        return round(self.payout * self.kill_stake) if self.won else 0


@dataclasses.dataclass
class Key:
    """剧本里的一把钥匙（宝库）。"""

    at: float
    stake: int
    payout: float
    credit: float = 5.0  # 出现之后多久奖励进余额

    @property
    def prize(self) -> int:
        return round(self.payout * self.stake)


class Scene:
    """一场对局的剧本。本金 start；每一下点击带着它之前的余额；余额样本每秒一笔（dense），或者像真的库那样只在
    变了的那一秒才有；balances=False：一笔余额都没读到。lag：画面上的余额比真的晚多久（真的对局里晚一两下）：
    0 是前面扣了钱的点击都已经扣掉；0.3 是上一下（0.25 秒前）的扣款还看不到，再上一下的看得到。"""

    def __init__(self, start: int = 50_000_000, *, low: int | None = 1_000, boss: int | None = 100_000,
                 dense: bool = True, balances: bool = True, lag: float = 0.0) -> None:
        self.start, self.dense, self.balances, self.lag = start, dense, balances, lag
        self.config = {key: value for key, value in (("stake_low", low), ("stake_boss", boss)) if value is not None}
        self.foes: list[Foe] = []
        self.keys: list[Key] = []
        self.ids: list[int] = []  # 写库以后：每只怪的编号，和 foes 一一对应

    def add(self, at: float, taps: int, **more: Any) -> Foe:
        foe = Foe(at, taps, **more)
        self.foes.append(foe)
        return foe

    def key(self, at: float, stake: int, payout: float, **more: Any) -> Key:
        key = Key(at, stake, payout, **more)
        self.keys.append(key)
        return key

    def _moves(self) -> list[tuple[float, int]]:
        """余额怎么变：(什么时候, 变多少)。"""
        moves = [(t, -stake) for foe in self.foes
                 for number, (t, stake) in enumerate(zip(foe.times, foe.stakes)) if number < foe.paid]
        moves.extend((foe.t_decided + foe.credit, foe.prize) for foe in self.foes if foe.won)
        moves.extend((key.at + key.credit, key.prize) for key in self.keys)
        return sorted(moves)

    def write(self, store: WhackStore, *, end: float | None = 70.0, last: int = 70) -> int:
        """写进库，返回场次的编号。end：场次在开始后多久结束（None：还在打）；last：余额样本到开始后第几秒。"""
        session = store.begin_session(SessionInfo(device="phone", model="m.onnx", frame_width=320, frame_height=148,
                                                  config=self.config, holes={"points": []}), T0)
        moves = self._moves()

        def before(t: float) -> int | None:
            """t 这一刻画面上的余额：t − lag 之前的变动都算进去了（正好在那一刻的还没有）。"""
            if not self.balances:
                return None
            return self.start + sum(delta for when, delta in moves if when < t - self.lag)

        self.ids = []
        for uid, foe in enumerate(self.foes, start=1):
            clicks = tuple(Click(slot=foe.slot, x=10.0, y=20.0, width=320, height=148, frame_seq=number,
                                 t_frame=T0 + t - 0.05, t_sent=T0 + t, t_down=T0 + t + 0.02, t_up=T0 + t + 0.05,
                                 ok=True, stake=stake, balance=before(t))
                           for number, (t, stake) in enumerate(zip(foe.times, foe.stakes)))
            outcome = MoleOutcome.KILLED if foe.end in ("killed", "stolen") else (
                MoleOutcome.ESCAPED if foe.end == "escaped" else MoleOutcome.UNCERTAIN)
            role = ClassRole.KILL_SELF if foe.won else ClassRole.KILL_OTHER if foe.end == "stolen" else None
            decided = T0 + foe.t_decided
            settled = Settled(
                uid=uid, session_id=session, slot=foe.slot, class_id=0, class_name=foe.name, vote_share=0.9,
                votes={foe.name: 9}, frames=10, outcome=outcome,
                reason="frame_gap" if outcome is MoleOutcome.UNCERTAIN else None, effect_class=None, effect_role=role,
                clicks=clicks, box=(0.1, 0.2, 0.3, 0.4), effect_box=None, t_appear=T0 + foe.at - 1.5,
                t_confirm=T0 + foe.at - 1.4, t_last_seen=decided - 0.1, t_vanish=decided - 0.05,
                t_effect=decided if foe.won else None, t_decided=decided, image_appear=None, image_last=None,
                image_effect=None)
            stake, payout = (foe.recorded or (foe.kill_stake, foe.payout)) if foe.won else (None, None)
            mole = store.record(settled, keyframes=False, stake=stake, payout=None)
            if foe.won and foe.read:
                store.reward(mole, foe.prize, stake, payout)
            self.ids.append(mole)
        for key in self.keys:
            bonus = store.record_bonus(session, "钥匙", T0 + key.at, key.stake)
            store.bonus_reward(bonus, key.prize, key.payout)
        if self.balances:
            previous = None
            for second in range(last + 1):
                value = before(second) if second else self.start
                if self.dense or value != previous:
                    store.balance(session, T0 + second, value)
                previous = value
        if end is not None:
            store.end_session(session, T0 + end)
        assert store.flush()
        return session


def three(scene: Scene) -> Scene:
    """三只大怪，都用 10 万档：

    白熊    10.125 起 8 下，末尾 2 下不扣：实扣 6 下，成本 60 万；我们打掉，20 倍，奖励 200 万；
            最后一下 11.875，判定 12.375，奖励 19.375 进余额（第 20 秒的样本里看得到）
    狮子    30.125 起 10 下全扣：成本 100 万；超时；最后一下 32.375，判定 32.875
    牛魔王  50.125 起 5 下全扣：成本 50 万；我们打掉，3 倍，奖励 30 万；最后一下 51.125，判定 51.625，
            奖励 58.625 进余额（第 59 秒的样本）

    实际的本场盈亏一路是：−60 万（第 12 秒起）→ +140 万（第 20 秒起）→ +40 万（第 33 秒起）→ −10 万（第 52 秒起）
    → +20 万（第 59 秒起）。大怪盈亏（次）：(20 − 6) + (−10) + (3 − 5) = +2。"""
    scene.add(10.125, 8, free=2, end="killed", payout=20, name="白熊", slot=-2)
    scene.add(30.125, 10, end="escaped", name="狮子", slot=-3)
    scene.add(50.125, 5, end="killed", payout=3, name="牛魔王", slot=-4)
    return scene


ACTUAL_THREE = {"gain": 200_000, "low": -600_000, "high": 1_400_000, "boss_cost": 2_100_000,
                "boss_reward": 2_300_000, "taps": 21, "kills": 2, "timeouts": 1, "net": 2.0}


class ReplayCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="来财 replay ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / "数据"
        self.store = WhackStore(self.directory)
        self.addCleanup(self.store.close)
        self.path = self.directory / "whack.db"

    def run_one(self, session: int, the_plan: Plan | None) -> dict[str, Any]:
        with replay.opened(self.path) as connection:
            out = replay.run_session(connection, session, the_plan)
        assert out is not None
        return out

    def boss(self, out: dict[str, Any], name: str) -> dict[str, Any]:
        (found,) = [boss for boss in out["bosses"] if boss["class_name"] == name]
        return found

    def assertTimes(self, got: list[float], want: list[float]) -> None:
        """时刻保留两位小数，正好落在半分上的往哪边都行。"""
        self.assertEqual(len(got), len(want))
        for one, other in zip(got, want):
            self.assertAlmostEqual(one, other, delta=0.006)


class ActualCase(ReplayCase):
    """没有方案：只出实际的那一半。"""

    def test_without_a_plan_only_the_actual_half_is_filled(self) -> None:
        session = three(Scene()).write(self.store)
        out = self.run_one(session, None)
        self.assertEqual(out["actual"], ACTUAL_THREE)
        self.assertIsNone(out["base"])
        self.assertIsNone(out["rule"])
        self.assertIsNone(out["diff"])
        self.assertEqual(out["fires"], [])
        self.assertIsNone(out["stopped"])
        self.assertIsNone(out["lanes"]["rule"])
        self.assertEqual(out["bonuses"], [])
        for boss in out["bosses"]:
            self.assertIsNone(boss["rule"])
            self.assertEqual(boss["fired"], [])
            self.assertIsNone(boss["stake_after"])

    def test_the_session_and_each_boss(self) -> None:
        scene = three(Scene())
        session = scene.write(self.store)
        out = self.run_one(session, None)
        described = out["session"]
        self.assertEqual((described["id"], described["duration_s"], described["stake_low"], described["stake_boss"],
                          described["start"], described["end"]), (session, 70.0, 1_000, 100_000, 50_000_000, 50_200_000))
        self.assertTrue(described["started_at"] and described["ended_at"])
        self.assertEqual([boss["class_name"] for boss in out["bosses"]], ["白熊", "狮子", "牛魔王"])
        self.assertEqual([boss["id"] for boss in out["bosses"]], scene.ids)
        bear, lion, bull = out["bosses"]
        self.assertEqual((bear["result"], bear["ours"], bear["sent"], bear["paid"], bear["controlled"], bear["payout"],
                          bear["payout_note"], bear["net"], bear["slot"]),
                         ("killed", True, 8, 6, 8, 20.0, None, 14.0, -2))
        self.assertEqual(bear["actual"], {"stake": 100_000, "mixed": False, "cost": 600_000, "reward": 2_000_000})
        self.assertTimes([bear["t_appear"], bear["t_first"], bear["t_last"], bear["t_decided"]],
                         [8.625, 10.125, 11.875, 12.375])
        self.assertEqual((lion["result"], lion["ours"], lion["sent"], lion["paid"], lion["payout"], lion["net"]),
                         ("escaped", False, 10, 10, None, -10.0))
        self.assertEqual(lion["actual"], {"stake": 100_000, "mixed": False, "cost": 1_000_000, "reward": 0})
        self.assertEqual((bull["paid"], bull["payout"], bull["net"]), (5, 3.0, -2.0))
        self.assertEqual(bull["actual"], {"stake": 100_000, "mixed": False, "cost": 500_000, "reward": 300_000})

    def test_the_curve_follows_the_balance_and_the_lanes_follow_the_taps(self) -> None:
        session = three(Scene()).write(self.store)
        out = self.run_one(session, None)
        curve = out["curve"]
        self.assertEqual(len(curve), 71)  # 每秒一笔，第 0 到第 70 秒
        self.assertEqual(curve[0], [0.0, 0, None])
        self.assertEqual(curve[-1], [70.0, 200_000, None])
        self.assertEqual({point[0]: point[1] for point in curve if point[0] in (11.0, 12.0, 19.0, 20.0, 33.0, 52.0, 59.0)},
                         {11.0: -400_000, 12.0: -600_000, 19.0: -600_000, 20.0: 1_400_000, 33.0: 400_000,
                          52.0: -100_000, 59.0: 200_000})
        lanes = out["lanes"]["actual"]
        self.assertEqual([(lane[2], lane[3]) for lane in lanes], [(100_000, 8), (100_000, 10), (100_000, 5)])
        self.assertTimes([lane[0] for lane in lanes], [10.125, 30.125, 50.125])
        self.assertTimes([lane[1] for lane in lanes], [11.875, 32.375, 51.125])

    def test_the_notes_say_how_the_taps_were_told_apart(self) -> None:
        """白熊末尾 2 下不扣钱：0.6 秒以后的余额还是没少，标成没扣（free）。别的 21 下都对上了扣款。
        余额首尾差 20 万正好等于大怪的账（拿回 230 万 − 扣的 210 万）：ledger_gap 是 0。"""
        session = three(Scene()).write(self.store)
        notes = self.run_one(session, None)["notes"]
        self.assertEqual(notes, {"labels": {"paid": 21, "free": 2, "unread": 0, "na": 0}, "estimated": 0, "odd": 0,
                                 "refigured": 0, "uncredited": 0, "vaults": 0, "vaults_scaled": 0, "ledger_gap": 0})

    def test_taps_hidden_by_a_reward_are_unread_and_not_charged(self) -> None:
        """真的库里余额只在变了的时候才有一笔。白熊末尾 2 下（11.625、11.875）之后，下一笔变了的余额就是奖励到账
        （第 20 秒）：这 2 下有没有扣钱被奖励盖住了，标成看不出（unread），和没扣的一样不算钱。合计不变。"""
        session = three(Scene(dense=False)).write(self.store)
        out = self.run_one(session, None)
        self.assertEqual(out["notes"]["labels"], {"paid": 21, "free": 0, "unread": 2, "na": 0})
        self.assertEqual(out["actual"], ACTUAL_THREE)

    def test_a_session_still_being_played(self) -> None:
        session = three(Scene()).write(self.store, end=None)
        out = self.run_one(session, plan(50_000, TIMEOUT_UP))
        self.assertIsNone(out["session"]["ended_at"])
        self.assertEqual(out["session"]["duration_s"], 70.0)  # 到最后一笔余额为止
        self.assertEqual(out["actual"], ACTUAL_THREE)
        self.assertEqual(out["rule"]["gain"], 0)

    def test_a_session_without_any_balance_is_not_replayed(self) -> None:
        """一笔余额都没读到：没有可加差额的曲线，每一下扣没扣钱也无从对起（都是看不出，只有打掉的那两下算扣了）。
        给了方案也只出实际的那一半；全部场次、打乱对照都不算它。"""
        session = three(Scene(balances=False)).write(self.store)
        out = self.run_one(session, plan(50_000, TIMEOUT_UP))
        self.assertEqual((out["session"]["start"], out["session"]["end"]), (None, None))
        self.assertEqual(out["actual"], {"gain": None, "low": None, "high": None, "boss_cost": 200_000,
                                         "boss_reward": 2_300_000, "taps": 2, "kills": 2, "timeouts": 1, "net": 21.0})
        self.assertEqual(out["curve"], [])
        self.assertEqual(out["notes"]["labels"], {"paid": 0, "free": 0, "unread": 23, "na": 0})
        self.assertIsNone(out["notes"]["ledger_gap"])
        self.assertEqual((out["base"], out["rule"], out["diff"], out["fires"], out["stopped"], out["lanes"]["rule"]),
                         (None, None, None, [], None, None))
        self.assertEqual([(boss["rule"], boss["fired"], boss["stake_after"]) for boss in out["bosses"]],
                         [(None, [], None)] * 3)
        with replay.opened(self.path) as connection:
            game = replay._prepare(connection, session, replay._Means(connection))
            with self.assertRaises(ValueError):
                replay._replay(game, plan(50_000), detail=False)
            everything = replay.run_all(connection, plan(50_000, TIMEOUT_UP))
            shuffled = replay.shuffle(connection, plan(50_000, TIMEOUT_UP), session_id=None, times=5)
            alone = replay.shuffle(connection, plan(50_000, TIMEOUT_UP), session_id=session, times=5)
        self.assertEqual((everything["sessions"], everything["skipped"]), ([], [{"id": session, "why": "empty"}]))
        self.assertEqual((shuffled["sessions"], alone["sessions"], alone["bosses"], alone["real"]), (0, 0, 0, 0))

    def test_a_boss_recorded_as_decided_before_its_last_tap(self) -> None:
        """库里的判定时刻比最后一下点击还早（记录时序乱了）：按最后一下算，打掉的那一下的奖励照样在。"""
        scene = Scene()
        scene.add(10.125, 4, end="killed", payout=10, decided=-0.3)
        out = self.run_one(scene.write(self.store), plan(50_000))
        (bear,) = out["bosses"]
        self.assertEqual(bear["t_decided"], bear["t_last"])
        self.assertEqual(bear["rule"], {"stake": 50_000, "mixed": False, "cost": 200_000, "reward": 500_000})
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"]), (600_000, 300_000))

    def test_the_killing_tap_is_one_the_rules_control_even_when_none_was_matched(self) -> None:
        """白熊先用 10 万档点了 2 下，再用平时的 1000 点了 2 下，是我们打掉的；余额一笔都没读到，哪一下都对不上
        扣款。打掉的那一下取最后一下受规则管的（第 2 下，10 万档），倍数 = 200 万 ÷ 10 万 = 20，不是除以 1000。"""
        scene = Scene(balances=False)
        scene.add(10.125, 4, stake=(100_000, 100_000, 1_000, 1_000), free=2, end="killed", payout=20)
        (bear,) = self.run_one(scene.write(self.store), None)["bosses"]
        self.assertEqual((bear["payout"], bear["payout_note"], bear["controlled"], bear["paid"]), (20.0, None, 2, 3))
        self.assertEqual(bear["actual"], {"stake": 100_000, "mixed": True, "cost": 102_000, "reward": 2_000_000})


class FlatCase(ReplayCase):
    """没有规则的方案：整场都用起始档。"""

    def test_the_same_stake_as_played_gives_the_same_game(self) -> None:
        session = three(Scene()).write(self.store)
        out = self.run_one(session, plan(100_000))
        self.assertEqual(out["rule"], ACTUAL_THREE)
        self.assertEqual(out["base"], ACTUAL_THREE)
        self.assertEqual(out["diff"], 0)
        self.assertTrue(all(point[2] == point[1] for point in out["curve"]))
        self.assertEqual(out["lanes"]["rule"], out["lanes"]["actual"])
        for boss in out["bosses"]:
            self.assertEqual(boss["rule"], boss["actual"])
            self.assertEqual((boss["fired"], boss["stake_after"]), ([], 100_000))
        self.assertEqual(out["fires"], [])

    def test_the_two_lines_coincide_when_the_balance_lags_behind_the_taps(self) -> None:
        """画面上的余额晚一下：每一下的扣款要到下下一下才看得到。档一样时规则那条线还是和实际的逐点重合
        （还没看到的扣款两边都没画进去）；档翻倍时最低最高也和不晚的时候一样。"""
        session = three(Scene(lag=0.3)).write(self.store)
        out = self.run_one(session, plan(100_000))
        self.assertEqual(out["notes"]["labels"], {"paid": 21, "free": 2, "unread": 0, "na": 0})
        self.assertEqual(out["actual"], ACTUAL_THREE)
        self.assertEqual(out["rule"], ACTUAL_THREE)
        self.assertEqual(out["diff"], 0)
        self.assertTrue(all(point[2] == point[1] for point in out["curve"]))
        doubled = self.run_one(session, plan(200_000))
        self.assertEqual(doubled["rule"], {"gain": 400_000, "low": -1_200_000, "high": 2_800_000,
                                           "boss_cost": 4_200_000, "boss_reward": 4_600_000, "taps": 21, "kills": 2,
                                           "timeouts": 1, "net": 2.0})
        self.assertTrue(all(point[2] == 2 * point[1] for point in doubled["curve"]))

    def test_a_reward_that_arrives_after_the_last_balance_still_ends_the_line(self) -> None:
        """余额只读到第 55 秒：牛魔王的奖励（第 58.6 秒到）不在实际的盈亏里，实际是 −10 万。起始档 20 万：差额是
        成本 −210 万、奖励 +200 万（白熊）+30 万（牛魔王），规则下 +10 万。最后一笔余额那个点上牛魔王的奖励差还
        没算进去（−20 万）：线的末端补一个点，和合计是同一个数，而且不画到这一场结束以后去。"""
        session = three(Scene()).write(self.store, end=70.0, last=55)
        out = self.run_one(session, plan(200_000))
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["diff"]), (-100_000, 100_000, 200_000))
        self.assertEqual(out["notes"]["uncredited"], 1)
        self.assertEqual(out["curve"][-2:], [[55.0, -100_000, -200_000], [70.0, -100_000, 100_000]])

    def test_twice_the_stake_doubles_what_was_charged_and_what_was_won(self) -> None:
        """起始档 20 万：成本 21 下 × 20 万 = 420 万（没扣钱的 2 下不花钱），奖励 (20 + 3) × 20 万 = 460 万，
        本场 +40 万，比实际多 20 万。一路是：−120 万 → +280 万 → +80 万 → −20 万 → +40 万。"""
        session = three(Scene()).write(self.store)
        out = self.run_one(session, plan(200_000))
        self.assertEqual(out["rule"], {"gain": 400_000, "low": -1_200_000, "high": 2_800_000, "boss_cost": 4_200_000,
                                       "boss_reward": 4_600_000, "taps": 21, "kills": 2, "timeouts": 1, "net": 2.0})
        self.assertEqual(out["base"], out["rule"])
        self.assertEqual(out["diff"], 200_000)
        self.assertEqual(self.boss(out, "白熊")["rule"],
                         {"stake": 200_000, "mixed": False, "cost": 1_200_000, "reward": 4_000_000})
        # 白熊的奖励第 20 秒才到：到那时为止规则那条线也还没涨
        self.assertEqual({point[0]: point[2] for point in out["curve"]
                          if point[0] in (12.0, 19.0, 20.0, 33.0, 52.0, 59.0)},
                         {12.0: -1_200_000, 19.0: -1_200_000, 20.0: 2_800_000, 33.0: 800_000, 52.0: -200_000,
                          59.0: 400_000})
        self.assertEqual(out["curve"][-1], [70.0, 200_000, 400_000])
        self.assertEqual([(lane[2], lane[3]) for lane in out["lanes"]["rule"]],
                         [(200_000, 8), (200_000, 10), (200_000, 5)])

    def test_a_boss_tapped_at_the_usual_stake_is_left_as_played_but_still_counts_for_the_rules(self) -> None:
        """狮子 6 下都是平时的倍率 1000（不高于平时倍率：不归规则管，按扣了钱算），超时；白熊 4 下 20 万档，超时。
        方案起始档 5 万，超时升一档：狮子照实际（成本 6000），但它超时照样让规则升到 10 万；白熊就按 10 万打
        （成本 40 万，实际 80 万），它超时再升到 20 万。只用起始档：白熊按 5 万，成本 20 万。"""
        scene = Scene()
        scene.add(10.125, 6, stake=1_000, name="狮子", slot=-3)
        scene.add(30.125, 4, stake=200_000, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, TIMEOUT_UP))
        lion, bear = out["bosses"]
        self.assertEqual((lion["controlled"], lion["paid"], lion["rule"]), (0, 6, lion["actual"]))
        self.assertEqual(lion["actual"], {"stake": 1_000, "mixed": False, "cost": 6_000, "reward": 0})
        self.assertEqual((lion["fired"], lion["stake_after"]), (["r1"], 100_000))
        self.assertEqual(bear["rule"], {"stake": 100_000, "mixed": False, "cost": 400_000, "reward": 0})
        self.assertEqual((bear["fired"], bear["stake_after"]), (["r1"], 200_000))
        self.assertEqual(out["notes"]["labels"], {"paid": 4, "free": 0, "unread": 0, "na": 6})
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["base"]["gain"], out["diff"]),
                         (-806_000, -406_000, -206_000, 400_000))

    def test_a_boss_killed_at_the_usual_stake_keeps_its_reward(self) -> None:
        """腾蛇是按平时的倍率 1000 打掉的（30 倍，3 万）：那一下不归规则管，奖励照实际，不乘规则的档。"""
        scene = Scene()
        scene.add(10.125, 4, stake=1_000, end="killed", payout=30, name="腾蛇", slot=-3)
        out = self.run_one(scene.write(self.store), plan(50_000))
        (snake,) = out["bosses"]
        self.assertEqual((snake["controlled"], snake["payout"], snake["net"]), (0, 30.0, 26.0))
        self.assertEqual(snake["rule"], {"stake": 1_000, "mixed": False, "cost": 4_000, "reward": 30_000})
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["diff"]), (26_000, 26_000, 0))

    def test_a_kill_whose_charge_was_never_matched_costs_the_stake_the_rules_would_use(self) -> None:
        """白熊 2 下（10 万档）之后余额都没少，标成没扣；可它是我们打掉的（10 倍，奖励 100 万）：打掉的那一下一定
        扣了钱，按扣了算（实扣 1 下、成本 10 万）。它的扣款在余额里对不上是哪一笔，差额在发出的那一刻就记。
        起始档 20 万：成本多 10 万、奖励多 100 万，规则下 = 100 万 − 10 万 + 100 万 = 190 万。"""
        scene = Scene()
        scene.add(10.125, 2, free=2, end="killed", payout=10)
        out = self.run_one(scene.write(self.store), plan(200_000))
        (bear,) = out["bosses"]
        self.assertEqual(out["notes"]["labels"], {"paid": 0, "free": 2, "unread": 0, "na": 0})
        self.assertEqual((bear["sent"], bear["paid"], bear["net"]), (2, 1, 9.0))
        self.assertEqual(bear["actual"], {"stake": 100_000, "mixed": False, "cost": 100_000, "reward": 1_000_000})
        self.assertEqual(bear["rule"], {"stake": 200_000, "mixed": False, "cost": 200_000, "reward": 2_000_000})
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["diff"]), (1_000_000, 1_900_000, 900_000))
        # 差额在发出的那一刻就在线上了：第 11 秒（奖励还没到）规则那条线已经低 10 万
        self.assertEqual({point[0]: point[2] for point in out["curve"] if point[0] in (10.0, 11.0, 19.0)},
                         {10.0: 0, 11.0: -100_000, 19.0: 1_900_000})

    def test_small_moles_and_the_dragon_are_not_bosses(self) -> None:
        """洞里的小怪、龙头（槽位 −100）不进大怪的列表，它们的点击照实际：只是把它们自己的扣款对掉。"""
        scene = three(Scene())
        scene.add(40.125, 4, stake=1_000, name="老鼠", slot=3)
        scene.add(42.125, 3, stake=100_000, name="龙头", slot=tracker.DRAGON_SLOT)
        out = self.run_one(scene.write(self.store), plan(200_000))
        self.assertEqual([boss["class_name"] for boss in out["bosses"]], ["白熊", "狮子", "牛魔王"])
        self.assertEqual(out["actual"]["gain"], 200_000 - 4_000 - 300_000)
        self.assertEqual(out["notes"]["ledger_gap"], -304_000)
        self.assertEqual(out["diff"], 200_000)  # 和没有它们的时候一样


class RuleCase(ReplayCase):
    """带规则的方案：规则在每只大怪判定时看一次。"""

    def test_a_timeout_raises_the_stake_for_the_next_boss(self) -> None:
        """起始档 5 万，超时升一档。白熊按 5 万：成本 30 万、奖励 100 万；狮子按 5 万：成本 50 万，它超时，升到
        10 万；牛魔王按 10 万：成本 50 万、奖励 30 万。本场 −30 + 100 − 50 − 50 + 30 = 0，一路是
        −30 万 → +70 万 → +20 万 → −30 万 → 0。只用起始档是实际的一半：+10 万。"""
        session = three(Scene()).write(self.store)
        out = self.run_one(session, plan(50_000, TIMEOUT_UP))
        self.assertEqual(out["rule"], {"gain": 0, "low": -300_000, "high": 700_000, "boss_cost": 1_300_000,
                                       "boss_reward": 1_300_000, "taps": 21, "kills": 2, "timeouts": 1, "net": 2.0})
        self.assertEqual(out["base"]["gain"], 100_000)
        self.assertEqual(out["diff"], -200_000)
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 1}])
        bear, lion, bull = out["bosses"]
        self.assertEqual((bear["fired"], bear["stake_after"]), ([], 50_000))
        self.assertEqual((lion["fired"], lion["stake_after"]), (["r1"], 100_000))
        self.assertEqual((bull["fired"], bull["stake_after"]), ([], 100_000))
        self.assertEqual(bull["rule"], {"stake": 100_000, "mixed": False, "cost": 500_000, "reward": 300_000})
        self.assertEqual([(lane[2], lane[3]) for lane in out["lanes"]["rule"]],
                         [(50_000, 8), (50_000, 10), (100_000, 5)])
        self.assertIsNone(out["stopped"])

    def test_the_stake_of_the_killing_tap_decides_the_reward_even_when_it_changes_mid_boss(self) -> None:
        """两只同时在场。狮子 4 下（10.125–10.875）超时，11.375 判定；白熊 8 下（10.5625–12.3125），我们打掉，
        10 倍。实际都是 10 万档：−40 − 80 + 100 = −20 万。
        起始档 5 万，超时升一档：狮子 4 下 5 万（20 万）；白熊在狮子判定之前的 4 下是 5 万、之后的 4 下是
        10 万（成本 60 万），打掉的那一下在后面，按 10 万拿奖励 100 万。本场 −20 − 60 + 100 = +20 万。"""
        scene = Scene()
        scene.add(10.125, 4, name="狮子", slot=-3)
        scene.add(10.5625, 8, end="killed", payout=10, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, TIMEOUT_UP))
        self.assertEqual(out["notes"]["labels"], {"paid": 12, "free": 0, "unread": 0, "na": 0})
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["base"]["gain"], out["diff"]),
                         (-200_000, 200_000, -100_000, 400_000))
        bear = self.boss(out, "白熊")
        self.assertEqual(bear["actual"], {"stake": 100_000, "mixed": False, "cost": 800_000, "reward": 1_000_000})
        # 两档各 4 下：一样多取高的
        self.assertEqual(bear["rule"], {"stake": 100_000, "mixed": True, "cost": 600_000, "reward": 1_000_000})
        self.assertEqual([boss["class_name"] for boss in out["bosses"]], ["狮子", "白熊"])  # 按第一下的先后

    def test_bosses_are_listed_by_their_first_tap_and_settled_in_the_order_decided(self) -> None:
        """白熊先开打（10.125 起 12 下，13.375 判定，我们打掉，10 倍），狮子后开打先完（10.5625 起 2 下，超时，
        11.3125 判定）。给页面的列表按第一下排：白熊、狮子；规则看的是判定的先后：狮子、白熊。
        起始档 5 万，超时升一档：狮子 2 下 10 万；白熊在狮子判定之前的 5 下是 5 万、之后的 7 下是 10 万
        （成本 95 万），奖励 10 × 10 万。规则下 −10 − 95 + 100 = −5 万；实际 −20 − 120 + 100 = −40 万。"""
        scene = Scene()
        scene.add(10.125, 12, end="killed", payout=10, name="白熊", slot=-2)
        scene.add(10.5625, 2, name="狮子", slot=-3)
        session = scene.write(self.store)
        out = self.run_one(session, plan(50_000, TIMEOUT_UP))
        self.assertEqual([boss["class_name"] for boss in out["bosses"]], ["白熊", "狮子"])
        self.assertEqual(self.boss(out, "白熊")["rule"],
                         {"stake": 100_000, "mixed": True, "cost": 950_000, "reward": 1_000_000})
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"]), (-400_000, -50_000))
        with replay.opened(self.path) as connection:
            game = replay._prepare(connection, session, replay._Means(connection))
        self.assertEqual([boss.class_name for boss in game.bosses], ["狮子", "白熊"])
        self.assertEqual([block.kind for block in replay._blocks(game)], [TIMEOUT, KILL])

    def test_a_boss_decided_at_the_very_moment_of_its_last_tap(self) -> None:
        """判定和最后一下落在同一刻：先算这一下，再判定（打掉的那一下的奖励、这一下的成本都在）。"""
        scene = Scene()
        scene.add(10.125, 4, end="killed", payout=10, decided=0.0)
        scene.add(30.125, 4, decided=0.0, name="狮子", slot=-3)
        scene.add(50.125, 4, name="牛魔王", slot=-4)
        out = self.run_one(scene.write(self.store), plan(50_000, TIMEOUT_UP))
        bear, lion, bull = out["bosses"]
        self.assertEqual((bear["t_decided"], lion["t_decided"]), (bear["t_last"], lion["t_last"]))
        self.assertEqual(bear["rule"], {"stake": 50_000, "mixed": False, "cost": 200_000, "reward": 500_000})
        self.assertEqual(lion["rule"], {"stake": 50_000, "mixed": False, "cost": 200_000, "reward": 0})
        self.assertEqual((lion["fired"], bull["rule"]["stake"]), (["r1"], 100_000))
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"]), (-200_000, -300_000))

    def test_a_rule_on_the_running_total_sees_a_reward_that_is_not_in_the_balance_yet(self) -> None:
        """「本场赚到 100 万 → 设成 20 万」。白熊判定时余额里只有 −60 万（奖励 7 秒以后才到），但已经知道的盈亏是
        −60 + 200 = +140 万，规则这时就触发。之后狮子按 20 万（−200 万）、牛魔王按 20 万（−100 万、奖励 60 万）：
        本场 140 − 200 − 100 + 60 = −100 万。"""
        session = three(Scene()).write(self.store)
        rule = ({"kind": "pnl", "side": "gain", "mode": "reach", "value": 100}, {"kind": "set", "stake": 200_000})
        out = self.run_one(session, plan(100_000, rule))
        bear = self.boss(out, "白熊")
        self.assertEqual((bear["fired"], bear["stake_after"]), (["r1"], 200_000))
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 1}])
        self.assertEqual((out["rule"]["gain"], out["rule"]["boss_cost"], out["rule"]["boss_reward"], out["diff"]),
                         (-1_000_000, 3_600_000, 2_600_000, -1_200_000))

    def test_falling_back_from_the_peak(self) -> None:
        """「比最高点回落 100 万 → 降一档」。白熊判定时 +140 万（最高点）；狮子判定时 +40 万，回落正好 100 万，
        触发，降到 5 万；牛魔王按 5 万：−25 万、奖励 15 万，判定时 +30 万，还在回落里，不再触发。本场 +30 万。"""
        session = three(Scene()).write(self.store)
        rule = ({"kind": "drawdown", "value": 100}, {"kind": "step", "by": -1})
        out = self.run_one(session, plan(100_000, rule))
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 1}])
        self.assertEqual([boss["stake_after"] for boss in out["bosses"]], [100_000, 50_000, 50_000])
        self.assertEqual(out["rule"]["gain"], 300_000)

    def test_a_later_rule_overrides_an_earlier_one_at_the_same_boss(self) -> None:
        session = three(Scene()).write(self.store)
        back = ({"kind": "timeout"}, {"kind": "set", "stake": 10_000})
        out = self.run_one(session, plan(50_000, TIMEOUT_UP, back))
        lion = self.boss(out, "狮子")
        self.assertEqual((lion["fired"], lion["stake_after"]), (["r1", "r2"], 10_000))
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 1}, {"rule_id": "r2", "count": 1}])
        self.assertEqual(self.boss(out, "牛魔王")["rule"]["stake"], 10_000)

    def test_stolen_and_uncertain_bosses(self) -> None:
        """被抢的、不确定的都不是超时：超时的规则不触发。记成不确定、但奖励是我们的那只算我们打掉的。"""
        scene = Scene()
        scene.add(10.125, 4, end="stolen", name="狮子", slot=-3)
        scene.add(20.125, 4, end="uncertain", name="龙龟", slot=-4)
        scene.add(30.125, 4, end="ours", payout=10, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, TIMEOUT_UP))
        lion, turtle, bear = out["bosses"]
        self.assertEqual((lion["result"], lion["ours"], lion["payout"]), ("stolen", False, None))
        self.assertEqual((turtle["result"], turtle["ours"], turtle["reason"]), ("uncertain", False, "frame_gap"))
        self.assertEqual((bear["result"], bear["ours"], bear["payout"], bear["net"]), ("uncertain", True, 10.0, 6.0))
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 0}])
        self.assertEqual((out["actual"]["kills"], out["actual"]["timeouts"]), (1, 0))
        self.assertEqual(bear["rule"], {"stake": 50_000, "mixed": False, "cost": 200_000, "reward": 500_000})


class StopCase(ReplayCase):
    """规则提前停：规则说到此为止、赚到了、要亏到线了、余额不够点一下。"""

    def test_a_rule_ends_the_session(self) -> None:
        """「大怪超时 → 这一场到此为止」，10 万档。狮子 32.875 判定时停：那一刻读到的余额是 +50 万（它的最后一下
        32.375 的扣款要到第 33 秒才出现在余额里），账上是 +40 万。牛魔王在规则下没打。"""
        scene = three(Scene())
        session = scene.write(self.store)
        out = self.run_one(session, plan(100_000, ({"kind": "timeout"}, {"kind": "stop"})))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["rule_id"], stopped["boss_id"]), ("rule", "r1", scene.ids[1]))
        self.assertAlmostEqual(stopped["t"], 32.875, delta=0.006)
        self.assertEqual(out["rule"], {"gain": 400_000, "low": -600_000, "high": 1_400_000, "boss_cost": 1_600_000,
                                       "boss_reward": 2_000_000, "taps": 16, "kills": 1, "timeouts": 1, "net": 4.0})
        self.assertEqual(out["diff"], 200_000)
        bear, lion, bull = out["bosses"]
        self.assertEqual((lion["fired"], lion["stake_after"]), (["r1"], None))
        self.assertEqual((bull["rule"], bull["fired"], bull["stake_after"]), (None, [], None))
        self.assertEqual(len(out["lanes"]["rule"]), 2)
        pinned = [point for point in out["curve"] if 32.5 < point[0] < 33.0]
        self.assertEqual([(point[1], point[2]) for point in pinned], [(500_000, 400_000)])
        self.assertTrue(all(point[2] is not None for point in out["curve"] if point[0] < 32.5))
        self.assertTrue(all(point[2] is None for point in out["curve"] if point[0] >= 33.0))

    def test_the_gain_target_counts_a_reward_still_on_its_way(self) -> None:
        """「赚到 140 万就停」。白熊 12.375 判定：余额里 −60 万，奖励 200 万还没到，已经知道的正好是 +140 万：
        停。最终盈亏算上这笔奖励。"""
        scene = three(Scene())
        session = scene.write(self.store)
        out = self.run_one(session, plan(100_000, gain=140))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["rule_id"], stopped["boss_id"]), ("gain", None, scene.ids[0]))
        self.assertEqual(out["rule"], {"gain": 1_400_000, "low": -600_000, "high": 1_400_000, "boss_cost": 600_000,
                                       "boss_reward": 2_000_000, "taps": 6, "kills": 1, "timeouts": 0, "net": 14.0})
        self.assertEqual(out["diff"], 1_200_000)
        self.assertEqual([boss["rule"] is None for boss in out["bosses"]], [False, True, True])
        pinned = [point for point in out["curve"] if 12.0 < point[0] < 13.0]
        self.assertEqual([(point[1], point[2]) for point in pinned], [(-600_000, 1_400_000)])

    def test_the_loss_line_stops_before_the_tap_that_would_cross_it(self) -> None:
        """「亏到 50 万就停」，10 万档。白熊前 4 下以后是 −40 万，再点一下就到 −50 万：第 5 下（11.125）不发，
        停在 −40 万。打掉的那一下没发出去：没有奖励；发出去的 4 下照样算在下数和大怪盈亏（次）里。"""
        session = three(Scene()).write(self.store)
        out = self.run_one(session, plan(100_000, loss=50))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["rule_id"], stopped["boss_id"]), ("loss", None, None))
        self.assertAlmostEqual(stopped["t"], 11.125, delta=0.006)
        self.assertEqual(out["rule"], {"gain": -400_000, "low": -400_000, "high": 0, "boss_cost": 400_000,
                                       "boss_reward": 0, "taps": 4, "kills": 0, "timeouts": 0, "net": -4.0})
        self.assertEqual(self.boss(out, "白熊")["rule"], {"stake": 100_000, "mixed": False, "cost": 400_000, "reward": 0})
        self.assertEqual(out["diff"], -600_000)

    def test_the_loss_line_looks_at_the_stake_the_rules_would_use(self) -> None:
        """只有狮子（10 下，实际 10 万档，超时）。起始档 20 万、「亏到 100 万就停」：前 4 下以后是 −80 万，再点一下
        （20 万）就到 −100 万，第 5 下不发，停在 −80 万。实际一路只有亏：最高点是 0。"""
        scene = Scene()
        scene.add(10.125, 10, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(200_000, loss=100))
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("loss", -800_000, 4))
        self.assertEqual((out["actual"]["low"], out["actual"]["high"]), (-1_000_000, 0))

    def test_stopping_counts_the_charges_the_balance_has_not_shown_yet(self) -> None:
        """画面上的余额晚一下。「亏到 50 万就停」，10 万档：第 5 下（11.125）之前，余额里只看得到前 3 下的扣款
        （−30 万），第 4 下的还在路上：账上是 −40 万，再点一下就到线，停在 −40 万。"""
        scene = Scene(lag=0.3)
        scene.add(10.125, 10, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(100_000, loss=50))
        self.assertEqual(out["notes"]["labels"], {"paid": 10, "free": 0, "unread": 0, "na": 0})
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("loss", -400_000, 4))
        self.assertAlmostEqual(out["stopped"]["t"], 11.125, delta=0.006)
        pinned = [point for point in out["curve"] if 11.0 < point[0] < 12.0]
        self.assertEqual([(point[1], point[2]) for point in pinned], [(-300_000, -400_000)])
        # 停之前曲线上最低的取样点是 −30 万：最低点要把停的那一刻（−40 万）算上
        self.assertEqual((out["rule"]["low"], out["rule"]["high"]), (-400_000, 0))

    def test_the_loss_line_counts_a_reward_still_on_its_way(self) -> None:
        """白熊（8 下，末尾 2 下不扣，我们打掉 20 倍，12.375 判定，奖励 19.375 才到）之后狮子 13.125 起 4 下。
        「亏到 80 万就停」，10 万档：打白熊时最低是 −60 万，再点一下 −70 万，没到线；打狮子时余额里还是亏的
        （−60 万往下），但白熊的 200 万已经知道了：不停。整场和实际一样：−60 + 200 − 40 = +100 万。"""
        scene = Scene()
        scene.add(10.125, 8, free=2, end="killed", payout=20)
        scene.add(13.125, 4, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(100_000, loss=80))
        self.assertIsNone(out["stopped"])
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["diff"]), (1_000_000, 1_000_000, 0))

    def test_the_loss_line_at_the_decision_of_a_boss_the_rules_do_not_control(self) -> None:
        """狮子 12 下都是平时的倍率 1000：不归规则管，发之前不看线。「亏到 1 万就停」：它判定时已经亏过了线，
        停在它这里。"""
        scene = Scene()
        lion = scene.add(10.125, 12, stake=1_000, name="狮子", slot=-3)
        scene.add(30.125, 4, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, loss=1))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["rule_id"], stopped["boss_id"]), ("loss", None, scene.ids[0]))
        self.assertAlmostEqual(stopped["t"], lion.t_decided, delta=0.006)
        self.assertEqual((out["rule"]["taps"], out["rule"]["timeouts"]), (12, 1))
        self.assertIsNone(out["bosses"][1]["rule"])

    def test_a_boss_already_struck_when_the_rules_stop_keeps_its_reward(self) -> None:
        """狮子 10.0625 起 2 下，超时，11.1125 判定；白熊 10.125 起 4 下，我们打掉 20 倍，11.375 才判定。
        「超时 → 到此为止」，10 万档：停在狮子判定的那一刻，白熊打掉的那一下（10.875）已经发出去了：它的奖励
        算在最终盈亏里。−20 − 40 + 200 = +140 万；大怪盈亏（次）20 − 6 = +14。"""
        scene = Scene()
        scene.add(10.0625, 2, decided=0.8, name="狮子", slot=-3)
        scene.add(10.125, 4, end="killed", payout=20, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(100_000, ({"kind": "timeout"}, {"kind": "stop"})))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["boss_id"]), ("rule", scene.ids[0]))
        self.assertEqual(out["rule"], {"gain": 1_400_000, "low": -600_000, "high": 1_400_000, "boss_cost": 600_000,
                                       "boss_reward": 2_000_000, "taps": 6, "kills": 1, "timeouts": 1, "net": 14.0})
        bear = self.boss(out, "白熊")
        self.assertEqual(bear["rule"], {"stake": 100_000, "mixed": False, "cost": 400_000, "reward": 2_000_000})
        self.assertEqual((bear["fired"], bear["stake_after"]), ([], None))
        self.assertEqual(out["diff"], 0)

    def test_the_gain_target_before_a_tap_counts_a_key_on_its_way(self) -> None:
        """狮子 4 下超时（11.375 判定，−40 万）。钥匙 11.5 出现（50 倍 500 万，16.5 才进余额）。白熊 12.125
        开打。「赚到 100 万就停」：狮子判定时还是亏的，不停；白熊第一下之前，钥匙的钱已经知道了（+460 万）：
        这一下不发，停。"""
        scene = Scene()
        scene.add(10.125, 4, name="狮子", slot=-3)
        scene.key(11.5, 100_000, 50)
        scene.add(12.125, 4, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(100_000, gain=100))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["rule_id"], stopped["boss_id"]), ("gain", None, None))
        self.assertAlmostEqual(stopped["t"], 12.125, delta=0.006)
        self.assertEqual((out["rule"]["gain"], out["rule"]["taps"]), (4_600_000, 4))
        self.assertIsNone(self.boss(out, "白熊")["rule"])

    def test_out_of_money(self) -> None:
        """本金 35 万，实际用 1 万档点了 8 下。起始档 10 万：第 1、2、3 下以后剩 25 万、15 万、5 万，
        第 4 下（10.875）钱不够，停在 −30 万。"""
        scene = Scene(start=350_000, boss=10_000)
        scene.add(10.125, 8, stake=10_000, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(100_000))
        stopped = out["stopped"]
        self.assertEqual((stopped["why"], stopped["rule_id"], stopped["boss_id"]), ("broke", None, None))
        self.assertAlmostEqual(stopped["t"], 10.875, delta=0.006)
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["rule"]["taps"], out["rule"]["boss_cost"]),
                         (-80_000, -300_000, 3, 300_000))
        self.assertEqual(out["diff"], -220_000)

    def test_exactly_enough_money_for_one_more_tap(self) -> None:
        """本金 30 万、10 万档：第 3 下之前正好剩 10 万，够点；点完剩 0，第 4 下停。"""
        scene = Scene(start=300_000, boss=10_000)
        scene.add(10.125, 8, stake=10_000, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(100_000))
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("broke", -300_000, 3))

    def test_out_of_money_counts_the_charges_the_balance_has_not_shown_yet(self) -> None:
        """同 test_out_of_money，画面上的余额晚一下：第 4 下之前余额里只看得到前 2 下的扣款，第 3 下的还在路上，
        账上只剩 5 万：照样停在第 4 下。"""
        scene = Scene(start=350_000, boss=10_000, lag=0.3)
        scene.add(10.125, 8, stake=10_000, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(100_000))
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("broke", -300_000, 3))
        self.assertAlmostEqual(out["stopped"]["t"], 10.875, delta=0.006)


class BankrollCase(ReplayCase):
    """余额至少是倍率的多少倍才用这一档。"""

    def test_stepping_down_when_the_balance_is_short(self) -> None:
        """本金 2010 万，起始档 20 万，要求余额至少 100 倍（2000 万）。第 1 下够，按 20 万；之后余额 1990 万不够，
        退到 10 万（要 1000 万，够）。成本 20 + 3 × 10 = 50 万，实际 4 下 10 万档是 40 万。"""
        scene = Scene(start=20_100_000)
        scene.add(10.125, 4, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(200_000, bankroll=100))
        self.assertEqual(out["bosses"][0]["rule"], {"stake": 100_000, "mixed": True, "cost": 500_000, "reward": 0})
        self.assertEqual([(lane[2], lane[3]) for lane in out["lanes"]["rule"]], [(200_000, 1), (100_000, 3)])
        self.assertEqual((out["rule"]["gain"], out["diff"]), (-500_000, -100_000))
        self.assertIsNone(out["stopped"])

    def test_nothing_affordable_falls_back_to_the_usual_stake(self) -> None:
        """本金 50 万：20 万、10 万、5 万、1 万档（最低档）都不够 100 倍，用平时的倍率 1000。4 下一共 4000。"""
        scene = Scene(start=500_000)
        scene.add(10.125, 4, name="狮子", slot=-3)
        out = self.run_one(scene.write(self.store), plan(200_000, bankroll=100))
        self.assertEqual(out["bosses"][0]["rule"], {"stake": 1_000, "mixed": False, "cost": 4_000, "reward": 0})
        self.assertEqual((out["rule"]["gain"], out["diff"]), (-4_000, 396_000))


def lanes(out: dict[str, Any]) -> list[tuple[int, int]]:
    """规则下的档位段：(档, 下数)。"""
    return [(lane[2], lane[3]) for lane in out["lanes"]["rule"]]


class ChaseCase(ReplayCase):
    """追分：离「赚了就停」还差多少，就往规则给的档上面加几档。

    下面几个用例都是一只狮子从 10.125 起每 0.25 秒一下、实际按 10 万档点、超时；方案起始档 5 万、「赚到 20 万就停」、
    追分 5 倍：差 50 万以上用 10 万、差 100 万以上用 20 万。余额画面不晚：每一下之前的扣款都已经在余额里。"""

    CHASE = {"gain": 20, "chase": 5}

    def lion(self, taps: int, scene: Scene | None = None, stake: int = 100_000) -> Scene:
        scene = scene or Scene()
        scene.add(10.125, taps, stake=stake, name="狮子", slot=-3)
        return scene

    def test_the_further_behind_the_higher_the_stake(self) -> None:
        """第 1–6 下差 20–45 万，用 5 万；6 下以后亏 30 万、差 50 万：第 7–11 下用 10 万；再亏 50 万、差 100 万：
        第 12 下用 20 万。一共 30 + 50 + 20 = 100 万。没有规则，「只用起始档」也带着追分，和规则下一样。"""
        out = self.run_one(self.lion(12).write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (200_000, 1)])
        self.assertEqual((out["rule"]["gain"], out["rule"]["boss_cost"], out["rule"]["taps"]), (-1_000_000, 1_000_000, 12))
        self.assertEqual(out["base"]["gain"], -1_000_000)
        self.assertEqual((out["actual"]["gain"], out["diff"]), (-1_200_000, 200_000))
        self.assertEqual(self.boss(out, "狮子")["rule"], {"stake": 50_000, "mixed": True, "cost": 1_000_000, "reward": 0})
        self.assertIsNone(out["stopped"])

    def test_no_target_or_no_chase_keeps_the_base(self) -> None:
        """没设「赚了就停」的不追；追分是 0 的也不追：12 下都是 5 万。"""
        session = self.lion(12).write(self.store)
        for the_plan in (plan(50_000, chase=5), plan(50_000, gain=20), plan(50_000, loss=500, chase=5)):
            with self.subTest(plan=the_plan):
                self.assertEqual(lanes(self.run_one(session, the_plan)), [(50_000, 12)])

    def test_not_above_the_cap_and_not_below_the_stake_of_the_rules(self) -> None:
        """最高档 10 万：第 7 下起都是 10 万。起始档 20 万：追分只往上加，一直是 20 万。"""
        session = self.lion(12).write(self.store)
        self.assertEqual(lanes(self.run_one(session, plan(50_000, cap=100_000, **self.CHASE))),
                         [(50_000, 6), (100_000, 6)])
        self.assertEqual(lanes(self.run_one(session, plan(200_000, **self.CHASE))), [(200_000, 12)])

    def test_on_top_of_the_stake_the_rules_give(self) -> None:
        """规则给的档是底，追分只在它上面加。两只狮子各 4 下：第一只按 5 万（差 20–35 万），超时，规则升到 10 万；
        第二只开打时亏 20 万、差 40–70 万，到不了 20 万的门槛，按规则的 10 万点 4 下。没有这条规则时，第二只前两下
        差 40、45 万，还是 5 万，差到 50 万才用 10 万。"""
        scene = Scene()
        scene.add(10.125, 4, name="狮子", slot=-3)
        scene.add(30.125, 4, name="狮子", slot=-3)
        session = scene.write(self.store)
        self.assertEqual(lanes(self.run_one(session, plan(50_000, TIMEOUT_UP, **self.CHASE))),
                         [(50_000, 4), (100_000, 4)])
        self.assertEqual(lanes(self.run_one(session, plan(50_000, **self.CHASE))),
                         [(50_000, 4), (50_000, 2), (100_000, 2)])

    def test_the_stake_in_use_is_kept_a_little_longer_on_the_same_boss(self) -> None:
        """第 12 下（12.875，20 万）之后来了一把钥匙：12.9 出现，13.0 进账 30 万（1000 档 300 倍，不随档位缩放）。
        第 13 下之前亏 70 万、差 90 万，不到 20 万的门槛 100 万，但还在它的八成以上：接着打同一只，留在 20 万。
        之后又一路亏，20 下打完是 5 万 × 6、10 万 × 5、20 万 × 9。"""
        scene = self.lion(20)
        scene.key(12.9, 1_000, 300, credit=0.1)
        out = self.run_one(scene.write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (200_000, 9)])

    def test_a_new_boss_starts_from_the_usual_stake(self) -> None:
        """狮子点 12 下，钥匙在它打完以后（13.9 出现，14.0 进账 30 万）。下一只白熊 30.125 起，出来时狮子早判定了：
        游戏里已经调回平时的倍率，不多留 20 万。白熊开打时亏 70 万、差 90 万：第 1 下用 10 万；之后差 100 万，用 20 万。"""
        scene = self.lion(12)
        scene.key(13.9, 1_000, 300, credit=0.1)
        scene.add(30.125, 6, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (200_000, 1), (100_000, 1), (200_000, 5)])

    def test_overlapping_bosses_keep_the_stake_in_use(self) -> None:
        """同上，白熊在狮子还没判定时就出来了（13.25 起，1.5 秒前出现）：游戏里的倍率一直没调回去，留在 20 万。"""
        scene = self.lion(12)
        scene.key(13.0, 1_000, 300, credit=0.1)
        scene.add(13.25, 6, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (200_000, 7)])

    def test_a_reward_on_its_way_does_not_count_yet(self) -> None:
        """追分看的是画面上的余额，和实时一样：奖励还没进余额就不算。狮子点 12 下以后亏 100 万；白熊 20.125 一下
        （差 120 万，按 20 万）打掉，3 倍，奖励 60 万要到 27.625 才进余额。另一只狮子 22.25 起点 4 下：余额上亏 120 万、
        差 140 万，按 20 万；要是把还在路上的 60 万算进去，差 80 万，只该用 10 万。"""
        scene = self.lion(12)
        scene.add(20.125, 1, end="killed", payout=3, name="白熊", slot=-2)
        scene.add(22.25, 4, name="狮子", slot=-4)
        out = self.run_one(scene.write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (200_000, 1), (200_000, 5)])
        self.assertEqual(self.boss(out, "白熊")["rule"], {"stake": 200_000, "mixed": False, "cost": 200_000,
                                                         "reward": 600_000})

    def test_a_tap_at_the_usual_stake_in_between_starts_over(self) -> None:
        """同一只上，中间有一下是按平时的倍率点的（桌上来了人）：游戏里的倍率调下来过，不多留。狮子第 13 下按 1000
        点（照实际），钥匙进账后第 14 下差约 90 万：用 10 万；之后差 100 万以上，用 20 万。"""
        scene = Scene()
        scene.add(10.125, 20, stake=(100_000,) * 12 + (1_000,) + (100_000,) * 7, name="狮子", slot=-3)
        scene.key(13.0, 1_000, 300, credit=0.1)
        out = self.run_one(scene.write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (200_000, 1), (1_000, 1), (100_000, 1), (200_000, 6)])

    def test_stepping_down_before_the_loss_line(self) -> None:
        """「亏到 95 万就停」：第 12 下追分要 20 万，点了就亏到 100 万，退到 10 万（亏到 90 万）。第 13 下要 20 万，
        退到 10 万也要亏到 100 万，退到规则给的 5 万正好亏到 95 万：停在第 13 下之前，亏 90 万。"""
        out = self.run_one(self.lion(20).write(self.store), plan(50_000, loss=95, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 6)])
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("loss", -900_000, 12))
        self.assertAlmostEqual(out["stopped"]["t"], 13.125, delta=0.006)

    def test_stepping_down_when_the_money_runs_short(self) -> None:
        """不管余额（余额倍数 0）、本金 85 万，实际按 1 万档点：第 12 下追分要 20 万，手里只剩 5 万（亏了 80 万），
        退到 5 万正好够；第 13 下手里是 0，退到规则给的 5 万也点不起：停。"""
        scene = self.lion(20, Scene(start=850_000, boss=10_000), stake=10_000)
        out = self.run_one(scene.write(self.store), plan(50_000, **self.CHASE))
        self.assertEqual(lanes(out), [(50_000, 6), (100_000, 5), (50_000, 1)])
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("broke", -850_000, 12))

    def test_the_block_account_chases_too(self) -> None:
        """按只算的账：每只开打时定一档。三只各 10 下超时：差 20 万用 5 万（−50 万）；差 70 万用 10 万（−150 万）；
        差 170 万用 20 万（−350 万）。「亏到 200 万就停」时第三只照样开打（开打前离线还够点一下 20 万）。"""
        blocks = [replay.Block(TIMEOUT, 10, 10, None, 0.0)] * 3
        self.assertEqual(replay.block_run(blocks, plan(50_000, **self.CHASE), low=1_000, start=None), -3_500_000)
        self.assertEqual(replay.block_run(blocks, plan(50_000, loss=200, **self.CHASE), low=1_000, start=None),
                         -3_500_000)
        # 离线只够点一下 10 万：第三只退到 10 万
        self.assertEqual(replay.block_run(blocks, plan(50_000, loss=165, **self.CHASE), low=1_000, start=None),
                         -2_500_000)
        # 本金 160 万：第三只开打时只剩 10 万，20 万点不起，退到 10 万
        self.assertEqual(replay.block_run(blocks, plan(50_000, **self.CHASE), low=1_000, start=1_600_000), -2_500_000)
        # 最高档 10 万：第三只追到 20 万也只用 10 万
        self.assertEqual(replay.block_run(blocks, plan(50_000, cap=100_000, **self.CHASE), low=1_000, start=None),
                         -2_500_000)
        # 没设「赚了就停」：不追
        self.assertEqual(replay.block_run(blocks, plan(50_000, chase=5), low=1_000, start=None), -1_500_000)


class GainShareCase(ReplayCase):
    """「赚到本金的百分之几就停」：和「赚到多少万就停」哪个先到按哪个；追分的目标也是近的那一条。"""

    def test_the_nearer_line_stops(self) -> None:
        """本金 1000 万，three() 按 10 万档：白熊 12.375 判定时账上 +140 万（奖励还没进余额）。赚 10%（100 万）就停：
        停在这里。再加一条「赚到 500 万就停」：还是 100 万先到。只设 20%（200 万）：一直没到，不停。"""
        session = three(Scene(start=10_000_000)).write(self.store)
        for the_plan in (plan(100_000, pct=10), plan(100_000, gain=500, pct=10), plan(100_000, gain=100, pct=20)):
            with self.subTest(plan=the_plan):
                out = self.run_one(session, the_plan)
                self.assertEqual((out["stopped"]["why"], out["stopped"]["boss_id"], out["rule"]["gain"]),
                                 ("gain", out["bosses"][0]["id"], 1_400_000))
        out = self.run_one(session, plan(100_000, pct=20))
        self.assertIsNone(out["stopped"])
        self.assertEqual(out["rule"]["gain"], 200_000)

    def test_the_chase_aims_at_the_nearer_line(self) -> None:
        """本金 1000 万的狮子（12 下）：赚 2%（20 万）就停、追分 5 倍，和「赚到 20 万就停」一样。赚到 500 万就停
        再加上 2%：近的是 2%，也一样。"""
        scene = Scene(start=10_000_000)
        scene.add(10.125, 12, name="狮子", slot=-3)
        session = scene.write(self.store)
        for the_plan in (plan(50_000, pct=2, chase=5), plan(50_000, gain=500, pct=2, chase=5)):
            with self.subTest(plan=the_plan):
                self.assertEqual(lanes(self.run_one(session, the_plan)), [(50_000, 6), (100_000, 5), (200_000, 1)])


class VaultCase(ReplayCase):
    """钥匙（宝库）：受控的点击带来的、常见倍数的，随规则的档缩放。"""

    def lion_and_key(self, at: float, stake: int, payout: float) -> Scene:
        """狮子 4 下 10 万档（10.125–10.875）超时，11.375 判定；一把钥匙。"""
        scene = Scene()
        scene.add(10.125, 4, name="狮子", slot=-3)
        scene.key(at, stake, payout)
        return scene

    def test_a_key_brought_by_a_controlled_tap_scales_with_the_stake(self) -> None:
        """钥匙 10.9375 出现，它之前的最后一下是狮子的第 4 下（10 万档，和钥匙的倍率一样），50 倍 500 万。
        起始档 5 万：成本 20 万，钥匙 50 × 5 万 = 250 万，本场 +230 万；实际 −40 + 500 = +460 万。"""
        out = self.run_one(self.lion_and_key(10.9375, 100_000, 50).write(self.store), plan(50_000))
        (key,) = out["bonuses"]
        self.assertEqual((key["stake"], key["payout"], key["reward"], key["scaled"], key["rule_reward"]),
                         (100_000, 50.0, 5_000_000, True, 2_500_000))
        self.assertAlmostEqual(key["t"], 10.9375, delta=0.006)
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["diff"]), (4_600_000, 2_300_000, -2_300_000))
        self.assertEqual((out["notes"]["vaults"], out["notes"]["vaults_scaled"], out["notes"]["ledger_gap"]), (1, 1, 0))

    def test_the_curve_shows_the_key_when_its_money_arrives(self) -> None:
        """钥匙的钱 5 秒以后才进余额（第 16 秒的样本）：规则那条线也在那一刻才涨，中间不会先掉下去一截。"""
        out = self.run_one(self.lion_and_key(10.9375, 100_000, 50).write(self.store), plan(50_000))
        self.assertEqual({point[0]: (point[1], point[2]) for point in out["curve"] if point[0] in (11.0, 15.0, 16.0)},
                         {11.0: (-400_000, -200_000), 15.0: (-400_000, -200_000), 16.0: (4_600_000, 2_300_000)})

    def test_a_big_key_does_not_scale(self) -> None:
        """300 倍的是奖池的一成，不随倍率成比例：照实际。差额只有成本的 20 万。"""
        out = self.run_one(self.lion_and_key(10.9375, 100_000, 300).write(self.store), plan(50_000))
        (key,) = out["bonuses"]
        self.assertEqual((key["scaled"], key["reward"], key["rule_reward"]), (False, 30_000_000, 30_000_000))
        self.assertEqual(out["diff"], 200_000)
        self.assertEqual(out["notes"]["vaults_scaled"], 0)

    def test_a_small_key_does_not_scale(self) -> None:
        """10 倍的不是常见的那两种（50、100 倍）：照实际。"""
        out = self.run_one(self.lion_and_key(10.9375, 100_000, 10).write(self.store), plan(50_000))
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (False, 1_000_000))
        self.assertEqual(out["diff"], 200_000)

    def test_a_key_that_has_arrived_is_no_longer_on_its_way(self) -> None:
        """钥匙（起始档 5 万下 250 万）第 16 秒进了余额，之后白熊 30.125 起 4 下、打掉 10 倍。「赚到 400 万就停」：
        白熊判定时是 −20 + 250 − 20 + 50 = +260 万，没到；钥匙的钱不能在进账以后还当成在路上的再算一次。"""
        scene = self.lion_and_key(10.9375, 100_000, 50)
        scene.add(30.125, 4, end="killed", payout=10, name="白熊", slot=-2)
        out = self.run_one(scene.write(self.store), plan(50_000, gain=400))
        self.assertIsNone(out["stopped"])
        self.assertEqual(out["rule"]["gain"], 2_600_000)

    def test_a_key_whose_reward_was_not_read_does_not_count(self) -> None:
        scene = self.lion_and_key(10.9375, 100_000, 50)
        session = scene.write(self.store)
        connection = sqlite3.connect(self.path)
        with connection:
            connection.execute("UPDATE bonus_events SET reward = NULL")
        connection.close()
        out = self.run_one(session, plan(50_000))
        self.assertEqual((out["bonuses"], out["notes"]["vaults"]), ([], 0))

    def test_a_key_at_another_stake_does_not_scale(self) -> None:
        out = self.run_one(self.lion_and_key(10.9375, 50_000, 50).write(self.store), plan(50_000))
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (False, 2_500_000))
        self.assertEqual(out["diff"], 200_000)

    def test_a_key_brought_by_a_small_mole_does_not_scale(self) -> None:
        """钥匙之前的最后一下是小怪上的（10.90625）：不是受控的点击，照实际。"""
        scene = self.lion_and_key(10.9375, 100_000, 50)
        scene.add(10.90625, 1, stake=1_000, name="老鼠", slot=3)
        out = self.run_one(scene.write(self.store), plan(50_000))
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (False, 5_000_000))
        self.assertEqual(out["diff"], 200_000)

    def test_a_key_brought_by_a_tap_at_the_usual_stake_does_not_scale(self) -> None:
        """狮子按平时的倍率 1000 点的 4 下带来一把 1000 的钥匙：那一下不归规则管，钥匙照实际。"""
        scene = Scene()
        scene.add(10.125, 4, stake=1_000, name="狮子", slot=-3)
        scene.key(10.9375, 1_000, 50)
        out = self.run_one(scene.write(self.store), plan(50_000))
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (False, 50_000))
        self.assertEqual((out["notes"]["vaults_scaled"], out["diff"]), (0, 0))

    def test_a_key_that_appears_at_the_very_moment_of_its_tap(self) -> None:
        """钥匙出现的时刻和带来它的那一下（10.875）一样：先算这一下，再算钥匙。"""
        out = self.run_one(self.lion_and_key(10.875, 100_000, 50).write(self.store), plan(50_000))
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (True, 2_500_000))
        self.assertEqual(out["rule"]["gain"], 2_300_000)

    def test_a_key_already_shown_when_the_rules_stop_is_counted_once(self) -> None:
        """钥匙 10.9375 出现，狮子 11.375 判定时规则停（「超时 → 到此为止」，起始档 5 万）：钥匙的钱还没进余额，
        只算一次。随规则缩放的：−20 + 250 = +230 万；不缩放的 300 倍：−20 + 3000 = +2980 万。"""
        stop = plan(50_000, ({"kind": "timeout"}, {"kind": "stop"}))
        for payout, rule_reward, gain in ((50, 2_500_000, 2_300_000), (300, 30_000_000, 29_800_000)):
            with self.subTest(payout=payout):
                out = self.run_one(self.lion_and_key(10.9375, 100_000, payout).write(self.store), stop)
                self.assertEqual(out["stopped"]["why"], "rule")
                self.assertEqual((out["bonuses"][0]["rule_reward"], out["rule"]["gain"]), (rule_reward, gain))

    def test_an_unscaled_key_on_its_way_when_the_rules_stop_still_counts(self) -> None:
        """300 倍的钥匙 11.5 才出现（狮子 11.375 判定时已经停了），带来它的那一下在停之前：照实际算进去。"""
        scene = self.lion_and_key(11.5, 100_000, 300)
        out = self.run_one(scene.write(self.store), plan(50_000, ({"kind": "timeout"}, {"kind": "stop"})))
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (False, 30_000_000))
        self.assertEqual(out["rule"]["gain"], 29_800_000)

    def test_an_unscaled_key_whose_tap_the_rules_never_sent(self) -> None:
        """「亏到 20 万就停」，起始档 5 万：前 3 下以后 −15 万，再点一下就到线，第 4 下（10.875）不发。带来那把
        300 倍钥匙的正是第 4 下：规则下没有这把钥匙。"""
        scene = self.lion_and_key(10.9375, 100_000, 300)
        out = self.run_one(scene.write(self.store), plan(50_000, loss=20))
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("loss", -150_000, 3))
        self.assertAlmostEqual(out["stopped"]["t"], 10.875, delta=0.006)
        self.assertIsNone(out["bonuses"][0]["rule_reward"])

    def test_a_key_on_its_way_when_the_rules_stop_still_counts(self) -> None:
        """「超时 → 到此为止」，起始档 5 万。钥匙 11.5 才出现（狮子 11.375 判定时已经停了），但带来它的那一下
        （10.875）已经按 5 万发出去了：最终盈亏算上它的 250 万。−20 + 250 = +230 万。"""
        scene = self.lion_and_key(11.5, 100_000, 50)
        out = self.run_one(scene.write(self.store), plan(50_000, ({"kind": "timeout"}, {"kind": "stop"})))
        self.assertEqual(out["stopped"]["why"], "rule")
        self.assertEqual((out["bonuses"][0]["scaled"], out["bonuses"][0]["rule_reward"]), (True, 2_500_000))
        self.assertEqual(out["rule"]["gain"], 2_300_000)

    def test_a_key_after_the_rules_stopped_is_not_theirs(self) -> None:
        """「亏到 10 万就停」，起始档 5 万：前 1 下以后 −5 万，再点就到 −10 万，第 2 下起不发。带来钥匙的第 4 下
        在规则下没发：规则下没有这把钥匙。"""
        scene = self.lion_and_key(10.9375, 100_000, 50)
        out = self.run_one(scene.write(self.store), plan(50_000, loss=10))
        self.assertEqual((out["stopped"]["why"], out["rule"]["gain"], out["rule"]["taps"]), ("loss", -50_000, 1))
        self.assertIsNone(out["bonuses"][0]["rule_reward"])


class PayoutCase(ReplayCase):
    """倍数 = 奖励 ÷ 打掉那一下的倍率；库里记的倍数只是参考。"""

    def test_a_reward_that_was_not_read_is_filled_with_the_average_of_its_kind(self) -> None:
        """三只白熊都是我们打掉的：30 倍、10 倍读到了奖励，第三只（实际 25 倍）没读到：按同类平均 20 倍补，
        账上的奖励 200 万；余额里真进了 250 万，差的 50 万在 ledger_gap 里。"""
        scene = Scene()
        scene.add(10.125, 4, end="killed", payout=30)
        scene.add(25.125, 4, end="killed", payout=10)
        scene.add(40.125, 4, end="killed", payout=25, read=False)
        out = self.run_one(scene.write(self.store), None)
        third = out["bosses"][2]
        self.assertEqual((third["payout"], third["payout_note"], third["actual"]["reward"], third["net"]),
                         (20.0, "estimated", 2_000_000, 16.0))
        self.assertEqual([boss["payout_note"] for boss in out["bosses"][:2]], [None, None])
        self.assertEqual((out["notes"]["estimated"], out["notes"]["ledger_gap"]), (1, 500_000))

    def test_the_payout_is_refigured_from_the_stake_of_the_killing_tap(self) -> None:
        """白熊前 6 下 10 万档，打中以后换成 5 万档又点了 2 下（没扣钱）。奖励 200 万。库里记的倍数除的是最后一下
        的倍率：40 倍；打掉的那一下是 10 万档：20 倍。"""
        scene = Scene()
        scene.add(10.125, 8, stake=(100_000,) * 6 + (50_000,) * 2, free=2, end="killed", payout=20,
                  recorded=(50_000, 40.0))
        out = self.run_one(scene.write(self.store), plan(200_000))
        (bear,) = out["bosses"]
        self.assertEqual((bear["payout"], bear["payout_note"], bear["net"]), (20.0, "refigured", 14.0))
        self.assertEqual(bear["actual"], {"stake": 100_000, "mixed": True, "cost": 600_000, "reward": 2_000_000})
        self.assertEqual(bear["rule"], {"stake": 200_000, "mixed": False, "cost": 1_200_000, "reward": 4_000_000})
        self.assertEqual(out["notes"]["refigured"], 1)

    def test_a_payout_that_is_not_whole_is_marked(self) -> None:
        scene = Scene()
        scene.add(10.125, 4, end="killed", payout=20.5)
        (bear,) = self.run_one(scene.write(self.store), None)["bosses"]
        self.assertEqual((bear["payout"], bear["payout_note"], bear["actual"]["reward"]), (20.5, "odd", 2_050_000))

    def test_class_means(self) -> None:
        scene = Scene()
        scene.add(10.125, 4, end="killed", payout=30)
        scene.add(25.125, 4, end="killed", payout=10)
        scene.add(40.125, 4, end="stolen", name="狮子", slot=-3)
        scene.write(self.store)
        with replay.opened(self.path) as connection:
            means = replay.class_means(connection)
        self.assertEqual(set(means), set(replay.BOSSES))
        self.assertEqual((means["白熊"], means["狮子"]), (20.0, replay.DEFAULT_PAYOUT))

    def test_a_reward_never_found_in_the_balance(self) -> None:
        """奖励在判定后 60 秒才到：过了 40 秒就不等了（uncredited），按判定后 40 秒算进规则的账。合计不受影响。"""
        scene = Scene()
        scene.add(10.125, 4, end="killed", payout=20, credit=60.0)
        out = self.run_one(scene.write(self.store, end=90.0, last=90), plan(200_000))
        self.assertEqual(out["notes"]["uncredited"], 1)
        self.assertEqual((out["actual"]["gain"], out["rule"]["gain"], out["diff"]), (1_600_000, 3_200_000, 1_600_000))


class LabelsCase(unittest.TestCase):
    """每一下扣没扣钱：和实时的 Charges 是同一套规则。"""

    def feed(self, seed: int) -> tuple[replay._Labels, Charges, int]:
        """随机的一串点击和余额，同时喂给两边。余额照一本真账走：扣款晚一点才出现、有的不扣、奖励会盖住扣款、
        余额在 1 亿上下（过 1 亿只看得出整万）。"""
        rng = random.Random(seed)
        labels, charges = replay._Labels(), Charges()
        balance = rng.choice((99_700_000, 100_300_000, 5_000_000, 250_000_000))
        owed: list[tuple[float, int]] = []  # 还没出现在余额里的扣款：(什么时候出现, 多少)
        t = 0.0
        sent = 0
        for tap_id in range(rng.randrange(20, 120)):
            t += rng.choice((0.05, 0.12, 0.2, 0.3, 0.45, 0.7, 1.5))
            due = [amount for when, amount in owed if when <= t]
            owed = [(when, amount) for when, amount in owed if when > t]
            balance -= sum(due)
            if rng.random() < 0.08:
                balance += rng.choice((30_000, 150_000, 2_000_000))  # 奖励到账
            if rng.random() < 0.85:
                labels.balance(t, balance)
                charges.balance(t, balance)
            stake = rng.choice((1_000, 5_500, 10_000, 50_000, 100_000, 200_000, None, 0))
            boss = rng.random() < 0.8
            readable = rng.random() < 0.9
            labels.tap(t, stake, tap_id, boss=boss, readable=readable)
            charges.tap(t, stake, boss=boss, readable=readable)
            sent += boss
            if stake and rng.random() < 0.85:
                owed.append((t + rng.choice((0.1, 0.25, 0.4, 0.9, 1.8)), stake))
        for _ in range(4):
            t += 0.5
            balance -= sum(amount for when, amount in owed if when <= t)
            owed = [(when, amount) for when, amount in owed if when > t]
            labels.balance(t, balance)
            charges.balance(t, balance)
        labels.flush()
        charges.flush()
        return labels, charges, sent

    def test_the_same_counts_as_the_live_counter(self) -> None:
        seen = {replay.PAID: 0, replay.FREE: 0, replay.UNREAD: 0, replay.NA: 0}
        for seed in range(300):
            with self.subTest(seed=seed):
                labels, charges, sent = self.feed(seed)
                found = list(labels.label.values())
                self.assertEqual(len(found), sent)
                self.assertEqual(charges.sent, sent)
                self.assertEqual(found.count(replay.PAID), charges.paid)
                self.assertEqual(found.count(replay.FREE), charges.free)
                # Charges 把分不清的档也记在 unread 里
                self.assertEqual(found.count(replay.UNREAD) + found.count(replay.NA), charges.unread)
                for name in seen:
                    seen[name] += found.count(name)
        self.assertTrue(all(count > 100 for count in seen.values()), seen)  # 四种结论都练到了

    def test_a_matched_tap_remembers_the_reading_that_showed_its_charge(self) -> None:
        labels = replay._Labels()
        labels.balance(1.0, 1_000_000)
        labels.tap(1.2, 100_000, 7, boss=True, readable=True)
        labels.tap(1.4, 100_000, 8, boss=True, readable=True)
        labels.balance(1.5, 900_000)
        labels.balance(3.0, 900_000)
        labels.flush()
        self.assertEqual(labels.label, {7: replay.PAID, 8: replay.FREE})
        self.assertEqual(labels.seen, {7: 1.5})

    def test_a_charge_that_comes_late_turns_a_free_tap_back_into_a_paid_one(self) -> None:
        labels = replay._Labels()
        labels.balance(1.0, 1_000_000)
        labels.tap(1.2, 100_000, 7, boss=True, readable=True)
        labels.balance(2.0, 1_000_000)  # 0.6 秒过了还没少：没扣
        self.assertEqual(labels.label, {7: replay.FREE})
        labels.balance(2.5, 900_000)  # 扣款来晚了
        self.assertEqual((labels.label, labels.seen), ({7: replay.PAID}, {7: 2.5}))

    def test_a_tap_at_a_stake_that_cannot_be_told_apart(self) -> None:
        labels = replay._Labels()
        labels.tap(1.0, 1_000, 1, boss=True, readable=False)
        labels.tap(1.1, None, 2, boss=True, readable=True)
        labels.tap(1.2, 1_000, 3, boss=False, readable=False)
        labels.flush()
        self.assertEqual(labels.label, {1: replay.NA, 2: replay.NA})


class ShuffleCase(ReplayCase):
    """按只算的账，和打乱顺序对照。"""

    def test_the_block_account_of_three_bosses(self) -> None:
        """三只（同 three()）：起始档 5 万，超时升一档。白熊 (20 − 6) × 5 万 = +70 万；狮子 −10 × 5 万 = −50 万，
        超时升到 10 万；牛魔王 (3 − 5) × 10 万 = −20 万：合计 0。只用起始档：(14 − 10 − 2) × 5 万 = +10 万。"""
        blocks = [replay.Block(KILL, 6, 6, 20.0, 20.0), replay.Block(TIMEOUT, 10, 10, None, 0.0),
                  replay.Block(KILL, 5, 5, 3.0, 3.0)]
        self.assertEqual(replay.block_run(blocks, plan(50_000, TIMEOUT_UP), low=1_000, start=None), 0)
        self.assertEqual(replay.block_run(blocks, plan(50_000), low=1_000, start=None), 100_000)
        # 换个先后：狮子先超时，后两只都按 10 万：−50 + 140 − 20 = +70 万
        self.assertEqual(replay.block_run([blocks[1], blocks[0], blocks[2]], plan(50_000, TIMEOUT_UP), low=1_000,
                                          start=None), 700_000)

    def test_the_block_account_stops_like_the_replay(self) -> None:
        blocks = [replay.Block(TIMEOUT, 10, 10, None, 0.0)] * 5
        # 每只 −50 万：亏到 100 万就停，打完第 2 只就不打了
        self.assertEqual(replay.block_run(blocks, plan(50_000, loss=100), low=1_000, start=None), -1_000_000)
        # 本金 120 万、要 20 倍（100 万）：打完第 1 只剩 70 万，5 万档不够了，退到 1 万档（要 20 万）
        self.assertEqual(replay.block_run(blocks[:2], plan(50_000, bankroll=20), low=1_000, start=1_200_000), -600_000)
        # 本金 4 万：5 万档点不起一下，一只都不打
        self.assertEqual(replay.block_run(blocks, plan(50_000), low=1_000, start=40_000), 0)
        self.assertEqual(replay.block_run(blocks, plan(50_000, ({"kind": "timeout"}, {"kind": "stop"})), low=1_000,
                                          start=None), -500_000)
        self.assertEqual(replay.block_run([replay.Block(KILL, 1, 1, 30.0, 30.0)] * 3, plan(50_000, gain=100),
                                          low=1_000, start=None), 1_450_000)

    def test_blocks_of_a_session(self) -> None:
        """不受控的大怪：给规则看的下数还在，花的钱、拿回的钱都不随规则变（n、pay 是 0）。钥匙算在带来它的那只上。"""
        scene = three(Scene())
        scene.add(60.125, 4, stake=1_000, end="stolen", name="龙龟", slot=-4)
        scene.add(64.125, 4, stake=1_000, end="killed", payout=30, name="腾蛇", slot=-3)  # 按平时的倍率打掉的
        scene.key(32.4375, 100_000, 50)  # 狮子的最后一下（32.375）带来的
        session = scene.write(self.store, end=80.0, last=80)
        with replay.opened(self.path) as connection:
            game = replay._prepare(connection, session, replay._Means(connection))
        self.assertEqual(replay._blocks(game), [
            replay.Block(KILL, 6, 6, 20.0, 20.0), replay.Block(TIMEOUT, 10, 10, None, 50.0),
            replay.Block(KILL, 5, 5, 3.0, 3.0), replay.Block(STOLEN, 4, 0, None, 0.0),
            replay.Block(KILL, 4, 0, 30.0, 0.0)])
        self.assertEqual(replay.Block(UNCERTAIN, 0, 0, None, 0.0).kind, "uncertain")

    def test_shuffling_one_session(self) -> None:
        """三只大怪有 6 种先后，规则比只用起始档（+10 万）多赚的只有这几个数：
        白熊、狮子、牛魔王（真实顺序）0 − 10 = −10 万；白熊、牛魔王、狮子 和 牛魔王、白熊、狮子：10 − 10 = 0；
        狮子在最前面的两种：−50 + 140 − 20 − 10 = +60 万；牛魔王、狮子、白熊：−10 − 50 + 140 − 10 = +70 万。"""
        session = three(Scene()).write(self.store)
        the_plan = plan(50_000, TIMEOUT_UP)
        blocks = [replay.Block(KILL, 6, 6, 20.0, 20.0), replay.Block(TIMEOUT, 10, 10, None, 0.0),
                  replay.Block(KILL, 5, 5, 3.0, 3.0)]
        possible = sorted({replay.block_run(order, the_plan, low=1_000, start=50_000_000) - 100_000
                           for order in itertools.permutations(blocks)})
        self.assertEqual(possible, [-100_000, 0, 600_000, 700_000])
        with replay.opened(self.path) as connection:
            out = replay.shuffle(connection, the_plan, session_id=session, times=200, seed=1)
            again = replay.shuffle(connection, the_plan, session_id=session, times=200, seed=1)
            other = replay.shuffle(connection, the_plan, session_id=session, times=200, seed=2)
            missing = replay.shuffle(connection, the_plan, session_id=session + 5, times=200, seed=1)
        self.assertEqual(out, again)
        self.assertNotEqual({**out, "seed": 2}, other)
        self.assertIsNone(missing)
        self.assertEqual((out["session_id"], out["times"], out["seed"], out["sessions"], out["bosses"], out["real"]),
                         (session, 200, 1, 1, 3, -100_000))
        self.assertEqual((out["low"], out["high"]), (-100_000, 700_000))
        self.assertIn(out["p50"], possible)
        self.assertTrue(-100_000 < out["mean"] < 700_000 and out["sd"] > 0)
        self.assertEqual(sum(one["count"] for one in out["bins"]), 200)
        self.assertEqual((out["bins"][0]["from"], out["bins"][-1]["to"]), (-100_000, 700_000))
        self.assertTrue(len(out["bins"]) <= replay.SHUFFLE_BINS)
        # 四种结果各落在自己的一格里：平均、标准差、百分位都能从分布里算出来
        counts = {value: sum(one["count"] for one in out["bins"] if one["from"] <= value < one["to"]
                             or value == one["to"] == 700_000) for value in possible}
        self.assertEqual(sum(counts.values()), 200)
        self.assertTrue(all(counts.values()), counts)
        mean = sum(value * count for value, count in counts.items()) / 200
        self.assertEqual(out["mean"], round(mean))
        self.assertEqual(out["sd"], round((sum(count * (value - mean) ** 2 for value, count in counts.items())
                                           / 199) ** 0.5))
        # 真实顺序是最差的那一种：比它小的没有，和它一样的算半个
        self.assertEqual(out["rank"], round(0.5 * counts[-100_000] / 200 * 100, 1))
        self.assertTrue(0 < out["rank"] < 50)

    def test_a_plan_without_rules_has_nothing_to_tell(self) -> None:
        session = three(Scene()).write(self.store)
        with replay.opened(self.path) as connection:
            out = replay.shuffle(connection, plan(50_000), session_id=session, times=50, seed=3)
        self.assertEqual((out["real"], out["mean"], out["sd"], out["p5"], out["p50"], out["p95"], out["low"],
                          out["high"], out["rank"]), (0, 0, 0, 0, 0, 0, 0, 0, 50.0))
        self.assertEqual(out["bins"], [{"from": 0, "to": 0, "count": 50}])

    def test_shuffling_every_session_skips_the_empty_and_the_running_ones(self) -> None:
        first = three(Scene()).write(self.store)
        idle = Scene()
        idle.add(10.125, 4, stake=1_000, name="老鼠", slot=3)
        idle.add(14.125, 4, stake=1_000, name="狮子", slot=-3)  # 按平时的倍率点的大怪：不归规则管
        idle.write(self.store)
        third = three(Scene()).write(self.store)
        the_plan = plan(50_000, TIMEOUT_UP)
        with replay.opened(self.path) as connection:
            everything = replay.shuffle(connection, the_plan, session_id=None, times=20, seed=1)
            skipping = replay.shuffle(connection, the_plan, session_id=None, times=20, seed=1, skip=[third])
        self.assertEqual((everything["session_id"], everything["sessions"], everything["bosses"], everything["real"]),
                         (None, 2, 6, -200_000))
        self.assertEqual((skipping["sessions"], skipping["bosses"], skipping["real"]), (1, 3, -100_000))
        self.assertNotEqual(first, third)

    def test_the_number_of_shuffles_is_bounded(self) -> None:
        session = three(Scene()).write(self.store)
        with replay.opened(self.path) as connection:
            for times in (0, replay.SHUFFLE_TIMES_MAX + 1):
                with self.assertRaises(ValueError):
                    replay.shuffle(connection, plan(50_000), session_id=session, times=times)
            once = replay.shuffle(connection, plan(50_000, TIMEOUT_UP), session_id=session, times=1, seed=1)
        self.assertEqual((once["times"], once["sd"]), (1, 0))

    def test_percentiles_ranks_and_bins(self) -> None:
        ordered = list(range(1, 201))
        self.assertEqual([replay._percentile(ordered, percent) for percent in (5, 50, 95)], [10, 100, 190])
        self.assertEqual([replay._percentile([7], percent) for percent in (5, 50, 95)], [7, 7, 7])
        self.assertEqual([replay._percentile([1, 2, 3], percent) for percent in (5, 50, 95)], [1, 2, 3])
        # 真实顺序在所有打乱结果的外面：格子的范围把它也盖住，它那一头的格子是空的
        bins = replay._bins(0, [10] * 5)
        self.assertEqual((bins[0]["from"], bins[-1]["to"], len(bins)), (0, 10, 5))
        self.assertEqual([one["count"] for one in bins], [0, 0, 0, 0, 5])
        self.assertEqual(replay._bins(3, [3, 3]), [{"from": 3, "to": 3, "count": 2}])
        spread = replay._bins(50, list(range(0, 1000, 7)))
        self.assertEqual((len(spread), spread[0]["from"], spread[-1]["to"]), (replay.SHUFFLE_BINS, 0, 994))
        self.assertEqual(sum(one["count"] for one in spread), len(range(0, 1000, 7)))
        self.assertTrue(all(left["to"] == right["from"] for left, right in zip(spread, spread[1:])))


class SessionsCase(ReplayCase):
    """场次列表、全部场次、没有库的时候。"""

    def two_sessions(self) -> tuple[int, int]:
        scene = three(Scene())
        scene.add(40.0, 0, name="龙龟", slot=-4)  # 出现过、一下都没点的大怪：不算
        first = scene.write(self.store)
        # 第二场：小怪、按平时的倍率点的大怪（不归规则管）、龙头（不算大怪）：没有可重放的
        idle = Scene(start=8_000_000, low=None, boss=None)
        idle.add(10.125, 4, stake=1_000, name="老鼠", slot=3)
        idle.add(14.125, 4, stake=1_000, name="狮子", slot=-3)
        idle.add(18.125, 3, stake=100_000, name="龙头", slot=tracker.DRAGON_SLOT)
        return first, idle.write(self.store, end=30.0, last=30)

    def test_the_list_of_sessions(self) -> None:
        first, second = self.two_sessions()
        with replay.opened(self.path) as connection:
            listed = replay.list_sessions(connection)
        self.assertEqual([row["id"] for row in listed], [second, first])  # 最新的在前
        newest, oldest = listed
        self.assertEqual({key: oldest[key] for key in ("lasted_s", "bosses", "kills", "timeouts", "start", "end",
                                                       "stake_low", "stake_boss")},
                         {"lasted_s": 70.0, "bosses": 3, "kills": 2, "timeouts": 1, "start": 50_000_000,
                          "end": 50_200_000, "stake_low": 1_000, "stake_boss": 100_000})
        self.assertTrue(oldest["started_at"] and oldest["ended_at"])
        self.assertEqual({key: newest[key] for key in ("lasted_s", "bosses", "kills", "timeouts", "start", "end",
                                                       "stake_low", "stake_boss")},
                         {"lasted_s": 30.0, "bosses": 1, "kills": 0, "timeouts": 1, "start": 8_000_000,
                          "end": 7_692_000, "stake_low": None, "stake_boss": None})

    def test_every_session_with_a_plan(self) -> None:
        first, second = self.two_sessions()
        with replay.opened(self.path) as connection:
            out = replay.run_all(connection, plan(50_000, TIMEOUT_UP))
        (row,) = out["sessions"]
        self.assertTrue(row.pop("started_at"))
        self.assertEqual(row, {"id": first, "lasted_s": 70.0, "bosses": 3, "actual": 200_000, "base": 100_000,
                               "rule": 0, "edge": -100_000, "taps": 21, "fired": 1, "stopped": None})
        self.assertEqual(out["skipped"], [{"id": second, "why": "empty"}])
        self.assertEqual(out["total"], {
            "sessions": 1,
            "actual": {"gain": 200_000, "boss_cost": 2_100_000, "boss_reward": 2_300_000, "taps": 21, "kills": 2,
                       "timeouts": 1},
            "base": {"gain": 100_000, "boss_cost": 1_050_000, "boss_reward": 1_150_000, "taps": 21, "kills": 2,
                     "timeouts": 1},
            "rule": {"gain": 0, "boss_cost": 1_300_000, "boss_reward": 1_300_000, "taps": 21, "kills": 2,
                     "timeouts": 1}})
        self.assertEqual((out["better"], out["worse"], out["same"]), (0, 1, 0))
        self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 1}])
        self.assertGreaterEqual(out["took_ms"], 0)

    def test_every_session_leaves_out_the_one_being_played(self) -> None:
        first, second = self.two_sessions()
        with replay.opened(self.path) as connection:
            out = replay.run_all(connection, plan(50_000, TIMEOUT_UP), skip=[first])
        self.assertEqual(out["sessions"], [])
        self.assertEqual(out["skipped"], [{"id": first, "why": "running"}, {"id": second, "why": "empty"}])
        self.assertEqual(out["total"]["sessions"], 0)
        self.assertEqual(out["total"]["rule"], {"gain": None, "boss_cost": 0, "boss_reward": 0, "taps": 0, "kills": 0,
                                                "timeouts": 0})
        self.assertEqual((out["better"], out["worse"], out["same"]), (0, 0, 0))

    def test_every_session_with_a_plan_without_rules(self) -> None:
        first, _ = self.two_sessions()
        with replay.opened(self.path) as connection:
            out = replay.run_all(connection, plan(200_000))
        (row,) = out["sessions"]
        self.assertEqual((row["base"], row["rule"], row["edge"], row["fired"]), (400_000, 400_000, 0, 0))
        self.assertEqual((out["better"], out["worse"], out["same"], out["fires"]), (0, 0, 1, []))

    def test_a_stopped_session_says_why(self) -> None:
        first, _ = self.two_sessions()
        with replay.opened(self.path) as connection:
            out = replay.run_all(connection, plan(100_000, ({"kind": "timeout"}, {"kind": "stop"})))
        (row,) = out["sessions"]
        self.assertEqual((row["stopped"], row["rule"], row["taps"], row["fired"]), ("rule", 400_000, 16, 1))
        self.assertEqual((row["base"], row["edge"]), (200_000, 200_000))
        self.assertEqual((out["better"], out["worse"], out["same"]), (1, 0, 0))

    def test_no_such_session(self) -> None:
        first, _ = self.two_sessions()
        with replay.opened(self.path) as connection:
            self.assertIsNone(replay.run_session(connection, first + 10, None))
            self.assertEqual(len(replay.run_session(connection, first, None)["bosses"]), 3)

    def test_nothing_recorded_yet(self) -> None:
        missing = self.directory / "没有" / "whack.db"
        self.assertIsNone(replay.connect(missing))
        self.assertFalse(missing.exists())  # 不建库
        with replay.opened(missing) as connection:
            self.assertIsNone(connection)
            self.assertEqual(replay.list_sessions(connection), [])
            self.assertIsNone(replay.run_session(connection, 1, None))
            out = replay.run_all(connection, plan(50_000, TIMEOUT_UP))
            self.assertEqual((out["sessions"], out["skipped"], out["total"]["sessions"]), ([], [], 0))
            self.assertEqual(out["fires"], [{"rule_id": "r1", "count": 0}])
            self.assertIsNone(replay.shuffle(connection, plan(50_000), session_id=1))
            everything = replay.shuffle(connection, plan(50_000), session_id=None, times=10)
            self.assertEqual((everything["sessions"], everything["bosses"], everything["real"]), (0, 0, 0))

    def test_a_file_that_is_not_our_database(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        other = self.directory / "别的.db"
        connection = sqlite3.connect(other)
        connection.execute("CREATE TABLE something (id INTEGER)")
        connection.commit()
        connection.close()
        self.assertIsNone(replay.connect(other))

    def test_reading_does_not_write(self) -> None:
        session = three(Scene()).write(self.store)
        with replay.opened(self.path) as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM sessions")
            self.assertIsNotNone(replay.run_session(connection, session, None))


class CurveCase(unittest.TestCase):
    """曲线最多给页面 1200 个点：涨跌的尖和规则停的那个点都留着。"""

    def test_a_short_curve_is_left_alone(self) -> None:
        points = [(float(number), number, None) for number in range(replay.CURVE_POINTS)]
        self.assertIs(replay._thin(points, None), points)

    def test_a_long_curve_keeps_its_ends_its_spikes_and_the_pinned_point(self) -> None:
        points: list[tuple[float, int, int | None]] = [(number * 0.5, number % 7, (number * 3) % 11)
                                                       for number in range(20_000)]
        points[5_000] = (2_500.0, -900, 4)  # 实际的最低点
        points[7_003] = (3_501.5, 900, 4)  # 实际的最高点
        points[8_002] = (4_001.0, 3, -700)  # 规则的最低点
        points[12_345] = (6_172.5, 3, 800)  # 规则的最高点
        points[15_001] = (7_500.5, 2, 5)  # 规则停的那个点：平平无奇，也要留着
        thinned = replay._thin(points, 15_001)
        self.assertLessEqual(len(thinned), replay.CURVE_POINTS)
        self.assertGreater(len(thinned), 600)
        self.assertEqual((thinned[0], thinned[-1]), (points[0], points[-1]))
        for index in (5_000, 7_003, 8_002, 12_345, 15_001):
            self.assertIn(points[index], thinned)
        self.assertEqual(thinned, sorted(thinned, key=lambda point: point[0]))

    def test_a_curve_whose_spikes_never_coincide_still_fits(self) -> None:
        """每一段里两条线的最低、最高和头尾全都错开时，一段要留 6 个：分成少一些的段，还是不超过上限。"""
        rng = random.Random(5)
        points = [(float(number), rng.randrange(-10**6, 10**6), rng.randrange(-10**6, 10**6))
                  for number in range(50_000)]
        self.assertLessEqual(len(replay._thin(points, 777)), replay.CURVE_POINTS)

    def test_lanes(self) -> None:
        taps = [(1.0, 100), (1.5, 100), (5.0, 100), (5.5, 200), (5.9, 200), (6.0, 100)]
        self.assertEqual(replay._lanes(taps), [[1.0, 1.5, 100, 2], [5.0, 5.0, 100, 1], [5.5, 5.9, 200, 2],
                                               [6.0, 6.0, 100, 1]])


class CreditCase(unittest.TestCase):
    """奖励是哪一刻进余额的。"""

    def test_each_jump_goes_to_the_reward_that_has_waited_longest(self) -> None:
        readings = [(0.0, 1_000), (10.0, 900), (11.0, 900), (15.0, 1_900), (16.0, 1_850), (20.0, 2_350), (30.0, 2_350)]
        found = replay._credit([(10.5, 1_000), (12.0, 500)], readings)
        self.assertEqual(found, [(15.0, True), (20.0, True)])

    def test_a_reward_is_given_up_after_the_wait(self) -> None:
        readings = [(0.0, 1_000), (5.0, 1_000), (60.0, 5_000)]
        found = replay._credit([(1.0, 4_000), (70.0, 100)], readings)
        self.assertEqual(found, [(1.0 + replay.CREDIT_WAIT_S, False), (70.0 + replay.CREDIT_WAIT_S, False)])

    def test_the_base_is_the_balance_just_before_the_reward_was_known(self) -> None:
        """判定之前最后一笔余额是 1000；判定后的第一笔读数已经带着奖励（3000）：照样认得出。"""
        self.assertEqual(replay._credit([(2.0, 2_000)], [(1.0, 1_000), (3.0, 3_000)]), [(3.0, True)])
        self.assertEqual(replay._credit([], [(1.0, 1_000)]), [])
        self.assertEqual(replay._credit([(2.0, 2_000)], []), [(2.0 + replay.CREDIT_WAIT_S, False)])


class ModuleCase(unittest.TestCase):
    def test_the_constants_are_the_products(self) -> None:
        self.assertEqual(replay.BOSSES, whack_config.BOSSES)
        self.assertEqual(replay.DRAGON_SLOT, tracker.DRAGON_SLOT)

    def test_the_module_is_light_enough_for_a_worker_process(self) -> None:
        """全部场次、整库的打乱对照在子进程里算：这个模块单独加载时不能带进图像库和整个引擎。"""
        heavy = ("numpy", "cv2", "onnxruntime", "fastapi", "pydantic", "app.services.whack.store",
                 "app.services.whack.engine", "app.services.whack.hud", "app.services.whack.tracker",
                 "app.services.whack.config")
        code = ("import sys; import app.services.whack.replay; "
                f"print([name for name in {heavy!r} if name in sys.modules])")
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True,
                              encoding="utf-8", cwd=Path(__file__).resolve().parents[1], timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr.strip()), (0, "[]", ""))


if __name__ == "__main__":
    unittest.main()
