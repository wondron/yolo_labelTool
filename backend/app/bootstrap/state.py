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
from app.services.keep_uncertain_frames import KeepUncertainFramesUseCase
from app.services.label_check import LabelCheckUseCase
from app.services.train_export import TrainExportEngine, build_engine
from app.services.video_detect import VideoDetectEngine, build_engine as build_video_detect_engine
from app.services.whack.engine import WhackEngine, build_engine as build_whack_engine
from app.workers.auto_label import AutoLabelWorker
from app.workers.extraction import ExtractionWorker
from app.workers.label_check import LabelCheckWorker


@dataclass(slots=True)
class ApplicationState:
    """一个 FastAPI 应用实例所拥有的全部内容。"""

    settings: Settings
    workspaces: WorkspaceManager
    videos: VideosRepository
    labels: LabelsRepository
    classes: ClassesRepository
    worker: ExtractionWorker
    browse_videos: BrowseVideosUseCase
    import_video: ImportVideoUseCase
    import_clip: ImportClipUseCase  # 打地鼠的保留数据
    keep_hard_frames: KeepHardFramesUseCase  # 打地鼠的低置信度截图
    keep_uncertain_frames: KeepUncertainFramesUseCase  # 打地鼠记成不确定的动物的画面
    build_dataset: BuildDatasetUseCase
    auto_label: AutoLabelUseCase
    auto_label_worker: AutoLabelWorker
    label_check: LabelCheckUseCase  # 标注质检：用模型核对已标注的帧
    label_check_worker: LabelCheckWorker
    train_export: TrainExportEngine
    video_detect: VideoDetectEngine
    whack: WhackEngine


def build_state(settings: Settings) -> ApplicationState:
    """把各部分组装起来；这里不打开也不启动任何东西（见 lifespan）。"""
    videos = VideosRepository()
    labels = LabelsRepository()
    classes = ClassesRepository()
    worker = ExtractionWorker(ExtractFramesUseCase(videos, settings.video).run)
    auto_label = AutoLabelUseCase(videos, labels, classes, AutoLabelRepository(), settings.auto_label)
    auto_label_worker = AutoLabelWorker(auto_label.run)
    # 模型的类别怎么对上这里的类别，沿用自动标注记下的对应（同一个 auto_label.json）
    label_check = LabelCheckUseCase(videos, labels, classes, AutoLabelRepository(), settings.auto_label)
    label_check_worker = LabelCheckWorker(label_check.run)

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
        jpeg_quality=settings.video.jpeg_quality,  # 保留下来的帧和抽出的帧一样成为标注数据
    )
    keep_hard_frames = KeepHardFramesUseCase(videos, labels, classes, settings.video)
    # 低置信度截图写入保存位置，写入时使用当时正在使用的保存位置
    whack.hard.sink = lambda frame: keep_hard_frames.keep(workspaces.require(), frame)
    keep_uncertain_frames = KeepUncertainFramesUseCase(videos, settings.video)
    # 记成不确定的动物的原始画面也一样：放进当时正在使用的保存位置，一个场次最多放设置里的那么多张
    whack.store.uncertain_sink = lambda shots: keep_uncertain_frames.keep(
        workspaces.require(), shots, limit=whack.config.uncertain_max_frames)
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
        keep_uncertain_frames=keep_uncertain_frames,
        build_dataset=BuildDatasetUseCase(videos, labels, classes),
        auto_label=auto_label,
        auto_label_worker=auto_label_worker,
        label_check=label_check,
        label_check_worker=label_check_worker,
        train_export=train_export,
        video_detect=video_detect,
        whack=whack,
    )


def get_application_state(request: Request) -> ApplicationState:
    """返回当前 FastAPI 应用已初始化的状态。"""
    runtime = getattr(request.app.state, "runtime", None)
    if not isinstance(runtime, ApplicationState):
        raise RuntimeError("application state is not initialized; lifespan must be running")
    return runtime