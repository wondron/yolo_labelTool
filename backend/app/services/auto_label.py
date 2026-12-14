"""让 YOLO26 模型标注还没有人标注的帧。

它找到的内容成为建议（FrameStatus.SUGGESTED）：由人确认、修正或
丢弃，只有这时帧才算已标注。人已经决定过的帧永远不会被改动。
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
from app.services.train_export import is_allowed_product_path, resolve_user_path

logger = logging.getLogger("auto_label")

# 标注单帧的模型在最后一次使用后保持加载这么久：继续处理
# 下一帧时不必再等它几秒，但无人使用的页面也不应一直占用 GPU 显存
_KEEP_LOADED_SECONDS = 180.0


@dataclass(slots=True, eq=False)
class AutoLabelJob:
    """对所选视频的帧进行的一次运行；只存在于内存中（app.workers.auto_label）。"""

    workspace: Workspace
    model_path: Path
    confidence: float
    class_map: dict[str, int]  # 模型的类别名 -> 类别 id
    frames: list[tuple[str, int]]  # 视频 key，帧号
    status: AutoLabelStatus = AutoLabelStatus.LOADING
    device: str | None = None  # GPU 或 CPU，模型加载之后
    done: int = 0  # 查看过的帧数
    labelled: int = 0  # 得到框的帧数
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
    """模型在一帧中找到的内容；尚未写入任何东西。"""

    model_path: Path
    device: str
    boxes: list[Box]


def _same_name(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


def frame_classes(model_names: Mapping[int, str], chosen: Mapping[str, int], classes: Sequence[str]) -> dict[int, int]:
    """模型的类别编号 -> 这里的类别 id，按 自动标注 页面提供的方式：那里选择的内容，
    以及对于没有为其选择任何内容的每个类别，模型中同名的类别。"""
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
    """按请求标注单帧的模型：首次使用时加载，文件变化时重新加载，
    一段时间未使用后释放。"""

    def __init__(self, settings: AutoLabelSettings, *, keep_seconds: float = _KEEP_LOADED_SECONDS) -> None:
        self._settings = settings
        self._keep_seconds = keep_seconds
        self._lock = threading.Lock()  # 一次一帧：检测器不能给多个线程用
        self._detector: OnnxDetector | None = None
        self._file: tuple[Path, int, int] | None = None  # 路径、修改时间、大小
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
        except OSError as exc:  # 自 find_model() 看到它之后已经不在了
            raise errors.model_not_found(f"没有这个模型文件：{path}") from exc
        file = (path, stat.st_mtime_ns, stat.st_size)
        if self._detector is None or self._file != file:
            # 重新导出覆盖了同一路径，或换成了另一个：先释放旧模型的 GPU 显存
            self._detector = self._file = None
            self._detector = OnnxDetector(path, use_gpu=self._settings.use_gpu, device_id=self._settings.device_id)
            self._file = file
        return self._detector

    def _release(self, uses: int) -> None:
        with self._lock:
            if self._uses == uses and self._detector is not None:  # 自这个计时器设置以来未使用
                logger.info("letting go of %s, unused for %gs", self._file[0] if self._file else "?", self._keep_seconds)
                self._detector = self._file = None
                self._timer = None


def find_model(text: str) -> Path:
    """用户指定的 ONNX 文件。"""
    path = Path(text.strip().strip('"'))  # 资源管理器的 复制文件地址 会在路径两侧加上引号
    if not path.is_absolute():
        path = _product_model(path)
    if path.suffix.lower() == ".pt":
        raise errors.model_invalid(f"这是 PyTorch 模型，请先转成 ONNX：yolo export model=\"{path}\" format=onnx")
    try:
        found = path.is_file()
    except (OSError, ValueError):  # 任何文件系统都无法容纳的路径
        found = False
    if not found:
        raise errors.model_not_found(f"没有这个模型文件：{path}")
    if path.suffix.lower() != ".onnx":
        raise errors.model_invalid("模型要是 ONNX 格式，扩展名 .onnx")
    return path


def _product_model(path: Path) -> Path:
    """相对路径只认「生成数据集」页给出的写法：相对仓库，在 runs/train 或 backend/config/model 之下。

    那一页不往外给带盘符的路径：页面上「刚导出的」「默认」填进输入框的就是这种写法，照着找。
    别的相对路径说不清相对哪里，仍然要用户填完整路径。
    """
    try:
        found = resolve_user_path(path)
    except (OSError, ValueError):  # 任何文件系统都无法容纳的路径
        found = None
    if found is None or not is_allowed_product_path(found):
        raise errors.model_not_found("请填写模型文件的完整路径，例如 D:\\models\\yolo26.onnx")
    return found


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
        """释放为单帧保留的模型。"""
        self._frame_model.close()

    def choices(self, workspace: Workspace) -> AutoLabelChoices:
        """这个保存位置中上次选择的内容，否则是配置的默认值。"""
        return self._remembered.load(workspace) or AutoLabelChoices(
            str(self._settings.model_path), self._settings.confidence, {}
        )

    def forget_class(self, workspace: Workspace, class_id: int) -> None:
        """类别被删除了：下一个添加的类别会得到它的编号，不能再得到为它选择的内容。"""
        choices = self._remembered.load(workspace)
        if choices is not None and class_id in choices.class_map.values():
            others = {name: number for name, number in choices.class_map.items() if number != class_id}
            self._remembered.save(workspace, replace(choices, class_map=others))

    def set_model_path(self, workspace: Workspace, model_path: str) -> None:
        """记住这个保存位置中用于自动标注的 ONNX 路径。"""
        choices = self.choices(workspace)
        self._remembered.save(workspace, replace(choices, model_path=model_path))

    def model_classes(self, text: str) -> tuple[Path, list[str]]:
        path = find_model(text)
        return path, read_class_names(path)

    # -- 一次运行 --------------------------------------------------------------------------

    def prepare(
        self, workspace: Workspace, *, model: str, confidence: float, keys: Iterable[str], class_map: Mapping[str, int]
    ) -> AutoLabelJob:
        """检查请求并记住它以备下次使用。加载模型需要几秒：由 run() 来做。"""
        path = find_model(model)
        if max(class_map.values()) >= len(self._classes.list(workspace)):
            raise errors.validation_error("对应关系里有不存在的类别，请刷新页面后重试")
        frames = [(key, index) for key in dict.fromkeys(keys) for index in self._open_frames(workspace, key)]
        if not frames:
            raise errors.auto_label_empty("所选视频里没有需要标注的帧：每一帧都已标注或跳过")
        self._remembered.save(workspace, AutoLabelChoices(str(path), confidence, dict(class_map)))
        return AutoLabelJob(workspace, path, confidence, dict(class_map), frames)

    def _open_frames(self, workspace: Workspace, key: str) -> list[int]:
        """没有人决定过的帧；早先的建议会重新生成。"""
        self._videos.get(workspace, key)  # 来自请求的 key：必须是已知的视频
        labels = self._labels.overview(workspace, key)
        decided = {name for name, label in labels.items() if label.status is not FrameStatus.SUGGESTED}
        return [index for index in self._videos.frame_indexes(workspace, key) if frame_name(key, index) not in decided]

    def run(self, job: AutoLabelJob, should_stop: Callable[[], bool]) -> None:
        """should_stop() 这样说时提前返回；到那时已标注的内容保留。"""
        # 局部变量：模型及其占用的 GPU 显存在这里返回时被释放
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
        """返回建议的框数。模型工作时锁是空闲的。"""
        workspace, name = job.workspace, frame_name(key, index)
        with workspace.lock:  # 视频可能正在被删除，而 Windows 无法删除打开着的文件
            image = self._videos.read_image(workspace, key, index)
        if image is None:  # 自运行开始后被删除，或已损坏：保持原样，留给人查看
            logger.warning("%s: no readable image", name)
            return 0
        boxes = [Box(**asdict(found)) for found in detector.detect(image, job.confidence, classes)]
        with workspace.lock:
            if not self._videos.has_frame(workspace, key, index):
                return 0
            if max(classes.values()) >= len(self._classes.list(workspace)):
                raise errors.class_not_found("有类别在标注过程中被删除，已停止；请重新选择对应关系再开始")
            return len(boxes) if self._labels.suggest(workspace, key, name, boxes) else 0

    # -- 按请求处理一帧 ------------------------------------------------------------

    def detect_frame(
        self, workspace: Workspace, key: str, index: int, *, model: str, confidence: float, class_map: Mapping[str, int]
    ) -> FrameDetection:
        """模型在一帧中找到的内容。不写入任何东西：页面把它放到该帧
        标注的位置，这样撤销可以恢复旧标注，保存时仍会检查版本。"""
        path = find_model(model)
        with workspace.lock:  # 视频可能正在被删除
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

    # -- 一个视频的所有建议 -------------------------------------------------------

    def confirm(self, workspace: Workspace, key: str) -> int:
        """原样接受它们；返回这样处理的帧数。"""
        self._videos.get(workspace, key)
        labels = self._labels.overview(workspace, key)
        class_count = len(self._classes.list(workspace))
        confirmed = 0
        for index in self._videos.frame_indexes(workspace, key):
            name = frame_name(key, index)
            if name not in labels or labels[name].status is not FrameStatus.SUGGESTED:
                continue
            with workspace.lock:  # 逐帧处理，这样其他窗口可以在间隙中保存
                annotation = self._labels.read(workspace, key, name)
                if annotation.status is not FrameStatus.SUGGESTED:  # 刚刚在另一个窗口中被决定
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
        """丢弃它们；返回有多少帧曾有建议。"""
        self._videos.get(workspace, key)
        return self._labels.clear_suggestions(workspace, key)
