"""标注质检：用模型把已标注的帧再推理一遍，和标注对不上的帧列出来；检查本身标注文件一个字都不动。比出来的每一处
可以在结果上按模型的改、说不改、撤销。"""

import json
import threading
import time
import unittest
from unittest.mock import PropertyMock, patch

import numpy as np

from app.clients.detector import Detection
from app.core import errors
from app.core.enums import LabelDifference
from app.repositories.labels import Box
from app.services.label_check import ClassTally, Difference, compare, overlap, tally
from tests.support import AppCase, box

MISSING, EXTRA, CLASS, SHIFTED = (LabelDifference.MISSING, LabelDifference.EXTRA, LabelDifference.CLASS,
                                  LabelDifference.SHIFTED)


def label(class_id: int, x1: float, y1: float, x2: float, y2: float) -> Box:
    return Box(class_id, x1, y1, x2, y2)


def found(class_id: int, x1: float, y1: float, x2: float, y2: float, confidence: float = 0.9) -> Box:
    return Box(class_id, x1, y1, x2, y2, confidence)


class OverlapTest(unittest.TestCase):
    def test_how_much_two_boxes_share(self):
        whole = label(0, 0.0, 0.0, 0.4, 0.4)
        self.assertEqual(overlap(whole, whole), 1.0)
        self.assertEqual(overlap(whole, label(0, 0.4, 0.0, 0.8, 0.4)), 0.0)  # 只挨着边
        self.assertEqual(overlap(whole, label(0, 0.6, 0.6, 0.9, 0.9)), 0.0)
        self.assertAlmostEqual(overlap(whole, label(0, 0.2, 0.0, 0.6, 0.4)), 1 / 3)  # 各一半重叠
        self.assertAlmostEqual(overlap(whole, label(0, 0.1, 0.1, 0.3, 0.3)), 0.25)  # 里面的小框
        self.assertAlmostEqual(overlap(label(0, 0.1, 0.1, 0.3, 0.3), whole), 0.25)


class CompareTest(unittest.TestCase):
    A = (0.1, 0.1, 0.3, 0.3)
    B = (0.6, 0.6, 0.9, 0.9)

    def kinds(self, labels, boxes, iou=0.5):
        return [difference.kind for difference in compare(labels, boxes, iou=iou)]

    def test_labels_the_model_agrees_with_are_no_difference(self):
        self.assertEqual(compare([], [], iou=0.5), [])
        self.assertEqual(compare([label(0, *self.A), label(1, *self.B)], [found(1, *self.B), found(0, *self.A)], iou=0.5), [])
        # 没有完全对齐也行，重叠到阈值就算
        self.assertEqual(compare([label(0, 0.1, 0.1, 0.3, 0.3)], [found(0, 0.12, 0.1, 0.32, 0.3)], iou=0.5), [])

    def test_what_only_the_model_found_is_missing_from_the_labels(self):
        box_found = found(1, *self.B, 0.7)
        self.assertEqual(compare([label(0, *self.A)], [found(0, *self.A), box_found], iou=0.5),
                         [Difference(MISSING, None, box_found, None)])
        self.assertEqual(compare([], [box_found], iou=0.5), [Difference(MISSING, None, box_found, None)])  # 负样本

    def test_a_label_the_model_did_not_find_is_extra(self):
        lone = label(1, *self.B)
        self.assertEqual(compare([label(0, *self.A), lone], [found(0, *self.A)], iou=0.5),
                         [Difference(EXTRA, lone, None, None)])
        self.assertEqual(compare([lone], [], iou=0.5), [Difference(EXTRA, lone, None, None)])

    def test_the_same_place_under_another_class(self):
        ours, theirs = label(0, *self.A), found(1, *self.A, 0.8)
        self.assertEqual(compare([ours], [theirs], iou=0.5), [Difference(CLASS, ours, theirs, 1.0)])

    def test_the_same_class_not_lined_up(self):
        ours = label(0, 0.1, 0.1, 0.5, 0.5)
        near = found(0, 0.3, 0.1, 0.7, 0.5)  # IoU 1/3：还是同一个目标，没对齐
        far = found(0, 0.45, 0.1, 0.85, 0.5)  # IoU 1/15：当成两个目标
        [difference] = compare([ours], [near], iou=0.5)
        self.assertEqual((difference.kind, difference.label, difference.found), (SHIFTED, ours, near))
        self.assertAlmostEqual(difference.iou, 1 / 3, places=3)
        self.assertEqual(self.kinds([ours], [far]), [MISSING, EXTRA])
        self.assertEqual(self.kinds([ours], [near], iou=0.3), [])  # 阈值放低：算对上了
        # 类别不同又没对齐：两个目标
        self.assertEqual(self.kinds([ours], [found(1, 0.3, 0.1, 0.7, 0.5)]), [MISSING, EXTRA])

    def test_each_box_is_paired_once_and_the_closest_first(self):
        first, second = label(0, 0.1, 0.1, 0.5, 0.5), label(0, 0.14, 0.1, 0.54, 0.5)
        close_to_second = found(0, 0.15, 0.1, 0.55, 0.5)
        # 模型只找到一个，离第二个标注更近：配给它，第一个标注是多的
        self.assertEqual(compare([first, second], [close_to_second], iou=0.5), [Difference(EXTRA, first, None, None)])
        # 两个模型框都盖着同一个标注：一个配上，另一个是标注里没有的
        spare = found(0, 0.1, 0.1, 0.52, 0.5, 0.4)
        self.assertEqual(compare([first], [found(0, 0.1, 0.1, 0.5, 0.5), spare], iou=0.5),
                         [Difference(MISSING, None, spare, None)])

    def test_the_same_class_is_paired_before_another_class(self):
        """同一处模型给了两个类别：和标注同类的那个算对上，另一个是标注里没有的（哪怕它重叠得更多）。"""
        ours = label(0, 0.1, 0.1, 0.5, 0.5)
        same, other = found(0, 0.1, 0.1, 0.5, 0.42, 0.6), found(1, 0.1, 0.1, 0.5, 0.5, 0.9)
        self.assertEqual(compare([ours], [other, same], iou=0.5), [Difference(MISSING, None, other, None)])

    def test_the_kinds_come_in_one_order(self):
        labels = [label(0, 0.0, 0.0, 0.2, 0.2), label(0, 0.3, 0.0, 0.5, 0.2), label(1, 0.6, 0.0, 0.8, 0.2)]
        boxes = [found(0, 0.9, 0.9, 1.0, 1.0), found(0, 0.38, 0.0, 0.58, 0.2), found(0, 0.6, 0.0, 0.8, 0.2)]
        self.assertEqual(self.kinds(labels, boxes), [CLASS, SHIFTED, MISSING, EXTRA])

    def test_how_much_a_difference_weighs(self):
        ours = label(0, *self.A)
        self.assertEqual(Difference(EXTRA, ours, None, None).weight, 1.0)
        self.assertEqual(Difference(MISSING, None, found(0, *self.A, 0.7), None).weight, 0.7)
        self.assertEqual(Difference(CLASS, ours, found(1, *self.A, 0.4), 0.9).weight, 0.4)
        self.assertAlmostEqual(Difference(SHIFTED, ours, found(0, *self.A, 0.9), 0.3).weight, 0.7)

    def test_the_classes_a_difference_is_about(self):
        difference = Difference(CLASS, label(0, *self.A), found(2, *self.A), 1.0)
        self.assertEqual([difference.involves(class_id) for class_id in (0, 1, 2)], [True, False, True])
        self.assertFalse(Difference(EXTRA, label(0, *self.A), None, None).involves(1))

    def test_the_tally_by_class(self):
        labels = [label(0, 0.0, 0.0, 0.2, 0.2), label(0, 0.3, 0.0, 0.5, 0.2), label(1, 0.6, 0.0, 0.8, 0.2),
                  label(2, 0.0, 0.5, 0.2, 0.7)]
        boxes = [found(3, 0.9, 0.9, 1.0, 1.0), found(0, 0.38, 0.0, 0.58, 0.2), found(0, 0.6, 0.0, 0.8, 0.2)]
        classes: dict[int, ClassTally] = {}
        tally(classes, labels, compare(labels, boxes, iou=0.5))
        self.assertEqual(classes, {
            0: ClassTally(labels=2, extra=1, shifted=1),  # 一个没找到，一个没对齐
            1: ClassTally(labels=1, wrong=1),  # 模型说它是 0
            2: ClassTally(labels=1, extra=1),
            3: ClassTally(missing=1),  # 模型找到的，标注里没有
        })


