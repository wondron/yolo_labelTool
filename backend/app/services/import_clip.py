"""保留数据：打地鼠最近几秒的画面，保存在内存中（app.services.whack.clip），变成保存位置中的
一个视频，可以像导入的视频一样标注。

    images/<key>/<key>_000000.jpg …   这些帧，从第一帧起按 1 / clip_fps 秒的网格编号
    videos/<key>.json                  最后写入：在它出现之前，没有任何地方列出这个片段

一帧的编号取决于它被保留的时间，因此页面为它显示的时间（编号 / fps）就是
它在片段中的位置，即使中间有间隔（屏幕静止不动，循环停滞）也一样。没有视频
文件：片段在写入时就已完整，导入无法向它追加内容。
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
from app.repositories.videos import SOURCE_CLIP, VideoRecord, VideosRepository, make_key
from app.repositories.workspace import Workspace
from app.services.whack.clip import ClipFrame

logger = logging.getLogger("import")

_FREE_SPACE_MARGIN = 64 * 2**20


def place_frames(frames: Sequence[ClipFrame], fps: int) -> list[tuple[int, ClipFrame]]:
    """每一帧及其在从第一帧起以 1 / fps 秒为间隔的网格上的编号，最旧的在前。落在
    前一帧编号上的帧会被略过：它被保留得比 fps 所说的更密（之后
    调低了该设置），而两者只相差零点几秒。"""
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
        self._lock = threading.Lock()  # 同时点击两次：第二次会发现第一次写入的内容

    def save(self, workspace: Workspace, frames: Sequence[ClipFrame], *, fps: int) -> VideoRecord:
        """frames：最旧的在前，全部为同一尺寸，至少一帧。同样的帧保存两次（同时点击两次）
        算一个视频。"""
        with self._lock:
            return self._save(workspace, frames, fps)

    def _save(self, workspace: Workspace, frames: Sequence[ClipFrame], fps: int) -> VideoRecord:
        placed = place_frames(frames, fps)[-self._settings.max_frames_per_video:]
        first = placed[0][0]
        placed = [(index - first, frame) for index, frame in placed]
        digest = hashlib.sha256()
        for _, frame in placed:
            # 时刻和画面都算：静止的屏幕保留两次是两个片段，同一次点击发送两次是一个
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

        # 以其第一帧出现在屏幕上的时刻命名，使用本机的本地时间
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
            source=SOURCE_CLIP,
        )
        try:
            for index, frame in placed:
                self._videos.add_frame(workspace, record.key, index, frame.jpeg)
            self._videos.save(workspace, record)
        except OSError:
            shutil.rmtree(workspace.images_dir / record.key, ignore_errors=True)  # 没有记录就不能有帧
            raise
        logger.info("kept %d frames of whack-a-mole as %s", len(placed), record.key)
        return record
