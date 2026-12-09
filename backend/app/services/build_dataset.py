"""生成数据集：把保存位置变成 YOLO26 可以训练的数据集。

不复制任何内容。data.yaml、train.txt 和 val.txt 被（重新）写在 images/ 和 labels/ 旁边，
这两个列表列出已标注的帧。它们的路径以 ./ 开头，Ultralytics
从列表自身所在的文件夹解析，因此整个目录可以移到另一台机器上。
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

# 这里写出的每个 data.yaml 的第一行：其他任何内容都是用户自己的文件
_HEADER = "# 由 yolo26-annotation 生成，重新「生成数据集」会覆盖这个文件\n"
_SEED = 0  # 相同的标注总是得到相同的划分


@dataclass(slots=True)
class SplitStats:
    images: int = 0
    backgrounds: int = 0  # 一个框都没有的图像
    boxes: Counter[int] = field(default_factory=Counter)  # 类别 id -> 框


@dataclass(frozen=True, slots=True)
class DatasetSummary:
    yaml_path: Path
    classes: list[str]
    train: SplitStats
    val: SplitStats


@dataclass(frozen=True, slots=True)
class _Image:
    line: str  # 它在 train.txt / val.txt 中的那一行
    classes: list[int]  # 每个框的类别 id


def split_frames(videos: list[list[T]], mode: SplitMode, val_ratio: float) -> tuple[list[T], list[T]]:
    """每个视频的帧的 (train, val)，按时间顺序给出。两边至少各得到一帧。"""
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
    """val_ratio 最大为 0.5，因此每个视频都把开头部分留给训练。"""
    tails = [round(len(frames) * val_ratio) for frames in videos]
    if not any(tails):  # 每个视频都很短：从最长的那个取一帧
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
    if not chosen:  # 每个视频都大于目标的两倍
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
        with workspace.lock:  # 读取期间标注不会变化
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
        """一个视频的已标注帧，按时间顺序。"""
        self._videos.get(workspace, key)  # 来自请求的 key：必须是已知的视频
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
