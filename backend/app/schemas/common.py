"""所有接口共用的通信约定（pydantic v2）。

- 每个 JSON 正文都有 ``ok``。
- 每个响应都在 ``X-Trace-Id`` 头中带有它的 trace id。
- 失败为 ErrorResponse（只由 app.core.exceptions 构造）。
- 时间戳为 UTC 的 ISO 8601；时长单位为秒。
"""

from typing import Any

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    ok: bool = False
    error: str
    detail: str
    trace_id: str
    errors: list[dict[str, Any]] | None = None  # 字段级列表，仅 VALIDATION_ERROR


# OpenAPI：任何接口都可能返回的错误状态，全部为 ErrorResponse。
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (422, 500)
}


def error_statuses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """一个接口额外错误状态的 OpenAPI `responses`。"""
    return {status: {"model": ErrorResponse} for status in statuses}