class FakeDetector:
    """代替 OnnxDetector：每一帧找到 found 里按帧号写好的框（没写的帧什么都没找到）。测试视频的方块每帧往右
    挪 5 像素，从它的位置认出是第几帧。"""

    names = {0: "锅", 1: "铲子"}
    device = "CPU"
    failure: Exception | None = None
    found: dict[int, list[Detection]] = {}
    entered: threading.Event | None = None  # 一帧到达时设置
    release: threading.Event | None = None  # 只有那时才回应这一帧
    seen: list[int] = []  # 到过模型的帧号
    asked: tuple[float, dict[int, int]] | None = None  # 最近一次 detect() 的置信度和类别

    def __init__(self, path, *, use_gpu, device_id):
        if self.failure is not None:
            raise self.failure

    def detect(self, image, confidence, classes):
        assert image.shape == (180, 320, 3)
        index = round(int(np.argmax(image[80, :, 2] > 128)) / 5)
        type(self).seen = [*self.seen, index]
        type(self).asked = (confidence, dict(classes))
        if self.entered is not None:
            self.entered.set()
            assert self.release.wait(20)
        return [item for item in self.found.get(index, [])
                if item.class_id in classes.values() and item.confidence >= confidence]


POT = box(0, 0.1, 0.2, 0.5, 0.6)
SPOON = box(1, 0.6, 0.6, 0.9, 0.9)
POT_FOUND = Detection(0, 0.9, 0.1, 0.2, 0.5, 0.6)
SPOON_FOUND = Detection(1, 0.8, 0.6, 0.6, 0.9, 0.9)


def as_box(item: Detection) -> dict:
    return {"class_id": item.class_id, "x1": item.x1, "y1": item.y1, "x2": item.x2, "y2": item.y2,
            "confidence": item.confidence}


def rounded(differences: list[dict]) -> list[dict]:
    """框的坐标取四位小数：标注文件里存的是中心和宽高（六位小数），读回来的角点差在末位。"""
    def tidy(item: dict | None) -> dict | None:
        return item and {key: round(value, 4) if key in ("x1", "y1", "x2", "y2") else value
                         for key, value in item.items()}

    return [{**difference, "label": tidy(difference["label"]), "found": tidy(difference["found"])}
            for difference in differences]


