"""/api/auto-label 和 /api/videos/{key}/suggestions：用 YOLO26 模型标注帧。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.core.config.constant import CONFIDENCE_MAX, CONFIDENCE_MIN
from app.core.enums import AutoLabelStatus
from app.schemas.frames import BoxItem

ModelPath = Annotated[str, Field(
    min_length=1, max_length=1000,
    description="本机上 ONNX 模型文件的完整路径；也可以是训练导出接口给出的相对仓库的写法（runs/train/…、backend/config/model/…）",
)]
ClassMap = Annotated[
    dict[str, Annotated[int, Field(ge=0)]],
    Field(description="模型里的类别名 → 标成哪个类别（编号）；不在里面的模型类别不标"),
]


class AutoLabelChoicesItem(BaseModel):
    model_path: str
    confidence: float
    class_map: ClassMap


class AutoLabelJobItem(BaseModel):
    status: AutoLabelStatus
    device: str | None = Field(..., description="GPU 或 CPU；模型加载完才有")
    video_keys: list[str]
    total: int = Field(..., description="要处理的帧数")
    done: int = Field(..., description="已处理的帧数")
    labelled: int = Field(..., description="其中标出了目标的帧数")
    boxes: int
    error: str | None = Field(..., description="status 为 failed 时的原因")


class AutoLabelResponse(BaseModel):
    ok: bool = True
    choices: AutoLabelChoicesItem = Field(..., description="在这个保存位置上一次用的设置；没有就是 config.yaml 里的默认值")
    job: AutoLabelJobItem | None = Field(..., description="最近一次自动标注；后端重启后为 null")


class ReadModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_path: ModelPath


class ReadModelResponse(BaseModel):
    ok: bool = True
    model_path: str
    classes: list[str] = Field(..., description="模型认识的类别，按编号排列")


class StartAutoLabelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_path: ModelPath
    confidence: float = Field(..., ge=CONFIDENCE_MIN, le=CONFIDENCE_MAX, description="低于这个置信度的框不要")
    video_keys: list[Annotated[str, Field(max_length=100)]] = Field(..., min_length=1)
    class_map: ClassMap = Field(..., min_length=1)


class DetectFrameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_path: ModelPath
    confidence: float = Field(..., ge=CONFIDENCE_MIN, le=CONFIDENCE_MAX, description="低于这个置信度的框不要")
    class_map: dict[str, Annotated[int, Field(ge=0)]] = Field(
        default_factory=dict,
        description="模型里的类别名 → 标成哪个类别（编号），一般是自动标注上次用的；没对应上的类别按同名对上",
    )


class DetectFrameResponse(BaseModel):
    ok: bool = True
    model_path: str
    device: str = Field(..., description="GPU 或 CPU")
    boxes: list[BoxItem] = Field(..., description="找到的框，带置信度；可能为空")


class SuggestionsResponse(BaseModel):
    ok: bool = True
    frames: int = Field(..., description="确认或清除了多少帧")
