"""框、帧状态和类别：API 返回什么，以及文件中最终是什么。"""

import unittest

from app.core.enums import FrameStatus
from app.repositories.labels import Box, format_label, parse_label
from tests.support import AppCase, box


class AnnotationTest(AppCase):
    def setUp(self):
        super().setUp()
        self.add_classes("锅", "铲子")
        self.key = self.import_video(frames=30, fps=10)["key"]  # 帧 0, 10, 20
        self.label = self.save_dir / "labels" / self.key / f"{self.key}_000010.txt"
        self.skip = self.label.with_suffix(".skip")
        self.url = f"/api/videos/{self.key}/frames/10/annotation"

    def put(self, version, status="done", boxes=()):
        return self.client.put(self.url, json={"version": version, "status": status, "boxes": list(boxes)})

    def counts(self):
        video = self.client.get("/api/videos").json()["videos"][0]
        return video["done_count"], video["skipped_count"]

    def test_boxes_are_written_in_yolo_format(self):
        saved = self.annotate(self.key, 10, [box(1, 0.1, 0.2, 0.5, 0.6), box(0, 0, 0, 1, 1)])
        self.assertEqual(self.label.read_text("utf-8"), "1 0.300000 0.400000 0.400000 0.400000\n0 0.500000 0.500000 1.000000 1.000000\n")
        self.assertEqual([entry["class_id"] for entry in saved["boxes"]], [1, 0])
        for name, value in {"x1": 0.1, "y1": 0.2, "x2": 0.5, "y2": 0.6}.items():
            self.assertAlmostEqual(saved["boxes"][0][name], value, places=6)
        self.assertEqual(self.client.get(self.url).json(), saved)
        self.assertEqual(self.counts(), (1, 0))

    def test_empty_label_file_means_checked_and_nothing_there(self):
        self.assertEqual(self.client.get(self.url).json()["status"], "pending")
        saved = self.annotate(self.key, 10, [])
        self.assertEqual(saved["status"], "done")
        self.assertEqual(self.label.read_bytes(), b"")
        frame = self.client.get(f"/api/videos/{self.key}/frames").json()["frames"][1]
        self.assertEqual((frame["status"], frame["has_boxes"]), ("done", False))

    def test_back_to_pending_removes_the_files(self):
        self.annotate(self.key, 10, [box()])
        self.annotate(self.key, 10, [], status="pending")
        self.assertFalse(self.label.exists())
        self.assertEqual(self.counts(), (0, 0))

    def test_skipping_keeps_the_boxes(self):
        self.annotate(self.key, 10, [box()])
        skipped = self.annotate(self.key, 10, [box()], status="skipped")
        self.assertEqual((skipped["status"], len(skipped["boxes"])), ("skipped", 1))
        self.assertTrue(self.skip.exists())
        self.assertEqual(self.counts(), (0, 1))
        self.assertEqual(len(self.annotate(self.key, 10, skipped["boxes"])["boxes"]), 1)
        self.assertFalse(self.skip.exists())
        self.assertEqual(self.counts(), (1, 0))

    def test_a_save_never_overwrites_someone_elses(self):
        loaded = self.client.get(self.url).json()["version"]
        self.assertEqual(self.put(loaded, boxes=[box()]).status_code, 200)  # 另一个标签页
        self.assertFails(self.put(loaded, boxes=[]), 409, "FRAME_CONFLICT")
        current = self.client.get(self.url).json()["version"]
        self.label.write_text("1 0.5 0.5 0.1 0.1\n", "utf-8")  # 另一个工具
        self.assertFails(self.put(current, boxes=[]), 409, "FRAME_CONFLICT")
        self.assertEqual(self.label.read_text("utf-8"), "1 0.5 0.5 0.1 0.1\n")

    def test_bad_requests(self):
        version = self.client.get(self.url).json()["version"]
        for boxes in ([box(x1=0.5, x2=0.5)], [box(x2=1.01)], [box(y1=-0.1)], [{**box(), "extra": 1}], [box(class_id=-1)]):
            self.assertFails(self.put(version, boxes=boxes), 422, "VALIDATION_ERROR")
        self.assertFails(self.put(version, status="pending", boxes=[box()]), 422, "VALIDATION_ERROR")
        self.assertFails(self.put(version, boxes=[box(class_id=2)]), 422, "VALIDATION_ERROR")
        self.assertFalse(self.label.exists())
        self.assertFails(self.client.get(self.url.replace("/10/", "/11/")), 404, "FRAME_NOT_FOUND")

    def test_foreign_label_content_is_reported_not_lost(self):
        self.label.parent.mkdir(parents=True, exist_ok=True)
        polygon = "0 0.1 0.1 0.2 0.1 0.2 0.2\n"  # 一个分割标注
        self.label.write_text(polygon, "utf-8")
        body = self.assertFails(self.client.get(self.url), 409, "LABEL_FILE_INVALID")
        self.assertIn("第 1 行", body["detail"])
        self.assertEqual(self.label.read_text("utf-8"), polygon)

    def test_frame_list_tells_the_classes_of_each_frame_on_request(self):
        url = f"/api/videos/{self.key}/frames"
        self.annotate(self.key, 0, [box(1), box(0), box(1)])
        suggestion = self.label.with_suffix(".auto")
        suggestion.parent.mkdir(parents=True, exist_ok=True)
        suggestion.write_text("1 0.5 0.5 0.2 0.2 0.9\n", "utf-8")  # 自动标注的建议，还没人看过

        def listed(**params):
            return [(frame["status"], frame["class_ids"]) for frame in self.client.get(url, params=params).json()["frames"]]

        self.assertEqual(listed(classes="true"), [("done", [0, 1]), ("suggested", [1]), ("pending", [])])
        self.assertEqual(listed(), [("done", None), ("suggested", None), ("pending", None)])  # 不要就不读标注文件

        # 跳过的帧的框还在；有人决定过的帧，建议不算数
        self.annotate(self.key, 0, [box(1), box(0)], status="skipped")
        self.annotate(self.key, 10, [], status="skipped")
        suggestion.write_text("1 0.5 0.5 0.2 0.2 0.9\n", "utf-8")
        self.assertEqual(listed(classes="true"), [("skipped", [0, 1]), ("skipped", []), ("pending", [])])

        # 别的工具写坏的文件：读得懂的行照算，帧列表照样能读；打开这一帧时仍会报出来
        bad = self.save_dir / "labels" / self.key / f"{self.key}_000020.txt"
        bad.write_text("﻿1 0.5 0.5 0.2 0.2\nx 0.1 0.1 0.1 0.1\n-1 0.5 0.5 0.1 0.1\n0.5 0.5 0.5 0.1 0.1\n", "utf-8")
        self.assertEqual(listed(classes="true")[2], ("done", [1]))
        self.assertFails(self.client.get(f"{url}/20/annotation"), 409, "LABEL_FILE_INVALID")


