"""标注质检：用训练好的模型把已标注的帧再推理一遍，和标注对比，找出差得多的帧。

人标的也会错：漏了一个、多画了一个、类别点错了、框画歪了。模型是从这些标注里学出来的，大多数标注对的话，
它和某一帧的标注对不上的地方就值得人再看一眼。模型找到的框和标注的框按重叠程度（IoU）配对：

    missing   模型找到了、标注里没有：可能漏标
    extra     标注里有、模型没找到：可能多标，也可能模型还认不出
    class     位置对得上、类别不同：可能标错了类别
    shifted   同一类、有重叠但对不齐（IoU 低于阈值）：框的位置或大小差得多

这里什么都不写：标注文件不动，结果只在内存里（app.workers.label_check），由人到标注工作台去改。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from app.clients.detector import OnnxDetector
from app.core import errors
from app.core.config.settings import AutoLabelSettings
from app.core.enums import FrameStatus, LabelCheckStatus, LabelDifference
from app.repositories.auto_label import AutoLabelRepository
from app.repositories.classes import ClassesRepository
from app.repositories.labels import Box, LabelsRepository
from app.repositories.videos import VideosRepository, frame_name
from app.repositories.workspace import Workspace
from app.services.auto_label import find_model, frame_classes

logger = logging.getLogger("label_check")

# 两个框重叠到这个程度（IoU）才算同一个目标对上了；页面可以改
DEFAULT_IOU = 0.5
IOU_MIN = 0.1
IOU_MAX = 0.9
# 同一类的两个框重叠不到阈值但至少这么多：还是同一个目标，只是没对齐（shifted）；再少就当成两个目标
# （一个漏标、一个多标）
_TOUCHING = 0.2


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class Difference:
    """一帧里标注和模型对不上的一处。"""

    kind: LabelDifference
    label: Box | None  # 标注的框；missing 没有
    found: Box | None  # 模型的框，带置信度；extra 没有
    iou: float | None  # 两个框的重叠；只有一个框时为 None

    @property
    def weight(self) -> float:
        """这一处差多少，0 … 1：模型越有把握、两个框差得越远，越值得看。"""
        if self.kind is LabelDifference.EXTRA:
            return 1.0
        if self.kind is LabelDifference.SHIFTED:
            return 1.0 - (self.iou or 0.0)
        return (self.found.confidence or 0.0) if self.found is not None else 0.0

    def involves(self, class_id: int) -> bool:
        """标注的框或模型的框是这一类。"""
        return any(box is not None and box.class_id == class_id for box in (self.label, self.found))


def overlap(a: Box, b: Box) -> float:
    """两个框的 IoU：交集占并集的比例。"""
    width = min(a.x2, b.x2) - max(a.x1, b.x1)
    height = min(a.y2, b.y2) - max(a.y1, b.y1)
    if width <= 0 or height <= 0:
        return 0.0
    shared = width * height
    return shared / ((a.x2 - a.x1) * (a.y2 - a.y1) + (b.x2 - b.x1) * (b.y2 - b.y1) - shared)


def compare(labels: Sequence[Box], found: Sequence[Box], *, iou: float) -> list[Difference]:
    """一帧的标注和模型找到的框对不上的地方；全对上时为空。

    每个框最多配一次，重叠多的先配：先配同一类、重叠达到 iou 的（一致，不算差异），再配重叠达到 iou 而类别
    不同的（class），再配同一类、重叠不到 iou 但至少 _TOUCHING 的（shifted）；剩下的模型的框是 missing，
    剩下的标注的框是 extra。"""
    pairs = sorted(((overlap(label, box), row, column) for row, label in enumerate(labels)
                    for column, box in enumerate(found)), key=lambda pair: (-pair[0], pair[1], pair[2]))
    free_labels, free_found = set(range(len(labels))), set(range(len(found)))
    differences: list[Difference] = []

    def take(accept: Callable[[float, Box, Box], bool], kind: LabelDifference | None) -> None:
        for value, row, column in pairs:
            if row in free_labels and column in free_found and accept(value, labels[row], found[column]):
                free_labels.discard(row)
                free_found.discard(column)
                if kind is not None:
                    differences.append(Difference(kind, labels[row], found[column], round(value, 4)))

    take(lambda value, label, box: value >= iou and label.class_id == box.class_id, None)
    take(lambda value, label, box: value >= iou, LabelDifference.CLASS)
    take(lambda value, label, box: value >= _TOUCHING and label.class_id == box.class_id, LabelDifference.SHIFTED)
    differences += [Difference(LabelDifference.MISSING, None, found[column], None) for column in sorted(free_found)]
    differences += [Difference(LabelDifference.EXTRA, labels[row], None, None) for row in sorted(free_labels)]
    return differences


@dataclass(frozen=True, slots=True)
class FrameResult:
    """一帧和模型对不上的地方。"""

    key: str
    index: int
    version: str  # 比的时候标注的版本：之后变了，就是有人改过这一帧了
    score: float  # 各处差异的 weight 之和：越大越值得先看
    differences: tuple[Difference, ...]


@dataclass(slots=True)
class ClassTally:
    """一个类别：比过多少个它的标注框，以及各种差异各多少处。"""

    labels: int = 0
    missing: int = 0  # 模型找到了这一类、标注里没有
    extra: int = 0  # 标注了这一类、模型没找到
    wrong: int = 0  # 标注是这一类、模型说是别的类
    shifted: int = 0  # 标注和模型都是这一类，但没对齐


@dataclass(slots=True, eq=False)
class LabelCheckJob:
    """对所选视频里已标注的帧做的一次检查；只存在于内存中（app.workers.label_check）。"""

    workspace: Workspace
    model_path: Path
    confidence: float
    iou: float
    frames: list[tuple[str, int]]  # 视频 key，帧号
    status: LabelCheckStatus = LabelCheckStatus.LOADING
    device: str | None = None  # GPU 或 CPU，模型加载之后
    done: int = 0  # 看过的帧数
    unreadable: int = 0  # 其中图片或标注文件读不出来、没有比的
    boxes: int = 0  # 比过的标注框
    skipped_class_ids: tuple[int, ...] = ()  # 这里有、模型里没有对应的类别：它们的框没有比
    skipped_boxes: int = 0
    # 有差异的帧，按比到的先后。比对的线程往里加，读的一方先复制一份（list()）再用
    results: list[FrameResult] = field(default_factory=list)
    classes: dict[int, ClassTally] = field(default_factory=dict)
    error: str | None = None
    cancelled: bool = False
    started_at: str = field(default_factory=_now)
    finished_at: str | None = None

    @property
    def active(self) -> bool:
        return self.status in (LabelCheckStatus.LOADING, LabelCheckStatus.RUNNING)

    @property
    def video_keys(self) -> list[str]:
        return list(dict.fromkeys(key for key, _ in self.frames))

    def counts(self) -> dict[LabelDifference, int]:
        """各种差异各多少处。"""
        counts = dict.fromkeys(LabelDifference, 0)
        for result in list(self.results):
            for difference in result.differences:
                counts[difference.kind] += 1
        return counts


@dataclass(frozen=True, slots=True)
class LabelCheckChoices:
    """页面先填上的设置。"""

    model_path: str
    confidence: float
    iou: float


def tally(classes: dict[int, ClassTally], labels: Iterable[Box], differences: Iterable[Difference]) -> None:
    """把一帧比过的标注框和它的差异记到各个类别上。"""
    def of(class_id: int) -> ClassTally:
        return classes.setdefault(class_id, ClassTally())

    for label in labels:
        of(label.class_id).labels += 1
    for difference in differences:
        if difference.kind is LabelDifference.MISSING:
            of(difference.found.class_id).missing += 1
        elif difference.kind is LabelDifference.EXTRA:
            of(difference.label.class_id).extra += 1
        elif difference.kind is LabelDifference.CLASS:
            of(difference.label.class_id).wrong += 1
        else:
            of(difference.label.class_id).shifted += 1


class LabelCheckUseCase:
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

    def choices(self, workspace: Workspace) -> LabelCheckChoices:
        """自动标注在这个保存位置上次用的模型（没有就是配置的默认模型），默认的置信度和重叠阈值。"""
        remembered = self._remembered.load(workspace)
        model_path = remembered.model_path if remembered is not None else str(self._settings.model_path)
        return LabelCheckChoices(model_path, self._settings.confidence, DEFAULT_IOU)

    # -- 一次检查 --------------------------------------------------------------------------

    def prepare(self, workspace: Workspace, *, model: str, confidence: float, iou: float,
                keys: Iterable[str]) -> LabelCheckJob:
        """检查请求。加载模型需要几秒：由 run() 来做。"""
        path = find_model(model)
        frames = [(key, index) for key in dict.fromkeys(keys) for index in self._done_frames(workspace, key)]
        if not frames:
            raise errors.label_check_empty("所选视频里没有已标注的帧：先标注一些再来检查")
        return LabelCheckJob(workspace, path, confidence, iou, frames)

    def _done_frames(self, workspace: Workspace, key: str) -> list[int]:
        """人标注过的帧（没有框的负样本也算）；跳过的、待确认的、没标的不比。"""
        self._videos.get(workspace, key)  # 来自请求的 key：必须是已知的视频
        labels = self._labels.overview(workspace, key)
        return [index for index in self._videos.frame_indexes(workspace, key)
                if (label := labels.get(frame_name(key, index))) is not None and label.status is FrameStatus.DONE]

    def run(self, job: LabelCheckJob, should_stop: Callable[[], bool]) -> None:
        """should_stop() 这样说时提前返回；到那时已比过的保留。"""
        # 局部变量：模型及其占用的 GPU 显存在这里返回时被释放
        detector = OnnxDetector(job.model_path, use_gpu=self._settings.use_gpu, device_id=self._settings.device_id)
        with job.workspace.lock:
            names = self._classes.list(job.workspace)
        remembered = self._remembered.load(job.workspace)
        # 模型的类别编号 -> 这里的类别 id：自动标注选过的对应，其余的按同名
        classes = frame_classes(detector.names, remembered.class_map if remembered is not None else {}, names)
        if not classes:
            raise errors.label_check_empty(
                "模型的类别和这里的类别对不上（没有同名的）：请换成用这里的标注训练出来的模型，"
                "或先在「自动标注」页选好类别对应"
            )
        known = frozenset(classes.values())
        job.skipped_class_ids = tuple(class_id for class_id in range(len(names)) if class_id not in known)
        job.device, job.status = detector.device, LabelCheckStatus.RUNNING
        for key, index in job.frames:
            if should_stop():
                return
            self._check(job, detector, classes, known, key, index)
            job.done += 1

    def _check(self, job: LabelCheckJob, detector: OnnxDetector, classes: Mapping[int, int],
               known: frozenset[int], key: str, index: int) -> None:
        """比一帧。模型工作时锁是空闲的。"""
        workspace, name = job.workspace, frame_name(key, index)
        annotation = None
        with workspace.lock:  # 视频可能正在被删除，而 Windows 无法删除打开着的文件
            image = self._videos.read_image(workspace, key, index)
            if image is not None:
                try:
                    annotation = self._labels.read(workspace, key, name)
                except errors.AppError as exc:  # 标注文件被手工改坏了：这一帧不比，其余的照常
                    logger.warning("%s: %s", name, exc.detail)
        if image is None or annotation is None:
            job.unreadable += 1
            return
        if annotation.status is not FrameStatus.DONE:  # 开始之后被改成了跳过或未标注：不是要比的了
            return
        # 模型不认识的类别的框不比：它不可能找到它们
        labels = [box for box in annotation.boxes if box.class_id in known]
        found = [Box(**asdict(item)) for item in detector.detect(image, job.confidence, classes)]
        differences = compare(labels, found, iou=job.iou)
        job.boxes += len(labels)
        job.skipped_boxes += len(annotation.boxes) - len(labels)
        tally(job.classes, labels, differences)
        if differences:
            score = round(sum(difference.weight for difference in differences), 4)
            job.results.append(FrameResult(key, index, annotation.version, score, tuple(differences)))

    # -- 结果 ------------------------------------------------------------------------------

    def frames(self, job: LabelCheckJob, *, kind: LabelDifference | None = None, class_id: int | None = None,
               video_key: str | None = None, offset: int = 0,
               limit: int = 50) -> tuple[int, list[tuple[FrameResult, bool]]]:
        """有差异的帧，差得多的在前：(符合筛选的帧数, 这一页的每一帧，以及它的标注在比过之后是否改过)。

        kind、class_id：只要有这种差异、差异涉及这个类别（标注的框或模型的框是它）的帧；两个都给时要同一处
        差异都符合。video_key：只要这个视频的。"""
        def wanted(result: FrameResult) -> bool:
            if video_key is not None and result.key != video_key:
                return False
            return any((kind is None or difference.kind is kind)
                       and (class_id is None or difference.involves(class_id))
                       for difference in result.differences)

        picked = sorted((result for result in list(job.results) if wanted(result)),
                        key=lambda result: (-result.score, result.key, result.index))
        page = picked[offset:offset + limit]
        return len(picked), [(result, self._changed(job.workspace, result)) for result in page]

    def _changed(self, workspace: Workspace, result: FrameResult) -> bool:
        """这一帧的标注在比过之后变了（改过、跳过了，或整帧删了）。"""
        try:
            annotation = self._labels.read(workspace, result.key, frame_name(result.key, result.index))
        except errors.AppError:
            return True
        return annotation.version != result.version
