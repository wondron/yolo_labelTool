"""通过真实 API 和真实文件上传、抽帧、浏览和删除视频。"""

import json
import time
import unittest
from unittest.mock import patch

from app.clients import video_reader
from app.core.config.settings import VideoSettings
from tests.support import AppCase, box


class ImportTest(AppCase):
    def test_frames_land_in_the_save_directory(self):
        video = self.import_video(frames=50, fps=10)  # 5 秒，每秒一帧
        key = video["key"]
        self.assertRegex(key, r"^厨房_01_[0-9a-f]{8}$")
        self.assertEqual((video["frame_count"], video["added"], video["done_count"]), (5, 5, 0))
        self.assertEqual((video["width"], video["height"], video["progress"]), (320, 180, 1.0))
        self.assertIsNone(video["warning"])

        images = sorted(path.name for path in (self.save_dir / "images" / key).iterdir())
        self.assertEqual(images, [f"{key}_{index:06d}.jpg" for index in (0, 10, 20, 30, 40)])
        self.assertTrue((self.save_dir / "videos" / f"{key}.json").is_file())
        self.assertEqual(list((self.save_dir / ".cache" / "uploads").iterdir()), [])  # 上传的文件已不在

        frames = self.client.get(f"/api/videos/{key}/frames").json()["frames"]
        self.assertEqual([frame["index"] for frame in frames], [0, 10, 20, 30, 40])
        self.assertEqual([frame["seconds"] for frame in frames], [0, 1, 2, 3, 4])
        self.assertEqual({frame["status"] for frame in frames}, {"pending"})

    def test_image_and_thumbnail(self):
        key = self.import_video(size=(640, 360))["key"]
        for kind, width in (("image", 640), ("thumb", 320)):
            response = self.client.get(f"/api/videos/{key}/frames/10/{kind}")
            self.assertEqual(response.headers["content-type"], "image/jpeg")
            image = video_reader.cv2.imdecode(video_reader.np.frombuffer(response.content, "uint8"), 1)
            self.assertEqual(image.shape[1], width)
        self.assertFails(self.client.get(f"/api/videos/{key}/frames/11/image"), 404, "FRAME_NOT_FOUND")
        self.assertFails(self.client.get(f"/api/videos/{key}/frames/11/thumb"), 404, "FRAME_NOT_FOUND")

    def test_denser_reimport_keeps_labels_and_only_adds(self):
        self.add_classes("锅")
        video = self.import_video(interval=1.0)
        self.annotate(video["key"], 10, [box()])
        # 换了名字的相同内容：仍是同一个视频
        again = self.import_video(name="另一个名字.mp4", interval=0.5)
        self.assertEqual((again["key"], again["name"]), (video["key"], "厨房 01.mp4"))
        self.assertEqual((again["frame_count"], again["added"], again["done_count"]), (10, 5, 1))
        self.assertEqual(len(self.client.get("/api/videos").json()["videos"]), 1)
        unchanged = self.import_video(interval=0.5)
        self.assertEqual((unchanged["frame_count"], unchanged["added"], unchanged["done_count"]), (10, 0, 1))

    def test_same_name_different_content_is_another_video(self):
        first = self.import_video(name="1.mp4", seed=1)
        second = self.import_video(name="1.mp4", seed=5)
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(len(self.client.get("/api/videos").json()["videos"]), 2)

    def test_saved_pictures_of_the_game_are_shown_by_its_new_name(self):
        """页面上的「打地鼠」2026-12-24 改叫「来财」：那之前存下的片段和截图，名字读出来是新的，文件和 key 不动；
        用户自己上传的视频，名字照旧。"""
        uploaded = self.import_video(name="打地鼠 教学.mp4")
        folder = self.save_dir / "videos"
        record = json.loads((folder / f"{uploaded['key']}.json").read_text(encoding="utf-8"))
        written = {}
        for source, name in (("whack_clip", "打地鼠 2026-12-13 10:00:00"), ("whack_lowconf", "打地鼠低置信度 第7次"),
                             ("whack_uncertain", "打地鼠不确定 第7次")):
            file = folder / f"打地鼠_{source}.json"
            written[file] = json.dumps({**record, "key": file.stem, "name": name, "sha256": source, "source": source},
                                       ensure_ascii=False)
            file.write_text(written[file], encoding="utf-8")
        names = {video["key"]: video["name"] for video in self.client.get("/api/videos").json()["videos"]}
        self.assertEqual(names, {uploaded["key"]: "打地鼠 教学.mp4", "打地鼠_whack_clip": "来财 2026-12-13 10:00:00",
                                 "打地鼠_whack_lowconf": "来财低置信度 第7次",
                                 "打地鼠_whack_uncertain": "来财不确定 第7次"})
        self.assertEqual({file: file.read_text(encoding="utf-8") for file in written}, written)

    def test_rejected_uploads_leave_nothing_behind(self):
        self.assertFails(self.upload(b"x", name="a.txt"), 415, "UNSUPPORTED_MEDIA_TYPE")
        self.assertFails(self.upload(b"x", name="noextension"), 415, "UNSUPPORTED_MEDIA_TYPE")
        self.assertFails(self.upload(b""), 400, "EMPTY_FILE")
        self.assertFails(self.upload(b"not a video" * 999), 422, "VIDEO_UNREADABLE")
        self.assertFails(self.upload(b"x", interval=0), 422, "VALIDATION_ERROR")
        self.assertEqual(self.client.get("/api/videos").json()["videos"], [])
        self.assertEqual(list((self.save_dir / ".cache" / "uploads").iterdir()), [])

    def test_damaged_tail_is_reported(self):
        data = self.video_bytes(frames=300, fps=10)
        with patch.object(video_reader.SampleReader, "_seconds", lambda self, capture, index, fps: index / 100):
            key = self.upload(data).json()["video"]["key"]  # 300 帧，看起来像 30 秒中的 3 帧
            video = self.wait(key)
        self.assertEqual(video["status"], "ready")
        self.assertIn("标称 30 秒，只解码到第 3 秒", video["warning"])

    def test_interrupted_import_is_shown_and_continues(self):
        data = self.video_bytes(frames=300, fps=10)
        real = video_reader.encode_jpeg

        def slow(image, quality):
            time.sleep(0.05)
            return real(image, quality)

        with patch("app.services.extract_frames.encode_jpeg", slow):
            key = self.upload(data, interval=0.1).json()["video"]["key"]
            while not self.client.get("/api/videos").json()["videos"][0]["frame_count"]:
                time.sleep(0.01)
            self.assertFails(self.upload(data, interval=0.1), 409, "VIDEO_BUSY")
            self.client.__exit__(None, None, None)  # 服务在中途停止
        self.client = self.start()
        video = self.client.get("/api/videos").json()["videos"][0]
        self.assertEqual(video["status"], "interrupted")
        before = video["frame_count"]
        self.assertLess(before, 300)
        self.upload(data, interval=0.1)
        video = self.wait(key)
        self.assertEqual((video["status"], video["frame_count"], video["added"]), ("ready", 300, 300 - before))


