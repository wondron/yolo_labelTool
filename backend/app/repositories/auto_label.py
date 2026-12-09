"""auto_label.json：最近一次自动标注所选择的内容，以便页面能再次提供它。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Annotated

from pydantic import Field, TypeAdapter

from app.core.config.constant import CONFIDENCE_MAX, CONFIDENCE_MIN
from app.repositories.workspace import Workspace, atomic_write

logger = logging.getLogger("auto_label")


@dataclass(frozen=True, slots=True)
class AutoLabelChoices:
    model_path: str
    confidence: Annotated[float, Field(ge=CONFIDENCE_MIN, le=CONFIDENCE_MAX)]
    # 模型的类别名 -> 它的框在这里得到的类别 id
    class_map: dict[str, Annotated[int, Field(ge=0)]]


_FORMAT = TypeAdapter(AutoLabelChoices)


class AutoLabelRepository:
    def load(self, workspace: Workspace) -> AutoLabelChoices | None:
        """还没有时为 None，损坏时也为 None：它只是帮用户少打一些字。"""
        try:
            return _FORMAT.validate_json(workspace.auto_label_file.read_bytes())
        except FileNotFoundError:
            return None
        except ValueError as exc:
            logger.warning("ignoring %s: %s", workspace.auto_label_file, exc)
            return None

    def save(self, workspace: Workspace, choices: AutoLabelChoices) -> None:
        atomic_write(workspace.auto_label_file, _FORMAT.dump_json(choices, indent=2) + b"\n")
