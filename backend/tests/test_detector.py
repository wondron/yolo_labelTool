"""The ONNX detector: fitting the image, reading both output layouts, choosing the boxes."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.clients.detector import OnnxDetector, Placement, fit_image, read_class_names, read_output, select_boxes
from app.core.errors import AppError
from tests import support  # noqa: F401  (it keeps expected failures out of the output)

try:
    import onnxruntime  # noqa: F401

    from tests.onnx_models import save_colour_model
except ImportError:
    save_colour_model = None


class FitTest(unittest.TestCase):
    def test_wide_image_gets_grey_above_and_below(self):
        canvas, at = fit_image(np.zeros((180, 320, 3), np.uint8), (64, 64))
        self.assertEqual(at, Placement(0, 14, 64, 36))
        self.assertEqual(canvas.shape, (64, 64, 3))
        self.assertEqual({int(canvas[row, 30, 0]) for row in (0, 13, 50, 63)}, {114})
        self.assertEqual({int(canvas[row, 30, 0]) for row in (14, 30, 49)}, {0})

    def test_tall_image_gets_grey_at_the_sides_and_small_ones_are_enlarged(self):
        canvas, at = fit_image(np.zeros((40, 10, 3), np.uint8), (80, 100))
        self.assertEqual(at, Placement(40, 0, 20, 80))
        self.assertEqual((int(canvas[5, 39, 0]), int(canvas[5, 40, 0]), int(canvas[5, 59, 0]), int(canvas[5, 60, 0])), (114, 0, 0, 114))


class OutputTest(unittest.TestCase):
    def test_rows_of_corners(self):
        corners, scores, found = read_output(np.array([[1, 2, 3, 4, 0.9, 7]], np.float32), 80)
        self.assertEqual((corners.tolist(), found.tolist()), ([[1, 2, 3, 4]], [7]))
        self.assertAlmostEqual(float(scores[0]), 0.9, places=6)

    def test_columns_of_centres(self):
        output = np.zeros((4 + 2, 5), np.float32)  # 2 classes: 6 rows, not to be mistaken for 6 columns
        output[:, 3] = [50, 40, 20, 10, 0.2, 0.8]
        corners, scores, found = read_output(output, 2)
        self.assertEqual((corners[3].tolist(), int(found[3])), ([40, 35, 60, 45], 1))
        self.assertAlmostEqual(float(scores[3]), 0.8, places=6)

    def test_anything_else_is_refused(self):
        for shape in ((84, 8400, 2), (100, 8400), (116, 8400)):
            with self.assertRaises(AppError) as raised:
                read_output(np.zeros(shape, np.float32), 80)
            self.assertEqual(raised.exception.code, "MODEL_INVALID")


class SelectTest(unittest.TestCase):
    """The input is 100 x 100, the image 200 x 100: it lies at y 25..75, half the size."""

    def select(self, *rows, classes=None, confidence=0.25):
        rows = np.array(rows, np.float32).reshape(-1, 6)
        return select_boxes(
            rows[:, :4], rows[:, 4], rows[:, 5].astype(int),
            at=Placement(0, 25, 100, 50), image_size=(200, 100), confidence=confidence, classes=classes or {0: 0, 1: 1},
        )

    def test_position_in_the_image(self):
        (box,) = self.select([10, 30, 60, 50, 0.9, 1], classes={1: 5})
        self.assertEqual((box.class_id, round(box.confidence, 4)), (5, 0.9))
        for value, expected in zip((box.x1, box.y1, box.x2, box.y2), (0.1, 0.1, 0.6, 0.5)):
            self.assertAlmostEqual(value, expected, places=6)

    def test_weak_unwanted_and_tiny_boxes_are_dropped(self):
        self.assertEqual(self.select([10, 30, 60, 50, 0.24, 0]), [])
        self.assertEqual(self.select([10, 30, 60, 50, 0.9, 2]), [])  # a class nobody asked for
        self.assertEqual(self.select([10, 30, 11, 50, 0.9, 0]), [])  # 2 px wide in the image
        self.assertEqual(self.select([60, 50, 10, 30, 0.9, 0]), [])  # inside out
        self.assertEqual(self.select([10, 0, 60, 20, 0.9, 0]), [])  # in the grey border
        self.assertEqual(self.select(), [])

    def test_boxes_are_cut_at_the_edge(self):
        (box,) = self.select([-20, 0, 50, 100, 0.9, 0])
        self.assertEqual((box.x1, box.y1, box.x2, box.y2), (0.0, 0.0, 0.5, 1.0))

    def test_one_box_per_object_best_first(self):
        a, b, c = [10, 30, 50, 60, 0.6, 0], [12, 31, 52, 61, 0.8, 0], [60, 30, 90, 60, 0.9, 0]
        self.assertEqual([round(box.confidence, 2) for box in self.select(a, b, c)], [0.9, 0.8])
        other_class = [12, 31, 52, 61, 0.7, 1]
        self.assertEqual([box.class_id for box in self.select(a, other_class)], [1, 0])
        merged = self.select(a, other_class, classes={0: 3, 1: 3})  # both count as class 3 here: one object
        self.assertEqual([(box.class_id, round(box.confidence, 2)) for box in merged], [(3, 0.7)])


@unittest.skipIf(save_colour_model is None, "needs onnx and onnxruntime")
class OnnxTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="模型 test ")  # non-ASCII and a space on purpose
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "模型.onnx"

    def load(self, **options):
        return OnnxDetector(save_colour_model(self.path, **options), use_gpu=False, device_id=0)

    def test_colours_and_scale_reach_the_model_right(self):
        image = np.zeros((80, 80, 3), np.uint8)
        image[:] = (51, 0, 255)  # BGR
        for options in ({}, {"raw": True}, {"half": True}, {"raw": True, "half": True}, {"dynamic": True}):
            with self.subTest(options):
                found = self.load(**options).detect(image, 0.1, {0: 10, 1: 11, 2: 12})
                self.assertEqual([box.class_id for box in found], [10, 12])  # red, then blue; no green
                self.assertAlmostEqual(found[0].confidence, 1.0, places=2)
                self.assertAlmostEqual(found[1].confidence, 0.2, places=2)
                self.assertEqual((found[0].x1, found[0].y1, found[0].x2, found[0].y2), (0.0, 0.0, 1.0, 1.0))

    def test_class_names(self):
        save_colour_model(self.path, names={0: "人", 1: "it's", 2: "c"})
        self.assertEqual(read_class_names(self.path), ["人", "it's", "c"])

    def test_files_that_cannot_be_used_say_why(self):
        for options, reason in (
            ({"metadata": {"task": "segment"}}, "segment"),
            ({"metadata": {"names": ""}}, "没有类别名"),
            ({"metadata": {"names": "['a'"}}, "没有类别名"),
            ({"names": {number: str(number) for number in range(9)}, "raw": True}, "看不懂"),
        ):
            with self.subTest(options), self.assertRaises(AppError) as raised:
                self.load(**options).detect(np.zeros((8, 8, 3), np.uint8), 0.1, {0: 0})
            self.assertEqual(raised.exception.code, "MODEL_INVALID")
            self.assertIn(reason, raised.exception.detail)
        self.path.write_bytes(b"not a model")
        with self.assertRaises(AppError) as raised:
            read_class_names(self.path)
        self.assertIn("无法加载", raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
