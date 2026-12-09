"""抽帧的线程，一次一个视频。

作业只存在于内存中。如果进程中途结束，到那时已抽出的帧会保留，
视频的记录保持未完成：页面把它显示为已中断，再次上传同一个
视频会继续它。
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

# 足够长，以覆盖正在写入的那一帧；线程在帧之间检查
_RELEASE_TIMEOUT_SECONDS = 20.0


class ExtractionWorker:
    def __init__(self, extract: Callable[[ExtractionJob, Callable[[], bool]], None]) -> None:
        self._extract = extract
        self._changed = threading.Condition()  # 保护下面的一切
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
        """把作业加入队列。register() 写入视频的记录：只在作业被接受时，并且
        在线程能完成它之前。"""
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
        """本进程中该视频最近的作业，运行中或已结束。"""
        with self._changed:
            return self._latest.get((workspace.root, key))

    @contextmanager
    def hold(self, workspace: Workspace, key: str) -> Iterator[None]:
        """在代码块内，没有任何东西写入这个视频的帧：排队的作业会被丢弃，运行中的
        会先被停止，新的会被拒绝。删除视频需要这样做，因为 Windows
        无法删除正在使用的文件。"""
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
        """在代码块内，没有任何东西写入这个视频的帧，也不会开始它的抽帧。与 hold() 不同，
        排队的或正在进行的不会被停止：VIDEO_BUSY 直到它结束（删除部分帧
        不应让用户损失抽帧的其余部分）。"""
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

    # -- 线程 -----------------------------------------------------------------------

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
        except Exception:  # 无论是什么，线程都必须继续存活以处理下一个视频
            logger.exception("failed %s", label)
            return VideoStatus.FAILED, "抽帧失败，请查看后端日志"
        logger.info("finished %s, %d new frames", label, job.added)
        return VideoStatus.READY, None

    @staticmethod
    def _discard_source(job: ExtractionJob) -> None:
        try:
            job.source.unlink(missing_ok=True)
        except OSError as exc:  # 留给下次启动时的 Workspace.prepare
            logger.warning("cannot delete the uploaded file %s: %s", job.source, exc)
