"""Label classes: classes.txt in the save directory."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from app.api.deps import StateDep, WorkspaceDep
from app.schemas.classes import ClassItem, ClassListResponse, ClassNameRequest, ClassUsageResponse
from app.schemas.common import error_statuses

router = APIRouter(prefix="/api/classes", tags=["classes"])

ClassId = Annotated[int, Path(ge=0, description="YOLO 类别编号")]


def _response(names: list[str]) -> ClassListResponse:
    return ClassListResponse(classes=[ClassItem(id=index, name=name) for index, name in enumerate(names)])


@router.get("", response_model=ClassListResponse, summary="List classes", responses=error_statuses(409, 503))
def list_classes(state: StateDep, workspace: WorkspaceDep) -> ClassListResponse:
    return _response(state.classes.list(workspace))


@router.get(
    "/usage",
    response_model=ClassUsageResponse,
    summary="Count boxes per class",
    description="读取全部标注文件统计，帧很多时需要几秒。自动标注的待确认框不算在内。",
    responses=error_statuses(409, 503),
)
def class_usage(state: StateDep, workspace: WorkspaceDep) -> ClassUsageResponse:
    return ClassUsageResponse(boxes=dict(state.labels.class_usage(workspace)))


@router.post(
    "",
    response_model=ClassListResponse,
    status_code=201,
    summary="Add a class",
    description="加在最后，编号是当前最大编号加一。名称已存在（不分大小写）返回 CLASS_NAME_EXISTS（409）。",
    responses=error_statuses(409, 503),
)
def add_class(state: StateDep, workspace: WorkspaceDep, body: ClassNameRequest) -> ClassListResponse:
    return _response(state.classes.add(workspace, body.name))


@router.patch(
    "/{class_id}",
    response_model=ClassListResponse,
    summary="Rename a class",
    description="编号不变，已有标注跟着显示新名称。",
    responses=error_statuses(404, 409, 503),
)
def rename_class(
    state: StateDep, workspace: WorkspaceDep, class_id: ClassId, body: ClassNameRequest
) -> ClassListResponse:
    return _response(state.classes.rename(workspace, class_id, body.name))


@router.delete(
    "/{class_id}",
    response_model=ClassListResponse,
    summary="Delete the last class",
    description=(
        "只能删除最后一个、而且没有标注框（含自动标注的待确认框）使用的类别，否则返回 CLASS_IN_USE（409）："
        "标注文件里存的是编号，删掉中间的会让后面的全部错位。"
    ),
    responses=error_statuses(404, 409, 503),
)
def delete_class(state: StateDep, workspace: WorkspaceDep, class_id: ClassId) -> ClassListResponse:
    with workspace.lock:  # no box may start using the class between the count and the removal
        used = state.labels.class_usage(workspace)[class_id]
        suggested = state.labels.suggested_usage(workspace)[class_id]
        names = state.classes.remove_last(workspace, class_id, used, suggested)
        state.auto_label.forget_class(workspace, class_id)
        return _response(names)