class LabelCheckCase(AppCase):
    def setUp(self):
        super().setUp()
        self.add_classes("锅", "铲子")
        self.key = self.import_video(frames=30, fps=10)["key"]  # 帧 0, 10, 20
        self.labels = self.save_dir / "labels" / self.key
        self.model = self.temp / "模型.onnx"
        self.model.write_bytes(b"read by the fake detector only")
        self.detector = type("Detector", (FakeDetector,), {})  # 每个测试修改自己的副本
        patcher = patch("app.services.label_check.OnnxDetector", self.detector)
        patcher.start()
        self.addCleanup(patcher.stop)

    def begin(self, **changes):
        body = {"model_path": str(self.model), "confidence": 0.5, "iou": 0.5, "video_keys": [self.key]}
        return self.client.post("/api/label-check", json=body | changes)

    def wait_for_run(self) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            job = self.client.get("/api/label-check").json()["job"]
            if job["status"] not in ("loading", "running"):
                return job
            time.sleep(0.01)
        self.fail("the label check did not end")

    def check(self, **changes) -> dict:
        response = self.begin(**changes)
        self.assertEqual(response.status_code, 202, response.text)
        return self.wait_for_run()

    def listed(self, **params) -> dict:
        response = self.client.get("/api/label-check/frames", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def frames(self, **params) -> list[int]:
        return [frame["index"] for frame in self.listed(**params)["frames"]]

    def hold_a_frame(self) -> None:
        """启动一次检查，并在它的第一帧还在模型那里时返回；self.let_go() 让它继续。"""
        self.detector.entered, self.detector.release = threading.Event(), threading.Event()
        self.addCleanup(self.let_go)  # 无论发生什么，线程都必须结束
        self.assertEqual(self.begin().status_code, 202)
        self.assertTrue(self.detector.entered.wait(20))

    def let_go(self) -> None:
        self.detector.release.set()

    def label_files(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in sorted(self.labels.glob("*"))}


class CheckTest(LabelCheckCase):
    def test_nothing_checked_yet(self):
        body = self.client.get("/api/label-check").json()
        self.assertEqual((body["ok"], body["job"]), (True, None))
        self.assertEqual((body["choices"]["confidence"], body["choices"]["iou"]), (0.25, 0.5))
        self.assertTrue(body["choices"]["model_path"].endswith("yolo26.onnx"))  # 配置的默认模型
        self.assertEqual(self.listed(), {"ok": True, "total": 0, "offset": 0, "open": 0, "frames": []})

    def test_the_model_offered_is_the_one_of_auto_labelling(self):
        (self.save_dir / "auto_label.json").write_text(
            json.dumps({"model_path": "D:\\models\\上次的.onnx", "confidence": 0.6, "class_map": {}}), "utf-8")
        choices = self.client.get("/api/label-check").json()["choices"]
        self.assertEqual(choices, {"model_path": "D:\\models\\上次的.onnx", "confidence": 0.25, "iou": 0.5})

    def test_labels_the_model_agrees_with_are_not_listed(self):
        for index in (0, 10):
            self.annotate(self.key, index, [POT, SPOON])
        self.annotate(self.key, 20, [])  # 负样本：模型也什么都没找到
        self.detector.found = {0: [POT_FOUND, SPOON_FOUND], 10: [SPOON_FOUND, POT_FOUND]}
        job = self.check()
        self.assertEqual((job["status"], job["device"], job["error"]), ("finished", "CPU", None))
        self.assertEqual((job["total"], job["done"], job["differing"], job["unreadable"], job["boxes"]), (3, 3, 0, 0, 4))
        self.assertEqual(job["counts"], {"missing": 0, "extra": 0, "class": 0, "shifted": 0})
        self.assertEqual(job["classes"], [
            {"class_id": 0, "labels": 2, "missing": 0, "extra": 0, "wrong": 0, "shifted": 0},
            {"class_id": 1, "labels": 2, "missing": 0, "extra": 0, "wrong": 0, "shifted": 0},
        ])
        self.assertEqual((job["model_path"], job["confidence"], job["iou"], job["video_keys"]),
                         (str(self.model), 0.5, 0.5, [self.key]))
        self.assertIsNotNone(job["finished_at"])
        self.assertEqual(self.listed()["frames"], [])
        self.assertEqual(self.detector.seen, [0, 10, 20])
        self.assertEqual(self.detector.asked, (0.5, {0: 0, 1: 1}))

    def test_what_differs_is_listed_worst_first(self):
        self.annotate(self.key, 0, [POT])  # 模型在同一处说是铲子，还多找到一个
        self.annotate(self.key, 10, [])  # 负样本，模型找到一个：漏标
        self.annotate(self.key, 20, [POT, SPOON])  # 铲子模型没找到：多标
        as_spoon = Detection(1, 0.6, 0.1, 0.2, 0.5, 0.6)
        low = Detection(0, 0.55, 0.7, 0.1, 0.9, 0.3)
        self.detector.found = {0: [as_spoon, SPOON_FOUND], 10: [low], 20: [POT_FOUND]}
        job = self.check()
        self.assertEqual((job["total"], job["done"], job["differing"], job["boxes"]), (3, 3, 3, 3))
        self.assertEqual(job["counts"], {"missing": 2, "extra": 1, "class": 1, "shifted": 0})
        self.assertEqual(job["classes"], [
            {"class_id": 0, "labels": 2, "missing": 1, "extra": 0, "wrong": 1, "shifted": 0},
            {"class_id": 1, "labels": 1, "missing": 1, "extra": 1, "wrong": 0, "shifted": 0},
        ])
        listed = self.listed()
        self.assertEqual((listed["total"], listed["offset"]), (3, 0))
        self.assertEqual([(frame["video_key"], frame["index"], frame["score"], frame["changed"]) for frame in listed["frames"]],
                         [(self.key, 0, 1.4, False), (self.key, 20, 1.0, False), (self.key, 10, 0.55, False)])
        first, second, third = (rounded(frame["differences"]) for frame in listed["frames"])
        self.assertEqual(first, [
            {"id": 0, "state": "open", "kind": "class", "label": {**POT, "confidence": None},
             "found": as_box(as_spoon), "iou": 1.0},
            {"id": 1, "state": "open", "kind": "missing", "label": None, "found": as_box(SPOON_FOUND), "iou": None},
        ])
        self.assertEqual(second, [{"id": 0, "state": "open", "kind": "extra", "label": {**SPOON, "confidence": None},
                                   "found": None, "iou": None}])
        self.assertEqual(third, [{"id": 0, "state": "open", "kind": "missing", "label": None, "found": as_box(low),
                                  "iou": None}])
        self.assertEqual((job["open"], [frame["gone"] for frame in listed["frames"]]), (3, [False] * 3))

    def test_boxes_not_lined_up(self):
        self.annotate(self.key, 0, [box(0, 0.1, 0.1, 0.5, 0.5)])
        self.detector.found = {0: [Detection(0, 0.9, 0.3, 0.1, 0.7, 0.5)]}  # IoU 1/3
        self.assertEqual(self.check()["counts"]["shifted"], 1)
        [frame] = self.listed()["frames"]
        self.assertEqual((frame["differences"][0]["kind"], frame["differences"][0]["iou"], frame["score"]),
                         ("shifted", 0.3333, 0.6667))
        self.assertEqual(self.check(iou=0.3)["differing"], 0)  # 重叠阈值放低：算对上了

    def test_the_model_must_be_sure_enough(self):
        self.annotate(self.key, 0, [])
        self.detector.found = {0: [Detection(0, 0.4, 0.1, 0.2, 0.5, 0.6)]}
        self.assertEqual(self.check(confidence=0.5)["differing"], 0)
        self.assertEqual(self.check(confidence=0.3)["counts"]["missing"], 1)

    def test_only_frames_a_person_annotated_are_compared(self):
        self.assertFails(self.begin(), 422, "LABEL_CHECK_EMPTY")  # 一帧都没标
        self.annotate(self.key, 0, [POT], status="skipped")
        (self.labels / f"{self.key}_000010.auto").write_text("0 0.3 0.4 0.4 0.4 0.9\n", "ascii")  # 待确认
        self.assertFails(self.begin(), 422, "LABEL_CHECK_EMPTY")
        self.annotate(self.key, 20, [POT])
        job = self.check()
        self.assertEqual((job["total"], job["done"], self.detector.seen), (1, 1, [20]))
        self.assertEqual(self.frames(), [20])

    def test_classes_the_model_does_not_know_are_left_out(self):
        """这里有、模型里没有的类别（比如训练之后才加的）：它们的框不比，不会一个个都算成多标。"""
        self.detector.names = {0: "锅"}
        self.annotate(self.key, 0, [POT, SPOON])
        self.annotate(self.key, 10, [SPOON])
        self.detector.found = {0: [POT_FOUND]}
        job = self.check()
        self.assertEqual((job["differing"], job["boxes"], job["skipped_class_ids"], job["skipped_boxes"]), (0, 1, [1], 2))
        self.assertEqual(self.detector.asked[1], {0: 0})

    def test_classes_are_matched_by_name_or_as_auto_labelling_chose(self):
        self.detector.names = {0: "pot", 1: "铲子"}
        self.annotate(self.key, 0, [POT])
        self.detector.found = {0: [POT_FOUND]}
        self.assertEqual(self.check()["skipped_class_ids"], [0])  # 只有铲子同名
        (self.save_dir / "auto_label.json").write_text(
            json.dumps({"model_path": str(self.model), "confidence": 0.5, "class_map": {"pot": 0}}), "utf-8")
        job = self.check()
        self.assertEqual((job["skipped_class_ids"], job["differing"], job["boxes"]), ([], 0, 1))
        self.assertEqual(self.detector.asked[1], {0: 0, 1: 1})

    def test_a_model_with_other_classes_altogether(self):
        self.detector.names = {0: "cat", 1: "dog"}
        self.annotate(self.key, 0, [POT])
        job = self.check()
        self.assertEqual((job["status"], job["done"]), ("failed", 0))
        self.assertIn("对不上", job["error"])

    def test_the_labels_are_left_as_they_are(self):
        self.annotate(self.key, 0, [POT])
        self.annotate(self.key, 10, [SPOON], status="skipped")
        self.annotate(self.key, 20, [])
        before = self.label_files()
        self.detector.found = {0: [SPOON_FOUND], 20: [POT_FOUND]}
        self.assertEqual(self.check()["differing"], 2)
        self.listed()
        self.assertEqual(self.label_files(), before)
        self.assertEqual([frame["status"] for frame in self.client.get(f"/api/videos/{self.key}/frames").json()["frames"]],
                         ["done", "skipped", "done"])

    def test_a_label_file_that_cannot_be_read_is_passed_over(self):
        self.annotate(self.key, 0, [POT])
        self.annotate(self.key, 10, [POT])
        (self.labels / f"{self.key}_000000.txt").write_text("not a label\n", "utf-8")
        self.detector.found = {10: [POT_FOUND]}
        job = self.check()
        self.assertEqual((job["status"], job["total"], job["done"], job["unreadable"], job["differing"]),
                         ("finished", 2, 2, 1, 0))
        self.assertEqual(self.detector.seen, [10])

    def test_a_frame_changed_since_is_compared_again(self):
        self.annotate(self.key, 0, [POT, SPOON])
        self.annotate(self.key, 10, [POT])
        self.annotate(self.key, 20, [POT])
        self.assertEqual(self.check()["open"], 3)  # 模型什么都没找到：都是多标
        seen = len(self.detector.seen)

        def now() -> dict[int, tuple]:
            return {frame["index"]: (frame["changed"], frame["gone"], [item["state"] for item in frame["differences"]])
                    for frame in self.listed()["frames"]}

        self.assertEqual(now(), {0: (False, False, ["open", "open"]), 10: (False, False, ["open"]),
                                 20: (False, False, ["open"])})
        self.annotate(self.key, 0, [POT])  # 在标注工作台删掉了一个：还差一处
        self.annotate(self.key, 10, [POT])  # 原样再存一遍：没变
        self.annotate(self.key, 20, [POT], status="skipped")  # 跳过了：不再是已标注的帧
        # 改之前读到的汇总还是旧的；列表读的时候把这一页重新比了，它带的数已经是新的
        self.assertEqual(self.client.get("/api/label-check").json()["job"]["open"], 3)
        listed = self.listed()
        self.assertEqual(listed["open"], 2)
        self.assertEqual(now(), {0: (True, False, ["open"]), 10: (False, False, ["open"]), 20: (True, True, [])})
        # 还差着的那一处留着原来的编号；不用再跑模型
        first = next(frame for frame in listed["frames"] if frame["index"] == 0)
        self.assertEqual([(item["id"], item["label"]["class_id"]) for item in first["differences"]], [(0, 0)])
        self.assertEqual(len(self.detector.seen), seen)
        self.assertEqual(self.client.get("/api/label-check").json()["job"]["open"], 2)
        # 全改好了：这一帧留在列表里，没有差异了；汇总还是检查时比出来的
        self.annotate(self.key, 0, [])
        self.assertEqual(now()[0], (True, False, []))
        job = self.client.get("/api/label-check").json()["job"]
        self.assertEqual((job["open"], job["differing"], job["counts"]["extra"]), (1, 3, 4))
        # 取消跳过：又是要比的帧了
        self.annotate(self.key, 20, [POT])
        self.assertEqual(now()[20], (False, False, ["open"]))

    def test_a_frame_that_cannot_be_read_since_has_nothing_to_deal_with(self):
        self.annotate(self.key, 0, [POT])
        self.annotate(self.key, 10, [POT])
        self.check()  # 两帧都是多标
        (self.labels / f"{self.key}_000000.txt").write_text("not a label\n", "utf-8")  # 之后被手工改坏了
        deleted = self.client.post(f"/api/videos/{self.key}/frames/delete", json={"indexes": [10]})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual({frame["index"]: (frame["changed"], frame["gone"], frame["differences"])
                          for frame in self.listed()["frames"]}, {0: (True, True, []), 10: (True, True, [])})
        self.assertEqual(self.client.get("/api/label-check").json()["job"]["open"], 0)

    def test_a_new_check_replaces_the_old_one(self):
        self.annotate(self.key, 0, [POT])
        self.assertEqual(self.check()["differing"], 1)
        self.detector.found = {0: [POT_FOUND]}
        self.assertEqual(self.check()["differing"], 0)
        self.assertEqual(self.frames(), [])


SPOON_AS_POT = Detection(1, 0.6, 0.1, 0.2, 0.5, 0.6)  # 在锅的位置上说是铲子
SPOON_ASIDE = Detection(1, 0.8, 0.75, 0.6, 1.0, 0.9)  # 和标注的铲子重叠 0.375：没对齐


class FixTest(LabelCheckCase):
    """在结果上处理差异：按模型的改标注、说不改、撤销。"""

    def setUp(self):
        super().setUp()
        self.annotate(self.key, 0, [POT, SPOON])  # 模型：锅那里是铲子（类别不同），铲子偏了（没对齐）
        self.annotate(self.key, 10, [])  # 模型找到一个锅：漏标
        self.annotate(self.key, 20, [POT, SPOON])  # 模型只找到锅：铲子多标
        self.detector.found = {0: [SPOON_AS_POT, SPOON_ASIDE], 10: [POT_FOUND], 20: [POT_FOUND]}
        job = self.check()
        self.assertEqual((job["differing"], job["open"], job["counts"]),
                         (3, 3, {"missing": 1, "extra": 1, "class": 1, "shifted": 1}))
        self.before = self.label_files()

    def act(self, index: int, action: str, differences: list[int] | None = None, *, key: str | None = None):
        body = {"action": action} | ({} if differences is None else {"differences": differences})
        return self.client.post(f"/api/label-check/frames/{key or self.key}/{index}", json=body)

    def done(self, index: int, action: str, differences: list[int] | None = None) -> dict:
        response = self.act(index, action, differences)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["ok"], body["frame"]["video_key"], body["frame"]["index"]), (True, self.key, index))
        return body

    def boxes(self, index: int) -> list[tuple]:
        """这一帧现在的标注框：(类别, x1, y1, x2, y2)，按位置排。"""
        annotation = self.client.get(f"/api/videos/{self.key}/frames/{index}/annotation").json()
        self.assertEqual(annotation["status"], "done")
        return sorted((item["class_id"], *(round(item[name], 4) for name in ("x1", "y1", "x2", "y2")))
                      for item in annotation["boxes"])

    @staticmethod
    def states(frame: dict) -> list[tuple[int, str, str]]:
        return [(item["id"], item["kind"], item["state"]) for item in frame["differences"]]

    def frame(self, index: int) -> dict:
        return next(frame for frame in self.listed()["frames"] if frame["index"] == index)

    def test_the_labels_changed_as_the_model_says(self):
        self.assertEqual(self.states(self.frame(0)), [(0, "class", "open"), (1, "shifted", "open")])
        body = self.done(0, "apply")  # 这一帧的每一处
        # 类别改成模型说的（位置不动），框换成模型的（类别不动）
        self.assertEqual(self.boxes(0), [(1, 0.1, 0.2, 0.5, 0.6), (1, 0.75, 0.6, 1.0, 0.9)])
        self.assertEqual(self.states(body["frame"]), [(0, "class", "applied"), (1, "shifted", "applied")])
        self.assertEqual((body["frame"]["changed"], body["frame"]["gone"], body["job"]["open"]), (True, False, 2))
        # 漏标的加上模型的框，多标的删掉
        self.assertEqual(self.states(self.done(10, "apply", [0])["frame"]), [(0, "missing", "applied")])
        self.assertEqual(self.boxes(10), [(0, 0.1, 0.2, 0.5, 0.6)])
        body = self.done(20, "apply")
        self.assertEqual(self.boxes(20), [(0, 0.1, 0.2, 0.5, 0.6)])
        self.assertEqual((self.states(body["frame"]), body["job"]["open"]), ([(0, "extra", "applied")], 0))
        # 标注文件里没有置信度：还是训练能读的五列
        for path in self.labels.glob("*.txt"):
            self.assertTrue(all(len(line.split()) == 5 for line in path.read_text("ascii").splitlines()), path.name)
        # 处理过的帧留在原来的位置；汇总是检查时比出来的，不跟着变
        listed = self.listed()
        self.assertEqual([(frame["index"], frame["changed"]) for frame in listed["frames"]],
                         [(0, True), (20, True), (10, True)])
        self.assertEqual([state for frame in listed["frames"] for _, _, state in self.states(frame)], ["applied"] * 4)
        job = self.client.get("/api/label-check").json()["job"]
        self.assertEqual((job["differing"], job["open"], job["counts"]),
                         (3, 0, {"missing": 1, "extra": 1, "class": 1, "shifted": 1}))
        self.assertEqual(self.listed(open_only=True), {"ok": True, "total": 0, "offset": 0, "open": 0, "frames": []})
        # 用同一个模型再检查一遍：都对上了
        self.assertEqual(self.check()["differing"], 0)

    def test_one_difference_at_a_time(self):
        body = self.done(0, "apply", [1])
        self.assertEqual(self.states(body["frame"]), [(0, "class", "open"), (1, "shifted", "applied")])
        self.assertEqual(self.boxes(0), [(0, 0.1, 0.2, 0.5, 0.6), (1, 0.75, 0.6, 1.0, 0.9)])
        self.assertEqual(body["job"]["open"], 3)  # 这一帧还有一处
        body = self.done(0, "apply", [0])
        self.assertEqual((self.states(body["frame"]), body["job"]["open"]),
                         ([(0, "class", "applied"), (1, "shifted", "applied")], 2))

    def test_undone(self):
        for index in (0, 10, 20):
            self.done(index, "apply")
        self.assertNotEqual(self.label_files(), self.before)
        body = self.done(0, "undo", [0])  # 只撤销一处
        self.assertEqual(self.states(body["frame"]), [(0, "class", "open"), (1, "shifted", "applied")])
        self.assertEqual(self.boxes(0), [(0, 0.1, 0.2, 0.5, 0.6), (1, 0.75, 0.6, 1.0, 0.9)])
        for index in (0, 10, 20):
            body = self.done(index, "undo")
        self.assertEqual(body["job"]["open"], 3)
        self.assertEqual(self.label_files(), self.before)  # 一个字不差地回来了
        self.assertEqual([self.states(frame) for frame in self.listed()["frames"]],
                         [[(0, "class", "open"), (1, "shifted", "open")], [(0, "extra", "open")], [(0, "missing", "open")]])
        self.assertEqual([frame["changed"] for frame in self.listed()["frames"]], [False] * 3)

    def test_what_was_removed_goes_back_where_it_was(self):
        """多标的删掉再撤销：删掉的框回到标注文件里原来的那一行，不是排到最后。"""
        cup, lid = box(1, 0.0, 0.7, 0.2, 0.95), box(0, 0.7, 0.0, 0.95, 0.2)
        self.annotate(self.key, 20, [cup, POT, lid, SPOON])  # 模型只找到锅：另外三个都是多标
        self.check()
        path = self.labels / f"{self.key}_000020.txt"
        before = path.read_bytes()
        self.assertEqual(self.states(self.frame(20)), [(0, "extra", "open"), (1, "extra", "open"), (2, "extra", "open")])
        self.done(20, "apply")  # 三处一起删
        self.assertEqual(self.boxes(20), [(0, 0.1, 0.2, 0.5, 0.6)])
        self.done(20, "undo")  # 一起撤销
        self.assertEqual(path.read_bytes(), before)
        # 一处一处删，换个顺序一处一处撤销：中间那个框也回到原来的那一行
        self.done(20, "apply", [1])
        self.done(20, "apply", [0])
        self.assertEqual(len(path.read_text("ascii").splitlines()), 2)
        self.done(20, "undo", [0])
        self.done(20, "undo", [1])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.frame(20)["changed"], False)

    def test_a_label_kept_as_it_is(self):
        body = self.done(0, "keep", [0])
        self.assertEqual((self.states(body["frame"]), body["job"]["open"]),
                         ([(0, "class", "kept"), (1, "shifted", "open")], 3))
        body = self.done(0, "keep")  # 剩下的每一处
        self.assertEqual((self.states(body["frame"]), body["frame"]["changed"], body["job"]["open"]),
                         ([(0, "class", "kept"), (1, "shifted", "kept")], False, 2))
        self.assertEqual(self.label_files(), self.before)  # 标注文件不动
        self.assertEqual([frame["index"] for frame in self.listed(open_only=True)["frames"]], [20, 10])
        self.assertEqual(self.frames(), [0, 20, 10])
        # 说过不改的一处，标注在别处改了、它还差着：还是不改
        self.annotate(self.key, 0, [POT, SPOON, box(0, 0.0, 0.0, 0.05, 0.05)])
        self.assertEqual(self.states(self.frame(0)), [(0, "class", "kept"), (1, "shifted", "kept"), (2, "extra", "open")])
        # 撤销：重新算没处理
        body = self.done(0, "undo", [1])
        self.assertEqual(self.states(body["frame"]), [(0, "class", "kept"), (1, "shifted", "open"), (2, "extra", "open")])
        body = self.done(0, "undo")
        self.assertEqual([state for _, _, state in self.states(body["frame"])], ["open"] * 3)

    def test_kept_and_applied_together_are_undone_together(self):
        self.done(0, "keep", [0])
        self.done(0, "apply", [1])
        body = self.done(0, "undo")
        self.assertEqual(self.states(body["frame"]), [(0, "class", "open"), (1, "shifted", "open")])
        self.assertEqual(self.label_files(), self.before)

    def test_boxes_of_classes_the_model_does_not_know_stay(self):
        self.add_classes("碗")  # 模型里没有的类别
        bowl = box(2, 0.0, 0.0, 0.05, 0.05)
        self.annotate(self.key, 10, [bowl])
        self.assertEqual(self.check()["skipped_boxes"], 1)
        self.done(10, "apply")
        self.assertEqual(self.boxes(10), [(0, 0.1, 0.2, 0.5, 0.6), (2, 0.0, 0.0, 0.05, 0.05)])
        self.done(10, "undo")
        self.assertEqual(self.boxes(10), [(2, 0.0, 0.0, 0.05, 0.05)])

    def test_what_was_changed_here_and_then_elsewhere(self):
        self.done(10, "apply")  # 加上了模型的锅
        self.annotate(self.key, 10, [])  # 在标注工作台又删掉了：又差着了
        self.assertEqual(self.states(self.frame(10)), [(0, "missing", "open")])
        self.done(10, "apply")
        self.annotate(self.key, 10, [box(0, 0.1, 0.2, 0.52, 0.6)])  # 在标注工作台把那个框挪了一点：还对得上
        self.assertEqual(self.states(self.frame(10)), [(0, "missing", "applied")])
        # 撤销不了：当时加上的那个框已经不是那个样子了
        body = self.assertFails(self.act(10, "undo"), 409, "FRAME_CONFLICT")
        self.assertIn("标注工作台", body["detail"])
        self.assertEqual(self.boxes(10), [(0, 0.1, 0.2, 0.52, 0.6)])

    def test_what_cannot_be_done(self):
        self.assertFails(self.act(5, "apply"), 404, "FRAME_NOT_FOUND")  # 没有这一帧
        self.assertFails(self.act(0, "apply", key="nobody_00000000"), 404, "FRAME_NOT_FOUND")
        self.assertFails(self.act(0, "apply", [7]), 409, "FRAME_CONFLICT")  # 没有这一处
        self.assertFails(self.act(0, "undo", [0]), 409, "FRAME_CONFLICT")  # 还没处理过
        self.done(0, "apply", [0])
        self.assertFails(self.act(0, "apply", [0, 1]), 409, "FRAME_CONFLICT")  # 其中一处已经处理过：一处都不改
        self.assertFails(self.act(0, "keep", [0]), 409, "FRAME_CONFLICT")
        self.assertEqual(self.boxes(0), [(1, 0.1, 0.2, 0.5, 0.6), (1, 0.6, 0.6, 0.9, 0.9)])
        for wrong in ({"action": "delete"}, {"action": "apply", "differences": []}, {"action": "apply", "differences": [-1]},
                      {"differences": [0]}, {"action": "apply", "version": "x"}):
            response = self.client.post(f"/api/label-check/frames/{self.key}/0", json=wrong)
            self.assertFails(response, 422, "VALIDATION_ERROR")
        # 不再是已标注的帧
        self.annotate(self.key, 20, [POT, SPOON], status="skipped")
        self.assertFails(self.act(20, "apply"), 409, "FRAME_CONFLICT")
        deleted = self.client.post(f"/api/videos/{self.key}/frames/delete", json={"indexes": [10]})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertFails(self.act(10, "apply"), 409, "FRAME_CONFLICT")
        self.assertEqual(self.client.get("/api/label-check").json()["job"]["open"], 1)

    def test_a_label_box_changed_elsewhere_is_not_touched(self):
        # 页面上还显示着旧的差异时，标注在别处改了：指的那一处不在了，什么都不改
        self.annotate(self.key, 20, [POT, box(1, 0.6, 0.6, 0.95, 0.95)])
        before = self.label_files()
        self.assertFails(self.act(20, "apply", [0]), 409, "FRAME_CONFLICT")
        self.assertEqual(self.label_files(), before)
        # 重新比出来的是新的那一处：可以处理
        frame = self.frame(20)
        self.assertEqual(self.states(frame), [(1, "extra", "open")])
        self.done(20, "apply", [1])
        self.assertEqual(self.boxes(20), [(0, 0.1, 0.2, 0.5, 0.6)])

    def test_nothing_checked_since_the_backend_started(self):
        runtime = self.client.app.state.runtime
        with patch.object(runtime.label_check_worker, "job", return_value=None):
            self.assertFails(self.act(0, "apply"), 404, "FRAME_NOT_FOUND")

    def test_while_the_check_is_still_running(self):
        self.hold_a_frame()  # 新的一次检查停在第 0 帧：还没有结果
        self.assertFails(self.act(0, "apply"), 404, "FRAME_NOT_FOUND")
        self.let_go()
        self.wait_for_run()
        self.done(0, "apply")

    def test_only_what_is_still_open(self):
        self.done(0, "apply", [0])
        self.done(20, "keep")
        self.assertEqual([frame["index"] for frame in self.listed(open_only=True)["frames"]], [0, 10])
        # 种类、类别要落在还没处理的那一处上
        self.assertEqual([frame["index"] for frame in self.listed(open_only=True, kind="class")["frames"]], [])
        self.assertEqual([frame["index"] for frame in self.listed(open_only=True, kind="shifted")["frames"]], [0])
        self.assertEqual([frame["index"] for frame in self.listed(open_only=True, class_id=0)["frames"]], [10])
        # 不只看没处理的：按检查时的差异，处理过的也在
        self.assertEqual([frame["index"] for frame in self.listed(kind="class")["frames"]], [0])
        self.assertEqual([frame["index"] for frame in self.listed(kind="extra")["frames"]], [20])


