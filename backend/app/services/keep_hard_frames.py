"""把低置信度截图写入保存位置：打地鼠场次中模型不确定的帧
（app.services.whack.lowconf）成为它们自己的一个视频，可以像导入的视频一样标注。

    images/<key>/<key>_012345.jpg    场次开始后 1234.5 s 看到的原始帧（每秒 FPS 帧）
    labels/<key>/<key>_012345.auto   模型在其中找到的内容，低至 lowconf_min：建议，与 自动标注
                                     的那些一样（有人确认或修正它们；在那之前它们不
                                     计入数据集）
    videos/<key>.json                随它的第一帧写入，因此从那时起这个视频就被列出，并且
                                     随每一帧更新（它的时长和大小）

一个场次在保留它的第一帧时得到一个视频；当保存位置改变、屏幕转向
（一个视频只有一种画面尺寸）或它的视频在页面上被删除时，得到一个新视频。它的名字说明它属于哪个
场次，以及它的第一帧是何时看到的。模型类别对应这里的同名类别；
保存位置没有的类别的框会被略去。
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.clients.video_reader import encode_jpeg
from app.core import errors
from app.core.config.settings import VideoSettings
from app.repositories.classes import ClassesRepository
from app.repositories.labels import Box, LabelsRepository
from app.repositories.videos import SOURCE_LOWCONF, VideoRecord, VideosRepository, frame_name, make_key
from app.repositories.workspace import Workspace
from app.services.auto_label import frame_classes
from app.services.whack.lowconf import HardFrame, KeptFrame

logger = logging.getLogger("import")

FPS = 10  # 帧号从场次开始起按十分之一秒计数
_FREE_SPACE_MARGIN = 64 * 2**20


@dataclass(frozen=True, slots=True)
class _Open:
    """一个场次的帧所进入的视频。"""

    root: Path
    session_id: int
    key: str
    name: str
    width: int
    height: int


class KeepHardFramesUseCase:
    def __init__(self, videos: VideosRepository, labels: LabelsRepository, classes: ClassesRepository,
                 settings: VideoSettings) -> None:
        self._videos = videos
        self._labels = labels
        self._classes = classes
        self._settings = settings
        self._lock = threading.Lock()
        self._open: _Open | None = None

    def keep(self, workspace: Workspace, frame: HardFrame) -> KeptFrame:
        jpeg = encode_jpeg(frame.image, self._settings.jpeg_quality)
        with self._lock, workspace.lock:  # 页面在同一把锁下删除视频和帧
            free = shutil.disk_usage(workspace.root).free
            if free < len(jpeg) + _FREE_SPACE_MARGIN:
                raise errors.insufficient_storage(f"保存目录所在磁盘只剩 {free / 2**20:.0f} MB，低置信度截图没有保存")
            try:
                return self._keep(workspace, frame, jpeg)
            except OSError as exc:
                raise errors.storage_error(exc) from exc

    def _keep(self, workspace: Workspace, frame: HardFrame, jpeg: bytes) -> KeptFrame:
        current = self._open
        if (current is None or current.root != workspace.root or current.session_id != frame.session_id
                or (current.width, current.height) != (frame.width, frame.height)
                or not (workspace.videos_dir / f"{current.key}.json").is_file()):
            record = self._new_record(frame)
            current = _Open(workspace.root, frame.session_id, record.key, record.name, frame.width, frame.height)
        else:
            record = self._videos.get(workspace, current.key)
        index = max(0, round((frame.t - frame.session_t0) * FPS))
        while self._videos.has_frame(workspace, current.key, index):  # 两帧相隔不到十分之一秒
            index += 1
        boxes = self._boxes(workspace, frame)  # 损坏的 classes.txt 会在写入任何东西之前让它停下
        fresh = current is not self._open
        try:
            self._videos.add_frame(workspace, current.key, index, jpeg)
            if boxes:
                self._labels.suggest(workspace, current.key, frame_name(current.key, index), boxes)
            self._videos.save(workspace, replace(
                record, size_bytes=record.size_bytes + len(jpeg),
                duration_seconds=max(record.duration_seconds, (index + 1) / FPS)))
        except BaseException:
            if fresh:  # 没有记录就不能有帧
                shutil.rmtree(workspace.images_dir / current.key, ignore_errors=True)
                shutil.rmtree(workspace.labels_dir / current.key, ignore_errors=True)
            raise
        if fresh:
            self._open = current
            logger.info("低置信度截图 of session %d go into %s", frame.session_id, current.key)
        return KeptFrame(current.key, current.name, index)

    @staticmethod
    def _new_record(frame: HardFrame) -> VideoRecord:
        # 以其第一帧出现在屏幕上的时刻命名，使用本机的本地时间
        shown_at = datetime.now().astimezone() - timedelta(seconds=max(0.0, time.perf_counter() - frame.t))
        name = f"打地鼠低置信度 第{frame.session_id}次 {shown_at:%Y-%m-%d %H:%M:%S}"
        sha256 = hashlib.sha256(f"{name}\n{uuid.uuid4().hex}".encode()).hexdigest()  # 只是为了区分它
        return VideoRecord(
            key=make_key(name, sha256),
            name=name,
            sha256=sha256,
            size_bytes=0,
            width=frame.width,
            height=frame.height,
            fps=float(FPS),
            duration_seconds=0.0,
            interval_seconds=round(1 / FPS, 3),
            imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            complete=True,
            source=SOURCE_LOWCONF,
        )

    def _boxes(self, workspace: Workspace, frame: HardFrame) -> list[Box]:
        """模型找到的内容，作为建议，使用保存位置的类别 id。"""
        numbers = frame_classes(frame.names, {}, self._classes.list(workspace))
        return [Box(numbers[found.class_id], found.x1, found.y1, found.x2, found.y2, round(float(found.confidence), 4))
                for found in frame.found if found.class_id in numbers]
