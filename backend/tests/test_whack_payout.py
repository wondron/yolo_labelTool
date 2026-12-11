"""结算页上的数字（app.services.whack.payout）：读一帧、奖励页期间的读数变成它赢了多少、倍数。

帧是假游戏画的结算牌子（tests.whack_support.draw_amount）：用的是读数程序自己认识的数字图样，
所以这里查的是排布上的规矩（几位、逗号、居中、框的大小），不是认字本身。认字在标注过的真实画面上
核对：scripts/whack_payout_digits.py 每次生成图样都把样本清单重读一遍。
"""

from __future__ import annotations

import unittest

import cv2
import numpy as np

from app.services.whack.payout import PAYOUT_RANGE, Amounts, PayoutWatch, payout_of
from tests.whack_support import CREAM, FRAME, GOLD, PLAQUE_BOX, PLATES, SETTLE_BOX, WHITE, Table, draw_amount

LION_PLATE = (0.36, 0.66, 0.64, 0.80)  # 狮子的结算：一块小黑牌子，框就是牌子本身


class ReadCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.amounts = Amounts.load()

    def read(self, amount: int | str, *, box=SETTLE_BOX, size=FRAME, **how) -> int | None:
        image = np.zeros((size[1], size[0], 3), np.uint8)
        draw_amount(image, box, amount, **how)
        return self.amounts.read(image, box)

    def test_the_amount_on_any_plate(self) -> None:
        for plate in PLATES:
            for amount in (1_000, 5_300, 12_347, 62_050, 987_654, 1_100_000, 123_456_789):
                with self.subTest(plate=plate, amount=amount):
                    self.assertEqual(self.read(amount, plate=plate), amount)

    def test_at_any_size(self) -> None:
        for size in ((1280, 800), (1280, 592), (960, 600), (640, 400)):
            with self.subTest(size=size):
                self.assertEqual(self.read(46_800, size=size), 46_800)
                self.assertEqual(self.read(6_000, size=size, box=LION_PLATE, plate="black", tall=0.5), 6_000)

    def test_a_number_of_fewer_than_four_digits_is_not_read(self) -> None:
        """滚动刚开始时的小数不读：它们和金币的碎片、游戏自己的小数字分不开，奖励也不会这么少。"""
        for amount in (0, 7, 230, 880):
            with self.subTest(amount=amount):
                self.assertIsNone(self.read(amount))

    def test_an_empty_plate(self) -> None:
        self.assertIsNone(self.read(""))

    def test_a_hidden_digit_in_the_middle_or_at_the_end_is_not_a_number(self) -> None:
        """少一位时，逗号后面就不是三位了，或者中间空出一大块：不是一个完整的数。"""
        self.assertEqual(self.read(12_000), 12_000)
        for hidden in (1, 2, 3, 4):
            with self.subTest(hidden=hidden):
                self.assertIsNone(self.read(12_000, skip=(hidden,)))

    def test_a_hidden_digit_before_the_comma_leaves_a_hole(self) -> None:
        """逗号还在该在的地方，它前面却空出一位：不是一个完整的数。"""
        self.assertEqual(self.read(123_456), 123_456)
        self.assertIsNone(self.read(123_456, skip=(1,)))
        self.assertIsNone(self.read(1_234_567, skip=(5,)))

    def test_a_number_does_not_start_with_zero(self) -> None:
        self.assertIsNone(self.read("0,500"))
        self.assertIsNone(self.read("00,000"))

    def test_blocks_laid_out_like_a_number_are_not_one(self) -> None:
        """排得像一个数（四块，第一块后面空得宽），块却不是数字：不读。"""
        image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
        tall, wide, top, left = 60, 34, 330, 560
        for index, x in enumerate((0, 58, 98, 138)):  # 第一块后面隔 24 像素（逗号的位置），其余隔 6
            cv2.line(image, (left + x + 3, top + 3), (left + x + wide - 4, top + tall - 4), GOLD, 7)
            cv2.line(image, (left + x + wide - 4, top + 3), (left + x + 3, top + tall - 4), GOLD, 7)
        cropped = Amounts.crop(image, SETTLE_BOX)
        assert cropped is not None
        _, rows = Amounts.lines(cropped[0])
        self.assertTrue(any(Amounts.spaced(row, cropped[0].shape[1]) for row in rows))  # 排布上挑不出毛病
        self.assertIsNone(self.amounts.read(image, SETTLE_BOX))

    def test_a_hidden_first_digit_reads_as_a_smaller_number(self) -> None:
        """挡住最前面一位，剩下的还是一个像样的数，只是更小：所以最终值取停住的读数里最大的。"""
        self.assertEqual(self.read(12_000, skip=(0,)), 2_000)

    def test_a_number_off_centre_is_not_the_plates(self) -> None:
        self.assertEqual(self.read(12_000, shift=0.05), 12_000)
        self.assertIsNone(self.read(12_000, shift=0.2))
        self.assertIsNone(self.read(12_000, shift=-0.2))

    def test_the_title_and_coins_around_are_not_digits(self) -> None:
        image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
        draw_amount(image, SETTLE_BOX, 8_500, plate="blue", title=True)
        for x, y in ((420, 150), (470, 420), (860, 170), (900, 400), (640, 135)):  # 金币：飞在牌子周围
            cv2.ellipse(image, (x, y), (26, 18), 30, 0, 360, GOLD, -1)
        self.assertEqual(self.amounts.read(image, SETTLE_BOX), 8_500)

    def test_the_number_on_the_plate_not_one_floating_above_it(self) -> None:
        """框里还有别的数（往上飘的小数字）时，牌子上的那个位数多、字也大。"""
        image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
        x1, y1, x2, y2 = SETTLE_BOX
        draw_amount(image, (x1 + 0.1, y1, x2 - 0.1, y1 + 0.5 * (y2 - y1)), 1_500, plate="black", tall=0.3)
        self.assertEqual(self.amounts.read(image, SETTLE_BOX), 1_500)  # 只有它时读到的就是它
        draw_amount(image, SETTLE_BOX, 12_347)
        self.assertEqual(self.amounts.read(image, SETTLE_BOX), 12_347)
        draw_amount(image, SETTLE_BOX, 9_900)  # 位数一样时，取字大的那个
        self.assertEqual(self.amounts.read(image, SETTLE_BOX), 9_900)

    def test_only_gold_digits_on_the_plaque(self) -> None:
        """头像旁的「白熊龙龟结算」就在余额旁边，框稍大一点、偏下一点就会框进余额的白字（12-11 的录制里读出过
        29,439,700）。读它时只认金色的字：白的、奶白的都不是它。"""
        for color, read in ((GOLD, 1_650_000), (WHITE, None), (CREAM, None)):
            with self.subTest(color=color):
                image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
                draw_amount(image, PLAQUE_BOX, 1_650_000, plate="black", color=color)
                self.assertEqual(self.amounts.read(image, PLAQUE_BOX), 1_650_000)
                self.assertEqual(self.amounts.read(image, PLAQUE_BOX, gold=True), read)

    def test_the_gold_plaque_not_the_white_balance_below_it(self) -> None:
        """框把牌子和它下面余额的白字都框进来了：余额位数多、字也大，但只认金色时读的是牌子。"""
        image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
        x1, y1, x2, y2 = PLAQUE_BOX
        below = (x1, y2, x2, y2 + (y2 - y1))
        draw_amount(image, PLAQUE_BOX, 900_000, plate="black")
        draw_amount(image, below, 94_873_900, plate="black", color=WHITE, tall=0.25)
        both = (x1, y1, x2, below[3])
        self.assertEqual(self.amounts.read(image, both), 94_873_900)
        self.assertEqual(self.amounts.read(image, both, gold=True), 900_000)

    def test_a_box_that_fills_the_screen_is_not_read(self) -> None:
        """金币雨：框占满画面，牌子已经没了，框里却有游戏自己的数字（倍率、余额）。"""
        image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
        Table(stake=10_000, balance=1_234_000).draw(image, 0.0, dim=False)
        for box in ((0.0, 0.0, 1.0, 1.0), (0.02, 0.0, 0.98, 0.9), (0.0, 0.05, 0.88, 1.0)):
            with self.subTest(box=box):
                self.assertIsNone(self.amounts.read(image, box))
        draw_amount(image, SETTLE_BOX, 620_500)
        self.assertEqual(self.amounts.read(image, SETTLE_BOX), 620_500)
        self.assertIsNone(self.amounts.read(image, (0.0, 0.0, 1.0, 1.0)))

    def test_a_box_too_small_or_outside_the_frame(self) -> None:
        image = np.zeros((FRAME[1], FRAME[0], 3), np.uint8)
        draw_amount(image, SETTLE_BOX, 12_000)
        self.assertIsNone(self.amounts.read(image, (0.5, 0.5, 0.51, 0.51)))
        self.assertIsNone(self.amounts.read(image, (1.2, 1.2, 1.5, 1.5)))
        self.assertIsNone(self.amounts.read(image[:, :, 0], SETTLE_BOX))  # 不是彩色的帧