class FilterTest(LabelCheckCase):
    def setUp(self):
        super().setUp()
        self.other = self.import_video(name="客厅.mp4", frames=30, fps=10, seed=3)["key"]
        self.annotate(self.key, 0, [POT])  # 模型说是铲子
        self.annotate(self.key, 10, [])  # 模型找到一个锅
        self.annotate(self.key, 20, [SPOON])  # 模型没找到
        self.annotate(self.other, 0, [POT, SPOON])  # 模型都没找到
        self.detector.found = {0: [Detection(1, 0.6, 0.1, 0.2, 0.5, 0.6)], 10: [Detection(0, 0.7, 0.1, 0.2, 0.5, 0.6)]}
        # 另一个视频的第 0 帧画面一样（方块在同一处）：只让第一个视频的帧有框
        found = self.detector.found
        seen: list[int] = []

        def detect(detector, image, confidence, classes):
            index = round(int(np.argmax(image[80, :, 2] > 128)) / 5)
            seen.append(index)
            return found.get(index, []) if len(seen) <= 3 else []

        self.detector.detect = detect
        job = self.check(video_keys=[self.key, self.other])
        self.assertEqual((job["total"], job["differing"], job["video_keys"]), (4, 4, [self.key, self.other]))

    def places(self, **params) -> list[tuple[str, int]]:
        return [(frame["video_key"], frame["index"]) for frame in self.listed(**params)["frames"]]

    def test_worst_first(self):
        # 2.0：两个多标；1.0：一个多标；0.7、0.6：模型的置信度
        self.assertEqual(self.places(), [(self.other, 0), (self.key, 20), (self.key, 10), (self.key, 0)])

    def test_by_kind(self):
        self.assertEqual(self.places(kind="extra"), [(self.other, 0), (self.key, 20)])
        self.assertEqual(self.places(kind="missing"), [(self.key, 10)])
        self.assertEqual(self.places(kind="class"), [(self.key, 0)])
        self.assertEqual(self.places(kind="shifted"), [])
        self.assertFails(self.client.get("/api/label-check/frames", params={"kind": "wrong"}), 422, "VALIDATION_ERROR")

    def test_by_class(self):
        # 锅：标成锅而模型说是铲子的、模型找到的锅、没找到的锅
        self.assertEqual(self.places(class_id=0), [(self.other, 0), (self.key, 10), (self.key, 0)])
        # 铲子：标注的铲子没找到的，和模型说是铲子的
        self.assertEqual(self.places(class_id=1), [(self.other, 0), (self.key, 20), (self.key, 0)])
        self.assertEqual(self.places(class_id=7), [])

    def test_a_kind_and_a_class_are_one_difference(self):
        self.assertEqual(self.places(kind="extra", class_id=1), [(self.other, 0), (self.key, 20)])
        self.assertEqual(self.places(kind="missing", class_id=1), [])  # 漏标的是锅
        self.assertEqual(self.places(kind="class", class_id=1), [(self.key, 0)])

    def test_one_frame_with_two_kinds(self):
        # 模型每一帧都只找到一个锅：第 10、20 帧都是漏了锅、多标了铲子（第 0 帧对上了）。
        # 「漏标的铲子」「多标的锅」都没有：种类和类别要落在同一处差异上
        self.annotate(self.key, 10, [SPOON])
        self.detector.detect = lambda detector, image, confidence, classes: [POT_FOUND]
        self.check(video_keys=[self.key])
        self.assertEqual(self.places(kind="missing", class_id=0), [(self.key, 10), (self.key, 20)])
        self.assertEqual(self.places(kind="missing", class_id=1), [])
        self.assertEqual(self.places(kind="extra", class_id=1), [(self.key, 10), (self.key, 20)])
        self.assertEqual(self.places(kind="extra", class_id=0), [])

    def test_by_video(self):
        self.assertEqual(self.places(video_key=self.other), [(self.other, 0)])
        self.assertEqual(self.places(video_key=self.key, kind="extra"), [(self.key, 20)])
        self.assertEqual(self.places(video_key="没有这个"), [])

    def test_page_by_page(self):
        first = self.listed(limit=3)
        self.assertEqual((first["total"], len(first["frames"])), (4, 3))
        rest = self.listed(limit=3, offset=3)
        self.assertEqual((rest["total"], rest["offset"], [frame["index"] for frame in rest["frames"]]), (4, 3, [0]))
        self.assertEqual(self.listed(offset=10)["frames"], [])
        self.assertEqual(self.listed(kind="extra", limit=1)["total"], 2)


