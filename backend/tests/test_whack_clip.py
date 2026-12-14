"""没有设备时的保留数据：保存在内存中的帧（ClipBuffer），以及它们如何被写成一个视频
（ImportClipUseCase）。通过 HTTP 配合一个游戏：tests.test_whack_api.ClipCase。"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.clients.video_reader import encode_jpeg
from app.core import errors
from app.core.config.settings import VideoSettings
from app.repositories.videos import VideosRepository
from app.repositories.workspace import Workspace
from app.services.import_clip import ImportClipUseCase, place_frames
from app.services.whack.clip import ClipBuffer, ClipFrame, ClipStats


def frame(t: float, *, size: tuple[int, int] = (4, 3), jpeg: bytes = b"jpeg") -> ClipFrame:
    return ClipFrame(t=t, width=size[0], height=size[1], jpeg=jpeg)


class ClipBufferCase(unittest.TestCase):
    def test_the_last_seconds_are_kept(self) -> None:
        clip = ClipBuffer()
        for index in range(21):
            clip.add(frame(index / 10), keep_seconds=1)
        self.assertEqual([kept.t for kept in clip.frames()], [index / 10 for index in range(11, 21)])
        stats = clip.stats()
        self.assertEqual((stats.frames, stats.bytes), (10, 40))
        self.assertAlmostEqual(stats.span, 0.9)

    def test_a_shorter_setting_applies_with_the_next_frame(self) -> None:
        clip = ClipBuffer()
        for index in range(30):
            clip.add(frame(index / 10), keep_seconds=10)
        clip.add(frame(3.0), keep_seconds=1)
        self.assertEqual([kept.t for kept in clip.frames()], [index / 10 for index in range(21, 31)])

    def test_memory_is_bounded(self) -> None:
        clip = ClipBuffer(max_bytes=10)
        for index in range(5):
            clip.add(frame(index / 10, jpeg=b"1234"), keep_seconds=10)
        self.assertEqual([kept.t for kept in clip.frames()], [0.3, 0.4])
        clip.add(frame(0.5, jpeg=b"x" * 50), keep_seconds=10)  # 单帧就超过上限：仍然保留
        self.assertEqual([kept.t for kept in clip.frames()], [0.5])
        self.assertEqual(clip.stats().bytes, 50)

    def test_another_screen_size_starts_over(self) -> None:
        clip = ClipBuffer()
        clip.add(frame(0.0), keep_seconds=10)
        clip.add(frame(0.1, size=(3, 4)), keep_seconds=10)  # 手机被转动了：一个视频只有一种尺寸
        self.assertEqual([(kept.t, kept.width, kept.height) for kept in clip.frames()], [(0.1, 3, 4)])
        self.assertEqual(clip.stats().bytes, 4)

    def test_what_was_saved_is_dropped(self) -> None:
        clip = ClipBuffer()
        for index in range(5):
            clip.add(frame(index / 10), keep_seconds=10)
        clip.drop_through(0.2)
        self.assertEqual([kept.t for kept in clip.frames()], [0.3, 0.4])
        clip.drop_through(9.0)
        self.assertEqual(clip.stats(), ClipStats(0, 0.0, 0))
        self.assertEqual(clip.frames(), [])


class PlaceFramesCase(unittest.TestCase):
    def test_numbered_by_the_time_they_were_kept(self) -> None:
        frames = [frame(t) for t in (5.0, 5.1, 5.2, 5.6)]  # 5.6 之前一段时间没有保留任何东西
        self.assertEqual([index for index, _ in place_frames(frames, 10)], [0, 1, 2, 6])

    def test_kept_more_densely_than_the_setting(self) -> None:
        frames = [frame(t) for t in (0.0, 0.04, 0.1, 0.13, 0.2)]  # 期间 clip_fps 被调低了
        self.assertEqual([(index, kept.t) for index, kept in place_frames(frames, 10)], [(0, 0.0), (1, 0.1), (2, 0.2)])


class ImportClipCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="标注 clip ")
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name))
        self.workspace.prepare()
        self.videos = VideosRepository()
        self.use_case = ImportClipUseCase(self.videos, VideoSettings(max_frames_per_video=4))

    @staticmethod
    def frames(count: int) -> list[ClipFrame]:
        return [
            ClipFrame(t=100 + index / 10, width=8, height=6, jpeg=encode_jpeg(np.full((6, 8, 3), index * 20, np.uint8), 95))
            for index in range(count)
        ]

    def test_written_as_a_video(self) -> None:
        frames = self.frames(3)
        record = self.use_case.save(self.workspace, frames, fps=10)
        self.assertTrue(record.name.startswith("打地鼠 "))
        self.assertEqual((record.width, record.height, record.fps, record.interval_seconds), (8, 6, 10.0, 0.1))
        self.assertAlmostEqual(record.duration_seconds, 0.3)
        self.assertTrue(record.complete)
        self.assertEqual((record.source, record.size_bytes), ("whack_clip", sum(len(frame.jpeg) for frame in frames)))
        self.assertEqual(self.videos.frames_bytes(self.workspace, record.key), record.size_bytes)
        self.assertEqual(self.videos.frame_indexes(self.workspace, record.key), [0, 1, 2])
        image = self.workspace.images_dir / record.key / f"{record.key}_000002.jpg"
        self.assertEqual(image.read_bytes(), frames[2].jpeg)  # 按保留时的样子，没有重新编码
        on_disk = json.loads((self.workspace.videos_dir / f"{record.key}.json").read_text("utf-8"))
        self.assertEqual((on_disk["key"], on_disk["deleted_frames"]), (record.key, []))

    def test_the_same_frames_twice_are_one_video(self) -> None:
        frames = self.frames(3)
        first = self.use_case.save(self.workspace, frames, fps=10)
        self.assertEqual(self.use_case.save(self.workspace, frames, fps=10), first)
        self.assertEqual([record.key for record in self.videos.list(self.workspace)], [first.key])

    def test_a_still_screen_kept_twice_is_two_videos(self) -> None:
        frames = self.frames(3)
        later = [dataclasses.replace(kept, t=kept.t + 60) for kept in frames]  # 一分钟后相同的画面
        first = self.use_case.save(self.workspace, frames, fps=10)
        second = self.use_case.save(self.workspace, later, fps=10)
        self.assertNotEqual(first.key, second.key)
        self.assertEqual(len(self.videos.list(self.workspace)), 2)

    def test_the_newest_frames_within_the_limit(self) -> None:
        frames = self.frames(6)
        record = self.use_case.save(self.workspace, frames, fps=10)
        self.assertEqual(self.videos.frame_indexes(self.workspace, record.key), [0, 1, 2, 3])
        image = self.workspace.images_dir / record.key / f"{record.key}_000000.jpg"
        self.assertEqual(image.read_bytes(), frames[2].jpeg)

    def test_a_failed_write_leaves_nothing(self) -> None:
        with mock.patch.object(self.videos, "save", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                self.use_case.save(self.workspace, self.frames(3), fps=10)
        self.assertEqual(list(self.workspace.images_dir.iterdir()), [])
        self.assertEqual(self.videos.list(self.workspace), [])

    def test_a_full_disk_is_told_before_writing(self) -> None:
        usage = mock.Mock(free=1024)
        with mock.patch("app.services.import_clip.shutil.disk_usage", return_value=usage):
            with self.assertRaises(errors.AppError) as caught:
                self.use_case.save(self.workspace, self.frames(3), fps=10)
        self.assertEqual(caught.exception.code, "INSUFFICIENT_STORAGE")
        self.assertEqual(list(self.workspace.images_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
