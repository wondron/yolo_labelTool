"""/api/whack end to end: the real engine plays a game in memory (tests.whack_support.FakeGame) that reacts
to its taps, through the same HTTP, WebSocket and MJPEG the page uses."""

from __future__ import annotations

import dataclasses
import time
from datetime import datetime, timedelta
from unittest import mock

import cv2
import numpy as np

from app.core.config.settings import AutoLabelSettings, Settings
from app.core import errors
from app.services.whack.config import DEFAULT_HOLES
from tests.support import AppCase, box
from tests.test_whack_store import INFO, settled
from tests.whack_support import (
    BEAR,
    DOG,
    DRAGON,
    FAST_CONFIG,
    LION,
    LION_HIT,
    MOLE,
    MOUSE,
    FakeGame,
    GameDetector,
    Spawn,
)

DOOR = (0.9, 0.0, 1.0, 0.1)  # the game's way to another room
ROOM_SWITCH = {
    "id": "room", "name": "出现龙换房间",
    "trigger": {"kind": "seen", "classes": ["龙"], "confidence": 0.5, "hold_ms": 100},
    "steps": [{"kind": "tap", "x": 0.95, "y": 0.05, "note": "换房间"}, {"kind": "wait", "ms": 400}],
    "cooldown_ms": 10000, "leaves_board": True, "frame_width": 1280, "frame_height": 592,
}


