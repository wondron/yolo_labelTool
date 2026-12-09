"""各路由共用的参数。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Path

from app.bootstrap.state import ApplicationState, get_application_state
from app.repositories.workspace import Workspace

StateDep = Annotated[ApplicationState, Depends(get_application_state)]


def _current_workspace(state: StateDep) -> Workspace:
    """当前使用的保存位置，整个请求期间固定不变；没有保存位置时为 WORKSPACE_UNAVAILABLE (503)。"""
    return state.workspaces.require()


WorkspaceDep = Annotated[Workspace, Depends(_current_workspace)]

# 这个 key 会成为文件路径的一部分：只允许字母（任何文字）、数字、_ 和 -，因此绝不会是分隔符或 ..
VideoKey = Annotated[str, Path(pattern=r"^[\w-]{1,60}$", description="视频的标识（key）")]
FrameIndex = Annotated[int, Path(ge=0, le=99_999_999, description="帧号")]
