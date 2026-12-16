"""从游戏自身的控件读取 倍率、余额 和其他玩家（app.services.whack.hud）：在像游戏那样绘制的
控件上的读取器、逐帧根据读取结果得出的内容，以及说明
应使用哪个倍率和在该倍率下可以点击什么的规则。"""

from __future__ import annotations

import json
import logging
import tempfile
import typing
import unittest
from pathlib import Path

import cv2
import numpy as np

from app.schemas.whack import StakeWire
from app.services.whack.config import (
    STAKE_METHODS,
    ConfigFiles,
    WhackConfig,
    config_from_json,
    config_problem,
    stake_problem,
)
from app.services.whack.hud import (
    ALL,
    BOSS,
    BOSSES,
    DEFAULT_HUD,
    DIGITS_FILE,
    DRAGON,
    NOTHING,
    OTHERS,
    POOR,
    QUIET,
    STAKES,
    UNSURE,
    YI,
    Digits,
    HudState,
    Reading,
    affordable,
    hud_from_json,
    tappable,
    wanted,
)
from tests.whack_support import FRAME, TABLE_HUD, Table, draw_number

logging.disable(logging.ERROR)  # 这里被拒绝的文件是故意记录的

DIGITS = Digits.load()
FPS = 30.0


def frame() -> np.ndarray:
    return np.zeros((FRAME[1], FRAME[0], 3), np.uint8)


def drawn(**table) -> np.ndarray:
    image = frame()
    Table(**table).draw(image, 0.0, dim=False)
    return image


def shows(stake: int | None = 100, balance: int | None = 843_000, seats: tuple[int | None, ...] = (None, None)) -> Reading:
    return Reading(stake=stake, balance=balance, seats=seats)


def feed(state: HudState, start: float, seconds: float, reading: Reading) -> float:
    """从 start 起每一帧都读取，持续 `seconds`：其中最后一帧到达的时间。"""
    t = start
    for index in range(max(1, round(seconds * FPS))):
        t = start + index / FPS
        state.update(t, reading)
    return t


