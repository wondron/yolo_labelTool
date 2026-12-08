"""What the pages show about videos and frames: the files on disk plus the running extraction."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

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

    def delete_frames(self, workspace: Workspace, key: str, indexes: Iterable[int]) -> int:
        """Some frames of a video, each with its labels and thumbnail; returns how many of them were there
        (asking again for one that is gone is not an error, so a request can be repeated). VIDEO_BUSY while
        the video is being extracted.

        Their numbers are added to the video's record first: importing the same video again, to make it
        denser, does not bring them back, also when this stops halfway. Then frame by frame, the labels
        before the image, each under the lock that saving an annotation takes: a save either finds the
        frame and is deleted with it, or does not find it (FRAME_NOT_FOUND); an auto-labelling run checks
        the image under the same lock before it writes a suggestion."""
        self._videos.get(workspace, key)  # VIDEO_NOT_FOUND before anything is held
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
                with workspace.lock:  # frame by frame: other windows can save in between
                    self._labels.delete(workspace, key, frame_name(key, index))
                    self._videos.delete_frame(workspace, key, index)
        return len(gone)
