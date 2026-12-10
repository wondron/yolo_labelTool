"""标注文件：一帧的框，格式为 YOLO 训练所用的格式。

    labels/<key>/<key>_000123.txt    每个框一行：`class cx cy w h`，按图像归一化
    labels/<key>/<key>_000123.skip   该帧被跳过
    labels/<key>/<key>_000123.auto   模型找到但还没有人检查的框：`class cx cy w h confidence`

没有 .txt：尚未标注。空的 .txt：已检查，没有可找的东西（背景
图）。被跳过的帧的框仍留在它的 .txt 中，因此取消跳过会把它们带回来。

建议（.auto）只在既没有 .txt 也没有 .skip 时才算数，有人确认时它会成为 .txt。
它有自己的文件，这样任何读取 YOLO 标注的东西，包括训练，
都不会把它当作标注。
"""

from __future__ import annotations

import hashlib
import math
import os
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from app.core import errors
from app.core.enums import FrameStatus
from app.repositories.workspace import Workspace, atomic_write, remove_file


@dataclass(frozen=True, slots=True)
class Box:
    """左上角 (x1, y1) 和右下角 (x2, y2)，以图像尺寸的比例表示。"""

    class_id: int
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float | None = None  # 模型有多确定；只有建议才有


@dataclass(frozen=True, slots=True)
class Annotation:
    status: FrameStatus
    boxes: list[Box]
    # 每当 .txt 或 .skip 变化时都会变，无论是谁写的；保存时必须指明它所编辑的版本。
    # 建议不算：人正在标注时到来的建议不能阻止其保存
    version: str


@dataclass(frozen=True, slots=True)
class FrameLabel:
    """目录列表能告诉你的关于一帧的信息，无需读取它的标注文件。"""

    status: FrameStatus
    has_boxes: bool
    # 它的框用到的类别 id，升序、不重复；这要读标注文件，只有 overview(classes=True) 才有，否则为 None
    class_ids: tuple[int, ...] | None = None


