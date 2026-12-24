"""标注质检：用训练好的模型把已标注的帧再推理一遍，和标注对比，找出差得多的帧。

人标的也会错：漏了一个、多画了一个、类别点错了、框画歪了。模型是从这些标注里学出来的，大多数标注对的话，
它和某一帧的标注对不上的地方就值得人再看一眼。模型找到的框和标注的框按重叠程度（IoU）配对：

    missing   模型找到了、标注里没有：可能漏标
    extra     标注里有、模型没找到：可能多标，也可能模型还认不出
    class     位置对得上、类别不同：可能标错了类别
    shifted   同一类、有重叠但对不齐（IoU 低于阈值）：框的位置或大小差得多

检查本身什么都不写：标注文件不动，结果只在内存里（app.workers.label_check）。比出来的每一处差异，人看过以后
可以在结果页上直接处理（LabelCheckUseCase.act），不用每一帧都到标注工作台去：

    apply   按模型的改标注：漏标的把模型的框加上，多标的把标注的框删掉，类别不同的改成模型说的类别，
            没对齐的换成模型的框
    keep    标注没错，不改
    undo    撤销上面两种

模型在每一帧找到的框留在结果里：标注改过以后（在结果页上改的，或在标注工作台改的），这一帧还差什么可以马上
重新比出来，不用再跑模型。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from app.clients.detector import OnnxDetector
from app.core import errors
from app.core.config.settings import AutoLabelSettings
from app.core.enums import FrameStatus, LabelCheckStatus, LabelDifference, LabelFixAction, LabelFixState
from app.repositories.auto_label import AutoLabelRepository
from app.repositories.classes import ClassesRepository
from app.repositories.labels import Annotation, Box, LabelsRepository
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
# 两个框每个坐标都差不到这么多就是同一个框（4K 画面上不到半个像素）：标注文件存的是中心和宽高、六位小数，
# 读回来的角点和写进去的差在末位
_SAME_BOX = 1e-4
# 写进标注文件的框至少这么宽、这么高：再小，六位小数写出来就是 0，那一行读不回来
_MIN_SIDE = 1e-5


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


def same_box(a: Box, b: Box) -> bool:
    """同一类、同一个位置（置信度不看）。"""
    return a.class_id == b.class_id and all(
        abs(ours - theirs) < _SAME_BOX for ours, theirs in zip((a.x1, a.y1, a.x2, a.y2), (b.x1, b.y1, b.x2, b.y2)))


def same_difference(a: Difference, b: Difference) -> bool:
    """同一处：同一种，标注的框、模型的框都是同一个。"""
    def same(ours: Box | None, theirs: Box | None) -> bool:
        return ours is theirs if ours is None or theirs is None else same_box(ours, theirs)

    return a.kind is b.kind and same(a.label, b.label) and same(a.found, b.found)


def _as_label(box: Box, class_id: int | None = None) -> Box:
    """box 写进标注文件的样子：没有置信度，坐标在图内；class_id 给了就换成这个类别。"""
    def inside(value: float) -> float:
        return min(max(value, 0.0), 1.0)

    return Box(box.class_id if class_id is None else class_id, inside(box.x1), inside(box.y1), inside(box.x2),
               inside(box.y2))


def _place(boxes: Sequence[Box], wanted: Box) -> int | None:
    return next((position for position, box in enumerate(boxes) if same_box(box, wanted)), None)


def apply_difference(boxes: Sequence[Box], difference: Difference) -> list[Box] | None:
    """按模型的改这一处之后的标注框：漏标的加上模型的框，多标的删掉标注的框，类别不同的改成模型说的类别
    （位置不动），没对齐的换成模型的框（类别不动）。标注里已经找不到这一处说的那个框（之后在别处改过）时为
    None。"""
    kind, label, found = difference.kind, difference.label, difference.found
    if kind is LabelDifference.MISSING:
        added = _as_label(found)
        return list(boxes) if _place(boxes, added) is not None else [*boxes, added]
    at = _place(boxes, label)
    if at is None:
        return None
    if kind is LabelDifference.EXTRA:
        return [*boxes[:at], *boxes[at + 1:]]
    changed = _as_label(label, found.class_id) if kind is LabelDifference.CLASS else _as_label(found, label.class_id)
    return [*boxes[:at], changed, *boxes[at + 1:]]


def revert_difference(boxes: Sequence[Box], difference: Difference, at: int | None = None) -> list[Box] | None:
    """把按模型改过的这一处改回去之后的标注框；找不到当时改成的那个框（之后又在别处改过）时为 None。
    at：删掉的那个标注框原来排在第几个，放回那里（不知道就放在最后）：改了又撤销，标注文件一个字不差。"""
    kind, label, found = difference.kind, difference.label, difference.found
    if kind is LabelDifference.MISSING:
        at = _place(boxes, _as_label(found))
        return None if at is None else [*boxes[:at], *boxes[at + 1:]]
    if kind is LabelDifference.EXTRA:
        if _place(boxes, label) is not None:
            return list(boxes)
        at = len(boxes) if at is None else min(at, len(boxes))
        return [*boxes[:at], label, *boxes[at:]]
    made = _as_label(label, found.class_id) if kind is LabelDifference.CLASS else _as_label(found, label.class_id)
    at = _place(boxes, made)
    return None if at is None else [*boxes[:at], label, *boxes[at + 1:]]


@dataclass(slots=True, eq=False)
class Entry:
    """一帧里的一处差异，和人对它做了什么。"""

    id: int  # 在这一帧里不变：页面用它指这一处
    difference: Difference
    state: LabelFixState = LabelFixState.OPEN
    removed_at: int | None = None  # 按模型删掉的那个标注框（多标）原来排在第几个：撤销时放回原处


@dataclass(slots=True, eq=False)
class FrameResult:
    """一帧和模型对不上的地方。检查的线程把它加进 LabelCheckJob.results；之后只在 workspace.lock 下改
    （entries 整个换成新的列表，读的一方拿到的要么是旧的、要么是新的）。"""

    key: str
    index: int
    checked_version: str  # 检查时标注的版本
    version: str  # 最近一次比的时候标注的版本：和现在的不一样，就是在别处改过了，要重新比
    score: float  # 检查时各处差异的 weight 之和：越大越值得先看。之后不变：处理到一半，列表的顺序不会跳
    found: tuple[Box, ...]  # 模型在这一帧找到的所有框（类别已经是这里的 id）：标注改了以后拿它重新比
    original: tuple[Difference, ...]  # 检查时比出来的差异：汇总和按种类、类别的筛选看它
    entries: list[Entry]  # 现在的：还差着的，和处理过的
    next_id: int
    gone: bool = False  # 不再是已标注的帧（删掉了、跳过了，或标注读不出来）：这里没有什么可处理的

    @property
    def open(self) -> bool:
        """还有没处理的差异。"""
        return not self.gone and any(entry.state is LabelFixState.OPEN for entry in self.entries)

    @property
    def changed(self) -> bool:
        """检查之后这一帧的标注变过（在结果页上按模型改的，或在别处改的）。"""
        return self.gone or self.version != self.checked_version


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
    known: frozenset[int] = frozenset()  # 模型里有对应的类别：只比它们的框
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
        """检查时比出来的各种差异各多少处。"""
        counts = dict.fromkeys(LabelDifference, 0)
        for result in list(self.results):
            for difference in result.original:
                counts[difference.kind] += 1
        return counts

    def open_frames(self) -> int:
        """还有没处理的差异的帧数。"""
        return sum(1 for result in list(self.results) if result.open)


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
        known = job.known = frozenset(classes.values())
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
                    logger.warning("%s：%s", name, exc.detail)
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
            entries = [Entry(number, difference) for number, difference in enumerate(differences)]
            job.results.append(FrameResult(key, index, annotation.version, annotation.version, score, tuple(found),
                                           tuple(differences), entries, len(entries)))

    # -- 结果 ------------------------------------------------------------------------------

    def frames(self, job: LabelCheckJob, *, kind: LabelDifference | None = None, class_id: int | None = None,
               video_key: str | None = None, open_only: bool = False, offset: int = 0,
               limit: int = 50) -> tuple[int, list[FrameResult]]:
        """检查时有差异的帧，差得多的在前：(符合筛选的帧数, 这一页的帧)。这一页的帧，标注在别处改过的先重新比。

        kind、class_id：只要检查时有这种差异、差异涉及这个类别（标注的框或模型的框是它）的帧；两个都给时要同
        一处差异都符合。video_key：只要这个视频的。open_only：只要还有没处理的差异的帧（给了 kind、class_id
        时，要没处理的那一处符合）；其余的筛选看检查时的差异，处理过的帧不会从列表里跳走。"""
        def fits(difference: Difference) -> bool:
            return (kind is None or difference.kind is kind) and (class_id is None or difference.involves(class_id))

        def wanted(result: FrameResult) -> bool:
            if video_key is not None and result.key != video_key:
                return False
            if open_only:
                return not result.gone and any(entry.state is LabelFixState.OPEN and fits(entry.difference)
                                               for entry in result.entries)
            return any(fits(difference) for difference in result.original)

        picked = sorted((result for result in list(job.results) if wanted(result)),
                        key=lambda result: (-result.score, result.key, result.index))
        page = picked[offset:offset + limit]
        with job.workspace.lock:
            for result in page:
                self._sync(job, result)
        return len(picked), page

    # -- 在结果页上处理差异 ------------------------------------------------------------------

    def act(self, job: LabelCheckJob, key: str, index: int, action: LabelFixAction,
            ids: Collection[int] | None = None) -> FrameResult:
        """对一帧的几处差异（ids；None：这一帧里能做这个动作的每一处）做 action，返回这一帧现在的样子。

        apply 和撤销 apply 会改这一帧的标注文件（整帧一次写完），之后拿模型当时找到的框重新比。这一帧不在最近
        一次检查的结果里：FRAME_NOT_FOUND；它已经不是已标注的帧、ids 里有现在做不了这个动作的（已经处理过，或
        标注在别处改了、那一处不在了）、要动的那个标注框找不到了：FRAME_CONFLICT，什么都不改。"""
        workspace, name = job.workspace, frame_name(key, index)
        with workspace.lock:  # 读标注、改标注、改结果都在这把锁下：页面保存标注、删帧也用它
            result = next((item for item in list(job.results) if item.key == key and item.index == index), None)
            if result is None:
                raise errors.frame_not_found("最近一次检查的结果里没有这一帧：可能已经重新检查过，请刷新页面")
            annotation = self._sync(job, result)
            if annotation is None:
                raise errors.frame_conflict("这一帧已经不是已标注的帧了（删掉了、跳过了，或标注文件读不出来），这里改不了")
            states = ((LabelFixState.APPLIED, LabelFixState.KEPT) if action is LabelFixAction.UNDO
                      else (LabelFixState.OPEN,))
            entries = [entry for entry in result.entries
                       if entry.state in states and (ids is None or entry.id in ids)]
            if ids is not None and len(entries) != len(set(ids)):
                raise errors.frame_conflict("这一帧的差异刚变过（标注在别处改了，或这一处已经处理过），请再看一下")
            # 要动标注文件的：按模型改，和把改过的改回去
            touching = [] if action is LabelFixAction.KEEP else [
                entry for entry in entries if entry.state is not LabelFixState.KEPT]
            applying = action is LabelFixAction.APPLY
            boxes = list(annotation.boxes)
            removed: dict[int, int | None] = {}  # 这一次删掉的标注框原来排在第几个，按差异的编号
            # 撤销倒着来：一次改的几处按改的相反顺序放回去，删掉的框才回得到原来的位置
            for entry in (touching if applying else reversed(touching)):
                if applying:
                    if entry.difference.kind is LabelDifference.EXTRA:
                        removed[entry.id] = _place(boxes, entry.difference.label)
                    changed = apply_difference(boxes, entry.difference)
                else:
                    changed = revert_difference(boxes, entry.difference, entry.removed_at)
                if changed is None:
                    raise errors.frame_conflict("这一帧的标注在别处改过，这一处说的那个框找不到了：到标注工作台看一下这一帧")
                boxes = changed
            if boxes != annotation.boxes:
                class_count = len(self._classes.list(workspace))
                if any(box.class_id >= class_count for box in boxes):
                    raise errors.validation_error("有标注框用到的类别现在已经没有了：请刷新类别，重新检查一遍")
                if any(box.x2 - box.x1 < _MIN_SIDE or box.y2 - box.y1 < _MIN_SIDE for box in boxes):
                    raise errors.validation_error("模型的这个框太小，写不进标注文件：到标注工作台去改这一帧")
                annotation = self._labels.write(workspace, key, name, version=annotation.version,
                                                status=FrameStatus.DONE, boxes=boxes)
            for entry in entries:
                if action is LabelFixAction.APPLY:
                    entry.state, entry.removed_at = LabelFixState.APPLIED, removed.get(entry.id)
                elif action is LabelFixAction.KEEP:
                    entry.state = LabelFixState.KEPT
                else:  # 撤销：说过不改的、改回去了的，都重新算没处理
                    entry.state = LabelFixState.OPEN
            if touching:
                self._compare_again(job, result, annotation)
                logger.info("%s：%s %d 处差异，还有 %d 处没处理", name, "按模型改了" if applying else "撤销了",
                            len(touching),
                            sum(1 for entry in result.entries if entry.state is LabelFixState.OPEN))
            return result

    def _sync(self, job: LabelCheckJob, result: FrameResult) -> Annotation | None:
        """需持有 workspace.lock。这一帧的标注在别处改过的话（版本变了），拿模型当时找到的框和现在的标注重新
        比。返回现在的标注；它不再是已标注的帧（删掉了、跳过了、还没标，或标注文件读不出来）时为 None，并记在
        result.gone 上。"""
        workspace, annotation = job.workspace, None
        if self._videos.has_frame(workspace, result.key, result.index):
            try:
                annotation = self._labels.read(workspace, result.key, frame_name(result.key, result.index))
            except errors.AppError:  # 标注文件被手工改坏了
                annotation = None
        if annotation is None or annotation.status is not FrameStatus.DONE:
            result.gone = True
            return None
        if result.gone or annotation.version != result.version:
            self._compare_again(job, result, annotation)
        return annotation

    @staticmethod
    def _compare_again(job: LabelCheckJob, result: FrameResult, annotation: Annotation) -> None:
        """需持有 workspace.lock。拿模型当时在这一帧找到的框和现在的标注重新比，把 result.entries 换成现在的：
        还差着的那几处留着原来的编号和「不改」的记号；不差了的（改好了）不再列，按模型改过的留着（可以撤销），
        它要是又差回来了（在别处改了回去）就重新算没处理；新冒出来的排在后面。"""
        labels = [box for box in annotation.boxes if box.class_id in job.known]
        fresh = compare(labels, result.found, iou=job.iou)
        entries: list[Entry] = []
        for entry in result.entries:
            match = next((difference for difference in fresh if same_difference(difference, entry.difference)), None)
            if match is not None:
                fresh = [difference for difference in fresh if difference is not match]
                state = LabelFixState.OPEN if entry.state is LabelFixState.APPLIED else entry.state
                entries.append(Entry(entry.id, match, state))
            elif entry.state is LabelFixState.APPLIED:
                entries.append(entry)
        for difference in fresh:
            entries.append(Entry(result.next_id, difference))
            result.next_id += 1
        result.entries, result.version, result.gone = entries, annotation.version, False
