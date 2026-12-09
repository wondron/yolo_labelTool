"""把一个上传的视频变成帧图像。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from app.clients.video_reader import SampleReader, encode_jpeg
from app.core import errors
from app.core.config.settings import VideoSettings
from app.core.enums import VideoStatus
from app.repositories.videos import VideoRecord, VideosRepository
from app.repositories.workspace import Workspace


@dataclass(slots=True, eq=False)
class ExtractionJob:
    """一次进行中的导入；只存在于内存中（app.workers.extraction）。"""

    workspace: Workspace
    record: VideoRecord
    source: Path  # 上传的文件；作业结束时删除
    status: VideoStatus = VideoStatus.QUEUED
    progress: float = 0.0
    added: int = 0  # 之前不存在的帧
    error: str | None = None
    cancelled: bool = False

    @property
    def slot(self) -> tuple[Path, str]:
        """哪个保存位置的哪个视频。"""
        return self.workspace.root, self.record.key


class ExtractFramesUseCase:
    def __init__(self, videos: VideosRepository, settings: VideoSettings) -> None:
        self._videos = videos
        self._settings = settings

    def run(self, job: ExtractionJob, should_stop: Callable[[], bool]) -> None:
        """补上缺少的帧。已经存在的帧及其标注永远不会被改动：
        再次导入同一个视频会继续被中断的导入，或使它更密。在页面上删除的
        帧不算缺少。"""
        record, limit = job.record, self._settings.max_frames_per_video
        have = set(self._videos.frame_indexes(job.workspace, record.key)) | set(record.deleted_frames)
        reader = SampleReader(job.source, record.interval_seconds)
        total = 0
        for sample in reader.read(have, should_stop):
            total += 1
            if total > limit:
                raise errors.too_many_frames(
                    f"已抽出 {limit} 帧，达到单个视频的上限，后面的画面没有抽取；请调大抽帧间隔后重新上传"
                )
            if sample.image is not None:
                jpeg = encode_jpeg(sample.image, self._settings.jpeg_quality)
                self._videos.add_frame(job.workspace, record.key, sample.index, jpeg)
                job.added += 1
            if record.duration_seconds:
                job.progress = min(0.99, sample.seconds / record.duration_seconds)
        if total == 0:
            raise errors.video_unreadable("没有解码出任何画面：文件不完整，或编码格式不支持")
        warning = self._short_read(record.duration_seconds, reader.position)
        self._videos.save(job.workspace, replace(record, complete=True, warning=warning))

    @staticmethod
    def _short_read(stated: float, decoded: float) -> str | None:
        """OpenCV 报告损坏的结尾与文件结束的方式相同。"""
        if stated - decoded <= max(2.0, stated * 0.05):
            return None
        return f"文件标称 {stated:.0f} 秒，只解码到第 {decoded:.0f} 秒，后面的画面没有抽取；文件可能不完整"
