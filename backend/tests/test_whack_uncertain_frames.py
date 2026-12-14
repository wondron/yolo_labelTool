"""不确定的画面：记成不确定的动物的画面进保存位置，用来标注（app.services.keep_uncertain_frames）。"""

from __future__ import annotations

import dataclasses
import tempfile
import typing
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from app.core import errors
from app.core.enums import MoleOutcome
from app.schemas.whack import UncertainReasonWire
from app.services.whack import tracker
from app.services.whack.config import DEFAULT_UNCERTAIN_REASONS, UNCERTAIN_REASONS, config_from_json
from app.services.whack.store import SessionClock, UncertainShots, WhackStore
from tests.support import AppCase
from tests.test_whack_store import INFO, settled

T_START = 100.0


def picture(value: int, size: tuple[int, int] = (320, 148)) -> np.ndarray:
    """一张纯色的画面，value 区分是哪一张。"""
    width, height = size
    return np.full((height, width, 3), value, np.uint8)


def uncertain(session_id: int, at: float, *, uid: int = 1, image: np.ndarray | None = None,
              reason: str = "vanished_early"):
    """在场次时钟 T_START + at 首次出现的不确定的动物：t_confirm 是 at + 0.1，最后看到是 at + 2.0。"""
    base = settled(session_id, "老鼠", 0, MoleOutcome.UNCERTAIN, reason=reason, uid=uid, at=T_START + at)
    image = picture(40) if image is None else image
    return dataclasses.replace(base, image_appear=image, image_last=picture(200), image_effect=None)


def missed(mole, at: float, value: int = 150):
    """加上「第一帧没看到它」的那一张，在场次时钟 T_START + at。"""
    return dataclasses.replace(mole, image_vanish=picture(value), t_vanish=T_START + at)


def shade(jpeg: bytes) -> int:
    """解出来的画面的平均亮度：认出是哪一张。"""
    return round(float(cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE).mean()))


