"""亏损线（本场亏了多少就停，不让过）和追分：追分的倍率（hud.chased）、不过线的倍率（hud.affordable 的 room），
以及端到端：真实引擎在内存里玩带控件的假游戏（tests.whack_support.Table），到线之前自己停下。"""

from __future__ import annotations

import time
import unittest
from unittest import mock

from app.services.whack import engine as engine_module
from app.services.whack.config import config_from_json
from app.services.whack.hud import affordable, chased
from tests.test_whack_stake import LONG, StakeCase
from tests.whack_support import BEAR, DOG, FAST_CONFIG, FakeGame, Spawn

YI = 100_000_000
WAN = 10_000


class ChasedCase(unittest.TestCase):
    """追分：离目标越远，打大怪的倍率越高。"""

    def test_the_stake_goes_by_how_far_the_goal_is(self) -> None:
        self.assertEqual([chased(50_000, gap * WAN, 800) for gap in (1, 3500, 7999, 8000, 15_999, 16_000, 23_500)],
                         [50_000, 50_000, 50_000, 100_000, 100_000, 200_000, 200_000])

    def test_never_below_the_boss_stake(self) -> None:
        self.assertEqual([chased(100_000, gap * WAN, 800) for gap in (100, 9000, 16_000)], [100_000, 100_000, 200_000])
        self.assertEqual(chased(200_000, 100 * WAN, 800), 200_000)

    def test_without_a_goal_it_is_the_boss_stake(self) -> None:
        self.assertEqual(chased(50_000, None, 800), 50_000)  # 一条「赚了就停」都没设，或者余额没读到
        self.assertEqual(chased(50_000, 0, 800), 50_000)  # 到了
        self.assertEqual(chased(50_000, -5 * WAN, 800), 50_000)
        self.assertEqual(chased(50_000, 20_000 * WAN, 0), 50_000)  # 没开追分

    def test_the_stake_in_use_is_kept_a_little_longer(self) -> None:
        """已经在用的那一档，差的金币低到它门槛的八成才放下：不在门槛上来回切。"""
        self.assertEqual(chased(50_000, 7999 * WAN, 800, have=100_000), 100_000)
        self.assertEqual(chased(50_000, 6400 * WAN, 800, have=100_000), 100_000)
        self.assertEqual(chased(50_000, 6399 * WAN, 800, have=100_000), 50_000)
        self.assertEqual(chased(50_000, 7999 * WAN, 800, have=50_000), 50_000)


class RoomCase(unittest.TestCase):
    """亏损线还让点多大的一下（room）：比它大的档不用。"""

    def test_stakes_above_the_room_are_left_out(self) -> None:
        rich = 5 * YI
        self.assertEqual([affordable(200_000, 1000, rich, 100, room=room)
                          for room in (None, 200_000, 199_999, 100_000, 99_999, 49_999, 9_999, 999, 0)],
                         [200_000, 200_000, 100_000, 100_000, 50_000, 10_000, 1000, 1000, 1000])

    def test_the_stake_in_use_is_not_kept_past_the_room(self) -> None:
        self.assertEqual(affordable(200_000, 1000, 5 * YI, 100, have=200_000, room=150_000), 100_000)

    def test_the_balance_still_counts(self) -> None:
        self.assertEqual(affordable(200_000, 1000, 6_000_000, 100, room=150_000), 50_000)


