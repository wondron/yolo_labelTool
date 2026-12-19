"""点在大怪上的每一下扣没扣钱，按余额对出来（app.services.whack.charge）：这里用一个算出来的游戏，
每 0.05 秒一帧，点下去过一会儿余额才扣掉。"""

from __future__ import annotations

import unittest

from app.services.whack.charge import LAG_S, Charges, step_of

FRAME_S = 0.05
BOSS = 50_000  # 打大怪的倍率


def play(taps: list[tuple], *, start: int = 50_000_000, until: float = 6.0, lag: float = 0.3,
         credits: tuple[tuple[float, int], ...] = (), hidden: tuple[tuple[float, float], ...] = (),
         first: float = 0.0, meter: Charges | None = None) -> Charges:
    """taps：每一下 (发出的时间, 倍率, 游戏扣不扣钱[, 是不是大怪[, 分不分得清]])。扣钱的那些下，点下去 lag 秒后
    余额扣掉一个倍率；credits 是 (到账的时间, 金币)。从 first 起每一帧确认一次余额（过 1 亿后只写到万），
    hidden 的那些时间段里读不出来。"""
    meter = meter or Charges()
    pending = sorted(taps, key=lambda tap: tap[0])
    frames = round(until / FRAME_S)
    for index in range(frames + 1):
        t = index * FRAME_S
        balance = start + sum(amount for at, amount in credits if at <= t + 1e-9)
        balance -= sum(tap[1] for tap in taps if tap[2] and tap[1] and tap[0] + lag <= t + 1e-9)
        if t >= first - 1e-9 and not any(low <= t < high for low, high in hidden):
            meter.balance(t, balance // step_of(balance) * step_of(balance))
        while pending and pending[0][0] < t + FRAME_S - 1e-9:
            at, stake, _, *rest = pending.pop(0)
            meter.tap(at, stake, boss=rest[0] if rest else True, readable=rest[1] if len(rest) > 1 else True)
    return meter


def figures(meter: Charges) -> tuple[int, int, int, int]:
    return meter.sent, meter.paid, meter.free, meter.unread


class ChargeCase(unittest.TestCase):
    def test_each_tap_that_took_a_stake_is_counted(self) -> None:
        meter = play([(1.0 + 0.25 * index, BOSS, True) for index in range(8)])
        self.assertEqual(figures(meter), (8, 8, 0, 0))
        self.assertEqual(meter.taps, 8)

    def test_the_taps_the_game_did_not_charge_are_left_out(self) -> None:
        """大怪被打倒（或者超时退场）以后还照样站着的那一小段：照样在点，余额不再少。第 131 场一只火焰鸟发了
        32 下，扣了 24 下。"""
        taps = [(1.0 + 0.235 * index, BOSS, index < 24) for index in range(32)]
        meter = play(taps, until=12.0)
        self.assertEqual(figures(meter), (32, 24, 8, 0))
        self.assertEqual(meter.taps, 24)

    def test_two_bosses_tapped_in_turn(self) -> None:
        """两只大怪轮着点，一帧里余额少两个倍率：对掉最早的两下。其中一只先不扣钱了，少的那些下数得出来。"""
        left = [(1.0 + 0.24 * index, BOSS, True) for index in range(20)]
        right = [(1.12 + 0.24 * index, BOSS, index < 12) for index in range(20)]
        meter = play(left + right, until=10.0)
        self.assertEqual(figures(meter), (40, 32, 8, 0))

    def test_a_tap_counts_as_charged_until_the_balance_tells(self) -> None:
        """刚点出去的还在等余额：先按扣了钱算，LAG_S 之后余额没少才去掉。"""
        meter = Charges()
        meter.balance(1.0, 50_000_000)
        meter.tap(1.02, BOSS, boss=True, readable=True)
        self.assertEqual((meter.taps, meter.waiting, figures(meter)), (1, 1, (1, 0, 0, 0)))
        meter.balance(1.0 + LAG_S - 0.1, 50_000_000)
        self.assertEqual((meter.taps, meter.waiting), (1, 1))
        meter.balance(1.1 + LAG_S, 50_000_000)
        self.assertEqual((meter.taps, meter.waiting, figures(meter)), (0, 0, (1, 0, 1, 0)))

    def test_taps_at_the_stake_of_the_small_ones_count_as_sent(self) -> None:
        """和小怪同一档点的大怪（readable 为 False）：扣的钱分不出是谁的，按发出去的算。它们扣的钱不会算到别的
        下头上：这里后面按 5 万点的两下，一下扣了、一下没扣。"""
        low = [(0.5 + 0.1 * index, 1000, True, True, False) for index in range(4)]
        meter = play([*low, (1.0, BOSS, True), (1.25, BOSS, False)])
        self.assertEqual(figures(meter), (6, 1, 1, 4))
        self.assertEqual(meter.taps, 5)

    def test_a_tap_at_an_unknown_stake_counts_as_sent(self) -> None:
        meter = play([(1.0, None, True), (1.2, 0, True)])
        self.assertEqual(figures(meter), (2, 0, 0, 2))

    def test_above_a_hundred_million_only_whole_ten_thousands_show(self) -> None:
        """余额过 1 亿后画面上只写到万：按 1,000 点的看不出一下一下的扣款，按发出去的算；整万的倍率照常对。"""
        self.assertEqual((step_of(99_999_999), step_of(100_000_000), step_of(498_850_000)), (1, 10_000, 10_000))
        taps = [(1.0 + 0.2 * index, 1000, index < 7) for index in range(10)]
        self.assertEqual(figures(play(taps, start=498_850_000)), (10, 0, 0, 10))
        taps = [(1.0 + 0.2 * index, BOSS, index < 7) for index in range(10)]
        self.assertEqual(figures(play(taps, start=498_850_000)), (10, 7, 3, 0))
        # 从 1 亿上面点到下面：跨过去的那一帧也按万看
        taps = [(1.0 + 0.2 * index, BOSS, index < 7) for index in range(10)]
        self.assertEqual(figures(play(taps, start=100_120_000)), (10, 7, 3, 0))

    def test_a_reward_that_lands_hides_the_taps_in_it(self) -> None:
        """奖励到账那一帧余额涨了：这时等着的（点出去够久、扣款可能已经在里面的）看不出扣没扣，按扣了钱算。"""
        meter = play([(1.0, BOSS, True), (1.2, BOSS, True)], credits=((1.45, 5_000_000),))
        self.assertEqual(figures(meter), (2, 1, 0, 1))
        self.assertEqual(meter.taps, 2)
        # 奖励到账之后才点出去的照常对
        meter = play([(1.0, BOSS, True), (2.0, BOSS, True), (2.25, BOSS, False)], credits=((1.6, 5_000_000),))
        self.assertEqual(figures(meter), (3, 2, 1, 0))

    def test_a_small_reward_does_not_hide_a_stake(self) -> None:
        """升到大怪倍率之前打掉的小怪，奖励（平时倍率的几倍）晚一点才到账：扣的 5 万里少了 2 万，还是一下；
        只涨了 2 万的那一帧不算奖励把扣款盖住了，没扣钱的那一下照样认得出。"""
        meter = play([(1.0, BOSS, True), (1.5, BOSS, False)], credits=((1.3, 20_000), (2.0, 20_000)))
        self.assertEqual(figures(meter), (2, 1, 1, 0))

    def test_a_charge_that_shows_late_is_counted_after_all(self) -> None:
        """扣款比 LAG_S 来得还晚：先判成了没扣钱，余额少了这一笔又没有别的下可对，改回来。"""
        meter = play([(1.0, BOSS, True)], lag=0.9)
        self.assertEqual(figures(meter), (1, 1, 0, 0))
        # 隔得太久的不是它的：别处花的钱不算成大怪的下
        meter = play([(1.0, BOSS, False)], credits=((4.5, -BOSS),))
        self.assertEqual(figures(meter), (1, 0, 1, 0))

    def test_what_others_cost_is_not_counted(self) -> None:
        """没有等着的下时余额少了（动作里的点击、手动点的）：不算。"""
        meter = play([], credits=((1.0, -200_000),))
        self.assertEqual((figures(meter), meter.taps), ((0, 0, 0, 0), 0))

    def test_the_dragon_head_takes_its_own_charges(self) -> None:
        """龙头不算大怪（boss 为 False），按比平时高的倍率点时它扣的钱对掉它自己的下：龙头刚走、紧接着点的大怪
        不会把龙头最后几下的扣款算到自己头上。"""
        meter = play([(1.0, 10_000, True, False), (1.2, 10_000, True, False), (1.4, 10_000, False), (1.6, 10_000, False)])
        self.assertEqual(figures(meter), (2, 0, 2, 0))

    def test_taps_before_the_first_balance_count_as_sent(self) -> None:
        """还没读到过余额：没有可比的，之前点出去的按发出去的算；之后的照常对。"""
        meter = play([(0.2, BOSS, True), (0.3, BOSS, False), (2.0, BOSS, True), (2.25, BOSS, False)], first=1.0)
        self.assertEqual(figures(meter), (4, 1, 1, 2))

    def test_a_balance_out_of_sight_for_a_while(self) -> None:
        """余额有一阵读不出来（数字在滚、被挡住）：等它回来再对，扣了的那一下照样对得上。"""
        meter = play([(1.0, BOSS, True), (1.25, BOSS, False)], hidden=((1.1, 4.0),))
        self.assertEqual(figures(meter), (2, 1, 1, 0))

    def test_what_is_still_waiting_at_the_end_counts_as_sent(self) -> None:
        meter = Charges()
        meter.balance(1.0, 50_000_000)
        meter.tap(1.02, BOSS, boss=True, readable=True)
        meter.tap(1.1, 10_000, boss=False, readable=True)
        meter.flush()
        self.assertEqual((figures(meter), meter.waiting, meter.taps), ((1, 0, 0, 1), 0, 1))

    def test_stakes_of_two_sizes(self) -> None:
        """倍率正在往上调的那几下（1 万）和调好以后的（5 万）：各按各的倍率对。"""
        taps = [(1.0, 10_000, True), (1.2, 10_000, True), (1.4, BOSS, True), (1.6, BOSS, False), (1.8, BOSS, True)]
        meter = play(taps)
        self.assertEqual(figures(meter), (5, 4, 1, 0))


if __name__ == "__main__":
    unittest.main()
