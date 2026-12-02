"""POST /api/dataset: 生成数据集."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import SplitMode


class BuildDatasetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_keys: list[Annotated[str, Field(max_length=100)]] = Field(..., min_length=1, description="哪些视频进数据集")
    split: SplitMode = SplitMode.TIME
    val_ratio: float = Field(0.2, ge=0.01, le=0.5, description="验证集占比")


class SplitStatsItem(BaseModel):
    images: int
    backgrounds: int = Field(..., description="没有目标的图片（负样本）")
    boxes: int


class DatasetClassItem(BaseModel):
    id: int
    name: str
    train: int = Field(..., description="训练集里的框数")
    val: int = Field(..., description="验证集里的框数")


class BuildDatasetResponse(BaseModel):
    ok: bool = True
    yaml_path: str = Field(..., description="data.yaml 的完整路径，训练时传给 YOLO26")
    train: SplitStatsItem
    val: SplitStatsItem
    classes: list[DatasetClassItem]
