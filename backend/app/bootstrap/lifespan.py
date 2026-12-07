from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.bootstrap.state import build_state
from app.core.config.settings import Settings
from app.core.observability.logging import setup_logger

logger = logging.getLogger("lifespan")


def create_lifespan(settings: Settings):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logger(settings.logging)
        runtime = build_state(settings)
        runtime.workspaces.open_saved()
        runtime.worker.start()
        app.state.runtime = runtime
        logger.info("started | save directory=%s", runtime.workspaces.path)
        try:
            yield
        finally:
            # Both stop between two frames; the page offers to continue an extraction later
            await run_in_threadpool(runtime.worker.stop)
            await run_in_threadpool(runtime.auto_label_worker.stop)
            await run_in_threadpool(runtime.auto_label.close)  # the model kept for single frames
            await run_in_threadpool(runtime.video_detect.stop)
            # Lifts the finger, records what is open, lets go of the device, writes the rest
            await run_in_threadpool(runtime.whack.close)
            logger.info("stopped")

    return lifespan
