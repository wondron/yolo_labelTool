"""Artifact path resolution for Ultralytics run directories (train / train2 / train-7)."""

from __future__ import annotations

import unittest
from pathlib import Path

from app.core.enums import TrainExportKind, TrainExportStatus
from app.services.train_export import TrainExportJob, _parse_paths, _refresh_artifact_paths


def _touch(path: Path, when: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"pt")
    if when is not None:
        # (atime, mtime)
        import os

        os.utime(path, (when, when))
    return path


class RefreshArtifactPathsTest(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="train-artifact-")
        self.root = Path(self._tmp.name)
        self.project = self.root / "runs"
        self.project.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def job(self, *, run_dir: str | None = None) -> TrainExportJob:
        return TrainExportJob(
            id="t",
            kind=TrainExportKind.TRAIN,
            status=TrainExportStatus.FINISHED,
            project=str(self.project),
            name="train",
            run_dir=run_dir,
        )

    def test_hyphen_increment_train7_beats_exact_train(self) -> None:
        old = _touch(self.project / "train" / "weights" / "best.pt", when=1_700_000_000)
        _touch(self.project / "train" / "weights" / "last.pt", when=1_700_000_000)
        new = _touch(self.project / "train-7" / "weights" / "best.pt", when=1_800_000_000)
        _touch(self.project / "train-7" / "weights" / "last.pt", when=1_800_000_000)
        # Also plant older hyphen dirs so newest must be train-7
        _touch(self.project / "train-2" / "weights" / "best.pt", when=1_710_000_000)

        job = self.job(run_dir=str(self.project / "train"))  # stale parsed/exact path first
        _refresh_artifact_paths(job)
        self.assertEqual(Path(job.run_dir), (self.project / "train-7").resolve())
        self.assertEqual(Path(job.best_pt_path), new.resolve())
        self.assertTrue(str(job.last_pt_path).endswith(str(Path("train-7") / "weights" / "last.pt")))
        self.assertNotEqual(Path(job.best_pt_path), old.resolve())

    def test_legacy_train2_still_works(self) -> None:
        _touch(self.project / "train" / "weights" / "best.pt", when=1_700_000_000)
        new = _touch(self.project / "train2" / "weights" / "best.pt", when=1_800_000_000)
        job = self.job()
        _refresh_artifact_paths(job)
        self.assertEqual(Path(job.run_dir), (self.project / "train2").resolve())
        self.assertEqual(Path(job.best_pt_path), new.resolve())

    def test_plain_train_when_only_exact(self) -> None:
        best = _touch(self.project / "train" / "weights" / "best.pt", when=1_700_000_000)
        job = self.job()
        _refresh_artifact_paths(job)
        self.assertEqual(Path(job.run_dir), (self.project / "train").resolve())
        self.assertEqual(Path(job.best_pt_path), best.resolve())

    def test_exact_old_name_does_not_cover_newer_hyphen_dir(self) -> None:
        # Same as first case but without seeding run_dir; list order alone used to prefer exact.
        _touch(self.project / "train" / "weights" / "best.pt", when=1_700_000_000)
        newest = _touch(self.project / "train-3" / "weights" / "best.pt", when=1_900_000_000)
        job = self.job()
        _refresh_artifact_paths(job)
        self.assertEqual(Path(job.best_pt_path), newest.resolve())
        self.assertTrue(job.run_dir.endswith("train-3"))

    def test_results_saved_ansi_path_is_stripped(self) -> None:
        target = self.project / "train-7"
        target.mkdir(parents=True)
        job = self.job()
        line = f"Results saved to \x1b[1m{target}\x1b[0m"
        _parse_paths(line, job)
        self.assertEqual(Path(job.run_dir), target.resolve())
        self.assertNotIn("\x1b", job.run_dir)


if __name__ == "__main__":
    unittest.main()