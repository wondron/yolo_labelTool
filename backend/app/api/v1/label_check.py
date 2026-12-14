"""标注质检：用模型把已标注的帧再推理一遍，列出和标注对不上的帧；每一处可以在这里按模型的改、说不改，或到
标注工作台去改。"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import FrameIndex, StateDep, VideoKey, WorkspaceDep
from app.bootstrap.state import ApplicationState
from app.core import errors
from app.core.enums import LabelDifference
from app.repositories.workspace import Workspace
from app.schemas.common import error_statuses
from app.schemas.frames import BoxItem
from app.schemas.label_check import (
    ChangeLabelCheckFrameRequest,
    LabelCheckChoicesItem,
    LabelCheckClassItem,
    LabelCheckDifferenceItem,
    LabelCheckFrameItem,
    LabelCheckFrameResponse,
    LabelCheckFramesResponse,
    LabelCheckJobItem,
    LabelCheckResponse,
    StartLabelCheckRequest,
)
from app.services.label_check import FrameResult, LabelCheckJob

router = APIRouter(tags=["label-check"])


def _job_item(job: LabelCheckJob) -> LabelCheckJobItem:
    return LabelCheckJobItem(
        # 先读：读取期间结束的一次检查，不能看起来已经结束却只带着一半的数字
        status=job.status,
        device=job.device,
        model_path=str(job.model_path),
        confidence=job.confidence,
        iou=job.iou,
        video_keys=job.video_keys,
        total=len(job.frames),
        done=job.done,
        differing=len(job.results),
        open=job.open_frames(),
        unreadable=job.unreadable,
        boxes=job.boxes,
        skipped_class_ids=list(job.skipped_class_ids),
        skipped_boxes=job.skipped_boxes,
        counts=job.counts(),
        classes=[LabelCheckClassItem(class_id=class_id, **asdict(tally))
                 for class_id, tally in sorted(dict(job.classes).items())],
        error=job.error,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def _frame_item(result: FrameResult) -> LabelCheckFrameItem:
    return LabelCheckFrameItem(
        video_key=result.key, index=result.index, score=result.score, changed=result.changed, gone=result.gone,
        differences=[] if result.gone else [LabelCheckDifferenceItem(
            id=entry.id,
            state=entry.state,
            kind=entry.difference.kind,
            label=None if entry.difference.label is None else BoxItem(**asdict(entry.difference.label)),
            found=None if entry.difference.found is None else BoxItem(**asdict(entry.difference.found)),
            iou=entry.difference.iou,
        ) for entry in list(result.entries)],
    )


def _response(state: ApplicationState, workspace: Workspace) -> LabelCheckResponse:
    job = state.label_check_worker.job(workspace)
    return LabelCheckResponse(
        choices=LabelCheckChoicesItem(**asdict(state.label_check.choices(workspace))),
        job=None if job is None else _job_item(job),
    )


def _refuse_if_gpu_busy(state: ApplicationState) -> None:
    """别的任务正在用显卡做推理时不开始：两边会互相拖慢，打地鼠的点击还会因此变迟。（训练和它可以同时跑，
    和自动标注一样，只是都变慢。）"""
    if state.auto_label_worker.active_status() is not None:
        raise errors.auto_label_busy("自动标注正在进行，请等它完成或先停止")
    if state.video_detect.is_busy():
        raise errors.video_detect_busy("正在检测展示视频，请等它完成或先取消")
    if state.whack.holds_model:
        raise errors.whack_busy("打地鼠正连着设备、在用显卡：标注质检会拖慢它的点击，请先断开设备再检查")


@router.get(
    "/api/label-check",
    response_model=LabelCheckResponse,
    summary="Read the settings, the progress and the summary",
    description="检查期间反复调用即可看到进度；有差异的帧用 /api/label-check/frames 分页读。",
    responses=error_statuses(503),
)
def get_label_check(state: StateDep, workspace: WorkspaceDep) -> LabelCheckResponse:
    return _response(state, workspace)


@router.post(
    "/api/label-check",
    response_model=LabelCheckResponse,
    status_code=202,
    summary="Compare the labels of some videos with what a model finds",
    description=(
        "在后台用模型把所选视频里已标注的帧（没有框的负样本也算）再推理一遍，和标注对比，立即返回。检查本身不写任何"
        "标注文件。"
        "模型的类别按自动标注选过的对应、其余按同名对上；这里有而模型没有的类别不比。"
        "同一时间只能有一次，否则返回 LABEL_CHECK_BUSY（409）；自动标注、检测展示在进行或打地鼠连着设备时也返回 409。"
        "没有已标注的帧返回 LABEL_CHECK_EMPTY（422）。"
    ),
    responses=error_statuses(404, 409, 422, 503),
)
def start_label_check(state: StateDep, workspace: WorkspaceDep, body: StartLabelCheckRequest) -> LabelCheckResponse:
    _refuse_if_gpu_busy(state)
    job = state.label_check.prepare(
        workspace, model=body.model_path, confidence=body.confidence, iou=body.iou, keys=body.video_keys
    )
    state.label_check_worker.start(job)
    return _response(state, workspace)


@router.delete(
    "/api/label-check",
    response_model=LabelCheckResponse,
    summary="Stop checking",
    description="比完手上这一帧就停，已比出的结果保留。没有在检查时什么也不做。",
    responses=error_statuses(503),
)
def stop_label_check(state: StateDep, workspace: WorkspaceDep) -> LabelCheckResponse:
    state.label_check_worker.cancel(workspace)
    return _response(state, workspace)


@router.get(
    "/api/label-check/frames",
    response_model=LabelCheckFramesResponse,
    summary="List the frames that differ from the model, worst first",
    description=(
        "最近一次检查里和模型对不上的帧，差得多的在前（检查进行中也能读，读到的是已比出的）。"
        "kind、class_id 都给时，只要有一处差异同时符合的帧。还没有检查过时为空。"
        "顺序和这几项筛选看的是检查时比出来的差异：处理过的帧留在原来的位置；open_only 为 true 时只列还有差异没处理的。"
        "列出的帧里，标注在检查之后改过的会先拿模型当时找到的框重新比一遍；open 是比完之后还有差异没处理的帧数。"
    ),
    responses=error_statuses(422, 503),
)
def list_label_check_frames(
    state: StateDep,
    workspace: WorkspaceDep,
    kind: Annotated[LabelDifference | None, Query(description="只要有这种差异的帧")] = None,
    class_id: Annotated[int | None, Query(ge=0, description="只要差异涉及这个类别的帧（标注的框或模型的框是它）")] = None,
    video_key: Annotated[str | None, Query(max_length=100, description="只要这个视频的帧")] = None,
    open_only: Annotated[bool, Query(description="只要还有差异没处理的帧")] = False,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> LabelCheckFramesResponse:
    job = state.label_check_worker.job(workspace)
    if job is None:
        return LabelCheckFramesResponse(total=0, offset=offset, open=0, frames=[])
    total, page = state.label_check.frames(job, kind=kind, class_id=class_id, video_key=video_key,
                                           open_only=open_only, offset=offset, limit=limit)
    # 这一页的帧刚重新比过：之后再数还有几帧没处理，页面从标注工作台改完回来时这个数才是新的
    return LabelCheckFramesResponse(total=total, offset=offset, open=job.open_frames(),
                                    frames=[_frame_item(result) for result in page])


@router.post(
    "/api/label-check/frames/{key}/{index}",
    response_model=LabelCheckFrameResponse,
    summary="Deal with some differences of a frame: change its labels as the model says, keep them, or undo that",
    description=(
        "在结果页上处理一帧的几处差异，不用到标注工作台去。apply 和撤销 apply 会改这一帧的标注文件（labels/ 下的"
        " YOLO txt），之后拿模型当时找到的框和新的标注重新比，返回这一帧现在的样子。keep 只是记下「看过了，不改」，"
        "和检查的结果一样只在内存里。检查进行中也可以（已比出的帧）。"
        "这一帧不在最近一次检查的结果里返回 FRAME_NOT_FOUND（404）；它已经不是已标注的帧、指的那一处现在做不了"
        "这个动作（已经处理过，或标注在别处改了）返回 FRAME_CONFLICT（409），什么都不改。"
    ),
    responses=error_statuses(404, 409, 422, 500, 503),
)
def change_label_check_frame(
    state: StateDep, workspace: WorkspaceDep, key: VideoKey, index: FrameIndex, body: ChangeLabelCheckFrameRequest
) -> LabelCheckFrameResponse:
    job = state.label_check_worker.job(workspace)
    if job is None:
        raise errors.frame_not_found("还没有检查过（后端重启后结果就没有了）：请重新检查")
    try:
        result = state.label_check.act(job, key, index, body.action, body.differences)
    except OSError as exc:
        raise errors.storage_error(exc) from exc
    return LabelCheckFrameResponse(frame=_frame_item(result), job=_job_item(job))
