"""自动标注: what a model finds is a suggestion until a person confirms it."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.clients.detector import Detection
from app.core import errors
from tests.support import AppCase, box

try:
    import onnxruntime  # noqa: F401

    from tests.onnx_models import save_colour_model
except ImportError:
    save_colour_model = None


class FakeDetector:
    """Stands in for OnnxDetector: finds one pot per frame unless the test says otherwise."""

    names = {0: "pot", 1: "spoon", 2: "spoon"}
    device = "CPU"
    failure: Exception | None = None
    found = [Detection(0, 0.9, 0.1, 0.2, 0.5, 0.6)]
    entered: threading.Event | None = None  # set when a frame has arrived
    release: threading.Event | None = None  # the frame is answered only then
    loads = 0  # how often a model was loaded
    asked: dict[int, int] | None = None  # the classes of the latest detect()

    def __init__(self, path, *, use_gpu, device_id):
        type(self).loads += 1
        if self.failure is not None:
            raise self.failure

    def detect(self, image, confidence, classes):
        assert image.shape == (180, 320, 3)
        type(self).asked = dict(classes)
        if self.entered is not None:
            self.entered.set()
            assert self.release.wait(20)
        return [found for found in self.found if found.class_id in classes.values()]


class AutoLabelCase(AppCase):
    def setUp(self):
        super().setUp()
        self.add_classes("锅", "铲子")
        self.key = self.import_video(frames=30, fps=10)["key"]  # frames 0, 10, 20
        self.labels = self.save_dir / "labels" / self.key
        self.model = self.temp / "模型.onnx"
        self.model.write_bytes(b"read by the fake detector only")
        self.detector = type("Detector", (FakeDetector,), {})  # every test changes its own copy
        patcher = patch("app.services.auto_label.OnnxDetector", self.detector)
        patcher.start()
        self.addCleanup(patcher.stop)

    def begin(self, **changes):
        body = {"model_path": str(self.model), "confidence": 0.5, "video_keys": [self.key], "class_map": {"pot": 0}}
        return self.client.post("/api/auto-label", json=body | changes)

    def wait_for_run(self) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            job = self.client.get("/api/auto-label").json()["job"]
            if job["status"] not in ("loading", "running"):
                return job
            time.sleep(0.01)
        self.fail("auto-labelling did not end")

    def run_model(self, **changes) -> dict:
        response = self.begin(**changes)
        self.assertEqual(response.status_code, 202, response.text)
        return self.wait_for_run()

    def hold_a_frame(self) -> None:
        """Start a run and return while its first frame is with the model; self.let_go() lets it continue."""
        self.detector.entered, self.detector.release = threading.Event(), threading.Event()
        self.addCleanup(self.let_go)  # whatever happens, the thread has to end
        self.assertEqual(self.begin().status_code, 202)
        self.assertTrue(self.detector.entered.wait(20))

    def let_go(self) -> None:
        self.detector.release.set()

    def read(self, index: int) -> dict:
        return self.client.get(f"/api/videos/{self.key}/frames/{index}/annotation").json()

    def put(self, index: int, version: str, status: str, boxes: list[dict]):
        url = f"/api/videos/{self.key}/frames/{index}/annotation"
        return self.client.put(url, json={"version": version, "status": status, "boxes": boxes})

    def statuses(self) -> list[str]:
        return [frame["status"] for frame in self.client.get(f"/api/videos/{self.key}/frames").json()["frames"]]

    def files(self) -> list[str]:
        return sorted(path.name.removeprefix(f"{self.key}_") for path in self.labels.glob("*"))


class SuggestionTest(AutoLabelCase):
    def test_what_the_model_finds_waits_for_a_person(self):
        job = self.run_model()
        self.assertEqual((job["status"], job["device"], job["error"]), ("finished", "CPU", None))
        self.assertEqual((job["total"], job["done"], job["labelled"], job["boxes"]), (3, 3, 3, 3))
        self.assertEqual(self.statuses(), ["suggested"] * 3)
        self.assertEqual(self.files(), ["000000.auto", "000010.auto", "000020.auto"])
        text = (self.labels / f"{self.key}_000010.auto").read_text("utf-8")
        self.assertEqual(text, "0 0.300000 0.400000 0.400000 0.400000 0.900000\n")
        frame = self.read(10)
        self.assertEqual((frame["status"], frame["boxes"][0]["confidence"]), ("suggested", 0.9))
        video = self.client.get("/api/videos").json()["videos"][0]
        self.assertEqual((video["done_count"], video["suggested_count"], video["skipped_count"]), (0, 3, 0))

    def test_only_confirmed_frames_get_into_the_dataset(self):
        self.annotate(self.key, 0, [box()])
        self.annotate(self.key, 10, [box()])
        self.run_model()
        response = self.client.post("/api/dataset", json={"video_keys": [self.key]})
        self.assertEqual(response.status_code, 200, response.text)
        listed = [(self.save_dir / name).read_text("utf-8").count("\n") for name in ("train.txt", "val.txt")]
        self.assertEqual(listed, [1, 1])
        self.assertEqual(self.client.get("/api/classes/usage").json()["boxes"], {"0": 2})

    def test_frames_a_person_decided_are_left_alone(self):
        self.annotate(self.key, 0, [])
        self.annotate(self.key, 10, [], status="skipped")
        before = self.files()
        self.assertEqual(self.run_model()["total"], 1)
        self.assertEqual(self.statuses(), ["done", "skipped", "suggested"])
        self.assertEqual(self.files(), sorted([*before, "000020.auto"]))

    def test_confirming_and_taking_it_back(self):
        self.run_model()
        frame = self.read(10)
        self.detector.found = [Detection(0, 0.6, 0.2, 0.2, 0.4, 0.4)]
        done = self.put(10, frame["version"], "done", [{**frame["boxes"][0], "x2": 0.7}])
        self.assertEqual((done.status_code, done.json()["status"]), (200, "done"))
        self.assertIsNone(done.json()["boxes"][0]["confidence"])
        self.assertEqual(self.files(), ["000000.auto", "000010.txt", "000020.auto"])
        self.assertEqual((self.labels / f"{self.key}_000010.txt").read_text("utf-8").count(" "), 4)  # 5 columns
        back = self.put(10, done.json()["version"], "suggested", frame["boxes"])
        self.assertEqual((back.json()["status"], back.json()["version"]), ("suggested", frame["version"]))
        self.assertEqual(self.read(10), frame)
        self.assertEqual(self.files(), ["000000.auto", "000010.auto", "000020.auto"])
        self.assertFails(self.put(10, frame["version"], "suggested", []), 422, "VALIDATION_ERROR")
        self.put(10, frame["version"], "pending", [])
        self.assertEqual(self.statuses()[1], "pending")
        self.put(0, self.read(0)["version"], "skipped", [])
        self.assertEqual(self.files(), ["000000.skip", "000020.auto"])

    def test_a_suggestion_never_gets_in_the_way_of_a_person(self):
        opened = self.read(10)["version"]
        self.run_model()
        self.assertEqual(self.put(10, opened, "done", [box(1)]).status_code, 200)  # drawn before the model came
        self.hold_a_frame()  # frame 0
        self.assertEqual(self.put(0, self.read(0)["version"], "done", [box(1)]).status_code, 200)
        self.let_go()
        job = self.wait_for_run()
        self.assertEqual((job["total"], job["done"], job["labelled"]), (2, 2, 1))
        self.assertEqual(self.statuses(), ["done", "done", "suggested"])
        self.assertEqual(self.read(0)["boxes"][0]["class_id"], 1)

    def test_another_run_replaces_the_suggestions(self):
        self.run_model()
        self.detector.found = [Detection(1, 0.7, 0.1, 0.1, 0.2, 0.2)]
        self.run_model(class_map={"spoon": 1})
        self.assertEqual([entry["class_id"] for entry in self.read(0)["boxes"]], [1])
        self.detector.found = []
        job = self.run_model()
        self.assertEqual((job["done"], job["labelled"], job["boxes"]), (3, 0, 0))
        self.assertEqual((self.statuses(), self.files()), (["pending"] * 3, []))

    def test_all_at_once(self):
        self.run_model()
        self.annotate(self.key, 0, [box(1)])
        url = f"/api/videos/{self.key}/suggestions"
        self.assertEqual(self.client.post(f"{url}/confirm").json()["frames"], 2)
        self.assertEqual(self.statuses(), ["done"] * 3)
        self.assertEqual(self.files(), ["000000.txt", "000010.txt", "000020.txt"])
        self.assertEqual(self.client.post(f"{url}/confirm").json()["frames"], 0)
        for index in (10, 20):
            self.annotate(self.key, index, [], status="pending")
        self.run_model()
        self.assertEqual(self.client.delete(url).json()["frames"], 2)
        self.assertEqual((self.statuses(), self.files()), (["done", "pending", "pending"], ["000000.txt"]))
        self.assertFails(self.client.delete("/api/videos/nope/suggestions"), 404, "VIDEO_NOT_FOUND")
        self.assertFails(self.client.post("/api/videos/nope/suggestions/confirm"), 404, "VIDEO_NOT_FOUND")

    def test_a_class_that_suggestions_use_cannot_be_deleted(self):
        self.detector.found = [Detection(1, 0.7, 0.1, 0.1, 0.2, 0.2)]
        self.run_model(class_map={"spoon": 1})
        body = self.assertFails(self.client.delete("/api/classes/1"), 409, "CLASS_IN_USE")
        self.assertIn("3 个自动标注的待确认框", body["detail"])
        self.client.delete(f"/api/videos/{self.key}/suggestions")
        self.assertEqual(self.client.delete("/api/classes/1").status_code, 200)

    def test_confirming_checks_the_class(self):
        self.run_model()
        file = self.labels / f"{self.key}_000010.auto"
        file.write_text("7 0.5 0.5 0.1 0.1 0.9\n", "utf-8")
        body = self.assertFails(
            self.client.post(f"/api/videos/{self.key}/suggestions/confirm"), 409, "LABEL_FILE_INVALID"
        )
        self.assertIn(file.name, body["detail"])
        self.assertTrue(file.exists())


class RunTest(AutoLabelCase):
    def test_choices_are_remembered_in_the_save_directory(self):
        start = self.client.get("/api/auto-label").json()
        self.assertIsNone(start["job"])
        self.assertEqual((start["choices"]["confidence"], start["choices"]["class_map"]), (0.25, {}))
        self.assertTrue(start["choices"]["model_path"].endswith("yolo26.onnx"))
        self.run_model(confidence=0.4, class_map={"pot": 0, "spoon": 1})
        expected = {"model_path": str(self.model), "confidence": 0.4, "class_map": {"pot": 0, "spoon": 1}}
        self.assertEqual(json.loads((self.save_dir / "auto_label.json").read_text("utf-8")), expected)
        self.client = self.start()
        self.assertEqual(self.client.get("/api/auto-label").json(), {"ok": True, "choices": expected, "job": None})
        for damaged in ("", "{", "[]", '{"model_path": 1}', json.dumps(expected | {"confidence": 7})):
            (self.save_dir / "auto_label.json").write_text(damaged, "utf-8")
            self.assertEqual(self.client.get("/api/auto-label").json()["choices"], start["choices"])

    def test_a_new_class_does_not_inherit_the_choices_of_a_deleted_one(self):
        self.run_model(class_map={"pot": 0, "spoon": 1})
        self.assertEqual(self.client.delete("/api/classes/1").status_code, 200)
        self.add_classes("手")  # number 1 again
        self.assertEqual(self.client.get("/api/auto-label").json()["choices"]["class_map"], {"pot": 0})

    def test_one_run_at_a_time_and_stopping_keeps_what_is_done(self):
        self.hold_a_frame()
        running = self.client.get("/api/auto-label").json()["job"]
        self.assertEqual((running["status"], running["video_keys"], running["total"]), ("running", [self.key], 3))
        self.assertFails(self.begin(), 409, "AUTO_LABEL_BUSY")
        other = self.temp / "另一个"
        self.client.put("/api/workspace", json={"path": str(other)})
        self.assertIsNone(self.client.get("/api/auto-label").json()["job"])  # not a run of this directory
        self.client.delete("/api/auto-label")  # and not for this page to stop
        self.client.put("/api/workspace", json={"path": str(self.save_dir)})
        self.assertEqual(self.client.delete("/api/auto-label").status_code, 200)
        self.let_go()
        job = self.wait_for_run()
        self.assertEqual((job["status"], job["done"], job["labelled"]), ("cancelled", 1, 1))
        self.assertEqual(self.statuses(), ["suggested", "pending", "pending"])
        self.assertEqual(self.run_model()["status"], "finished")

    def test_busy_in_another_save_directory(self):
        self.hold_a_frame()
        other = self.temp / "另一个"
        self.client.put("/api/workspace", json={"path": str(other)})
        self.add_classes("锅")
        key = self.import_video(frames=10)["key"]
        body = self.assertFails(self.begin(video_keys=[key]), 409, "AUTO_LABEL_BUSY")
        self.assertIn(str(self.save_dir), body["detail"])

    def test_bad_requests(self):
        for changes, status, code in (
            ({"class_map": {}}, 422, "VALIDATION_ERROR"),
            ({"class_map": {"pot": 2}}, 422, "VALIDATION_ERROR"),
            ({"class_map": {"pot": -1}}, 422, "VALIDATION_ERROR"),
            ({"confidence": 0}, 422, "VALIDATION_ERROR"),
            ({"confidence": 1}, 422, "VALIDATION_ERROR"),
            ({"video_keys": []}, 422, "VALIDATION_ERROR"),
            ({"video_keys": ["nope"]}, 404, "VIDEO_NOT_FOUND"),
            ({"model_path": "yolo26.onnx"}, 404, "MODEL_NOT_FOUND"),
            ({"model_path": str(self.temp / "nope.onnx")}, 404, "MODEL_NOT_FOUND"),
            ({"model_path": str(self.temp)}, 404, "MODEL_NOT_FOUND"),
            ({"model_path": str(self.temp / "a\0b.onnx")}, 404, "MODEL_NOT_FOUND"),
            ({"model_path": str(self.temp / "best.pt")}, 422, "MODEL_INVALID"),
        ):
            with self.subTest(changes):
                self.assertFails(self.begin(**changes), status, code)
        self.assertFalse((self.save_dir / "auto_label.json").exists())
        for index in (0, 10, 20):
            self.annotate(self.key, index, [])
        self.assertFails(self.begin(), 422, "AUTO_LABEL_EMPTY")

    def test_failures_are_reported(self):
        for failure, message in (
            (errors.model_invalid("文件损坏"), "文件损坏"),
            (OSError(28, "No space left on device"), "No space left on device"),
            (RuntimeError("secret"), "自动标注失败，请查看后端日志"),
        ):
            self.detector.failure = failure
            job = self.run_model()
            self.assertEqual(job["status"], "failed")
            self.assertIn(message, job["error"])
        self.detector.failure = None
        self.assertIn("重新读取模型", self.run_model(class_map={"person": 0})["error"])
        self.assertEqual(self.run_model()["status"], "finished")  # a failure does not block the next run

    def test_a_video_deleted_meanwhile_leaves_nothing_behind(self):
        self.hold_a_frame()
        self.assertEqual(self.client.delete(f"/api/videos/{self.key}").status_code, 200)
        self.let_go()
        job = self.wait_for_run()
        self.assertEqual((job["status"], job["done"], job["labelled"]), ("finished", 3, 0))
        self.assertFalse(self.labels.exists())

    def test_a_class_deleted_meanwhile_stops_the_run(self):
        self.detector.found = [Detection(1, 0.7, 0.1, 0.1, 0.2, 0.2)]
        self.detector.entered, self.detector.release = threading.Event(), threading.Event()
        self.addCleanup(self.let_go)
        self.assertEqual(self.begin(class_map={"spoon": 1}).status_code, 202)
        self.assertTrue(self.detector.entered.wait(20))
        self.assertEqual(self.client.delete("/api/classes/1").status_code, 200)
        self.let_go()
        job = self.wait_for_run()
        self.assertEqual((job["status"], job["labelled"]), ("failed", 0))
        self.assertIn("被删除", job["error"])
        self.assertEqual(self.files(), [])

    def test_a_damaged_image_does_not_stop_the_run(self):
        (self.save_dir / "images" / self.key / f"{self.key}_000010.jpg").write_bytes(b"")
        job = self.run_model()
        self.assertEqual((job["status"], job["done"], job["labelled"]), ("finished", 3, 2))
        self.assertEqual(self.statuses(), ["suggested", "pending", "suggested"])


class DetectFrameTest(AutoLabelCase):
    """One frame on request: the page puts what comes back in place of the frame's annotation."""

    def detect(self, index: int = 10, **changes):
        body = {"model_path": str(self.model), "confidence": 0.5, "class_map": {"pot": 0}}
        return self.client.post(f"/api/videos/{self.key}/frames/{index}/detect", json=body | changes)

    def test_returns_the_boxes_and_writes_nothing(self):
        self.annotate(self.key, 10, [box(1)])
        before = self.files()
        response = self.detect()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["model_path"], body["device"]), (str(self.model), "CPU"))
        self.assertEqual(body["boxes"], [{"class_id": 0, "x1": 0.1, "y1": 0.2, "x2": 0.5, "y2": 0.6, "confidence": 0.9}])
        self.assertEqual(self.files(), before)
        self.assertEqual(self.read(10)["status"], "done")
        # Saved by the page as a suggestion, it replaces the person's boxes
        version = self.read(10)["version"]
        self.assertEqual(self.put(10, version, "suggested", body["boxes"]).status_code, 200)
        self.assertEqual(self.files(), ["000010.auto"])
        frame = self.read(10)
        self.assertEqual(frame["status"], "suggested")
        for name, value in body["boxes"][0].items():  # through the label file: 6 decimals
            self.assertAlmostEqual(frame["boxes"][0][name], value, places=6)

    def test_nothing_found(self):
        self.detector.found = []
        self.assertEqual(self.detect().json()["boxes"], [])

    def test_classes_of_the_same_name_without_a_choice(self):
        self.assertFails(self.detect(class_map={}), 422, "AUTO_LABEL_EMPTY")
        self.add_classes(" Spoon ")
        self.detector.found = [Detection(2, 0.8, 0.1, 0.1, 0.2, 0.2)]
        self.assertEqual([found["class_id"] for found in self.detect(class_map={}).json()["boxes"]], [2])
        self.assertEqual(self.detector.asked, {1: 2, 2: 2})
        # What was chosen comes first, also for a class whose name the model has as well
        self.detect(class_map={"pot": 0, "spoon": 1})
        self.assertEqual(self.detector.asked, {0: 0, 1: 1, 2: 1})
        # Choices for classes this model or this save directory does not have are left out
        self.detect(class_map={"cup": 0, "pot": 7})
        self.assertEqual(self.detector.asked, {1: 2, 2: 2})

    def test_the_model_stays_loaded_until_its_file_changes(self):
        for index in (0, 10, 20):
            self.assertEqual(self.detect(index).status_code, 200)
        self.assertEqual(self.detector.loads, 1)
        self.model.write_bytes(b"exported anew")
        self.assertEqual(self.detect().status_code, 200)
        self.assertEqual(self.detector.loads, 2)

    def test_bad_requests(self):
        self.assertFails(self.detect(5), 404, "FRAME_NOT_FOUND")
        self.assertFails(self.client.post("/api/videos/nope/frames/0/detect", json={
            "model_path": str(self.model), "confidence": 0.5,
        }), 404, "FRAME_NOT_FOUND")
        self.assertFails(self.detect(model_path=str(self.temp / "nope.onnx")), 404, "MODEL_NOT_FOUND")
        self.assertFails(self.detect(confidence=2), 422, "VALIDATION_ERROR")
        self.detector.failure = errors.model_invalid("坏了")
        self.assertFails(self.detect(), 422, "MODEL_INVALID")
        self.assertEqual(self.files(), [])


