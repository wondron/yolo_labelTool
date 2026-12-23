"""当日线：这个号今天的起点怎么认（app.services.whack.dayline）、追分的倍率（hud.chased）、不过线的倍率
（hud.affordable 的 room）、今天打过的场次（WhackStore.played_since），以及端到端：真实引擎在内存里玩带控件的
假游戏（tests.whack_support.Table），到线之前自己停下。"""

from __future__ import annotations

import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.services.whack import dayline
from app.services.whack import engine as engine_module
from app.services.whack.dayline import Origin, Played
from app.services.whack.hud import affordable, chased
from app.services.whack.store import WhackStore
from tests.test_whack_stake import LONG, StakeCase
from tests.test_whack_store import INFO
from tests.whack_support import BEAR, DOG, FAST_CONFIG, FakeGame, Spawn

YI = 100_000_000
WAN = 10_000
NOON = datetime(2026, 12, 23, 12, 0, tzinfo=dayline.CST)


def at(minutes: float) -> datetime:
    """中午过后这么多分钟。"""
    return NOON + timedelta(minutes=minutes)


def played(session_id: int, opened: float, closed: float, start: float, end: float, *, midnight: bool = False) -> Played:
    """今天打过的一场：余额从 opened 亿到 closed 亿，中午过后 start 到 end 分钟。"""
    return Played(session_id, round(opened * YI), round(closed * YI), at(start), at(end), midnight)


class DayCase(unittest.TestCase):
    """一天按北京时间零点分，不管这台机器在哪个时区。"""

    def test_the_day_is_the_one_in_beijing(self) -> None:
        there = timezone(timedelta(hours=-7))
        late = datetime(2026, 12, 22, 8, 59, 59, tzinfo=there)  # 北京时间 12-22 23:59:59
        early = datetime(2026, 12, 22, 9, 0, 0, tzinfo=there)  # 北京时间 12-23 00:00:00
        self.assertEqual((dayline.day_of(late), dayline.day_of(early)), (date(2026, 12, 22), date(2026, 12, 23)))
        self.assertEqual(dayline.midnight(early + timedelta(hours=5)), early)
        self.assertEqual(dayline.midnight(late), early - timedelta(days=1))
        self.assertEqual(dayline.day_of(dayline.now()), datetime.now(timezone.utc).astimezone(dayline.CST).date())


