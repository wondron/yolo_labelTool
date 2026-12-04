"""Letting a YOLO26 model label the frames nobody has labelled yet.

What it finds becomes a suggestion (FrameStatus.SUGGESTED): a person confirms, corrects or
discards it, and only then is the frame annotated. Frames a person has decided are never touched.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from app.clients.detector import OnnxDetector, read_class_names
from app.core import errors
from app.core.config.settings import AutoLabelSettings
from app.core.enums import AutoLabelStatus, FrameStatus
from app.repositories.auto_label import AutoLabelChoices, AutoLabelRepository
from app.repositories.classes import ClassesRepository
from app.repositories.labels import Box, LabelsRepository
from app.repositories.videos import VideosRepository, frame_name
from app.repositories.workspace import Workspace

logger = logging.getLogger("auto_label")


@dataclass(slots=True, eq=False)
class AutoLabelJob:
    """One run over the frames of the chosen videos; lives in memory only (app.workers.auto_label)."""

    workspace: Workspace
    model_path: Path
    confidence: float
    class_map: dict[str, int]  # the model's class name -> class id
    frames: list[tuple[str, int]]  # video key, frame number
    status: AutoLabelStatus = AutoLabelStatus.LOADING
    device: str | None = None  # GPU or CPU, once the model is loaded
    done: int = 0  # frames looked at
    labelled: int = 0  # frames that got boxes
    boxes: int = 0
    error: str | None = None
    cancelled: bool = False

    @property
    def active(self) -> bool:
        return self.status in (AutoLabelStatus.LOADING, AutoLabelStatus.RUNNING)

    @property
    def video_keys(self) -> list[str]:
        return list(dict.fromkeys(key for key, _ in self.frames))


def find_model(text: str) -> Path:
    """The ONNX file the user named."""
    path = Path(text.strip().strip('"'))  # Explorer's 复制文件地址 puts quotes around the path
    if not path.is_absolute():
        raise errors.model_not_found("请填写模型文件的完整路径，例如 D:\\models\\yolo26.onnx")
    if path.suffix.lower() == ".pt":
        raise errors.model_invalid(f"这是 PyTorch 模型，请先转成 ONNX：yolo export model=\"{path}\" format=onnx")
    try:
        found = path.is_file()
    except (OSError, ValueError):  # a path no file system can hold
        found = False
    if not found:
        raise errors.model_not_found(f"没有这个模型文件：{path}")
    if path.suffix.lower() != ".onnx":
        raise errors.model_invalid("模型要是 ONNX 格式，扩展名 .onnx")
    return path


class AutoLabelUseCase:
    def __init__(
        self,
        videos: VideosRepository,
        labels: LabelsRepository,
        classes: ClassesRepository,
        remembered: AutoLabelRepository,
        settings: AutoLabelSettings,
    ) -> None:
        self._videos = videos
        self._labels = labels
        self._classes = classes
        self._remembered = remembered
        self._settings = settings

    def choices(self, workspace: Workspace) -> AutoLabelChoices:
        """What was chosen last time in this save directory, else the configured defaults."""
        return self._remembered.load(workspace) or AutoLabelChoices(
            str(self._settings.model_path), self._settings.confidence, {}
        )

    def forget_class(self, workspace: Workspace, class_id: int) -> None:
        """The class was deleted: the next one added gets its number, and must not get what was chosen for it."""
        choices = self._remembered.load(workspace)
        if choices is not None and class_id in choices.class_map.values():
            others = {name: number for name, number in choices.class_map.items() if number != class_id}
            self._remembered.save(workspace, replace(choices, class_map=others))

    def set_model_path(self, workspace: Workspace, model_path: str) -> None:
        """Remember the ONNX path for auto-labelling in this save directory."""
        choices = self.choices(workspace)
        self._remembered.save(workspace, replace(choices, model_path=model_path))

    def model_classes(self, text: str) -> tuple[Path, list[str]]:
        path = find_model(text)
        return path, read_class_names(path)

    # -- one run --------------------------------------------------------------------------

    def prepare(
        self, workspace: Workspace, *, model: str, confidence: float, keys: Iterable[str], class_map: Mapping[str, int]
    ) -> AutoLabelJob:
        """Check the request and remember it for next time. Loading the model takes seconds: run() does it."""
        path = find_model(model)
        if max(class_map.values()) >= len(self._classes.list(workspace)):
            raise errors.validation_error("对应关系里有不存在的类别，请刷新页面后重试")
        frames = [(key, index) for key in dict.fromkeys(keys) for index in self._open_frames(workspace, key)]
        if not frames:
            raise errors.auto_label_empty("所选视频里没有需要标注的帧：每一帧都已标注或跳过")
        self._remembered.save(workspace, AutoLabelChoices(str(path), confidence, dict(class_map)))
        return AutoLabelJob(workspace, path, confidence, dict(class_map), frames)

    def _open_frames(self, workspace: Workspace, key: str) -> list[int]:
        """The frames no person has decided; earlier suggestions are made anew."""
        self._videos.get(workspace, key)  # a key from the request: must be a known video
        labels = self._labels.overview(workspace, key)
        decided = {name for name, label in labels.items() if label.status is not FrameStatus.SUGGESTED}
        return [index for index in self._videos.frame_indexes(workspace, key) if frame_name(key, index) not in decided]

    def run(self, job: AutoLabelJob, should_stop: Callable[[], bool]) -> None:
        """Returns early when should_stop() says so; what is labelled by then stays."""
        # A local variable: the model, with the GPU memory it takes, is freed when this returns
        detector = OnnxDetector(job.model_path, use_gpu=self._settings.use_gpu, device_id=self._settings.device_id)
        classes = {number: job.class_map[name] for number, name in detector.names.items() if name in job.class_map}
        if not classes:
            raise errors.auto_label_empty("模型里没有所选的类别，请重新读取模型")
        job.device, job.status = detector.device, AutoLabelStatus.RUNNING
        for key, index in job.frames:
            if should_stop():
                return
            boxes = self._label(job, detector, classes, key, index)
            job.done += 1
            job.labelled += boxes > 0
            job.boxes += boxes

    def _label(self, job: AutoLabelJob, detector: OnnxDetector, classes: Mapping[int, int], key: str, index: int) -> int:
        """Returns the number of boxes suggested. The lock is free while the model works."""
        workspace, name = job.workspace, frame_name(key, index)
        with workspace.lock:  # the video may be getting deleted, and Windows cannot delete an open file
            image = self._videos.read_image(workspace, key, index)
        if image is None:  # deleted since the run began, or damaged: it stays as it is for a person to see
            logger.warning("%s: no readable image", name)
            return 0
        boxes = [Box(**asdict(found)) for found in detector.detect(image, job.confidence, classes)]
        with workspace.lock:
            if not self._videos.has_frame(workspace, key, index):
                return 0
            if max(classes.values()) >= len(self._classes.list(workspace)):
                raise errors.class_not_found("有类别在标注过程中被删除，已停止；请重新选择对应关系再开始")
            return len(boxes) if self._labels.suggest(workspace, key, name, boxes) else 0

    # -- all suggestions of a video -------------------------------------------------------

    def confirm(self, workspace: Workspace, key: str) -> int:
        """Accept them as they are; returns how many frames that were."""
        self._videos.get(workspace, key)
        labels = self._labels.overview(workspace, key)
        class_count = len(self._classes.list(workspace))
        confirmed = 0
        for index in self._videos.frame_indexes(workspace, key):
            name = frame_name(key, index)
            if name not in labels or labels[name].status is not FrameStatus.SUGGESTED:
                continue
            with workspace.lock:  # frame by frame, so that other windows can save in between
                annotation = self._labels.read(workspace, key, name)
                if annotation.status is not FrameStatus.SUGGESTED:  # decided in another window just now
                    continue
                if any(box.class_id >= class_count for box in annotation.boxes):
                    raise errors.label_file_invalid(
                        f"{name}.auto 用到了不存在的类别，请在「标注」页检查这一帧，或清除这个视频的自动标注"
                    )
                self._labels.write(
                    workspace, key, name, version=annotation.version, status=FrameStatus.DONE, boxes=annotation.boxes
                )
            confirmed += 1
        return confirmed

    def clear(self, workspace: Workspace, key: str) -> int:
        """Throw them away; returns how many frames had one."""
        self._videos.get(workspace, key)
        return self._labels.clear_suggestions(workspace, key)
