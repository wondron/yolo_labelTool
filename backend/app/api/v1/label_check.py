"""标注质检：用模型把已标注的帧再推理一遍，列出和标注对不上的帧，供人去改。"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import StateDep, WorkspaceDep
from app.bootstrap.state import ApplicationState
from app.core import errors
from app.core.enums import LabelDifference
from app.repositories.workspace import Workspace
from app.schemas.common import error_statuses
from app.schemas.frames import BoxItem
from app.schemas.label_check import (
    LabelCheckChoicesItem,
    LabelCheckClassItem,
    LabelCheckDifferenceItem,
    LabelCheckFrameItem,
    LabelCheckFramesResponse,
    LabelCheckJobItem,
    LabelCheckResponse,
    StartLabelCheckRequest,
)
from app.services.label_check import LabelCheckJob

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
        "在后台用模型把所选视频里已标注的帧（没有框的负样本也算）再推理一遍，和标注对比，立即返回。不写任何标注文件。"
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
    ),
    responses=error_statuses(422, 503),
)
def list_label_check_frames(
    state: StateDep,
    workspace: WorkspaceDep,
    kind: Annotated[LabelDifference | None, Query(description="只要有这种差异的帧")] = None,
    class_id: Annotated[int | None, Query(ge=0, description="只要差异涉及这个类别的帧（标注的框或模型的框是它）")] = None,
    video_key: Annotated[str | None, Query(max_length=100, description="只要这个视频的帧")] = None,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> LabelCheckFramesResponse:
    job = state.label_check_worker.job(workspace)
    if job is None:
        return LabelCheckFramesResponse(total=0, offset=offset, frames=[])
    total, page = state.label_check.frames(job, kind=kind, class_id=class_id, video_key=video_key,
                                           offset=offset, limit=limit)
    return LabelCheckFramesResponse(total=total, offset=offset, frames=[
        LabelCheckFrameItem(
            video_key=result.key, index=result.index, score=result.score, changed=changed,
            differences=[LabelCheckDifferenceItem(
                kind=difference.kind,
                label=None if difference.label is None else BoxItem(**asdict(difference.label)),
                found=None if difference.found is None else BoxItem(**asdict(difference.found)),
                iou=difference.iou,
            ) for difference in result.differences],
        )
        for result, changed in page
    ])