class FrameLimitTest(AppCase):
    video_settings = VideoSettings(max_frames_per_video=10)

    def test_too_small_interval_is_refused_with_a_usable_one(self):
        data = self.video_bytes(frames=50, fps=10)
        body = self.assertFails(self.upload(data, interval=0.2), 422, "TOO_MANY_FRAMES")
        self.assertIn("调到 0.5 秒以上", body["detail"])
        video = self.wait(self.upload(data, interval=0.5).json()["video"]["key"])
        self.assertEqual((video["status"], video["frame_count"]), ("ready", 10))

    def test_limit_holds_when_the_duration_is_wrong(self):
        data = self.video_bytes(frames=50, fps=10)
        info = video_reader.VideoInfo(320, 180, 10.0, 0.0)  # 没有声明时长的文件
        with patch("app.services.import_video.probe_video", return_value=info):
            video = self.wait(self.upload(data, interval=0.1).json()["video"]["key"])
        self.assertEqual((video["status"], video["frame_count"]), ("failed", 10))
        self.assertIn("达到单个视频的上限", video["error"])


class DeleteTest(AppCase):
    def test_delete_removes_every_file_of_the_video(self):
        self.add_classes("锅")
        gone, kept = self.import_video(name="a.mp4", seed=1)["key"], self.import_video(name="b.mp4", seed=5)["key"]
        self.annotate(gone, 0, [box()])
        self.client.get(f"/api/videos/{gone}/frames/0/thumb")
        self.assertEqual(self.client.delete(f"/api/videos/{gone}").json(), {"ok": True, "deleted": gone})
        self.assertEqual([path for path in self.save_dir.rglob("*") if gone in path.name], [])
        self.assertEqual([video["key"] for video in self.client.get("/api/videos").json()["videos"]], [kept])
        self.assertFails(self.client.delete(f"/api/videos/{gone}"), 404, "VIDEO_NOT_FOUND")

    def test_delete_stops_a_running_extraction(self):
        data = self.video_bytes(frames=300, fps=10)
        real = video_reader.encode_jpeg

        def slow(image, quality):
            time.sleep(0.02)
            return real(image, quality)

        with patch("app.services.extract_frames.encode_jpeg", slow):
            key = self.upload(data, interval=0.1).json()["video"]["key"]
            while not self.client.get("/api/videos").json()["videos"][0]["frame_count"]:
                time.sleep(0.01)
            self.assertEqual(self.client.delete(f"/api/videos/{key}").status_code, 200)
        self.assertEqual(self.client.get("/api/videos").json()["videos"], [])
        self.assertEqual([path for path in self.save_dir.rglob("*") if key in path.name], [])
        self.assertEqual(list((self.save_dir / ".cache" / "uploads").iterdir()), [])
        video = self.import_video(frames=20, fps=10)  # worker 仍然存活
        self.assertEqual(video["frame_count"], 2)

    def test_keys_cannot_leave_the_save_directory(self):
        outside = self.temp / "precious"
        outside.mkdir()
        for key in ("..%2F..%2Fprecious", "..", "%2e%2e", "a.b", "a%5Cb"):
            response = self.client.delete(f"/api/videos/{key}")
            self.assertIn(response.status_code, (404, 405, 422), key)
        self.assertTrue(outside.is_dir())


if __name__ == "__main__":
    unittest.main()