class WhackCase(AppCase):
    def settings(self) -> Settings:
        model = self.temp / "model.onnx"  # never loaded: the game plays the model
        model.write_bytes(b"onnx")
        return dataclasses.replace(super().settings(), auto_label=AutoLabelSettings(model_path=model, use_gpu=False))

    def setUp(self) -> None:
        super().setUp()
        self.engine = self.client.app.state.runtime.whack

    def connect(self, game: FakeGame, detector: GameDetector | None = None) -> dict:
        def open_device(serial):
            game.open()
            return game, "fake phone"

        self.engine.open_device = open_device
        self.engine.load_detector = lambda path: detector or GameDetector(game)
        self.addCleanup(game.close)
        response = self.client.post("/api/whack/connect", json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "connected")
        return self.wait_for(lambda status: status["frame"] is not None)

    def status(self) -> dict:
        response = self.client.get("/api/whack/status")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def wait_for(self, check, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.status()
            if check(status):
                return status
            time.sleep(0.05)
        self.fail(f"not reached in {timeout}s: {self.status()}")

    def fast(self) -> None:
        response = self.client.put("/api/whack/config", json=FAST_CONFIG)
        self.assertEqual(response.status_code, 200, response.text)

    def put_flows(self, flows: list[dict]) -> list[dict]:
        response = self.client.put("/api/whack/flows", json={"flows": flows})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["flows"]

    def events(self, session: int) -> list[dict]:
        self.assertTrue(self.engine.store.flush())
        events = self.client.get("/api/whack/events", params={"session_id": session}).json()["events"]
        return sorted(events, key=lambda event: event["id"])


class SessionCase(WhackCase):
    def test_a_game_counted(self) -> None:
        game = FakeGame(script=sorted([
            Spawn(0.2, 0, MOUSE, 3),
            Spawn(0.3, 9, DOG, 999),  # never knocked out: it goes back by itself when its lifetime is up
            Spawn(0.4, 4, MOLE, 2),
            Spawn(1.6, 7, MOUSE, 3),
            Spawn(2.0, -3, BEAR, 4),  # a boss in the middle place (holes 2·5·6)
        ], key=lambda spawn: spawn.at))
        self.fast()
        self.connect(game)
        started = self.client.post("/api/whack/start")
        self.assertEqual(started.status_code, 200, started.text)
        session = started.json()["session"]["id"]
        self.wait_for(lambda status: game.over and status["loop"]["pending"] == 0
                      and all(slot["state"] in ("empty", "cooldown") for slot in status["slots"]), timeout=15)
        stopped = self.client.post("/api/whack/stop").json()
        self.assertIsNone(stopped["session"])
        self.assertEqual(stopped["last_session"]["id"], session)
        self.assertTrue(self.engine.store.flush())

        self.assertEqual(sorted((k.class_id, k.taps) for k in game.kills),
                         [(MOUSE, 3), (MOUSE, 3), (MOLE, 2), (BEAR, 4)])
        stats = self.client.get("/api/whack/stats", params={"session_id": session}).json()
        by_name = {item["class_name"]: item for item in stats["classes"]}
        self.assertEqual((by_name["老鼠"]["mode"], by_name["老鼠"]["samples"], by_name["老鼠"]["mode_share"]), (3, 2, 1.0))
        self.assertEqual((by_name["鼹鼠"]["mode"], by_name["鼹鼠"]["samples"]), (2, 1))
        self.assertEqual((by_name["白熊"]["mode"], by_name["白熊"]["samples"]), (4, 1))
        self.assertEqual((by_name["小狗"]["samples"], by_name["小狗"]["escaped"]), (0, 1))
        self.assertEqual(stats["total_samples"], 4)
        self.assertEqual(stats["reasons"], {})
        self.assertEqual(by_name["老鼠"]["tap_split"], {"killed": 6, "stolen": 0, "escaped": 0, "uncertain": 0})
        self.assertIsNone(by_name["老鼠"]["forecast"])  # two of them say nothing yet
        self.assertEqual(stats["summary"]["sessions"], 1)
        self.assertGreater(stats["summary"]["seconds"], 2.0)
        self.assertGreater(stats["summary"]["first_tap_ms"], 0)

        events = self.client.get("/api/whack/events", params={"session_id": session}).json()["events"]
        self.assertEqual(sum(event["clicks"] for event in events), len(game.taps))  # every tap on record
        boss = next(event for event in events if event["class_name"] == "白熊")
        self.assertEqual((boss["slot"], boss["outcome"], boss["effect_role"], boss["effect_class"]),
                         (-3, "killed", "kill_self", "白熊奖励"))
        # the bosses together, and the small ones, told apart as the statistics tell them
        bosses = self.client.get("/api/whack/events", params={"session_id": session, "kind": "boss"}).json()["events"]
        self.assertEqual([event["id"] for event in bosses], [boss["id"]])
        smalls = self.client.get("/api/whack/events", params={"session_id": session, "kind": "small"}).json()["events"]
        self.assertEqual(sorted(event["id"] for event in smalls + bosses), sorted(event["id"] for event in events))
        detail = self.client.get(f"/api/whack/events/{boss['id']}").json()["event"]
        self.assertEqual([tap["n"] for tap in detail["taps"]], [1, 2, 3, 4])
        self.assertTrue(all(tap["ok"] and tap["t_down"] < tap["t_up"] for tap in detail["taps"]))
        keyframe = self.client.get(detail["keyframes"]["effect"])
        self.assertEqual(keyframe.status_code, 200)
        self.assertEqual(keyframe.headers["content-type"], "image/jpeg")
        self.assertEqual(keyframe.content[:2], b"\xff\xd8")

        [row] = self.client.get("/api/whack/sessions").json()["sessions"]
        self.assertEqual((row["id"], row["killed"], row["stolen"], row["escaped"], row["clicks"]),
                         (session, 4, 0, 1, len(game.taps)))
        self.assertIsNotNone(row["ended_at"])
        self.assertEqual((by_name["白熊"]["kind"], by_name["白熊"]["taps"]), ("boss", 4))
        self.assertEqual(sum(item["taps"] for item in stats["classes"]), len(game.taps))

        # over time: the same moles and taps, cut into pieces, small ones and the boss apart
        trend = self.client.get("/api/whack/trend", params={"session_id": session, "bucket_s": 0}).json()
        self.assertEqual((trend["axis"], trend["bucket_s"], len(trend["buckets"])), ("timeline", 0, 1))
        self.assertEqual(trend["buckets"][0]["session_id"], session)
        small, boss = ({cell_key: sum(cell[cell_key] for cell in series["cells"]) for cell_key in ("moles", "taps")}
                       for series in trend["kinds"])
        self.assertEqual(small["moles"] + boss["moles"], len(events))
        self.assertEqual(small["taps"] + boss["taps"], len(game.taps))
        self.assertEqual(boss, {"moles": 1, "taps": 4})
        self.assertEqual([(series["key"], series["kind"]) for series in trend["classes"]],
                         [("老鼠", "small"), ("鼹鼠", "small"), ("小狗", "small"), ("白熊", "boss")])
        auto = self.client.get("/api/whack/trend").json()
        self.assertEqual(auto["bucket_s"], 60)
        by_hour = self.client.get("/api/whack/trend", params={"axis": "hour"}).json()
        self.assertEqual(sum(cell["moles"] for series in by_hour["kinds"] for cell in series["cells"]), len(events))
        window = self.client.get("/api/whack/events", params={"session_id": session, "to_s": 3600})
        self.assertEqual(len(window.json()["events"]), len(events))
        self.assertEqual(self.client.get("/api/whack/events", params={"session_id": session, "from_s": 3600})
                         .json()["events"], [])

    def test_a_boss_read_twice_is_tapped_until_knocked_down(self) -> None:
        # The model reads the standing lion as 狮子 and, surer even, as 狮子打掉 on the same box
        game = FakeGame(script=[Spawn(0.5, -2, LION, 4)])
        self.fast()
        self.connect(game, GameDetector(game, twice={LION: LION_HIT}))
        session = self.client.post("/api/whack/start").json()["session"]["id"]
        self.wait_for(lambda status: game.over and status["loop"]["pending"] == 0
                      and all(slot["state"] in ("empty", "cooldown") for slot in status["slots"]), timeout=15)
        self.client.post("/api/whack/stop")
        self.assertEqual([(kill.class_id, kill.taps) for kill in game.kills], [(LION, 4)])
        [event] = self.events(session)
        self.assertEqual((event["class_name"], event["outcome"], event["effect_role"], event["effect_class"],
                          event["clicks"]), ("狮子", "killed", "kill_self", "狮子奖励", 4))

    def test_only_one_kind_of_effect(self) -> None:
        response = self.client.get("/api/whack/stats", params={"effect": "kill_other"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["effect"], "kill_other")
        self.assertFails(self.client.get("/api/whack/stats", params={"effect": "mine"}), 422, "VALIDATION_ERROR")

    def test_over_time_without_records(self) -> None:
        body = self.client.get("/api/whack/trend", params={"effect": "kill_self", "axis": "hour"}).json()
        self.assertEqual((body["effect"], body["axis"], body["bucket_s"], body["buckets"], body["kinds"],
                          body["classes"]), ("kill_self", "hour", None, [], [], []))
        for params in ({"bucket_s": 30}, {"bucket_s": -1}, {"bucket_s": 90000}, {"axis": "week"},
                       {"effect": "mine"}, {"session_id": 0}):
            self.assertFails(self.client.get("/api/whack/trend", params=params), 422, "VALIDATION_ERROR")
        # a piece of time is a piece of one session
        self.assertFails(self.client.get("/api/whack/events", params={"from_s": 10}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.get("/api/whack/events", params={"session_id": 1, "to_s": 0}), 422,
                         "VALIDATION_ERROR")
        self.assertFails(self.client.get("/api/whack/events", params={"kind": "dragon"}), 422, "VALIDATION_ERROR")

    def test_emergency_stop(self) -> None:
        game = FakeGame(script=[Spawn(0.1, 0, MOUSE, 999)])
        self.fast()
        self.connect(game)
        self.client.post("/api/whack/start")
        self.wait_for(lambda status: status["session"]["taps"] >= 2)
        status = self.client.post("/api/whack/estop").json()
        self.assertEqual(status["state"], "idle")
        self.assertIn("急停", status["notice"])
        self.assertIsNone(status["session"])
        self.assertFalse(game.alive)
        taps = len(game.taps)
        time.sleep(0.3)
        self.assertEqual(len(game.taps), taps)
        self.engine.store.flush()
        [event] = self.client.get("/api/whack/events").json()["events"]
        self.assertEqual((event["outcome"], event["reason"]), ("uncertain", "stopped"))

    def test_a_lost_device(self) -> None:
        game = FakeGame(script=[])
        self.connect(game)
        game.close()
        status = self.wait_for(lambda status: status["state"] == "error")
        self.assertTrue(status["error"])
        self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_NOT_CONNECTED")
        self.assertEqual(self.client.post("/api/whack/disconnect").json()["state"], "idle")


class ControlCase(WhackCase):
    def test_idle(self) -> None:
        status = self.status()
        self.assertEqual((status["state"], status["slots"], status["session"]), ("idle", [], None))
        self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_NOT_CONNECTED")
        self.assertFails(self.client.get("/api/whack/preview.jpg"), 409, "WHACK_NOT_CONNECTED")
        self.assertFails(self.client.post("/api/whack/holes/auto", json={"seconds": 10}), 409, "WHACK_NOT_CONNECTED")
        self.assertEqual(self.client.post("/api/whack/stop").json()["state"], "idle")

    def test_devices_without_adb(self) -> None:
        with mock.patch("app.clients.adb.find_adb", return_value=None), \
                mock.patch("app.clients.scrcpy_client.find_server_jar",
                           side_effect=errors.scrcpy_server_not_found("没有")):
            body = self.client.get("/api/whack/devices").json()
        self.assertEqual((body["adb"], body["devices"], body["scrcpy_server"]), (False, [], None))
        self.assertTrue(body["adb_error"])
        self.assertEqual(body["scrcpy_error"], "没有")

    def test_connecting_twice(self) -> None:
        self.connect(FakeGame(script=[]))
        self.assertFails(self.client.post("/api/whack/connect", json={}), 409, "WHACK_BUSY")

    def test_without_a_model(self) -> None:
        (self.temp / "model.onnx").unlink()
        self.assertFails(self.client.post("/api/whack/connect", json={}), 404, "MODEL_NOT_FOUND")
        self.assertEqual(self.status()["state"], "error")

    def test_holes_of_another_screen(self) -> None:
        self.connect(FakeGame(script=[], size=(320, 320)))
        self.assertFails(self.client.post("/api/whack/start"), 422, "WHACK_HOLES_MISSING")
        holes = self.client.get("/api/whack/holes").json()
        self.assertEqual((holes["matches_frame"], holes["frame"]), (False, {"width": 320, "height": 320}))

    def test_preview(self) -> None:
        self.connect(FakeGame(script=[Spawn(0.0, 0, MOUSE, 999)]))
        image = self.client.get("/api/whack/preview.jpg")
        self.assertEqual(image.status_code, 200, image.text)
        self.assertEqual(image.content[:2], b"\xff\xd8")
        stream = self.client.get("/api/whack/preview.mjpg", params={"limit": 2})
        self.assertEqual(stream.status_code, 200)
        self.assertTrue(stream.headers["content-type"].startswith("multipart/x-mixed-replace; boundary=frame"))
        self.assertEqual(stream.content.count(b"--frame\r\nContent-Type: image/jpeg"), 2)
        self.assertEqual(stream.content.count(b"\xff\xd8"), 2)

    def test_status_pushed(self) -> None:
        self.connect(FakeGame(script=[Spawn(0.0, 2, MOUSE, 999)]))
        with self.client.websocket_connect("/api/whack/ws") as socket:
            first = socket.receive_json()
            self.assertEqual(first["state"], "connected")
            self.assertEqual(len(first["slots"]), len(DEFAULT_HOLES.points) + len(DEFAULT_HOLES.boss_regions))
            regions = [slot["holes"] for slot in first["slots"] if slot["slot"] < 0]
            self.assertEqual(regions, [[0, 3, 4], [1, 4, 5], [2, 5, 6]])
            self.assertEqual(first["layout"]["regions"], [{"slot": -2, "holes": [0, 3, 4]},
                                                          {"slot": -3, "holes": [1, 4, 5]},
                                                          {"slot": -4, "holes": [2, 5, 6]}])
            self.assertEqual(len(first["layout"]["points"]), len(DEFAULT_HOLES.points))
            self.assertFalse(first["reward_showing"])
            second = socket.receive_json()  # sent again once something changed
            self.assertEqual(second["state"], "connected")

    def test_calibration(self) -> None:
        script = [Spawn(0.05 * index, hole, MOUSE, 999, lifetime=1.0) for index, hole in enumerate(range(10))]
        self.connect(FakeGame(script=script))
        self.engine.start_calibration(0.8)
        self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_BUSY")
        status = self.wait_for(lambda status: status["calibration"]["status"] in ("done", "failed"))
        self.assertEqual((status["calibration"]["status"], status["calibration"]["holes"]), ("done", 10))
        holes = self.client.get("/api/whack/holes").json()
        self.assertEqual((holes["holes"]["frame_width"], holes["holes"]["frame_height"]), (320, 148))
        for found, expected in zip(holes["holes"]["points"], DEFAULT_HOLES.points):
            self.assertAlmostEqual(found["x"], expected.x, delta=0.01)
            self.assertAlmostEqual(found["y"], expected.y, delta=0.01)


class SettingsCase(WhackCase):
    def test_config(self) -> None:
        body = self.client.get("/api/whack/config").json()
        self.assertEqual(body["config"], body["defaults"])
        self.assertEqual(body["limits"]["confidence"], [0.01, 0.99])
        changed = self.client.put("/api/whack/config", json={"tap_interval_ms": 200, "confidence": 0.5,
                                                              "class_roles": {"老鼠": "skip"},
                                                              "class_life_ms": {"老鼠": 9000, "新怪": 7000}}).json()
        self.assertEqual((changed["config"]["tap_interval_ms"], changed["config"]["confidence"]), (200, 0.5))
        self.assertEqual(changed["config"]["class_roles"], {**body["defaults"]["class_roles"], "老鼠": "skip"})
        self.assertEqual(changed["config"]["class_life_ms"],
                         {**body["defaults"]["class_life_ms"], "老鼠": 9000, "新怪": 7000})
        self.assertFails(self.client.put("/api/whack/config", json={"class_life_ms": {"老鼠": -1}}), 422,
                         "VALIDATION_ERROR")
        self.assertFails(self.client.put("/api/whack/config", json={"confidence": 2}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.put("/api/whack/config", json={"speed": 2}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.put("/api/whack/config", json={"class_roles": {"老鼠": "eat"}}), 422,
                         "VALIDATION_ERROR")
        # kept across restarts of the backend
        self.client.__exit__(None, None, None)
        self.client = self.start()
        self.assertEqual(self.client.get("/api/whack/config").json()["config"]["tap_interval_ms"], 200)
        reset = self.client.delete("/api/whack/config").json()
        self.assertEqual(reset["config"], reset["defaults"])

    def test_classes_with_their_roles(self) -> None:
        self.connect(FakeGame(script=[]))
        items = self.client.get("/api/whack/config").json()["classes"]
        classes = {item["name"]: item["role"] for item in items}
        lifetimes = {item["name"]: item["life_ms"] for item in items}
        self.assertEqual((lifetimes["老鼠"], lifetimes["狮子"], lifetimes["小怪打掉"]), (10600, 51400, 0))
        self.assertEqual(classes, {"老鼠": "mole", "鼹鼠": "mole", "小狗": "mole", "白熊": "boss", "狮子": "boss",
                                   "龙": "skip", "小怪打掉": "kill_self", "小怪被抢": "kill_other",
                                   "狮子打掉": "boss_hit", "狮子奖励": "boss_reward", "白熊打掉": "boss_hit",
                                   "白熊奖励": "boss_reward", "白熊被抢": "boss_stolen", "钥匙奖励": "bonus"})

    def test_holes(self) -> None:
        holes = self.client.get("/api/whack/holes").json()
        self.assertTrue(holes["is_default"])
        self.assertEqual(len(holes["holes"]["points"]), 10)
        mine = {"frame_width": 1600, "frame_height": 720, "radius": 0.08,
                "points": [{"x": 0.3, "y": 0.4}, {"x": 0.6, "y": 0.4}]}
        changed = self.client.put("/api/whack/holes", json=mine).json()
        self.assertFalse(changed["is_default"])
        self.assertEqual(changed["holes"], {**mine, "boss_regions": []})  # two holes: no place for a boss
        self.assertFails(self.client.put("/api/whack/holes", json={**mine, "points": []}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.put("/api/whack/holes", json={**mine, "points": [{"x": 2, "y": 0}]}), 422,
                         "VALIDATION_ERROR")
        self.assertTrue(self.client.delete("/api/whack/holes").json()["is_default"])

    def test_holes_with_boss_places(self) -> None:
        saved = DEFAULT_HOLES.to_json()
        shuffled = {key: value for key, value in saved.items() if key != "boss_regions"}
        shuffled["points"] = saved["points"][::-1]
        body = self.client.put("/api/whack/holes", json=shuffled).json()
        self.assertEqual(body["holes"]["points"], saved["points"])  # numbered left to right, top to bottom
        self.assertEqual(body["holes"]["boss_regions"], saved["boss_regions"])
        mine = self.client.put("/api/whack/holes", json={**saved, "boss_regions": [[0, 3, 4], [2, 5, 6]]}).json()
        self.assertEqual(mine["holes"]["boss_regions"], [[0, 3, 4], [2, 5, 6]])
        self.assertEqual(self.client.put("/api/whack/holes", json=shuffled).json()["holes"]["boss_regions"],
                         [[0, 3, 4], [2, 5, 6]])  # kept while the holes stay as many
        self.assertFails(self.client.put("/api/whack/holes", json={**saved, "boss_regions": [[0, 30]]}), 422,
                         "VALIDATION_ERROR")

    def test_holes_cannot_change_while_tapping(self) -> None:
        self.connect(FakeGame(script=[]))
        self.assertEqual(self.client.post("/api/whack/start").status_code, 200)
        self.assertFails(self.client.delete("/api/whack/holes"), 409, "WHACK_BUSY")
        self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_BUSY")

    def test_missing_records(self) -> None:
        self.assertFails(self.client.get("/api/whack/events/12"), 404, "NOT_FOUND")
        self.assertFails(self.client.get("/api/whack/keyframes/1/1_last.jpg"), 404, "KEYFRAME_NOT_FOUND")
        self.assertEqual(self.client.get("/api/whack/keyframes/1/..%2Fwhack.db").status_code, 404)
        self.assertFails(self.client.get("/api/whack/keyframes/1/whack.db"), 404, "KEYFRAME_NOT_FOUND")
        self.assertEqual(self.client.get("/api/whack/sessions").json()["sessions"], [])


class FlowCase(WhackCase):
    """Automatic flows: a class seen sends a fixed series of operations to the device."""

    def test_flows_kept_and_checked(self) -> None:
        self.assertEqual(self.client.get("/api/whack/flows").json()["flows"], [])
        idle = {"id": "idle", "name": "没有动物就返回", "enabled": False, "trigger": {"kind": "absent", "hold_ms": 60000},
                "steps": [{"kind": "back"}]}
        flows = self.put_flows([ROOM_SWITCH, idle])
        self.assertEqual([flow["id"] for flow in flows], ["room", "idle"])
        self.assertEqual((flows[1]["enabled"], flows[1]["leaves_board"], flows[1]["cooldown_ms"], flows[1]["frame_width"]),
                         (False, True, 10000, None))
        self.assertEqual(flows[0]["steps"][1], {"kind": "wait", "x": 0.5, "y": 0.5, "x2": 0.5, "y2": 0.5, "ms": 400,
                                                "classes": [], "gone": False, "on_timeout": "next", "note": ""})
        for bad in ([ROOM_SWITCH, {**idle, "id": "room"}],  # the same id twice
                    [{**idle, "trigger": {"kind": "seen", "classes": []}}],  # seen what?
                    [{**idle, "steps": [{"kind": "tap", "x": 2, "y": 0}]}],
                    [{**idle, "steps": []}], [{**idle, "speed": 2}]):
            self.assertFails(self.client.put("/api/whack/flows", json={"flows": bad}), 422, "VALIDATION_ERROR")
        body = self.assertFails(self.client.put("/api/whack/flows", json={"flows": [{**idle, "steps": [
            {"kind": "wait_for", "classes": []}]}]}), 422, "VALIDATION_ERROR")
        self.assertIn("第 1 步", body["detail"])
        # kept across restarts of the backend
        self.client.__exit__(None, None, None)
        self.client = self.start()
        self.assertEqual([flow["id"] for flow in self.client.get("/api/whack/flows").json()["flows"]], ["room", "idle"])

    def test_a_dragon_sends_us_to_another_room(self) -> None:
        game = FakeGame(script=[Spawn(0.6, 0, MOUSE, 999, lifetime=30), Spawn(1.4, -3, DRAGON, 999, lifetime=30)],
                        door=DOOR, next_room=[Spawn(0.0, 3, MOUSE, 2), Spawn(1.0, 6, MOLE, 2)])
        self.fast()
        self.put_flows([ROOM_SWITCH])
        self.connect(game)
        session = self.client.post("/api/whack/start").json()["session"]["id"]
        status = self.wait_for(lambda status: status["flow_runs"])
        [run] = status["flow_runs"]
        self.assertEqual((run["flow_id"], run["trigger"], run["status"], run["steps_done"], run["steps"], run["error"]),
                         ("room", "auto", "done", 2, 2, None))
        self.assertEqual(game.rooms, 1)
        self.wait_for(lambda status: game.over and status["loop"]["pending"] == 0
                      and all(slot["state"] in ("empty", "cooldown") for slot in status["slots"]), timeout=15)
        self.assertEqual(len(self.client.post("/api/whack/stop").json()["flow_runs"]), 1)  # once: the dragon is gone
        # the mouse of the first room: left behind; the next room's first was there already; then one seen coming up
        self.assertEqual([(event["slot"], event["outcome"], event["reason"]) for event in self.events(session)],
                         [(0, "uncertain", "left"), (3, "uncertain", "started_midway"), (6, "killed", None)])
        self.assertEqual(sorted((kill.class_id, kill.taps) for kill in game.kills), [(MOUSE, 2), (MOLE, 2)])

    def test_no_mole_is_tapped_while_a_flow_runs(self) -> None:
        pause = {"id": "pause", "name": "关窗口", "trigger": {"kind": "seen", "classes": ["小狗"], "hold_ms": 0},
                 "steps": [{"kind": "wait", "ms": 700}], "leaves_board": False, "cooldown_ms": 60000}
        game = FakeGame(script=[Spawn(0.5, 0, MOUSE, 999, lifetime=30), Spawn(1.2, 9, DOG, 999, lifetime=30)])
        self.fast()
        self.put_flows([pause])
        self.connect(game)
        session = self.client.post("/api/whack/start").json()["session"]["id"]
        running = self.wait_for(lambda status: status["flow"] is not None and status["flow"]["status"] == "running")
        seen_at = time.perf_counter() - game._t0
        self.assertEqual((running["flow"]["flow_id"], running["flow"]["trigger"], running["flow"]["leaves_board"]),
                         ("pause", "auto", False))
        time.sleep(0.45)  # still within the flow's 0.7 s
        self.assertEqual([at for at in game.tapped_at if at >= seen_at], [])
        done = self.wait_for(lambda status: status["flow"] is None)
        self.assertEqual(done["flow_runs"][0]["status"], "done")
        taps = len(game.taps)
        self.wait_for(lambda status: len(game.taps) > taps + 3)  # tapping again, the same two
        self.client.post("/api/whack/stop")
        events = self.events(session)
        self.assertEqual([(event["slot"], event["reason"]) for event in events], [(0, "stopped"), (9, "stopped")])
        self.assertEqual(sum(event["clicks"] for event in events), len(game.taps))
        for event in events:  # none was ordered during the flow, to be sent after it
            taps = self.client.get(f"/api/whack/events/{event['id']}").json()["event"]["taps"]
            sent = [tap["t_down"] - tap["t_frame"] for tap in taps if tap["t_down"] is not None]  # not: dropped at stop
            self.assertLess(max(sent, default=0.0), 0.35)

    def test_run_by_hand_and_stopped(self) -> None:
        slow = {"id": "slow", "name": "慢流程", "trigger": {"kind": "manual"}, "leaves_board": False,
                "steps": [{"kind": "tap", "x": 0.5, "y": 0.75}, {"kind": "wait", "ms": 5000}, {"kind": "back"}]}
        self.put_flows([slow])
        self.assertFails(self.client.post("/api/whack/flows/slow/run"), 409, "WHACK_NOT_CONNECTED")
        game = FakeGame(script=[])
        self.connect(game)  # no session: by hand, it runs without one
        self.assertFails(self.client.post("/api/whack/flows/nope/run"), 404, "WHACK_FLOW_NOT_FOUND")
        ordered = self.client.post("/api/whack/flows/slow/run")
        self.assertEqual(ordered.status_code, 200, ordered.text)
        self.assertEqual(ordered.json()["flow"]["flow_id"], "slow")
        self.assertFails(self.client.post("/api/whack/flows/slow/run"), 409, "WHACK_BUSY")
        self.assertFails(self.client.post("/api/whack/operate", json={"kind": "back"}), 409, "WHACK_BUSY")
        self.wait_for(lambda status: status["flow"] is not None and status["flow"]["step"] == 1)
        self.assertEqual(game.taps, [(0.5, 0.75)])
        asked = time.monotonic()
        self.client.post("/api/whack/flows/cancel")
        status = self.wait_for(lambda status: status["flow"] is None)
        self.assertLess(time.monotonic() - asked, 2.0)
        [run] = status["flow_runs"]
        self.assertEqual((run["status"], run["trigger"], run["steps_done"], run["error"]), ("cancelled", "manual", 1, "手动停止"))
        self.assertEqual(game.backs, 0)
        # stopping the session stops a flow too
        self.client.post("/api/whack/start")
        self.client.post("/api/whack/flows/slow/run")
        self.wait_for(lambda status: status["flow"] is not None and status["flow"]["step"] == 1)
        status = self.client.post("/api/whack/stop").json()
        status = self.wait_for(lambda status: status["flow"] is None)
        self.assertEqual((status["flow_runs"][0]["status"], status["flow_runs"][0]["error"]), ("cancelled", "停止点击时取消了"))

    def test_waiting_for_a_class(self) -> None:
        flows = [
            {"id": "wait", "name": "等老鼠", "trigger": {"kind": "manual"}, "leaves_board": False, "steps": [
                {"kind": "wait_for", "classes": ["老鼠"], "ms": 5000}, {"kind": "tap", "x": 0.5, "y": 0.75}]},
            {"id": "never", "name": "等龙", "trigger": {"kind": "manual"}, "leaves_board": False, "steps": [
                {"kind": "wait_for", "classes": ["龙"], "ms": 300, "on_timeout": "stop"}, {"kind": "back"}]},
        ]
        game = FakeGame(script=[Spawn(1.0, 0, MOUSE, 999, lifetime=30)])
        self.put_flows(flows)
        self.connect(game)
        self.client.post("/api/whack/flows/wait/run")
        status = self.wait_for(lambda status: status["flow_runs"])
        self.assertEqual(status["flow_runs"][0]["status"], "done")
        self.assertGreaterEqual(game.tapped_at[0], 1.0 + 0.2)  # once the mouse was there for sure
        self.client.post("/api/whack/flows/never/run")
        status = self.wait_for(lambda status: len(status["flow_runs"]) == 2)
        run = status["flow_runs"][0]
        self.assertEqual((run["flow_id"], run["status"], run["steps_done"]), ("never", "failed", 0))
        self.assertIn("龙还没有出现", run["error"])
        self.assertEqual(game.backs, 0)

    def test_a_flow_set_up_on_another_screen_is_not_run(self) -> None:
        square = {**ROOM_SWITCH, "frame_width": 1000, "frame_height": 1000,
                  "trigger": {"kind": "seen", "classes": ["龙"], "hold_ms": 0}}
        game = FakeGame(script=[Spawn(0.0, -3, DRAGON, 999, lifetime=30)], door=DOOR)
        self.put_flows([square])
        self.connect(game)
        self.assertFails(self.client.post("/api/whack/flows/room/run"), 409, "WHACK_FLOW_MISFIT")
        self.client.post("/api/whack/start")
        status = self.wait_for(lambda status: status["flow_runs"])
        self.assertEqual(status["flow_runs"][0]["status"], "failed")
        self.assertIn("比例不同", status["flow_runs"][0]["error"])
        time.sleep(0.3)
        self.assertEqual((game.rooms, len(self.status()["flow_runs"])), (0, 1))  # resting, not tried every frame

    def test_operating_by_hand(self) -> None:
        self.assertFails(self.client.post("/api/whack/operate", json={"kind": "back"}), 409, "WHACK_NOT_CONNECTED")
        game = FakeGame(script=[])
        self.connect(game)
        for body in ({"kind": "tap", "x": 0.25, "y": 0.5},
                     {"kind": "swipe", "x": 0.5, "y": 0.75, "x2": 0.5, "y2": 0.25, "ms": 100}, {"kind": "back"}):
            response = self.client.post("/api/whack/operate", json=body)
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((game.taps, game.swipes, game.backs), ([(0.25, 0.5)], [(0.5, 0.75, 0.5, 0.25)], 1))
        self.assertFails(self.client.post("/api/whack/operate", json={"kind": "wait"}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.post("/api/whack/operate", json={"kind": "swipe", "x": 0, "y": 0, "x2": 1, "y2": 1,
                                                                      "ms": 10}), 422, "VALIDATION_ERROR")
        self.client.post("/api/whack/start")
        self.assertFails(self.client.post("/api/whack/operate", json={"kind": "back"}), 409, "WHACK_BUSY")


class ClipCase(WhackCase):
    """保留数据: the last seconds of the screen become a video to annotate."""

    def keep(self) -> dict:
        response = self.client.post("/api/whack/clip")
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_nothing_to_keep_before_connecting(self) -> None:
        self.assertEqual(self.status()["clip"], {"frames": 0, "seconds": 0.0, "bytes": 0, "keep_seconds": 10, "fps": 10})
        self.assertFails(self.client.post("/api/whack/clip"), 422, "WHACK_CLIP_EMPTY")

    def test_settings(self) -> None:
        body = self.client.get("/api/whack/config").json()
        self.assertEqual((body["config"]["clip_seconds"], body["config"]["clip_fps"]), (10, 10))
        self.assertEqual((body["limits"]["clip_seconds"], body["limits"]["clip_fps"]), ([1, 60], [1, 30]))
        for wrong in ({"clip_seconds": 0}, {"clip_seconds": 61}, {"clip_fps": 0}, {"clip_fps": 31}, {"clip_fps": 1.5}):
            self.assertFails(self.client.put("/api/whack/config", json=wrong), 422, "VALIDATION_ERROR")
        changed = self.client.put("/api/whack/config", json={"clip_seconds": 3, "clip_fps": 5}).json()["config"]
        self.assertEqual((changed["clip_seconds"], changed["clip_fps"]), (3, 5))
        self.assertEqual((self.status()["clip"]["keep_seconds"], self.status()["clip"]["fps"]), (3, 5))

    def test_the_last_seconds_become_a_video(self) -> None:
        self.client.put("/api/whack/config", json={"clip_seconds": 1, "clip_fps": 10})
        self.connect(FakeGame(script=[]))
        self.wait_for(lambda status: status["clip"]["frames"] >= 10)
        time.sleep(0.3)  # it goes on, the oldest frames make room
        clip = self.status()["clip"]
        self.assertLessEqual(clip["frames"], 10)
        self.assertLessEqual(clip["seconds"], 1.0)
        self.assertGreater(clip["bytes"], 0)
        self.assertEqual(self.client.post("/api/whack/disconnect").json()["state"], "idle")

        body = self.keep()  # what was on the screen before it was disconnected
        video = body["video"]
        self.assertTrue(video["name"].startswith("打地鼠 "), video["name"])
        self.assertEqual((video["status"], video["fps"], video["interval_seconds"]), ("ready", 10.0, 0.1))
        self.assertEqual((video["width"], video["height"]), (320, 148))
        self.assertEqual(body["frames"], video["frame_count"])
        self.assertGreaterEqual(body["frames"], 5)
        self.assertLessEqual(body["seconds"], 1.0)
        frames = self.client.get(f"/api/videos/{video['key']}/frames").json()["frames"]
        indexes = [frame["index"] for frame in frames]
        self.assertEqual((indexes[0], indexes), (0, sorted(indexes)))
        self.assertLess(indexes[-1], 10)
        image = self.client.get(f"/api/videos/{video['key']}/frames/{indexes[-1]}/image")
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.content[:2], b"\xff\xd8")
        self.assertEqual(self.client.get("/api/videos").json()["videos"][0]["key"], video["key"])

        # kept once: nothing is left to keep until frames come again
        self.assertEqual(self.status()["clip"]["frames"], 0)
        self.assertFails(self.client.post("/api/whack/clip"), 422, "WHACK_CLIP_EMPTY")
        # and annotated like any imported video
        self.add_classes("老鼠")
        self.annotate(video["key"], indexes[0], [box()])
        self.assertEqual(self.client.get("/api/videos").json()["videos"][0]["done_count"], 1)

    def test_kept_again_while_connected(self) -> None:
        self.connect(FakeGame(script=[]))
        self.wait_for(lambda status: status["clip"]["frames"] >= 3)
        first = self.keep()["video"]
        self.wait_for(lambda status: status["clip"]["frames"] >= 3)
        second = self.keep()["video"]
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(len(self.client.get("/api/videos").json()["videos"]), 2)


class KeyframeCase(WhackCase):
    """自动截图 on the data page: the moles with keyframes, and their keyframes small."""

    def test_moles_with_keyframes_and_thumbnails(self) -> None:
        store = self.engine.store
        session = store.begin_session(INFO, 0.5)
        big = np.full((1080, 2400, 3), 120, np.uint8)
        with_frames = store.record(dataclasses.replace(settled(session, "老鼠", 2), image_last=big), keyframes=True)
        store.record(settled(session, "鼹鼠", 3), keyframes=False)
        store.end_session(session, 9.5)
        self.assertTrue(store.flush())
        events = self.client.get("/api/whack/events", params={"keyframes": True}).json()["events"]
        self.assertEqual([event["id"] for event in events], [with_frames])
        self.assertEqual(len(self.client.get("/api/whack/events").json()["events"]), 2)

        url = events[0]["keyframes"]["last"]
        full = self.client.get(url)
        self.assertEqual(full.status_code, 200)
        thumb = self.client.get(url, params={"thumb": True})
        self.assertEqual((thumb.status_code, thumb.headers["content-type"]), (200, "image/jpeg"))
        self.assertIn("max-age", thumb.headers["cache-control"])
        image = cv2.imdecode(np.frombuffer(thumb.content, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(image.shape[:2], (144, 320))  # the long side 320
        self.assertLess(len(thumb.content), len(full.content))
        self.assertFails(self.client.get(f"/api/whack/keyframes/{session}/999_last.jpg", params={"thumb": True}),
                         404, "KEYFRAME_NOT_FOUND")


class DataCase(WhackCase):
    """数据管理: records out of the database into the trash and back, by the requests the page makes."""

    def play(self) -> int:
        """A short game played to its end and stopped: the session."""
        game = FakeGame(script=[Spawn(0.2, 0, MOUSE, 3), Spawn(0.4, 4, MOLE, 2)])
        self.fast()
        self.connect(game)
        session = self.client.post("/api/whack/start").json()["session"]["id"]
        self.wait_for(lambda status: game.over and status["loop"]["pending"] == 0
                      and all(slot["state"] in ("empty", "cooldown") for slot in status["slots"]), timeout=15)
        self.assertEqual(self.client.post("/api/whack/stop").status_code, 200)
        self.assertTrue(self.engine.store.flush())
        return session

    def data(self) -> dict:
        response = self.client.get("/api/whack/data")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_nothing_yet(self) -> None:
        data = self.data()
        self.assertEqual((data["busy"], data["sessions"], data["trash"], data["trash_bytes"]), (None, [], [], 0))
        self.assertEqual(data["totals"], {"sessions": 0, "moles": 0, "clicks": 0, "keyframes": 0, "keyframe_bytes": 0,
                                          "db_bytes": 0, "first_at": None, "last_at": None})
        self.assertEqual(self.client.post("/api/whack/data/preview", json={"scope": "all"}).json()["moles"], 0)
        self.assertFails(self.client.post("/api/whack/data/purge", json={"scope": "all"}), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.delete("/api/whack/data/trash").json()["discarded"], 0)

    def test_out_and_back(self) -> None:
        session = self.play()
        data = self.data()
        [row] = data["sessions"]
        self.assertEqual((data["busy"], row["id"], row["moles"], row["running"]), (None, session, 2, False))
        self.assertEqual((data["totals"]["sessions"], data["totals"]["moles"]), (1, 2))
        self.assertGreater(row["keyframes"], 0)
        self.assertEqual(data["totals"]["keyframe_bytes"], row["keyframe_bytes"])
        events = self.events(session)
        taps = sum(event["clicks"] for event in events)
        picture = events[0]["keyframes"]["appear"]
        status = self.status()
        self.assertEqual((len(status["recent"]), status["last_session"]["id"]), (2, session))

        picked = {"scope": "sessions", "session_ids": [session]}
        preview = self.client.post("/api/whack/data/preview", json=picked).json()
        self.assertEqual((preview["sessions"], preview["whole_sessions"], preview["moles"], preview["clicks"]),
                         (1, 1, 2, taps))
        self.assertEqual(self.data()["sessions"], data["sessions"])  # looking changed nothing
        purged = self.client.post("/api/whack/data/purge", json=picked)
        self.assertEqual(purged.status_code, 200, purged.text)
        body = purged.json()
        entry = body["entry"]
        self.assertEqual((entry["scope"], entry["session_ids"], entry["whole_session_ids"], entry["moles"],
                          entry["clicks"], entry["keyframes"]), ("sessions", [session], [session], 2, taps, row["keyframes"]))
        self.assertEqual((body["sessions"], body["trash"], body["trash_bytes"], body["discarded"]),
                         ([], [entry], entry["bytes"], 0))
        # nothing of it is left on the other pages
        status = self.status()
        self.assertEqual((status["recent"], status["last_session"], status["store_error"]), ([], None, None))
        self.assertEqual(self.client.get("/api/whack/sessions").json()["sessions"], [])
        self.assertEqual(self.client.get("/api/whack/stats").json()["total_moles"], 0)
        self.assertFails(self.client.get(picture), 404, "KEYFRAME_NOT_FOUND")

        restored = self.client.post(f"/api/whack/data/trash/{entry['name']}/restore")
        self.assertEqual(restored.status_code, 200, restored.text)
        body = restored.json()
        self.assertEqual((body["entry"], body["trash"], body["sessions"]), (entry, [], data["sessions"]))
        self.assertEqual(self.events(session), events)
        self.assertEqual(self.client.get(picture).status_code, 200)

        # and for good
        entry = self.client.post("/api/whack/data/purge", json={"scope": "all"}).json()["entry"]
        gone = self.client.delete(f"/api/whack/data/trash/{entry['name']}")
        self.assertEqual(gone.status_code, 200, gone.text)
        self.assertEqual((gone.json()["discarded"], gone.json()["entry"], gone.json()["trash"]), (1, None, []))
        self.assertFails(self.client.post(f"/api/whack/data/trash/{entry['name']}/restore"), 404,
                         "WHACK_TRASH_NOT_FOUND")
        self.assertFalse((self.temp / "whack" / "trash").exists())
        self.assertFalse(any((self.temp / "whack" / "keyframes").rglob("*.jpg")))

    def test_a_stretch_of_time(self) -> None:
        store = self.engine.store
        session = store.begin_session(INFO, 100.0)
        for at, taps in ((10, 3), (130, 2), (200, 5), (400, 1)):
            store.record(settled(session, "老鼠", taps, at=100.0 + at), keyframes=True)
        store.end_session(session, 700.0)
        self.assertTrue(store.flush())
        [row] = self.data()["sessions"]
        self.assertEqual((row["lasted_s"], row["purged_s"], row["keyframes"]), (600.0, 0.0, 12))
        # as the page's time picker gives them: local time, no zone
        began = datetime.fromisoformat(row["started_at"]).replace(tzinfo=None)
        self.assertEqual(datetime.fromisoformat(row["until"]).replace(tzinfo=None), began + timedelta(seconds=600))
        picked = {"scope": "range", "start": (began + timedelta(seconds=120)).isoformat(),
                  "end": (began + timedelta(seconds=300)).isoformat()}
        preview = self.client.post("/api/whack/data/preview", json=picked).json()
        self.assertEqual((preview["whole_sessions"], preview["moles"], preview["clicks"], preview["keyframes"],
                          preview["seconds"]), (0, 2, 7, 6, 180.0))

        purged = self.client.post("/api/whack/data/purge", json=picked)
        self.assertEqual(purged.status_code, 200, purged.text)
        body = purged.json()
        entry = body["entry"]
        self.assertEqual((entry["scope"], entry["session_ids"], entry["whole_session_ids"], entry["moles"]),
                         ("range", [session], [], 2))
        self.assertEqual(datetime.fromisoformat(entry["start"]).replace(tzinfo=None), began + timedelta(seconds=120))
        [row] = body["sessions"]
        self.assertEqual((row["moles"], row["clicks"], row["lasted_s"], row["purged_s"], row["keyframes"]),
                         (2, 4, 600.0, 180.0, 6))
        self.assertEqual(self.client.get("/api/whack/sessions").json()["sessions"][0]["purged_s"], 180.0)
        self.assertEqual(self.client.get("/api/whack/stats").json()["summary"]["seconds"], 420.0)
        trend = self.client.get("/api/whack/trend", params={"bucket_s": 300}).json()
        self.assertEqual([bucket["seconds"] for bucket in trend["buckets"]], [120.0, 300.0])

        body = self.client.post(f"/api/whack/data/trash/{entry['name']}/restore").json()
        self.assertEqual([(row["moles"], row["purged_s"]) for row in body["sessions"]], [(4, 0.0)])
        self.assertEqual(self.client.get("/api/whack/stats").json()["summary"]["seconds"], 600.0)

    def test_not_while_tapping(self) -> None:
        self.fast()
        self.connect(FakeGame(script=[Spawn(0.2, 0, MOUSE, 3)]))
        session = self.client.post("/api/whack/start").json()["session"]["id"]
        self.wait_for(lambda status: status["session"]["killed"] == 1)
        self.assertTrue(self.engine.store.flush())
        data = self.data()
        self.assertEqual((data["busy"], [(row["id"], row["running"]) for row in data["sessions"]]),
                         ("tapping", [(session, True)]))
        self.assertFails(self.client.post("/api/whack/data/purge", json={"scope": "all"}), 409, "WHACK_BUSY")
        self.assertFails(self.client.post("/api/whack/data/trash/20260101-000000/restore"), 409, "WHACK_BUSY")
        self.assertEqual(self.client.delete("/api/whack/data/trash").status_code, 200)  # the trash is another matter
        self.assertEqual(self.client.post("/api/whack/data/preview", json={"scope": "all"}).json()["moles"], 1)

        self.assertEqual(self.client.post("/api/whack/stop").status_code, 200)
        purged = self.client.post("/api/whack/data/purge", json={"scope": "all"})
        self.assertEqual(purged.status_code, 200, purged.text)
        self.assertEqual((purged.json()["busy"], purged.json()["entry"]["whole_session_ids"]), (None, [session]))
        # the next session does not take the number of the one in the trash
        again = self.client.post("/api/whack/start").json()["session"]["id"]
        self.assertEqual(again, session + 1)
        self.client.post("/api/whack/stop")

    def test_no_session_starts_while_records_are_tidied(self) -> None:
        self.connect(FakeGame(script=[]))
        with self.engine._quiet():
            self.assertEqual(self.data()["busy"], "tidying")
            self.assertFails(self.client.post("/api/whack/start"), 409, "WHACK_BUSY")
            self.assertFails(self.client.post("/api/whack/data/purge", json={"scope": "all"}), 409, "WHACK_BUSY")
            self.assertFails(self.client.delete("/api/whack/data/trash"), 409, "WHACK_BUSY")
        self.assertIsNone(self.data()["busy"])
        with self.engine._quiet(records=False):  # emptying the trash holds no session up
            self.assertEqual(self.client.post("/api/whack/start").status_code, 200)
        self.client.post("/api/whack/stop")

    def test_requests_that_make_no_sense(self) -> None:
        for body in ({"scope": "sessions"}, {"scope": "range"}, {"scope": "week"}, {"scope": "all", "session_ids": [1]},
                     {"scope": "all", "more": 1}, {"scope": "sessions", "session_ids": [0]}, {"scope": "range", "start": "noon"},
                     {"scope": "range", "start": "2026-12-08T12:00:00", "end": "2026-12-08T11:00:00"}, {}):
            for what in ("preview", "purge"):
                with self.subTest(body=body, what=what):
                    self.assertFails(self.client.post(f"/api/whack/data/{what}", json=body), 422, "VALIDATION_ERROR")
        for name in ("20260101-000000", "a.b", "数据"):
            with self.subTest(name=name):
                self.assertFails(self.client.post(f"/api/whack/data/trash/{name}/restore"), 404, "WHACK_TRASH_NOT_FOUND")
                self.assertFails(self.client.delete(f"/api/whack/data/trash/{name}"), 404, "WHACK_TRASH_NOT_FOUND")
