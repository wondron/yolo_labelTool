"""Letting a YOLO26 model label the frames nobody has labelled yet.

What it finds becomes a suggestion (FrameStatus.SUGGESTED): a person confirms, corrects or
discards it, and only then is the frame annotated. Frames a person has decided are never touched.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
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

# The model that labels single frames stays loaded this long after its last use: going on to the
# next frame must not wait seconds for it again, but a page left alone should not keep GPU memory
_KEEP_LOADED_SECONDS = 180.0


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


@dataclass(frozen=True, slots=True)
class FrameDetection:
    """What a model found in one frame; nothing written yet."""

    model_path: Path
    device: str
    boxes: list[Box]


def _same_name(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


def frame_classes(model_names: Mapping[int, str], chosen: Mapping[str, int], classes: Sequence[str]) -> dict[int, int]:
    """The model's class number -> class id here, as the 自动标注 page offers it: what was chosen there,
    and for every class nothing was chosen for, the model's class of the same name."""
    names = list(dict.fromkeys(model_names.values()))
    by_name = {name: class_id for name, class_id in chosen.items() if name in names and class_id < len(classes)}
    served = set(by_name.values())
    for class_id, class_name in enumerate(classes):
        if class_id in served:
            continue
        same = next((name for name in names if name not in by_name and _same_name(name, class_name)), None)
        if same is not None:
            by_name[same] = class_id
    return {number: by_name[name] for number, name in model_names.items() if name in by_name}


class LoadedModel:
    """The model that labels single frames on request: loaded on first use, again when the file changes,
    and let go after a while unused."""

    def __init__(self, settings: AutoLabelSettings, *, keep_seconds: float = _KEEP_LOADED_SECONDS) -> None:
        self._settings = settings
        self._keep_seconds = keep_seconds
        self._lock = threading.Lock()  # one frame at a time: a detector is not for several threads
        self._detector: OnnxDetector | None = None
        self._file: tuple[Path, int, int] | None = None  # path, modification time, size
        self._uses = 0
        self._timer: threading.Timer | None = None

    @contextmanager
    def use(self, path: Path) -> Iterator[OnnxDetector]:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            try:
                yield self._load(path)
            finally:
                self._uses += 1
                self._timer = threading.Timer(self._keep_seconds, self._release, args=(self._uses,))
                self._timer.daemon = True
                self._timer.start()

    def close(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = None
            self._detector = self._file = None

    def _load(self, path: Path) -> OnnxDetector:
        try:
            stat = path.stat()
        except OSError as exc:  # gone since find_model() saw it
            raise errors.model_not_found(f"没有这个模型文件：{path}") from exc
        file = (path, stat.st_mtime_ns, stat.st_size)
        if self._detector is None or self._file != file:
            # Exported anew over the same path, or another one: the old one's GPU memory goes first
            self._detector = self._file = None
            self._detector = OnnxDetector(path, use_gpu=self._settings.use_gpu, device_id=self._settings.device_id)
            self._file = file
        return self._detector

    def _release(self, uses: int) -> None:
        with self._lock:
            if self._uses == uses and self._detector is not None:  # not used since this timer was set
                logger.info("letting go of %s, unused for %gs", self._file[0] if self._file else "?", self._keep_seconds)
                self._detector = self._file = None
                self._timer = None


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
        self._frame_model = LoadedModel(settings)

    def close(self) -> None:
        """Let go of the model kept for single frames."""
        self._frame_model.close()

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

    # -- one frame, on request ------------------------------------------------------------

    def detect_frame(
        self, workspace: Workspace, key: str, index: int, *, model: str, confidence: float, class_map: Mapping[str, int]
    ) -> FrameDetection:
        """What the model finds in one frame. Writes nothing: the page puts it in place of the frame's
        annotation, so that undo brings the old one back and a save still checks the version."""
        path = find_model(model)
        with workspace.lock:  # the video may be getting deleted
            self._videos.image_path(workspace, key, index)  # FRAME_NOT_FOUND
            image = self._videos.read_image(workspace, key, index)
            class_names = self._classes.list(workspace)
        if image is None:
            raise errors.frame_not_found("这一帧的图片读不出来，可能已被删除或损坏")
        with self._frame_model.use(path) as detector:
            classes = frame_classes(detector.names, class_map, class_names)
            if not classes:
                raise errors.auto_label_empty(
                    "模型的类别和这里的类别对不上（没有同名的）：请在「自动标注」页选好类别对应，用它标过一次后这里就按它标"
                )
            found = detector.detect(image, confidence, classes)
            device = detector.device
        return FrameDetection(path, device, [Box(**asdict(detection)) for detection in found])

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
