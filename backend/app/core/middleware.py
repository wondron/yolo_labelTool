from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config.settings import Settings

TRACE_HEADER = "X-Trace-Id"
_TRACE_HEADER_KEY = TRACE_HEADER.lower().encode("latin-1")
# 客户端提供的 id 会进入响应头和日志：保持它们简短且无害。
_TRACE_ID_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")


def _clean_trace_id(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if _TRACE_ID_RE.fullmatch(text) else None


def get_trace_id(request: Request) -> str:
    """请求的 trace id（由 TraceIdMiddleware 设置，否则在首次使用时创建）。"""
    trace_id = getattr(request.state, "trace_id", None)
    if not trace_id:
        trace_id = str(uuid.uuid4())
        request.state.trace_id = trace_id
    return trace_id


class TraceIdMiddleware:
    """每个请求一个 trace id：X-Trace-Id 头有效时取自它，否则生成。

    存放在 request.state.trace_id（错误信封、日志）中，并在
    X-Trace-Id 响应头中回传。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(_TRACE_HEADER_KEY, b"").decode("latin-1")
        state = scope.setdefault("state", {})
        state["trace_id"] = _clean_trace_id(incoming) or str(uuid.uuid4())

        async def send_with_trace_id(message: dict) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                if not any(key.lower() == _TRACE_HEADER_KEY for key, _ in headers):
                    headers.append((_TRACE_HEADER_KEY, str(state.get("trace_id", "")).encode("latin-1")))
                    message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_trace_id)


def register_middlewares(app: FastAPI, settings: Settings) -> None:
    """最内层在前：每次 add_middleware 都会包裹之前加入的那些。"""
    # 位于 CORS 之内，这样意外异常产生的 500 仍然带有 CORS 头。
    # 在这里导入：app.core.exceptions 会导入本模块。
    from app.core.exceptions import UnhandledErrorMiddleware

    app.add_middleware(UnhandledErrorMiddleware)
    # 显式列表，绝不用 "*"：没有登录，否则用户访问的任何网页都可能
    # 通过其浏览器读取和修改标注。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors.origins),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[TRACE_HEADER],
    )
    app.add_middleware(TraceIdMiddleware)
