"""Imported videos and the frames extracted from them.

    videos/<key>.json                what is known about the video
    images/<key>/<key>_000123.jpg    frame number 123 of it

A 「video」 may also be a clip kept from whack-a-mole (保留数据, app.services.import_clip) or the frames of a
session the model was unsure of (低置信度截图, app.services.keep_hard_frames): frames without a video file,
numbered the same way.
"""

from __future__ import annotations

import json
import logging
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
    name: str  # the uploaded file's name, for display
    sha256: str
    size_bytes: int
    width: int
    height: int
    fps: float  # 0 when the file does not state it
    duration_seconds: float  # 0 when the file does not state it
    interval_seconds: float  # of the latest import
    imported_at: str
    complete: bool = False  # every frame on the grid was extracted
    warning: str | None = None  # something the user should know although it is complete
    # Frames deleted on the page, ascending: importing the same video again does not bring them back
    deleted_frames: tuple[int, ...] = ()
    # Where its frames came from when not from a video file: SOURCE_LOWCONF; None for the others
    source: str | None = None


SOURCE_LOWCONF = "whack_lowconf"  # 低置信度截图 of whack-a-mole


def make_key(name: str, sha256: str) -> str:
    """Readable and unique: 厨房 01.mp4 -> 厨房_01_3f2a9c1e.

    The hash keeps two different 1.mp4 apart. No dots or spaces: Ultralytics derives cache and
    label paths from these names.
    """
    stem = unicodedata.normalize("NFC", PurePath(name).stem)
    slug = re.sub(r"[^\w-]+", "_", stem).strip("_")[:40] or "video"
    return f"{slug}_{sha256[:_HASH_LEN]}"


def frame_name(key: str, index: int) -> str:
    """File name of a frame without extension; unique across videos."""
    return f"{key}_{index:06d}"


class VideosRepository:
    # -- videos/<key>.json ----------------------------------------------------------------

    def list(self, workspace: Workspace) -> list[VideoRecord]:
        """Newest import first. A damaged record is left out and logged, the others still work."""
        records = []
        for path in workspace.videos_dir.glob("*.json"):
            try:
                records.append(self._load(path))
            except (ValueError, TypeError) as exc:
                logger.warning("ignoring %s: %s", path, exc)
        return sorted(records, key=lambda record: (record.imported_at, record.key), reverse=True)

    def get(self, workspace: Workspace, key: str) -> VideoRecord:
        # Compared with the directory listing, so a key from a URL can never point outside it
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
        """The video's frames, labels and thumbnails. The record goes last, so a failure can be retried."""
        for parent in (workspace.thumbs_dir, workspace.labels_dir, workspace.images_dir):
            directory = parent / record.key
            if directory.exists():
                shutil.rmtree(directory)
        (workspace.labels_dir / f"{record.key}.cache").unlink(missing_ok=True)  # written by YOLO when training
        (workspace.videos_dir / f"{record.key}.json").unlink(missing_ok=True)

    @staticmethod
    def _load(path: Path) -> VideoRecord:
        data = json.loads(read_file(path).decode("utf-8"))  # the page polls while extraction rewrites it
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        # A list in the file; written before frames could be deleted, none at all
        data["deleted_frames"] = tuple(sorted({int(index) for index in data.get("deleted_frames") or ()}))
        if data.get("source") is not None and not isinstance(data["source"], str):
            raise ValueError("source is not a string")
        record = VideoRecord(**data)
        if record.key != path.stem:
            raise ValueError(f"key {record.key!r} does not match the file name")
        return record

    # -- frames ---------------------------------------------------------------------------

    def frame_indexes(self, workspace: Workspace, key: str) -> list[int]:
        pattern = re.compile(re.escape(key) + r"_(\d{6,})\.jpg")
        try:
            names = [path.name for path in (workspace.images_dir / key).iterdir()]
        except FileNotFoundError:
            return []
        return sorted(int(match.group(1)) for match in map(pattern.fullmatch, names) if match)

    def add_frame(self, workspace: Workspace, key: str, index: int, jpeg: bytes) -> None:
        directory = workspace.images_dir / key
        directory.mkdir(exist_ok=True)
        atomic_write(directory / f"{frame_name(key, index)}.jpg", jpeg)

    def has_frame(self, workspace: Workspace, key: str, index: int) -> bool:
        return self._image_file(workspace, key, index).is_file()

    def delete_frame(self, workspace: Workspace, key: str, index: int) -> bool:
        """The frame's image and thumbnail (not its labels); False when the image was not there."""
        remove_file(workspace.thumbs_dir / key / f"{index:06d}.jpg")
        return remove_file(self._image_file(workspace, key, index))

    def image_path(self, workspace: Workspace, key: str, index: int) -> Path:
        path = self._image_file(workspace, key, index)
        if not path.is_file():
            raise errors.frame_not_found("没有这一帧，可能已被删除")
        return path

    def read_image(self, workspace: Workspace, key: str, index: int) -> np.ndarray | None:
        """The pixels (BGR); None when the file is gone or damaged."""
        try:
            return decode_jpeg(self._image_file(workspace, key, index).read_bytes())
        except FileNotFoundError:
            return None

    def thumbnail_path(self, workspace: Workspace, key: str, index: int) -> Path:
        """Made on first use."""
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
