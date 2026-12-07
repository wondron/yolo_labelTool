"""自动标注: frames labelled by a YOLO26 model, for a person to confirm."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter

from app.api.deps import FrameIndex, StateDep, VideoKey, WorkspaceDep
from app.bootstrap.state import ApplicationState
from app.repositories.workspace import Workspace
from app.schemas.auto_label import (
    AutoLabelChoicesItem,
    AutoLabelJobItem,
    AutoLabelResponse,
    DetectFrameRequest,
    DetectFrameResponse,
    ReadModelRequest,
    ReadModelResponse,
    StartAutoLabelRequest,
    SuggestionsResponse,
)
from app.schemas.common import error_statuses
from app.schemas.frames import BoxItem

router = APIRouter(tags=["auto-label"])


def _response(state: ApplicationState, workspace: Workspace) -> AutoLabelResponse:
    job = state.auto_label_worker.job(workspace)
    return AutoLabelResponse(
        choices=AutoLabelChoicesItem(**asdict(state.auto_label.choices(workspace))),
        job=None if job is None else AutoLabelJobItem(
            # First: a run that ends while this is read must not look ended with half its numbers
            status=job.status,
            device=job.device,
            video_keys=job.video_keys,
            total=len(job.frames),
            done=job.done,
            labelled=job.labelled,
            boxes=job.boxes,
            error=job.error,
        ),
    )


@router.get(
    "/api/auto-label",
    response_model=AutoLabelResponse,
    summary="Read the settings and the progress",
    description="标注期间反复调用即可看到进度。",
    responses=error_statuses(503),
)
def get_auto_label(state: StateDep, workspace: WorkspaceDep) -> AutoLabelResponse:
    return _response(state, workspace)


@router.post(
    "/api/auto-label/model",
    response_model=ReadModelResponse,
    summary="Read the classes of a model",
    description="文件不存在返回 MODEL_NOT_FOUND（404），不是能用的 YOLO26 检测模型（ONNX）返回 MODEL_INVALID（422）。",
    responses=error_statuses(404, 503),
)
def read_model(state: StateDep, body: ReadModelRequest) -> ReadModelResponse:
    # A POST although it only reads: with a GET, any web page could make this computer open network paths
    path, classes = state.auto_label.model_classes(body.model_path)
    return ReadModelResponse(model_path=str(path), classes=classes)


@router.post(
    "/api/auto-label",
    response_model=AutoLabelResponse,
    status_code=202,
    summary="Label the frames of some videos with a model",
    description=(
        "在后台标注所选视频里未标注和待确认的帧，立即返回；人标过或跳过的帧不动。标出的框要等人确认，确认前不进数据集。"
        "同一时间只能有一次，否则返回 AUTO_LABEL_BUSY（409）；没有需要标注的帧返回 AUTO_LABEL_EMPTY（422）。"
    ),
    responses=error_statuses(404, 409, 503),
)
def start_auto_label(state: StateDep, workspace: WorkspaceDep, body: StartAutoLabelRequest) -> AutoLabelResponse:
    job = state.auto_label.prepare(
        workspace, model=body.model_path, confidence=body.confidence, keys=body.video_keys, class_map=body.class_map
    )
    state.auto_label_worker.start(job)
    return _response(state, workspace)


@router.delete(
    "/api/auto-label",
    response_model=AutoLabelResponse,
    summary="Stop labelling",
    description="标完手上这一帧就停，已标出的保留。没有在标注时什么也不做。",
    responses=error_statuses(503),
)
def stop_auto_label(state: StateDep, workspace: WorkspaceDep) -> AutoLabelResponse:
    state.auto_label_worker.cancel(workspace)
    return _response(state, workspace)


@router.post(
    "/api/videos/{key}/frames/{index}/detect",
    response_model=DetectFrameResponse,
    summary="Detect the objects in one frame with a model",
    description=(
        "用模型检测这一帧，返回找到的框，不写标注文件：页面拿它替换这一帧的标注（成为待确认），再照常保存。"
        "class_map 里没有对应的类别按同名对上，一个也对不上返回 AUTO_LABEL_EMPTY（422）。"
        "模型加载后保留几分钟，逐帧使用不必每次等加载；模型文件被重新导出时会重新加载。"
    ),
    responses=error_statuses(404, 422, 503),
)
def detect_frame(
    state: StateDep, workspace: WorkspaceDep, key: VideoKey, index: FrameIndex, body: DetectFrameRequest
) -> DetectFrameResponse:
    found = state.auto_label.detect_frame(
        workspace, key, index, model=body.model_path, confidence=body.confidence, class_map=body.class_map
    )
    return DetectFrameResponse(
        model_path=str(found.model_path), device=found.device, boxes=[BoxItem(**asdict(box)) for box in found.boxes]
    )


@router.post(
    "/api/videos/{key}/suggestions/confirm",
    response_model=SuggestionsResponse,
    summary="Accept every suggestion of a video",
    description="把这个视频里全部待确认的帧原样变成已标注。",
    responses=error_statuses(404, 409, 503),
)
def confirm_suggestions(state: StateDep, workspace: WorkspaceDep, key: VideoKey) -> SuggestionsResponse:
    return SuggestionsResponse(frames=state.auto_label.confirm(workspace, key))


@router.delete(
    "/api/videos/{key}/suggestions",
    response_model=SuggestionsResponse,
    summary="Throw away the suggestions of a video",
    description="全部待确认的帧变回未标注；人标过的不受影响。",
    responses=error_statuses(404, 503),
)
def clear_suggestions(state: StateDep, workspace: WorkspaceDep, key: VideoKey) -> SuggestionsResponse:
    return SuggestionsResponse(frames=state.auto_label.clear(workspace, key))
