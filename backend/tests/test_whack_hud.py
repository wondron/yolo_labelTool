"""倍率、余额 and the other players read off the game's own controls (app.services.whack.hud): the reader on
controls drawn as the game draws them, what is made of the readings frame after frame, and the rules that say
which stake to play at and what may be tapped at it."""

from __future__ import annotations

import json
import logging
import tempfile
import typing
import unittest
from pathlib import Path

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
    NOTHING,
    OTHERS,
    POOR,
    QUIET,
    STAKES,
    UNSURE,
    Digits,
    HudState,
    Reading,
    affordable,
    hud_from_json,
    tappable,
    wanted,
)
from tests.whack_support import FRAME, TABLE_HUD, Table, draw_number

logging.disable(logging.ERROR)  # the files refused here are logged on purpose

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
    """reading in every frame from start for `seconds`: when the last of them came."""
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
        # no balance written, nobody in the seats: the stake is still read
        self.assertEqual(DIGITS.read(drawn(stake=1000, balance=None), TABLE_HUD),
                         Reading(stake=1000, balance=None, seats=(None, None)))
        noise = np.random.default_rng(7).integers(0, 256, (FRAME[1], FRAME[0], 3), dtype=np.uint8)
        self.assertEqual(DIGITS.read(noise, TABLE_HUD, panel=True),
                         Reading(stake=None, balance=None, seats=(None, None), panel=False))

    def test_a_dim_screen_shows_nothing(self) -> None:
        """Under a boss's reward the screen is dark and its controls are dead: nothing is read then."""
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
        """「1,000」 with a zero hidden looks like 「100」: read loosely it is, read as the stake it is nothing."""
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
        """The coins a kill pays fly into the balance with their amount written across it."""
        for hidden in range(6):
            image = frame()
            draw_number(image, TABLE_HUD.balance, "843,000", skip=[hidden])
            self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance, hidden)
        image = frame()
        draw_number(image, TABLE_HUD.balance, "843,000", skip=[1, 2, 3])
        self.assertIsNone(DIGITS.read(image, TABLE_HUD).balance)

    def test_a_number_off_the_middle_is_not_the_stake(self) -> None:
        for shift, read in ((0, 100), (3, 100), (-3, 100), (8, None), (-8, None), (20, None)):
            image = frame()
            draw_number(image, TABLE_HUD.stake, "100", shift=shift)
            self.assertEqual(DIGITS.read(image, TABLE_HUD).stake, read, shift)
            self.assertEqual(DIGITS.stake_in(image, TABLE_HUD.stake), 100, shift)  # a seat would still count it

    def test_the_panel(self) -> None:
        self.assertIsNone(DIGITS.read(drawn(), TABLE_HUD).panel)  # not looked at
        self.assertIs(DIGITS.read(drawn(), TABLE_HUD, panel=True).panel, False)
        opened = drawn(stake=10_000, panel_open=True)
        reading = DIGITS.read(opened, TABLE_HUD, panel=True)
        self.assertEqual((reading.panel, reading.stake), (True, 10_000))  # the stake stays readable under it
        # half way up (a button not there yet): not open
        x1, y1, x2, y2 = TABLE_HUD.panel[3]
        opened[round(y1 * FRAME[1]):round(y2 * FRAME[1]), round(x1 * FRAME[0]):round(x2 * FRAME[0])] = 0
        self.assertIs(DIGITS.read(opened, TABLE_HUD, panel=True).panel, False)

    def test_the_real_table_at_its_own_size(self) -> None:
        """The default layout, on a frame of the size it was measured on."""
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
        self.assertIsNotNone(hud_from_json({**good, "panel": [], "seats": []}))  # no panel, no seats: allowed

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
        """It is not believed, and while it stands there the stake is not gone by either."""
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.update(t + 0.03, shows(1000))
        self.assertEqual(state.stake, 100)
        self.assertIsNone(state.stake_at(t + 0.03))
        state.update(t + 0.06, shows(100))
        self.assertEqual(state.stake_at(t + 0.06), 100)
        # five in a row: it is the stake now (somebody touched the tablet)
        t = feed(state, t + 0.1, 5 / FPS, shows(1000))
        self.assertEqual(state.stake_at(t), 1000)

    def test_out_of_sight_it_goes_stale(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(1000))
        after = feed(state, t + 1 / FPS, 1.5, shows(None, None))
        self.assertFalse(state.seen)
        self.assertEqual(state.stake_at(after), 1000)  # a reward covers the controls for a moment
        after = feed(state, after, 1.0, shows(None, None))
        self.assertIsNone(state.stake_at(after))
        self.assertEqual(state.stake, 1000)
        state.update(after + 0.03, shows(1000))  # back in sight: one frame is enough for the stake we knew
        self.assertEqual(state.stake_at(after + 0.03), 1000)

    def test_after_a_tap_on_a_control(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(100))
        state.touched(t, 0.5)
        self.assertIsNone(state.stake)
        # the frames right after the tap still show the old stake: not believed
        t = feed(state, t + 0.01, 0.2, shows(100))
        self.assertIsNone(state.stake)
        # the new one: two frames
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
        self.assertEqual(state.stake_at(after), 100)  # it stayed: known again once the tap has had its time

    def test_tapped_twice_before_it_was_read_again(self) -> None:
        """The stake that stood there before the first tap is still the one not to believe too early."""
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
        self.assertIsNone(state.stake_at(t + 0.03))  # read again from the start
        t = feed(state, t + 0.06, 5 / FPS, shows(100))
        self.assertEqual(state.stake_at(t), 100)

    def test_who_else_is_at_the_table(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 1.0, shows())
        self.assertIsNone(state.others)  # no number under a card for a second: not long enough to say nobody
        self.assertIsNone(state.alone(t))
        t = feed(state, t + 1 / FPS, 1.2, shows())
        self.assertEqual(state.others, 0)
        self.assertIs(state.alone(t), True)
        # somebody sits down: known a moment later
        t = feed(state, t + 1 / FPS, 0.2, shows(seats=(None, 1000)))
        self.assertIs(state.alone(t), True)
        t = feed(state, t + 1 / FPS, 0.2, shows(seats=(None, 1000)))
        self.assertIs(state.alone(t), False)
        self.assertEqual((state.others, state.seat_stakes()), (1, [None, 1000]))
        # a frame or two without the number does not empty the seat
        t = feed(state, t + 1 / FPS, 0.5, shows())
        self.assertEqual(state.others, 1)
        t = feed(state, t + 1 / FPS, 1.6, shows())
        self.assertEqual((state.others, state.seat_stakes()), (0, [None, None]))

    def test_somebody_there_from_the_start(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.4, shows(seats=(100, None)))
        self.assertEqual(state.others, 1)  # the other seat is not known yet, but one is enough
        self.assertIs(state.alone(t), False)

    def test_a_seat_is_not_emptied_while_the_controls_are_out_of_sight(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(seats=(None, 100)))
        t = feed(state, t + 1 / FPS, 3.0, shows(None, None))  # a long reward: nothing can be read
        self.assertEqual(state.others, 1)
        t = feed(state, t + 1 / FPS, 1.0, shows(seats=(None, 100)))
        self.assertEqual(state.others, 1)

    def test_alone_is_not_known_right_after_the_controls_come_back(self) -> None:
        """Somebody may have sat down behind a reward."""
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
        self.assertIsNone(state.balance_at(0.0))  # its digits roll: one frame is not it
        state.update(0.03, shows(balance=843_000))
        self.assertEqual(state.balance_at(0.03), 843_000)
        state.update(0.06, shows(balance=843_900))
        self.assertEqual(state.balance_at(0.06), 843_000)
        state.update(0.09, shows(balance=843_900))
        self.assertEqual(state.balance_at(0.09), 843_900)
        self.assertIsNone(state.balance_at(100.0))  # read too long ago to say what we can afford

    def test_a_balance_with_fewer_digits_has_to_stay(self) -> None:
        """A number half covered is far more likely than nine tenths of the coins gone at once."""
        state = HudState()
        t = feed(state, 0.0, 0.2, shows(balance=843_000))
        t = feed(state, t + 1 / FPS, 1.0, shows(balance=8_430))
        self.assertEqual(state.balance, 843_000)
        t = feed(state, t + 1 / FPS, 0.2, shows(balance=843_100))
        self.assertEqual(state.balance, 843_100)
        t = feed(state, t + 1 / FPS, 1.7, shows(balance=99_900))  # really less now
        self.assertEqual(state.balance, 99_900)

    def test_reset(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 2.5, shows(1000, seats=(100, None)))
        state.reset()
        self.assertEqual((state.stake, state.balance, state.others, state.seen, state.alone(t)),
                         (None, None, None, False, None))
        state.update(t, shows())
        self.assertIsNone(state.others)  # the seats are there again, and not known

    def test_a_layout_without_seats_looks_for_nobody(self) -> None:
        state = HudState()
        t = feed(state, 0.0, 0.5, shows(seats=()))
        self.assertEqual((state.others, state.alone(t), state.seat_stakes()), (0, True, []))


