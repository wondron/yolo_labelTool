"""Videos: upload, list, delete."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.api.deps import StateDep, VideoKey, WorkspaceDep
from app.core import errors
from app.core.config.constant import INTERVAL_MAX_SECONDS, INTERVAL_MIN_SECONDS
from app.schemas.common import error_statuses
from app.schemas.videos import VideoDeleteResponse, VideoItem, VideoListResponse, VideoResponse
from app.services.browse_videos import VideoView

router = APIRouter(prefix="/api/videos", tags=["videos"])


def video_item(view: VideoView) -> VideoItem:
    """A video as /api/videos lists it; also what other endpoints answer with after changing one."""
    record = asdict(view.record)
    return VideoItem(
        **{name: record[name] for name in VideoItem.model_fields if name in record},
        status=view.status,
        progress=view.progress,
        added=view.added,
        error=view.error,
        frame_count=view.frame_count,
        done_count=view.done_count,
        suggested_count=view.suggested_count,
        skipped_count=view.skipped_count,
        cover_index=view.cover_index,
    )


@router.get(
    "",
    response_model=VideoListResponse,
    summary="List videos",
    description="最近导入的在前。抽帧期间反复调用即可看到进度。",
    responses=error_statuses(503),
)
def list_videos(state: StateDep, workspace: WorkspaceDep) -> VideoListResponse:
    return VideoListResponse(videos=[video_item(view) for view in state.browse_videos.list(workspace)])


@router.post(
    "",
    response_model=VideoResponse,
    status_code=201,
    summary="Upload one video and extract its frames",
    description=(
        "请求体就是视频文件本身（不是表单）。收完后检查能否解码，然后排队抽帧，立即返回；进度看列表。"
        "同一个视频（内容相同）再次上传时只补上缺少的帧，已有的帧和标注不动，所以可以用来继续中断的抽帧或改用更小的间隔。"
    ),
    responses=error_statuses(400, 409, 413, 415, 503, 507),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def upload_video(
    request: Request,
    state: StateDep,
    workspace: WorkspaceDep,
    name: Annotated[str, Query(min_length=1, max_length=255, description="文件名，扩展名决定是否接受")],
    interval_seconds: Annotated[
        float,
        Query(ge=INTERVAL_MIN_SECONDS, le=INTERVAL_MAX_SECONDS, allow_inf_nan=False, description="每隔几秒抽一帧"),
    ],
) -> VideoResponse:
    declared = request.headers.get("content-length", "")
    try:
        record = await state.import_video.receive(
            workspace,
            name=name,
            interval_seconds=interval_seconds,
            declared_size=int(declared) if declared.isdigit() else None,
            body=request.stream(),
        )
    except ClientDisconnect as exc:  # nobody reads this answer; it keeps the log free of a stack trace
        raise errors.bad_request(f"上传中断：{name}") from exc
    return VideoResponse(video=video_item(await run_in_threadpool(state.browse_videos.view, workspace, record)))


@router.delete(
    "/{key}",
    response_model=VideoDeleteResponse,
    summary="Delete a video with its frames and labels",
    description="删除抽出的图片和全部标注，不能恢复。正在抽帧时会先停下来。你电脑上的原视频不受影响。",
    responses=error_statuses(404, 409, 503),
)
def delete_video(state: StateDep, workspace: WorkspaceDep, key: VideoKey) -> VideoDeleteResponse:
    state.browse_videos.delete(workspace, key)
    return VideoDeleteResponse(deleted=key)
