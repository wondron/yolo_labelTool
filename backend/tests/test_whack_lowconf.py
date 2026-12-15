"""低置信度截图：保留一个场次的哪些帧（UnsurePicker）、写入它们的线程
（HardFrameKeeper）、它们如何成为保存位置中的一个视频（KeepHardFramesUseCase），以及这一切在
真实引擎于内存中玩游戏时的表现。"""

from __future__ import annotations

import dataclasses
import threading
import time
import unittest
from unittest import mock

import numpy as np

from app.core import errors
from app.services.whack.config import DEFAULT_HOLES, WhackConfig, config_from_json
from app.services.whack.lowconf import QUEUE, SAME_SPOT_S, HardFrame, HardFrameKeeper, KeptFrame, UnsurePicker
from tests.support import AppCase
from tests.test_whack_api import WhackCase
from tests.whack_support import DOG, KEY, MOUSE, NAMES, FakeGame, GameDetector, Spawn, detection, mole_box

CONFIG = WhackConfig()  # 0.15 到 0.50 的框；最多每 2 s 一帧，一个场次 500 帧
KEY_BOX = (0.40, 0.40, 0.50, 0.50)
NEAR_KEY_BOX = (0.41, 0.40, 0.51, 0.50)  # 几乎相同的位置
ELSEWHERE = (0.70, 0.10, 0.80, 0.20)


def hard(session_id: int = 1, t: float = 112.34, *, found=None, t0: float = 100.0,
         size: tuple[int, int] = (320, 148)) -> HardFrame:
    found = tuple(found if found is not None else (detection(KEY, KEY_BOX, 0.3),))
    width, height = size
    return HardFrame(session_id=session_id, session_t0=t0, t=t, width=width, height=height,
                     image=np.full((height, width, 3), 90, np.uint8), found=found,
                     unsure=tuple(item for item in found if item.confidence < 0.5), names=NAMES)


class PickerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.picker = UnsurePicker()

    def test_boxes_in_the_band(self) -> None:
        sure, too_low, at_max = (detection(MOUSE, ELSEWHERE, 0.9), detection(KEY, KEY_BOX, 0.149),
                                 detection(DOG, NEAR_KEY_BOX, 0.5))
        self.assertEqual(self.picker.pick(1, 10.0, [sure, too_low, at_max], CONFIG), [])
        unsure = detection(KEY, KEY_BOX, 0.15)
        self.assertEqual(self.picker.pick(1, 10.1, [sure, unsure, at_max], CONFIG), [unsure])
        self.assertEqual((self.picker.session_id, self.picker.kept), (1, 1))

    def test_one_frame_every_few_seconds(self) -> None:
        here, there = detection(KEY, KEY_BOX, 0.3), detection(MOUSE, ELSEWHERE, 0.3)
        self.assertTrue(self.picker.pick(1, 10.0, [here], CONFIG))
        self.assertEqual(self.picker.pick(1, 11.9, [there], CONFIG), [])  # 在别处，但太早
        self.assertEqual(self.picker.pick(1, 12.0, [there], CONFIG), [there])
        self.assertEqual(self.picker.kept, 2)

    def test_the_same_spot_once_in_a_while(self) -> None:
        here = detection(KEY, KEY_BOX, 0.3)
        self.assertTrue(self.picker.pick(1, 10.0, [here], CONFIG))
        self.assertEqual(self.picker.pick(1, 13.0, [detection(KEY, NEAR_KEY_BOX, 0.2)], CONFIG), [])
        # 那里的另一个类别是别的东西；有任何新内容的帧连同它所有的内容一起保留
        other_class = detection(MOUSE, KEY_BOX, 0.3)
        self.assertEqual(self.picker.pick(1, 13.0, [other_class], CONFIG), [other_class])
        both = [detection(KEY, NEAR_KEY_BOX, 0.2), detection(DOG, ELSEWHERE, 0.4)]
        self.assertEqual(self.picker.pick(1, 15.0, both, CONFIG), both)
        # 过一会儿同一个位置又值得拍一张
        self.assertEqual(self.picker.pick(1, 10.0 + SAME_SPOT_S - 0.1, [here], CONFIG), [])
        self.assertEqual(self.picker.pick(1, 15.0 + SAME_SPOT_S, [here], CONFIG), [here])

    def test_at_most_so_many_a_session(self) -> None:
        config = dataclasses.replace(CONFIG, lowconf_max_frames=2)
        self.assertTrue(self.picker.pick(1, 10.0, [detection(KEY, KEY_BOX, 0.3)], config))
        self.assertFalse(self.picker.full(config))
        self.assertTrue(self.picker.pick(1, 12.0, [detection(MOUSE, ELSEWHERE, 0.3)], config))
        self.assertTrue(self.picker.full(config))
        self.assertEqual(self.picker.pick(1, 30.0, [detection(DOG, KEY_BOX, 0.3)], config), [])
        # 下一个场次重新开始
        self.assertTrue(self.picker.pick(2, 30.5, [detection(DOG, KEY_BOX, 0.3)], config))
        self.assertEqual((self.picker.session_id, self.picker.kept, self.picker.full(config)), (2, 1, False))

    def test_off(self) -> None:
        self.assertEqual(self.picker.pick(1, 10.0, [detection(KEY, KEY_BOX, 0.3)],
                                          dataclasses.replace(CONFIG, lowconf=False)), [])

    def test_classes_left_out(self) -> None:
        config = dataclasses.replace(CONFIG, lowconf_skip_classes=("钥匙奖励", "换了模型才有的"))
        key, mouse = detection(KEY, KEY_BOX, 0.3), detection(MOUSE, ELSEWHERE, 0.3)
        # 只有不看的类型拿不准：不存，也不占间隔和张数
        self.assertEqual(self.picker.pick(1, 10.0, [key], config, names=NAMES), [])
        self.assertEqual((self.picker.kept, self.picker.full(dataclasses.replace(config, lowconf_max_frames=1))),
                         (0, False))
        # 还有别的拿不准：存，不确定的只算别的
        self.assertEqual(self.picker.pick(1, 10.1, [key, mouse], config, names=NAMES), [mouse])
        self.assertEqual(self.picker.kept, 1)
        # 不看的没被记成「这个位置存过」：又看它以后，同一处的它照样存一张
        self.assertEqual(self.picker.pick(1, 12.5, [key], CONFIG, names=NAMES), [key])
        # 模型里没有名字的类别、不给类别时，都照常算
        unknown = detection(99, NEAR_KEY_BOX, 0.3)
        self.assertEqual(self.picker.pick(2, 20.0, [key, unknown], config, names=NAMES), [unknown])
        self.assertEqual(self.picker.pick(3, 30.0, [key], config), [key])


