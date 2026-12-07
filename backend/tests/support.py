"""Shared by the tests: the real application over a temporary save directory, and small real videos."""

from __future__ import annotations

import dataclasses
import logging
import tempfile
import time
import unittest
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.bootstrap.application import create_app
from app.core.config.settings import LoggingSettings, Settings, StorageSettings, VideoSettings, WhackSettings

logging.disable(logging.ERROR)  # the failures tested here are logged on purpose


def make_video(path: Path, *, frames: int = 50, fps: float = 10.0, size: tuple[int, int] = (320, 180), seed: int = 0) -> bytes:
    """A moving square on a plain background; seed changes the content."""
    writer = cv2.VideoWriter(str(path), cv2.CAP_FFMPEG, cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert writer.isOpened()
    width, height = size
    for index in range(frames):
        image = np.full((height, width, 3), 30 + seed * 7 % 60, np.uint8)
        x = (index * 5) % (width - 40)
        cv2.rectangle(image, (x, 60), (x + 40, 100), (0, 200, 255), -1)
        writer.write(image)
    writer.release()
    return path.read_bytes()


class AppCase(unittest.TestCase):
    """self.client talks to a running application; self.save_dir is its save directory."""

    video_settings = VideoSettings()

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="标注 test ")  # non-ASCII and a space on purpose
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.save_dir = self.temp / "保存 位置"
        self.client = self.start()

    def settings(self) -> Settings:
        return Settings(
            storage=StorageSettings(default_save_dir=self.save_dir, choice_file=self.temp / "output" / "save_dir.txt"),
            video=dataclasses.replace(self.video_settings),
            whack=WhackSettings(data_dir=self.temp / "whack"),
            logging=LoggingSettings(log_dir=self.temp / "logs", save_to_file=False),
        )

    def start(self) -> TestClient:
        client = TestClient(create_app(self.settings()))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    # -- helpers --------------------------------------------------------------------------

    def video_bytes(self, **options) -> bytes:
        return make_video(self.temp / "source.mp4", **options)

    def upload(self, data: bytes, *, name: str = "厨房 01.mp4", interval: float = 1.0):
        return self.client.post("/api/videos", params={"name": name, "interval_seconds": interval}, content=data)

    def wait(self, key: str, timeout: float = 20.0) -> dict:
        """The video once its extraction has ended."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            videos = self.client.get("/api/videos").json()["videos"]
            video = next(video for video in videos if video["key"] == key)
            if video["status"] not in ("queued", "extracting"):
                return video
            time.sleep(0.02)
        self.fail(f"extraction of {key} did not end in {timeout}s")

    def import_video(self, *, name: str = "厨房 01.mp4", interval: float = 1.0, **options) -> dict:
        response = self.upload(self.video_bytes(**options), name=name, interval=interval)
        self.assertEqual(response.status_code, 201, response.text)
        video = self.wait(response.json()["video"]["key"])
        self.assertEqual(video["status"], "ready", video)
        return video

    def add_classes(self, *names: str) -> None:
        for name in names:
            self.assertEqual(self.client.post("/api/classes", json={"name": name}).status_code, 201)

    def annotate(self, key: str, index: int, boxes: list[dict], status: str = "done"):
        url = f"/api/videos/{key}/frames/{index}/annotation"
        version = self.client.get(url).json()["version"]
        response = self.client.put(url, json={"version": version, "status": status, "boxes": boxes})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def assertFails(self, response, status: int, code: str) -> dict:
        self.assertEqual(response.status_code, status, response.text)
        body = response.json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"], code)
        self.assertEqual(body["trace_id"], response.headers["X-Trace-Id"])
        return body


def box(class_id: int = 0, x1: float = 0.1, y1: float = 0.2, x2: float = 0.5, y2: float = 0.6) -> dict:
    return {"class_id": class_id, "x1": x1, "y1": y1, "x2": x2, "y2": y2}
