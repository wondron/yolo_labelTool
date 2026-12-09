"""用 ONNX 格式的 YOLO26 模型查找目标，由 ONNX Runtime 运行。

文件是 `yolo export model=best.pt format=onnx` 写出的那种；类别名、任务和输入尺寸
在它的元数据里。模型的输出取决于导出时的 `nms` 选项：

    (1, 4 + classes, N)  cx cy w h，然后每个类别一个分数；一个目标有很多框（默认）
    (1, N, 6)            x1 y1 x2 y2 score class（nms=False：YOLO26 的免 NMS 头；nms=True：内置 NMS）

两者都以模型输入的像素计，图像会被适配到输入中并加上灰色边框。
"""

from __future__ import annotations

import ast
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.core import errors

logger = logging.getLogger("detector")

EXPORT_COMMAND = "yolo export model=best.pt format=onnx"

# 同一类别的两个框重叠超过这个值时视为同一目标（IoU）
_SAME_OBJECT = 0.5
_MAX_DETECTIONS = 300
# 页面也不允许人画出更小的框
_MIN_SIDE_PIXELS = 3
_BORDER_GREY = 114  # YOLO 模型训练时在图像周围看到的颜色
_DEFAULT_SIZE = (640, 640)
_INPUT_TYPES = {"tensor(float)": np.float32, "tensor(float16)": np.float16}


@dataclass(frozen=True, slots=True)
class Detection:
    """以图像尺寸的比例表示的角点。"""

    class_id: int
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True, slots=True)
class Placement:
    """图像在模型输入中的位置，以输入的像素计。"""

    left: int
    top: int
    width: int
    height: int