class StoreHandsCase(unittest.TestCase):
    """whack.db 的写入线程把要拿去标注的动物的原始画面交出去。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 不确定 ")
        self.addCleanup(directory.cleanup)
        self.store = WhackStore(Path(directory.name) / "数据")
        self.addCleanup(self.store.close)
        self.handed: list[UncertainShots] = []
        self.store.uncertain_sink = self.handed.append

    def test_the_moles_to_label_are_handed_over_raw(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        mole = dataclasses.replace(missed(uncertain(session, 5.0), 7.03), image_effect=picture(90),
                                   t_effect=T_START + 7.0)
        self.store.record(mole, keyframes=True, to_label=True)
        self.store.record(uncertain(session, 9.0, uid=2), keyframes=True)  # 没说要拿去标注：只存关键帧
        self.store.record(uncertain(session, 13.0, uid=3), keyframes=False, to_label=True)  # 不存关键帧的也交
        self.assertTrue(self.store.flush())
        self.assertEqual(len(self.handed), 2)
        shots = self.handed[0]
        self.assertEqual((shots.session.session_id, shots.session.t_start), (session, T_START))
        self.assertTrue(shots.session.started_at)
        # 第一帧没看到它的那一张在最前面，然后是确认出现时、特效；最后看到时的那一张不交
        self.assertEqual([round(t - T_START, 2) for t, _ in shots.shots], [7.03, 5.1, 7.0])
        # 原样交出：关键帧上画的框不在这些画面上
        sources = (mole.image_vanish, mole.image_appear, mole.image_effect)
        self.assertEqual([image is source for (_, image), source in zip(shots.shots, sources)], [True] * 3)
        # 跟踪器没有「第一帧没看到它」的那一张、也没有特效的：只有确认出现时
        self.assertEqual([round(t - T_START, 2) for t, _ in self.handed[1].shots], [13.1])
        self.assertEqual(set(self.store.event(3)["keyframes"].values()), {None})

    def test_a_sink_that_fails_does_not_touch_the_records(self) -> None:
        self.store.uncertain_sink = mock.Mock(side_effect=[errors.storage_error(OSError(28, "No space")), None])
        session = self.store.begin_session(INFO, T_START)
        self.store.record(uncertain(session, 5.0), keyframes=True, to_label=True)
        self.assertTrue(self.store.flush())
        self.store.record(uncertain(session, 9.0, uid=2), keyframes=True, to_label=True)
        self.assertTrue(self.store.flush())
        self.assertEqual(self.store.uncertain_sink.call_count, 2)
        self.assertIsNone(self.store.error)
        self.assertEqual(len(self.store.events(result="uncertain")), 2)

    def test_the_keyframes_of_the_uncertain_moles(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.store.record(uncertain(session, 9.0, uid=2, reason="left"), keyframes=True)
        self.store.record(uncertain(session, 5.0), keyframes=True)
        self.store.record(uncertain(session, 12.0, uid=3), keyframes=False)
        self.store.record(settled(session, "老鼠", 2, at=T_START + 11.0, uid=4), keyframes=True)
        self.assertTrue(self.store.flush())
        found = self.store.uncertain_keyframes()
        self.assertEqual([round(item.t - T_START, 2) for item in found], [5.1, 9.1])  # 按时间
        self.assertEqual([item.reason for item in found], ["vanished_early", "left"])
        self.assertTrue(all(item.path.is_file() and item.path.name.endswith("_appear.jpg") for item in found))
        self.assertEqual({item.session.session_id for item in found}, {session})


class UncertainFramesCase(AppCase):
    """进保存位置：每次点击一个视频，帧号是开始点击后的第几个 0.1 秒。"""

    def setUp(self) -> None:
        super().setUp()
        self.engine = self.client.app.state.runtime.whack
        self.store = self.engine.store

    def record(self, *moles) -> None:
        """像这个功能出现之前的记录：存了关键帧，点击时没有放进保存位置。"""
        for mole in moles:
            self.store.record(mole, keyframes=True)
        self.assertTrue(self.store.flush())

    def tap(self, *moles) -> None:
        """像点击时那样记下：存不存关键帧、拿不拿去标注由引擎按设置定。"""
        for mole in moles:
            self.engine._record(mole)
        self.assertTrue(self.store.flush())

    def configure(self, **changes) -> dict:
        response = self.client.put("/api/whack/config", json=changes)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["config"]

    def put_records(self) -> dict:
        response = self.client.post("/api/whack/data/uncertain-frames")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def videos(self) -> list[dict]:
        return [video for video in self.client.get("/api/videos").json()["videos"] if video["source"] == "whack_uncertain"]

    def frames(self, key: str) -> list[int]:
        return [frame["index"] for frame in self.client.get(f"/api/videos/{key}/frames").json()["frames"]]

    def image(self, key: str, index: int) -> bytes:
        response = self.client.get(f"/api/videos/{key}/frames/{index}/image")
        self.assertEqual(response.status_code, 200, response.text)
        return response.content

    def delete(self, key: str, *indexes: int) -> dict:
        response = self.client.post(f"/api/videos/{key}/frames/delete", json={"indexes": list(indexes)})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["video"]

    def test_the_records_go_in_once(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(
            uncertain(session, 12.34, image=picture(40)),
            uncertain(session, 12.34, uid=2, image=picture(40)),  # 同一帧里确认的另一只
            uncertain(session, 20.0, uid=3, image=picture(120)),
            uncertain(session, -3.0, uid=4),  # 开始点击之前
            uncertain(session, 25.0, uid=5, reason="left"),  # 自己走了的：这种原因默认不放
            settled(session, "老鼠", 2, at=T_START + 30.0, uid=6),  # 打掉的：不放
        )
        result = self.put_records()
        self.assertEqual(result, {"ok": True, "videos": 1, "added": 2, "existing": 1, "before_start": 1,
                                  "missing": 0, "other_size": 0, "other_reason": 1})
        [video] = self.videos()
        self.assertTrue(video["name"].startswith(f"打地鼠不确定 第{session}次 "), video["name"])
        self.assertEqual((video["status"], video["fps"], video["width"], video["height"]), ("ready", 10.0, 320, 148))
        self.assertEqual((video["frame_count"], video["done_count"], video["suggested_count"]), (2, 0, 0))
        self.assertEqual(video["duration_seconds"], 20.2)
        self.assertEqual(self.frames(video["key"]), [124, 201])  # 开始点击后 12.44 s、20.1 s
        self.assertEqual([shade(self.image(video["key"], index)) for index in (124, 201)], [40, 120])
        self.assertEqual(video["size_bytes"], sum(len(self.image(video["key"], index)) for index in (124, 201)))
        annotation = self.client.get(f"/api/videos/{video['key']}/frames/124/annotation").json()
        self.assertEqual((annotation["status"], annotation["boxes"]), ("pending", []))

        # 再做一次：放过的不再放
        again = self.put_records()
        self.assertEqual((again["videos"], again["added"], again["existing"]), (0, 0, 3))
        self.assertEqual(len(self.videos()), 1)

        # 在页面上删掉的一张不回来，视频的大小跟着变小；下一次点击的另起一个视频
        smaller = self.delete(video["key"], 201)
        self.assertEqual((smaller["frame_count"], smaller["size_bytes"]), (1, len(self.image(video["key"], 124))))
        later = self.store.begin_session(INFO, T_START)
        self.record(uncertain(later, 1.0, uid=7))
        result = self.put_records()
        self.assertEqual((result["videos"], result["added"], result["existing"]), (1, 1, 3))
        self.assertEqual(self.frames(video["key"]), [124])
        self.assertEqual(sorted(len(self.frames(item["key"])) for item in self.videos()), [1, 1])

    def test_videos_are_listed_by_when_their_session_started(self) -> None:
        # 一次放进几个场次：按场次开始的时间排，最新的在前（不是按名字）
        runtime = self.client.app.state.runtime
        for when, session_id in (("2026-12-11T22:30:46-07:00", 9), ("2026-12-12T01:00:00-07:00", 45)):
            clock = SessionClock(session_id, when, T_START)
            shots = UncertainShots(clock, ((T_START + 1.0, picture(40)),))
            runtime.keep_uncertain_frames.keep(runtime.workspaces.require(), shots)
        names = [video["name"] for video in self.videos()]
        self.assertEqual(names, ["打地鼠不确定 第45次 2026-12-12 01:00:00", "打地鼠不确定 第9次 2026-12-11 22:30:46"])
        self.assertEqual(self.videos()[0]["imported_at"], "2026-12-12T08:00:00+00:00")

    def test_pictures_that_cannot_go_in(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(uncertain(session, 1.0), uncertain(session, 2.0, uid=2, image=picture(40, (148, 320))),
                    uncertain(session, 3.0, uid=3))
        gone = next(item.path for item in self.store.uncertain_keyframes() if item.mole_id == 3)
        gone.unlink()  # 中途被移进了回收站
        result = self.put_records()
        self.assertEqual((result["added"], result["other_size"], result["missing"]), (1, 1, 1))

    def test_a_video_deleted_on_the_page_comes_back_when_asked_for(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(uncertain(session, 1.0))
        self.put_records()
        [video] = self.videos()
        self.assertEqual(self.client.delete(f"/api/videos/{video['key']}").status_code, 200)
        self.assertEqual(self.put_records()["added"], 1)
        [back] = self.videos()
        self.assertEqual((back["key"], back["frame_count"]), (video["key"], 1))

    def test_while_tapping_the_raw_pictures_go_in(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        mole = dataclasses.replace(uncertain(session, 5.0, image=picture(40)), image_effect=picture(90),
                                   t_effect=T_START + 7.0)
        # 第一帧没看到它的那一张和特效同一个 0.1 秒：只放得下一张，留模型没认出的那张
        same = dataclasses.replace(missed(uncertain(session, 20.0, uid=2, image=picture(60)), 22.03),
                                   image_effect=picture(90), t_effect=T_START + 22.0)
        # 隔得开就都放
        apart = missed(uncertain(session, 30.0, uid=3, image=picture(80)), 32.3, 170)
        self.tap(mole, same, apart, settled(session, "老鼠", 2, at=T_START + 40.0, uid=4))  # 打掉的不放
        [video] = self.videos()
        self.assertEqual(self.frames(video["key"]), [51, 70, 201, 220, 301, 323])
        # 不带框，也没有最后看到它的那一张（亮度 200）：它是第一帧没看到它的前一帧，几乎一样
        self.assertEqual([shade(self.image(video["key"], index)) for index in (51, 70, 201, 220, 301, 323)],
                         [40, 90, 60, 150, 80, 170])
        self.assertEqual(video["size_bytes"],
                         sum(len(self.image(video["key"], index)) for index in self.frames(video["key"])))
        self.assertEqual(video["duration_seconds"], 32.4)
        # 从记录里放：确认出现时的那几张已经在了
        result = self.put_records()
        self.assertEqual((result["added"], result["existing"]), (0, 3))

    def test_switched_off_nothing_goes_in_while_tapping(self) -> None:
        self.assertFalse(self.configure(uncertain_frames=False)["uncertain_frames"])
        session = self.store.begin_session(INFO, T_START)
        self.tap(uncertain(session, 5.0))
        self.assertEqual(self.videos(), [])
        # 关键帧照样存着，之后还能从记录里放：那个按钮不看这个开关
        self.assertEqual(self.put_records()["added"], 1)
        # 打开之后的才放
        self.configure(uncertain_frames=True)
        self.tap(uncertain(session, 9.0, uid=2))
        [video] = self.videos()
        self.assertEqual(self.frames(video["key"]), [51, 91])

    def test_it_does_not_need_the_keyframes(self) -> None:
        self.configure(keyframes="none")
        session = self.store.begin_session(INFO, T_START)
        self.tap(missed(uncertain(session, 5.0), 7.0))
        [video] = self.videos()
        self.assertEqual(self.frames(video["key"]), [51, 70])
        self.assertEqual(self.store.uncertain_keyframes(), [])  # 关键帧没有存
        self.assertEqual(self.put_records()["added"], 0)

    def test_only_the_reasons_chosen(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.tap(uncertain(session, 5.0), uncertain(session, 9.0, uid=2, reason="left"),
                 uncertain(session, 13.0, uid=3, reason="type_unclear"))
        [video] = self.videos()
        self.assertEqual(self.frames(video["key"]), [51, 131])
        result = self.put_records()
        self.assertEqual((result["added"], result["existing"], result["other_reason"]), (0, 2, 1))

        # 换一组原因：点击时和从记录里放都按新的；回来的列表按固定的顺序、不重复
        config = self.configure(uncertain_reasons=["left", "left", "vanished_early"])
        self.assertEqual(config["uncertain_reasons"], ["vanished_early", "left"])
        result = self.put_records()
        self.assertEqual((result["added"], result["existing"], result["other_reason"]), (1, 1, 1))
        self.assertEqual(self.frames(video["key"]), [51, 91, 131])
        self.tap(uncertain(session, 17.0, uid=4, reason="type_unclear"), uncertain(session, 21.0, uid=5, reason="left"))
        self.assertEqual(self.frames(video["key"]), [51, 91, 131, 211])

        # 一种都不选：哪种都不放
        self.assertEqual(self.configure(uncertain_reasons=[])["uncertain_reasons"], [])
        self.tap(uncertain(session, 25.0, uid=6))
        self.assertEqual(self.frames(video["key"]), [51, 91, 131, 211])
        result = self.put_records()
        self.assertEqual((result["added"], result["existing"], result["other_reason"]), (0, 0, 6))

    def test_a_session_keeps_only_so_many_while_tapping(self) -> None:
        self.configure(uncertain_max_frames=3)
        session = self.store.begin_session(INFO, T_START)
        # 每只两张；第二只的只放得下一张：排在前面的「第一帧没看到它」
        self.tap(missed(uncertain(session, 5.0), 7.0), missed(uncertain(session, 9.0, uid=2), 11.0))
        [video] = self.videos()
        key = video["key"]
        self.assertEqual(self.frames(key), [51, 70, 110])
        self.tap(uncertain(session, 13.0, uid=3))  # 放满了
        self.assertEqual(self.frames(key), [51, 70, 110])
        # 从记录里放的不受这个上限管，也不占名额
        self.assertEqual(self.put_records()["added"], 2)
        self.assertEqual(self.frames(key), [51, 70, 91, 110, 131])
        # 页面上删掉的不退回名额
        self.delete(key, 51, 70)
        self.tap(uncertain(session, 17.0, uid=4))
        self.assertEqual(self.frames(key), [91, 110, 131])
        # 上限调大：这一场还能再放两张
        self.configure(uncertain_max_frames=5)
        self.tap(uncertain(session, 21.0, uid=5), uncertain(session, 25.0, uid=6), uncertain(session, 29.0, uid=7))
        self.assertEqual(self.frames(key), [91, 110, 131, 211, 251])
        # 下一次点击重新数
        later = self.store.begin_session(INFO, T_START)
        self.tap(uncertain(later, 1.0, uid=8))
        self.assertEqual(sorted(len(self.frames(item["key"])) for item in self.videos()), [1, 5])

    def test_pictures_already_there_do_not_count(self) -> None:
        self.configure(uncertain_max_frames=2)
        session = self.store.begin_session(INFO, T_START)
        # 三只在同一帧里确认：同一张画面，只算一张
        self.tap(*(uncertain(session, 5.0, uid=uid) for uid in (1, 2, 3)), uncertain(session, 9.0, uid=4),
                 uncertain(session, 13.0, uid=5))
        [video] = self.videos()
        self.assertEqual(self.frames(video["key"]), [51, 91])

    def test_a_full_disk(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(uncertain(session, 1.0))
        with mock.patch("app.services.keep_uncertain_frames.shutil.disk_usage", return_value=mock.Mock(free=2**20)):
            response = self.client.post("/api/whack/data/uncertain-frames")
        self.assertEqual(response.status_code, 507, response.text)
        self.assertIn("不确定的画面没有放完", response.json()["detail"])
        self.assertEqual(self.videos(), [])  # 一张都没放成：不留空视频
        self.assertEqual(self.put_records()["added"], 1)

    def test_what_went_in_before_the_disk_filled_up_counts(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(uncertain(session, 1.0), uncertain(session, 5.0, uid=2))
        usage = mock.Mock(side_effect=[mock.Mock(free=2**40), mock.Mock(free=2**20)])
        with mock.patch("app.services.keep_uncertain_frames.shutil.disk_usage", usage):
            response = self.client.post("/api/whack/data/uncertain-frames")
        self.assertEqual(response.status_code, 507, response.text)
        [video] = self.videos()  # 放进去的那一张留着，视频的大小和时长算上了它
        self.assertEqual(self.frames(video["key"]), [11])
        self.assertEqual((video["size_bytes"], video["duration_seconds"]), (len(self.image(video["key"], 11)), 1.2))
        self.assertEqual(self.put_records()["added"], 1)

    def test_no_records(self) -> None:
        self.assertEqual(self.put_records()["added"], 0)
        self.assertEqual(self.videos(), [])


class ConfigCase(AppCase):
    def put(self, changes: dict):
        return self.client.put("/api/whack/config", json=changes)

    def test_settings(self) -> None:
        body = self.client.get("/api/whack/config").json()
        names = ("uncertain_frames", "uncertain_max_frames", "uncertain_reasons")
        self.assertEqual([body["config"][name] for name in names],
                         [True, 100, ["vanished_early", "type_unclear", "stood_up", "boss_unresolved"]])
        self.assertEqual(body["limits"]["uncertain_max_frames"], [1, 5000])
        changes = {"uncertain_frames": False, "uncertain_max_frames": 20, "uncertain_reasons": ["hidden", "vanished_early"]}
        response = self.put(changes)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([response.json()["config"][name] for name in names], [False, 20, ["vanished_early", "hidden"]])
        for wrong in ({"uncertain_max_frames": 0}, {"uncertain_max_frames": 5001}, {"uncertain_max_frames": 2.5},
                      {"uncertain_reasons": ["reward_block"]}, {"uncertain_reasons": ["vanished_early", "没有这种"]},
                      {"uncertain_reasons": "left"}, {"uncertain_frames": 5}):
            self.assertFails(self.put(wrong), 422, "VALIDATION_ERROR")
        # 存进了数据目录的 config.json：重启之后还是这样
        stored = self.client.app.state.runtime.whack._files.load_config()
        self.assertEqual((stored.uncertain_frames, stored.uncertain_max_frames, stored.uncertain_reasons),
                         (False, 20, ("vanished_early", "hidden")))
        # 别的设置改了不动它们
        self.assertEqual(self.put({"lowconf": False}).json()["config"]["uncertain_reasons"], ["vanished_early", "hidden"])

    def test_what_the_file_may_say(self) -> None:
        config = config_from_json({"uncertain_frames": False, "uncertain_max_frames": 7,
                                   "uncertain_reasons": ["left", "没有这种", "vanished_early", "left"]})
        self.assertEqual((config.uncertain_frames, config.uncertain_max_frames, config.uncertain_reasons),
                         (False, 7, ("vanished_early", "left")))
        self.assertEqual(config_from_json({"uncertain_reasons": []}).uncertain_reasons, ())
        # 读不懂的照默认；旧的配置文件里没有这几项
        for data in ({"uncertain_frames": "yes", "uncertain_max_frames": 0, "uncertain_reasons": "left"},
                     {"uncertain_max_frames": 5001, "uncertain_reasons": [1, 2]}, {"lowconf": False}):
            config = config_from_json(data)
            self.assertEqual((config.uncertain_frames, config.uncertain_max_frames, config.uncertain_reasons),
                             (True, 100, DEFAULT_UNCERTAIN_REASONS))

    def test_the_reasons_offered_are_the_ones_the_tracker_gives(self) -> None:
        # 三处各写了一遍：跟踪器给出的原因、设置里可以选的、接口认的
        self.assertEqual(sorted(UNCERTAIN_REASONS), sorted(set(tracker.REASONS) - {tracker.REWARD_BLOCK}))
        self.assertEqual(typing.get_args(UncertainReasonWire), UNCERTAIN_REASONS)
        self.assertLessEqual(set(DEFAULT_UNCERTAIN_REASONS), set(UNCERTAIN_REASONS))


if __name__ == "__main__":
    unittest.main()