class LossLineCase(StakeCase):
    """端到端：亏了多少就停是不让过的线，和本场的本金比。假游戏的余额从 843,000 起。"""

    def tapping(self, *, stake: int = 100, wait: bool = True, charge: bool = False, **config) -> tuple[FakeGame, int]:
        """一只一直在、打不死的小狗，一直有得点。读到本金以后才返回（wait）。charge：每点一下扣一个倍率。"""
        game = self.game([Spawn(0.3, 9, DOG, 999, lifetime=LONG)], stake=stake, charge=charge)
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, **config})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(game)
        session = self.begin()
        if wait:
            self.wait_for(lambda status: (status["session"] or {}).get("balance_start") is not None)
        return game, session

    def stopped(self) -> dict:
        return self.wait_for(lambda status: status["session"] is None, timeout=10)

    def test_stopped_one_tap_short_of_the_line(self) -> None:
        """游戏每点一下扣一个倍率（1,000），设的是亏 1 万就停：亏到 9,000 就停，再点一下就到 1 万了。到了算过线，
        所以那一下不发。（最近发出的点击当成还在路上的那段时间这里调短，免得最后几下等很久。）"""
        with mock.patch.object(engine_module, "_LINE_LAG_S", 0.2):
            game, session = self.tapping(stake=1000, charge=True, stop_loss_wan=1)
            status = self.stopped()
        self.assertEqual(status["notice"], "余额 83.4万，本金 84.3万，亏了 9,000，再点一下（倍率 1,000）就到设的亏 1 万"
                                           "（只差 1,000）了，已自动停止点击")
        last = status["last_session"]
        self.assertEqual((last["id"], last["balance_start"], last["balance"]), (session, 843_000, 834_000))
        time.sleep(0.5)
        self.assertEqual((game.table.balance, len(game.costs)), (834_000, 9))  # 停下以后也没有再点

    def test_the_share_of_the_principal_is_a_line_too(self) -> None:
        """亏了本金的 1% 就停：843,000 的 1% 是 8,430。一下 1,000，点 8 下亏 8,000；第 9 下会亏到 9,000，过线，不发。"""
        with mock.patch.object(engine_module, "_LINE_LAG_S", 0.2):
            game, _ = self.tapping(stake=1000, charge=True, stop_loss_pct=1)
            status = self.stopped()
        self.assertEqual(status["notice"], "余额 83.5万，本金 84.3万，亏了 8,000，再点一下（倍率 1,000）就到设的亏 1%"
                                           "（只差 430）了，已自动停止点击")
        time.sleep(0.5)
        self.assertEqual((game.table.balance, len(game.costs)), (835_000, 8))

    def test_each_session_has_its_own_line(self) -> None:
        """亏损线和本场的本金比，每一场各算各的（用户定的：不认是哪个号，只按单次的最大亏损）：上一场亏了 4.3 万，
        这一场设的亏 5 万照样从这一场的本金算起。"""
        game, _ = self.tapping(stop_loss_wan=5)
        game.table.balance = 800_000
        self.wait_for(lambda status: status["session"]["balance"] == 800_000)
        self.client.post("/api/whack/stop")
        second = self.begin()
        self.wait_for(lambda status: (status["session"] or {}).get("balance_start") == 800_000)
        game.table.balance = 760_000  # 比上一场的本金少了 8.3 万，比这一场的只少 4 万
        self.wait_for(lambda status: status["session"]["balance"] == 760_000)
        time.sleep(0.5)
        self.assertEqual(self.status()["session"]["id"], second)
        game.table.balance = 750_100
        self.assertEqual(self.stopped()["notice"], "余额 75.01万，本金 80万，亏了 4.99万，再点一下（倍率 100）就到设的"
                                                   "亏 5 万（只差 100）了，已自动停止点击")

    def test_taps_sent_lately_count_as_not_charged_yet(self) -> None:
        """发点击之前，最近 _LINE_LAG_S 发出的都当成还没扣在余额里，不管余额上看不看得出来：这里游戏一下都不扣
        （余额一直是 84.3 万），设的亏 1 万也只发得出 9 下（第 10 下要是和前 9 下都扣了，就到线了）。过了这么久、
        余额确实没少，才接着点。"""
        with mock.patch.object(engine_module, "_LINE_LAG_S", 60.0):
            game, session = self.tapping(stake=1000, stop_loss_wan=1)
            self.wait_for(lambda status: len(game.costs) >= 9)
            time.sleep(1.0)
            self.assertEqual(len(game.costs), 9)
            status = self.status()
            self.assertEqual((status["session"]["id"], status["session"]["balance"]), (session, 843_000))  # 没到线，没停
        with mock.patch.object(engine_module, "_LINE_LAG_S", 0.1):
            self.wait_for(lambda status: len(game.costs) > 9)

    def test_not_tapped_while_the_balance_is_not_known(self) -> None:
        """设了亏了多少就停、余额还读不出来（本金不知道）：先不点，读到了再点。"""
        game, _ = self.tapping(wait=False, stop_loss_wan=5)
        game.table.balance_hidden = True
        time.sleep(0.2)
        self.client.post("/api/whack/stop")  # 上面开始时余额还看得见：重新开始一场，这一场从头就读不出
        tapped = len(game.costs)
        self.begin()
        time.sleep(1.2)
        self.assertEqual(len(game.costs), tapped)
        self.assertIsNone(self.status()["session"]["balance_start"])
        game.table.balance_hidden = False
        self.wait_for(lambda status: len(game.costs) > tapped)

    def test_not_started_when_the_balance_cannot_be_read(self) -> None:
        """控件的位置不是在这种比例的画面上量的：读不了余额，保证不了线前停下，不让开始。"""
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "stop_loss_wan": 19_800})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(FakeGame(script=[Spawn(0.3, 9, DOG, 999, lifetime=LONG)]))  # 不画控件，引擎用默认的布局
        body = self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_STAKE_UNREADABLE")
        self.assertTrue(body["detail"].startswith("设了亏了多少就停（亏 19,800 万），可是控件的位置是在"), body["detail"])
        self.assertIsNone(self.status()["session"])
        response = self.client.put("/api/whack/config", json={"stop_loss_pct": 20})
        self.assertEqual(response.status_code, 200, response.text)
        body = self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_STAKE_UNREADABLE")
        self.assertTrue(body["detail"].startswith("设了亏了多少就停（亏 19,800 万或 20%），可是"), body["detail"])
        # 只设了赚了多少就停：照样开始，说一声
        response = self.client.put("/api/whack/config", json={"stop_loss_wan": 0, "stop_loss_pct": 0, "stop_gain_wan": 100})
        self.assertEqual(response.status_code, 200, response.text)
        self.begin()
        self.assertTrue(self.status()["notice"].startswith("赚了多少就停没有生效："), self.status()["notice"])

    def test_the_boss_stake_steps_down_before_the_line(self) -> None:
        """自动倍率开着：离线不够打大怪的那一档时，那一档不用也不点；连「独自打大怪时」的倍率都不够了就停。这里
        打大怪 1 万、设的亏 2 万：点了一下 1 万，再点一下就到线，停。余额始终在线里面。"""
        game = self.game([Spawn(0.4, -3, BEAR, 999, lifetime=LONG)], charge=True)
        self.auto(stake_boss=10_000, stake_bankroll=10, stop_loss_wan=2)
        self.connect(game)
        session = self.begin()
        with mock.patch.object(engine_module, "_LINE_LAG_S", 0.2):
            status = self.wait_for(lambda status: status["session"] is None, timeout=20)
        self.assertEqual(status["last_session"]["id"], session)
        self.assertRegex(status["notice"], r"再点一下（倍率 10,000）就到设的亏 2 万（只差 .+）了，已自动停止点击$")
        time.sleep(0.5)
        self.assertGreater(game.table.balance, 843_000 - 20_000)
        self.assertLessEqual(game.table.balance, 843_000 - 10_000)

    def test_the_boss_stake_goes_by_how_far_the_goal_is(self) -> None:
        """追分：离「赚 100 万就停」还差 100 万，够得上「倍率 × 10」的最高一档是 10 万；余额 84.3 万只够押 5 万
        （余额规则 10 倍）。再设亏 3 万就停：一下最多 29,999，退到 1 万。目标没了就回到打大怪的倍率。"""
        game = self.game([Spawn(0.4, -3, BEAR, 999, lifetime=LONG)])
        self.auto(stake_boss=1000, stake_bankroll=10, stake_chase=10, stop_gain_wan=100)
        self.connect(game)
        self.begin()
        status = self.wait_for(lambda status: status["stake"]["wanted"] == 50_000)
        self.assertEqual(status["stake"]["why"], "boss")
        self.assertEqual(self.client.put("/api/whack/config", json={"stop_loss_wan": 3}).status_code, 200)
        self.wait_for(lambda status: status["stake"]["wanted"] == 10_000)
        self.assertEqual(self.client.put("/api/whack/config", json={"stop_gain_wan": 0}).status_code, 200)
        status = self.wait_for(lambda status: status["stake"]["wanted"] == 1000)
        self.assertIsNotNone(status["session"])

    def test_the_settings(self) -> None:
        body = self.client.get("/api/whack/config").json()
        self.assertEqual((body["config"]["stake_chase"], body["limits"]["stake_chase"]), (0, [0, 100_000]))
        changed = self.client.put("/api/whack/config", json={"stop_loss_wan": 19_800, "stake_chase": 800})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()["config"]["stop_loss_wan"], changed.json()["config"]["stake_chase"]), (19_800, 800))
        self.assertFails(self.client.put("/api/whack/config", json={"stake_chase": -1}), 422, "VALIDATION_ERROR")
        # 12-23 有过半天的「这个号今天」两项（认号、按天算）：按用户说的去掉了，不认；存着它们的旧设置照样读得进来
        status = self.status()
        for gone in ("day_gain_wan", "day_loss_wan"):
            self.assertNotIn(gone, body["config"])
            self.assertNotIn(gone, status)
            self.assertFails(self.client.put("/api/whack/config", json={gone: 100}), 422, "VALIDATION_ERROR")
        old = config_from_json({"day_gain_wan": 3500, "day_loss_wan": 19_800, "stop_loss_wan": 5, "stake_chase": 800})
        self.assertEqual((old.stop_loss_wan, old.stake_chase), (5, 800))


if __name__ == "__main__":
    unittest.main()
