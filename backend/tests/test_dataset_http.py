"""生成数据集: the split, and the files YOLO26 reads."""

import unittest
from pathlib import Path

import yaml

from app.core.enums import SplitMode
from app.core.errors import AppError
from app.services.build_dataset import split_frames
from tests.support import AppCase, box


class SplitTest(unittest.TestCase):
    def split(self, sizes, mode, ratio=0.2):
        """Frames as (video, position)."""
        videos = [[(video, position) for position in range(size)] for video, size in enumerate(sizes)]
        train, val = split_frames(videos, mode, ratio)
        self.assertEqual(sorted(train + val), sorted(frame for frames in videos for frame in frames))
        self.assertTrue(train and val)
        return train, val

    def test_time_takes_the_end_of_every_video(self):
        train, val = self.split([10, 5], SplitMode.TIME)
        self.assertEqual(val, [(0, 8), (0, 9), (1, 4)])
        self.assertEqual(len(train), 12)

    def test_time_with_very_short_videos(self):
        _, val = self.split([1, 2, 1], SplitMode.TIME)
        self.assertEqual(val, [(1, 1)])

    def test_video_never_splits_a_video(self):
        for sizes in ([10, 10, 10, 10, 10], [100, 3], [5, 5], [1, 1, 50, 2]):
            train, val = self.split(sizes, SplitMode.VIDEO)
            self.assertFalse({video for video, _ in train} & {video for video, _ in val}, sizes)

    def test_random_is_reproducible(self):
        first = self.split([20, 20], SplitMode.RANDOM)
        self.assertEqual(first, self.split([20, 20], SplitMode.RANDOM))
        self.assertEqual(len(first[1]), 8)

    def test_every_ratio_leaves_both_sides_something(self):
        for mode in SplitMode:
            for ratio in (0.01, 0.2, 0.5):
                for sizes in ([2, 1], [1, 1], [3, 7, 11]):
                    self.split(sizes, mode, ratio)

    def test_too_little(self):
        for videos, mode in (([[]], SplitMode.TIME), ([[1]], SplitMode.RANDOM), ([[1, 2, 3]], SplitMode.VIDEO)):
            with self.assertRaises(AppError) as caught:
                split_frames(videos, mode, 0.2)
            self.assertEqual(caught.exception.code, "DATASET_EMPTY")


class BuildDatasetTest(AppCase):
    def setUp(self):
        super().setUp()
        self.add_classes("锅", "yes")  # YAML would read a bare yes as true
        self.key = self.import_video(frames=60, fps=10)["key"]  # frames 0, 10 .. 50
        self.annotate(self.key, 0, [box(0), box(1)])
        self.annotate(self.key, 10, [box(0)])
        self.annotate(self.key, 20, [])
        self.annotate(self.key, 30, [box(1)], status="skipped")
        self.annotate(self.key, 40, [box(1)])

    def build(self, **options):
        return self.client.post("/api/dataset", json={"video_keys": [self.key], **options})

    def test_files(self):
        response = self.build(val_ratio=0.25)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(Path(body["yaml_path"]), self.save_dir / "data.yaml")
        self.assertEqual(body["train"], {"images": 3, "backgrounds": 1, "boxes": 3})
        self.assertEqual(body["val"], {"images": 1, "backgrounds": 0, "boxes": 1})
        self.assertEqual(body["classes"], [
            {"id": 0, "name": "锅", "train": 2, "val": 0}, {"id": 1, "name": "yes", "train": 1, "val": 1},
        ])
        # Only annotated frames: 30 is skipped, 50 is not annotated
        train = (self.save_dir / "train.txt").read_text("utf-8").splitlines()
        self.assertEqual(train, [f"./images/{self.key}/{self.key}_{index:06d}.jpg" for index in (0, 10, 20)])
        self.assertEqual((self.save_dir / "val.txt").read_text("utf-8").splitlines(), [f"./images/{self.key}/{self.key}_000040.jpg"])
        for line in train:  # where YOLO looks for images and labels
            self.assertTrue((self.save_dir / line).is_file())
            self.assertTrue((self.save_dir / line.replace("/images/", "/labels/")).with_suffix(".txt").is_file())
        data = yaml.safe_load((self.save_dir / "data.yaml").read_text("utf-8"))
        self.assertEqual(data, {"train": "train.txt", "val": "val.txt", "names": {0: "锅", 1: "yes"}})
        self.assertEqual(self.build().status_code, 200)  # its own files may be overwritten

    def test_never_overwrites_a_foreign_data_yaml(self):
        mine = "path: D:/my/dataset\nnames: [a]\n"
        (self.save_dir / "data.yaml").write_text(mine, "utf-8")
        self.assertFails(self.build(), 409, "DATASET_FILE_EXISTS")
        self.assertEqual((self.save_dir / "data.yaml").read_text("utf-8"), mine)
        self.assertFalse((self.save_dir / "train.txt").exists())

    def test_refusals(self):
        self.assertFails(self.build(split="video"), 422, "DATASET_EMPTY")
        self.assertFails(self.build(val_ratio=0.6), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.post("/api/dataset", json={"video_keys": []}), 422, "VALIDATION_ERROR")
        self.assertFails(self.client.post("/api/dataset", json={"video_keys": ["nope"]}), 404, "VIDEO_NOT_FOUND")
        self.assertFails(self.client.post("/api/dataset", json={"video_keys": ["../x"]}), 404, "VIDEO_NOT_FOUND")
        (self.save_dir / "classes.txt").write_text("锅\n", "utf-8")  # class 1 disappeared by hand
        self.assertIn("类别编号 1", self.assertFails(self.build(), 409, "LABEL_FILE_INVALID")["detail"])
        (self.save_dir / "classes.txt").unlink()
        self.assertFails(self.build(), 422, "DATASET_EMPTY")


if __name__ == "__main__":
    unittest.main()