class OriginCase(unittest.TestCase):
    """这个号今天的起点，按余额接。"""

    def origin(self, opening: float, minutes: float, *sessions: Played) -> Origin:
        return dayline.origin(round(opening * YI), at(minutes), sessions)

    def test_the_first_session_of_the_day_starts_it(self) -> None:
        self.assertEqual(self.origin(3.0, 0), Origin(3 * YI))

    def test_the_same_balance_goes_on(self) -> None:
        """开始时的余额就是更早一场结束时的：同一个号，起点是那一场开头的。那一场赢了输了都一样。"""
        lost = played(7, 3.0, 2.5, 0, 60)
        won = played(8, 2.0, 2.5, 0, 60)
        self.assertEqual(self.origin(2.5, 90, lost), Origin(3 * YI, 7))
        self.assertEqual(self.origin(2.5, 90, won), Origin(2 * YI, 8))

    def test_the_start_is_followed_back_session_by_session(self) -> None:
        first, second, third = played(1, 3.0, 2.5, 0, 30), played(2, 2.5, 2.8, 40, 70), played(3, 2.8, 2.6, 80, 100)
        self.assertEqual(self.origin(2.6, 120, third, first, second), Origin(3 * YI, 1))

    def test_other_accounts_in_between_do_not_matter(self) -> None:
        """几个号轮流打：各接各的。"""
        mine, other, mine_again = played(1, 3.0, 2.5, 0, 30), played(2, 5.0, 5.4, 40, 70), played(3, 2.5, 2.2, 80, 100)
        self.assertEqual(self.origin(2.2, 120, mine, other, mine_again), Origin(3 * YI, 1))
        self.assertEqual(self.origin(5.4, 120, mine, other, mine_again), Origin(5 * YI, 2))
        self.assertEqual(self.origin(4.0, 120, mine, other, mine_again), Origin(4 * YI))  # 谁都接不上：新的号

    def test_a_little_off_is_still_the_same_account(self) -> None:
        """差 NEAR 以内：全信，起点更低（线往后挪）也接。"""
        won = played(8, 2.0, 2.5, 0, 60)
        self.assertEqual(dayline.origin(250_300_000, at(90), [won]), Origin(2 * YI, 8))
        self.assertEqual(dayline.origin(249_700_000, at(90), [won]), Origin(2 * YI, 8))

    def test_further_off_is_followed_only_to_a_higher_start(self) -> None:
        """差得多一些（WIDE 以内）说不准：接上以后起点更高（线更靠前，只是停得早）才接；起点更低（线往后挪，
        可能真的过线）不接，这一场开始时的余额就是起点。"""
        lost, won = played(7, 3.0, 2.5, 0, 60), played(8, 2.0, 2.5, 0, 60)
        self.assertEqual(dayline.origin(250_900_000, at(90), [lost]), Origin(3 * YI, 7))
        self.assertEqual(dayline.origin(250_900_000, at(90), [won]), Origin(250_900_000))
        # 几场都说不准：取起点最高的
        self.assertEqual(dayline.origin(250_900_000, at(90), [lost, won]), Origin(3 * YI, 7))

    def test_too_far_off_is_another_account(self) -> None:
        lost = played(7, 3.0, 2.5, 0, 60)
        self.assertEqual(dayline.origin(251_100_000, at(90), [lost]), Origin(251_100_000))
        self.assertEqual(dayline.origin(248_900_000, at(90), [lost]), Origin(248_900_000))

    def test_started_right_after_a_stop(self) -> None:
        """最近一场停下不到 SOON_S 就开始：来不及换号，差 SOON 以内也接（急停时还在路上的点击：12-22 第 156 场
        急停后 12 秒开始的第 157 场少了 244 万），照样只接到更高的起点。过了 SOON_S 就不算。"""
        lost, won = played(7, 5.0, 2.0, 0, 60), played(8, 1.0, 2.0, 0, 60)
        opening, soon, later = 197_560_000, at(60) + timedelta(seconds=12), at(60) + timedelta(seconds=200)
        self.assertEqual(dayline.origin(opening, soon, [lost]), Origin(5 * YI, 7))
        self.assertEqual(dayline.origin(opening, soon, [won]), Origin(opening))
        self.assertEqual(dayline.origin(opening, later, [lost]), Origin(opening))
        # 只有最近的那一场算刚停下：更早的一场照平时的
        between = played(9, 7.0, 7.1, 59, 60)
        self.assertEqual(dayline.origin(opening, soon, [played(7, 5.0, 2.0, 0, 50), between]), Origin(opening))

    def test_a_session_that_ran_over_midnight_starts_the_day_at_midnight(self) -> None:
        """零点前就开始的那一场：今天的起点是零点那一刻的余额，不再往回找。"""
        before = played(4, 9.0, 3.0, -600, -400)  # 要是算进来，起点就成了 9 亿
        over = played(5, 3.0, 2.5, -300, 30, midnight=True)
        after = played(6, 2.5, 2.4, 40, 70)
        self.assertEqual(self.origin(2.4, 90, before, over, after), Origin(3 * YI, 5, True))
        self.assertEqual(self.origin(2.5, 35, before, over), Origin(3 * YI, 5, True))

    def test_the_order_goes_by_when_they_ended_not_by_the_clock(self) -> None:
        """库里场次开始的时刻只记到秒：刚停下就开始的一场，算出来的时刻可能比上一场结束还早一点，照样接得上。"""
        first = Played(1, 3 * YI, 2 * YI, at(0), at(30))
        second = Played(2, 2 * YI, 1 * YI, at(30) - timedelta(seconds=0.6), at(40))
        self.assertEqual(dayline.origin(1 * YI, at(40) - timedelta(seconds=0.9), [second, first]), Origin(3 * YI, 1))

    def test_many_sessions_with_the_same_balance(self) -> None:
        """一天几百场、余额都差不多：一样很快认完（每一场的起点只算一次）。"""
        sessions = [played(n, 3.0 + n * 0.005, 3.0 + (n + 1) * 0.005, n, n + 0.5) for n in range(400)]
        started = time.perf_counter()
        found = dayline.origin(round((3.0 + 400 * 0.005) * YI), at(500), sessions)
        self.assertEqual(found, Origin(3 * YI, 0))
        self.assertLess(time.perf_counter() - started, 2.0)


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
    """当日亏损线还让点多大的一下（room）：比它大的档不用。"""

    def test_stakes_above_the_room_are_left_out(self) -> None:
        rich = 5 * YI
        self.assertEqual([affordable(200_000, 1000, rich, 100, room=room)
                          for room in (None, 200_000, 199_999, 100_000, 99_999, 49_999, 9_999, 999, 0)],
                         [200_000, 200_000, 100_000, 100_000, 50_000, 10_000, 1000, 1000, 1000])

    def test_the_stake_in_use_is_not_kept_past_the_room(self) -> None:
        self.assertEqual(affordable(200_000, 1000, 5 * YI, 100, have=200_000, room=150_000), 100_000)

    def test_the_balance_still_counts(self) -> None:
        self.assertEqual(affordable(200_000, 1000, 6_000_000, 100, room=150_000), 50_000)


