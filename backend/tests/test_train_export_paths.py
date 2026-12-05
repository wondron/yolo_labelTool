"""Path-policy patch: fixed runs/train, allowlist, wire-relative paths."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.core.errors import AppError
from app.core.enums import TrainExportKind, TrainExportStatus
from app.services import train_export as te
from app.services.train_export import (
    FIXED_BEST_PT_REL,
    FIXED_DEFAULT_ONNX_REL,
    FIXED_NAME,
    FIXED_PROJECT_REL,
    FIXED_RUN_REL,
    TrainExportEngine,
    TrainExportJob,
    is_allowed_product_path,
    require_allowed_existing,
    to_data_wire_path,
    to_wire_path,
    _refresh_artifact_paths,
)


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


class WirePathHelpersTest(unittest.TestCase):
    def test_allowlist_runs_train_and_model_dir(self) -> None:
        root = te._repo_root()
        self.assertTrue(is_allowed_product_path(root / "runs" / "train" / "weights" / "best.pt"))
        self.assertTrue(is_allowed_product_path(root / "backend" / "config" / "model" / "yolo26.onnx"))
        self.assertFalse(is_allowed_product_path(root / "runs" / "train-7" / "weights" / "best.pt"))
        self.assertFalse(is_allowed_product_path(Path(r"C:\Users\47202\PROJECT\ultralytics\yolo26n.pt")))

    def test_to_wire_path_relative_slash(self) -> None:
        root = te._repo_root()
        abs_best = root / "runs" / "train" / "weights" / "best.pt"
        self.assertEqual(to_wire_path(abs_best), FIXED_BEST_PT_REL)
        self.assertIsNone(to_wire_path(root / "runs" / "train-2" / "weights" / "best.pt"))
        self.assertNotIn(":", to_wire_path(abs_best) or "")
        self.assertNotIn("\\", to_wire_path(abs_best) or "")

    def test_to_data_wire_path_repo_or_workspace(self) -> None:
        root = te._repo_root()
        inside = root / "backend" / "data" / "data.yaml"
        self.assertEqual(to_data_wire_path(inside), "backend/data/data.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            data = ws / "data.yaml"
            _touch(data)
            wired = to_data_wire_path(data, workspace_root=ws)
            self.assertEqual(wired, "data.yaml")
            self.assertNotIn(":", wired)


class RefreshOnlyFixedRunTest(unittest.TestCase):
    def test_p5_ignores_train_n_even_if_newer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "runs"
            fixed = project / "train" / "weights"
            bypass = project / "train-7" / "weights"
            _touch(fixed / "best.pt")
            _touch(fixed / "last.pt")
            newer = _touch(bypass / "best.pt")
            os.utime(newer, (9_999_999_999, 9_999_999_999))

            with mock.patch.object(te, "FIXED_PROJECT", project), mock.patch.object(
                te, "FIXED_RUN_DIR", project / "train"
            ), mock.patch.object(te, "FIXED_BEST_PT", fixed / "best.pt"), mock.patch.object(
                te, "FIXED_LAST_PT", fixed / "last.pt"
            ):
                job = TrainExportJob(
                    id="t",
                    kind=TrainExportKind.TRAIN,
                    status=TrainExportStatus.FINISHED,
                    project=str(project),
                    name="train",
                    run_dir=str(project / "train-7"),
                )
                _refresh_artifact_paths(job)
                self.assertTrue(str(job.run_dir).replace("\\", "/").endswith("runs/train") or Path(job.run_dir).name == "train")
                self.assertEqual(Path(job.best_pt_path).resolve(), (fixed / "best.pt").resolve())
                self.assertNotEqual(Path(job.best_pt_path).resolve(), newer.resolve())


class StartTrainForceTest(unittest.TestCase):
    def test_ignores_project_name_exist_ok_and_forces_cover(self) -> None:
        engine = TrainExportEngine()
        captured: dict = {}

        def fake_thread(*, target, args, name, daemon):
            job, argv = args
            captured["argv"] = argv
            captured["job"] = job

            class T:
                def start(self_inner):
                    return None

            return T()

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            data = _touch(ws / "data.yaml")
            with mock.patch.object(te.threading, "Thread", side_effect=fake_thread), mock.patch.object(
                te, "_train_env_ready", return_value=None
            ), mock.patch.object(te, "_file_exists", side_effect=lambda p: Path(p).exists() or Path(p) == te.DEFAULT_PRETRAINED_WEIGHTS), mock.patch.object(
                te, "DEFAULT_PRETRAINED_WEIGHTS", _touch(ws / "fake-pretrain.pt")
            ):
                # Pretend pretrained exists
                pre = _touch(ws / "fake-pretrain.pt")
                with mock.patch.object(te, "DEFAULT_PRETRAINED_WEIGHTS", pre):
                    job = engine.start_train(
                        data=str(data),
                        epochs=1,
                        project=r"D:\somewhere\else",
                        name="train-99",
                        exist_ok=False,
                        workspace_root=ws,
                    )
        argv = captured["argv"]
        self.assertIn("--exist-ok", argv)
        self.assertEqual(argv[argv.index("--name") + 1], FIXED_NAME)
        self.assertTrue(argv[argv.index("--project") + 1].replace("\\", "/").endswith("/runs"))
        # Wire snapshot: no abs pretrained
        self.assertIsNone(job.used_weights_path)
        self.assertEqual(job.run_dir, FIXED_RUN_REL)
        self.assertNotIn(":", job.data_path or "")

    def test_explicit_model_outside_allowlist_path_not_allowed(self) -> None:
        engine = TrainExportEngine()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            data = _touch(ws / "data.yaml")
            outside = _touch(ws / "outside.pt")
            with self.assertRaises(AppError) as caught:
                engine.start_train(data=str(data), model=str(outside), workspace_root=ws)
            self.assertEqual(caught.exception.code, "PATH_NOT_ALLOWED")
            self.assertNotIn(":", caught.exception.detail)
            self.assertNotIn(str(outside), caught.exception.detail)


class ExportDefaultWeightsTest(unittest.TestCase):
    def test_default_only_fixed_best_not_train_n(self) -> None:
        engine = TrainExportEngine()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            _touch(runs / "train-7" / "weights" / "best.pt")
            # No fixed best.pt
            with mock.patch.object(te, "FIXED_BEST_PT", runs / "train" / "weights" / "best.pt"), mock.patch.object(
                te, "_repo_root", return_value=root.resolve()
            ), mock.patch.object(te, "REPO_ROOT", root):
                with self.assertRaises(AppError) as caught:
                    engine._resolve_export_weights(None)
                self.assertEqual(caught.exception.code, "WEIGHTS_NOT_FOUND")

            fixed = _touch(runs / "train" / "weights" / "best.pt")
            with mock.patch.object(te, "FIXED_BEST_PT", fixed), mock.patch.object(
                te, "_repo_root", return_value=root.resolve()
            ), mock.patch.object(te, "REPO_ROOT", root):
                path, warning = engine._resolve_export_weights(None)
                self.assertEqual(path.resolve(), fixed.resolve())
                self.assertIsNone(warning)

    def test_explicit_outside_allowlist(self) -> None:
        engine = TrainExportEngine()
        with tempfile.TemporaryDirectory() as tmp:
            outside = _touch(Path(tmp) / "x.pt")
            with self.assertRaises(AppError) as caught:
                engine._resolve_export_weights(str(outside))
            self.assertEqual(caught.exception.code, "PATH_NOT_ALLOWED")
            self.assertNotIn(str(outside), caught.exception.detail)


class RequireAllowedTest(unittest.TestCase):
    def test_relative_wire_path_ok(self) -> None:
        root = te._repo_root()
        target = root / "runs" / "train" / "weights" / "_policy_probe.pt"
        created = False
        try:
            if not target.exists():
                _touch(target)
                created = True
            got = require_allowed_existing(
                "runs/train/weights/_policy_probe.pt",
                missing="missing",
                kind="pt",
            )
            self.assertEqual(got.resolve(), target.resolve())
        finally:
            if created and target.exists():
                target.unlink()


if __name__ == "__main__":
    unittest.main()