"""/api/detect-tap: device screencap ONNX detect + adb input tap."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config.constant import CONFIDENCE_MAX, CONFIDENCE_MIN
from app.core.enums import DetectTapMode, DetectTapStatus

TAP_INTERVAL_MS_MIN = 100
TAP_INTERVAL_MS_MAX = 10000
MAX_TAPS_MIN = 1
MAX_TAPS_MAX = 500


class DetectTapDefaultsItem(BaseModel):
    model_source: Literal["default"] = "default"
    model_name: str
    model_path: str
    confidence: float
    tap_interval_ms: int
    max_taps: int
    mode: Literal["rescan"] = "rescan"
    confidence_min: float = CONFIDENCE_MIN
    confidence_max: float = CONFIDENCE_MAX
    tap_interval_ms_min: int = TAP_INTERVAL_MS_MIN
    tap_interval_ms_max: int = TAP_INTERVAL_MS_MAX
    max_taps_min: int = MAX_TAPS_MIN
    max_taps_max: int = MAX_TAPS_MAX


class DetectTapDeviceItem(BaseModel):
    adb_available: bool
    connected: bool
    serial: str | None = None
    transport: Literal["usb", "tcp", "none"] = "none"
    state: str = "none"
    product: str | None = None
    model: str | None = None
    wm_size_width: int | None = None
    wm_size_height: int | None = None
    wm_density: int | None = None
    capture_width: int | None = None
    capture_height: int | None = None
    display_rotation: int | None = None


class DetectTapDetectionItem(BaseModel):
    class_id: int
    class_name: str
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float
    center_x: float
    center_y: float
    tap_x: int
    tap_y: int
    selected: bool = False


class DetectTapPreviewItem(BaseModel):
    id: str
    created_at: str
    image_url: str
    media_type: str
    capture_width: int
    capture_height: int
    wm_size_width: int
    wm_size_height: int
    display_rotation: int
    coord_transform: Literal["rot0", "rot90", "rot180", "rot270"]
    oriented_width: int
    oriented_height: int
    scale_x: float
    scale_y: float
    model_source: Literal["default", "custom"]
    model_name: str
    confidence: float
    detections: list[DetectTapDetectionItem]


class DetectTapLastTapItem(BaseModel):
    class_id: int
    class_name: str
    tap_x: int
    tap_y: int
    confidence: float


class DetectTapJobItem(BaseModel):
    id: str
    status: DetectTapStatus
    mode: DetectTapMode
    class_ids: list[int]
    class_names: list[str]
    confidence: float
    tap_interval_ms: int
    max_taps: int
    taps_done: int
    current_step: str
    last_tap: DetectTapLastTapItem | None = None
    model_source: Literal["default", "custom"]
    model_name: str
    preview_id: str | None = None
    device_serial: str | None = None
    error: str | None = None
    log_tail: list[str]
    log_line_count: int
    log_truncated: bool
    started_at: str | None = None
    finished_at: str | None = None


class DetectTapStatusResponse(BaseModel):
    ok: bool = True
    defaults: DetectTapDefaultsItem
    device: DetectTapDeviceItem
    preview: DetectTapPreviewItem | None = None
    job: DetectTapJobItem | None = None


class DetectTapPreviewResponse(BaseModel):
    ok: bool = True
    preview: DetectTapPreviewItem
    device: DetectTapDeviceItem


class DetectTapJobResponse(BaseModel):
    ok: bool = True
    job: DetectTapJobItem | None = None


class DetectTapPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence: float | None = Field(None, ge=CONFIDENCE_MIN, le=CONFIDENCE_MAX)
    model_path: str | None = Field(None, max_length=1000)
    class_ids: list[Annotated[int, Field(ge=0)]] | None = None


class DetectTapRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_ids: Annotated[list[Annotated[int, Field(ge=0)]], Field(min_length=1)]
    confidence: float | None = Field(None, ge=CONFIDENCE_MIN, le=CONFIDENCE_MAX)
    model_path: str | None = Field(None, max_length=1000)
    tap_interval_ms: int | None = Field(None, ge=TAP_INTERVAL_MS_MIN, le=TAP_INTERVAL_MS_MAX)
    max_taps: int | None = Field(None, ge=MAX_TAPS_MIN, le=MAX_TAPS_MAX)
    mode: DetectTapMode | None = None
    preview_id: str | None = Field(None, max_length=80)
