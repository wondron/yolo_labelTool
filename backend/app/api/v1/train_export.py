"""训练与导出 ONNX: /api/train-export."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import StateDep, WorkspaceDep
from app.bootstrap.state import ApplicationState
from app.repositories.workspace import Workspace
from app.schemas.common import error_statuses
from app.schemas.train_export import (
    ApplyDefaultOnnxRequest,
    ApplyDefaultOnnxResponse,
    StartExportRequest,
    StartTrainRequest,
    TrainExportDefaultsItem,
    TrainExportJobItem,
    TrainExportJobResponse,
    TrainExportStatusResponse,
)
from app.services.train_export import ApplyDefaultOnnxResult, TrainExportDefaults, TrainExportJob

router = APIRouter(tags=["train-export"])


def _defaults_item(defaults: TrainExportDefaults) -> TrainExportDefaultsItem:
    return TrainExportDefaultsItem(
        default_data_path=defaults.default_data_path,
        default_project=defaults.default_project,
        default_pretrained_weights=defaults.default_pretrained_weights,
        default_model_path=defaults.default_model_path,
    )


def _job_item(job: TrainExportJob | None) -> TrainExportJobItem | None:
    if job is None:
        return None
    return TrainExportJobItem(
        id=job.id,
        kind=job.kind,
        status=job.status,
        current_epoch=job.current_epoch,
        total_epochs=job.total_epochs,
        metrics_note=job.metrics_note,
        error=job.error,
        data_path=job.data_path,
        run_dir=job.run_dir,
        best_pt_path=job.best_pt_path,
        last_pt_path=job.last_pt_path,
        onnx_path=job.onnx_path,
        used_weights_path=job.used_weights_path,
        log_tail=list(job.log_tail),
        log_line_count=job.log_line_count,
        log_truncated=job.log_truncated,
    )


def _status_response(state: ApplicationState, workspace: Workspace, *, since_line: int = 0) -> TrainExportStatusResponse:
    defaults = state.train_export.get_defaults(workspace.root)
    job = state.train_export.get_job(since_line=since_line, workspace_root=workspace.root)
    return TrainExportStatusResponse(defaults=_defaults_item(defaults), job=_job_item(job))


def _job_response(job: TrainExportJob | None) -> TrainExportJobResponse:
    return TrainExportJobResponse(job=_job_item(job))


@router.get(
    "/api/train-export",
    response_model=TrainExportStatusResponse,
    summary="Read train/export defaults and the latest job",
    description="轮询进度与日志；since_line 只影响 job 内日志增量。无保存位置时 503 WORKSPACE_UNAVAILABLE。",
    responses=error_statuses(503),
)
def get_train_export(
    state: StateDep,
    workspace: WorkspaceDep,
    since_line: int = Query(0, ge=0, description="只返回该行号之后的日志"),
) -> TrainExportStatusResponse:
    return _status_response(state, workspace, since_line=since_line)


@router.post(
    "/api/train-export/train",
    response_model=TrainExportJobResponse,
    status_code=202,
    summary="Start a YOLO26 training job",
    description="立即返回；强制覆盖 runs/train。同一时刻只能有一个训练或导出任务，否则 409 TRAIN_EXPORT_BUSY。",
    responses=error_statuses(404, 409, 422, 503),
)
def start_train(state: StateDep, workspace: WorkspaceDep, body: StartTrainRequest) -> TrainExportJobResponse:
    job = state.train_export.start_train(
        data=body.data,
        epochs=body.epochs,
        device=body.device,
        model=body.model,
        imgsz=body.imgsz,
        batch=body.batch,
        project=body.project,
        name=body.name,
        exist_ok=body.exist_ok,
        workspace_root=workspace.root,
    )
    return _job_response(job)


@router.post(
    "/api/train-export/export",
    response_model=TrainExportJobResponse,
    status_code=202,
    summary="Start an ONNX export job",
    description="立即返回；缺省只用 runs/train/weights/best.pt。同一时刻只能有一个训练或导出任务。",
    responses=error_statuses(404, 409, 422, 503),
)
def start_export(state: StateDep, workspace: WorkspaceDep, body: StartExportRequest) -> TrainExportJobResponse:
    job = state.train_export.start_export(
        model=body.model,
        imgsz=body.imgsz,
        simplify=body.simplify,
        workspace_root=workspace.root,
    )
    return _job_response(job)


@router.delete(
    "/api/train-export",
    response_model=TrainExportJobResponse,
    summary="Cancel the active train/export job",
    description="无活动任务时 no-op，仍返回最近一次 job（可为 null）。不保证清理 runs/。",
    responses=error_statuses(503),
)
def cancel_train_export(state: StateDep, workspace: WorkspaceDep) -> TrainExportJobResponse:
    return _job_response(state.train_export.cancel())


@router.post(
    "/api/train-export/default-onnx",
    response_model=ApplyDefaultOnnxResponse,
    summary="Overwrite the repo default ONNX model",
    description=(
        "同步短请求：先备份已有 yolo26.onnx 为 yolo26.onnx.bak，再覆盖。"
        "自动标注 loading/running 时返回 AUTO_LABEL_BUSY（409）。"
    ),
    responses=error_statuses(404, 409, 422, 503),
)
def apply_default_onnx(
    state: StateDep, workspace: WorkspaceDep, body: ApplyDefaultOnnxRequest
) -> ApplyDefaultOnnxResponse:
    def set_workspace_model_path(path: str) -> None:
        state.auto_label.set_model_path(workspace, path)

    def get_workspace_model_path() -> str | None:
        return state.auto_label.choices(workspace).model_path

    result: ApplyDefaultOnnxResult = state.train_export.apply_default_onnx(
        body.onnx_path,
        update_workspace_model_path=body.update_workspace_model_path,
        set_workspace_model_path=set_workspace_model_path if body.update_workspace_model_path else None,
        get_workspace_model_path=None if body.update_workspace_model_path else get_workspace_model_path,
        workspace_root=workspace.root,
    )
    return ApplyDefaultOnnxResponse(
        default_model_path=result.default_model_path,
        backup_path=result.backup_path,
        workspace_model_path=result.workspace_model_path,
    )