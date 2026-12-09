"""Every error code of the service, and the exception that carries one.

ERROR_CODES is the one registry: code -> HTTP status, and whether its detail may reach
the client. Raise AppError through the constructors below; app.core.exceptions renders
every failure as one envelope:

    {"ok": false, "error": "<CODE>", "detail": "<message>", "trace_id": "<id>"}

Detail policy: codes registered with a public message wrap internal failures. Clients get
the public message; the log keeps the detail and the cause, with the trace id. Every other
detail is written for the person using the page, in Chinese. Framework-free: any layer may
raise these.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ErrorSpec:
    http_status: int
    # Set for codes whose detail is internal: clients get this text instead of the detail.
    public_detail: str | None = None


ERROR_CODES: dict[str, ErrorSpec] = {
    # -- generic; these are also the codes of the framework's own HTTP errors
    "BAD_REQUEST": ErrorSpec(400),
    "NOT_FOUND": ErrorSpec(404),
    "METHOD_NOT_ALLOWED": ErrorSpec(405),
    "VALIDATION_ERROR": ErrorSpec(422),
    "INTERNAL_ERROR": ErrorSpec(500, "服务内部错误，请查看后端日志"),
    # -- the save directory
    "WORKSPACE_INVALID": ErrorSpec(422),
    "WORKSPACE_UNAVAILABLE": ErrorSpec(503),
    "STORAGE_ERROR": ErrorSpec(500),
    # -- uploads
    "EMPTY_FILE": ErrorSpec(400),
    "FILE_TOO_LARGE": ErrorSpec(413),
    "UNSUPPORTED_MEDIA_TYPE": ErrorSpec(415),
    "INSUFFICIENT_STORAGE": ErrorSpec(507),
    # -- label classes (classes.txt)
    "CLASS_NOT_FOUND": ErrorSpec(404),
    "CLASS_NAME_EXISTS": ErrorSpec(409),
    "CLASS_IN_USE": ErrorSpec(409),
    "CLASSES_FILE_INVALID": ErrorSpec(409),
    # -- videos
    "VIDEO_NOT_FOUND": ErrorSpec(404),
    "VIDEO_BUSY": ErrorSpec(409),
    "VIDEO_UNREADABLE": ErrorSpec(422),
    "TOO_MANY_FRAMES": ErrorSpec(422),
    # -- frames and their label files
    "FRAME_NOT_FOUND": ErrorSpec(404),
    "FRAME_CONFLICT": ErrorSpec(409),
    "LABEL_FILE_INVALID": ErrorSpec(409),
    # -- auto-labelling with a YOLO26 model
    "MODEL_NOT_FOUND": ErrorSpec(404),
    "MODEL_INVALID": ErrorSpec(422),
    "MODEL_RUNTIME_MISSING": ErrorSpec(503),
    "AUTO_LABEL_BUSY": ErrorSpec(409),
    "AUTO_LABEL_EMPTY": ErrorSpec(422),
    # -- dataset (data.yaml, train.txt, val.txt)
    "DATASET_EMPTY": ErrorSpec(422),
    "DATASET_FILE_EXISTS": ErrorSpec(409),
    # -- train / export (scripts via onnxgpu; see train-export contract)
    "TRAIN_EXPORT_BUSY": ErrorSpec(409),
    "DATA_YAML_NOT_FOUND": ErrorSpec(404),
    "WEIGHTS_NOT_FOUND": ErrorSpec(404),
    "TRAIN_ENV_UNAVAILABLE": ErrorSpec(503),
    "EXPORT_SIMPLIFY_UNAVAILABLE": ErrorSpec(422),
    "ONNX_INVALID": ErrorSpec(422),
    "PATH_NOT_ALLOWED": ErrorSpec(422),
    # -- video detect demo (ONNX overlay video; process-global)
    "VIDEO_DETECT_BUSY": ErrorSpec(409),
    "VIDEO_DETECT_SOURCE_NOT_FOUND": ErrorSpec(404),
    "VIDEO_DETECT_RESULT_NOT_FOUND": ErrorSpec(404),
    # -- whack-a-mole on an Android device (scrcpy video + touch)
    "ADB_NOT_FOUND": ErrorSpec(503),
    "DEVICE_NOT_FOUND": ErrorSpec(404),
    "DEVICE_UNAUTHORIZED": ErrorSpec(403),
    "DEVICE_OFFLINE": ErrorSpec(409),
    "SCRCPY_SERVER_NOT_FOUND": ErrorSpec(503),
    "SCRCPY_FAILED": ErrorSpec(502),
    "WHACK_BUSY": ErrorSpec(409),
    "WHACK_NOT_CONNECTED": ErrorSpec(409),
    "WHACK_HOLES_MISSING": ErrorSpec(422),
    "WHACK_CALIBRATION_EMPTY": ErrorSpec(422),
    "WHACK_CLIP_EMPTY": ErrorSpec(422),
    "WHACK_FLOW_NOT_FOUND": ErrorSpec(404),
    "WHACK_FLOW_MISFIT": ErrorSpec(409),
    "WHACK_STAKE_UNREADABLE": ErrorSpec(409),
    "KEYFRAME_NOT_FOUND": ErrorSpec(404),
    # -- its records taken out and brought back (数据管理)
    "WHACK_TRASH_NOT_FOUND": ErrorSpec(404),
    "WHACK_DATA_CONFLICT": ErrorSpec(409),
}


_UNREGISTERED = ERROR_CODES["INTERNAL_ERROR"].public_detail or "internal server error"


class AppError(Exception):
    """A failure with a stable code; http_status is the code's registered status."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        spec = ERROR_CODES.get(code)
        self.code = code
        self.detail = detail
        self.http_status = spec.http_status if spec else 500

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code!r}, {self.detail!r})"


