"""保留数据: the last seconds of whack-a-mole, kept in memory (app.services.whack.clip), become a video of the
save directory, to be annotated like an imported one.

    images/<key>/<key>_000000.jpg …   the frames, numbered on a grid of 1 / clip_fps seconds from the first
    videos/<key>.json                  written last: until it is there, nothing lists the clip

A frame's number follows the time it was kept at, so the time the page shows for it (number / fps) is
where it was in the clip, also after a gap (the screen stood still, the loop stalled). There is no video
file: the clip is complete when it is written, and importing cannot add to it.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import struct
import threading
import time
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from app.core import errors
from app.core.config.settings import VideoSettings
from app.repositories.videos import VideoRecord, VideosRepository, make_key
from app.repositories.workspace import Workspace
from app.services.whack.clip import ClipFrame

logger = logging.getLogger("import")

_FREE_SPACE_MARGIN = 64 * 2**20


def place_frames(frames: Sequence[ClipFrame], fps: int) -> list[tuple[int, ClipFrame]]:
    """Each frame with its number on the grid of 1 / fps seconds from the first one, oldest first. A frame
    that falls on the number of the one before it is left out: it was kept more densely than fps says (the
    setting was lowered since), and the two are a fraction of a second apart."""
    placed: list[tuple[int, ClipFrame]] = []
    for frame in frames:
        index = round((frame.t - frames[0].t) * fps)
        if not placed or index > placed[-1][0]:
            placed.append((index, frame))
    return placed


class ImportClipUseCase:
    def __init__(self, videos: VideosRepository, settings: VideoSettings) -> None:
        self._videos = videos
        self._settings = settings
        self._lock = threading.Lock()  # two clicks at once: the second finds what the first wrote

    def save(self, workspace: Workspace, frames: Sequence[ClipFrame], *, fps: int) -> VideoRecord:
        """frames: oldest first, all of one size, at least one. The same frames saved twice (two clicks at once)
        are one video."""
        with self._lock:
            return self._save(workspace, frames, fps)

    def _save(self, workspace: Workspace, frames: Sequence[ClipFrame], fps: int) -> VideoRecord:
        placed = place_frames(frames, fps)[-self._settings.max_frames_per_video:]
        first = placed[0][0]
        placed = [(index - first, frame) for index, frame in placed]
        digest = hashlib.sha256()
        for _, frame in placed:
            # The moment as well as the picture: a still screen kept twice is two clips, one click sent twice is one
            digest.update(struct.pack("<d", frame.t))
            digest.update(frame.jpeg)
        sha256 = digest.hexdigest()
        known = self._videos.find_by_content(workspace, sha256)
        if known is not None:
            return known
        size = sum(len(frame.jpeg) for _, frame in placed)
        free = shutil.disk_usage(workspace.root).free
        if free < size + _FREE_SPACE_MARGIN:
            raise errors.insufficient_storage(f"保存目录所在磁盘只剩 {free / 2**20:.0f} MB，放不下这段画面")

        # Named after when its first frame was on the screen, in the local time of this machine
        shown_at = datetime.now().astimezone() - timedelta(seconds=time.perf_counter() - placed[0][1].t)
        name = f"打地鼠 {shown_at:%Y-%m-%d %H:%M:%S}"
        newest = placed[-1][1]
        record = VideoRecord(
            key=make_key(name, sha256),
            name=name,
            sha256=sha256,
            size_bytes=size,
            width=newest.width,
            height=newest.height,
            fps=float(fps),
            duration_seconds=(placed[-1][0] + 1) / fps,
            interval_seconds=round(1 / fps, 3),
            imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            complete=True,
        )
        try:
            for index, frame in placed:
                self._videos.add_frame(workspace, record.key, index, frame.jpeg)
            self._videos.save(workspace, record)
        except OSError:
            shutil.rmtree(workspace.images_dir / record.key, ignore_errors=True)  # no frames without a record
            raise
        logger.info("kept %d frames of whack-a-mole as %s", len(placed), record.key)
        return record