class KeeperCase(unittest.TestCase):
    def keeper(self, sink) -> HardFrameKeeper:
        keeper = HardFrameKeeper(sink)
        self.addCleanup(keeper.close, 2.0)
        return keeper

    def test_written_one_after_the_other(self) -> None:
        written: list[float] = []

        def sink(frame: HardFrame) -> KeptFrame:
            written.append(frame.t)
            return KeptFrame("key", "打地鼠低置信度 第1次", len(written))

        keeper = self.keeper(sink)
        for t in (1.0, 2.0, 3.0):
            keeper.offer(hard(t=t))
        self.assertTrue(keeper.flush())
        self.assertEqual(written, [1.0, 2.0, 3.0])
        self.assertEqual(keeper.status(), {"session_id": 1, "saved": 3, "dropped": 0, "video_key": "key",
                                           "video_name": "打地鼠低置信度 第1次", "error": None})

    def test_failures_are_counted_and_told(self) -> None:
        outcomes: list[Exception | None] = [errors.insufficient_storage("磁盘满了"), RuntimeError("boom"), None]

        def sink(frame: HardFrame) -> KeptFrame:
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome
            return KeptFrame("key", "name", 0)

        keeper = self.keeper(sink)
        for error, saved, dropped in (("磁盘满了", 0, 1), ("保存低置信度截图失败，请查看后端日志", 0, 2), (None, 1, 2)):
            keeper.offer(hard())
            self.assertTrue(keeper.flush())
            status = keeper.status()
            self.assertEqual((status["error"], status["saved"], status["dropped"]), (error, saved, dropped))

    def test_nowhere_to_write(self) -> None:
        keeper = self.keeper(None)
        keeper.offer(hard())
        self.assertTrue(keeper.flush())
        self.assertEqual((keeper.status()["dropped"], keeper.status()["error"]), (1, "没有地方保存低置信度截图"))

    def test_a_slow_disk_drops_frames_and_the_loop_never_waits(self) -> None:
        busy, release = threading.Event(), threading.Event()

        def sink(frame: HardFrame) -> KeptFrame:
            busy.set()
            release.wait(5.0)
            return KeptFrame("key", "name", 0)

        keeper = self.keeper(sink)
        self.addCleanup(release.set)
        keeper.offer(hard(t=0.0))
        self.assertTrue(busy.wait(2.0))  # 正在写入：还可以再等 QUEUE 个
        began = time.perf_counter()
        for n in range(QUEUE + 3):
            keeper.offer(hard(t=1.0 + n))
        self.assertLess(time.perf_counter() - began, 0.5)
        self.assertEqual(keeper.status()["dropped"], 3)
        release.set()
        self.assertTrue(keeper.flush())
        self.assertEqual((keeper.status()["saved"], keeper.status()["dropped"]), (QUEUE + 1, 3))

    def test_each_session_counts_its_own(self) -> None:
        gate = threading.Event()

        def sink(frame: HardFrame) -> KeptFrame:
            if frame.session_id == 1:
                gate.wait(5.0)
            return KeptFrame(f"video {frame.session_id}", "name", 0)

        keeper = self.keeper(sink)
        self.addCleanup(gate.set)
        keeper.offer(hard(session_id=1))
        keeper.offer(hard(session_id=2))
        self.assertEqual((keeper.status()["session_id"], keeper.status()["saved"]), (2, 0))
        gate.set()
        self.assertTrue(keeper.flush())
        status = keeper.status()
        self.assertEqual((status["session_id"], status["saved"], status["video_key"]), (2, 1, "video 2"))

    def test_closing_writes_what_waits(self) -> None:
        keeper = HardFrameKeeper(lambda frame: KeptFrame("key", "name", 0))
        keeper.offer(hard())
        keeper.close()
        self.assertEqual(keeper.status()["saved"], 1)
        keeper.offer(hard())
        self.assertEqual(keeper.status()["dropped"], 1)


