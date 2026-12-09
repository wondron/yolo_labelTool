from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from app.core.config.settings import Settings
from app.repositories.auto_label import AutoLabelRepository
from app.repositories.classes import ClassesRepository
from app.repositories.labels import LabelsRepository
from app.repositories.videos import VideosRepository
from app.repositories.workspace import WorkspaceManager
from app.services.auto_label import AutoLabelUseCase
from app.services.browse_videos import BrowseVideosUseCase
from app.services.build_dataset import BuildDatasetUseCase
from app.services.extract_frames import ExtractFramesUseCase
from app.services.import_clip import ImportClipUseCase
from app.services.import_video import ImportVideoUseCase
from app.services.keep_hard_frames import KeepHardFramesUseCase
from app.services.train_export import TrainExportEngine, build_engine
from app.services.video_detect import VideoDetectEngine, build_engine as build_video_detect_engine
from app.services.whack.engine import WhackEngine, build_engine as build_whack_engine
from app.workers.auto_label import AutoLabelWorker
from app.workers.extraction import ExtractionWorker


@dataclass(slots=True)
class ApplicationState:
    """Everything owned by one FastAPI application instance."""

    settings: Settings
    workspaces: WorkspaceManager
    videos: VideosRepository
    labels: LabelsRepository
    classes: ClassesRepository
    worker: ExtractionWorker
    browse_videos: BrowseVideosUseCase
    import_video: ImportVideoUseCase
    import_clip: ImportClipUseCase  # 保留数据 of whack-a-mole
    keep_hard_frames: KeepHardFramesUseCase  # 低置信度截图 of whack-a-mole
    build_dataset: BuildDatasetUseCase
    auto_label: AutoLabelUseCase
    auto_label_worker: AutoLabelWorker
    train_export: TrainExportEngine
    video_detect: VideoDetectEngine
    whack: WhackEngine


def build_state(settings: Settings) -> ApplicationState:
    """Wire the parts together; nothing is opened or started here (see lifespan)."""
    videos = VideosRepository()
    labels = LabelsRepository()
    classes = ClassesRepository()
    worker = ExtractionWorker(ExtractFramesUseCase(videos, settings.video).run)
    auto_label = AutoLabelUseCase(videos, labels, classes, AutoLabelRepository(), settings.auto_label)
    auto_label_worker = AutoLabelWorker(auto_label.run)

    def get_auto_label_status() -> str | None:
        return auto_label_worker.active_status()

    train_export = build_engine(get_auto_label_status=get_auto_label_status)
    video_detect = build_video_detect_engine(
        video=settings.video,
        auto_label=settings.auto_label,
        get_auto_label_status=get_auto_label_status,
        get_train_export_busy=train_export.is_busy,
    )
    workspaces = WorkspaceManager(settings.storage.default_save_dir, settings.storage.choice_file)
    whack = build_whack_engine(
        settings=settings.whack,
        auto_label=settings.auto_label,
        get_auto_label_status=get_auto_label_status,
        get_train_export_busy=train_export.is_busy,
        get_video_detect_busy=video_detect.is_busy,
        jpeg_quality=settings.video.jpeg_quality,  # kept frames become annotation data like extracted ones
    )
    keep_hard_frames = KeepHardFramesUseCase(videos, labels, classes, settings.video)
    # 低置信度截图 go into the save directory in use when each of them is written
    whack.hard.sink = lambda frame: keep_hard_frames.keep(workspaces.require(), frame)
    return ApplicationState(
        settings=settings,
        workspaces=workspaces,
        videos=videos,
        labels=labels,
        classes=classes,
        worker=worker,
        browse_videos=BrowseVideosUseCase(videos, labels, worker),
        import_video=ImportVideoUseCase(videos, worker, settings.video),
        import_clip=ImportClipUseCase(videos, settings.video),
        keep_hard_frames=keep_hard_frames,
        build_dataset=BuildDatasetUseCase(videos, labels, classes),
        auto_label=auto_label,
        auto_label_worker=auto_label_worker,
        train_export=train_export,
        video_detect=video_detect,
        whack=whack,
    )


def get_application_state(request: Request) -> ApplicationState:
    """Return the initialized state for the current FastAPI application."""
    runtime = getattr(request.app.state, "runtime", None)
    if not isinstance(runtime, ApplicationState):
        raise RuntimeError("application state is not initialized; lifespan must be running")
    return runtime