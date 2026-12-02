"""Parameters shared by the routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Path

from app.bootstrap.state import ApplicationState, get_application_state
from app.repositories.workspace import Workspace

StateDep = Annotated[ApplicationState, Depends(get_application_state)]


def _current_workspace(state: StateDep) -> Workspace:
    """The save directory in use, fixed for the whole request; WORKSPACE_UNAVAILABLE (503) without one."""
    return state.workspaces.require()


WorkspaceDep = Annotated[Workspace, Depends(_current_workspace)]

# The key becomes part of file paths: letters (any script), digits, _ and - only, so never a separator or ..
VideoKey = Annotated[str, Path(pattern=r"^[\w-]{1,60}$", description="视频的标识（key）")]
FrameIndex = Annotated[int, Path(ge=0, le=99_999_999, description="帧号")]
