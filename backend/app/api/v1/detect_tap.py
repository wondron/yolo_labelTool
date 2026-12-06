"""检测并点击: /api/detect-tap."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.api.deps import StateDep
from app.bootstrap.state import ApplicationState
from app.core import errors
from app.schemas.common import error_statuses
from app.schemas.detect_tap import (
    DetectTapDefaultsItem,
    DetectTapDetectionItem,
    DetectTapDeviceItem,
    DetectTapJobItem,
    DetectTapJobResponse,
    DetectTapLastTapItem,
    DetectTapPreviewItem,
    DetectTapPreviewRequest,
    DetectTapPreviewResponse,
    DetectTapRunRequest,
    DetectTapStatusResponse,
)
from app.services.detect_tap import (
    DetectTapDevice,
    DetectTapJob,
    DetectTapPreview,
)

router = APIRouter(tags=["detect-tap"])


def _defaults_item(state: ApplicationState) -> DetectTapDefaultsItem:
    defaults = state.detect_tap.get_defaults()
    return DetectTapDefaultsItem(
        model_source=defaults.model_source,
        model_name=defaults.model_name,
        model_path=defaults.model_path,
        confidence=defaults.confidence,
        tap_interval_ms=defaults.tap_interval_ms,
        max_taps=defaults.max_taps,
        mode=defaults.mode,
    )


def _device_item(device: DetectTapDevice) -> DetectTapDeviceItem:
    return DetectTapDeviceItem(
        adb_available=device.adb_available,
        connected=device.connected,
        serial=device.serial,
        transport=device.transport,
        state=device.state,
        product=device.product,
        model=device.model,
        wm_size_width=device.wm_size_width,
        wm_size_height=device.wm_size_height,
        wm_density=device.wm_density,
        capture_width=device.capture_width,
        capture_height=device.capture_height,
        display_rotation=device.display_rotation,
    )


def _preview_item(preview: DetectTapPreview | None) -> DetectTapPreviewItem | None:
    if preview is None:
        return None
    return DetectTapPreviewItem(
        id=preview.id,
        created_at=preview.created_at,
        image_url=preview.image_url,
        media_type=preview.media_type,
        capture_width=preview.capture_width,
        capture_height=preview.capture_height,
        wm_size_width=preview.wm_size_width,
        wm_size_height=preview.wm_size_height,
        display_rotation=preview.display_rotation,
        coord_transform=preview.coord_transform,
        oriented_width=preview.oriented_width,
        oriented_height=preview.oriented_height,
        scale_x=preview.scale_x,
        scale_y=preview.scale_y,
        model_source=preview.model_source,
        model_name=preview.model_name,
        confidence=preview.confidence,
        detections=[
            DetectTapDetectionItem(
                class_id=d.class_id,
                class_name=d.class_name,
                confidence=d.confidence,
                x1=d.x1,
                y1=d.y1,
                x2=d.x2,
                y2=d.y2,
                center_x=d.center_x,
                center_y=d.center_y,
                tap_x=d.tap_x,
                tap_y=d.tap_y,
                selected=d.selected,
            )
            for d in preview.detections
        ],
    )


def _job_item(job: DetectTapJob | None) -> DetectTapJobItem | None:
    if job is None:
        return None
    last = None
    if job.last_tap is not None:
        last = DetectTapLastTapItem(
            class_id=job.last_tap.class_id,
            class_name=job.last_tap.class_name,
            tap_x=job.last_tap.tap_x,
            tap_y=job.last_tap.tap_y,
            confidence=job.last_tap.confidence,
        )
    return DetectTapJobItem(
        id=job.id,
        status=job.status,
        mode=job.mode,
        class_ids=list(job.class_ids),
        class_names=list(job.class_names),
        confidence=job.confidence,
        tap_interval_ms=job.tap_interval_ms,
        max_taps=job.max_taps,
        taps_done=job.taps_done,
        current_step=job.current_step,
        last_tap=last,
        model_source=job.model_source,
        model_name=job.model_name,
        preview_id=job.preview_id,
        device_serial=job.device_serial,
        error=job.error,
        log_tail=list(job.log_tail),
        log_line_count=job.log_line_count,
        log_truncated=job.log_truncated,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


@router.get(
    "/api/detect-tap",
    response_model=DetectTapStatusResponse,
    summary="Read detect-tap defaults, device, preview and job",
    description="不依赖 workspace；since_line 只影响 job 日志增量。",
)
def get_detect_tap(
    state: StateDep,
    since_line: int = Query(0, ge=0, description="只返回该行号之后的日志"),
) -> DetectTapStatusResponse:
    return DetectTapStatusResponse(
        defaults=_defaults_item(state),
        device=_device_item(state.detect_tap.get_device(refresh=True)),
        preview=_preview_item(state.detect_tap.get_preview()),
        job=_job_item(state.detect_tap.get_job(since_line=since_line)),
    )


@router.post(
    "/api/detect-tap/preview",
    response_model=DetectTapPreviewResponse,
    summary="Capture device screen and run ONNX detect",
    description="同步短请求；活动点击作业中返回 DETECT_TAP_BUSY。",
    responses=error_statuses(403, 404, 409, 422, 502, 503),
)
def post_detect_tap_preview(state: StateDep, body: DetectTapPreviewRequest) -> DetectTapPreviewResponse:
    preview, device = state.detect_tap.create_preview(
        confidence=body.confidence,
        model_path=body.model_path,
        class_ids=body.class_ids,
    )
    return DetectTapPreviewResponse(preview=_preview_item(preview), device=_device_item(device))  # type: ignore[arg-type]


@router.get(
    "/api/detect-tap/preview/image",
    summary="Download the latest preview JPEG",
    description="成功时返回图像字节，不是 JSON。",
    responses=error_statuses(404, 500),
    response_class=FileResponse,
)
def get_detect_tap_preview_image(state: StateDep) -> FileResponse:
    path, media_type = state.detect_tap.preview_image()
    try:
        return FileResponse(path, media_type=media_type)
    except OSError as exc:
        raise errors.storage_error(exc) from exc


@router.post(
    "/api/detect-tap/run",
    response_model=DetectTapJobResponse,
    status_code=202,
    summary="Start detect-and-tap job",
    description="仅用户触发；默认 mode=rescan。不接受客户端 tap 坐标。",
    responses=error_statuses(403, 404, 409, 422, 502, 503),
)
def post_detect_tap_run(state: StateDep, body: DetectTapRunRequest) -> DetectTapJobResponse:
    job = state.detect_tap.start(
        class_ids=body.class_ids,
        confidence=body.confidence,
        model_path=body.model_path,
        tap_interval_ms=body.tap_interval_ms,
        max_taps=body.max_taps,
        mode=body.mode,
        preview_id=body.preview_id,
    )
    return DetectTapJobResponse(job=_job_item(job))


@router.delete(
    "/api/detect-tap",
    response_model=DetectTapJobResponse,
    summary="Cancel the active detect-tap job",
    description="无活动任务时 no-op，仍返回最近一次 job（可为 null）。",
)
def delete_detect_tap(state: StateDep) -> DetectTapJobResponse:
    return DetectTapJobResponse(job=_job_item(state.detect_tap.cancel()))