class RuleCase(unittest.TestCase):
    def test_what_the_balance_allows(self) -> None:
        self.assertEqual(affordable(1000, 100, 843_000, 500), 1000)
        self.assertEqual(affordable(1000, 100, 499_999, 500), 100)
        self.assertEqual(affordable(1000, 100, None, 500), 100)
        self.assertEqual(affordable(200_000, 100, 6_000_000, 500), 10_000)  # the highest it allows, not the highest
        self.assertEqual(affordable(200_000, 1000, 100, 500), 1000)  # never below the low stake
        self.assertEqual(affordable(100, 100, 10**9, 500), 100)

    def test_a_stake_in_use_is_kept_a_little_longer(self) -> None:
        self.assertEqual(affordable(1000, 100, 450_000, 500, have=1000), 1000)
        self.assertEqual(affordable(1000, 100, 450_000, 500, have=100), 100)
        self.assertEqual(affordable(1000, 100, 399_999, 500, have=1000), 100)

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
        state, t = self.ready(shows(), seconds=1.0)  # the seats are not known yet
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, UNSURE))
        state, t = self.ready(shows(balance=300_000))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, POOR))
        state, t = self.ready(shows(balance=None))
        self.assertEqual(wanted(state, t, boss_up=True, **rules), (100, POOR))
        # the boss stake no higher than the low one: nothing to raise, and nothing missing
        state, t = self.ready(shows(balance=None))
        self.assertEqual(wanted(state, t, boss_up=True, low=1000, boss=1000, bankroll=500), (1000, BOSS))

    def test_what_may_be_tapped(self) -> None:
        self.assertEqual(tappable(None, 100, 100), NOTHING)  # not read: no tap
        self.assertEqual(tappable(100, 100, 100), ALL)
        self.assertEqual(tappable(100, 1000, 100), ALL)  # still cheap while the boss stake is being set
        self.assertEqual(tappable(1000, 1000, 100), BOSSES)
        self.assertEqual(tappable(1000, 100, 100), NOTHING)  # dearer than wanted: wait until it is lowered
        self.assertEqual(tappable(10_000, 1000, 100), NOTHING)
        self.assertEqual(tappable(1000, 10_000, 100), BOSSES)  # on the way up
        self.assertEqual(tappable(100, 1000, 1000), ALL)  # cheaper than the low stake


