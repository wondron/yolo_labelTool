"""导入的视频以及从中抽出的帧。

    videos/<key>.json                关于该视频已知的内容
    images/<key>/<key>_000123.jpg    它的第 123 帧

「视频」也可以是从打地鼠保留下来的片段（保留数据，app.services.import_clip）、模型
不确定的某个场次的帧（低置信度截图，app.services.keep_hard_frames），或某个场次里记成不确定的
那些动物的画面（app.services.keep_uncertain_frames）：没有视频文件的帧，编号方式相同。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path, PurePath

import numpy as np

from app.clients.video_reader import decode_jpeg, make_thumbnail
from app.core import errors
from app.core.config.constant import THUMB_JPEG_QUALITY, THUMB_LONG_SIDE
from app.repositories.workspace import Workspace, atomic_write, read_file, remove_file

logger = logging.getLogger("videos")

_HASH_LEN = 8


@dataclass(frozen=True, slots=True)
class VideoRecord:
    """videos/<key>.json"""

    key: str
    name: str  # 上传文件的名字，用于显示
    sha256: str
    size_bytes: int  # 上传的视频文件的大小；没有视频文件的（source 不为 None），它的帧图像一共多大
    width: int
    height: int
    fps: float  # 文件未声明时为 0
    duration_seconds: float  # 文件未声明时为 0
    interval_seconds: float  # 最近一次导入的
    imported_at: str
    complete: bool = False  # 网格上的每一帧都已抽出
    warning: str | None = None  # 虽然已完成，但用户应该知道的一些情况
    # 在页面上删除的帧，升序：再次导入同一个视频不会把它们带回来
    deleted_frames: tuple[int, ...] = ()
    # 帧不是来自视频文件时的来源：SOURCE_CLIP、SOURCE_LOWCONF、SOURCE_UNCERTAIN；上传的视频为 None
    source: str | None = None


SOURCE_CLIP = "whack_clip"  # 打地鼠「保留数据」存下的片段（2026-12-13 之前存的没写这一项，那天补上了）
SOURCE_LOWCONF = "whack_lowconf"  # 打地鼠的低置信度截图
SOURCE_UNCERTAIN = "whack_uncertain"  # 打地鼠记成不确定的动物的画面
# 「打地鼠」在页面上 2026-12-24 改叫「来财」。那之前存下的这三种，文件里的名字还以旧叫法开头：读出来时换成新的，
# key 和文件夹名不动。上传的视频是用户自己起的名字，不换
_WHACK_SOURCES = (SOURCE_CLIP, SOURCE_LOWCONF, SOURCE_UNCERTAIN)
_OLD_WHACK_NAME, _WHACK_NAME = "打地鼠", "来财"


def make_key(name: str, sha256: str) -> str:
    """可读且唯一：厨房 01.mp4 -> 厨房_01_3f2a9c1e。

    哈希使两个不同的 1.mp4 区分开。不含点或空格：Ultralytics 会根据这些名字
    推导缓存和标注路径。
    """
    stem = unicodedata.normalize("NFC", PurePath(name).stem)
    slug = re.sub(r"[^\w-]+", "_", stem).strip("_")[:40] or "video"
    return f"{slug}_{sha256[:_HASH_LEN]}"


def frame_name(key: str, index: int) -> str:
    """帧的文件名，不含扩展名；在所有视频间唯一。"""
    return f"{key}_{index:06d}"


class VideosRepository:
    # -- videos/<key>.json ----------------------------------------------------------------

    def list(self, workspace: Workspace) -> list[VideoRecord]:
        """最新导入的在前。损坏的记录会被略过并记入日志，其他记录仍然可用。"""
        records = []
        for path in workspace.videos_dir.glob("*.json"):
            try:
                records.append(self._load(path))
            except (ValueError, TypeError) as exc:
                logger.warning("已略过损坏的视频记录 %s：%s", path, exc)
        return sorted(records, key=lambda record: (record.imported_at, record.key), reverse=True)

    def get(self, workspace: Workspace, key: str) -> VideoRecord:
        # 与目录列表比较，这样来自 URL 的 key 永远不会指向它之外
        for path in workspace.videos_dir.glob("*.json"):
            if path.stem == key:
                return self._load(path)
        raise errors.video_not_found("没有这个视频，可能已被删除")

    def find_by_content(self, workspace: Workspace, sha256: str) -> VideoRecord | None:
        return next((record for record in self.list(workspace) if record.sha256 == sha256), None)

    def save(self, workspace: Workspace, record: VideoRecord) -> None:
        data = json.dumps(asdict(record), ensure_ascii=False, indent=2) + "\n"
        atomic_write(workspace.videos_dir / f"{record.key}.json", data.encode("utf-8"), durable=True)

    def delete(self, workspace: Workspace, record: VideoRecord) -> None:
        """视频的帧、标注和缩略图。记录最后删除，这样失败后可以重试。"""
        for parent in (workspace.thumbs_dir, workspace.labels_dir, workspace.images_dir):
            directory = parent / record.key
            if directory.exists():
                shutil.rmtree(directory)
        (workspace.labels_dir / f"{record.key}.cache").unlink(missing_ok=True)  # 训练时由 YOLO 写出
        (workspace.videos_dir / f"{record.key}.json").unlink(missing_ok=True)

    @staticmethod
    def _load(path: Path) -> VideoRecord:
        data = json.loads(read_file(path).decode("utf-8"))  # 抽帧重写它时页面在轮询
        if not isinstance(data, dict):
            raise ValueError("不是一个 JSON 对象")
        # 文件中的一个列表；在帧可以被删除之前写出，一个也没有
        data["deleted_frames"] = tuple(sorted({int(index) for index in data.get("deleted_frames") or ()}))
        if data.get("source") is not None and not isinstance(data["source"], str):
            raise ValueError("source 不是字符串")
        name = data.get("name")
        if data.get("source") in _WHACK_SOURCES and isinstance(name, str) and name.startswith(_OLD_WHACK_NAME):
            data["name"] = _WHACK_NAME + name.removeprefix(_OLD_WHACK_NAME)
        record = VideoRecord(**data)
        if record.key != path.stem:
            raise ValueError(f"key {record.key!r} 和文件名对不上")
        return record

    # -- 帧 ---------------------------------------------------------------------------

    def frame_indexes(self, workspace: Workspace, key: str) -> list[int]:
        pattern = re.compile(re.escape(key) + r"_(\d{6,})\.jpg")
        try:
            names = [path.name for path in (workspace.images_dir / key).iterdir()]
        except FileNotFoundError:
            return []
        return sorted(int(match.group(1)) for match in map(pattern.fullmatch, names) if match)

    def frames_bytes(self, workspace: Workspace, key: str) -> int:
        """这个视频的帧图像现在一共多少字节。"""
        pattern = re.compile(re.escape(key) + r"_(\d{6,})\.jpg")
        total = 0
        try:
            with os.scandir(workspace.images_dir / key) as entries:
                for entry in entries:
                    if pattern.fullmatch(entry.name):
                        total += entry.stat().st_size
        except FileNotFoundError:
            return 0
        return total

    def add_frame(self, workspace: Workspace, key: str, index: int, jpeg: bytes) -> None:
        directory = workspace.images_dir / key
        directory.mkdir(exist_ok=True)
        atomic_write(directory / f"{frame_name(key, index)}.jpg", jpeg)

    def has_frame(self, workspace: Workspace, key: str, index: int) -> bool:
        return self._image_file(workspace, key, index).is_file()

    def delete_frame(self, workspace: Workspace, key: str, index: int) -> bool:
        """帧的图像和缩略图（不含它的标注）；图像本来就不在时为 False。"""
        remove_file(workspace.thumbs_dir / key / f"{index:06d}.jpg")
        return remove_file(self._image_file(workspace, key, index))

    def image_path(self, workspace: Workspace, key: str, index: int) -> Path:
        path = self._image_file(workspace, key, index)
        if not path.is_file():
            raise errors.frame_not_found("没有这一帧，可能已被删除")
        return path

    def read_image(self, workspace: Workspace, key: str, index: int) -> np.ndarray | None:
        """像素（BGR）；文件不在或损坏时为 None。"""
        try:
            return decode_jpeg(self._image_file(workspace, key, index).read_bytes())
        except FileNotFoundError:
            return None

    def thumbnail_path(self, workspace: Workspace, key: str, index: int) -> Path:
        """首次使用时生成。"""
        path = workspace.thumbs_dir / key / f"{index:06d}.jpg"
        if not path.is_file():
            thumbnail = make_thumbnail(
                self.image_path(workspace, key, index).read_bytes(), THUMB_LONG_SIDE, THUMB_JPEG_QUALITY
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, thumbnail)
        return path

    @staticmethod
    def _image_file(workspace: Workspace, key: str, index: int) -> Path:
        return workspace.images_dir / key / f"{frame_name(key, index)}.jpg"
