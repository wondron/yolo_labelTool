"""测试视频逐帧检测展示: /api/video-detect."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from starlette.requests import ClientDisconnect

from app.api.deps import StateDep, refuse_while_checking_labels
from app.bootstrap.state import ApplicationState
from app.core import errors
from app.schemas.common import error_statuses
from app.schemas.video_detect import (
    StartVideoDetectRequest,
    VideoDetectDefaultsItem,
    VideoDetectJobItem,
    VideoDetectJobResponse,
    VideoDetectSourceDeleteResponse,
    VideoDetectSourceItem,
    VideoDetectSourceResponse,
    VideoDetectStatusResponse,
)
from app.services.video_detect import VideoDetectJob, VideoDetectSource, content_disposition

router = APIRouter(tags=["video-detect"])


def _defaults_item(state: ApplicationState) -> VideoDetectDefaultsItem:
    defaults = state.video_detect.get_defaults()
    return VideoDetectDefaultsItem(
        model_source=defaults.model_source,
        model_name=defaults.model_name,
        confidence=defaults.confidence,
        max_video_bytes=defaults.max_video_bytes,
        extensions=list(defaults.extensions),
    )


def _source_item(source: VideoDetectSource | None) -> VideoDetectSourceItem | None:
    if source is None:
        return None
    return VideoDetectSourceItem(
        id=source.id,
        name=source.name,
        size_bytes=source.size_bytes,
        width=source.width,
        height=source.height,
        fps=source.fps,
        duration_seconds=source.duration_seconds,
    )


def _job_item(job: VideoDetectJob | None) -> VideoDetectJobItem | None:
    if job is None:
        return None
    return VideoDetectJobItem(
        id=job.id,
        status=job.status,
        current_frame=job.current_frame,
        total_frames=job.total_frames,
        boxes_total=job.boxes_total,
        error=job.error,
        source_id=job.source_id,
        source_name=job.source_name,
        model_source=job.model_source,
        model_name=job.model_name,
        confidence=job.confidence,
        device=job.device,
        result_ready=job.result_ready,
        result_name=job.result_name,
        result_media_type=job.result_media_type,
        result_url=job.result_url,
        download_url=job.download_url,
        log_tail=list(job.log_tail),
        log_line_count=job.log_line_count,
        log_truncated=job.log_truncated,
    )


def _status_response(state: ApplicationState, *, since_line: int = 0) -> VideoDetectStatusResponse:
    return VideoDetectStatusResponse(
        defaults=_defaults_item(state),
        source=_source_item(state.video_detect.get_source()),
        job=_job_item(state.video_detect.get_job(since_line=since_line)),
    )


@router.get(
    "/api/video-detect",
    response_model=VideoDetectStatusResponse,
    summary="Read video-detect defaults, source and latest job",
    description="不依赖 workspace；since_line 只影响 job 日志增量。",
)
def get_video_detect(
    state: StateDep,
    since_line: int = Query(0, ge=0, description="只返回该行号之后的日志"),
) -> VideoDetectStatusResponse:
    return _status_response(state, since_line=since_line)


@router.post(
    "/api/video-detect/source",
    response_model=VideoDetectSourceResponse,
    status_code=201,
    summary="Upload a temporary test video for detect demo",
    description="octet-stream 原始字节；不写入工程区。活动作业进行中允许上传下一轮源。",
    responses=error_statuses(400, 413, 415, 422, 507),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def upload_video_detect_source(
    request: Request,
    state: StateDep,
    name: Annotated[str, Query(min_length=1, max_length=255, description="文件名，扩展名决定是否接受")],
) -> VideoDetectSourceResponse:
    declared = request.headers.get("content-length", "")
    try:
        source = await state.video_detect.upload_source(
            name=name,
            declared_size=int(declared) if declared.isdigit() else None,
            body=request.stream(),
        )
    except ClientDisconnect as exc:
        raise errors.bad_request(f"上传中断：{name}") from exc
    return VideoDetectSourceResponse(source=_source_item(source))  # type: ignore[arg-type]


@router.delete(
    "/api/video-detect/source",
    response_model=VideoDetectSourceDeleteResponse,
    summary="Delete the retained test video source",
    description="无源时 no-op。活动作业仍引用当前源时 409 VIDEO_DETECT_BUSY。",
    responses=error_statuses(409),
)
def delete_video_detect_source(state: StateDep) -> VideoDetectSourceDeleteResponse:
    return VideoDetectSourceDeleteResponse(deleted=state.video_detect.delete_source())


@router.post(
    "/api/video-detect",
    response_model=VideoDetectJobResponse,
    status_code=202,
    summary="Start detect + overlay demo video job",
    description="立即返回；与自动标注/训练导出/标注质检互斥（本资源侧）。不依赖 workspace。",
    responses=error_statuses(404, 409, 422, 503),
)
def start_video_detect(state: StateDep, body: StartVideoDetectRequest) -> VideoDetectJobResponse:
    refuse_while_checking_labels(state)
    job = state.video_detect.start(
        source_id=body.source_id,
        confidence=body.confidence,
        model_path=body.model_path,
    )
    return VideoDetectJobResponse(job=_job_item(job))


@router.delete(
    "/api/video-detect",
    response_model=VideoDetectJobResponse,
    summary="Cancel the active video-detect job",
    description="无活动任务时 no-op，仍返回最近一次 job（可为 null）。",
)
def cancel_video_detect(state: StateDep) -> VideoDetectJobResponse:
    return VideoDetectJobResponse(job=_job_item(state.video_detect.cancel()))


@router.get(
    "/api/video-detect/result",
    summary="Play the finished overlay video",
    description="成功时返回视频字节，不是 JSON。无结果 404 VIDEO_DETECT_RESULT_NOT_FOUND。",
    responses=error_statuses(404, 500),
    response_class=FileResponse,
)
def play_video_detect_result(state: StateDep) -> FileResponse:
    path, media_type, filename = state.video_detect.result_file()
    try:
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Content-Disposition": content_disposition("inline", filename)},
        )
    except OSError as exc:
        raise errors.storage_error(exc) from exc


@router.get(
    "/api/video-detect/result/download",
    summary="Download the finished overlay video",
    description="成功时返回视频字节，不是 JSON。",
    responses=error_statuses(404, 500),
    response_class=FileResponse,
)
def download_video_detect_result(state: StateDep) -> FileResponse:
    path, media_type, filename = state.video_detect.result_file()
    try:
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Content-Disposition": content_disposition("attachment", filename)},
        )
    except OSError as exc:
        raise errors.storage_error(exc) from exc
