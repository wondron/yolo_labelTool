"""Wire conventions shared by every endpoint (pydantic v2).

- Every JSON body has ``ok``.
- Every response carries its trace id in the ``X-Trace-Id`` header.
- Failures are ErrorResponse (built by app.core.exceptions only).
- Timestamps are ISO 8601 in UTC; durations are seconds.
"""

from typing import Any

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    ok: bool = False
    error: str
    detail: str
    trace_id: str
    errors: list[dict[str, Any]] | None = None  # field-level list, VALIDATION_ERROR only


# OpenAPI: the error statuses any endpoint may answer with, all as ErrorResponse.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (422, 500)
}


def error_statuses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses` for the extra error statuses of one endpoint."""
    return {status: {"model": ErrorResponse} for status in statuses}
