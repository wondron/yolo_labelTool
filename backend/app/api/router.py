from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from app.api.v1.auto_label import router as auto_label_router
from app.api.v1.classes import router as classes_router
from app.api.v1.dataset import router as dataset_router
from app.api.v1.frames import router as frames_router
from app.api.v1.health import router as health_router
from app.api.v1.label_check import router as label_check_router
from app.api.v1.train_export import router as train_export_router
from app.api.v1.video_detect import router as video_detect_router
from app.api.v1.videos import router as videos_router
from app.api.v1.whack import router as whack_router
from app.api.v1.whack_replay import router as whack_replay_router
from app.api.v1.workspace import router as workspace_router
from app.schemas.common import ERROR_RESPONSES

router = APIRouter()

for sub_router in (
    health_router,
    workspace_router,
    classes_router,
    videos_router,
    frames_router,
    auto_label_router,
    label_check_router,
    dataset_router,
    train_export_router,
    video_detect_router,
    whack_router,
    whack_replay_router,
):
    router.include_router(sub_router, responses=ERROR_RESPONSES)


@router.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/docs")