class ReaderCase(unittest.TestCase):
    def test_every_stake_with_the_balance_and_the_seats(self) -> None:
        for stake in STAKES:
            for balance in (843_000, 5, 90_210, 1_234_567, 999_999_999):
                with self.subTest(stake=stake, balance=balance):
                    reading = DIGITS.read(drawn(stake=stake, balance=balance, seats=[100, 50_000]), TABLE_HUD)
                    self.assertEqual(reading, Reading(stake=stake, balance=balance, seats=(100, 50_000)))

    def test_every_digit(self) -> None:
        for text in ("1,234,567", "890", "4,444", "777,777", "3,333", "111", "9,090,909", "66,666", "25,852"):
            image = frame()
            draw_number(image, TABLE_HUD.balance, text)
            self.assertEqual(DIGITS.number(image, TABLE_HUD.balance, strict=True), int(text.replace(",", "")), text)

    def test_nothing_where_nothing_is(self) -> None:
        self.assertEqual(DIGITS.read(frame(), TABLE_HUD), Reading(stake=None, balance=None, seats=(None, None)))
        # 没有写余额，座位上没人：倍率仍然被读取
        self.assertEqual(DIGITS.read(drawn(stake=1000, balance=None), TABLE_HUD),
                         Reading(stake=1000, balance=None, seats=(None, None)))
        noise = np.random.default_rng(7).integers(0, 256, (FRAME[1], FRAME[0], 3), dtype=np.uint8)
        self.assertEqual(DIGITS.read(noise, TABLE_HUD, panel=True),
                         Reading(stake=None, balance=None, seats=(None, None), panel=False))

    def test_a_dim_screen_shows_nothing(self) -> None:
        """在大怪的奖励下屏幕是暗的，它的控件失效：那时什么都不读取。"""
        image = frame()
        Table(stake=1000, seats=[100, None], panel_open=True).draw(image, 0.0, dim=True)
        self.assertEqual(DIGITS.read(image, TABLE_HUD, panel=True),
                         Reading(stake=None, balance=None, seats=(None, None), panel=False))

    def test_a_number_that_is_no_stake(self) -> None:
        image = frame()
        draw_number(image, TABLE_HUD.stake, "2,000")
        self.assertIsNone(DIGITS.read(image, TABLE_HUD).stake)
        self.assertEqual(DIGITS.number(image, TABLE_HUD.stake, strict=True), 2000)

    def test_a_stake_half_covered_is_not_a_cheaper_one(self) -> None:
        """隐藏了一个零的「1,000」看起来像「100」：宽松读取时是，作为倍率读取时什么都不是。"""
        for hidden in (1, 2, 3):
            image = frame()
            draw_number(image, TABLE_HUD.stake, "1,000", skip=[hidden])
            self.assertEqual(DIGITS.stake_in(image, TABLE_HUD.stake), 100, hidden)
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).stake, hidden)
        for text, hidden in (("10,000", 4), ("100,000", 0), ("200,000", 5), ("50,000", 2)):
            image = frame()
            draw_number(image, TABLE_HUD.stake, text, skip=[hidden])
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).stake, (text, hidden))

    def test_a_balance_half_covered_is_not_read(self) -> None:
        """击杀奖励的金币飞入余额，金额写在余额上。"""
        for hidden in range(6):
            image = frame()
            draw_number(image, TABLE_HUD.balance, "843,000", skip=[hidden])
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance, hidden)
        image = frame()
        draw_number(image, TABLE_HUD.balance, "843,000", skip=[1, 2, 3])
        self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance)

    def test_a_balance_over_a_hundred_million(self) -> None:
        """过 1 亿后游戏写成「1.0345亿」：精确到 1 万。"""
        for text, balance in (("1.0345亿", 103_450_000), ("1.0016亿", 100_160_000), ("12.3456亿", 1_234_560_000),
                              ("1.5亿", 150_000_000), ("999.9999亿", 99_999_990_000)):
            image = frame()
            draw_number(image, TABLE_HUD.balance, text)
            self.assertEqual(DIGITS.read(image, TABLE_HUD).balance, balance, text)

    def test_a_balance_over_a_hundred_million_not_written_whole_is_not_read(self) -> None:
        """少读一个小数点，余额就大一万倍；少读一位，就小十倍。末尾是「亿」的，写不全就什么都不读，也不
        当整数读。"""
        for hidden in range(6):  # 五个数位，第六个是「亿」
            image = frame()
            draw_number(image, TABLE_HUD.balance, "1.0345亿", skip=[hidden])
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance, hidden)
        for text in ("10345亿", "1.03.45亿", ".0345亿", "1.亿", "1.03456亿", "12345.6亿"):
            image = frame()
            draw_number(image, TABLE_HUD.balance, text)
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance, text)
        for shift in (8, -8):
            image = frame()
            draw_number(image, TABLE_HUD.balance, "1.0345亿", shift=shift)
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance, shift)

    def test_only_a_small_dot_at_the_bottom_is_the_decimal_point(self) -> None:
        for text in ("1,0345亿", "1·0345亿"):
            image = frame()
            draw_number(image, TABLE_HUD.balance, text)
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance, text)

    def test_a_yi_in_one_piece(self) -> None:
        """「亿」的「亻」和「乙」只隔一列像素，连成一块的也认。"""
        image = frame()
        draw_number(image, TABLE_HUD.balance, "1.0345亿")
        lit = (image[:, :, 0] > 0).astype(np.uint8)
        count, _, stats, _ = cv2.connectedComponentsWithStats(lit, connectivity=8)
        (left, _, wide, _, _), (right, top, _, _, _) = sorted(stats[1:count].tolist())[-2:]
        image[top:top + 2, left + wide // 2:right + 2] = 255  # 从「亻」的竖到「乙」的顶上一横
        self.assertEqual(cv2.connectedComponentsWithStats((image[:, :, 0] > 0).astype(np.uint8))[0], count - 1)
        self.assertEqual(DIGITS.read(image, TABLE_HUD).balance, 103_450_000)

    def test_a_number_off_the_middle_is_not_the_stake(self) -> None:
        for shift, read in ((0, 100), (3, 100), (-3, 100), (8, None), (-8, None), (20, None)):
            image = frame()
            draw_number(image, TABLE_HUD.stake, "100", shift=shift)
            self.assertEqual(DIGITS.read(image, TABLE_HUD).stake, read, shift)
            self.assertEqual(DIGITS.stake_in(image, TABLE_HUD.stake), 100, shift)  # 座位仍会把它计入

    def test_the_panel(self) -> None:
        self.assertIsNone(DIGITS.read(drawn(), TABLE_HUD).panel)  # 未查看
        self.assertIs(DIGITS.read(drawn(), TABLE_HUD, panel=True).panel, False)
        opened = drawn(stake=10_000, panel_open=True)
        reading = DIGITS.read(opened, TABLE_HUD, panel=True)
        self.assertEqual((reading.panel, reading.stake), (True, 10_000))  # 倍率在它下面仍然可读
        # 升到一半（按钮还没出现）：未打开
        x1, y1, x2, y2 = TABLE_HUD.panel[3]
        opened[round(y1 * FRAME[1]):round(y2 * FRAME[1]), round(x1 * FRAME[0]):round(x2 * FRAME[0])] = 0
        self.assertIs(DIGITS.read(opened, TABLE_HUD, panel=True).panel, False)

    def test_the_real_table_at_its_own_size(self) -> None:
        """默认布局，在它被测量的尺寸的帧上。"""
        image = np.zeros((DEFAULT_HUD.frame_height, DEFAULT_HUD.frame_width, 3), np.uint8)
        Table(hud=DEFAULT_HUD, stake=50_000, balance=612_300, seats=[None, 1000], panel_open=True).draw(
            image, 0.0, dim=False)
        self.assertEqual(DIGITS.read(image, DEFAULT_HUD, panel=True),
                         Reading(stake=50_000, balance=612_300, seats=(None, 1000), panel=True))

    def test_digits_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "digits.json"
            path.write_text(json.dumps({"size": [8, 8], "templates": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                Digits.load(path)
        with self.assertRaises(ValueError):
            Digits([])
        blank = np.zeros((24, 16), np.float32)
        with self.assertRaises(ValueError):
            Digits([(YI, 1.0, blank)])  # 没有数字
        with self.assertRaises(ValueError):
            Digits([("7", 0.6, blank), ("万", 1.0, blank)])
        # 没有「亿」字的 digits.json（更早的）：过 1 亿的余额读不出，别的照读
        with tempfile.TemporaryDirectory() as directory:
            data = json.loads(DIGITS_FILE.read_text(encoding="utf-8"))
            data["templates"] = [entry for entry in data["templates"] if entry["digit"] != YI]
            path = Path(directory) / "digits.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            older = Digits.load(path)
        for text, balance in (("1.0345亿", None), ("843,000", 843_000)):
            image = frame()
            draw_number(image, TABLE_HUD.balance, text)
            self.assertEqual(older.read(image, TABLE_HUD).balance, balance, text)


class LayoutCase(unittest.TestCase):
    def test_the_stakes_of_the_wire_are_the_game_s(self) -> None:
        self.assertEqual(typing.get_args(StakeWire), STAKES)
        self.assertEqual(STAKES, tuple(sorted(STAKES)))

    def test_round_trip(self) -> None:
        self.assertEqual(hud_from_json(json.loads(json.dumps(DEFAULT_HUD.to_json()))), DEFAULT_HUD)
        self.assertEqual(hud_from_json(TABLE_HUD.to_json()), TABLE_HUD)

    def test_what_is_no_layout(self) -> None:
        good = DEFAULT_HUD.to_json()
        for change in ({"stake": [0.5, 0.5, 0.4, 0.6]}, {"stake": [0, 0, 1.2, 1]}, {"up": [1.5, 0.5]},
                       {"panel": good["panel"][:3]}, {"frame_width": 0}, {"seats": "x"}, {"balance": None},
                       {"seats": [good["seats"][0]] * 9}):
            self.assertIsNone(hud_from_json({**good, **change}), change)
        self.assertIsNone(hud_from_json({key: value for key, value in good.items() if key != "down"}))
        self.assertIsNone(hud_from_json([1, 2]))
        self.assertIsNotNone(hud_from_json({**good, "panel": [], "seats": []}))  # 没有面板，没有座位：允许

    def test_aspect(self) -> None:
        self.assertTrue(DEFAULT_HUD.aspect_matches(1280, 800))
        self.assertTrue(DEFAULT_HUD.aspect_matches(1920, 1200))
        self.assertFalse(DEFAULT_HUD.aspect_matches(1280, 592))
        self.assertFalse(DEFAULT_HUD.aspect_matches(0, 0))

    def test_hud_json_in_the_data_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = ConfigFiles(Path(directory))
            self.assertEqual(files.load_hud(), DEFAULT_HUD)
            (Path(directory) / "hud.json").write_text(json.dumps(TABLE_HUD.to_json()), encoding="utf-8")
            self.assertEqual(files.load_hud(), TABLE_HUD)
            (Path(directory) / "hud.json").write_text('{"stake": 3}', encoding="utf-8")
            self.assertEqual(files.load_hud(), DEFAULT_HUD)


class StateCase(unittest.TestCase):
    def test_a_stake_nobody_asked_for_takes_a_few_frames(self) -> None:
        state = HudState()
        for index in range(4):
            state.update(index / FPS, shows(100))
            self.assertIsNone(state.stake_at(index / FPS))
        state.update(4 / FPS, shows(100))
        self.assertEqual(state.stake_at(4 / FPS), 100)
        self.assertTrue(state.seen)

    def test_one_frame_that_shows_another_stake(self) -> None:
        """它不被采信，并且只要它显示在那里，倍率也不可信。"""
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.update(t + 0.03, shows(1000))
        self.assertEqual(state.stake, 100)
        self.assertIsNone(state.stake_at(t + 0.03))
        state.update(t + 0.06, shows(100))
        self.assertEqual(state.stake_at(t + 0.06), 100)
        # 连续五次：它现在就是倍率了（有人碰了平板）
        t = feed(state, t + 0.1, 5 / FPS, shows(1000))
        self.assertEqual(state.stake_at(t), 1000)

    def test_out_of_sight_it_goes_stale(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(1000))
        after = feed(state, t + 1 / FPS, 1.5, shows(None, None))
        self.assertFalse(state.seen)
        self.assertEqual(state.stake_at(after), 1000)  # 奖励遮住控件一会儿
        after = feed(state, after, 1.0, shows(None, None))
        self.assertIsNone(state.stake_at(after))
        self.assertEqual(state.stake, 1000)
        state.update(after + 0.03, shows(1000))  # 重新可见：对我们已知的倍率，一帧就够
        self.assertEqual(state.stake_at(after + 0.03), 1000)

    def test_after_a_tap_on_a_control(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.touched(t, 0.5)
        self.assertIsNone(state.stake)
        # 点击之后紧接着的帧仍显示旧倍率：不采信
        t = feed(state, t + 0.01, 0.2, shows(100))
        self.assertIsNone(state.stake)
        # 新的那个：两帧
        state.update(t + 0.03, shows(1000))
        self.assertIsNone(state.stake)
        state.update(t + 0.06, shows(1000))
        self.assertEqual(state.stake_at(t + 0.06), 1000)

    def test_a_tap_that_changed_nothing(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.touched(t, 0.5)
        before = feed(state, t + 0.01, 0.45, shows(100))
        self.assertIsNone(state.stake_at(before))
        after = feed(state, before + 1 / FPS, 0.15, shows(100))
        self.assertEqual(state.stake_at(after), 100)  # 它保持不变：点击有了足够时间之后再次已知

    def test_tapped_twice_before_it_was_read_again(self) -> None:
        """第一次点击之前那里显示的倍率，仍然是那个不能过早采信的。"""
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.touched(t, 0.5)
        state.touched(t + 0.1, 0.5)
        t = feed(state, t + 0.11, 0.3, shows(100))
        self.assertIsNone(state.stake)

    def test_forgotten(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.forget()
        self.assertIsNone(state.stake_at(t))
        state.update(t + 0.03, shows(100))
        self.assertIsNone(state.stake_at(t + 0.03))  # 从头重新读取
        t = feed(state, t + 0.06, 5 / FPS, shows(100))
        self.assertEqual(state.stake_at(t), 100)

    def test_who_else_is_at_the_table(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 1.0, shows())
        self.assertIsNone(state.others)  # 卡片下一秒钟没有数字：不足以说明没人
        self.assertIsNone(state.alone(t))
        t = feed(state, t + 1 / FPS, 1.2, shows())
        self.assertEqual(state.others, 0)
        self.assertIs(state.alone(t), True)
        # 有人坐下：稍后片刻就知道
        t = feed(state, t + 1 / FPS, 0.2, shows(seats=(None, 1000)))
        self.assertIs(state.alone(t), True)
        t = feed(state, t + 1 / FPS, 0.2, shows(seats=(None, 1000)))
        self.assertIs(state.alone(t), False)
        self.assertEqual((state.others, state.seat_stakes()), (1, [None, 1000]))
        # 一两帧没有数字不会让座位变空
        t = feed(state, t + 1 / FPS, 0.5, shows())
        self.assertEqual(state.others, 1)
        t = feed(state, t + 1 / FPS, 1.6, shows())
        self.assertEqual((state.others, state.seat_stakes()), (0, [None, None]))

    def test_somebody_there_from_the_start(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.4, shows(seats=(100, None)))
        self.assertEqual(state.others, 1)  # 另一个座位还不知道，但一个就够
        self.assertIs(state.alone(t), False)

    def test_a_seat_is_not_emptied_while_the_controls_are_out_of_sight(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(seats=(None, 100)))
        t = feed(state, t + 1 / FPS, 3.0, shows(None, None))  # 长时间的奖励：什么都读不到
        self.assertEqual(state.others, 1)
        t = feed(state, t + 1 / FPS, 1.0, shows(seats=(None, 100)))
        self.assertEqual(state.others, 1)

    def test_alone_is_not_known_right_after_the_controls_come_back(self) -> None:
        """奖励后面可能有人坐下了。"""
        state = HudState()
        t = feed(state, 0.0, 2.5, shows())
        self.assertIs(state.alone(t), True)
        t = feed(state, t + 1 / FPS, 1.0, shows(None, None))
        self.assertIsNone(state.alone(t))
        state.update(t + 0.03, shows())
        self.assertIsNone(state.alone(t + 0.03))
        t = feed(state, t + 0.06, 0.4, shows())
        self.assertIs(state.alone(t), True)

    def test_the_balance(self) -> None:
        state = HudState()
        state.update(0.0, shows(balance=843_000))
        self.assertIsNone(state.balance_at(0.0))  # 它的数字在滚动：一帧不算
        state.update(0.03, shows(balance=843_000))
        self.assertEqual(state.balance_at(0.03), 843_000)
        state.update(0.06, shows(balance=843_900))
        self.assertEqual(state.balance_at(0.06), 843_000)
        state.update(0.09, shows(balance=843_900))
        self.assertEqual(state.balance_at(0.09), 843_900)
        self.assertIsNone(state.balance_at(100.0))  # 读到太久之前，无法说明我们能负担什么

    def test_a_balance_with_fewer_digits_has_to_stay(self) -> None:
        """被遮住一半的数字，远比十分之九的金币一下子消失更可能。"""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(balance=843_000))
        t = feed(state, t + 1 / FPS, 1.0, shows(balance=8_430))
        self.assertEqual(state.balance, 843_000)
        t = feed(state, t + 1 / FPS, 0.2, shows(balance=843_100))
        self.assertEqual(state.balance, 843_100)
        t = feed(state, t + 1 / FPS, 1.7, shows(balance=99_900))  # 现在确实更少了
        self.assertEqual(state.balance, 99_900)

    def test_a_shorter_balance_after_nothing_was_read_for_a_while(self) -> None:
        """读不出余额的那段时间说明不了它一直更短：之后读到的更短的数，要从头再站 1.5 秒。"""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(balance=99_836_200))
        state.update(t + 0.1, shows(balance=0))  # 一帧更短的
        t = feed(state, t + 0.2, 60.0, shows(balance=None))  # 一分钟读不出
        t = feed(state, t + 1 / FPS, 0.1, shows(balance=0))  # 又是几帧更短的
        self.assertEqual(state.balance, 99_836_200)
        t = feed(state, t + 1 / FPS, 1.6, shows(balance=0))
        self.assertEqual(state.balance, 0)

    def test_a_moment_with_nothing_read_does_not_start_it_again(self) -> None:
        """飘过的金币挡住余额的那几帧，不让更短的数从头算。"""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(balance=843_000))
        t = feed(state, t + 1 / FPS, 0.9, shows(balance=99_900))
        t = feed(state, t + 1 / FPS, 0.3, shows(balance=None))
        t = feed(state, t + 1 / FPS, 0.5, shows(balance=99_900))
        self.assertEqual(state.balance, 99_900)

    def test_over_a_hundred_million_and_back(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(balance=99_836_200))
        t = feed(state, t + 1 / FPS, 0.1, shows(balance=100_160_000))  # 「1.0016亿」：多了一位，两帧就算
        self.assertEqual(state.balance, 100_160_000)
        t = feed(state, t + 1 / FPS, 1.0, shows(balance=99_996_200))
        self.assertEqual(state.balance, 100_160_000)  # 少了一位：要站 1.5 秒
        t = feed(state, t + 1 / FPS, 0.6, shows(balance=99_996_200))
        self.assertEqual(state.balance, 99_996_200)

    def test_while_the_balance_cannot_be_read_every_tap_counts(self) -> None:
        """余额读不出来（点得快时数字一直在变）：确认之后点出去的都按扣了钱算。"""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(10_000, balance=520_000))
        for index in range(13):
            state.spend(t + 0.1 * (index + 1), 10_000)
        state.spend(t + 1.5, None)  # 倍率不知道的不记
        later = feed(state, t + 1 / FPS, 2.0, shows(10_000, balance=None))
        self.assertEqual((state.balance_at(later), state.balance_left(later)), (520_000, 390_000))
        self.assertIsNone(state.balance_left(later + 100.0))  # 太久之前确认的：说明不了押得起多少

    def test_the_same_balance_again_keeps_the_last_half_second_of_taps(self) -> None:
        """画面上还是原来的数：半秒以内点出去的多半还没扣在画面上，照样算；更早的要是扣了钱早该扣了，算没扣钱的下。"""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(10_000, balance=520_000))
        state.spend(t + 0.01, 10_000)
        t2 = feed(state, t + 0.05, 0.3, shows(10_000, balance=520_000))
        self.assertEqual(state.balance_left(t2), 510_000)
        t3 = feed(state, t2 + 1 / FPS, 0.4, shows(10_000, balance=520_000))  # 点出去已经半秒多了，数还没变
        self.assertEqual(state.balance_left(t3), 520_000)

    def test_a_balance_that_went_down_settles_the_oldest_taps(self) -> None:
        """数变少了多少，就按先后对掉单子上最早的那么多下；后面的照样算没扣。"""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(10_000, balance=520_000))
        for index in range(3):
            state.spend(t + 0.01 * (index + 1), 10_000)
        t = feed(state, t + 0.05, 0.1, shows(10_000, balance=510_000))  # 扣了第一下
        self.assertEqual(state.balance_left(t), 490_000)
        t = feed(state, t + 1 / FPS, 0.1, shows(10_000, balance=490_000))  # 又扣了两下
        self.assertEqual(state.balance_left(t), 490_000)
        state.spend(t + 0.01, 10_000)
        t = feed(state, t + 0.05, 0.1, shows(10_000, balance=1_490_000))  # 赢了钱：对不上，半秒内点的照样记着
        self.assertEqual(state.balance_left(t), 1_480_000)

    def test_taps_not_yet_on_the_screen_are_still_counted(self) -> None:
        """余额读得出，画面却晚一点才扣（点击线程、按下、游戏和画面都有延迟）：点完之后的几帧还是原来的数，会被
        重新确认，可刚点出去的还没扣在里面。审查时的模拟：余额 100 万、按 10 万点、余额规则 10 倍（在用时留到
        80 万），应该点 3 下就退档；以前画面晚 0.15 s 点 6 下，晚 0.4 s 点 9 下。"""
        rules = {"low": 1000, "boss": 100_000, "bankroll": 10}
        for lag in (0.0, 0.15, 0.3, 0.45):
            with self.subTest(lag=lag):
                state = HudState()
                taps: list[float] = []

                def shown(t: float) -> int:  # 画面上的余额：lag 以前发出的点击都扣了
                    return 1_000_000 - 100_000 * sum(1 for at in taps if at <= t - lag)

                now = feed(state, 0.0, 2.5, shows(100_000, balance=1_000_000))
                for _ in range(120):  # 4 秒，每帧看一次，每 0.1 s 最多点一下
                    now += 1 / FPS
                    state.update(now, shows(100_000, balance=shown(now)))
                    if taps and now - taps[-1] < 0.1 - 1e-9:
                        continue
                    if wanted(state, now, boss_up=True, **rules)[0] == 100_000:
                        state.spend(now, 100_000)
                        taps.append(now)
                self.assertEqual(len(taps), 3)

    def test_a_tap_while_the_stake_is_not_known_yet_holds_the_one_shown(self) -> None:
        """还没采信任何倍率（刚连上、换了桌）时就点了控件：画面上正显示、还没采信的那一档也要扣住。不然画面晚一点
        才跟上时，那一档两帧就被当真了（点过控件后只要 2 帧）。"""
        state = HudState()
        state.update(0.0, shows(1000))  # 只读到一帧：还没采信
        state.touched(0.05, 0.54)
        t = feed(state, 0.1, 0.4, shows(1000))  # 画面还没跟上
        self.assertIsNone(state.stake_at(t))
        t = feed(state, t + 1 / FPS, 0.1, shows(200_000))
        self.assertEqual(state.stake_at(t), 200_000)

    def test_taps_long_before_are_not_kept(self) -> None:
        """余额一直读不出来时，单子只留最近 _BALANCE_FRESH_S 的：更早的反正已经不作数。"""
        state = HudState()
        for index in range(3000):
            state.spend(index * 0.1, 100)
        self.assertLessEqual(len(state._spent), 601)

    def test_reset(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 2.5, shows(1000, seats=(100, None)))
        state.reset()
        self.assertEqual((state.stake, state.balance, state.others, state.seen, state.alone(t)),
                         (None, None, None, False, None))
        state.update(t, shows())
        self.assertIsNone(state.others)  # 座位又在了，并且未知

    def test_a_layout_without_seats_looks_for_nobody(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(seats=()))
        self.assertEqual((state.others, state.alone(t), state.seat_stakes()), (0, True, []))


class RuleCase(unittest.TestCase):
    def test_what_the_balance_allows(self) -> None:
        self.assertEqual(affordable(1000, 100, 843_000, 500), 1000)
        self.assertEqual(affordable(1000, 100, 499_999, 500), 100)
        self.assertEqual(affordable(1000, 100, None, 500), 100)
        self.assertEqual(affordable(200_000, 100, 6_000_000, 500), 10_000)  # 它允许的最高档，而不是最高档
        self.assertEqual(affordable(200_000, 1000, 100, 500), 1000)  # 绝不低于低倍率
        self.assertEqual(affordable(100, 100, 10**9, 500), 100)

    def test_a_stake_in_use_is_kept_a_little_longer(self) -> None:
        self.assertEqual(affordable(1000, 100, 450_000, 500, have=1000), 1000)
        self.assertEqual(affordable(1000, 100, 450_000, 500, have=100), 100)
        self.assertEqual(affordable(1000, 100, 399_999, 500, have=1000), 100)

    def test_the_default_share(self) -> None:
        """默认的倍数（约半个凯利）：170 万起押 1,000，1700 万起押 1 万；在用的一档掉到八成才退。"""
        share = WhackConfig().stake_bankroll
        self.assertEqual([affordable(200_000, 100, balance, share)
                          for balance in (1_699_999, 1_700_000, 16_999_999, 17_000_000)], [100, 1000, 1000, 10_000])
        self.assertEqual(affordable(200_000, 100, 30_000_000, share), 10_000)  # 3000 万也只押 1 万：5 万档要 8500 万
        self.assertEqual(affordable(1000, 100, 1_360_000, share, have=1000), 1000)
        self.assertEqual(affordable(1000, 100, 1_359_999, share, have=1000), 100)

    def ready(self, reading: Reading, seconds: float = 2.5) -> tuple[HudState, float]:
        state = HudState()
        return state, feed(state, 0.0, seconds, reading)

    def test_the_stake_to_play_at(self) -> None:
        rules = {"low": 100, "boss": 1000, "bankroll": 500}
        state, t = self.ready(shows())
        self.assertEqual(wanted(state, t, boss_up=False, **rules), (100, QUIET))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (1000, BOSS))
        state, t = self.ready(shows(seats=(None, 100)))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, OTHERS))
        state, t = self.ready(shows(), seconds=1.0)  # 座位还不知道
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, UNSURE))
        state, t = self.ready(shows(balance=300_000))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, POOR))
        state, t = self.ready(shows(balance=None))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, POOR))
        # 大怪倍率不高于低倍率：没有可提高的，也没有缺少的
        state, t = self.ready(shows(balance=None))
        self.assertEqual(wanted(state, t, boss_up=True, low=1000, boss=1000, bankroll=500), (1000, BOSS))

    def test_the_stake_to_play_at_counts_the_taps_since_the_balance_was_read(self) -> None:
        """确认的余额够、之后点出去的让它不够了：按不够算（已经在用的那档留到八成，再往下就退）。"""
        rules = {"low": 100, "boss": 1000, "bankroll": 500}
        state, t = self.ready(shows(stake=1000, balance=520_000))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (1000, BOSS))
        for index in range(119):
            state.spend(t + 0.01 * (index + 1), 1000)
        self.assertEqual(wanted(state, t + 2.0, boss_up=True, **rules), (1000, BOSS))  # 401,000：还在八成以上
        state.spend(t + 1.5, 1000)
        state.spend(t + 1.6, 1000)
        self.assertEqual(wanted(state, t + 2.0, boss_up=True, **rules), (100, POOR))  # 399,000：不够了
        self.assertEqual(wanted(state, t + 2.0, boss_up=False, dragon=1000, **rules), (100, DRAGON))

    def test_what_may_be_tapped(self) -> None:
        self.assertEqual(tappable(None, 100, 100), NOTHING)  # 未读取：不点击
        self.assertEqual(tappable(100, 100, 100), ALL)
        self.assertEqual(tappable(100, 1000, 100), ALL)  # 大怪倍率正在设置期间仍然便宜
        self.assertEqual(tappable(1000, 1000, 100), BOSSES)
        self.assertEqual(tappable(1000, 100, 100), NOTHING)  # 比想要的贵：等到它被调低
        self.assertEqual(tappable(10_000, 1000, 100), NOTHING)
        self.assertEqual(tappable(1000, 10_000, 100), BOSSES)  # 正在上升
        self.assertEqual(tappable(100, 1000, 1000), ALL)  # 比低倍率便宜

    def test_the_dragon_head_has_its_own_stake(self) -> None:
        """龙头在场：用它的倍率，先于别的规则，不看桌上有没有别人、有没有别的大怪。"""
        rules = {"low": 1000, "boss": 10_000, "bankroll": 500}
        state, t = self.ready(shows(stake=1000, balance=50_000_000))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (10_000, BOSS))
        self.assertEqual(wanted(state, t, boss_up=True, dragon=100, **rules), (100, DRAGON))  # 比低倍率还低也行
        self.assertEqual(wanted(state, t, boss_up=False, dragon=1000, **rules), (1000, DRAGON))
        self.assertEqual(wanted(state, t, boss_up=False, dragon=50_000, **rules), (50_000, DRAGON))
        state, t = self.ready(shows(stake=1000, balance=50_000_000, seats=(None, 100)))
        self.assertEqual(wanted(state, t, boss_up=True, dragon=100, **rules), (100, DRAGON))  # 桌上有别人
        self.assertEqual(wanted(state, t, boss_up=True, dragon=50_000, **rules), (50_000, DRAGON))
        state, t = self.ready(shows(stake=1000), seconds=1.0)  # 座位还不知道
        self.assertEqual(wanted(state, t, boss_up=False, dragon=100, **rules), (100, DRAGON))
        # 比低倍率高的龙头倍率和大怪的一样要余额够（倍率的 bankroll 倍），不够就退到够得着的一档，直到低倍率
        state, t = self.ready(shows(stake=1000, balance=6_000_000))
        self.assertEqual(wanted(state, t, boss_up=False, dragon=50_000, **rules), (10_000, DRAGON))
        state, t = self.ready(shows(stake=1000, balance=300_000))
        self.assertEqual(wanted(state, t, boss_up=False, dragon=50_000, **rules), (1000, DRAGON))
        state, t = self.ready(shows(stake=1000, balance=None))
        self.assertEqual(wanted(state, t, boss_up=False, dragon=50_000, **rules), (1000, DRAGON))
        self.assertEqual(wanted(state, t, boss_up=False, dragon=100, **rules), (100, DRAGON))  # 往低调不看余额

    def test_the_dragon_head_is_not_tapped_above_its_stake(self) -> None:
        """龙头在场（only）：游戏里的倍率比它的高就什么都不点，哪怕不高于低倍率；不高于它的照常。"""
        self.assertEqual(tappable(1000, 100, 1000), ALL)  # 平时：不高于低倍率就都点
        self.assertEqual(tappable(1000, 100, 1000, only=True), NOTHING)  # 龙头要 100：先等调下来
        self.assertEqual(tappable(100, 100, 1000, only=True), ALL)
        self.assertEqual(tappable(100, 100, 100, only=True), ALL)
        self.assertEqual(tappable(1000, 10_000, 100, only=True), BOSSES)  # 正在往上调：龙头的槽位也是小于 0 的
        self.assertEqual(tappable(10_000, 10_000, 100, only=True), BOSSES)
        self.assertEqual(tappable(50_000, 10_000, 100, only=True), NOTHING)
        self.assertEqual(tappable(None, 100, 100, only=True), NOTHING)


