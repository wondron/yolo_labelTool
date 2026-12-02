"""生成数据集: turn the save directory into a dataset YOLO26 can train on.

Nothing is copied. data.yaml, train.txt and val.txt are (re)written next to images/ and labels/,
and the two lists name the annotated frames. Their paths start with ./, which Ultralytics
resolves from the list's own folder, so the whole directory can be moved to another machine.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

import yaml

from app.core import errors
from app.core.enums import FrameStatus, SplitMode
from app.repositories.classes import ClassesRepository
from app.repositories.labels import LabelsRepository
from app.repositories.videos import VideosRepository, frame_name
from app.repositories.workspace import Workspace, atomic_write

T = TypeVar("T")

# First line of every data.yaml written here: anything else is the user's own file
_HEADER = "# 由 yolo26-annotation 生成，重新「生成数据集」会覆盖这个文件\n"
_SEED = 0  # the same annotations always give the same split


@dataclass(slots=True)
class SplitStats:
    images: int = 0
    backgrounds: int = 0  # images without a single box
    boxes: Counter[int] = field(default_factory=Counter)  # class id -> boxes


@dataclass(frozen=True, slots=True)
class DatasetSummary:
    yaml_path: Path
    classes: list[str]
    train: SplitStats
    val: SplitStats


@dataclass(frozen=True, slots=True)
class _Image:
    line: str  # its line in train.txt / val.txt
    classes: list[int]  # class id of every box


def split_frames(videos: list[list[T]], mode: SplitMode, val_ratio: float) -> tuple[list[T], list[T]]:
    """(train, val) of the frames of each video, given in time order. Both sides get at least one."""
    videos = [frames for frames in videos if frames]
    total = sum(map(len, videos))
    if total < 2:
        raise errors.dataset_empty("至少要有 2 张已标注的图片，才能分出训练集和验证集")
    if mode is SplitMode.RANDOM:
        return _split_random([frame for frames in videos for frame in frames], val_ratio)
    if mode is SplitMode.VIDEO:
        return _split_by_video(videos, total, val_ratio)
    return _split_by_time(videos, val_ratio)


def _split_random(frames: list[T], val_ratio: float) -> tuple[list[T], list[T]]:
    count = min(max(round(len(frames) * val_ratio), 1), len(frames) - 1)
    chosen = set(random.Random(_SEED).sample(range(len(frames)), count))
    return (
        [frame for index, frame in enumerate(frames) if index not in chosen],
        [frame for index, frame in enumerate(frames) if index in chosen],
    )


def _split_by_time(videos: list[list[T]], val_ratio: float) -> tuple[list[T], list[T]]:
    """val_ratio is at most 0.5, so every video keeps its beginning for training."""
    tails = [round(len(frames) * val_ratio) for frames in videos]
    if not any(tails):  # every video is short: take one frame from the longest
        longest = max(range(len(videos)), key=lambda index: len(videos[index]))
        tails[longest] = 1
    train: list[T] = []
    val: list[T] = []
    for frames, tail in zip(videos, tails):
        train += frames[: len(frames) - tail]
        val += frames[len(frames) - tail :]
    return train, val


def _split_by_video(videos: list[list[T]], total: int, val_ratio: float) -> tuple[list[T], list[T]]:
    if len(videos) < 2:
        raise errors.dataset_empty("按视频划分至少需要 2 个有标注的视频；只有一个视频时请改用「按时间」")
    order = list(range(len(videos)))
    random.Random(_SEED).shuffle(order)
    target = total * val_ratio
    chosen: set[int] = set()
    count = 0
    for index in order:
        closer = abs(count + len(videos[index]) - target) < abs(count - target)
        if closer and len(chosen) < len(videos) - 1:
            chosen.add(index)
            count += len(videos[index])
    if not chosen:  # every video is larger than twice the target
        chosen.add(min(order, key=lambda index: len(videos[index])))
    return (
        [frame for index, frames in enumerate(videos) if index not in chosen for frame in frames],
        [frame for index, frames in enumerate(videos) if index in chosen for frame in frames],
    )


class BuildDatasetUseCase:
    def __init__(self, videos: VideosRepository, labels: LabelsRepository, classes: ClassesRepository) -> None:
        self._videos = videos
        self._labels = labels
        self._classes = classes

    def run(self, workspace: Workspace, keys: Iterable[str], mode: SplitMode, val_ratio: float) -> DatasetSummary:
        with workspace.lock:  # no annotation changes while it is read
            self._check_overwrite(workspace)
            names = self._classes.list(workspace)
            if not names:
                raise errors.dataset_empty("还没有类别，请先添加类别并标注")
            frames = [self._done_frames(workspace, key, names) for key in dict.fromkeys(keys)]
            train, val = split_frames(frames, mode, val_ratio)
            self._write_list(workspace.train_list, train)
            self._write_list(workspace.val_list, val)
            content = {"train": workspace.train_list.name, "val": workspace.val_list.name, "names": dict(enumerate(names))}
            text = _HEADER + yaml.safe_dump(content, allow_unicode=True, sort_keys=False)
            atomic_write(workspace.data_yaml, text.encode("utf-8"), durable=True)
        return DatasetSummary(workspace.data_yaml, names, self._stats(train), self._stats(val))

    @staticmethod
    def _check_overwrite(workspace: Workspace) -> None:
        try:
            own = workspace.data_yaml.read_bytes().startswith(_HEADER.strip().encode("utf-8"))
        except FileNotFoundError:
            return
        if not own:
            raise errors.dataset_file_exists(
                "保存目录里已有一个不是本工具生成的 data.yaml，为避免覆盖已停止；请先把它改名或移走"
            )

    def _done_frames(self, workspace: Workspace, key: str, names: list[str]) -> list[_Image]:
        """The annotated frames of one video, in time order."""
        self._videos.get(workspace, key)  # a key from the request: must be a known video
        overview = self._labels.overview(workspace, key)
        images = []
        for index in self._videos.frame_indexes(workspace, key):
            name = frame_name(key, index)
            label = overview.get(name)
            if label is None or label.status is not FrameStatus.DONE:
                continue
            classes = [box.class_id for box in self._labels.read(workspace, key, name).boxes]
            unknown = next((class_id for class_id in classes if class_id >= len(names)), None)
            if unknown is not None:
                raise errors.label_file_invalid(
                    f"标注文件 {name}.txt 用到了类别编号 {unknown}，但 classes.txt 里只有 {len(names)} 个类别"
                )
            images.append(_Image(f"./images/{key}/{name}.jpg", classes))
        return images

    @staticmethod
    def _write_list(path: Path, images: list[_Image]) -> None:
        atomic_write(path, "".join(f"{image.line}\n" for image in images).encode("utf-8"), durable=True)

    @staticmethod
    def _stats(images: list[_Image]) -> SplitStats:
        stats = SplitStats(images=len(images))
        for image in images:
            stats.backgrounds += not image.classes
            stats.boxes.update(image.classes)
        return stats