class WatchCase(unittest.TestCase):
    def watch(self, readings: list[tuple[float, int]]) -> PayoutWatch:
        watch = PayoutWatch(uid=7)
        for t, value in readings:
            watch.see(t, value)
        return watch

    def test_the_amount_is_where_the_rolling_number_stops(self) -> None:
        rolling = [(10.0 + i / 30, 1_000 + 400 * i) for i in range(28)]  # 每帧一个数，一直到 11,800
        held = [(10.0 + (28 + i) / 30, 12_000) for i in range(20)]
        watch = self.watch(rolling + held)
        self.assertEqual((watch.amount, watch.reads), (12_000, 48))

    def test_a_page_cut_short_while_rolling_has_no_amount(self) -> None:
        self.assertIsNone(self.watch([(10.0 + i / 30, 1_000 + 400 * i) for i in range(28)]).amount)
        self.assertIsNone(PayoutWatch(uid=7).amount)

    def test_held_takes_time_and_several_readings(self) -> None:
        self.assertIsNone(self.watch([(10.0, 12_000), (10.2, 12_000), (10.25, 12_000)]).amount)  # 才 0.25 s
        self.assertIsNone(self.watch([(10.0, 12_000), (11.0, 12_000)]).amount)  # 只读到两次
        self.assertEqual(self.watch([(10.0, 12_000), (10.2, 12_000), (10.4, 12_000)]).amount, 12_000)

    def test_a_smaller_number_held_later_does_not_replace_it(self) -> None:
        """牌子淡出时前面一位先看不清，读成更小的数：不算。狮子的小游戏里累计的数则越来越大。"""
        held = [(10.0 + i / 30, 12_000) for i in range(15)]
        hidden = [(10.5 + i / 30, 2_000) for i in range(15)]
        self.assertEqual(self.watch(held + hidden).amount, 12_000)
        sums = [(10.0 + i / 30, 4_000) for i in range(15)] + [(11.0 + i / 30, 10_000) for i in range(15)]
        self.assertEqual(self.watch(sums).amount, 10_000)

    def test_a_number_read_again_after_another_starts_over(self) -> None:
        readings = [(10.0, 5_000), (10.1, 5_000), (10.2, 5_100), (10.3, 5_000), (10.35, 5_000)]
        self.assertIsNone(self.watch(readings).amount)


class PayoutCase(unittest.TestCase):
    def test_the_amount_over_the_stake(self) -> None:
        self.assertEqual(payout_of(12_000, 100), 120.0)
        self.assertEqual(payout_of(5_760, 100), 57.6)
        self.assertEqual(payout_of(92_400, 1_000), 92.4)
        self.assertEqual(payout_of(126_000, 100), 1260.0)  # 牛魔王最多的那种

    def test_unknown_or_absurd(self) -> None:
        self.assertIsNone(payout_of(None, 100))
        self.assertIsNone(payout_of(12_000, None))
        self.assertIsNone(payout_of(12_000, 0))
        self.assertIsNone(payout_of(1_000, 1_000))  # 把倍率本身读成了奖励
        self.assertIsNone(payout_of(9_000_000, 100))  # 九万倍：读错了，或者倍率不对
        self.assertEqual(payout_of(500, 100), PAYOUT_RANGE[0])


if __name__ == "__main__":
    unittest.main()
