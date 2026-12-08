"""The save directory: its layout, and which one is in use.

Everything the tool produces is plain files in one directory the user chose:

    images/<key>/<key>_000123.jpg    extracted frames, one folder per video
    labels/<key>/<key>_000123.txt    boxes in YOLO format; an empty file means "no objects here"
    labels/<key>/<key>_000123.skip   the frame was skipped (an empty marker file)
    labels/<key>/<key>_000123.auto   boxes a model suggests, until a person confirms them
    videos/<key>.json                what is known about one imported video
    classes.txt                      one class per line; the line number is the YOLO class id
    data.yaml, train.txt, val.txt    written by 生成数据集; the directory is then a YOLO dataset
    auto_label.json                  model and classes chosen for the latest auto-labelling
    .cache/                          uploads in progress and thumbnails; safe to delete when idle

<key> is the video's name plus the start of its SHA-256, see app.repositories.videos.make_key.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from pathlib import Path

from app.core import errors

logger = logging.getLogger("workspace")

_STARTED_AT = time.time()


def atomic_write(path: Path, data: bytes, *, durable: bool = False) -> None:
    """Replace path with data, so a crash never leaves half a file. durable also waits for the disk."""
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with temporary.open("wb") as file:
            file.write(data)
            if durable:
                file.flush()
                os.fsync(file.fileno())
        # Windows refuses to replace a file that a virus scanner or another reader has open
        for attempt in range(10):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.03)
    finally:
        temporary.unlink(missing_ok=True)


def read_file(path: Path) -> bytes:
    """The bytes of a file that atomic_write may be replacing at this moment: Windows refuses to open it
    while the old one is being swapped out, which is waited out for a moment."""
    for attempt in range(10):
        try:
            return path.read_bytes()
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01)
    raise AssertionError("unreachable")


def remove_file(path: Path) -> bool:
    """Delete path; False when it was not there. Windows refuses while someone has the file open (a virus
    scanner, the image being sent to the page): that is waited out for a moment."""
    for attempt in range(10):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.03)
    return False


class Workspace:
    """Paths inside one save directory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.images_dir = root / "images"
        self.labels_dir = root / "labels"
        self.videos_dir = root / "videos"
        self.classes_file = root / "classes.txt"
        self.data_yaml = root / "data.yaml"
        self.train_list = root / "train.txt"
        self.val_list = root / "val.txt"
        self.auto_label_file = root / "auto_label.json"
        self.uploads_dir = root / ".cache" / "uploads"
        self.thumbs_dir = root / ".cache" / "thumbs"
        # Serializes "read, check, write" on label files and classes.txt
        self.lock = threading.RLock()

    def prepare(self) -> None:
        """Create the folders, prove the directory is writable, drop uploads an earlier run left behind."""
        for directory in (self.images_dir, self.labels_dir, self.videos_dir, self.uploads_dir, self.thumbs_dir):
            directory.mkdir(parents=True, exist_ok=True)
        probe = self.uploads_dir / f".{uuid.uuid4().hex}.tmp"
        probe.write_bytes(b"")
        probe.unlink()
        for leftover in self.uploads_dir.iterdir():
            # Newer files belong to this process: an upload or a queued extraction may be using them
            if leftover.stat().st_mtime < _STARTED_AT:
                leftover.unlink(missing_ok=True)


class WorkspaceManager:
    """Holds the save directory in use and remembers the user's choice across restarts."""

    def __init__(self, default_dir: Path, choice_file: Path) -> None:
        self._default_dir = default_dir
        self._choice_file = choice_file
        self._lock = threading.Lock()
        # One Workspace object per directory, so its lock is shared by everyone who uses it
        self._opened: dict[Path, Workspace] = {}
        self._current: Workspace | None = None
        self.path = default_dir
        self.problem: str | None = None

    def open_saved(self) -> None:
        """At startup: the directory chosen on the page, else the configured default. Never raises:
        without its drive the service still starts and the page asks for another directory."""
        try:
            chosen = self._choice_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            chosen = ""
        self.path = Path(chosen) if chosen else self._default_dir
        try:
            self._current = self._open(self.path)
            self.problem = None
        except OSError as exc:
            self.problem = f"无法使用保存位置 {self.path}：{exc.strerror or type(exc).__name__}"
            logger.warning("%s", self.problem)

    def choose(self, text: str) -> Workspace:
        """Switch to another directory (created if missing) and remember it."""
        path = Path(text.strip().strip('"'))  # Explorer's 复制路径 puts quotes around the path
        if not path.is_absolute():
            raise errors.workspace_invalid("请填写完整路径，例如 D:\\datasets\\kitchen")
        try:
            path = path.resolve()
            workspace = self._open(path)
        except (OSError, ValueError) as exc:  # ValueError: a path no file system can hold
            reason = getattr(exc, "strerror", None) or type(exc).__name__
            raise errors.workspace_invalid(f"无法使用这个目录：{reason}") from exc
        self._choice_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self._choice_file, str(path).encode("utf-8"))
        self._current, self.path, self.problem = workspace, path, None
        return workspace

    def require(self) -> Workspace:
        workspace = self._current
        if workspace is None:
            raise errors.workspace_unavailable(self.problem or "还没有可用的保存位置")
        return workspace

    @property
    def available(self) -> bool:
        return self._current is not None

    def _open(self, path: Path) -> Workspace:
        with self._lock:
            workspace = self._opened.get(path) or Workspace(path)
            workspace.prepare()
            self._opened[path] = workspace
            logger.info("save directory: %s", path)
            return workspace
