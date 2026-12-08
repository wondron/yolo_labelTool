"""The thread that extracts frames, one video at a time.

Jobs live in memory. If the process ends halfway, the frames extracted so far are kept and
the video's record stays incomplete: the page shows it as interrupted, and uploading the same
video again continues it.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from app.clients.video_reader import ReadingStopped
from app.core import errors
from app.core.enums import VideoStatus
from app.repositories.workspace import Workspace
from app.services.extract_frames import ExtractionJob

logger = logging.getLogger("extraction")

# Long enough for the frame being written; the thread checks between frames
_RELEASE_TIMEOUT_SECONDS = 20.0


class ExtractionWorker:
    def __init__(self, extract: Callable[[ExtractionJob, Callable[[], bool]], None]) -> None:
        self._extract = extract
        self._changed = threading.Condition()  # guards everything below
        self._queue: deque[ExtractionJob] = deque()
        self._current: ExtractionJob | None = None
        self._latest: dict[tuple[Path, str], ExtractionJob] = {}
        self._held: set[tuple[Path, str]] = set()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="extraction", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self._changed:
            self._stopping = True
            self._changed.notify_all()
        if self._thread.is_alive():
            self._thread.join(_RELEASE_TIMEOUT_SECONDS)

    def submit(self, job: ExtractionJob, register: Callable[[], None]) -> None:
        """Queue a job. register() writes the video's record: only when the job is accepted, and
        before the thread can finish it."""
        with self._changed:
            previous = self._latest.get(job.slot)
            active = previous is not None and previous.status in (VideoStatus.QUEUED, VideoStatus.EXTRACTING)
            if active:
                raise errors.video_busy("这个视频正在抽帧，请等它完成")
            if job.slot in self._held:
                raise errors.video_busy("这个视频正在删除或正在删除其中的图片，请稍后再上传")
            register()
            self._latest[job.slot] = job
            self._queue.append(job)
            self._changed.notify_all()

    def job(self, workspace: Workspace, key: str) -> ExtractionJob | None:
        """The video's latest job in this process, running or finished."""
        with self._changed:
            return self._latest.get((workspace.root, key))

    @contextmanager
    def hold(self, workspace: Workspace, key: str) -> Iterator[None]:
        """Inside the block nothing writes frames of this video: a queued job is dropped, a running
        one is stopped first, a new one is refused. Deleting a video needs this, because Windows
        cannot delete files that are in use."""
        slot = (workspace.root, key)
        with self._changed:
            if slot in self._held:
                raise errors.video_busy("这个视频正在被删除，请稍后再试")
            self._held.add(slot)
        try:
            with self._changed:
                for job in [job for job in self._queue if job.slot == slot]:
                    self._queue.remove(job)
                    job.status = VideoStatus.INTERRUPTED
                    self._discard_source(job)
                if self._current is not None and self._current.slot == slot:
                    self._current.cancelled = True
                free = self._changed.wait_for(
                    lambda: self._current is None or self._current.slot != slot, _RELEASE_TIMEOUT_SECONDS
                )
                if not free:
                    raise errors.video_busy("这个视频还在抽帧，暂时停不下来，请稍后再试")
            yield
        finally:
            with self._changed:
                self._held.discard(slot)

    @contextmanager
    def idle(self, workspace: Workspace, key: str) -> Iterator[None]:
        """Inside the block nothing writes frames of this video and no extraction of it starts. Unlike hold(),
        one queued or under way is not stopped: VIDEO_BUSY until it has finished (deleting some frames must
        not cost the user the rest of an extraction)."""
        slot = (workspace.root, key)
        with self._changed:
            if slot in self._held:
                raise errors.video_busy("这个视频正在删除或正在删除其中的图片，请稍后再试")
            if (self._current is not None and self._current.slot == slot) or any(job.slot == slot for job in self._queue):
                raise errors.video_busy("这个视频正在抽帧，请等抽完再删除图片")
            self._held.add(slot)
        try:
            yield
        finally:
            with self._changed:
                self._held.discard(slot)

    def forget(self, workspace: Workspace, key: str) -> None:
        with self._changed:
            self._latest.pop((workspace.root, key), None)

    # -- the thread -----------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._stopping or self._queue)
                if self._stopping:
                    return
                job = self._queue.popleft()
                job.status = VideoStatus.EXTRACTING
                self._current = job
            status, error = self._process(job)
            self._discard_source(job)
            with self._changed:
                job.status, job.error = status, error
                self._current = None
                self._changed.notify_all()

    def _process(self, job: ExtractionJob) -> tuple[VideoStatus, str | None]:
        label = f"{job.record.key} (every {job.record.interval_seconds:g}s)"
        logger.info("extracting %s", label)
        try:
            self._extract(job, lambda: job.cancelled or self._stopping)
        except ReadingStopped:
            logger.info("stopped %s after %d new frames", label, job.added)
            return VideoStatus.INTERRUPTED, None
        except errors.AppError as exc:
            logger.warning("failed %s: %s", label, exc.detail)
            return VideoStatus.FAILED, errors.client_detail(exc)
        except OSError as exc:
            logger.exception("failed %s", label)
            return VideoStatus.FAILED, errors.storage_error(exc).detail
        except Exception:  # whatever it was, the thread has to live on for the next video
            logger.exception("failed %s", label)
            return VideoStatus.FAILED, "抽帧失败，请查看后端日志"
        logger.info("finished %s, %d new frames", label, job.added)
        return VideoStatus.READY, None

    @staticmethod
    def _discard_source(job: ExtractionJob) -> None:
        try:
            job.source.unlink(missing_ok=True)
        except OSError as exc:  # left for Workspace.prepare at the next start
            logger.warning("cannot delete the uploaded file %s: %s", job.source, exc)
