"""The save directory: where frames, labels and the dataset files are written."""

from __future__ import annotations

import shutil

from fastapi import APIRouter

from app.api.deps import StateDep
from app.bootstrap.state import ApplicationState
from app.core.config.constant import INTERVAL_MAX_SECONDS, INTERVAL_MIN_SECONDS
from app.schemas.workspace import ChooseWorkspaceRequest, VideoLimits, WorkspaceResponse

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


def _response(state: ApplicationState) -> WorkspaceResponse:
    video, workspaces = state.settings.video, state.workspaces
    return WorkspaceResponse(
        path=str(workspaces.path),
        available=workspaces.available,
        problem=workspaces.problem,
        free_bytes=shutil.disk_usage(workspaces.path).free if workspaces.available else None,
        limits=VideoLimits(
            extensions=list(video.extensions),
            max_video_bytes=video.max_video_bytes,
            max_frames_per_video=video.max_frames_per_video,
            default_interval_seconds=video.default_interval_seconds,
            min_interval_seconds=INTERVAL_MIN_SECONDS,
            max_interval_seconds=INTERVAL_MAX_SECONDS,
        ),
    )


@router.get("", response_model=WorkspaceResponse, summary="Read the save directory and upload limits")
def get_workspace(state: StateDep) -> WorkspaceResponse:
    return _response(state)


@router.put(
    "",
    response_model=WorkspaceResponse,
    summary="Use another save directory",
    description=(
        "切换保存位置，目录不存在会新建，重启后继续使用。原目录里的内容不会移动或删除，切回去还在。"
        "不能用时返回 WORKSPACE_INVALID（422），仍使用原来的目录。"
    ),
)
def choose_workspace(state: StateDep, body: ChooseWorkspaceRequest) -> WorkspaceResponse:
    state.workspaces.choose(body.path)
    return _response(state)