class ConfigCase(unittest.TestCase):
    def test_defaults(self) -> None:
        config = WhackConfig()
        self.assertEqual((config.stake_auto, config.stake_low, config.stake_boss, config.stake_bankroll, config.stake_method),
                         (False, 100, 1000, 1700, "arrows"))
        self.assertIsNone(config_problem(config))
        self.assertEqual(STAKE_METHODS, ("arrows", "panel"))

    def test_stakes_that_do_not_go_together(self) -> None:
        self.assertIsNotNone(stake_problem(WhackConfig(stake_low=1000, stake_boss=100)))
        self.assertIsNotNone(stake_problem(WhackConfig(stake_low=150)))
        self.assertIsNone(stake_problem(WhackConfig(stake_low=1000, stake_boss=1000)))

    def test_the_dragon_stake_is_any_stake_of_the_game(self) -> None:
        """打龙头的倍率默认 100；它和另外两个谁高谁低都行，只要是游戏里有的一档。"""
        self.assertEqual((WhackConfig().stake_dragon, WhackConfig().max_clicks_per_dragon), (100, 300))
        self.assertIsNone(stake_problem(WhackConfig(stake_low=1000, stake_boss=10_000, stake_dragon=100)))
        self.assertIsNone(stake_problem(WhackConfig(stake_low=100, stake_boss=1000, stake_dragon=200_000)))
        self.assertIsNotNone(stake_problem(WhackConfig(stake_dragon=150)))
        read = config_from_json({"stake_dragon": 10_000, "max_clicks_per_dragon": 120})
        self.assertEqual((read.stake_dragon, read.max_clicks_per_dragon), (10_000, 120))
        for bad in (150, True, "100", None):
            with self.subTest(stake=bad):
                self.assertEqual(config_from_json({"stake_dragon": bad}).stake_dragon, 100)
        self.assertEqual(config_from_json({"max_clicks_per_dragon": 0}).max_clicks_per_dragon, 300)

    def test_read_back(self) -> None:
        saved = WhackConfig(stake_auto=True, stake_low=1000, stake_boss=50_000, stake_dragon=10_000, stake_bankroll=200,
                            stake_method="panel", max_clicks_per_dragon=40)
        self.assertEqual(config_from_json(json.loads(json.dumps(saved.to_json()))), saved)

    def test_what_a_file_may_not_say(self) -> None:
        default = WhackConfig()
        read = config_from_json({"stake_auto": "yes", "stake_low": 150, "stake_boss": True, "stake_bankroll": 1,
                                 "stake_method": "magic"})
        self.assertEqual(read, default)
        # 各自是一个倍率，但大怪的那个低于通常的那个：两者保持原样
        read = config_from_json({"stake_low": 10_000, "stake_boss": 1000, "stake_auto": True})
        self.assertEqual((read.stake_low, read.stake_boss, read.stake_auto), (100, 1000, True))


if __name__ == "__main__":
    unittest.main()
