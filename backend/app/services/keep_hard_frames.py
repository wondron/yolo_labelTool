"""低置信度截图 into the save directory: the frames of a whack-a-mole session the model was unsure of
(app.services.whack.lowconf) become a video of their own, to be annotated like an imported one.

    images/<key>/<key>_012345.jpg    the raw frame seen 1234.5 s after the session started (FPS a second)
    labels/<key>/<key>_012345.auto   what the model found in it, down to lowconf_min: suggestions, as those
                                     of 自动标注 (a person confirms or corrects them; until then they do not
                                     count for the dataset)
    videos/<key>.json                written with its first frame, so the video is listed from then on, and
                                     brought up to date with each frame (its length and size)

A session gets a video when it keeps its first frame, and a new one when the save directory changed, the
screen turned (a video has one size of picture) or its video was deleted on the page. Its name says which
session it is of and when its first frame was seen. Model classes go to the classes of the same name here;
boxes of a class the save directory does not have are left out.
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

FPS = 10  # frame numbers count tenths of a second from the session's start
_FREE_SPACE_MARGIN = 64 * 2**20


@dataclass(frozen=True, slots=True)
class _Open:
    """The video the frames of a session go into."""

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
        with self._lock, workspace.lock:  # the page deletes videos and frames under the same lock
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
        while self._videos.has_frame(workspace, current.key, index):  # two frames within a tenth of a second
            index += 1
        boxes = self._boxes(workspace, frame)  # a broken classes.txt stops it before anything is written
        fresh = current is not self._open
        try:
            self._videos.add_frame(workspace, current.key, index, jpeg)
            if boxes:
                self._labels.suggest(workspace, current.key, frame_name(current.key, index), boxes)
            self._videos.save(workspace, replace(
                record, size_bytes=record.size_bytes + len(jpeg),
                duration_seconds=max(record.duration_seconds, (index + 1) / FPS)))
        except BaseException:
            if fresh:  # no frames without a record
                shutil.rmtree(workspace.images_dir / current.key, ignore_errors=True)
                shutil.rmtree(workspace.labels_dir / current.key, ignore_errors=True)
            raise
        if fresh:
            self._open = current
            logger.info("低置信度截图 of session %d go into %s", frame.session_id, current.key)
        return KeptFrame(current.key, current.name, index)

    @staticmethod
    def _new_record(frame: HardFrame) -> VideoRecord:
        # Named after when its first frame was on the screen, in the local time of this machine
        shown_at = datetime.now().astimezone() - timedelta(seconds=max(0.0, time.perf_counter() - frame.t))
        name = f"打地鼠低置信度 第{frame.session_id}次 {shown_at:%Y-%m-%d %H:%M:%S}"
        sha256 = hashlib.sha256(f"{name}\n{uuid.uuid4().hex}".encode()).hexdigest()  # only to tell it apart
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
        """What the model found, as suggestions with the class ids of the save directory."""
        numbers = frame_classes(frame.names, {}, self._classes.list(workspace))
        return [Box(numbers[found.class_id], found.x1, found.y1, found.x2, found.y2, round(float(found.confidence), 4))
                for found in frame.found if found.class_id in numbers]
