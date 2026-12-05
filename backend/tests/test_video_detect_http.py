"""Self-check for /api/video-detect (not acceptance)."""

from __future__ import annotations

import dataclasses
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.bootstrap.application import create_app
from app.core.config.constant import OUTPUT_DIR
from app.core.config.settings import AutoLabelSettings, LoggingSettings, Settings, StorageSettings
from app.core.enums import VideoDetectStatus
from tests.support import AppCase, make_video

try:
    import onnxruntime  # noqa: F401

    from tests.onnx_models import save_colour_model
except ImportError:  # pragma: no cover
    save_colour_model = None


@unittest.skipIf(save_colour_model is None, "onnxruntime/onnx not installed")
class VideoDetectHttpTest(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.model = self.temp / "demo.onnx"
        save_colour_model(self.model, names={0: "pot", 1: "pan", 2: "bowl"})
        # Point default model at the tiny fixture (do not touch repo yolo26.onnx).
        self._orig_settings = self.client.app.state.runtime.settings
        runtime = self.client.app.state.runtime
        runtime.settings = dataclasses.replace(
            runtime.settings,
            auto_label=dataclasses.replace(runtime.settings.auto_label, model_path=self.model, use_gpu=False),
        )
        runtime.video_detect._auto_label = runtime.settings.auto_label
        runtime.video_detect._mux_visible_seconds = 0
        self.detect_root = OUTPUT_DIR / "video-detect"
        self.workspace_images = self.save_dir / "images"
        self.workspace_labels = self.save_dir / "labels"
        self._images_before = self._tree_names(self.workspace_images)
        self._labels_before = self._tree_names(self.workspace_labels)

    def _tree_names(self, root: Path) -> set[str]:
        if not root.exists():
            return set()
        return {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()}

    def upload_source(self, *, frames: int = 8, fps: float = 8.0, name: str = "demo.mp4"):
        data = make_video(self.temp / "vd-source.mp4", frames=frames, fps=fps, size=(160, 96), seed=3)
        return self.client.post("/api/video-detect/source", params={"name": name}, content=data)

    def wait_job(self, timeout: float = 30.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.client.get("/api/video-detect").json()["job"]
            if job is None:
                time.sleep(0.02)
                continue
            if job["status"] not in ("starting", "running", "cancelling"):
                return job
            time.sleep(0.05)
        self.fail("video-detect job did not finish")

    def test_get_without_workspace_dependency(self):
        # Clear workspace so WorkspaceDep would 503; this resource must still work.
        runtime = self.client.app.state.runtime
        runtime.workspaces._current = None
        runtime.workspaces.problem = "test: no workspace"
        response = self.client.get("/api/video-detect")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["defaults"]["model_name"], self.model.name)
        self.assertEqual(body["defaults"]["confidence"], 0.25)
        self.assertIsNone(body["source"])
        self.assertIsNone(body["job"])
        # Workspace-bound route still 503
        self.assertFails(self.client.get("/api/videos"), 503, "WORKSPACE_UNAVAILABLE")

    def test_upload_start_result_urls_and_no_workspace_writes(self):
        runtime = self.client.app.state.runtime
        runtime.workspaces._current = None
        runtime.workspaces.problem = "test: no workspace"

        uploaded = self.upload_source()
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        source = uploaded.json()["source"]
        self.assertTrue(source["id"].startswith("vdsrc_"))
        self.assertNotIn(":\\", str(uploaded.json()))
        self.assertNotIn("D:\\", str(uploaded.json()).upper())

        started = self.client.post(
            "/api/video-detect",
            json={"source_id": source["id"], "confidence": 0.1, "model_path": str(self.model)},
        )
        self.assertEqual(started.status_code, 202, started.text)
        job = started.json()["job"]
        self.assertEqual(job["status"], "starting")
        self.assertEqual(job["model_source"], "custom")
        self.assertEqual(job["model_name"], self.model.name)
        self.assertNotIn(":\\", started.text)

        finished = self.wait_job()
        self.assertEqual(finished["status"], "finished", finished)
        self.assertTrue(finished["result_ready"])
        self.assertEqual(finished["result_url"], "/api/video-detect/result")
        self.assertEqual(finished["download_url"], "/api/video-detect/result/download")
        self.assertTrue(str(finished.get("result_name", "")).endswith(".detected.mp4"))
        blob = str(finished)
        self.assertNotIn("D:\\", blob.upper())
        self.assertNotIn("C:\\", blob.upper())
        self.assertNotIn("file://", blob.lower())

        play = self.client.get("/api/video-detect/result")
        self.assertEqual(play.status_code, 200, play.text[:200])
        self.assertIn("video/", play.headers.get("content-type", ""))
        self.assertGreater(len(play.content), 100)

        download = self.client.get("/api/video-detect/result/download")
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download.headers.get("content-disposition", ""))

        # Must not write into workspace images/labels (even if workspace later reappears).
        self.assertEqual(self._tree_names(self.workspace_images), self._images_before)
        self.assertEqual(self._tree_names(self.workspace_labels), self._labels_before)

    def test_cancel_then_play_404(self):
        uploaded = self.upload_source(frames=40, fps=10)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        source_id = uploaded.json()["source"]["id"]

        # Hold the worker after start by patching detect to wait on an event.
        release = __import__("threading").Event()
        entered = __import__("threading").Event()
        original = self.client.app.state.runtime.video_detect._process

        def slow_process(job, model_path, input_path, job_dir):
            entered.set()
            release.wait(10)
            if job.cancelled:
                with self.client.app.state.runtime.video_detect._lock:
                    job.status = VideoDetectStatus.CANCELLED
                    job.result_ready = False
                return
            return original(job, model_path, input_path, job_dir)

        with mock.patch.object(self.client.app.state.runtime.video_detect, "_process", side_effect=slow_process):
            started = self.client.post(
                "/api/video-detect",
                json={"source_id": source_id, "model_path": str(self.model)},
            )
            self.assertEqual(started.status_code, 202, started.text)
            self.assertTrue(entered.wait(5))
            cancelled = self.client.delete("/api/video-detect")
            self.assertEqual(cancelled.status_code, 200, cancelled.text)
            release.set()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                job = self.client.get("/api/video-detect").json()["job"]
                if job["status"] not in ("starting", "running", "cancelling"):
                    break
                time.sleep(0.05)
            else:
                self.fail("cancel did not settle")
            self.assertEqual(job["status"], "cancelled")
            self.assertFails(self.client.get("/api/video-detect/result"), 404, "VIDEO_DETECT_RESULT_NOT_FOUND")

    def test_busy_gates(self):
        uploaded = self.upload_source()
        source_id = uploaded.json()["source"]["id"]
        runtime = self.client.app.state.runtime

        runtime.video_detect._get_auto_label_status = lambda: "running"
        self.assertFails(
            self.client.post("/api/video-detect", json={"source_id": source_id, "model_path": str(self.model)}),
            409,
            "AUTO_LABEL_BUSY",
        )
        runtime.video_detect._get_auto_label_status = lambda: None
        runtime.video_detect._get_train_export_busy = lambda: True
        self.assertFails(
            self.client.post("/api/video-detect", json={"source_id": source_id, "model_path": str(self.model)}),
            409,
            "TRAIN_EXPORT_BUSY",
        )
        runtime.video_detect._get_train_export_busy = lambda: False

        # Self busy: start a held job then start again.
        release = __import__("threading").Event()
        entered = __import__("threading").Event()

        def hold(job, model_path, input_path, job_dir):
            entered.set()
            release.wait(10)
            with runtime.video_detect._lock:
                job.status = VideoDetectStatus.CANCELLED

        with mock.patch.object(runtime.video_detect, "_process", side_effect=hold):
            first = self.client.post(
                "/api/video-detect", json={"source_id": source_id, "model_path": str(self.model)}
            )
            self.assertEqual(first.status_code, 202, first.text)
            self.assertTrue(entered.wait(5))
            self.assertFails(
                self.client.post("/api/video-detect", json={"source_id": source_id, "model_path": str(self.model)}),
                409,
                "VIDEO_DETECT_BUSY",
            )
            self.client.delete("/api/video-detect")
            release.set()
            time.sleep(0.1)

    def test_upload_allowed_while_busy_uses_snapshot(self):
        uploaded = self.upload_source(name="first.mp4")
        first_id = uploaded.json()["source"]["id"]
        runtime = self.client.app.state.runtime
        release = __import__("threading").Event()
        entered = __import__("threading").Event()
        seen_input = {}

        def hold(job, model_path, input_path, job_dir):
            seen_input["path"] = Path(input_path)
            seen_input["exists"] = Path(input_path).is_file()
            entered.set()
            release.wait(10)
            with runtime.video_detect._lock:
                job.status = VideoDetectStatus.CANCELLED

        with mock.patch.object(runtime.video_detect, "_process", side_effect=hold):
            started = self.client.post(
                "/api/video-detect", json={"source_id": first_id, "model_path": str(self.model)}
            )
            self.assertEqual(started.status_code, 202, started.text)
            self.assertTrue(entered.wait(5))
            data = make_video(self.temp / "vd-source-2.mp4", frames=6, fps=6, size=(160, 96), seed=9)
            second = self.client.post("/api/video-detect/source", params={"name": "second.mp4"}, content=data)
            self.assertEqual(second.status_code, 201, second.text)
            self.assertNotEqual(second.json()["source"]["id"], first_id)
            self.assertTrue(seen_input.get("exists"))
            self.client.delete("/api/video-detect")
            release.set()
            time.sleep(0.1)

    def test_mux_state_visible_before_and_during_encode(self):
        """Last-frame inference is published as running + current_frame == total_frames
        before the result writer is opened, and it stays that way during encode."""
        import app.services.video_detect as video_detect_mod

        uploaded = self.upload_source(frames=12, fps=8)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        source_id = uploaded.json()["source"]["id"]
        runtime = self.client.app.state.runtime
        runtime.video_detect._mux_visible_seconds = 0
        entered = __import__("threading").Event()
        release = __import__("threading").Event()
        self.addCleanup(release.set)
        original = video_detect_mod._open_writer

        def delayed_open(*args, **kwargs):
            entered.set()
            release.wait(15)
            return original(*args, **kwargs)

        with mock.patch.object(video_detect_mod, "_open_writer", side_effect=delayed_open):
            started = self.client.post(
                "/api/video-detect",
                json={"source_id": source_id, "model_path": str(self.model)},
            )
            self.assertEqual(started.status_code, 202, started.text)
            self.assertTrue(entered.wait(20), "writer was not opened after inference")
            job = self.client.get("/api/video-detect").json()["job"]
            self.assertEqual(job["status"], "running")
            self.assertIsNotNone(job["total_frames"])
            self.assertEqual(job["current_frame"], job["total_frames"])
            self.assertGreater(job["current_frame"], 0)
            self.assertFalse(job["result_ready"])
            self.assertIn("正在生成结果视频", "\n".join(job["log_tail"]))
            for _ in range(5):
                time.sleep(0.05)
                again = self.client.get("/api/video-detect").json()["job"]
                self.assertEqual(again["status"], "running")
                self.assertEqual(again["current_frame"], again["total_frames"])
                self.assertEqual(again["id"], job["id"])
                self.assertFalse(again["result_ready"])
            release.set()
            finished = self.wait_job()
            self.assertEqual(finished["status"], "finished")
            self.assertEqual(finished["current_frame"], finished["total_frames"])
            self.assertTrue(finished["result_ready"])


