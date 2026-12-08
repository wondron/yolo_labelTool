"""Receiving one uploaded video: store it, check it can be decoded, queue its extraction."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import shutil
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path, PurePath

from app.clients.video_reader import probe_video
from app.core import errors
from app.core.config.settings import VideoSettings
from app.repositories.videos import VideoRecord, VideosRepository, make_key
from app.repositories.workspace import Workspace
from app.services.extract_frames import ExtractionJob
from app.workers.extraction import ExtractionWorker

logger = logging.getLogger("import")

_WRITE_SIZE = 4 * 2**20
_FREE_SPACE_MARGIN = 2**30  # room for the frames


class ImportVideoUseCase:
    def __init__(self, videos: VideosRepository, worker: ExtractionWorker, settings: VideoSettings) -> None:
        self._videos = videos
        self._worker = worker
        self._settings = settings

    async def receive(
        self,
        workspace: Workspace,
        *,
        name: str,
        interval_seconds: float,
        declared_size: int | None,
        body: AsyncIterator[bytes],
    ) -> VideoRecord:
        """The upload is streamed to disk: videos are far larger than memory should be."""
        suffix = self._check_request(workspace, name, declared_size)
        part = workspace.uploads_dir / f"{uuid.uuid4().hex}.{suffix}"
        try:
            sha256, size = await self._store(body, part)
        except BaseException:  # including a client that went away
            self._discard(part)
            raise
        # From here on the file is dealt with in the thread, which finishes even if this request is cancelled
        return await asyncio.to_thread(self._accept, workspace, name, interval_seconds, part, sha256, size)

    def _accept(self, workspace: Workspace, name: str, interval_seconds: float, part: Path, sha256: str,
                size: int) -> VideoRecord:
        try:
            return self._register(workspace, name, interval_seconds, part, sha256, size)
        except BaseException:  # once queued, the job owns the file
            self._discard(part)
            raise

    @staticmethod
    def _discard(part: Path) -> None:
        try:
            part.unlink(missing_ok=True)
        except OSError as exc:  # left for Workspace.prepare at the next start
            logger.warning("cannot delete the rejected upload %s: %s", part, exc)

    def _check_request(self, workspace: Workspace, name: str, declared_size: int | None) -> str:
        suffix = PurePath(name).suffix.lower().lstrip(".")
        if suffix not in self._settings.extensions:
            what = f"不支持 .{suffix} 文件" if suffix else "文件名没有扩展名"
            raise errors.unsupported_media_type(f"{what}，可以上传：{'、'.join(self._settings.extensions)}")
        if declared_size is not None:
            self._check_size(declared_size)
            free = shutil.disk_usage(workspace.root).free
            if free < declared_size + _FREE_SPACE_MARGIN:
                raise errors.insufficient_storage(f"保存目录所在磁盘只剩 {free / 2**30:.1f} GB，放不下这个视频和抽出的图片")
        return suffix

    def _check_size(self, size: int) -> None:
        if size > self._settings.max_video_bytes:
            raise errors.file_too_large(f"视频超过 {self._settings.max_video_bytes / 2**30:g} GB 的上限")

    async def _store(self, body: AsyncIterator[bytes], part: Path) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        buffer = bytearray()
        with part.open("wb") as file:

            def flush(data: bytes) -> None:
                file.write(data)
                digest.update(data)

            async for chunk in body:
                size += len(chunk)
                self._check_size(size)
                buffer += chunk
                if len(buffer) >= _WRITE_SIZE:
                    data = bytes(buffer)
                    buffer.clear()
                    await asyncio.to_thread(flush, data)  # keeps the API responsive meanwhile
            await asyncio.to_thread(flush, bytes(buffer))
        if size == 0:
            raise errors.empty_file("上传的文件是空的")
        return digest.hexdigest(), size

    def _register(
        self, workspace: Workspace, name: str, interval_seconds: float, part: Path, sha256: str, size: int
    ) -> VideoRecord:
        info = probe_video(part)
        limit = self._settings.max_frames_per_video
        # Multiples of the interval in [0, duration): 5 s every 0.5 s is 10 frames, not 11
        expected = math.ceil(info.duration_seconds / interval_seconds - 1e-6)
        if expected > limit:
            smallest = math.ceil(info.duration_seconds / limit * 100) / 100
            raise errors.too_many_frames(
                f"这个视频长 {info.duration_seconds:.0f} 秒，每 {interval_seconds:g} 秒一帧会抽出约 {expected} 帧，"
                f"超过上限 {limit} 帧；请把间隔调到 {smallest:g} 秒以上"
            )
        # The same content under another name is still the same video: keep its folder and labels
        known = self._videos.find_by_content(workspace, sha256)
        record = VideoRecord(
            key=known.key if known else make_key(name, sha256),
            name=known.name if known else name,
            sha256=sha256,
            size_bytes=size,
            width=info.width,
            height=info.height,
            fps=info.fps,
            duration_seconds=info.duration_seconds,
            interval_seconds=interval_seconds,
            imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        job = ExtractionJob(workspace=workspace, record=record, source=part)

        def register() -> None:
            # The frames deleted on the page stay deleted. Read here, where none of them can be being
            # deleted (the worker refuses meanwhile), not with `known` above: that may be older
            try:
                deleted = self._videos.get(workspace, record.key).deleted_frames
            except (errors.AppError, ValueError, TypeError):  # a new video, or a record that cannot be read
                deleted = ()
            job.record = replace(record, deleted_frames=deleted)
            self._videos.save(workspace, job.record)

        self._worker.submit(job, register=register)
        return job.record
