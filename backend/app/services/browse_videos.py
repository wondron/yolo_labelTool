"""页面上显示的关于视频和帧的内容：磁盘上的文件加上正在运行的抽帧。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from app.core import errors
from app.core.enums import FrameStatus, VideoStatus
from app.repositories.labels import LabelsRepository
from app.repositories.videos import VideoRecord, VideosRepository, frame_name
from app.repositories.workspace import Workspace
from app.workers.extraction import ExtractionWorker


@dataclass(frozen=True, slots=True)
class VideoView:
    record: VideoRecord
    status: VideoStatus
    progress: float
    added: int | None  # 最近一次导入新增的帧；它在更早的进程中运行时为 None
    error: str | None
    frame_count: int
    done_count: int
    suggested_count: int
    skipped_count: int
    cover_index: int | None  # 作为视频封面显示的帧


@dataclass(frozen=True, slots=True)
class FrameView:
    index: int
    seconds: float
    status: FrameStatus
    has_boxes: bool
    class_ids: tuple[int, ...] | None  # 框用到的类别；没要（classes=False）时为 None


class BrowseVideosUseCase:
    def __init__(self, videos: VideosRepository, labels: LabelsRepository, worker: ExtractionWorker) -> None:
        self._videos = videos
        self._labels = labels
        self._worker = worker

    def list(self, workspace: Workspace) -> list[VideoView]:
        return [self.view(workspace, record) for record in self._videos.list(workspace)]

    def get(self, workspace: Workspace, key: str) -> VideoView:
        return self.view(workspace, self._videos.get(workspace, key))

    def view(self, workspace: Workspace, record: VideoRecord) -> VideoView:
        job = self._worker.job(workspace, record.key)
        if job is not None:
            status, progress = job.status, job.progress
        else:
            status, progress = (VideoStatus.READY if record.complete else VideoStatus.INTERRUPTED), 0.0
        indexes = self._videos.frame_indexes(workspace, record.key)
        labels = self._labels.overview(workspace, record.key)
        found = [labels[name].status for index in indexes if (name := frame_name(record.key, index)) in labels]
        return VideoView(
            record=record,
            status=status,
            progress=1.0 if status is VideoStatus.READY else progress,
            added=None if job is None else job.added,
            error=None if job is None else job.error,
            frame_count=len(indexes),
            done_count=found.count(FrameStatus.DONE),
            suggested_count=found.count(FrameStatus.SUGGESTED),
            skipped_count=found.count(FrameStatus.SKIPPED),
            cover_index=indexes[0] if indexes else None,
        )

    def frames(self, workspace: Workspace, key: str, *, classes: bool = False) -> list[FrameView]:
        """classes：同时读出每一帧的框用到的类别，用于按类别筛选（要读每个标注文件）。"""
        record = self._videos.get(workspace, key)
        labels = self._labels.overview(workspace, key, classes=classes)
        unlabelled = () if classes else None
        frames = []
        for index in self._videos.frame_indexes(workspace, key):
            label = labels.get(frame_name(key, index))
            frames.append(FrameView(
                index=index,
                # 用于显示；对固定帧率是精确的
                seconds=index / record.fps if record.fps else 0.0,
                status=label.status if label else FrameStatus.PENDING,
                has_boxes=label.has_boxes if label else False,
                class_ids=label.class_ids if label else unlabelled,
            ))
        return frames

    def delete(self, workspace: Workspace, key: str) -> None:
        """停止抽帧之后的视频及其帧和标注。"""
        record = self._videos.get(workspace, key)
        with self._worker.hold(workspace, key), workspace.lock:
            self._videos.delete(workspace, record)
            self._worker.forget(workspace, key)

    def delete_frames(self, workspace: Workspace, key: str, indexes: Iterable[int]) -> int:
        """一个视频的部分帧，每帧带有它的标注和缩略图；返回其中有多少帧原本存在
        （再次请求一个已经不在的帧不是错误，因此请求可以重复）。视频正在抽帧时为
        VIDEO_BUSY。

        先把它们的编号加入视频的记录：再次导入同一个视频以使其
        更密时不会把它们带回来，即使这里中途停下也一样。然后逐帧处理，先删标注
        再删图像，每一帧都在保存标注所用的锁下进行：一次保存要么找到
        该帧并随它一起被删除，要么找不到它（FRAME_NOT_FOUND）；自动标注运行在写入建议之前
        会在同一把锁下检查图像。

        没有视频文件的（保留数据的片段、低置信度截图、不确定的画面），记录里的大小就是它的帧的大小：删完按
        剩下的帧重新算。上传的视频记的是视频文件的大小，不变。"""
        self._videos.get(workspace, key)  # 在持有任何东西之前先 VIDEO_NOT_FOUND
        wanted = set(indexes)
        with self._worker.idle(workspace, key):
            with workspace.lock:
                record = self._videos.get(workspace, key)
                gone = sorted(wanted.intersection(self._videos.frame_indexes(workspace, key)))
                if not gone:
                    return 0
                deleted = tuple(sorted({*record.deleted_frames, *gone}))
                self._videos.save(workspace, replace(record, deleted_frames=deleted))
            for index in gone:
                with workspace.lock:  # 逐帧处理：其他窗口可以在间隙中保存
                    self._labels.delete(workspace, key, frame_name(key, index))
                    self._videos.delete_frame(workspace, key, index)
            if record.source is not None:
                self._resize(workspace, key)
        return len(gone)

    def _resize(self, workspace: Workspace, key: str) -> None:
        """没有视频文件的视频：记录里的大小改成它现有的帧图像一共多大。在写它的帧的那把锁下重新读记录
        （点击时可能正往里放，页面上可能刚把整个视频删了）。"""
        with workspace.lock:
            try:
                record = self._videos.get(workspace, key)
            except errors.AppError:
                return  # 删图的时候整个视频被删掉了
            size = self._videos.frames_bytes(workspace, key)
            if size != record.size_bytes:
                self._videos.save(workspace, replace(record, size_bytes=size))
