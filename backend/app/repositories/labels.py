"""Label files: the boxes of one frame, in the format YOLO trains on.

    labels/<key>/<key>_000123.txt    one line per box: `class cx cy w h`, normalized to the image
    labels/<key>/<key>_000123.skip   the frame is skipped
    labels/<key>/<key>_000123.auto   boxes a model found and nobody has checked: `class cx cy w h confidence`

No .txt: not annotated yet. An empty .txt: checked, there is nothing to find (a background
image). The boxes of a skipped frame stay in its .txt, so un-skipping brings them back.

A suggestion (.auto) only counts while there is neither .txt nor .skip, and becomes the .txt when
someone confirms it. It has a file of its own so that nothing that reads YOLO labels, training
included, can take it for an annotation.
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
    """Top-left (x1, y1) and bottom-right (x2, y2) as fractions of the image size."""

    class_id: int
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float | None = None  # how sure the model was; only suggestions have one


@dataclass(frozen=True, slots=True)
class Annotation:
    status: FrameStatus
    boxes: list[Box]
    # Changes whenever .txt or .skip change, whoever wrote them; a save must name the version it edits.
    # Suggestions do not count: one that arrives while a person annotates must not block their save
    version: str


@dataclass(frozen=True, slots=True)
class FrameLabel:
    """What a directory listing tells about a frame, without reading its label file."""

    status: FrameStatus
    has_boxes: bool


def format_label(boxes: Iterable[Box], *, suggestion: bool = False) -> str:
    """The text of a label file. 6 decimals is 0.004 px on a 4K frame."""
    lines = []
    for box in boxes:
        values = [(box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2, box.x2 - box.x1, box.y2 - box.y1]
        if suggestion and box.confidence is not None:
            values.append(box.confidence)
        lines.append(" ".join([str(box.class_id), *(f"{value:.6f}" for value in values)]) + "\n")
    return "".join(lines)


def parse_label(text: str, source: str, *, suggestion: bool = False) -> list[Box]:
    """YOLO does not accept a confidence in the labels it trains on, so only suggestions may have one."""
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
    # Other tools round half a pixel over the edge; anything further out is not a box in this image
    x1, y1, x2, y2 = cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2
    if min(x1, y1) < -0.01 or max(x2, y2) > 1.01:
        return None
    x1, y1, x2, y2 = max(x1, 0.0), max(y1, 0.0), min(x2, 1.0), min(y2, 1.0)
    if x1 >= x2 or y1 >= y2:
        return None
    return Box(int(class_number), x1, y1, x2, y2, confidence)


def _version(label: bytes | None, skipped: bool) -> str:
    content = b"none" if label is None else b"file:" + label
    return hashlib.sha256(content + (b":skip" if skipped else b"")).hexdigest()[:16]


class LabelsRepository:
    def read(self, workspace: Workspace, key: str, name: str) -> Annotation:
        """name: the frame's file name without extension."""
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
        """Replace the annotation, unless the files changed since `version` was read."""
        label_path, skip_path, suggestion_path = self._paths(workspace, key, name)
        with workspace.lock:
            label, skipped = self._read_files(label_path, skip_path)
            if _version(label, skipped) != version:
                raise errors.frame_conflict("这一帧的标注已被别的窗口或工具修改，请重新加载后再改")
            # The skip marker is written first and removed last: if this stops halfway, a frame that
            # was or is being skipped never ends up in the dataset
            if status in (FrameStatus.PENDING, FrameStatus.SUGGESTED):
                if status is FrameStatus.SUGGESTED:  # a confirmation was undone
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
            suggestion_path.unlink(missing_ok=True)  # decided
            return self._annotation(label, status is FrameStatus.SKIPPED, label_path.name)

    def delete(self, workspace: Workspace, key: str, name: str) -> None:
        """Every label file of the frame, its suggestion included. Hold workspace.lock. The skip marker goes
        last: if this stops halfway, a skipped frame never turns into an annotated one."""
        label_path, skip_path, suggestion_path = self._paths(workspace, key, name)
        for path in (suggestion_path, label_path, skip_path):
            remove_file(path)

    # -- suggestions ----------------------------------------------------------------------

    def suggest(self, workspace: Workspace, key: str, name: str, boxes: list[Box]) -> bool:
        """Replace what a model suggests for a frame. False, and nothing changes, once a person has decided."""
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
        """Remove every suggestion of a video; returns how many frames had one."""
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

    # -- whole folders --------------------------------------------------------------------

    def overview(self, workspace: Workspace, key: str) -> dict[str, FrameLabel]:
        """Frame name -> label state, from one directory listing. Frames not in it are pending."""
        sizes: dict[str, int] = {}
        skipped: set[str] = set()
        suggested: set[str] = set()
        try:
            with os.scandir(workspace.labels_dir / key) as entries:
                for entry in entries:
                    if entry.name.endswith(".txt"):
                        sizes[entry.name[:-4]] = entry.stat().st_size
                    elif entry.name.endswith(".skip"):
                        skipped.add(entry.name[:-5])
                    elif entry.name.endswith(".auto") and entry.stat().st_size > 0:
                        suggested.add(entry.name[:-5])
        except FileNotFoundError:
            return {}
        found = {
            name: FrameLabel(
                status=FrameStatus.SKIPPED if name in skipped else FrameStatus.DONE,
                has_boxes=sizes.get(name, 0) > 0,
            )
            for name in sizes.keys() | skipped
        }
        return {name: FrameLabel(FrameStatus.SUGGESTED, has_boxes=True) for name in suggested} | found

    def class_usage(self, workspace: Workspace) -> Counter[int]:
        """Boxes per class id over every label file, skipped frames included."""
        usage: Counter[int] = Counter()
        for path in workspace.labels_dir.glob("*/*.txt"):
            if path.name == "classes.txt":  # LabelImg keeps its class list next to the labels
                continue
            usage.update(box.class_id for box in parse_label(self._decode(path.read_bytes(), path.name), path.name))
        return usage

    def suggested_usage(self, workspace: Workspace) -> Counter[int]:
        """The same for the suggestions that wait to be confirmed."""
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