class LabelTextTest(unittest.TestCase):
    def test_round_trip_is_stable(self):
        boxes = [Box(3, 0.123456, 0.0, 0.654321, 1.0), Box(0, 1 / 3, 1 / 7, 2 / 3, 5 / 7)]
        text = format_label(boxes)
        self.assertEqual(format_label(parse_label(text, "a.txt")), text)

    def test_rounding_over_the_edge_is_clamped(self):
        (parsed,) = parse_label("0 0.4999995 0.5 1.000001 1\n\n", "a.txt")
        self.assertEqual((parsed.x1, parsed.y1, parsed.y2), (0.0, 0.0, 1.0))
        self.assertLessEqual(parsed.x2, 1.0)

    def test_frame_status_values_are_the_wire_values(self):
        self.assertEqual([status.value for status in FrameStatus], ["pending", "suggested", "done", "skipped"])


class ClassesTest(AppCase):
    def names(self):
        return [entry["name"] for entry in self.client.get("/api/classes").json()["classes"]]

    def test_add_rename_delete(self):
        self.add_classes("person", " 锅 ", "cup")
        self.assertEqual((self.save_dir / "classes.txt").read_text("utf-8"), "person\n锅\ncup\n")
        self.assertFails(self.client.post("/api/classes", json={"name": "Person"}), 409, "CLASS_NAME_EXISTS")
        renamed = self.client.patch("/api/classes/0", json={"name": "Person"})  # 只改变了大小写
        self.assertEqual(renamed.json()["classes"][0], {"id": 0, "name": "Person"})
        self.assertFails(self.client.patch("/api/classes/1", json={"name": "CUP"}), 409, "CLASS_NAME_EXISTS")
        self.assertFails(self.client.patch("/api/classes/9", json={"name": "x"}), 404, "CLASS_NOT_FOUND")
        self.assertFails(self.client.delete("/api/classes/0"), 409, "CLASS_IN_USE")  # 会使 锅 和 cup 偏移
        self.assertEqual(self.client.delete("/api/classes/2").status_code, 200)
        self.assertEqual(self.names(), ["Person", "锅"])
        for name in ("", "  ", "a\nb", "a b", "x" * 65):
            self.assertFails(self.client.post("/api/classes", json={"name": name}), 422, "VALIDATION_ERROR")

    def test_a_used_class_cannot_be_deleted(self):
        self.add_classes("锅", "铲子")
        key = self.import_video(frames=10)["key"]
        self.annotate(key, 0, [box(1), box(1), box(0)], status="skipped")
        self.assertEqual(self.client.get("/api/classes/usage").json()["boxes"], {"0": 1, "1": 2})
        body = self.assertFails(self.client.delete("/api/classes/1"), 409, "CLASS_IN_USE")
        self.assertIn("2 个标注框", body["detail"])
        self.annotate(key, 0, [box(0)])
        self.assertEqual(self.client.delete("/api/classes/1").status_code, 200)

    def test_hand_edited_file(self):
        file = self.save_dir / "classes.txt"
        file.write_bytes("﻿person\r\n锅\r\n\r\n".encode("utf-8"))  # 记事本：BOM、CRLF、末尾空行
        self.assertEqual(self.names(), ["person", "锅"])
        file.write_bytes("a\n\nb\n".encode())
        self.assertIn("第 2 行", self.assertFails(self.client.get("/api/classes"), 409, "CLASSES_FILE_INVALID")["detail"])
        file.write_bytes("锅\n".encode("gbk"))
        self.assertFails(self.client.get("/api/classes"), 409, "CLASSES_FILE_INVALID")


if __name__ == "__main__":
    unittest.main()
