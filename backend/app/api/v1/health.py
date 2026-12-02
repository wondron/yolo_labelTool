from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import StateDep

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/ping")
def ping(state: StateDep) -> dict[str, Any]:
    """前端用它判断后端是否在线。"""
    return {"ok": True, "version": state.settings.application.version}