class ConfigCase(AppCase):
    def put(self, changes: dict):
        return self.client.put("/api/whack/config", json=changes)

    def test_settings(self) -> None:
        body = self.client.get("/api/whack/config").json()
        names = ("lowconf", "lowconf_min", "lowconf_max", "lowconf_gap_s", "lowconf_max_frames")
        self.assertEqual([body["config"][name] for name in names], [True, 0.15, 0.5, 2, 500])
        self.assertEqual([body["limits"][name] for name in names[1:]],
                         [[0.01, 0.99], [0.02, 1.0], [1.0, 600.0], [1.0, 5000.0]])
        changes = {"lowconf": False, "lowconf_min": 0.1, "lowconf_max": 0.3, "lowconf_gap_s": 5, "lowconf_max_frames": 50}
        response = self.put(changes)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({name: response.json()["config"][name] for name in names}, changes)
        # 一个区间，两端都在各自的限制内
        for wrong in ({"lowconf_min": 0.3}, {"lowconf_max": 0.05}, {"lowconf_min": 0.5, "lowconf_max": 0.4},
                      {"lowconf_min": 0.0}, {"lowconf_max": 1.5}, {"lowconf_gap_s": 0}, {"lowconf_max_frames": 2.5}):
            self.assertFails(self.put(wrong), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/whack/config").json()["config"]["lowconf_min"], 0.1)

    def test_a_stored_band_that_is_none(self) -> None:
        config = config_from_json({"lowconf_min": 0.6, "lowconf_max": 0.4, "lowconf_gap_s": 7, "lowconf": "yes"})
        self.assertEqual((config.lowconf, config.lowconf_min, config.lowconf_max, config.lowconf_gap_s),
                         (True, 0.15, 0.5, 7))
        self.assertFalse(config_from_json({"lowconf": False}).lowconf)

    def test_classes_left_out(self) -> None:
        body = self.client.get("/api/whack/config").json()
        self.assertEqual((body["config"]["lowconf_skip_classes"], body["defaults"]["lowconf_skip_classes"]), ([], []))
        # 整张替换：重复的只留一个；现在的模型里没有的也留着（换了模型以后可能又有了）
        response = self.put({"lowconf_skip_classes": ["小怪打掉", "老鼠", "小怪打掉", "换了模型才有的"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["config"]["lowconf_skip_classes"], ["小怪打掉", "老鼠", "换了模型才有的"])
        for wrong in ("小怪打掉", [""], ["长" * 101], [7], [None], [f"类{n}" for n in range(101)]):
            self.assertFails(self.put({"lowconf_skip_classes": wrong}), 422, "VALIDATION_ERROR")
        # 存进了数据目录的 config.json：重启之后还是这样；别的设置改了不动它
        stored = self.client.app.state.runtime.whack._files.load_config()
        self.assertEqual(stored.lowconf_skip_classes, ("小怪打掉", "老鼠", "换了模型才有的"))
        self.assertEqual(self.put({"lowconf": False}).json()["config"]["lowconf_skip_classes"],
                         ["小怪打掉", "老鼠", "换了模型才有的"])
        self.assertEqual(self.put({"lowconf_skip_classes": []}).json()["config"]["lowconf_skip_classes"], [])
        # 恢复默认：都看
        self.put({"lowconf_skip_classes": ["老鼠"]})
        self.assertEqual(self.client.delete("/api/whack/config").json()["config"]["lowconf_skip_classes"], [])

    def test_stored_classes_left_out(self) -> None:
        config = config_from_json({"lowconf_skip_classes": ["小怪打掉", "", "老鼠", "长" * 101, "小怪打掉"]})
        self.assertEqual(config.lowconf_skip_classes, ("小怪打掉", "老鼠"))
        # 读不懂的照默认；旧的配置文件里没有这一项
        for data in ({"lowconf_skip_classes": "小怪打掉"}, {"lowconf_skip_classes": ["小怪打掉", 3]},
                     {"lowconf_skip_classes": None}, {"lowconf": False}):
            self.assertEqual(config_from_json(data).lowconf_skip_classes, ())


class KeepCase(AppCase):
    """进入保存位置：每个场次一个视频，用于标注。"""

    def setUp(self) -> None:
        super().setUp()
        runtime = self.client.app.state.runtime
        self.use_case = runtime.keep_hard_frames
        self.workspaces = runtime.workspaces

    def keep(self, frame: HardFrame) -> KeptFrame:
        return self.use_case.keep(self.workspaces.require(), frame)

    def video(self, key: str) -> dict:
        return next(video for video in self.client.get("/api/videos").json()["videos"] if video["key"] == key)

    def annotation(self, key: str, index: int) -> dict:
        response = self.client.get(f"/api/videos/{key}/frames/{index}/annotation")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_a_session_becomes_a_video_to_annotate(self) -> None:
        self.add_classes("老鼠", "钥匙奖励")
        found = (detection(MOUSE, mole_box(DEFAULT_HOLES, 2), 0.9), detection(KEY, KEY_BOX, 0.3),
                 detection(DOG, ELSEWHERE, 0.2))  # 这里没有 小狗
        first = self.keep(hard(session_id=7, t0=100.0, t=112.34, found=found))
        self.assertEqual(first.index, 123)  # 场次开始后 12.34 s，以十分之一秒计
        self.assertTrue(first.video_name.startswith("打地鼠低置信度 第7次 "), first.video_name)
        video = self.video(first.video_key)
        self.assertEqual((video["source"], video["name"], video["status"]), ("whack_lowconf", first.video_name, "ready"))
        self.assertEqual((video["fps"], video["interval_seconds"], video["width"], video["height"]), (10.0, 0.1, 320, 148))
        self.assertEqual((video["frame_count"], video["suggested_count"], video["duration_seconds"]), (1, 1, 12.4))
        annotation = self.annotation(first.video_key, 123)
        self.assertEqual(annotation["status"], "suggested")
        self.assertEqual([(box["class_id"], box["confidence"]) for box in annotation["boxes"]], [(0, 0.9), (1, 0.3)])
        x1, y1, x2, y2 = KEY_BOX
        self.assertEqual([round(annotation["boxes"][1][name], 4) for name in ("x1", "y1", "x2", "y2")], [x1, y1, x2, y2])

        # 场次的下一个：同一个视频；在同一个十分之一秒内，下一个编号
        second = self.keep(hard(session_id=7, t0=100.0, t=112.33, found=found[1:]))
        self.assertEqual((second.video_key, second.index), (first.video_key, 124))
        video = self.video(first.video_key)
        self.assertEqual((video["frame_count"], video["suggested_count"], video["duration_seconds"]), (2, 2, 12.5))
        sizes = [len(self.client.get(f"/api/videos/{first.video_key}/frames/{index}/image").content) for index in (123, 124)]
        self.assertEqual(video["size_bytes"], sum(sizes))
        # 像任何建议一样确认后，它们进入数据集
        self.assertEqual(self.client.post(f"/api/videos/{first.video_key}/suggestions/confirm").status_code, 200)
        self.assertEqual(self.video(first.video_key)["done_count"], 2)

    def test_deleting_pictures_makes_the_video_smaller(self) -> None:
        first = self.keep(hard(session_id=7, t=105.0))
        self.keep(hard(session_id=7, t=107.0))
        key = first.video_key
        sizes = {index: len(self.client.get(f"/api/videos/{key}/frames/{index}/image").content) for index in (50, 70)}
        self.assertEqual(self.video(key)["size_bytes"], sum(sizes.values()))
        response = self.client.post(f"/api/videos/{key}/frames/delete", json={"indexes": [50]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["video"]["size_bytes"], sizes[70])
        self.assertEqual(self.video(key)["size_bytes"], sizes[70])
        # 之后存进来的加在剩下的上面
        self.assertEqual(self.keep(hard(session_id=7, t=109.0)).video_key, key)
        added = len(self.client.get(f"/api/videos/{key}/frames/90/image").content)
        self.assertEqual(self.video(key)["size_bytes"], sizes[70] + added)
        # 全删掉：0
        response = self.client.post(f"/api/videos/{key}/frames/delete", json={"indexes": [70, 90]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()["video"]["frame_count"], response.json()["video"]["size_bytes"]), (0, 0))

    def test_classes_the_save_directory_does_not_have_are_left_out(self) -> None:
        kept = self.keep(hard(found=(detection(KEY, KEY_BOX, 0.3),)))
        video = self.video(kept.video_key)
        self.assertEqual((video["frame_count"], video["suggested_count"]), (1, 0))
        annotation = self.annotation(kept.video_key, kept.index)
        self.assertEqual((annotation["status"], annotation["boxes"]), ("pending", []))

    def test_a_new_video_when_it_has_to_be(self) -> None:
        first = self.keep(hard(session_id=1, t=105.0))
        self.assertEqual(self.keep(hard(session_id=1, t=107.0)).video_key, first.video_key)
        second = self.keep(hard(session_id=2, t=105.0))  # 下一个场次
        self.assertNotEqual(second.video_key, first.video_key)
        turned = self.keep(hard(session_id=2, t=107.0, size=(148, 320)))  # 一个视频一种画面尺寸
        self.assertNotEqual(turned.video_key, second.video_key)
        self.assertEqual((self.video(turned.video_key)["width"], self.video(turned.video_key)["height"]), (148, 320))
        response = self.client.delete(f"/api/videos/{turned.video_key}")  # 期间在页面上被删除
        self.assertEqual(response.status_code, 200, response.text)
        again = self.keep(hard(session_id=2, t=109.0, size=(148, 320)))
        self.assertNotEqual(again.video_key, turned.video_key)
        self.assertEqual(self.video(again.video_key)["frame_count"], 1)
        other = self.temp / "另一个 位置"  # 另一个保存位置
        self.assertEqual(self.client.put("/api/workspace", json={"path": str(other)}).status_code, 200)
        moved = self.keep(hard(session_id=2, t=111.0, size=(148, 320)))
        self.assertNotEqual(moved.video_key, again.video_key)
        self.assertTrue((other / "videos" / f"{moved.video_key}.json").is_file())
        self.assertEqual(len(self.client.get("/api/videos").json()["videos"]), 1)

    def test_a_full_disk_writes_nothing(self) -> None:
        with mock.patch("app.services.keep_hard_frames.shutil.disk_usage", return_value=mock.Mock(free=2**20)):
            with self.assertRaises(errors.AppError) as caught:
                self.keep(hard())
        self.assertEqual(caught.exception.code, "INSUFFICIENT_STORAGE")
        self.assertIn("低置信度截图没有保存", caught.exception.detail)
        self.assertEqual(self.client.get("/api/videos").json()["videos"], [])

    def test_a_first_frame_that_fails_leaves_nothing_behind(self) -> None:
        self.add_classes("钥匙奖励")
        with mock.patch.object(self.use_case._videos, "save", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(errors.AppError) as caught:
                self.keep(hard())
        self.assertEqual(caught.exception.code, "STORAGE_ERROR")
        self.assertEqual(list((self.save_dir / "images").iterdir()), [])
        self.assertEqual(list((self.save_dir / "labels").iterdir()), [])
        kept = self.keep(hard())  # 下一个开始这个视频
        self.assertEqual(self.video(kept.video_key)["suggested_count"], 1)


class UnsureDetector(GameDetector):
    """游戏的模型，它在每一帧中也会看到它不确定的东西；记住它被要求
    有多确定。"""

    def __init__(self, game: FakeGame, unsure: list) -> None:
        super().__init__(game)
        self.unsure = list(unsure)
        self.asked: list[float] = []

    def detect(self, image: np.ndarray, confidence: float, classes) -> list:
        self.asked.append(confidence)
        found = super().detect(image, confidence, classes)
        found += [item for item in self.unsure if item.confidence >= confidence and item.class_id in classes]
        return sorted(found, key=lambda item: -item.confidence)


class EngineCase(WhackCase):
    """点击期间的循环。"""

    FLOOR = 0.30  # 跟踪器跟踪的内容：默认 min(confidence, effect_confidence)

    def test_unsure_frames_of_a_session_become_a_video(self) -> None:
        self.fast()
        self.client.put("/api/whack/config", json={"lowconf_max_frames": 1})
        self.add_classes("老鼠", "钥匙奖励")
        game = FakeGame(script=[Spawn(1.0, 2, MOUSE, 2)])
        # 如果足够确定，跟踪器会把它当作屏幕上的奖励（期间不点击）的钥匙
        detector = UnsureDetector(game, [detection(KEY, (0.45, 0.02, 0.55, 0.12), 0.2)])
        self.connect(game, detector)
        time.sleep(0.3)
        self.assertEqual(self.status()["lowconf"], {"session_id": None, "saved": 0, "full": False, "video_key": None,
                                                    "video_name": None, "dropped": 0, "error": None})
        self.assertEqual(set(detector.asked), {self.FLOOR})  # 没有在点击：不再要求更多

        session = self.client.post("/api/whack/start").json()["session"]["id"]
        lowconf = self.wait_for(lambda status: status["lowconf"]["saved"] >= 1)["lowconf"]
        self.assertEqual((lowconf["session_id"], lowconf["dropped"], lowconf["error"]), (session, 0, None))
        self.assertIn(0.15, detector.asked)
        self.wait_for(lambda status: status["lowconf"]["full"])
        # 不确定的钥匙没有被跟踪：老鼠照样被打掉
        self.wait_for(lambda status: bool(game.kills))
        self.assertFalse(self.status()["reward_showing"])
        self.client.post("/api/whack/stop")

        video = next(video for video in self.client.get("/api/videos").json()["videos"]
                     if video["key"] == lowconf["video_key"])
        self.assertEqual((video["source"], video["name"], video["frame_count"]),
                         ("whack_lowconf", lowconf["video_name"], 1))
        self.assertTrue(video["name"].startswith(f"打地鼠低置信度 第{session}次 "), video["name"])
        [frame] = self.client.get(f"/api/videos/{video['key']}/frames").json()["frames"]
        annotation = self.client.get(f"/api/videos/{video['key']}/frames/{frame['index']}/annotation").json()
        self.assertEqual(annotation["status"], "suggested")
        self.assertIn((1, 0.2), [(box["class_id"], box["confidence"]) for box in annotation["boxes"]])

    def test_off(self) -> None:
        self.fast()
        self.client.put("/api/whack/config", json={"lowconf": False})
        game = FakeGame(script=[])
        detector = UnsureDetector(game, [detection(KEY, KEY_BOX, 0.2)])
        self.connect(game, detector)
        self.client.post("/api/whack/start")
        time.sleep(0.5)
        self.assertEqual(set(detector.asked), {self.FLOOR})
        self.assertEqual(self.status()["lowconf"]["saved"], 0)
        self.assertEqual(self.client.get("/api/videos").json()["videos"], [])

    def test_classes_left_out(self) -> None:
        self.fast()
        self.client.put("/api/whack/config", json={"lowconf_skip_classes": ["钥匙奖励"]})
        game = FakeGame(script=[])
        detector = UnsureDetector(game, [detection(KEY, KEY_BOX, 0.2)])
        self.connect(game, detector)
        session = self.client.post("/api/whack/start").json()["session"]["id"]
        self.wait_for(lambda status: 0.15 in detector.asked)  # 照样向模型要不太确定的框
        time.sleep(0.5)
        self.assertTrue(self.engine.hard.flush())
        self.assertEqual(self.status()["lowconf"]["saved"], 0)
        self.assertEqual(self.client.get("/api/videos").json()["videos"], [])
        # 点击中改了立即生效：又看它了，就存
        self.client.put("/api/whack/config", json={"lowconf_skip_classes": []})
        lowconf = self.wait_for(lambda status: status["lowconf"]["saved"] >= 1)["lowconf"]
        self.assertEqual(lowconf["session_id"], session)
        self.client.post("/api/whack/stop")


if __name__ == "__main__":
    unittest.main()
