"""保存位置：它的布局，以及正在使用哪一个。

工具产生的一切都是用户所选的一个目录中的普通文件：

    images/<key>/<key>_000123.jpg    抽出的帧，每个视频一个文件夹
    labels/<key>/<key>_000123.txt    YOLO 格式的框；空文件表示「这里没有目标」
    labels/<key>/<key>_000123.skip   该帧被跳过（一个空的标记文件）
    labels/<key>/<key>_000123.auto   模型建议的框，直到有人确认为止
    videos/<key>.json                关于一个导入视频已知的内容
    classes.txt                      每行一个类别；行号就是 YOLO 类别 id
    data.yaml, train.txt, val.txt    由 生成数据集 写出；之后该目录就是一个 YOLO 数据集
    auto_label.json                  最近一次自动标注所选择的模型和类别
    .cache/                          进行中的上传和缩略图；空闲时可以安全删除

<key> 是视频名加上其 SHA-256 的开头，见 app.repositories.videos.make_key。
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
    """用 data 替换 path，这样崩溃永远不会留下半个文件。durable 还会等待磁盘写入完成。"""
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with temporary.open("wb") as file:
            file.write(data)
            if durable:
                file.flush()
                os.fsync(file.fileno())
        # Windows 拒绝替换被病毒扫描程序或其他读取方打开着的文件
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
    """atomic_write 此刻可能正在替换的文件的字节：Windows 在旧文件被换出时拒绝
    打开它，这种情况会等待片刻。"""
    for attempt in range(10):
        try:
            return path.read_bytes()
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01)
    raise AssertionError("unreachable")


def remove_file(path: Path) -> bool:
    """删除 path；它本来就不在时为 False。有人打开着文件时 Windows 会拒绝（病毒
    扫描程序、正在发送给页面的图像）：这种情况会等待片刻。"""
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
    """一个保存位置内的路径。"""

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
        # 串行化标注文件和 classes.txt 上的「读取、检查、写入」
        self.lock = threading.RLock()

    def prepare(self) -> None:
        """创建文件夹，证明该目录可写，丢弃上一次运行留下的上传文件。"""
        for directory in (self.images_dir, self.labels_dir, self.videos_dir, self.uploads_dir, self.thumbs_dir):
            directory.mkdir(parents=True, exist_ok=True)
        probe = self.uploads_dir / f".{uuid.uuid4().hex}.tmp"
        probe.write_bytes(b"")
        probe.unlink()
        for leftover in self.uploads_dir.iterdir():
            # 较新的文件属于本进程：上传或排队中的抽帧可能正在使用它们
            if leftover.stat().st_mtime < _STARTED_AT:
                leftover.unlink(missing_ok=True)


class WorkspaceManager:
    """保存当前使用的保存位置，并在重启之间记住用户的选择。"""

    def __init__(self, default_dir: Path, choice_file: Path) -> None:
        self._default_dir = default_dir
        self._choice_file = choice_file
        self._lock = threading.Lock()
        # 每个目录一个 Workspace 对象，这样它的锁由所有使用它的地方共享
        self._opened: dict[Path, Workspace] = {}
        self._current: Workspace | None = None
        self.path = default_dir
        self.problem: str | None = None

    def open_saved(self) -> None:
        """启动时：页面上选择的目录，否则是配置的默认值。从不抛异常：
        即使它所在的盘不在，服务仍然启动，页面会要求选择另一个目录。"""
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
        """切换到另一个目录（不存在则创建）并记住它。"""
        path = Path(text.strip().strip('"'))  # 资源管理器的 复制路径 会在路径两侧加上引号
        if not path.is_absolute():
            raise errors.workspace_invalid("请填写完整路径，例如 D:\\datasets\\kitchen")
        try:
            path = path.resolve()
            workspace = self._open(path)
        except (OSError, ValueError) as exc:  # ValueError：任何文件系统都无法容纳的路径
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