def is_internal(exc: AppError) -> bool:
    """True when the detail must stay in the log (registered as internal, or not registered)."""
    spec = ERROR_CODES.get(exc.code)
    return spec is None or spec.public_detail is not None


def client_detail(exc: AppError) -> str:
    """The detail a client may see: an internal code's public message, otherwise the detail."""
    if not is_internal(exc):
        return exc.detail
    spec = ERROR_CODES.get(exc.code)
    return spec.public_detail if spec is not None and spec.public_detail else _UNREGISTERED


# -- generic ---------------------------------------------------------------------

def bad_request(detail: str) -> AppError:
    return AppError("BAD_REQUEST", detail)


def validation_error(detail: str) -> AppError:
    return AppError("VALIDATION_ERROR", detail)


def internal_error(detail: str) -> AppError:
    return AppError("INTERNAL_ERROR", detail)


# -- the save directory ----------------------------------------------------------

def workspace_invalid(detail: str) -> AppError:
    """The path the user gave cannot be used as the save directory."""
    return AppError("WORKSPACE_INVALID", detail)


def workspace_unavailable(detail: str) -> AppError:
    """No usable save directory right now (e.g. its drive is not connected)."""
    return AppError("WORKSPACE_UNAVAILABLE", detail)


def storage_error(exc: OSError) -> AppError:
    """A file operation failed: full disk, no permission, drive gone. The reason is the system's own text."""
    return AppError("STORAGE_ERROR", f"读写保存目录失败：{exc.strerror or type(exc).__name__}")


# -- uploads ---------------------------------------------------------------------

def empty_file(detail: str) -> AppError:
    return AppError("EMPTY_FILE", detail)


def file_too_large(detail: str) -> AppError:
    return AppError("FILE_TOO_LARGE", detail)


def unsupported_media_type(detail: str) -> AppError:
    return AppError("UNSUPPORTED_MEDIA_TYPE", detail)


def insufficient_storage(detail: str) -> AppError:
    return AppError("INSUFFICIENT_STORAGE", detail)


# -- label classes ---------------------------------------------------------------

def class_not_found(detail: str) -> AppError:
    return AppError("CLASS_NOT_FOUND", detail)


def class_name_exists(detail: str) -> AppError:
    return AppError("CLASS_NAME_EXISTS", detail)


def class_in_use(detail: str) -> AppError:
    """Delete refused: it would shift the ids of other classes, or boxes still use it."""
    return AppError("CLASS_IN_USE", detail)


def classes_file_invalid(detail: str) -> AppError:
    """classes.txt was edited by hand into something that cannot be read."""
    return AppError("CLASSES_FILE_INVALID", detail)


# -- videos ----------------------------------------------------------------------

def video_not_found(detail: str) -> AppError:
    return AppError("VIDEO_NOT_FOUND", detail)


def video_busy(detail: str) -> AppError:
    """Frames are being extracted into this video, so it cannot be changed right now."""
    return AppError("VIDEO_BUSY", detail)


def video_unreadable(detail: str) -> AppError:
    return AppError("VIDEO_UNREADABLE", detail)


def too_many_frames(detail: str) -> AppError:
    return AppError("TOO_MANY_FRAMES", detail)


# -- frames ----------------------------------------------------------------------

def frame_not_found(detail: str) -> AppError:
    return AppError("FRAME_NOT_FOUND", detail)


def frame_conflict(detail: str) -> AppError:
    """The label file changed after this client loaded it (another tab, another tool)."""
    return AppError("FRAME_CONFLICT", detail)


def label_file_invalid(detail: str) -> AppError:
    """A label file holds something other than `class cx cy w h` lines; saving would lose it."""
    return AppError("LABEL_FILE_INVALID", detail)


# -- auto-labelling --------------------------------------------------------------

def model_not_found(detail: str) -> AppError:
    return AppError("MODEL_NOT_FOUND", detail)


def model_invalid(detail: str) -> AppError:
    """The file is there but cannot be used: not ONNX, damaged, or not a detection model."""
    return AppError("MODEL_INVALID", detail)


