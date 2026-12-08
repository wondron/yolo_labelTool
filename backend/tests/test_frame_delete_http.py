"""Deleting frames on the annotation page: every file of a frame goes, the counts follow, and importing the
video again does not bring the frames back."""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.clients import video_reader
from app.repositories.labels import Box
from tests.support import AppCase, box


class FrameDeleteTest(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.add_classes("锅")
        self.data = self.video_bytes(frames=50, fps=10)
        response = self.upload(self.data, interval=1.0)
        self.assertEqual(response.status_code, 201, response.text)
        self.key = self.wait(response.json()["video"]["key"])["key"]  # frames 0, 10, 20, 30, 40
        runtime = self.client.app.state.runtime
        self.labels, self.workspace = runtime.labels, runtime.workspaces.require()

    def delete(self, *indexes: int, key: str | None = None):
        return self.client.post(f"/api/videos/{key or self.key}/frames/delete", json={"indexes": list(indexes)})

    def indexes(self) -> list[int]:
        return [frame["index"] for frame in self.client.get(f"/api/videos/{self.key}/frames").json()["frames"]]

    def files(self, index: int) -> list[Path]:
        """Every file a frame may have."""
        name = f"{self.key}_{index:06d}"
        labels = self.workspace.labels_dir / self.key
        return [
            self.workspace.images_dir / self.key / f"{name}.jpg",
            self.workspace.thumbs_dir / self.key / f"{index:06d}.jpg",
            labels / f"{name}.txt",
            labels / f"{name}.skip",
            labels / f"{name}.auto",
        ]

    def test_a_frame_goes_with_its_labels(self) -> None:
        self.annotate(self.key, 10, [box()])
        self.annotate(self.key, 20, [box()], status="skipped")
        self.assertTrue(self.labels.suggest(self.workspace, self.key, f"{self.key}_000030", [Box(0, 0.1, 0.1, 0.5, 0.5, 0.9)]))
        for index in (10, 20, 30, 40):
            self.assertEqual(self.client.get(f"/api/videos/{self.key}/frames/{index}/thumb").status_code, 200)
        before = {index: [path for path in self.files(index) if path.exists()] for index in (10, 20, 30)}
        self.assertEqual([len(paths) for paths in before.values()], [3, 4, 3])  # image, thumbnail and labels
        url = f"/api/videos/{self.key}/frames/10/annotation"
        version = self.client.get(url).json()["version"]

        response = self.delete(10, 20, 30)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["deleted"], 3)
        video = body["video"]
        self.assertEqual(
            (video["key"], video["frame_count"], video["done_count"], video["skipped_count"], video["suggested_count"]),
            (self.key, 2, 0, 0, 0),
        )
        self.assertEqual(self.indexes(), [0, 40])
        self.assertEqual([path for index in (10, 20, 30) for path in self.files(index) if path.exists()], [])
        self.assertTrue(self.files(40)[1].exists())  # the others keep theirs
        record = json.loads((self.workspace.videos_dir / f"{self.key}.json").read_text("utf-8"))
        self.assertEqual(record["deleted_frames"], [10, 20, 30])

        # a page that still shows the frame learns it is gone
        self.assertFails(self.client.get(f"/api/videos/{self.key}/frames/10/image"), 404, "FRAME_NOT_FOUND")
        self.assertFails(self.client.get(url), 404, "FRAME_NOT_FOUND")
        saved = self.client.put(url, json={"version": version, "status": "done", "boxes": [box()]})
        self.assertFails(saved, 404, "FRAME_NOT_FOUND")
        self.assertEqual([path for path in self.files(10) if path.exists()], [])

    def test_what_is_not_there_is_ignored(self) -> None:
        body = self.delete(10, 10, 99_999).json()
        self.assertEqual((body["deleted"], body["video"]["frame_count"]), (1, 4))
        body = self.delete(10).json()  # sent again, e.g. after the answer was lost
        self.assertEqual((body["deleted"], body["video"]["frame_count"]), (0, 4))

    def test_refused_requests(self) -> None:
        self.assertFails(self.delete(), 422, "VALIDATION_ERROR")
        self.assertFails(self.delete(-1), 422, "VALIDATION_ERROR")
        url = f"/api/videos/{self.key}/frames/delete"
        self.assertFails(self.client.post(url, json={"indexes": [0], "all": True}), 422, "VALIDATION_ERROR")
        self.assertFails(self.delete(0, key="没有_12345678"), 404, "VIDEO_NOT_FOUND")
        self.assertEqual(self.indexes(), [0, 10, 20, 30, 40])

    def test_importing_again_does_not_bring_them_back(self) -> None:
        self.delete(10, 20)
        response = self.upload(self.data, interval=0.5)  # denser: 0, 5, 10 … 45
        self.assertEqual(response.status_code, 201, response.text)
        video = self.wait(self.key)
        self.assertEqual((video["status"], video["added"]), ("ready", 5))
        self.assertEqual(self.indexes(), [0, 5, 15, 25, 30, 35, 40, 45])
        record = json.loads((self.workspace.videos_dir / f"{self.key}.json").read_text("utf-8"))
        self.assertEqual((record["deleted_frames"], record["interval_seconds"]), ([10, 20], 0.5))

    def test_not_while_frames_are_extracted(self) -> None:
        real = video_reader.encode_jpeg

        def slow(image, quality):
            time.sleep(0.05)
            return real(image, quality)

        with patch("app.services.extract_frames.encode_jpeg", slow):
            self.assertEqual(self.upload(self.data, interval=0.1).status_code, 201)
            self.assertFails(self.delete(0), 409, "VIDEO_BUSY")
        self.assertEqual(self.wait(self.key)["status"], "ready")
        self.assertEqual(self.delete(0).json()["deleted"], 1)


if __name__ == "__main__":
    unittest.main()
