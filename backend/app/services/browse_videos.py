"""What the pages show about videos and frames: the files on disk plus the running extraction."""

from __future__ import annotations

from dataclasses import dataclass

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
    added: int | None  # frames the latest import added; None when it ran in an earlier process
    error: str | None
    frame_count: int
    done_count: int
    suggested_count: int
    skipped_count: int
    cover_index: int | None  # the frame to show as the video's picture


@dataclass(frozen=True, slots=True)
class FrameView:
    index: int
    seconds: float
    status: FrameStatus
    has_boxes: bool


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

    def frames(self, workspace: Workspace, key: str) -> list[FrameView]:
        record = self._videos.get(workspace, key)
        labels = self._labels.overview(workspace, key)
        frames = []
        for index in self._videos.frame_indexes(workspace, key):
            label = labels.get(frame_name(key, index))
            frames.append(FrameView(
                index=index,
                # For display; exact for constant frame rates
                seconds=index / record.fps if record.fps else 0.0,
                status=label.status if label else FrameStatus.PENDING,
                has_boxes=label.has_boxes if label else False,
            ))
        return frames

    def delete(self, workspace: Workspace, key: str) -> None:
        """The video with its frames and labels, after stopping its extraction."""
        record = self._videos.get(workspace, key)
        with self._worker.hold(workspace, key), workspace.lock:
            self._videos.delete(workspace, record)
            self._worker.forget(workspace, key)
