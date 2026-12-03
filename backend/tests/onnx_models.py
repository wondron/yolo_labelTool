"""Small ONNX models that look like an exported YOLO26 to the detector, built on the spot."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from onnx import TensorProto, helper, numpy_helper, save_model

SIZE = 64  # the models take 64 x 64 pixels
FULL = (0.0, 0.0, float(SIZE), float(SIZE))


def save_colour_model(
    path: Path,
    *,
    names: dict[int, str] | None = None,
    metadata: dict[str, str] | None = None,
    raw: bool = False,
    half: bool = False,
    dynamic: bool = False,
) -> Path:
    """One box over the whole input per colour channel: class 0, 1, 2 with the mean of R, G, B as its score.

    raw: answer (1, 4 + classes, N) instead of (1, N, 6).
    """
    names = {0: "red", 1: "green", 2: "blue"} if names is None else names
    number = TensorProto.FLOAT16 if half else TensorProto.FLOAT
    kind = np.float16 if half else np.float32

    def constant(name: str, values) -> object:
        return numpy_helper.from_array(np.array(values, dtype=kind), name)

    side = "side" if dynamic else SIZE
    nodes = [
        helper.make_node("ReduceMean", ["images"], ["means"], axes=[2, 3], keepdims=0),  # (1, 3)
        helper.make_node("Unsqueeze", ["means", "axis"], ["column"]),  # (1, 3, 1)
    ]
    if raw:  # one box per channel; box c has the score of class c and nothing for the others
        centre = [SIZE / 2, SIZE / 2, SIZE, SIZE]
        constants = [constant("boxes", np.tile(np.array(centre)[None, :, None], (1, 1, 3))), constant("identity", np.eye(3)[None])]
        nodes += [
            helper.make_node("Mul", ["column", "identity"], ["scores"]),  # (1, 3, 3)
            helper.make_node("Concat", ["boxes", "scores"], ["output0"], axis=1),
        ]
        shape = [1, 7, 3]
    else:
        constants = [constant("boxes", np.tile(np.array(FULL), (1, 3, 1))), constant("classes", [[[0], [1], [2]]])]
        nodes += [helper.make_node("Concat", ["boxes", "column", "classes"], ["output0"], axis=2)]
        shape = [1, 3, 6]
    graph = helper.make_graph(
        nodes,
        "colours",
        [helper.make_tensor_value_info("images", number, [1, 3, side, side])],
        [helper.make_tensor_value_info("output0", number, shape)],
        [*constants, numpy_helper.from_array(np.array([2], dtype=np.int64), "axis")],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    values = {"task": "detect", "names": repr(names), "imgsz": repr([SIZE, SIZE])} | (metadata or {})
    helper.set_model_props(model, {key: value for key, value in values.items() if value})
    save_model(model, str(path))
    return path
