"""classes.txt: one class per line, the line number (from 0) is the YOLO class id.

The same file LabelImg and similar tools use. Ids are stored in every label file, so a line
must never move: classes are appended, renamed in place, and only the last one can be removed.
"""

from __future__ import annotations

from app.core import errors
from app.repositories.workspace import Workspace, atomic_write

CLASS_NAME_MAX_LEN = 64


class ClassesRepository:
    def list(self, workspace: Workspace) -> list[str]:
        """The class names; the index of a name is its id."""
        try:
            # utf-8-sig: Notepad may have put a BOM in front
            text = workspace.classes_file.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return []
        except UnicodeDecodeError as exc:
            raise errors.classes_file_invalid("classes.txt 不是 UTF-8 编码，请另存为 UTF-8 后重试") from exc
        names = [line.strip() for line in text.rstrip().splitlines()]
        for index, name in enumerate(names):
            if not name:
                raise errors.classes_file_invalid(f"classes.txt 第 {index + 1} 行是空行，请补上类别名或删掉这一行")
        return names

    def add(self, workspace: Workspace, name: str) -> list[str]:
        with workspace.lock:
            names = self.list(workspace)
            self._check_free(names, name)
            return self._save(workspace, [*names, name])

    def rename(self, workspace: Workspace, class_id: int, name: str) -> list[str]:
        with workspace.lock:
            names = self.list(workspace)
            self._check_exists(names, class_id)
            self._check_free([other for index, other in enumerate(names) if index != class_id], name)
            names[class_id] = name
            return self._save(workspace, names)

    def remove_last(self, workspace: Workspace, class_id: int, used: int, suggested: int) -> list[str]:
        """used, suggested: how many boxes have this class, confirmed and not (counted by the caller
        under the same lock)."""
        with workspace.lock:
            names = self.list(workspace)
            self._check_exists(names, class_id)
            if class_id != len(names) - 1:
                raise errors.class_in_use("只能删除最后一个类别：删掉中间的会让后面类别的编号全部错位。可以改名代替")
            if used:
                raise errors.class_in_use(f"「{names[class_id]}」还有 {used} 个标注框在用，不能删除")
            if suggested:
                raise errors.class_in_use(
                    f"「{names[class_id]}」还有 {suggested} 个自动标注的待确认框在用，请先确认或清除它们"
                )
            return self._save(workspace, names[:-1])

    @staticmethod
    def _check_exists(names: list[str], class_id: int) -> None:
        if class_id >= len(names):
            raise errors.class_not_found(f"没有编号为 {class_id} 的类别")

    @staticmethod
    def _check_free(names: list[str], name: str) -> None:
        # Person and person as two classes is a typo, not a plan
        if name.casefold() in {other.casefold() for other in names}:
            raise errors.class_name_exists(f"类别「{name}」已存在")

    @staticmethod
    def _save(workspace: Workspace, names: list[str]) -> list[str]:
        atomic_write(workspace.classes_file, "".join(f"{name}\n" for name in names).encode("utf-8"), durable=True)
        return names