def model_runtime_missing(detail: str) -> AppError:
    """onnxruntime is not installed; everything but auto-labelling works without it."""
    return AppError("MODEL_RUNTIME_MISSING", detail)


def auto_label_busy(detail: str) -> AppError:
    return AppError("AUTO_LABEL_BUSY", detail)


def auto_label_empty(detail: str) -> AppError:
    """Nothing to do: no frame left to label, or no class to look for."""
    return AppError("AUTO_LABEL_EMPTY", detail)


# -- dataset ---------------------------------------------------------------------

def dataset_empty(detail: str) -> AppError:
    """Nothing to train on, or too little to split."""
    return AppError("DATASET_EMPTY", detail)


def dataset_file_exists(detail: str) -> AppError:
    """data.yaml exists and was not written by this tool."""
    return AppError("DATASET_FILE_EXISTS", detail)


def train_export_busy(detail: str) -> AppError:
    return AppError("TRAIN_EXPORT_BUSY", detail)


def data_yaml_not_found(detail: str) -> AppError:
    return AppError("DATA_YAML_NOT_FOUND", detail)


def weights_not_found(detail: str) -> AppError:
    return AppError("WEIGHTS_NOT_FOUND", detail)


def train_env_unavailable(detail: str) -> AppError:
    return AppError("TRAIN_ENV_UNAVAILABLE", detail)


def export_simplify_unavailable(detail: str) -> AppError:
    return AppError("EXPORT_SIMPLIFY_UNAVAILABLE", detail)


def onnx_invalid(detail: str) -> AppError:
    return AppError("ONNX_INVALID", detail)


def path_not_allowed(detail: str) -> AppError:
    return AppError("PATH_NOT_ALLOWED", detail)



# -- video detect demo -----------------------------------------------------------

def video_detect_busy(detail: str) -> AppError:
    return AppError("VIDEO_DETECT_BUSY", detail)


def video_detect_source_not_found(detail: str) -> AppError:
    return AppError("VIDEO_DETECT_SOURCE_NOT_FOUND", detail)


def video_detect_result_not_found(detail: str) -> AppError:
    return AppError("VIDEO_DETECT_RESULT_NOT_FOUND", detail)


# -- whack-a-mole ----------------------------------------------------------------

def adb_not_found(detail: str) -> AppError:
    return AppError("ADB_NOT_FOUND", detail)


def device_not_found(detail: str) -> AppError:
    return AppError("DEVICE_NOT_FOUND", detail)


def device_unauthorized(detail: str) -> AppError:
    return AppError("DEVICE_UNAUTHORIZED", detail)


def device_offline(detail: str) -> AppError:
    return AppError("DEVICE_OFFLINE", detail)


def scrcpy_server_not_found(detail: str) -> AppError:
    return AppError("SCRCPY_SERVER_NOT_FOUND", detail)


def scrcpy_failed(detail: str) -> AppError:
    return AppError("SCRCPY_FAILED", detail)


def whack_busy(detail: str) -> AppError:
    return AppError("WHACK_BUSY", detail)


def whack_not_connected(detail: str) -> AppError:
    return AppError("WHACK_NOT_CONNECTED", detail)


def whack_holes_missing(detail: str) -> AppError:
    return AppError("WHACK_HOLES_MISSING", detail)


def whack_calibration_empty(detail: str) -> AppError:
    return AppError("WHACK_CALIBRATION_EMPTY", detail)


def whack_clip_empty(detail: str) -> AppError:
    """保留数据 with nothing in memory: never connected, or every frame was kept already."""
    return AppError("WHACK_CLIP_EMPTY", detail)


def whack_flow_not_found(detail: str) -> AppError:
    return AppError("WHACK_FLOW_NOT_FOUND", detail)


def whack_flow_misfit(detail: str) -> AppError:
    """A flow set up on a frame of another aspect: its points would land elsewhere."""
    return AppError("WHACK_FLOW_MISFIT", detail)


def keyframe_not_found(detail: str) -> AppError:
    return AppError("KEYFRAME_NOT_FOUND", detail)


def whack_stake_unreadable(detail: str) -> AppError:
    """The game's stake cannot be read off this screen (another shape of screen, no digits): it is not set."""
    return AppError("WHACK_STAKE_UNREADABLE", detail)


def whack_trash_not_found(detail: str) -> AppError:
    return AppError("WHACK_TRASH_NOT_FOUND", detail)


def whack_data_conflict(detail: str) -> AppError:
    """What is in the trash does not fit the records there are now: it cannot be brought back."""
    return AppError("WHACK_DATA_CONFLICT", detail)

# Codes for HTTPExceptions raised by the framework itself (404 route, 405 method, ...)
_STATUS_CODES = {
    400: "BAD_REQUEST",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "FILE_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    500: "INTERNAL_ERROR",
}


def code_for_status(status: int) -> str:
    return _STATUS_CODES.get(int(status), f"HTTP_{int(status)}")