def format_label(boxes: Iterable[Box], *, suggestion: bool = False) -> str:
    """标注文件的文本。6 位小数在 4K 帧上相当于 0.004 px。"""
    lines = []
    for box in boxes:
        values = [(box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2, box.x2 - box.x1, box.y2 - box.y1]
        if suggestion and box.confidence is not None:
            values.append(box.confidence)
        lines.append(" ".join([str(box.class_id), *(f"{value:.6f}" for value in values)]) + "\n")
    return "".join(lines)


def parse_label(text: str, source: str, *, suggestion: bool = False) -> list[Box]:
    """YOLO 不接受训练标注中的置信度，因此只有建议可以带有它。"""
    boxes = []
    for number, line in enumerate(text.splitlines(), start=1):
        parts = line.split()
        if not parts:
            continue
        box = _parse_line(parts, (5, 6) if suggestion else (5,))
        if box is None:
            raise errors.label_file_invalid(
                f"标注文件 {source} 第 {number} 行不是「类别 中心x 中心y 宽 高」格式，为避免覆盖，请先修正或删除这个文件"
            )
        boxes.append(box)
    return boxes


def _parse_line(parts: list[str], columns: tuple[int, ...]) -> Box | None:
    if len(parts) not in columns:
        return None
    try:
        class_number, cx, cy, width, height, *rest = (float(part) for part in parts)
    except ValueError:
        return None
    if not all(math.isfinite(value) for value in (class_number, cx, cy, width, height, *rest)):
        return None
    confidence = min(max(rest[0], 0.0), 1.0) if rest else None
    if class_number < 0 or not class_number.is_integer() or width <= 0 or height <= 0:
        return None
    # 其他工具会把半个像素的越界取整回来；再往外的就不是这张图里的框
    x1, y1, x2, y2 = cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2
    if min(x1, y1) < -0.01 or max(x2, y2) > 1.01:
        return None
    x1, y1, x2, y2 = max(x1, 0.0), max(y1, 0.0), min(x2, 1.0), min(y2, 1.0)
    if x1 >= x2 or y1 >= y2:
        return None
    return Box(int(class_number), x1, y1, x2, y2, confidence)


def class_ids_in(label: bytes) -> tuple[int, ...]:
    """标注文件里出现的类别 id，升序、不重复。只看每行的第一列，看不懂的行略过：这只用于按类别
    筛选，一个坏文件不能让整个帧列表读不出来；打开这一帧时 parse_label 仍会严格检查。"""
    found: set[int] = set()
    for line in label.decode("utf-8-sig", errors="replace").splitlines():
        parts = line.split(maxsplit=1)
        if not parts:
            continue
        try:
            number = float(parts[0])
        except ValueError:
            continue
        if number >= 0 and number.is_integer():
            found.add(int(number))
    return tuple(sorted(found))


def _version(label: bytes | None, skipped: bool) -> str:
    content = b"none" if label is None else b"file:" + label
    return hashlib.sha256(content + (b":skip" if skipped else b"")).hexdigest()[:16]


class LabelsRepository:
    def read(self, workspace: Workspace, key: str, name: str) -> Annotation:
        """name：帧的文件名，不含扩展名。"""
        label_path, skip_path, suggestion_path = self._paths(workspace, key, name)
        label, skipped = self._read_files(label_path, skip_path)
        if label is None and not skipped:
            boxes = self._read_suggestion(suggestion_path)
            if boxes:
                return Annotation(FrameStatus.SUGGESTED, boxes, _version(None, False))
        return self._annotation(label, skipped, label_path.name)

    def write(
        self, workspace: Workspace, key: str, name: str, *, version: str, status: FrameStatus, boxes: list[Box]
    ) -> Annotation:
        """替换标注，除非文件自读取 `version` 之后发生了变化。"""
        label_path, skip_path, suggestion_path = self._paths(workspace, key, name)
        with workspace.lock:
            label, skipped = self._read_files(label_path, skip_path)
            if _version(label, skipped) != version:
                raise errors.frame_conflict("这一帧的标注已被别的窗口或工具修改，请重新加载后再改")
            # 跳过标记最先写入、最后删除：如果中途停下，一个曾经或正在被跳过的帧
            # 绝不会进入数据集
            if status in (FrameStatus.PENDING, FrameStatus.SUGGESTED):
                if status is FrameStatus.SUGGESTED:  # 一次确认被撤销了
                    label_path.parent.mkdir(exist_ok=True)
                    atomic_write(suggestion_path, format_label(boxes, suggestion=True).encode("ascii"), durable=True)
                else:
                    suggestion_path.unlink(missing_ok=True)
                label_path.unlink(missing_ok=True)
                skip_path.unlink(missing_ok=True)
                return Annotation(status, boxes, _version(None, False))
            label_path.parent.mkdir(exist_ok=True)
            if status is FrameStatus.SKIPPED:
                skip_path.touch()
            if boxes or status is FrameStatus.DONE:
                label = format_label(boxes).encode("ascii")
                atomic_write(label_path, label, durable=True)
            else:
                label = None
                label_path.unlink(missing_ok=True)
            if status is FrameStatus.DONE:
                skip_path.unlink(missing_ok=True)
            suggestion_path.unlink(missing_ok=True)  # 已决定
            return self._annotation(label, status is FrameStatus.SKIPPED, label_path.name)

    def delete(self, workspace: Workspace, key: str, name: str) -> None:
        """这一帧的所有标注文件，包括它的建议。需持有 workspace.lock。跳过标记最后
        删除：如果中途停下，被跳过的帧绝不会变成已标注的帧。"""
        label_path, skip_path, suggestion_path = self._paths(workspace, key, name)
        for path in (suggestion_path, label_path, skip_path):
            remove_file(path)

    # -- 建议 ----------------------------------------------------------------------

    def suggest(self, workspace: Workspace, key: str, name: str, boxes: list[Box]) -> bool:
        """替换模型对一帧的建议。一旦有人已经决定，返回 False 且什么都不改。"""
        label_path, skip_path, suggestion_path = self._paths(workspace, key, name)
        with workspace.lock:
            if label_path.exists() or skip_path.exists():
                return False
            if boxes:
                suggestion_path.parent.mkdir(exist_ok=True)
                atomic_write(suggestion_path, format_label(boxes, suggestion=True).encode("ascii"))
            else:
                suggestion_path.unlink(missing_ok=True)
            return True

    def clear_suggestions(self, workspace: Workspace, key: str) -> int:
        """删除一个视频的所有建议；返回有多少帧曾有建议。"""
        with workspace.lock:
            labels = self.overview(workspace, key).values()
            count = sum(label.status is FrameStatus.SUGGESTED for label in labels)
            for path in (workspace.labels_dir / key).glob("*.auto"):
                path.unlink(missing_ok=True)
            return count

    def _read_suggestion(self, path: Path) -> list[Box]:
        try:
            return parse_label(self._decode(path.read_bytes(), path.name), path.name, suggestion=True)
        except FileNotFoundError:
            return []

    # -- 整个文件夹 --------------------------------------------------------------------

    def overview(self, workspace: Workspace, key: str, *, classes: bool = False) -> dict[str, FrameLabel]:
        """帧名 -> 标注状态，来自一次目录列表。不在其中的帧为 pending。

        classes：同时给出每一帧的框用到的类别（已标注和跳过的帧看 .txt，待确认的看 .auto）。这要逐个
        读标注文件，几千个文件第一次读要几秒，所以只在按类别筛选时才要。"""
        directory = workspace.labels_dir / key
        sizes: dict[str, int] = {}
        skipped: set[str] = set()
        suggested: set[str] = set()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.endswith(".txt"):
                        sizes[entry.name[:-4]] = entry.stat().st_size
                    elif entry.name.endswith(".skip"):
                        skipped.add(entry.name[:-5])
                    elif entry.name.endswith(".auto") and entry.stat().st_size > 0:
                        suggested.add(entry.name[:-5])
        except FileNotFoundError:
            return {}
        def used(file_name: str) -> tuple[int, ...] | None:
            return self._class_ids(directory / file_name) if classes else None

        found = {
            name: FrameLabel(
                status=FrameStatus.SKIPPED if name in skipped else FrameStatus.DONE,
                has_boxes=sizes.get(name, 0) > 0,
                # 跳过的帧的框留在 .txt 里；没有 .txt 的是没画过框就跳过的
                class_ids=used(f"{name}.txt") if name in sizes else (() if classes else None),
            )
            for name in sizes.keys() | skipped
        }
        waiting = {
            name: FrameLabel(FrameStatus.SUGGESTED, has_boxes=True, class_ids=used(f"{name}.auto"))
            for name in suggested - found.keys()  # 有人决定过的帧，建议不算数
        }
        return waiting | found

    @staticmethod
    def _class_ids(path: Path) -> tuple[int, ...]:
        try:
            return class_ids_in(path.read_bytes())
        except FileNotFoundError:  # 列目录之后被删掉或改名了
            return ()

    def class_usage(self, workspace: Workspace) -> Counter[int]:
        """所有标注文件中每个类别 id 的框数，包括被跳过的帧。"""
        usage: Counter[int] = Counter()
        for path in workspace.labels_dir.glob("*/*.txt"):
            if path.name == "classes.txt":  # LabelImg 把它的类别列表放在标注旁边
                continue
            usage.update(box.class_id for box in parse_label(self._decode(path.read_bytes(), path.name), path.name))
        return usage

    def suggested_usage(self, workspace: Workspace) -> Counter[int]:
        """对等待确认的建议做同样的事。"""
        usage: Counter[int] = Counter()
        for path in workspace.labels_dir.glob("*/*.auto"):
            usage.update(box.class_id for box in self._read_suggestion(path))
        return usage

    @staticmethod
    def _paths(workspace: Workspace, key: str, name: str) -> tuple[Path, Path, Path]:
        directory = workspace.labels_dir / key
        return directory / f"{name}.txt", directory / f"{name}.skip", directory / f"{name}.auto"

    @staticmethod
    def _read_files(label_path: Path, skip_path: Path) -> tuple[bytes | None, bool]:
        try:
            label = label_path.read_bytes()
        except FileNotFoundError:
            label = None
        return label, skip_path.exists()

    @staticmethod
    def _decode(label: bytes, source: str) -> str:
        try:
            return label.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise errors.label_file_invalid(f"标注文件 {source} 不是文本文件") from exc

    def _annotation(self, label: bytes | None, skipped: bool, source: str) -> Annotation:
        boxes = [] if label is None else parse_label(self._decode(label, source), source)
        if skipped:
            status = FrameStatus.SKIPPED
        else:
            status = FrameStatus.PENDING if label is None else FrameStatus.DONE
        return Annotation(status=status, boxes=boxes, version=_version(label, skipped))
