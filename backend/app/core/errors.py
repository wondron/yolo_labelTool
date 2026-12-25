"""服务的全部错误码，以及携带错误码的异常。

ERROR_CODES 是唯一的登记表：code -> HTTP 状态，以及它的 detail 是否可以到达
客户端。通过下面的构造函数抛出 AppError；app.core.exceptions 把
每个失败渲染成同一个信封：

    {"ok": false, "error": "<CODE>", "detail": "<message>", "trace_id": "<id>"}

Detail 策略：登记了公开消息的错误码用于包装内部失败。客户端得到
公开消息；日志保留 detail 和原因，并带上 trace id。其他所有
detail 都是为使用页面的人写的，用中文。不依赖框架：任何层都可以
抛出这些异常。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ErrorSpec:
    http_status: int
    # 为 detail 属于内部信息的错误码设置：客户端得到这段文字而不是 detail。
    public_detail: str | None = None


ERROR_CODES: dict[str, ErrorSpec] = {
    # -- 通用；这些也是框架自身 HTTP 错误的错误码
    "BAD_REQUEST": ErrorSpec(400),
    "NOT_FOUND": ErrorSpec(404),
    "METHOD_NOT_ALLOWED": ErrorSpec(405),
    "VALIDATION_ERROR": ErrorSpec(422),
    "INTERNAL_ERROR": ErrorSpec(500, "服务内部错误，请查看后端日志"),
    # -- 保存位置
    "WORKSPACE_INVALID": ErrorSpec(422),
    "WORKSPACE_UNAVAILABLE": ErrorSpec(503),
    "STORAGE_ERROR": ErrorSpec(500),
    # -- 上传
    "EMPTY_FILE": ErrorSpec(400),
    "FILE_TOO_LARGE": ErrorSpec(413),
    "UNSUPPORTED_MEDIA_TYPE": ErrorSpec(415),
    "INSUFFICIENT_STORAGE": ErrorSpec(507),
    # -- 标注类别 (classes.txt)
    "CLASS_NOT_FOUND": ErrorSpec(404),
    "CLASS_NAME_EXISTS": ErrorSpec(409),
    "CLASS_IN_USE": ErrorSpec(409),
    "CLASSES_FILE_INVALID": ErrorSpec(409),
    # -- 视频
    "VIDEO_NOT_FOUND": ErrorSpec(404),
    "VIDEO_BUSY": ErrorSpec(409),
    "VIDEO_UNREADABLE": ErrorSpec(422),
    "TOO_MANY_FRAMES": ErrorSpec(422),
    # -- 帧及其标注文件
    "FRAME_NOT_FOUND": ErrorSpec(404),
    "FRAME_CONFLICT": ErrorSpec(409),
    "LABEL_FILE_INVALID": ErrorSpec(409),
    # -- 用 YOLO26 模型自动标注
    "MODEL_NOT_FOUND": ErrorSpec(404),
    "MODEL_INVALID": ErrorSpec(422),
    "MODEL_RUNTIME_MISSING": ErrorSpec(503),
    "AUTO_LABEL_BUSY": ErrorSpec(409),
    "AUTO_LABEL_EMPTY": ErrorSpec(422),
    # -- 标注质检（用模型把已标注的帧再推理一遍，和标注对比）
    "LABEL_CHECK_BUSY": ErrorSpec(409),
    "LABEL_CHECK_EMPTY": ErrorSpec(422),
    # -- 数据集 (data.yaml, train.txt, val.txt)
    "DATASET_EMPTY": ErrorSpec(422),
    "DATASET_FILE_EXISTS": ErrorSpec(409),
    # -- 训练 / 导出（通过 onnxgpu 的脚本；见 train-export 契约）
    "TRAIN_EXPORT_BUSY": ErrorSpec(409),
    "DATA_YAML_NOT_FOUND": ErrorSpec(404),
    "WEIGHTS_NOT_FOUND": ErrorSpec(404),
    "TRAIN_ENV_UNAVAILABLE": ErrorSpec(503),
    "EXPORT_SIMPLIFY_UNAVAILABLE": ErrorSpec(422),
    "ONNX_INVALID": ErrorSpec(422),
    "PATH_NOT_ALLOWED": ErrorSpec(422),
    # -- 视频检测演示（ONNX 叠框视频；进程全局）
    "VIDEO_DETECT_BUSY": ErrorSpec(409),
    "VIDEO_DETECT_SOURCE_NOT_FOUND": ErrorSpec(404),
    "VIDEO_DETECT_RESULT_NOT_FOUND": ErrorSpec(404),
    # -- Android 设备上的打地鼠（scrcpy 视频 + 触摸）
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
    "WHACK_NOTIFY_FAILED": ErrorSpec(502),
    "WHACK_REPLAY_FAILED": ErrorSpec(500),
    "KEYFRAME_NOT_FOUND": ErrorSpec(404),
    # -- 它的记录被移出和移回（数据管理）
    "WHACK_TRASH_NOT_FOUND": ErrorSpec(404),
    "WHACK_DATA_CONFLICT": ErrorSpec(409),
}


_UNREGISTERED = ERROR_CODES["INTERNAL_ERROR"].public_detail or "internal server error"


class AppError(Exception):
    """带有稳定错误码的失败；http_status 是该错误码登记的状态。"""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        spec = ERROR_CODES.get(code)
        self.code = code
        self.detail = detail
        self.http_status = spec.http_status if spec else 500

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code!r}, {self.detail!r})"


def is_internal(exc: AppError) -> bool:
    """detail 必须留在日志中时为 True（登记为内部，或未登记）。"""
    spec = ERROR_CODES.get(exc.code)
    return spec is None or spec.public_detail is not None


def client_detail(exc: AppError) -> str:
    """客户端可以看到的 detail：内部错误码的公开消息，否则就是 detail 本身。"""
    if not is_internal(exc):
        return exc.detail
    spec = ERROR_CODES.get(exc.code)
    return spec.public_detail if spec is not None and spec.public_detail else _UNREGISTERED


# -- 通用 ---------------------------------------------------------------------

def bad_request(detail: str) -> AppError:
    return AppError("BAD_REQUEST", detail)


def validation_error(detail: str) -> AppError:
    return AppError("VALIDATION_ERROR", detail)


def internal_error(detail: str) -> AppError:
    return AppError("INTERNAL_ERROR", detail)


# -- 保存位置 ----------------------------------------------------------

def workspace_invalid(detail: str) -> AppError:
    """用户给出的路径不能用作保存位置。"""
    return AppError("WORKSPACE_INVALID", detail)


def workspace_unavailable(detail: str) -> AppError:
    """当前没有可用的保存位置（例如它所在的盘未连接）。"""
    return AppError("WORKSPACE_UNAVAILABLE", detail)


def storage_error(exc: OSError) -> AppError:
    """文件操作失败：磁盘已满、没有权限、盘已不在。原因是系统自己的文字。"""
    return AppError("STORAGE_ERROR", f"读写保存目录失败：{exc.strerror or type(exc).__name__}")


# -- 上传 ---------------------------------------------------------------------

def empty_file(detail: str) -> AppError:
    return AppError("EMPTY_FILE", detail)


def file_too_large(detail: str) -> AppError:
    return AppError("FILE_TOO_LARGE", detail)


def unsupported_media_type(detail: str) -> AppError:
    return AppError("UNSUPPORTED_MEDIA_TYPE", detail)


def insufficient_storage(detail: str) -> AppError:
    return AppError("INSUFFICIENT_STORAGE", detail)


# -- 标注类别 ---------------------------------------------------------------

def class_not_found(detail: str) -> AppError:
    return AppError("CLASS_NOT_FOUND", detail)


def class_name_exists(detail: str) -> AppError:
    return AppError("CLASS_NAME_EXISTS", detail)


def class_in_use(detail: str) -> AppError:
    """拒绝删除：它会让其他类别的 id 错位，或仍有框在使用它。"""
    return AppError("CLASS_IN_USE", detail)


def classes_file_invalid(detail: str) -> AppError:
    """classes.txt 被手工改成了无法读取的内容。"""
    return AppError("CLASSES_FILE_INVALID", detail)


# -- 视频 ----------------------------------------------------------------------

def video_not_found(detail: str) -> AppError:
    return AppError("VIDEO_NOT_FOUND", detail)


def video_busy(detail: str) -> AppError:
    """正在向这个视频抽帧，因此现在不能改动它。"""
    return AppError("VIDEO_BUSY", detail)


def video_unreadable(detail: str) -> AppError:
    return AppError("VIDEO_UNREADABLE", detail)


def too_many_frames(detail: str) -> AppError:
    return AppError("TOO_MANY_FRAMES", detail)


# -- 帧 ----------------------------------------------------------------------

def frame_not_found(detail: str) -> AppError:
    return AppError("FRAME_NOT_FOUND", detail)


def frame_conflict(detail: str) -> AppError:
    """此客户端加载之后，标注文件被改动过（另一个标签页、另一个工具）。"""
    return AppError("FRAME_CONFLICT", detail)


def label_file_invalid(detail: str) -> AppError:
    """标注文件里有 `class cx cy w h` 行以外的内容；保存会丢失它。"""
    return AppError("LABEL_FILE_INVALID", detail)


# -- 自动标注 --------------------------------------------------------------

def model_not_found(detail: str) -> AppError:
    return AppError("MODEL_NOT_FOUND", detail)


def model_invalid(detail: str) -> AppError:
    """文件存在但无法使用：不是 ONNX、已损坏，或不是检测模型。"""
    return AppError("MODEL_INVALID", detail)


def model_runtime_missing(detail: str) -> AppError:
    """未安装 onnxruntime；除自动标注外，其他功能没有它也能工作。"""
    return AppError("MODEL_RUNTIME_MISSING", detail)


def auto_label_busy(detail: str) -> AppError:
    return AppError("AUTO_LABEL_BUSY", detail)


def auto_label_empty(detail: str) -> AppError:
    """无事可做：没有剩余的帧可标注，或没有要查找的类别。"""
    return AppError("AUTO_LABEL_EMPTY", detail)


# -- 标注质检 --------------------------------------------------------------

def label_check_busy(detail: str) -> AppError:
    """标注质检正在进行：它自己不能再开始一次，别的要用显卡的任务也等它完。"""
    return AppError("LABEL_CHECK_BUSY", detail)


def label_check_empty(detail: str) -> AppError:
    """无事可做：没有已标注的帧可比，或模型的类别和这里的对不上。"""
    return AppError("LABEL_CHECK_EMPTY", detail)


# -- 数据集 ---------------------------------------------------------------------

def dataset_empty(detail: str) -> AppError:
    """没有可训练的内容，或内容太少无法划分。"""
    return AppError("DATASET_EMPTY", detail)


def dataset_file_exists(detail: str) -> AppError:
    """data.yaml 已存在，且不是本工具写出的。"""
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



# -- 视频检测演示 -----------------------------------------------------------

def video_detect_busy(detail: str) -> AppError:
    return AppError("VIDEO_DETECT_BUSY", detail)


def video_detect_source_not_found(detail: str) -> AppError:
    return AppError("VIDEO_DETECT_SOURCE_NOT_FOUND", detail)


def video_detect_result_not_found(detail: str) -> AppError:
    return AppError("VIDEO_DETECT_RESULT_NOT_FOUND", detail)


# -- 打地鼠 ----------------------------------------------------------------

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
    """保留数据在内存中没有任何内容：从未连接，或每一帧都已被保留。"""
    return AppError("WHACK_CLIP_EMPTY", detail)


def whack_flow_not_found(detail: str) -> AppError:
    return AppError("WHACK_FLOW_NOT_FOUND", detail)


def whack_flow_misfit(detail: str) -> AppError:
    """动作是在另一种宽高比的帧上设置的：它的点会落在别处。"""
    return AppError("WHACK_FLOW_MISFIT", detail)


def keyframe_not_found(detail: str) -> AppError:
    return AppError("KEYFRAME_NOT_FOUND", detail)


def whack_stake_unreadable(detail: str) -> AppError:
    """无法从这个屏幕读出游戏的倍率（屏幕形状不同、没有数字）：不设置它。"""
    return AppError("WHACK_STAKE_UNREADABLE", detail)


def whack_notify_failed(detail: str) -> AppError:
    """消息没发出去：连不上飞书，或者飞书不收（应用没有发消息的权限、机器人不在那个会话里了）。"""
    return AppError("WHACK_NOTIFY_FAILED", detail)


def whack_replay_failed(detail: str) -> AppError:
    """来财复盘没算出来：读不了对局的记录，或者替它算的那个进程出了错、算了太久。detail 是给用户看的那句话。"""
    return AppError("WHACK_REPLAY_FAILED", detail)


def whack_trash_not_found(detail: str) -> AppError:
    return AppError("WHACK_TRASH_NOT_FOUND", detail)


def whack_data_conflict(detail: str) -> AppError:
    """回收站里的内容与现在已有的记录不匹配：无法恢复。"""
    return AppError("WHACK_DATA_CONFLICT", detail)

# 框架自身抛出的 HTTPException 所用的错误码（404 路由、405 方法……）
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
