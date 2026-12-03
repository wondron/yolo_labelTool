"""auto_label.json: what was chosen for the latest auto-labelling, so that the page can offer it again."""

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
    # The model's class name -> the class id its boxes get here
    class_map: dict[str, Annotated[int, Field(ge=0)]]


_FORMAT = TypeAdapter(AutoLabelChoices)


class AutoLabelRepository:
    def load(self, workspace: Workspace) -> AutoLabelChoices | None:
        """None when there is none yet, and for a damaged one: it only saves the user some typing."""
        try:
            return _FORMAT.validate_json(workspace.auto_label_file.read_bytes())
        except FileNotFoundError:
            return None
        except ValueError as exc:
            logger.warning("ignoring %s: %s", workspace.auto_label_file, exc)
            return None

    def save(self, workspace: Workspace, choices: AutoLabelChoices) -> None:
        atomic_write(workspace.auto_label_file, _FORMAT.dump_json(choices, indent=2) + b"\n")
