"""/api/videos：已导入的视频。"""

from typing import Literal

from pydantic import BaseModel, Field

from app.core.enums import VideoStatus


class VideoItem(BaseModel):
    key: str = Field(..., description="视频的标识，也是 images/ 和 labels/ 下的目录名")
    name: str = Field(..., description="上传时的文件名")
    size_bytes: int
    width: int
    height: int
    fps: float = Field(..., description="文件标称值，0 表示未知")
    duration_seconds: float = Field(..., description="文件标称值，0 表示未知")
    interval_seconds: float = Field(..., description="最近一次导入用的抽帧间隔")
    imported_at: str
    status: VideoStatus
    progress: float = Field(..., description="抽帧进度 0..1")
    added: int | None = Field(..., description="最近一次导入新增的帧数；后端重启后为 null")
    error: str | None = Field(..., description="status 为 failed 时的原因")
    warning: str | None = Field(..., description="抽帧完成但需要留意的情况，如文件后半段解不出来")
    frame_count: int
    done_count: int
    suggested_count: int = Field(..., description="自动标注了、还没有人确认的帧数")
    skipped_count: int
    cover_index: int | None = Field(..., description="用作封面的帧号；还没有帧时为 null")
    source: Literal["whack_clip", "whack_lowconf", "whack_uncertain"] | None = Field(
        None, description="没有视频文件的，它的画面从哪里来。whack_clip：打地鼠「保留数据」存下的片段；"
                          "whack_lowconf：打地鼠的低置信度截图（每次点击一个，帧号是开始点击后的第几个 0.1 秒）；"
                          "whack_uncertain：打地鼠记成不确定的动物的画面（每次点击一个，帧号同上）；"
                          "null：上传的视频。不为 null 时 size_bytes 是它现有的帧图像一共多大，删掉几张会跟着变小")


class VideoListResponse(BaseModel):
    ok: bool = True
    videos: list[VideoItem]


class VideoResponse(BaseModel):
    ok: bool = True
    video: VideoItem


class VideoDeleteResponse(BaseModel):
    ok: bool = True
    deleted: str
