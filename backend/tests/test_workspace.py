"""The save directory: choosing, remembering, and living without one; config.yaml."""

import unittest
from pathlib import Path

from app.core.config.settings import AutoLabelSettings, load_settings
from tests.support import AppCase


class WorkspaceTest(AppCase):
    def test_choose_another_directory_and_come_back(self):
        self.add_classes("锅")
        self.import_video(frames=10)
        other = self.temp / "另一个 目录" / "deep"
        response = self.client.put("/api/workspace", json={"path": f'"{other}"'})  # as Explorer copies it
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(Path(response.json()["path"]), other)
        self.assertGreater(response.json()["free_bytes"], 0)
        self.assertEqual(self.client.get("/api/videos").json()["videos"], [])
        self.assertEqual(self.client.get("/api/classes").json()["classes"], [])
        self.add_classes("铲子")
        self.assertEqual((other / "classes.txt").read_text("utf-8"), "铲子\n")

        self.client = self.start()  # remembered across a restart
        self.assertEqual(Path(self.client.get("/api/workspace").json()["path"]), other)

        self.client.put("/api/workspace", json={"path": str(self.save_dir)})
        self.assertEqual(len(self.client.get("/api/videos").json()["videos"]), 1)  # nothing was moved or lost

    def test_unusable_paths_change_nothing(self):
        before = self.client.get("/api/workspace").json()["path"]
        file = self.temp / "a file"
        file.write_bytes(b"")
        for path in ("relative\\dir", "   ", str(file), str(file / "below"), "Q:\\nope\\\0"):
            self.assertFails(self.client.put("/api/workspace", json={"path": path}), 422, "WORKSPACE_INVALID")
        self.assertEqual(self.client.get("/api/workspace").json()["path"], before)
        self.assertTrue(self.client.get("/api/workspace").json()["available"])

    def test_missing_drive_is_reported_and_can_be_fixed_on_the_page(self):
        blocked = self.temp / "blocked"
        blocked.write_bytes(b"")  # a file where the directory should be
        self.save_dir = blocked / "data"
        self.client = self.start()
        state = self.client.get("/api/workspace").json()
        self.assertFalse(state["available"])
        self.assertIn("无法使用保存位置", state["problem"])
        self.assertFails(self.client.get("/api/videos"), 503, "WORKSPACE_UNAVAILABLE")
        self.assertEqual(self.client.put("/api/workspace", json={"path": str(self.temp / "ok")}).status_code, 200)
        self.assertEqual(self.client.get("/api/videos").status_code, 200)

    def test_framework_errors_use_the_envelope_too(self):
        self.assertFails(self.client.get("/api/nope"), 404, "NOT_FOUND")
        self.assertFails(self.client.put("/api/videos"), 405, "METHOD_NOT_ALLOWED")
        self.assertFails(self.client.put("/api/workspace", json={}), 422, "VALIDATION_ERROR")

    def test_other_web_sites_get_no_cors_permission(self):
        allowed = self.client.get("/api/ping", headers={"Origin": "http://localhost:5174"})
        self.assertEqual(allowed.headers["access-control-allow-origin"], "http://localhost:5174")
        other = self.client.get("/api/ping", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", other.headers)


class SettingsTest(AppCase):
    def load(self, text: str):
        path = self.temp / "config.yaml"
        path.write_text(text, "utf-8")
        return load_settings(path)

    def test_shipped_config(self):
        settings = load_settings()
        self.assertTrue(settings.storage.default_save_dir.is_absolute())
        self.assertIn("mp4", settings.video.extensions)
        self.assertEqual(settings.auto_label, AutoLabelSettings())  # what the file says is also the built-in default

    def test_values(self):
        settings = self.load("STORAGE_CONFIG: {save_dir: sub/dir}\nVIDEO_CONFIG: {extensions: [.MP4, mov], max_video_gb: 0.5}\n")
        self.assertEqual(settings.storage.default_save_dir.parts[-3:], ("backend", "sub", "dir"))
        self.assertEqual((settings.video.extensions, settings.video.max_video_bytes), (("mp4", "mov"), 2**29))
        settings = self.load("AUTO_LABEL_CONFIG: {model_path: D:/models/a.onnx, confidence: 0.4, use_gpu: false, device_id: 1}")
        self.assertEqual(settings.auto_label, AutoLabelSettings(Path("D:/models/a.onnx"), 0.4, False, 1))

    def test_mistakes_name_the_key(self):
        for text, key in (
            ("VIDEO_CONFIG: {jpeg_quality: 101}", "VIDEO_CONFIG.jpeg_quality"),
            ("VIDEO_CONFIG: {max_frames_per_video: 1.5}", "VIDEO_CONFIG.max_frames_per_video"),
            ("VIDEO_CONFIG: {default_interval_seconds: abc}", "VIDEO_CONFIG.default_interval_seconds"),
            ("VIDEO_CONFIG: {extensions: ['../x']}", "VIDEO_CONFIG.extensions"),
            ("VIDEO_CONFIG: []", "VIDEO_CONFIG"),
            ("STORAGE_CONFIG: {save_dir: ''}", "STORAGE_CONFIG.save_dir"),
            ("AUTO_LABEL_CONFIG: {model_path: }", "AUTO_LABEL_CONFIG.model_path"),
            ("AUTO_LABEL_CONFIG: {confidence: 25}", "AUTO_LABEL_CONFIG.confidence"),
            ("AUTO_LABEL_CONFIG: {use_gpu: 'no'}", "AUTO_LABEL_CONFIG.use_gpu"),
            ("AUTO_LABEL_CONFIG: {device_id: -1}", "AUTO_LABEL_CONFIG.device_id"),
            ("- a", "mapping"),
        ):
            with self.assertRaisesRegex(ValueError, key):
                self.load(text)


if __name__ == "__main__":
    unittest.main()
