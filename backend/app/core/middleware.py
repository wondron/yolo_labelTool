from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config.settings import Settings

TRACE_HEADER = "X-Trace-Id"
_TRACE_HEADER_KEY = TRACE_HEADER.lower().encode("latin-1")
# Client-supplied ids end up in headers and logs: keep them short and inert.
_TRACE_ID_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")


def _clean_trace_id(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if _TRACE_ID_RE.fullmatch(text) else None


def get_trace_id(request: Request) -> str:
    """The request's trace id (set by TraceIdMiddleware, else created on first use)."""
    trace_id = getattr(request.state, "trace_id", None)
    if not trace_id:
        trace_id = str(uuid.uuid4())
        request.state.trace_id = trace_id
    return trace_id


class TraceIdMiddleware:
    """One trace id per request: from the X-Trace-Id header if valid, else generated.

    Stored in request.state.trace_id (error envelopes, logs) and echoed in the
    X-Trace-Id response header.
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
    """Innermost first: each add_middleware wraps the ones added before it."""
    # Inside CORS, so 500s from unexpected exceptions still carry the CORS headers.
    # Imported here: app.core.exceptions imports this module.
    from app.core.exceptions import UnhandledErrorMiddleware

    app.add_middleware(UnhandledErrorMiddleware)
    # An explicit list, never "*": there is no login, so any web page the user visits could
    # otherwise read and change the annotations through their browser.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors.origins),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[TRACE_HEADER],
    )
    app.add_middleware(TraceIdMiddleware)
