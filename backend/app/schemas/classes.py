"""/api/classes: classes.txt."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.repositories.classes import CLASS_NAME_MAX_LEN

# One line of classes.txt, so nothing that breaks or hides a line
ClassName = Annotated[str, Field(min_length=1, max_length=CLASS_NAME_MAX_LEN, pattern=r"^[^\p{C}\p{Zl}\p{Zp}]+$")]


class ClassItem(BaseModel):
    id: int = Field(..., description="YOLO 类别编号，也是 classes.txt 里的行号（从 0 开始）")
    name: str


class ClassListResponse(BaseModel):
    ok: bool = True
    classes: list[ClassItem]


class ClassUsageResponse(BaseModel):
    ok: bool = True
    boxes: dict[int, int] = Field(..., description="类别编号 → 标注框数量；没有框的类别不在里面")


class ClassNameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: ClassName