class VideoDetectNoWorkspaceAppTest(unittest.TestCase):
    """Boot with a broken default save dir; video-detect must still answer."""

    @unittest.skipIf(save_colour_model is None, "onnxruntime/onnx not installed")
    def test_get_and_upload_with_unavailable_workspace(self):
        directory = tempfile.TemporaryDirectory(prefix="vd-nows-")
        self.addCleanup(directory.cleanup)
        temp = Path(directory.name)
        missing = temp / "missing-drive" / "save"
        model = temp / "m.onnx"
        save_colour_model(model)
        settings = Settings(
            storage=StorageSettings(default_save_dir=missing, choice_file=temp / "choice.txt"),
            auto_label=AutoLabelSettings(model_path=model, use_gpu=False),
            logging=LoggingSettings(log_dir=temp / "logs", save_to_file=False),
        )
        # Force open_saved failure by pointing choice at an impossible path on Windows-like roots.
        # If the empty missing path can still be created, clear current after start.
        client = TestClient(create_app(settings))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        client.app.state.runtime.workspaces._current = None
        client.app.state.runtime.workspaces.problem = "no workspace"
        client.app.state.runtime.video_detect._auto_label = client.app.state.runtime.settings.auto_label
        client.app.state.runtime.video_detect._mux_visible_seconds = 0

        response = client.get("/api/video-detect")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(response.json().get("error"), "WORKSPACE_UNAVAILABLE")

        data = make_video(temp / "clip.mp4", frames=4, fps=4, size=(128, 72))
        uploaded = client.post("/api/video-detect/source", params={"name": "clip.mp4"}, content=data)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        source_id = uploaded.json()["source"]["id"]
        started = client.post(
            "/api/video-detect",
            json={"source_id": source_id, "model_path": str(model)},
        )
        self.assertEqual(started.status_code, 202, started.text)
        self.assertNotEqual(started.json().get("error"), "WORKSPACE_UNAVAILABLE")