class LoadedModelTest(unittest.TestCase):
    def test_let_go_after_a_while_unused(self):
        from app.core.config.settings import AutoLabelSettings
        from app.services.auto_label import LoadedModel

        detector = type("Detector", (FakeDetector,), {})
        with tempfile.TemporaryDirectory() as directory, patch("app.services.auto_label.OnnxDetector", detector):
            path = Path(directory) / "m.onnx"
            path.write_bytes(b"model")
            model = LoadedModel(AutoLabelSettings(), keep_seconds=0.05)
            self.addCleanup(model.close)
            with model.use(path) as first:
                pass
            with model.use(path) as again:  # within the time: the same one
                self.assertIs(again, first)
            time.sleep(0.3)
            with model.use(path) as later:
                self.assertIsNot(later, first)
            self.assertEqual(detector.loads, 2)


@unittest.skipIf(save_colour_model is None, "needs onnx and onnxruntime")
class RealModelTest(AutoLabelCase):
    def setUp(self):
        super().setUp()
        patch.stopall()  # the real detector
        save_colour_model(self.model)

    def read_model(self, path: Path | str):
        return self.client.post("/api/auto-label/model", json={"model_path": str(path)})

    def test_reading_the_classes(self):
        for text in (self.model, f'"{self.model}"', f"  {self.model} "):  # as Explorer copies it
            response = self.read_model(text)
            expected = {"ok": True, "model_path": str(self.model), "classes": ["red", "green", "blue"]}
            self.assertEqual((response.status_code, response.json()), (200, expected))
        self.assertFails(self.read_model(self.temp / "nope.onnx"), 404, "MODEL_NOT_FOUND")
        weights = self.temp / "best.pt"
        weights.write_bytes(b"")
        body = self.assertFails(self.read_model(weights), 422, "MODEL_INVALID")
        self.assertIn(f'yolo export model="{weights}" format=onnx', body["detail"])
        text = self.temp / "model.txt"
        text.write_bytes(b"")
        self.assertFails(self.read_model(text), 422, "MODEL_INVALID")
        self.model.write_bytes(b"damaged")
        self.assertFails(self.read_model(self.model), 422, "MODEL_INVALID")

    def test_from_the_video_to_the_label_file(self):
        # The frames are dark, but the grey border around them is 114 of 255: every colour's mean is above 0.2
        job = self.run_model(confidence=0.2, class_map={"red": 1})
        self.assertEqual((job["status"], job["labelled"], job["boxes"]), ("finished", 3, 3), job)
        (found,) = self.read(20)["boxes"]
        self.assertEqual((found["class_id"], found["x1"], found["y1"], found["x2"], found["y2"]), (1, 0, 0, 1, 1))
        self.assertEqual(self.run_model(confidence=0.9, class_map={"red": 1})["labelled"], 0)

    def test_one_frame(self):
        url = f"/api/videos/{self.key}/frames/20/detect"
        response = self.client.post(url, json={"model_path": str(self.model), "confidence": 0.2, "class_map": {"red": 1}})
        self.assertEqual(response.status_code, 200, response.text)
        (found,) = response.json()["boxes"]
        self.assertEqual((found["class_id"], found["x1"], found["y1"], found["x2"], found["y2"]), (1, 0, 0, 1, 1))
        self.assertGreater(found["confidence"], 0.2)


if __name__ == "__main__":
    unittest.main()