class RunTest(LabelCheckCase):
    def setUp(self):
        super().setUp()
        for index in (0, 10, 20):
            self.annotate(self.key, index, [POT])

    def test_one_check_at_a_time(self):
        self.hold_a_frame()
        job = self.client.get("/api/label-check").json()["job"]
        self.assertEqual((job["status"], job["done"], job["total"], job["finished_at"]), ("running", 0, 3, None))
        self.assertFails(self.begin(), 409, "LABEL_CHECK_BUSY")
        self.let_go()
        self.assertEqual(self.wait_for_run()["status"], "finished")
        self.assertEqual(self.check()["status"], "finished")  # 完了就能再来

    def test_stopping_keeps_what_was_compared(self):
        self.hold_a_frame()
        stopped = self.client.delete("/api/label-check")
        self.assertEqual(stopped.status_code, 200, stopped.text)
        self.let_go()
        job = self.wait_for_run()
        self.assertEqual((job["status"], job["done"], job["total"], job["differing"]), ("cancelled", 1, 3, 1))
        self.assertEqual(self.frames(), [0])
        self.assertEqual(self.client.delete("/api/label-check").json()["job"]["status"], "cancelled")  # 没在检查：不做什么

    def test_a_frame_skipped_after_the_start_is_not_compared(self):
        self.hold_a_frame()  # 停在第 0 帧
        self.annotate(self.key, 20, [POT], status="skipped")  # 检查开始后才跳过的
        self.let_go()
        job = self.wait_for_run()
        self.assertEqual((job["status"], job["total"], job["done"], job["differing"], job["boxes"]),
                         ("finished", 3, 3, 2, 2))
        self.assertEqual(self.frames(), [0, 10])

    def test_what_is_found_can_be_read_while_it_runs(self):
        self.detector.entered, self.detector.release = threading.Event(), threading.Event()
        self.addCleanup(self.let_go)
        calls = []
        original = self.detector.detect

        def detect(detector, image, confidence, classes):
            calls.append(1)
            if len(calls) == 2:  # 第一帧直接过，停在第二帧
                return original(detector, image, confidence, classes)
            return []

        self.detector.detect = detect
        self.assertEqual(self.begin().status_code, 202)
        self.assertTrue(self.detector.entered.wait(20))
        job = self.client.get("/api/label-check").json()["job"]
        self.assertEqual((job["status"], job["done"], job["differing"], job["counts"]["extra"]), ("running", 1, 1, 1))
        self.assertEqual(self.frames(), [0])

    def test_other_work_on_the_graphics_card_waits_for_it(self):
        self.hold_a_frame()
        auto = self.client.post("/api/auto-label", json={"model_path": str(self.model), "confidence": 0.5,
                                                          "video_keys": [self.key], "class_map": {"锅": 0}})
        self.assertFails(auto, 409, "LABEL_CHECK_BUSY")
        self.assertFails(self.client.post("/api/whack/connect", json={}), 409, "LABEL_CHECK_BUSY")
        detect = self.client.post("/api/video-detect", json={"source_id": "vdsrc_000000000000"})
        self.assertFails(detect, 409, "LABEL_CHECK_BUSY")

    def test_not_started_while_auto_labelling(self):
        worker = self.client.app.state.runtime.auto_label_worker
        with patch.object(worker, "active_status", return_value="running"):
            self.assertFails(self.begin(), 409, "AUTO_LABEL_BUSY")
        self.assertIsNone(self.client.get("/api/label-check").json()["job"])

    def test_not_started_while_a_video_is_detected(self):
        with patch.object(self.client.app.state.runtime.video_detect, "is_busy", return_value=True):
            self.assertFails(self.begin(), 409, "VIDEO_DETECT_BUSY")

    def test_not_started_while_whack_holds_the_device(self):
        engine = self.client.app.state.runtime.whack
        self.assertFalse(engine.holds_model)
        with patch.object(type(engine), "holds_model", new_callable=PropertyMock, return_value=True):
            body = self.assertFails(self.begin(), 409, "WHACK_BUSY")
        self.assertIn("断开", body["detail"])
        self.assertEqual(self.check()["status"], "finished")

    def test_a_model_that_cannot_be_loaded(self):
        self.detector.failure = errors.model_invalid("无法加载模型 模型.onnx：文件损坏，或不是 ONNX 模型")
        job = self.check()
        self.assertEqual((job["status"], job["done"], job["device"]), ("failed", 0, None))
        self.assertEqual(job["error"], "无法加载模型 模型.onnx：文件损坏，或不是 ONNX 模型")
        self.assertIsNotNone(job["finished_at"])

    def test_a_failure_nobody_expected(self):
        self.detector.failure = RuntimeError("boom")
        job = self.check()
        self.assertEqual((job["status"], job["error"]), ("failed", "标注质检失败，请查看后端日志"))

    def test_requests_that_cannot_be_checked(self):
        self.assertFails(self.begin(model_path=str(self.temp / "没有.onnx")), 404, "MODEL_NOT_FOUND")
        self.assertFails(self.begin(model_path="relative.onnx"), 404, "MODEL_NOT_FOUND")
        self.assertFails(self.begin(video_keys=["nobody_00000000"]), 404, "VIDEO_NOT_FOUND")
        for changes in ({"video_keys": []}, {"confidence": 0.0}, {"confidence": 1.0}, {"iou": 0.05}, {"iou": 0.95},
                        {"model_path": ""}, {"class_map": {"锅": 0}}):
            with self.subTest(changes):
                self.assertFails(self.begin(**changes), 422, "VALIDATION_ERROR")
        self.assertIsNone(self.client.get("/api/label-check").json()["job"])

    def test_the_model_the_dataset_page_names_is_found_in_the_repository(self):
        # 「生成数据集」页给出的是相对仓库的写法：页面上「刚导出的」「默认」填进来的就是它
        repo = self.temp / "仓库"
        exported = repo / "runs" / "train" / "weights" / "best.onnx"
        exported.parent.mkdir(parents=True)
        exported.write_bytes(b"read by the fake detector only")
        with patch("app.services.train_export.REPO_ROOT", repo):
            job = self.check(model_path="runs/train/weights/best.onnx")
            self.assertFails(self.begin(model_path="runs/best.onnx"), 404, "MODEL_NOT_FOUND")
        self.assertEqual((job["status"], job["model_path"]), ("finished", str(exported.resolve())))

    def test_the_overlap_wanted_has_a_default(self):
        response = self.client.post("/api/label-check", json={"model_path": str(self.model), "confidence": 0.5,
                                                              "video_keys": [self.key]})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.wait_for_run()["iou"], 0.5)

    def test_a_video_named_twice_is_checked_once(self):
        self.assertEqual(self.check(video_keys=[self.key, self.key])["total"], 3)


if __name__ == "__main__":
    unittest.main()
