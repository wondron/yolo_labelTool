"""自动倍率 end to end: the real engine plays a game in memory that has the game's own controls (the stake
with its arrows and its panel, the balance, the other players' seats: tests.whack_support.Table), through the
same HTTP the page uses. What a tap cost is taken from the game, not from what the engine believes."""

from __future__ import annotations

import dataclasses
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from app.services.whack.hud import DEFAULT_HUD
from app.services.whack.store import WhackStore
from tests.test_whack_api import WhackCase
from tests.test_whack_store import INFO, click, settled
from tests.whack_support import (
    BEAR,
    DOG,
    FAST_CONFIG,
    FRAME,
    LION,
    MOLE,
    MOUSE,
    NAMES,
    TABLE_HUD,
    FakeGame,
    Spawn,
    Table,
)

LONG = 12.0  # seconds an animal stays up when the test says when it is over


class StakeCase(WhackCase):
    def game(self, script: list[Spawn], **table) -> FakeGame:
        """A game with the controls of TABLE_HUD, which the engine is told to read."""
        self.engine.hud = TABLE_HUD
        return FakeGame(script=sorted(script, key=lambda spawn: spawn.at), size=FRAME, table=Table(**table))

    def auto(self, **changes) -> None:
        """自动倍率 on, with lifetimes that fit the animals the tests keep up for long."""
        lifetimes = {**FAST_CONFIG["class_life_ms"],
                     **{NAMES[class_id]: int(LONG * 1000) for class_id in (MOUSE, BEAR, LION)}}
        response = self.client.put("/api/whack/config", json={**FAST_CONFIG, "class_life_ms": lifetimes,
                                                              "stake_auto": True, **changes})
        self.assertEqual(response.status_code, 200, response.text)

    def begin(self) -> int:
        started = self.client.post("/api/whack/start")
        self.assertEqual(started.status_code, 200, started.text)
        return started.json()["session"]["id"]

    def settle(self, game: FakeGame, timeout: float = 25.0) -> dict:
        """The game played out and every animal's outcome known."""
        return self.wait_for(lambda status: game.over and status["loop"]["pending"] == 0
                             and all(slot["state"] in ("empty", "cooldown") for slot in status["slots"]),
                             timeout=timeout)

    def stake(self) -> dict:
        return self.status()["stake"]


