from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from app.core.config.settings import Settings
from app.repositories.classes import ClassesRepository
from app.repositories.labels import LabelsRepository
from app.repositories.videos import VideosRepository
from app.repositories.workspace import WorkspaceManager
from app.services.browse_videos import BrowseVideosUseCase
from app.services.build_dataset import BuildDatasetUseCase
from app.services.extract_frames import ExtractFramesUseCase
from app.services.import_video import ImportVideoUseCase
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
    build_dataset: BuildDatasetUseCase


def build_state(settings: Settings) -> ApplicationState:
    """Wire the parts together; nothing is opened or started here (see lifespan)."""
    videos = VideosRepository()
    labels = LabelsRepository()
    classes = ClassesRepository()
    worker = ExtractionWorker(ExtractFramesUseCase(videos, settings.video).run)
    return ApplicationState(
        settings=settings,
        workspaces=WorkspaceManager(settings.storage.default_save_dir, settings.storage.choice_file),
        videos=videos,
        labels=labels,
        classes=classes,
        worker=worker,
        browse_videos=BrowseVideosUseCase(videos, labels, worker),
        import_video=ImportVideoUseCase(videos, worker, settings.video),
        build_dataset=BuildDatasetUseCase(videos, labels, classes),
    )


def get_application_state(request: Request) -> ApplicationState:
    """Return the initialized state for the current FastAPI application."""
    runtime = getattr(request.app.state, "runtime", None)
    if not isinstance(runtime, ApplicationState):
        raise RuntimeError("application state is not initialized; lifespan must be running")
    return runtime