class PlayedCase(unittest.TestCase):
    """库里今天打过的场次：每场只算零点以后的那一段。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 dayline ")
        self.addCleanup(directory.cleanup)
        self.store = WhackStore(Path(directory.name) / "数据")
        self.addCleanup(self.store.close)

    def session(self, started_at: str, t_start: float, *samples: tuple[float, int]) -> int:
        """一场：started_at 开始（那时场内的时钟是 t_start），samples 是 (场内的时钟, 余额)。"""
        with mock.patch("app.services.whack.store._now", return_value=started_at):
            session = self.store.begin_session(INFO, t_start)
        for t, balance in samples:
            self.store.balance(session, t, balance)
        self.store.end_session(session, t_start + 3600.0)
        return session

    def test_nothing_played(self) -> None:
        self.assertEqual(self.store.played_since(NOON), [])

    def test_the_part_of_each_session_after_midnight(self) -> None:
        since = datetime(2026, 12, 23, 0, 0, tzinfo=dayline.CST)  # 这台机器的 12-22 09:00（-07:00）
        self.session("2026-12-22T06:00:00-07:00", 100.0, (101.0, 5_000_000), (200.0, 4_000_000))  # 零点前就打完了
        over = self.session("2026-12-22T08:50:00-07:00", 1000.0,  # 零点是场内的 1600
                            (1001.0, 3_000_000), (1500.0, 2_800_000), (1700.0, 2_700_000), (2200.0, 2_600_000))
        after = self.session("2026-12-22T10:00:00-07:00", 50.0, (51.0, 9_000_000), (60.0, 9_100_000))
        self.session("2026-12-22T11:00:00-07:00", 500.0)  # 一笔余额都没读到
        self.assertTrue(self.store.flush())
        there = timezone(timedelta(hours=-7))
        self.assertEqual(self.store.played_since(since), [
            Played(over, 2_800_000, 2_600_000, since, datetime(2026, 12, 22, 9, 10, tzinfo=there), midnight=True),
            Played(after, 9_000_000, 9_100_000, datetime(2026, 12, 22, 10, 0, 1, tzinfo=there),
                   datetime(2026, 12, 22, 10, 0, 10, tzinfo=there)),
        ])
        # 第二天零点以后：都是昨天的
        self.assertEqual(self.store.played_since(since + timedelta(days=1)), [])


class DayLineCase(StakeCase):
    """端到端：当日的两条自动停止和追分。假游戏的余额从 843,000 起；一天按北京时间算，测试里的「现在」换
    engine.clock。"""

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

    def again(self, balance: int) -> tuple[FakeGame, int]:
        """断开设备再连上（看不出换没换号：按余额接），余额是 balance，接着点。"""
        self.assertEqual(self.client.post("/api/whack/disconnect").status_code, 200)
        game = self.game([Spawn(0.3, 9, DOG, 999, lifetime=LONG)], balance=balance)
        self.connect(game)
        session = self.begin()
        self.wait_for(lambda status: (status["session"] or {}).get("balance_start") == balance)
        return game, session

    def stopped(self) -> dict:
        return self.wait_for(lambda status: status["session"] is None, timeout=10)

    def day(self) -> tuple:
        session = self.status()["session"]
        return session["balance_start"], session["day_start"], session["day_first"], session["day_midnight"]

    def test_stopped_one_tap_short_of_the_line(self) -> None:
        """游戏每点一下扣一个倍率（1,000），设的是当日亏损 1 万：亏到 9,000 就停，再点一下就到 1 万了。到了算
        过线，所以那一下不发。（最近发出的点击当成还在路上的那段时间这里调短，免得最后几下等很久。）"""
        with mock.patch.object(engine_module, "_LINE_LAG_S", 0.2):
            game, session = self.tapping(stake=1000, charge=True, day_loss_wan=1)
            status = self.stopped()
        self.assertEqual(status["notice"], "余额 83.4万，这个号今天的起点 84.3万，今天净亏 9,000，离设的当日亏损 1 万"
                                           "只差 1,000，再点一下（倍率 1,000）就到了，已自动停止点击")
        last = status["last_session"]
        self.assertEqual((last["id"], last["balance_start"], last["balance"], last["day_start"], last["day_first"],
                          last["day_midnight"]), (session, 843_000, 834_000, 843_000, None, False))
        self.assertEqual((status["day_loss_wan"], status["day_gain_wan"]), (1, 0))
        time.sleep(0.5)
        self.assertEqual((game.table.balance, len(game.costs)), (834_000, 9))  # 停下以后也没有再点

    def test_taps_sent_lately_count_as_not_charged_yet(self) -> None:
        """发点击之前，最近 _LINE_LAG_S 发出的都当成还没扣在余额里，不管余额上看不看得出来：这里游戏一下都不扣
        （余额一直是 84.3 万），离设的当日亏损 1 万也只发得出 9 下（第 10 下要是和前 9 下都扣了，就到线了）。
        过了这么久、余额确实没少，才接着点。"""
        with mock.patch.object(engine_module, "_LINE_LAG_S", 60.0):
            game, session = self.tapping(stake=1000, day_loss_wan=1)
            self.wait_for(lambda status: len(game.costs) >= 9)
            time.sleep(1.0)
            self.assertEqual(len(game.costs), 9)
            status = self.status()
            self.assertEqual((status["session"]["id"], status["session"]["balance"]), (session, 843_000))  # 没到线，没停
        with mock.patch.object(engine_module, "_LINE_LAG_S", 0.1):
            self.wait_for(lambda status: len(game.costs) > 9)

    def test_the_day_goes_on_from_an_earlier_session(self) -> None:
        """同一个号今天的第二场：亏多少从第一场开头的余额算，不从这一场的本金算。"""
        game, first = self.tapping(day_loss_wan=5)
        self.assertEqual(self.day(), (843_000, 843_000, None, False))
        game.table.balance = 800_000
        self.wait_for(lambda status: status["session"]["balance"] == 800_000)
        self.client.post("/api/whack/stop")
        game, second = self.again(800_000)
        self.assertEqual(self.day(), (800_000, 843_000, first, False))
        time.sleep(0.5)
        self.assertEqual(self.status()["session"]["id"], second)  # 今天亏了 4.3 万，还没到
        game.table.balance = 793_100
        status = self.stopped()
        self.assertEqual(status["notice"], "余额 79.31万，这个号今天的起点 84.3万，今天净亏 4.99万，离设的当日亏损 5 万"
                                           "只差 100，再点一下（倍率 100）就到了，已自动停止点击")
        self.assertIn("这个号今天亏了 4.99万（今天起点 84.3万）", self.engine.brief())

    def test_another_account_starts_its_own_day(self) -> None:
        """换了一个号（余额接不上今天打过的哪一场）：它今天的起点是它自己开始时的余额。"""
        game, _ = self.tapping(day_loss_wan=5)
        game.table.balance = 800_000
        self.wait_for(lambda status: status["session"]["balance"] == 800_000)
        self.client.post("/api/whack/stop")
        game, session = self.again(9_000_000)
        self.assertEqual(self.day(), (9_000_000, 9_000_000, None, False))
        game.table.balance = 8_950_000
        status = self.stopped()
        self.assertEqual((status["last_session"]["id"], status["notice"]),
                         (session, "余额 895万，这个号今天的起点 900万，今天净亏 5万，到了设的当日亏损 5 万，已自动停止点击"))

    def test_the_controls_in_sight_all_along_is_the_same_account(self) -> None:
        """停下以后没断开、控件一直看得见：没换号，余额差多少都接着算（这里是停下以后到账了一大笔）。当日赚到
        设的数就停。"""
        game, first = self.tapping(day_gain_wan=100)
        self.client.post("/api/whack/stop")
        game.table.balance = 9_000_000
        second = self.begin()
        status = self.stopped()
        self.assertEqual(status["notice"], "余额 900万，这个号今天的起点 84.3万，今天净赚 815.7万（设的是当日赚 100 万），"
                                           "已自动停止点击")
        last = status["last_session"]
        self.assertEqual((last["id"], last["balance_start"], last["day_start"], last["day_first"]),
                         (second, 9_000_000, 843_000, first))

    def test_the_controls_out_of_sight_for_long_may_be_another_account(self) -> None:
        """停下以后控件很久没看到（退出牌桌换号要这么久）：不能当成没换号，按余额接。"""
        with mock.patch.object(engine_module, "_SAME_ACCOUNT_S", 0.3):
            game, _ = self.tapping()
            self.client.post("/api/whack/stop")
            game.table.hidden = True
            time.sleep(0.8)
            game.table.balance = 9_000_000
            game.table.hidden = False
            self.wait_for(lambda status: status["stake"]["balance"] == 9_000_000)
            self.begin()
            self.wait_for(lambda status: status["session"]["balance_start"] is not None)
            self.assertEqual(self.day(), (9_000_000, 9_000_000, None, False))

    def test_midnight_starts_a_new_day(self) -> None:
        """点着点着过了北京时间零点：今天的起点换成那时的余额，昨天亏的不算。"""
        game, session = self.tapping()
        game.table.balance = 700_000
        self.wait_for(lambda status: status["session"]["balance"] == 700_000)
        self.assertEqual(self.day(), (843_000, 843_000, None, False))
        self.engine.clock = lambda: dayline.now() + timedelta(days=1)
        self.wait_for(lambda status: status["session"]["day_midnight"])
        self.assertEqual(self.day(), (843_000, 700_000, None, True))
        response = self.client.put("/api/whack/config", json={"day_loss_wan": 5})
        self.assertEqual(response.status_code, 200, response.text)
        time.sleep(0.5)
        self.assertEqual(self.status()["session"]["id"], session)  # 比本金少了 14.3 万，可那是昨天的
        game.table.balance = 650_100
        self.assertEqual(self.stopped()["notice"], "余额 65.01万，这个号今天的起点 70万，今天净亏 4.99万，离设的当日亏损 "
                                                   "5 万只差 100，再点一下（倍率 100）就到了，已自动停止点击")

    def test_not_tapped_while_the_balance_is_not_known(self) -> None:
        """设了当日亏损线、余额还读不出来：先不点，读到了再点。没设这条线时照点。"""
        game, _ = self.tapping(wait=False, day_loss_wan=5)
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
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "day_loss_wan": 19_800})
        self.assertEqual(response.status_code, 200, response.text)
        self.connect(FakeGame(script=[Spawn(0.3, 9, DOG, 999, lifetime=LONG)]))  # 不画控件，引擎用默认的布局
        body = self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_STAKE_UNREADABLE")
        self.assertTrue(body["detail"].startswith("设了当日亏损 19,800 万就停，可是控件的位置是在"), body["detail"])
        self.assertIsNone(self.status()["session"])
        # 只设了当日赚多少：和别的几条一样，照样开始，说一声
        response = self.client.put("/api/whack/config", json={"day_loss_wan": 0, "day_gain_wan": 100})
        self.assertEqual(response.status_code, 200, response.text)
        self.begin()
        self.assertTrue(self.status()["notice"].startswith("赚、亏多少就停没有生效："), self.status()["notice"])

    def test_the_boss_stake_goes_by_how_far_the_goal_is(self) -> None:
        """追分：离「赚 100 万就停」还差 100 万，够得上「倍率 × 10」的最高一档是 10 万；余额 84.3 万只够押 5 万
        （余额规则 10 倍）。再设当日亏损 3 万：一下最多 29,999，退到 1 万。目标没了就回到打大怪的倍率。"""
        game = self.game([Spawn(0.4, -3, BEAR, 999, lifetime=LONG)])
        self.auto(stake_boss=1000, stake_bankroll=10, stake_chase=10, stop_gain_wan=100)
        self.connect(game)
        self.begin()
        status = self.wait_for(lambda status: status["stake"]["wanted"] == 50_000)
        self.assertEqual(status["stake"]["why"], "boss")
        self.assertEqual(self.client.put("/api/whack/config", json={"day_loss_wan": 3}).status_code, 200)
        self.wait_for(lambda status: status["stake"]["wanted"] == 10_000)
        self.assertEqual(self.client.put("/api/whack/config", json={"stop_gain_wan": 0}).status_code, 200)
        status = self.wait_for(lambda status: status["stake"]["wanted"] == 1000)
        self.assertIsNotNone(status["session"])

    def test_the_settings(self) -> None:
        names = ("day_gain_wan", "day_loss_wan", "stake_chase")
        body = self.client.get("/api/whack/config").json()
        self.assertEqual({name: body["config"][name] for name in names}, dict.fromkeys(names, 0))
        self.assertEqual({name: body["limits"][name] for name in names},
                         {"day_gain_wan": [0, 10_000_000], "day_loss_wan": [0, 10_000_000], "stake_chase": [0, 100_000]})
        changed = self.client.put("/api/whack/config", json={"day_loss_wan": 19_800, "stake_chase": 800})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual({name: changed.json()["config"][name] for name in names},
                         {"day_gain_wan": 0, "day_loss_wan": 19_800, "stake_chase": 800})
        status = self.status()
        self.assertEqual((status["day_gain_wan"], status["day_loss_wan"]), (0, 19_800))
        self.assertFails(self.client.put("/api/whack/config", json={"stake_chase": -1}), 422, "VALIDATION_ERROR")


if __name__ == "__main__":
    unittest.main()
