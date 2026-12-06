"""Self-check for /api/detect-tap (not acceptance)."""

from __future__ import annotations

import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.clients.adb import AdbDevice, parse_display_rotation_text, parse_user_rotation, parse_wm_size
from app.core import errors
from app.core.config.settings import AutoLabelSettings, LoggingSettings, Settings, StorageSettings
from app.services.detect_tap import (
    classify_size_relation,
    compute_tap,
    select_coord_transform,
    sort_candidates,
)
from tests.support import AppCase

try:
    import onnxruntime  # noqa: F401

    from tests.onnx_models import save_colour_model
except ImportError:  # pragma: no cover
    save_colour_model = None


class CoordinateTest(unittest.TestCase):
    def test_section_5_formula_and_clamp(self):
        mapped = compute_tap(
            x1=0.10,
            y1=0.20,
            x2=0.30,
            y2=0.50,
            capture_width=1600,
            capture_height=2560,
            wm_size_width=1600,
            wm_size_height=2560,
            display_rotation=0,
        )
        self.assertAlmostEqual(mapped.center_x, 0.20)
        self.assertAlmostEqual(mapped.center_y, 0.35)
        self.assertEqual(mapped.align.coord_transform, "rot0")
        self.assertEqual((mapped.align.scale_x, mapped.align.scale_y), (1.0, 1.0))
        self.assertEqual((mapped.tap_x, mapped.tap_y), (320, 896))

    def test_scale_and_clamp(self):
        mapped = compute_tap(
            x1=0.0,
            y1=0.0,
            x2=2.0,
            y2=2.0,
            capture_width=100,
            capture_height=100,
            wm_size_width=50,
            wm_size_height=50,
            display_rotation=0,
        )
        self.assertEqual(mapped.tap_x, 49)
        self.assertEqual(mapped.tap_y, 49)

    def test_candidate_sort(self):
        rows = [
            {"class_id": 1, "confidence": 0.5, "center_x": 0.2, "center_y": 0.2},
            {"class_id": 0, "confidence": 0.9, "center_x": 0.9, "center_y": 0.1},
            {"class_id": 2, "confidence": 0.9, "center_x": 0.1, "center_y": 0.1},
        ]
        ordered = sort_candidates(rows)
        self.assertEqual([r["class_id"] for r in ordered], [2, 0, 1])

    def test_wm_size_prefers_override(self):
        text = "Physical size: 1600x2560\nOverride size: 800x1280\n"
        self.assertEqual(parse_wm_size(text), (800, 1280))

    def test_transposed_rot90_mapping(self):
        # Evidence-shaped: capture 2560x1600, wm 1600x2560, R=1 → rot90
        self.assertEqual(classify_size_relation(2560, 1600, 1600, 2560), "transposed")
        align = select_coord_transform(
            capture_width=2560,
            capture_height=1600,
            wm_size_width=1600,
            wm_size_height=2560,
            display_rotation=1,
        )
        self.assertEqual(align.coord_transform, "rot90")
        self.assertEqual(align.display_rotation, 1)
        self.assertEqual((align.oriented_width, align.oriented_height), (1600, 2560))
        self.assertEqual((align.scale_x, align.scale_y), (1.0, 1.0))
        # Box center at capture pixel (1846.4, 407.5) ≈ old wrong independent-scale input
        mapped = compute_tap(
            x1=1846.4 / 2560,
            y1=407.5 / 1600,
            x2=1846.4 / 2560,
            y2=407.5 / 1600,
            capture_width=2560,
            capture_height=1600,
            wm_size_width=1600,
            wm_size_height=2560,
            display_rotation=1,
            align=align,
        )
        # rot90: ox=cy, oy=cw-1-cx → (407.5, 712.6) → round
        self.assertEqual(mapped.tap_x, 408)
        self.assertEqual(mapped.tap_y, 713)
        self.assertNotEqual((mapped.tap_x, mapped.tap_y), (1154, 652))

    def test_transposed_rot270_mapping(self):
        align = select_coord_transform(
            capture_width=2560,
            capture_height=1600,
            wm_size_width=1600,
            wm_size_height=2560,
            display_rotation=3,
        )
        self.assertEqual(align.coord_transform, "rot270")
        mapped = compute_tap(
            x1=0.25,
            y1=0.50,
            x2=0.25,
            y2=0.50,
            capture_width=2560,
            capture_height=1600,
            wm_size_width=1600,
            wm_size_height=2560,
            display_rotation=3,
            align=align,
        )
        # cx=640, cy=800; rot270: ox=ch-1-cy=799, oy=cx=640
        self.assertEqual((mapped.tap_x, mapped.tap_y), (799, 640))

    def test_same_orientation_with_r_1_or_3_stays_rot0(self):
        for r in (1, 3):
            align = select_coord_transform(
                capture_width=1600,
                capture_height=2560,
                wm_size_width=1600,
                wm_size_height=2560,
                display_rotation=r,
            )
            self.assertEqual(align.coord_transform, "rot0")
            self.assertEqual(align.display_rotation, r)
            self.assertTrue(align.same_orientation_log)
            mapped = compute_tap(
                x1=0.10,
                y1=0.20,
                x2=0.30,
                y2=0.50,
                capture_width=1600,
                capture_height=2560,
                wm_size_width=1600,
                wm_size_height=2560,
                display_rotation=r,
                align=align,
            )
            self.assertEqual((mapped.tap_x, mapped.tap_y), (320, 896))

    def test_transposed_rotation_unavailable(self):
        with self.assertRaises(errors.AppError) as ctx:
            select_coord_transform(
                capture_width=2560,
                capture_height=1600,
                wm_size_width=1600,
                wm_size_height=2560,
                display_rotation=None,
            )
        self.assertEqual(ctx.exception.code, "DISPLAY_ROTATION_UNAVAILABLE")
        self.assertEqual(ctx.exception.http_status, 502)

    def test_transposed_with_r_0_or_2_mismatch(self):
        for r in (0, 2):
            with self.assertRaises(errors.AppError) as ctx:
                select_coord_transform(
                    capture_width=2560,
                    capture_height=1600,
                    wm_size_width=1600,
                    wm_size_height=2560,
                    display_rotation=r,
                )
            self.assertEqual(ctx.exception.code, "COORD_SPACE_MISMATCH")
            self.assertEqual(ctx.exception.http_status, 502)

    def test_other_size_relation_mismatch(self):
        with self.assertRaises(errors.AppError) as ctx:
            select_coord_transform(
                capture_width=100,
                capture_height=200,
                wm_size_width=300,
                wm_size_height=400,
                display_rotation=1,
            )
        self.assertEqual(ctx.exception.code, "COORD_SPACE_MISMATCH")

    def test_parse_display_rotation_prefers_default_segment(self):
        text = (
            "Display id=1\n  mRotation=2\n"
            "Display id=0 default built-in\n  mCurrentOrientation=1\n"
        )
        self.assertEqual(parse_display_rotation_text(text), 1)
        self.assertEqual(parse_user_rotation("3\n"), 3)
        self.assertIsNone(parse_user_rotation("-1"))
        self.assertIsNone(parse_user_rotation(""))


