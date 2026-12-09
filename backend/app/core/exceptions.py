"""每个失败都以同一个信封离开 API：

    {"ok": false, "error": "<CODE>", "detail": "<message>", "trace_id": "<id>"}

请求校验失败时另加 "errors"（字段级列表）。接口抛出
app.core.errors.AppError；没有任何地方手工构造错误 JSON。

客户端看到的与日志保留的（app.core.errors.client_detail）：
内部错误码和意外异常得到固定的公开消息；它们的 detail 和
原因链在这里记录一次，并带上 trace id。
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import AppError, client_detail, code_for_status, internal_error, is_internal, storage_error
from app.core.middleware import TRACE_HEADER, get_trace_id
from app.schemas.common import ErrorResponse

logger = logging.getLogger("api.errors")


def error_response(
    request: Request,
    code: str,
    detail: str,
    status_code: int,
    *,
    errors: list[Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    trace_id = get_trace_id(request)
    body = ErrorResponse(error=code, detail=detail, trace_id=trace_id, errors=errors)
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(exclude_none=True),
        headers={**(headers or {}), TRACE_HEADER: trace_id},
    )


def _location(entry: Mapping[str, Any]) -> str:
    return ".".join(str(part) for part in entry.get("loc") or () if part != "body")


def app_error_response(request: Request, exc: AppError) -> JSONResponse:
    trace_id = get_trace_id(request)
    if is_internal(exc):
        # 客户端得到公开文字：detail 及其原因链只存在于这里。
        logger.error("%s %s -> %d %s: %s | trace_id=%s", request.method, request.url.path,
                     exc.http_status, exc.code, exc.detail, trace_id, exc_info=exc)
    else:
        logger.info("%s %s -> %d %s: %s | trace_id=%s", request.method, request.url.path,
                    exc.http_status, exc.code, exc.detail, trace_id)
    return error_response(request, exc.code, client_detail(exc), exc.http_status)


def unexpected_error_response(request: Request, exc: BaseException) -> JSONResponse:
    # detail 留在日志中（带 trace id）；客户端得到通用消息。
    logger.error("unhandled error %s %s | trace_id=%s", request.method, request.url.path,
                 get_trace_id(request), exc_info=exc)
    generic = internal_error("unhandled exception")
    return error_response(request, generic.code, client_detail(generic), generic.http_status)


class UnhandledErrorMiddleware:
    """意外异常 -> INTERNAL_ERROR 信封，在 CORS 中间件内部产生。

    Starlette 在 ServerErrorMiddleware 中运行 `Exception` 处理器，而它包裹着其他所有
    中间件，因此那些 500 到达浏览器时会没有 CORS 头（显示为 CORS
    失败而不是错误正文）。register_middlewares 把这个中间件加在最内层。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_tracking(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_tracking)
        except Exception as exc:
            if started:  # 响应的一部分已经发出；无法再替换它
                raise
            await unexpected_error_response(Request(scope), exc)(scope, receive, send)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return app_error_response(request, exc)

    @app.exception_handler(OSError)
    async def handle_os_error(request: Request, exc: OSError) -> JSONResponse:
        # 磁盘已满、没有权限、盘被拔出：使用页面的人可以据此处理原因
        logger.error("%s %s file error | trace_id=%s", request.method, request.url.path,
                     get_trace_id(request), exc_info=exc)
        failure = storage_error(exc)
        return error_response(request, failure.code, failure.detail, failure.http_status)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return error_response(request, code_for_status(exc.status_code), detail, exc.status_code,
                              headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # 模型校验器的 ValueError 位于 ctx.error 中，本身不能序列化为 JSON
        errors = jsonable_encoder(exc.errors(), custom_encoder={ValueError: str})
        summary = "; ".join(
            f"{_location(e)}: {e.get('msg')}" if _location(e) else str(e.get("msg")) for e in errors
        ) or "invalid request"
        return error_response(request, "VALIDATION_ERROR", summary, 422, errors=errors)