class AutoCase(StakeCase):
    def test_a_boss_alone_is_played_at_the_boss_stake(self) -> None:
        game = self.game([
            Spawn(0.4, 0, MOUSE, 3),
            Spawn(2.6, -3, BEAR, 12, lifetime=LONG),  # alone at the table by then: the seats took 2 s to say so
            Spawn(2.8, 9, DOG, 999, lifetime=2.5),  # a small one up beside the boss: never at the boss stake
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
        self.assertEqual(set(small), {100})  # what the game charged, not what we believed
        self.assertEqual(len(boss), 12)
        self.assertEqual(boss, sorted(boss))  # at the low stake until the boss stake was set, then at that
        self.assertGreaterEqual(boss.count(1000), 4)
        self.assertEqual(sorted((kill.class_id, kill.taps) for kill in game.kills), [(MOUSE, 3), (MOLE, 2), (BEAR, 12)])
        self.assertEqual((status["stake"]["why"], status["stake"]["taps"], status["stake"]["others"],
                          status["stake"]["balance"], status["stake"]["changes"], status["stake"]["error"]),
                         ("quiet", "all", 0, 843_000, 2, None))
        log = [(entry["origin"], entry["method"], entry["before"], entry["target"], entry["after"], entry["status"],
                entry["taps"]) for entry in reversed(status["stake"]["log"])]
        self.assertEqual(log, [("auto", "arrows", 100, 1000, 1000, "done", 1),
                               ("auto", "arrows", 1000, 100, 100, "done", 1)])

        # every tap on record with what it cost and what we had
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
        self.assertEqual({class_id for class_id, _ in after}, {BEAR, MOUSE})  # both again, at the low stake
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {100})
        # they leave: once the seat has been empty for a while, back to the boss stake
        game.table.seats[1] = None
        self.wait_for(lambda status: status["stake"]["current"] == 1000 and status["stake"]["sure"])
        self.assertEqual(game.table.taps, ["up", "down", "up"])
        self.assertEqual({stake for class_id, stake in game.costs if class_id == MOUSE}, {100})

    def test_a_reward_does_not_lower_the_stake_while_another_boss_is_up(self) -> None:
        """Behind a reward nobody can tell who is at the table. That is no reason to go down and up again."""
        game = self.game([Spawn(2.6, -2, BEAR, 8, lifetime=LONG), Spawn(2.6, -4, LION, 999, lifetime=LONG)])
        self.auto()
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: any(kill.class_id == BEAR for kill in game.kills))
        self.assertEqual(game.table.stake, 1000)
        since = len(game.costs)
        # its reward comes and goes (the controls are dim meanwhile), and the lion is tapped on at the boss stake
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
        game.table.hidden = False  # the controls show again: it is read, and the taps begin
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
        self.assertEqual(len(game.taps), taps)  # and nothing more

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
        self.assertEqual({class_id for class_id, _ in game.costs[since:]}, {BEAR, MOUSE})  # tapping goes on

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
        game = self.game([Spawn(2.6, -3, BEAR, 999, lifetime=LONG)], balance=300_000)
        self.auto(stake_boss=10_000, stake_bankroll=30)
        self.connect(game)
        self.begin()
        self.wait_for(lambda status: status["stake"]["current"] == 10_000 and status["stake"]["taps"] == "bosses")
        self.assertEqual(game.table.taps, ["up", "up"])

    def test_arrows_that_do_nothing(self) -> None:
        """The stake stays high, so nothing is tapped, and the page is told why."""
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
        game.table.arrows_dead = False  # they work again: the next try, a few seconds on, sets it
        self.settle(game)
        self.assertEqual(game.costs, [(MOUSE, 100)] * 3)
        self.assertIsNone(self.stake()["error"])

    def test_a_layout_of_another_screen_leaves_everything_as_it_was(self) -> None:
        game = FakeGame(script=[Spawn(0.3, 0, MOUSE, 3)])  # 320 × 148: not the shape the controls were measured on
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
        self.assertEqual({tap["stake"] for tap in detail["taps"]}, {1000})  # still on record with every tap


class ByHandCase(StakeCase):
    def set(self, stake: int, method: str | None = None) -> dict:
        """Ordered and over: the status then, with what became of it first in its log."""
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
        stake = self.set(100)  # there already: no tap, and said so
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
        # a panel that stays open after the choice is closed again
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
        """The frames right after a tap still show the old stake: that is no reason to tap again."""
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
        # one at a time, and nothing else by hand meanwhile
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
        """A change by hand still under way when tapping starts is given up: the session sees to the stake."""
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
                         {"stake_auto": False, "stake_low": 100, "stake_boss": 1000, "stake_bankroll": 500,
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
        self.client.__exit__(None, None, None)  # kept across restarts of the backend
        self.client = self.start()
        self.assertEqual(self.client.get("/api/whack/config").json()["config"]["stake_boss"], 50_000)

    def test_the_status_before_anything(self) -> None:
        stake = self.client.get("/api/whack/status").json()["stake"]
        self.assertEqual((stake["ready"], stake["auto"], stake["fits"], stake["current"], stake["why"], stake["log"]),
                         (True, False, None, None, "off", []))


class RecordCase(unittest.TestCase):
    """What a tap cost, kept with it; a database of before gains the columns."""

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
        try:  # as an older version left it: no stake, no balance
            connection.execute("ALTER TABLE clicks DROP COLUMN stake")
            connection.execute("ALTER TABLE clicks DROP COLUMN balance")
            connection.commit()
            self.assertNotIn("stake", {row[1] for row in connection.execute("PRAGMA table_info(clicks)")})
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


if __name__ == "__main__":
    unittest.main()
