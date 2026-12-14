"""不确定的画面：记成不确定的动物的画面进保存位置，用来标注（app.services.keep_uncertain_frames）。"""

from __future__ import annotations

import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from app.core import errors
from app.core.enums import MoleOutcome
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


def shade(jpeg: bytes) -> int:
    """解出来的画面的平均亮度：认出是哪一张。"""
    return round(float(cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE).mean()))


class StoreHandsCase(unittest.TestCase):
    """whack.db 的写入线程把不确定的动物的原始画面交出去。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="打地鼠 不确定 ")
        self.addCleanup(directory.cleanup)
        self.store = WhackStore(Path(directory.name) / "数据")
        self.addCleanup(self.store.close)
        self.handed: list[UncertainShots] = []
        self.store.uncertain_sink = self.handed.append

    def test_only_uncertain_moles_with_keyframes_are_handed_over_raw(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        mole = dataclasses.replace(uncertain(session, 5.0), image_effect=picture(90), t_effect=T_START + 7.0,
                                   image_vanish=picture(150), t_vanish=T_START + 7.03)
        self.store.record(mole, keyframes=True)
        self.store.record(uncertain(session, 9.0, uid=2), keyframes=False)  # 没有保留关键帧
        self.store.record(settled(session, "老鼠", 2, at=T_START + 11.0, uid=3), keyframes=True)  # 打掉的
        self.assertTrue(self.store.flush())
        self.assertEqual(len(self.handed), 1)
        shots = self.handed[0]
        self.assertEqual((shots.session.session_id, shots.session.t_start), (session, T_START))
        self.assertTrue(shots.session.started_at)
        # 第一帧没看到它的那一张在最前面，然后是确认出现时、最后看到时、特效
        self.assertEqual([round(t - T_START, 2) for t, _ in shots.shots], [7.03, 5.1, 7.0, 7.0])
        # 原样交出：关键帧上画的框不在这些画面上
        sources = (mole.image_vanish, mole.image_appear, mole.image_last, mole.image_effect)
        self.assertEqual([image is source for (_, image), source in zip(shots.shots, sources)], [True] * 4)
        self.assertEqual(int(shots.shots[2][1].max()), 200)

    def test_a_sink_that_fails_does_not_touch_the_records(self) -> None:
        self.store.uncertain_sink = mock.Mock(side_effect=[errors.storage_error(OSError(28, "No space")), None])
        session = self.store.begin_session(INFO, T_START)
        self.store.record(uncertain(session, 5.0), keyframes=True)
        self.assertTrue(self.store.flush())
        self.store.record(uncertain(session, 9.0, uid=2), keyframes=True)
        self.assertTrue(self.store.flush())
        self.assertEqual(self.store.uncertain_sink.call_count, 2)
        self.assertIsNone(self.store.error)
        self.assertEqual(len(self.store.events(result="uncertain")), 2)

    def test_the_keyframes_of_the_uncertain_moles(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.store.record(uncertain(session, 9.0, uid=2), keyframes=True)
        self.store.record(uncertain(session, 5.0), keyframes=True)
        self.store.record(uncertain(session, 12.0, uid=3), keyframes=False)
        self.store.record(settled(session, "老鼠", 2, at=T_START + 11.0, uid=4), keyframes=True)
        self.assertTrue(self.store.flush())
        found = self.store.uncertain_keyframes()
        self.assertEqual([round(item.t - T_START, 2) for item in found], [5.1, 9.1])  # 按时间
        self.assertTrue(all(item.path.is_file() and item.path.name.endswith("_appear.jpg") for item in found))
        self.assertEqual({item.session.session_id for item in found}, {session})


class UncertainFramesCase(AppCase):
    """进保存位置：每次点击一个视频，帧号是开始点击后的第几个 0.1 秒。"""

    def setUp(self) -> None:
        super().setUp()
        runtime = self.client.app.state.runtime
        self.store = runtime.whack.store
        self.live_sink = self.store.uncertain_sink

    def record(self, *moles, live: bool = False) -> None:
        """记下这些动物（保留关键帧）；live 为 False 时点击时不放：像这个功能出现之前的记录。"""
        self.store.uncertain_sink = self.live_sink if live else None
        try:
            for mole in moles:
                self.store.record(mole, keyframes=True)
            self.assertTrue(self.store.flush())
        finally:
            self.store.uncertain_sink = self.live_sink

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

    def test_the_records_go_in_once(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(
            uncertain(session, 12.34, image=picture(40)),
            uncertain(session, 12.34, uid=2, image=picture(40)),  # 同一帧里确认的另一只
            uncertain(session, 20.0, uid=3, image=picture(120)),
            uncertain(session, -3.0, uid=4, reason="started_midway"),  # 开始点击之前
            settled(session, "老鼠", 2, at=T_START + 30.0, uid=5),  # 打掉的：不放
        )
        result = self.put_records()
        self.assertEqual(result, {"ok": True, "videos": 1, "added": 2, "existing": 1, "before_start": 1,
                                  "missing": 0, "other_size": 0})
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

        # 在页面上删掉的一张不回来；下一次点击的另起一个视频
        response = self.client.post(f"/api/videos/{video['key']}/frames/delete", json={"indexes": [201]})
        self.assertEqual(response.status_code, 200, response.text)
        later = self.store.begin_session(INFO, T_START)
        self.record(uncertain(later, 1.0, uid=6))
        result = self.put_records()
        self.assertEqual((result["videos"], result["added"], result["existing"]), (1, 1, 3))
        self.assertEqual(self.frames(video["key"]), [124])
        self.assertEqual(sorted(len(self.frames(item["key"])) for item in self.videos()), [1, 1])

    def test_videos_are_listed_by_when_their_session_started(self) -> None:
        # 一次放进几个场次：按场次开始的时间排，最新的在前（不是按名字）
        for when, session_id in (("2026-12-11T22:30:46-07:00", 9), ("2026-12-12T01:00:00-07:00", 45)):
            clock = SessionClock(session_id, when, T_START)
            shots = UncertainShots(clock, ((T_START + 1.0, picture(40)),))
            self.client.app.state.runtime.keep_uncertain_frames.keep(self.client.app.state.runtime.workspaces.require(),
                                                                     shots)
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
        # 第一帧没看到它的那一张和最后看到它的同一个 0.1 秒：只放得下一张，留模型没认出的那张
        missed = dataclasses.replace(uncertain(session, 20.0, uid=2, image=picture(60)), image_vanish=picture(150),
                                     t_vanish=T_START + 22.03)
        # 隔得开就都放
        apart = dataclasses.replace(uncertain(session, 30.0, uid=3, image=picture(80)), image_vanish=picture(170),
                                    t_vanish=T_START + 32.3)
        self.record(mole, missed, apart, live=True)
        [video] = self.videos()
        # 确认出现时；最后看到时和特效同一个 0.1 秒
        self.assertEqual(self.frames(video["key"]), [51, 70, 201, 220, 301, 320, 323])
        # 不带框：最后看到它的那一张没有关键帧上的红框
        self.assertEqual([shade(self.image(video["key"], index)) for index in (51, 70, 201, 220, 301, 320, 323)],
                         [40, 200, 60, 150, 80, 200, 170])
        # 从记录里放：确认出现时的那几张已经在了
        result = self.put_records()
        self.assertEqual((result["added"], result["existing"]), (0, 3))

    def test_a_full_disk(self) -> None:
        session = self.store.begin_session(INFO, T_START)
        self.record(uncertain(session, 1.0))
        with mock.patch("app.services.keep_uncertain_frames.shutil.disk_usage", return_value=mock.Mock(free=2**20)):
            response = self.client.post("/api/whack/data/uncertain-frames")
        self.assertEqual(response.status_code, 507, response.text)
        self.assertIn("不确定的画面没有放完", response.json()["detail"])
        self.assertEqual(self.videos(), [])  # 一张都没放成：不留空视频
        self.assertEqual(self.put_records()["added"], 1)

    def test_no_records(self) -> None:
        self.assertEqual(self.put_records()["added"], 0)
        self.assertEqual(self.videos(), [])


if __name__ == "__main__":
    unittest.main()
