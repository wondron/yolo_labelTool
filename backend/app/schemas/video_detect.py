"""/api/video-detect: test-video ONNX detect + overlay demo video."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config.constant import CONFIDENCE_MAX, CONFIDENCE_MIN
from app.core.enums import VideoDetectStatus


class VideoDetectDefaultsItem(BaseModel):
    model_source: Literal["default"] = "default"
    model_name: str
    confidence: float
    max_video_bytes: int
    extensions: list[str]


class VideoDetectSourceItem(BaseModel):
    id: str
    name: str
    size_bytes: int
    width: int
    height: int
    fps: float
    duration_seconds: float


class VideoDetectJobItem(BaseModel):
    id: str
    status: VideoDetectStatus
    current_frame: int | None = None
    total_frames: int | None = None
    boxes_total: int = 0
    error: str | None = None
    source_id: str
    source_name: str
    model_source: Literal["default", "custom"]
    model_name: str
    confidence: float
    device: str | None = None
    result_ready: bool = False
    result_name: str | None = None
    result_media_type: str | None = None
    result_url: str | None = None
    download_url: str | None = None
    log_tail: list[str]
    log_line_count: int
    log_truncated: bool


class VideoDetectStatusResponse(BaseModel):
    ok: bool = True
    defaults: VideoDetectDefaultsItem
    source: VideoDetectSourceItem | None = None
    job: VideoDetectJobItem | None = None


class VideoDetectSourceResponse(BaseModel):
    ok: bool = True
    source: VideoDetectSourceItem


class VideoDetectSourceDeleteResponse(BaseModel):
    ok: bool = True
    deleted: str | None = None


class VideoDetectJobResponse(BaseModel):
    ok: bool = True
    job: VideoDetectJobItem | None = None


class StartVideoDetectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: Annotated[str, Field(min_length=1, max_length=80, description="当前保留测试源的 id")]
    confidence: float | None = Field(
        None,
        ge=CONFIDENCE_MIN,
        le=CONFIDENCE_MAX,
        description="省略/null 用配置默认；显式值须在允许范围内",
    )
    model_path: str | None = Field(
        None,
        max_length=1000,
        description="可选：覆盖默认 ONNX 的本机绝对路径；省略/null 用默认模型",
    )
