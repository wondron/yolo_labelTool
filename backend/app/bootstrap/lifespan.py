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
            # 两者都在两帧之间停下；页面之后可以继续抽帧
            await run_in_threadpool(runtime.worker.stop)
            await run_in_threadpool(runtime.auto_label_worker.stop)
            await run_in_threadpool(runtime.auto_label.close)  # 为单帧保留的模型
            await run_in_threadpool(runtime.label_check_worker.stop)
            await run_in_threadpool(runtime.video_detect.stop)
            # 抬起手指，记录尚未结束的内容，释放设备，写入剩余部分
            await run_in_threadpool(runtime.whack.close)
            logger.info("stopped")

    return lifespan
