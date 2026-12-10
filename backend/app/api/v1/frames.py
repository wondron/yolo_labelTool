"""一个视频的帧：列表、图像、缩略图、标注、删除部分帧。"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.api.deps import FrameIndex, StateDep, VideoKey, WorkspaceDep
from app.api.v1.videos import video_item
from app.core import errors
from app.repositories.labels import Annotation, Box
from app.repositories.videos import frame_name
from app.schemas.common import error_statuses
from app.schemas.frames import (
    AnnotationResponse,
    BoxItem,
    DeleteFramesRequest,
    DeleteFramesResponse,
    FrameItem,
    FrameListResponse,
    SaveAnnotationRequest,
)

router = APIRouter(prefix="/api/videos/{key}/frames", tags=["frames"])

# key 中含有视频的哈希，帧号也是稳定的，因此一个 URL 总是指向同一张图
_CACHE = {"Cache-Control": "private, max-age=31536000, immutable"}


def _annotation(annotation: Annotation) -> AnnotationResponse:
    return AnnotationResponse(
        status=annotation.status,
        version=annotation.version,
        boxes=[BoxItem(**asdict(box)) for box in annotation.boxes],
    )


@router.get(
    "",
    response_model=FrameListResponse,
    summary="List the frames of a video",
    description=(
        "按时间顺序返回全部帧和标注状态（不分页）。classes=true 时同时返回每一帧的框用到的类别（class_ids），"
        "供标注工作台按类别筛选；这要逐个读标注文件，比只列目录慢得多，不筛选类别时不要带。"
    ),
    responses=error_statuses(404, 503),
)
def list_frames(
    state: StateDep,
    workspace: WorkspaceDep,
    key: VideoKey,
    classes: Annotated[bool, Query(description="同时返回每一帧的框用到的类别")] = False,
) -> FrameListResponse:
    frames = state.browse_videos.frames(workspace, key, classes=classes)
    return FrameListResponse(frames=[FrameItem(**asdict(frame)) for frame in frames])


@router.post(
    "/delete",
    response_model=DeleteFramesResponse,
    summary="Delete frames with their labels",
    description=(
        "删除这些帧的图片、标注（含跳过标记和待确认的框）和缩略图，不能恢复。已经不在的帧忽略，所以失败后可以原样重试。"
        "删掉的帧号记在视频信息里：再次上传同一个视频（例如换更小的间隔）也不会把它们抽回来。"
        "视频正在抽帧时返回 VIDEO_BUSY（409），等抽完再删。"
    ),
    responses=error_statuses(404, 409, 503),
)
def delete_frames(
    state: StateDep, workspace: WorkspaceDep, key: VideoKey, body: DeleteFramesRequest
) -> DeleteFramesResponse:
    deleted = state.browse_videos.delete_frames(workspace, key, body.indexes)
    return DeleteFramesResponse(deleted=deleted, video=video_item(state.browse_videos.get(workspace, key)))


@router.get("/{index}/image", response_class=FileResponse, summary="Full-size image", responses=error_statuses(404, 503))
def frame_image(state: StateDep, workspace: WorkspaceDep, key: VideoKey, index: FrameIndex) -> FileResponse:
    return FileResponse(state.videos.image_path(workspace, key, index), media_type="image/jpeg", headers=_CACHE)


@router.get("/{index}/thumb", response_class=FileResponse, summary="Thumbnail", responses=error_statuses(404, 503))
def frame_thumbnail(state: StateDep, workspace: WorkspaceDep, key: VideoKey, index: FrameIndex) -> FileResponse:
    return FileResponse(state.videos.thumbnail_path(workspace, key, index), media_type="image/jpeg", headers=_CACHE)


@router.get(
    "/{index}/annotation",
    response_model=AnnotationResponse,
    summary="Read the boxes of a frame",
    responses=error_statuses(404, 409, 503),
)
def read_annotation(state: StateDep, workspace: WorkspaceDep, key: VideoKey, index: FrameIndex) -> AnnotationResponse:
    state.videos.image_path(workspace, key, index)  # FRAME_NOT_FOUND
    return _annotation(state.labels.read(workspace, key, frame_name(key, index)))


@router.put(
    "/{index}/annotation",
    response_model=AnnotationResponse,
    summary="Replace the boxes of a frame",
    description=(
        "整体替换这一帧的标注，写成 labels/ 下的 YOLO txt。version 要用读到的那个；"
        "文件在这之后被改过就返回 FRAME_CONFLICT（409），不会覆盖。"
    ),
    responses=error_statuses(404, 409, 503),
)
def save_annotation(
    state: StateDep, workspace: WorkspaceDep, key: VideoKey, index: FrameIndex, body: SaveAnnotationRequest
) -> AnnotationResponse:
    with workspace.lock:  # 在检查与写入之间，帧和类别都不能消失
        state.videos.image_path(workspace, key, index)  # FRAME_NOT_FOUND
        class_count = len(state.classes.list(workspace))
        if any(box.class_id >= class_count for box in body.boxes):
            raise errors.validation_error("有标注框使用了不存在的类别，请刷新类别后重试")
        saved = state.labels.write(
            workspace, key, frame_name(key, index),
            version=body.version, status=body.status, boxes=[Box(**box.model_dump()) for box in body.boxes],
        )
    return _annotation(saved)
