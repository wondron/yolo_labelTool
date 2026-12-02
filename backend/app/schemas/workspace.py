"""GET / PUT /api/workspace: the save directory, and the limits the import page shows."""

from pydantic import BaseModel, ConfigDict, Field


class VideoLimits(BaseModel):
    extensions: list[str]
    max_video_bytes: int
    max_frames_per_video: int
    default_interval_seconds: float
    min_interval_seconds: float
    max_interval_seconds: float


class WorkspaceResponse(BaseModel):
    ok: bool = True
    path: str = Field(..., description="保存位置的完整路径")
    available: bool = Field(..., description="false 时其他接口都会返回 WORKSPACE_UNAVAILABLE")
    problem: str | None = Field(None, description="available 为 false 的原因")
    free_bytes: int | None = Field(None, description="保存位置所在磁盘的剩余空间；available 为 false 时没有")
    limits: VideoLimits


class ChooseWorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(..., min_length=1, max_length=1000, description="本机上的完整路径；目录不存在时会新建")