@unittest.skipIf(save_colour_model is None, "onnxruntime/onnx not installed")
class DetectTapHttpTest(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.model = self.temp / "demo.onnx"
        save_colour_model(self.model, names={0: "mouse", 1: "cat", 2: "dog"})
        runtime = self.client.app.state.runtime
        runtime.settings = dataclasses.replace(
            runtime.settings,
            auto_label=dataclasses.replace(runtime.settings.auto_label, model_path=self.model, use_gpu=False),
        )
        runtime.detect_tap._auto_label = runtime.settings.auto_label
        # Keep a tiny workspace classes.txt aligned with model ids for run validation.
        self.add_classes("mouse", "cat", "dog")

    def test_get_without_device(self):
        with mock.patch("app.clients.adb.find_adb", return_value=None):
            body = self.client.get("/api/detect-tap").json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["device"]["adb_available"])
        self.assertEqual(body["defaults"]["mode"], "rescan")
        self.assertEqual(body["defaults"]["tap_interval_ms"], 800)
        self.assertEqual(body["defaults"]["max_taps"], 50)
        self.assertNotIn(":\\", body["defaults"]["model_path"])
        self.assertNotIn("D:", body["defaults"]["model_path"])
        self.assertIsNone(body["preview"])
        self.assertIsNone(body["job"])

    def test_path_not_allowed_does_not_echo_drive(self):
        payload = {"model_path": "D:\\\\outside\\\\evil.onnx", "confidence": 0.25}
        response = self.client.post("/api/detect-tap/preview", json=payload)
        self.assertFails(response, 422, "PATH_NOT_ALLOWED")
        detail = response.json()["detail"]
        self.assertNotIn("D:", detail)
        self.assertNotIn("\\\\", detail)
        self.assertIn("runs/train", detail)

    def test_busy_gates_and_device_errors(self):
        runtime = self.client.app.state.runtime
        runtime.detect_tap._get_auto_label_status = lambda: "running"
        self.assertFails(self.client.post("/api/detect-tap/preview", json={}), 409, "AUTO_LABEL_BUSY")
        runtime.detect_tap._get_auto_label_status = lambda: None
        runtime.detect_tap._get_train_export_busy = lambda: True
        self.assertFails(self.client.post("/api/detect-tap/preview", json={}), 409, "TRAIN_EXPORT_BUSY")
        runtime.detect_tap._get_train_export_busy = lambda: False
        runtime.detect_tap._get_video_detect_busy = lambda: True
        self.assertFails(self.client.post("/api/detect-tap/preview", json={}), 409, "VIDEO_DETECT_BUSY")
        runtime.detect_tap._get_video_detect_busy = lambda: False

        with mock.patch("app.clients.adb.find_adb", return_value=None), mock.patch(
            "app.clients.adb.require_adb", side_effect=errors.adb_not_found("本机找不到 adb，请安装 Android platform-tools 并加入 PATH")
        ):
            self.assertFails(self.client.post("/api/detect-tap/preview", json={}), 503, "ADB_NOT_FOUND")

    def test_o2_empty_classes_table_rejects_class_ids(self):
        runtime = self.client.app.state.runtime
        # Empty classes.txt while workspace is present → any class_ids → 422
        classes_file = runtime.workspaces._current.classes_file
        classes_file.write_text("", encoding="utf-8")
        device = AdbDevice(serial="SERIAL1", state="device", transport="usb", product="pad", model="Pad")
        import cv2

        frame = np.zeros((64, 64, 3), np.uint8)
        ok, png = cv2.imencode(".png", frame)
        self.assertTrue(ok)

        with mock.patch("app.clients.adb.require_adb", return_value="adb"), mock.patch(
            "app.clients.adb.require_single_ready_device", return_value=device
        ), mock.patch("app.clients.adb.wm_size", return_value=(64, 64)), mock.patch(
            "app.clients.adb.wm_density", return_value=280
        ), mock.patch("app.clients.adb.read_display_rotation", return_value=0), mock.patch(
            "app.clients.adb.screencap_png", return_value=png.tobytes()
        ):
            def resolve(model_path=None):
                return self.model, "custom"

            with mock.patch.object(runtime.detect_tap, "_resolve_model", side_effect=resolve):
                preview = self.client.post("/api/detect-tap/preview", json={"confidence": 0.1, "class_ids": [0]})
                self.assertFails(preview, 422, "VALIDATION_ERROR")
                self.assertIn("类别编号 0 不存在", preview.json()["detail"])
                run = self.client.post(
                    "/api/detect-tap/run",
                    json={"class_ids": [0], "confidence": 0.1, "mode": "rescan", "max_taps": 1},
                )
                self.assertFails(run, 422, "VALIDATION_ERROR")

    def test_preview_run_cancel_with_fake_adb(self):
        runtime = self.client.app.state.runtime
        # Fake PNG: encode a solid BGR image.
        import cv2

        frame = np.zeros((64, 64, 3), np.uint8)
        frame[:, :] = (40, 40, 200)
        ok, png = cv2.imencode(".png", frame)
        self.assertTrue(ok)
        png_bytes = png.tobytes()
        device = AdbDevice(serial="SERIAL1", state="device", transport="usb", product="pad", model="Pad")

        with mock.patch("app.clients.adb.require_adb", return_value="adb"), mock.patch(
            "app.clients.adb.require_single_ready_device", return_value=device
        ), mock.patch("app.clients.adb.wm_size", return_value=(64, 64)), mock.patch(
            "app.clients.adb.wm_density", return_value=280
        ), mock.patch("app.clients.adb.read_display_rotation", return_value=0), mock.patch(
            "app.clients.adb.screencap_png", return_value=png_bytes
        ), mock.patch("app.clients.adb.input_tap") as tap:
            def resolve(model_path=None):
                return self.model, "custom"

            with mock.patch.object(runtime.detect_tap, "_resolve_model", side_effect=resolve):
                preview = self.client.post("/api/detect-tap/preview", json={"confidence": 0.1, "class_ids": [0]})
                self.assertEqual(preview.status_code, 200, preview.text)
                body = preview.json()
                self.assertTrue(body["preview"]["id"].startswith("dtprev_"))
                self.assertEqual(body["preview"]["image_url"], "/api/detect-tap/preview/image")
                self.assertEqual(body["preview"]["coord_transform"], "rot0")
                self.assertEqual(body["preview"]["display_rotation"], 0)
                self.assertEqual(body["preview"]["oriented_width"], 64)
                self.assertEqual(body["preview"]["oriented_height"], 64)
                self.assertEqual(body["device"]["serial"], "SERIAL1")
                image = self.client.get("/api/detect-tap/preview/image")
                self.assertEqual(image.status_code, 200)
                self.assertIn("image/", image.headers.get("content-type", ""))

                started = self.client.post(
                    "/api/detect-tap/run",
                    json={
                        "class_ids": [0],
                        "confidence": 0.1,
                        "mode": "same_frame",
                        "preview_id": body["preview"]["id"],
                        "max_taps": 2,
                        "tap_interval_ms": 100,
                    },
                )
                self.assertEqual(started.status_code, 202, started.text)
                # Wait briefly for job thread
                import time

                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    job = self.client.get("/api/detect-tap").json()["job"]
                    if job and job["status"] not in ("starting", "running", "cancelling"):
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(job)
                self.assertIn(job["status"], ("finished", "failed", "cancelled"))
                # Cancel endpoint no-op after finish
                cancelled = self.client.delete("/api/detect-tap")
                self.assertEqual(cancelled.status_code, 200)