def fit_image(image: np.ndarray, size: tuple[int, int]) -> tuple[np.ndarray, Placement]:
    """把图像放大到刚好放进 (height, width)，居中，其余部分填灰色。"""
    height, width = size
    scale = min(width / image.shape[1], height / image.shape[0])
    inner_width = max(1, round(image.shape[1] * scale))
    inner_height = max(1, round(image.shape[0] * scale))
    at = Placement((width - inner_width) // 2, (height - inner_height) // 2, inner_width, inner_height)
    canvas = np.full((height, width, 3), _BORDER_GREY, np.uint8)
    canvas[at.top : at.top + inner_height, at.left : at.left + inner_width] = cv2.resize(
        image, (inner_width, inner_height), interpolation=cv2.INTER_LINEAR
    )
    return canvas, at


def read_output(output: np.ndarray, class_count: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """模型对一张图像的输出中每个框的 (corners, score, class)。"""
    if output.ndim == 2 and output.shape[1] == 6:
        return output[:, :4], output[:, 4], output[:, 5].astype(int)
    if output.ndim == 2 and output.shape[0] == 4 + class_count:
        centre, side = output[:2].T, output[2:4].T
        scores = output[4:]
        return np.hstack((centre - side / 2, centre + side / 2)), scores.max(axis=0), scores.argmax(axis=0)
    raise errors.model_invalid(f"看不懂这个模型的输出（形状 {output.shape}），请用 ultralytics 重新导出：{EXPORT_COMMAND}")


def select_boxes(
    corners: np.ndarray, scores: np.ndarray, found: np.ndarray, *,
    at: Placement, image_size: tuple[int, int], confidence: float, classes: Mapping[int, int],
) -> list[Detection]:
    """值得显示的框，最好的在前。image_size：原图的 (width, height)。"""
    sure = scores >= confidence
    corners, scores = corners[sure].astype(float), scores[sure].astype(float)
    class_ids = np.array([classes.get(int(class_id), -1) for class_id in found[sure]], dtype=int)
    corners = (corners - (at.left, at.top, at.left, at.top)) / (at.width, at.height, at.width, at.height)
    corners = corners.clip(0, 1)
    large = ((corners[:, 2:] - corners[:, :2]) * image_size >= _MIN_SIDE_PIXELS).all(axis=1)
    keep = large & (class_ids >= 0)
    corners, scores, class_ids = corners[keep], scores[keep], class_ids[keep]
    # 对不需要 NMS 的模型也一样：类别可能已被合并（car 和 truck 都算作 车），
    # 于是同一个目标会从两边各得到一个框
    rectangles = np.hstack((corners[:, :2], corners[:, 2:] - corners[:, :2]))
    best = cv2.dnn.NMSBoxesBatched(rectangles, scores, class_ids, 0.0, _SAME_OBJECT)
    return [
        Detection(int(class_ids[index]), float(scores[index]), *map(float, corners[index]))
        for index in list(best)[:_MAX_DETECTIONS]
    ]


def _runtime() -> Any:
    """首次使用时才导入：服务的其余部分没有它也能工作。"""
    try:
        import onnxruntime
    except ImportError as exc:
        raise errors.model_runtime_missing(
            "后端环境里没有 onnxruntime。运行 pip install onnxruntime-gpu（没有 NVIDIA 显卡就装 onnxruntime），再重启后端"
        ) from exc
    return onnxruntime


def _open(path: Path, providers: list[Any], *, optimize: bool) -> Any:
    runtime = _runtime()
    options = runtime.SessionOptions()
    if not optimize:
        options.graph_optimization_level = runtime.GraphOptimizationLevel.ORT_DISABLE_ALL
    try:
        return runtime.InferenceSession(str(path), options, providers=providers)
    except Exception as exc:  # onnxruntime 对每种原因都有自己的类型
        logger.warning("cannot load %s", path, exc_info=exc)
        raise errors.model_invalid(f"无法加载模型 {path.name}：文件损坏，或不是 ONNX 模型") from exc


def _class_names(session: Any) -> dict[int, str]:
    metadata = session.get_modelmeta().custom_metadata_map
    task = metadata.get("task", "detect")
    if task != "detect":
        raise errors.model_invalid(f"这是 {task} 模型，自动标注需要目标检测（detect）模型")
    try:
        names = ast.literal_eval(metadata["names"])
        return {int(class_id): str(name) for class_id, name in names.items()}
    except (KeyError, ValueError, SyntaxError, AttributeError) as exc:
        raise errors.model_invalid(f"这个 ONNX 文件里没有类别名，请用 ultralytics 重新导出：{EXPORT_COMMAND}") from exc


def read_class_names(path: Path) -> list[str]:
    """模型认识的类别。在 CPU 上打开且不做优化：这里只读取元数据。"""
    return list(_class_names(_open(path, ["CPUExecutionProvider"], optimize=False)).values())


class OnnxDetector:
    """一个已加载的模型；不能被多个线程同时使用。随对象一起释放，包括 GPU 显存。"""

    def __init__(self, path: Path, *, use_gpu: bool, device_id: int) -> None:
        providers: list[Any] = ["CPUExecutionProvider"]
        if use_gpu and "CUDAExecutionProvider" in _runtime().get_available_providers():
            # CUDA 启动失败时，onnxruntime 会自行继续尝试下一个
            providers.insert(0, ("CUDAExecutionProvider", {"device_id": device_id}))
        self._session = _open(path, providers, optimize=True)
        self.names = _class_names(self._session)
        self.device = "GPU" if self._session.get_providers()[0] == "CUDAExecutionProvider" else "CPU"
        self._input, self._type, self._size = self._read_input()
        logger.info("loaded %s on %s, %d classes, input %dx%d", path, self.device, len(self.names), *self._size[::-1])

    def _read_input(self) -> tuple[str, type, tuple[int, int]]:
        """模型输入的名称、数值类型和 (height, width)。"""
        inputs = self._session.get_inputs()
        if len(inputs) != 1 or len(inputs[0].shape) != 4 or inputs[0].type not in _INPUT_TYPES:
            raise errors.model_invalid(f"这个模型的输入不是一张图片，请用 ultralytics 重新导出：{EXPORT_COMMAND}")
        batch, channels, *size = inputs[0].shape  # 动态维度是一个名字或 None，而不是数字
        if (isinstance(batch, int) and batch != 1) or (isinstance(channels, int) and channels != 3):
            raise errors.model_invalid("这个模型一次要多张图片，或输入不是彩色图；请用 batch=1 重新导出")
        if not all(isinstance(side, int) and side > 0 for side in size):
            size = self._trained_size()
        return inputs[0].name, _INPUT_TYPES[inputs[0].type], (size[0], size[1])

    def _trained_size(self) -> tuple[int, int]:
        """对可接受任意尺寸的模型，文件中给出的 (height, width)。"""
        try:
            height, width = ast.literal_eval(self._session.get_modelmeta().custom_metadata_map["imgsz"])
            return int(height), int(width)
        except (KeyError, ValueError, SyntaxError, TypeError):
            return _DEFAULT_SIZE

    def detect(self, image: np.ndarray, confidence: float, classes: Mapping[int, int]) -> list[Detection]:
        """一张 BGR 图像中的目标。classes：要查找的模型类别 -> 各自得到的 id。"""
        canvas, at = fit_image(image, self._size)
        tensor = cv2.dnn.blobFromImage(canvas, 1 / 255, swapRB=True).astype(self._type)
        try:
            output = self._session.run(None, {self._input: tensor})[0][0]
        except Exception as exc:
            logger.exception("the model failed on %s", self.device)
            hint = "，可能是显存不够：关掉其他占用显卡的程序，或在 config.yaml 里把 use_gpu 改成 false" if self.device == "GPU" else ""
            raise errors.model_invalid(f"模型运行失败{hint}") from exc
        # 半精度模型的输出以半个像素为步长：不要在此之上再做取整
        return select_boxes(
            *read_output(output.astype(np.float32, copy=False), len(self.names)),
            at=at, image_size=(image.shape[1], image.shape[0]), confidence=confidence, classes=classes,
        )
