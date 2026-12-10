"""/api/videos/{key}/frames：帧及其标注。"""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.enums import FrameStatus
from app.schemas.videos import VideoItem

MAX_BOXES_PER_FRAME = 2000
MAX_FRAMES_PER_DELETE = 200_000  # config.yaml 接受的最大 max_frames_per_video


class FrameItem(BaseModel):
    index: int = Field(..., description="在视频里是第几帧，从 0 开始")
    seconds: float = Field(..., description="在视频里的时间；由帧号和帧率算出，仅供显示")
    status: FrameStatus
    has_boxes: bool
    class_ids: list[int] | None = Field(
        None,
        description=(
            "框用到的类别 id，升序、不重复：已标注和跳过的帧来自它的标注，待确认的来自模型的建议，未标注的为空列表。"
            "只有请求带 classes=true 时才有，否则为 null"
        ),
    )


class FrameListResponse(BaseModel):
    ok: bool = True
    frames: list[FrameItem]


Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class BoxItem(BaseModel):
    """左上角 (x1, y1)、右下角 (x2, y2)，都是占图片宽高的比例。"""

    model_config = ConfigDict(extra="forbid")

    class_id: int = Field(..., ge=0)
    x1: Fraction
    y1: Fraction
    x2: Fraction
    y2: Fraction
    confidence: Fraction | None = Field(None, description="模型的置信度；只有待确认的框有")

    @model_validator(mode="after")
    def _has_area(self) -> Self:
        if self.x1 >= self.x2 or self.y1 >= self.y2:
            raise ValueError("框的右下角必须在左上角的右下方")
        return self


class AnnotationResponse(BaseModel):
    ok: bool = True
    status: FrameStatus
    version: str = Field(..., description="保存时原样带回；标注文件被别处改过时对不上，会返回 FRAME_CONFLICT")
    boxes: list[BoxItem]


class SaveAnnotationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(..., max_length=64)
    status: FrameStatus = Field(
        ..., description="done 且没有框表示画面里没有目标；pending 不能带框；suggested 用来撤销一次确认，必须带框"
    )
    boxes: list[BoxItem] = Field(..., max_length=MAX_BOXES_PER_FRAME)

    @model_validator(mode="after")
    def _boxes_match_status(self) -> Self:
        if self.status is FrameStatus.PENDING and self.boxes:
            raise ValueError("未标注的帧不能带框")
        if self.status is FrameStatus.SUGGESTED and not self.boxes:
            raise ValueError("待确认的帧必须带框")
        return self


class DeleteFramesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indexes: list[Annotated[int, Field(ge=0, le=99_999_999)]] = Field(
        ..., min_length=1, max_length=MAX_FRAMES_PER_DELETE, description="要删除的帧号；已经不在的帧忽略")


class DeleteFramesResponse(BaseModel):
    ok: bool = True
    deleted: int = Field(..., description="这次删掉的帧数；本来就不在的不算")
    video: VideoItem = Field(..., description="删除后的视频：帧数和标注进度已更新")
