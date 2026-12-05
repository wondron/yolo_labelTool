"""P5: _refresh_artifact_paths only recognizes runs/train."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock
import tempfile

from app.core.enums import TrainExportKind, TrainExportStatus
from app.services import train_export as te
from app.services.train_export import TrainExportJob, _refresh_artifact_paths, FIXED_RUN_REL


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"pt")
    return path


class RefreshArtifactPathsTest(unittest.TestCase):
    def test_only_fixed_train_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "runs"
            _touch(project / "train" / "weights" / "best.pt")
            _touch(project / "train2" / "weights" / "best.pt")
            _touch(project / "train-7" / "weights" / "best.pt")
            with mock.patch.object(te, "FIXED_PROJECT", project), mock.patch.object(
                te, "FIXED_RUN_DIR", project / "train"
            ):
                job = TrainExportJob(
                    id="t",
                    kind=TrainExportKind.TRAIN,
                    status=TrainExportStatus.FINISHED,
                    project=str(project),
                    name="train",
                )
                _refresh_artifact_paths(job)
                self.assertEqual(Path(job.run_dir).resolve(), (project / "train").resolve())
                self.assertTrue(Path(job.best_pt_path).resolve().is_relative_to((project / "train").resolve()))


if __name__ == "__main__":
    unittest.main()