class ConfigCase(unittest.TestCase):
    def test_defaults(self) -> None:
        config = WhackConfig()
        self.assertEqual((config.stake_auto, config.stake_low, config.stake_boss, config.stake_bankroll, config.stake_method),
                         (False, 100, 1000, 500, "arrows"))
        self.assertIsNone(config_problem(config))
        self.assertEqual(STAKE_METHODS, ("arrows", "panel"))

    def test_stakes_that_do_not_go_together(self) -> None:
        self.assertIsNotNone(stake_problem(WhackConfig(stake_low=1000, stake_boss=100)))
        self.assertIsNotNone(stake_problem(WhackConfig(stake_low=150)))
        self.assertIsNone(stake_problem(WhackConfig(stake_low=1000, stake_boss=1000)))

    def test_read_back(self) -> None:
        saved = WhackConfig(stake_auto=True, stake_low=1000, stake_boss=50_000, stake_bankroll=200, stake_method="panel")
        self.assertEqual(config_from_json(json.loads(json.dumps(saved.to_json()))), saved)

    def test_what_a_file_may_not_say(self) -> None:
        default = WhackConfig()
        read = config_from_json({"stake_auto": "yes", "stake_low": 150, "stake_boss": True, "stake_bankroll": 1,
                                 "stake_method": "magic"})
        self.assertEqual(read, default)
        # each a stake, but the boss one below the usual one: both as they were
        read = config_from_json({"stake_low": 10_000, "stake_boss": 1000, "stake_auto": True})
        self.assertEqual((read.stake_low, read.stake_boss, read.stake_auto), (100, 1000, True))


if __name__ == "__main__":
    unittest.main()
