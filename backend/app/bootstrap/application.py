from __future__ import annotations

from fastapi import FastAPI

from app.api.router import router
from app.bootstrap.lifespan import create_lifespan
from app.core.config.settings import Settings
from app.core.exceptions import register_exception_handlers
from app.core.middleware import register_middlewares


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(
        title=settings.application.service_name,
        version=settings.application.version,
        lifespan=create_lifespan(settings),
    )
    register_middlewares(app, settings)
    app.include_router(router)
    register_exception_handlers(app)
    return app
