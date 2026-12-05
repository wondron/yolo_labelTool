"""In-process train / export engine for Yolo26-Annotation.

Calls the existing scripts under ``scripts/`` with the fixed onnxgpu interpreter.
The annotation backend process must not import ultralytics; this module only uses
stdlib + existing ``app.core.errors``.

Public surface (for 后端架构 to wire HTTP later):

- ``TrainExportEngine`` — ``start_train``, ``start_export``, ``get_job``, ``cancel``,
  ``apply_default_onnx``, ``is_busy``, ``get_defaults``
- ``TrainExportJob`` — dataclass matching contract §4.4 (snake_case)
- ``TrainExportDefaults`` — dataclass for GET defaults
- ``ApplyDefaultOnnxResult`` — dataclass for default-onnx short path
- Raises ``app.core.errors.AppError`` with contract codes (§9) before a job is created;
  after create, failures land on ``job.status=failed`` + Chinese ``job.error``.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.core import errors
from app.core.config.constant import BACKEND_DIR
from app.core.enums import TrainExportKind, TrainExportStatus

logger = logging.getLogger("train_export")

# Fixed interpreter — API/engine must never accept an override.
PYTHON_EXE = Path(r"D:\99-tools\anaconda\envs\onnxgpu\python.exe")
DEFAULT_PRETRAINED_WEIGHTS = Path(r"C:\Users\47202\PROJECT\ultralytics\yolo26n.pt")

REPO_ROOT = BACKEND_DIR.parent
TRAIN_SCRIPT = REPO_ROOT / "scripts" / "train_yolo26.py"
EXPORT_SCRIPT = REPO_ROOT / "scripts" / "export_onnx.py"

# Path-policy patch (docs/yolo26-train-export-paths-contract.md): fixed product roots.
FIXED_PROJECT_REL = "runs"
FIXED_NAME = "train"
FIXED_RUN_REL = "runs/train"
FIXED_WEIGHTS_REL = "runs/train/weights"
FIXED_BEST_PT_REL = "runs/train/weights/best.pt"
FIXED_LAST_PT_REL = "runs/train/weights/last.pt"
FIXED_DEFAULT_ONNX_REL = "backend/config/model/yolo26.onnx"
FIXED_DEFAULT_ONNX_BAK_REL = "backend/config/model/yolo26.onnx.bak"

DEFAULT_PROJECT = REPO_ROOT / "runs"  # abs; alias of FIXED project root
FIXED_PROJECT = DEFAULT_PROJECT
FIXED_RUN_DIR = FIXED_PROJECT / FIXED_NAME
FIXED_WEIGHTS_DIR = FIXED_RUN_DIR / "weights"
FIXED_BEST_PT = FIXED_WEIGHTS_DIR / "best.pt"
FIXED_LAST_PT = FIXED_WEIGHTS_DIR / "last.pt"
DEFAULT_MODEL_PATH = BACKEND_DIR / "config" / "model" / "yolo26.onnx"
DEFAULT_MODEL_BAK = DEFAULT_MODEL_PATH.with_name("yolo26.onnx.bak")
FIXED_DEFAULT_ONNX = DEFAULT_MODEL_PATH
FIXED_DEFAULT_ONNX_BAK = DEFAULT_MODEL_BAK

LOG_BUFFER_LIMIT = 200
CANCEL_WAIT_SECONDS = 15.0
ACTIVE_STATUSES = frozenset(
    {
        TrainExportStatus.STARTING,
        TrainExportStatus.RUNNING,
        TrainExportStatus.CANCELLING,
    }
)

# Epoch lines: "Epoch 12/100" / "Epoch 12/100:". Bare "12/100" is accepted only when
# the denominator equals the requested job.total_epochs (see _parse_epoch).
_EPOCH_LABELED_RE = re.compile(
    r"epoch\s*(?:[#:]?\s*)?(?P<cur>\d+)\s*/\s*(?P<total>\d+)",
    re.IGNORECASE,
)
_FRACTION_RE = re.compile(r"(?P<cur>\d+)\s*/\s*(?P<total>\d+)")
_MAP50_RE = re.compile(
    r"mAP50(?:\(B\))?\s*[:=]?\s*(?P<v>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_RESULTS_SAVED_RE = re.compile(
    r"Results saved to\s+(?P<path>\S+)",
    re.IGNORECASE,
)
_EXPORTED_RE = re.compile(
    r"Exported:\s+(?P<path>.+)$",
    re.IGNORECASE,
)
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")

AutoLabelStatusFn = Callable[[], str | None]
SetWorkspaceModelPathFn = Callable[[str], None]
GetWorkspaceModelPathFn = Callable[[], str | None]


@dataclass(slots=True)
class TrainExportDefaults:
    default_data_path: str
    default_project: str
    default_pretrained_weights: str | None
    default_model_path: str


@dataclass(slots=True)
class ApplyDefaultOnnxResult:
    default_model_path: str
    backup_path: str | None
    workspace_model_path: str | None


@dataclass(slots=True)
class TrainExportJob:
    """One train or export run; process memory only (restart → gone)."""

    id: str
    kind: TrainExportKind
    status: TrainExportStatus = TrainExportStatus.STARTING
    current_epoch: int | None = None
    total_epochs: int | None = None
    metrics_note: str | None = None
    error: str | None = None
    data_path: str | None = None
    run_dir: str | None = None
    best_pt_path: str | None = None
    last_pt_path: str | None = None
    onnx_path: str | None = None
    used_weights_path: str | None = None
    log_tail: list[str] = field(default_factory=list)
    log_line_count: int = 0
    log_truncated: bool = False
    # Internal (not part of wire protocol; backend may omit when serializing)
    project: str | None = None
    name: str | None = None
    _log_buffer_start: int = 0  # absolute index of log_tail[0]
    _cancel_requested: bool = False

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES


def _resolve(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _repo_root() -> Path:
    return REPO_ROOT.resolve()


def resolve_user_path(text: str | Path) -> Path:
    """Resolve a client path: absolute as-is; relative against REPO_ROOT (wire form)."""
    raw = Path(str(text).strip().strip('"'))
    if not raw.is_absolute():
        return (_repo_root() / raw).resolve()
    return raw.expanduser().resolve()


def is_allowed_product_path(path: Path) -> bool:
    """True when path is under runs/train or backend/config/model (repo-relative)."""
    try:
        rel = path.resolve().relative_to(_repo_root())
    except (ValueError, OSError):
        return False
    parts = rel.parts
    if len(parts) >= 2 and parts[0] == "runs" and parts[1] == "train":
        return True
    if (
        len(parts) >= 3
        and parts[0] == "backend"
        and parts[1] == "config"
        and parts[2] == "model"
    ):
        return True
    return False


def to_wire_path(path: str | Path | None) -> str | None:
    """Allowlisted product path -> repo-relative with `/`; else None (never leak abs)."""
    if path is None or str(path).strip() == "":
        return None
    try:
        resolved = resolve_user_path(path)
    except (OSError, ValueError):
        return None
    if not is_allowed_product_path(resolved):
        return None
    try:
        return resolved.relative_to(_repo_root()).as_posix()
    except ValueError:
        return None


def to_data_wire_path(
    path: str | Path | None, *, workspace_root: str | Path | None = None
) -> str | None:
    """P2: strip drive letters; repo-relative if under repo, else workspace-relative."""
    if path is None or str(path).strip() == "":
        return None
    try:
        resolved = _resolve(path)
    except (OSError, ValueError):
        return None
    try:
        return resolved.relative_to(_repo_root()).as_posix()
    except ValueError:
        pass
    if workspace_root is not None:
        try:
            return resolved.relative_to(_resolve(workspace_root)).as_posix()
        except (ValueError, OSError):
            pass
    parts = resolved.parts
    if parts and len(parts[0]) == 2 and parts[0][1] == ":":
        return Path(*parts[1:]).as_posix() if len(parts) > 1 else parts[0].replace("\\", "/")
    return resolved.as_posix().lstrip("/")


def require_allowed_existing(
    text: str, *, missing: str, kind: str
) -> Path:
    """Resolve explicit user path; PATH_NOT_ALLOWED or missing-code; never echo drive paths."""
    try:
        path = resolve_user_path(text)
    except (OSError, ValueError):
        raise errors.path_not_allowed(
            "只能使用 runs/train 或 backend/config/model 下的文件"
        ) from None
    if not is_allowed_product_path(path):
        raise errors.path_not_allowed(
            "只能使用 runs/train 或 backend/config/model 下的文件"
        )
    if not _file_exists(path):
        if kind == "onnx":
            raise errors.model_not_found(missing)
        raise errors.weights_not_found(missing)
    return path


def _is_smoke(path: Path) -> bool:
    return any(part.lower().startswith("smoke") for part in path.parts)


def find_default_weights(runs_dir: Path) -> tuple[Path | None, str | None]:
    """Mirror ``scripts/export_onnx.py::find_default_weights`` (script is SoT).

    Returns ``(path, warning_or_None)``. Never picks ``last.pt``.
    """
    runs_dir = runs_dir.expanduser().resolve()
    if not runs_dir.is_dir():
        return None, None
    candidates = list(runs_dir.rglob("best.pt"))
    if not candidates:
        return None, None
    non_smoke = [path for path in candidates if not _is_smoke(path)]
    pool = non_smoke or candidates
    chosen = max(pool, key=lambda path: path.stat().st_mtime)
    warning = None
    if _is_smoke(chosen):
        warning = f"未找到非 smoke 的 best.pt，使用 smoke 权重：{chosen}"
    return chosen, warning


def _file_exists(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _looks_like_onnx(path: Path) -> bool:
    if path.suffix.lower() != ".onnx":
        return False
    try:
        if path.stat().st_size <= 0:
            return False
        with path.open("rb") as fh:
            head = fh.read(2048)
    except OSError:
        return False
    # ONNX ModelProto typically embeds the ASCII marker "onnx"
    return b"onnx" in head.lower() or head[:1] in (b"\x08", b"\n")


def _env_has_onnxslim() -> bool:
    probe = (
        "import importlib.util, sys; "
        "sys.exit(0 if importlib.util.find_spec('onnxslim') else 1)"
    )
    try:
        completed = subprocess.run(
            [str(PYTHON_EXE), "-c", probe],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def _train_env_ready() -> str | None:
    """Return a Chinese detail if the fixed env/scripts cannot be launched; else None."""
    if not _file_exists(PYTHON_EXE):
        return f"训练环境不可用：找不到解释器 {PYTHON_EXE}"
    if not _file_exists(TRAIN_SCRIPT):
        return f"训练环境不可用：找不到训练脚本 {TRAIN_SCRIPT}"
    if not _file_exists(EXPORT_SCRIPT):
        return f"训练环境不可用：找不到导出脚本 {EXPORT_SCRIPT}"
    return None


def _summarize_child_failure(lines: list[str], returncode: int | None) -> str:
    for line in reversed(lines):
        text = line.strip()
        if not text:
            continue
        if text.startswith("ERROR:"):
            text = text[len("ERROR:") :].strip()
        if "ultralytics" in text.lower() and (
            "not importable" in text.lower() or "No module named" in text
        ):
            return "训练环境不可用：当前解释器无法导入 ultralytics"
        if "onnxslim" in text.lower():
            return "已勾选简化 ONNX，但环境缺少 onnxslim"
        if text:
            # Keep a short Chinese-facing summary; drop huge traces
            if len(text) > 240:
                text = text[:240] + "…"
            return f"任务失败：{text}"
    code = returncode if returncode is not None else "?"
    return f"任务失败（退出码 {code}）"


def _valid_epoch_pair(cur: int, total: int) -> bool:
    return total >= 1 and 0 <= cur <= total


def _parse_epoch(line: str, job: TrainExportJob) -> None:
    """Update current/total epochs from a log line; ignore batch or scan N/M.

    Ultralytics train logs mix epoch fractions ("Epoch 1/1" or a leading "1/1")
    with batch/scan fractions such as "1/850" or "850/850" (image count). The
    old optional-Epoch regex treated any N/M as an epoch and raised
    total_epochs when the denominator was larger, so a 1-epoch run could show
    1/850. Rules: (1) a token after the word Epoch updates current, and fills
    total only when it is still unset; a known requested total is never
    overwritten. (2) otherwise only a fraction whose denominator equals the
    already-known requested total_epochs may update current_epoch.
    """
    if job.kind != TrainExportKind.TRAIN:
        return

    labeled = _EPOCH_LABELED_RE.search(line)
    if labeled:
        cur = int(labeled.group("cur"))
        total = int(labeled.group("total"))
        if not _valid_epoch_pair(cur, total):
            return
        if job.total_epochs is None:
            job.total_epochs = total
        if job.total_epochs is None or cur <= job.total_epochs:
            job.current_epoch = cur
        return

    requested = job.total_epochs
    if requested is None:
        return
    for match in _FRACTION_RE.finditer(line):
        cur = int(match.group("cur"))
        total = int(match.group("total"))
        if total == requested and _valid_epoch_pair(cur, total):
            job.current_epoch = cur
            return


def _parse_metrics(line: str, job: TrainExportJob) -> None:
    match = _MAP50_RE.search(line)
    if match:
        job.metrics_note = f"mAP50 {match.group('v')}"


def _parse_paths(line: str, job: TrainExportJob) -> None:
    saved = _RESULTS_SAVED_RE.search(line)
    if saved and job.kind == TrainExportKind.TRAIN:
        # P5: log may print a bypass dir (train-N). Wire authority is FIXED_RUN_DIR only;
        # _refresh_artifact_paths overwrites run_dir / weights from runs/train.
        pass
    exported = _EXPORTED_RE.search(line)
    if exported and job.kind == TrainExportKind.EXPORT:
        raw = _ANSI_ESCAPE_RE.sub("", exported.group("path")).strip().strip("'\"")
        try:
            path = _resolve(raw)
        except OSError:
            path = Path(raw)
        job.onnx_path = str(path)


def _run_weight_files(run_dir: Path) -> tuple[Path | None, Path | None]:
    """Return (best.pt, last.pt) under a Ultralytics run directory, if present."""
    weights = run_dir / "weights"
    best = weights / "best.pt"
    last = weights / "last.pt"
    if not best.is_file():
        best = run_dir / "best.pt"
    if not last.is_file():
        last = run_dir / "last.pt"
    return (best if best.is_file() else None, last if last.is_file() else None)


def _refresh_artifact_paths(job: TrainExportJob) -> None:
    """P5: job authority is only runs/train ? never wire train-N bypass dirs."""
    if job.kind != TrainExportKind.TRAIN:
        return
    run_dir = FIXED_RUN_DIR.resolve()
    job.run_dir = str(run_dir)
    job.project = str(FIXED_PROJECT.resolve())
    job.name = FIXED_NAME
    best, last = _run_weight_files(run_dir)
    if best is not None:
        job.best_pt_path = str(best.resolve())
    if last is not None:
        job.last_pt_path = str(last.resolve())



class TrainExportEngine:
    """Process-global single active train/export job."""

    def __init__(
        self,
        *,
        get_auto_label_status: AutoLabelStatusFn | None = None,
    ) -> None:
        self._get_auto_label_status = get_auto_label_status
        self._lock = threading.RLock()
        self._job: TrainExportJob | None = None
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen[str] | None = None
        # Locked best.pt from the most recent train job in this process (rule §7.1.2)
        self._locked_train_best_pt: Path | None = None
        self._last_train_project: Path | None = None

    # -- public -----------------------------------------------------------------

    def is_busy(self) -> bool:
        with self._lock:
            return self._job is not None and self._job.active

    def get_job(
        self, *, since_line: int = 0, workspace_root: str | Path | None = None
    ) -> TrainExportJob | None:
        with self._lock:
            if self._job is None:
                return None
            return self._snapshot(
                self._job, since_line=since_line, workspace_root=workspace_root
            )

    def get_defaults(self, workspace_root: str | Path) -> TrainExportDefaults:
        root = _resolve(workspace_root)
        data_abs = root / "data.yaml"
        return TrainExportDefaults(
            default_data_path=to_data_wire_path(data_abs, workspace_root=root) or "data.yaml",
            default_project=FIXED_PROJECT_REL,
            default_pretrained_weights=None,  # P1: server default; never echo abs pretrained
            default_model_path=FIXED_DEFAULT_ONNX_REL,
        )

    def start_train(
        self,
        *,
        data: str,
        epochs: int = 100,
        device: str = "0",
        model: str | None = None,
        imgsz: int = 640,
        batch: int | None = None,
        project: str | None = None,
        name: str = "train",
        exist_ok: bool = False,
        workspace_root: str | Path | None = None,
    ) -> TrainExportJob:
        # project / name / exist_ok accepted for old clients but ignored (force cover runs/train).
        _ = (project, name, exist_ok)

        try:
            candidate = Path(str(data).strip().strip('"'))
            if candidate.is_absolute():
                data_path = candidate.resolve()
            elif workspace_root is not None:
                data_path = (_resolve(workspace_root) / candidate).resolve()
            else:
                data_path = resolve_user_path(candidate)
        except (OSError, ValueError) as exc:
            raise errors.data_yaml_not_found("找不到数据集配置文件") from exc

        if not _file_exists(data_path):
            raise errors.data_yaml_not_found("找不到数据集配置文件")

        if epochs < 1:
            raise errors.validation_error("epochs 必须 >= 1")
        if imgsz < 1:
            raise errors.validation_error("imgsz 必须 >= 1")
        if batch is not None and batch < 1:
            raise errors.validation_error("batch 必须 >= 1")

        if model is not None and str(model).strip():
            weights = require_allowed_existing(
                str(model),
                missing="找不到权重文件；请使用 runs/train 或 backend/config/model 下的文件",
                kind="pt",
            )
            used_weights_abs: str | None = str(weights)
        else:
            weights = DEFAULT_PRETRAINED_WEIGHTS
            if not _file_exists(weights):
                raise errors.weights_not_found("找不到预训练权重文件，请联系运维检查训练环境")
            used_weights_abs = None  # P1: do not echo abs pretrained on the wire

        env_problem = _train_env_ready()
        if env_problem is not None:
            raise errors.train_env_unavailable(env_problem)

        project_path = FIXED_PROJECT.resolve()
        argv = [
            str(PYTHON_EXE),
            str(TRAIN_SCRIPT),
            "--data",
            str(data_path),
            "--model",
            str(weights),
            "--epochs",
            str(epochs),
            "--imgsz",
            str(imgsz),
            "--device",
            str(device),
            "--project",
            str(project_path),
            "--name",
            FIXED_NAME,
            "--exist-ok",
        ]
        if batch is not None:
            argv.extend(["--batch", str(batch)])

        with self._lock:
            if self._job is not None and self._job.active:
                raise errors.train_export_busy("正在训练或导出，请稍候再试")
            job = TrainExportJob(
                id=str(uuid.uuid4()),
                kind=TrainExportKind.TRAIN,
                status=TrainExportStatus.STARTING,
                total_epochs=epochs,
                data_path=str(data_path),
                run_dir=str(FIXED_RUN_DIR.resolve()),
                project=str(project_path),
                name=FIXED_NAME,
                used_weights_path=used_weights_abs,
            )
            self._job = job
            self._last_train_project = project_path
            self._thread = threading.Thread(
                target=self._run_subprocess,
                args=(job, argv),
                name=f"train-export-{job.id[:8]}",
                daemon=True,
            )
            self._thread.start()
            return self._snapshot(job, workspace_root=workspace_root)

    def start_export(
        self,
        *,
        model: str | None = None,
        imgsz: int = 640,
        simplify: bool = False,
        workspace_root: str | Path | None = None,
    ) -> TrainExportJob:
        if imgsz < 1:
            raise errors.validation_error("imgsz 必须 >= 1")

        env_problem = _train_env_ready()
        if env_problem is not None:
            raise errors.train_env_unavailable(env_problem)

        if simplify and not _env_has_onnxslim():
            raise errors.export_simplify_unavailable(
                "已勾选简化 ONNX，但环境缺少 onnxslim"
            )

        resolved, smoke_warning = self._resolve_export_weights(model)

        argv = [
            str(PYTHON_EXE),
            str(EXPORT_SCRIPT),
            "--model",
            str(resolved),
            "--imgsz",
            str(imgsz),
        ]
        if simplify:
            argv.append("--simplify")

        with self._lock:
            if self._job is not None and self._job.active:
                raise errors.train_export_busy("正在训练或导出，请稍候再试")
            job = TrainExportJob(
                id=str(uuid.uuid4()),
                kind=TrainExportKind.EXPORT,
                status=TrainExportStatus.STARTING,
                used_weights_path=str(resolved),
            )
            if smoke_warning:
                self._append_log(job, f"WARNING: {smoke_warning}")
                job.metrics_note = smoke_warning
            self._job = job
            self._thread = threading.Thread(
                target=self._run_subprocess,
                args=(job, argv),
                name=f"train-export-{job.id[:8]}",
                daemon=True,
            )
            self._thread.start()
            return self._snapshot(job, workspace_root=workspace_root)

    def cancel(self) -> TrainExportJob | None:
        with self._lock:
            job = self._job
            if job is None:
                return None
            if job.status not in (
                TrainExportStatus.STARTING,
                TrainExportStatus.RUNNING,
            ):
                return self._snapshot(job)
            job._cancel_requested = True
            job.status = TrainExportStatus.CANCELLING
            process = self._process

        def _terminate_then_kill(proc: subprocess.Popen[str]) -> None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=CANCEL_WAIT_SECONDS)
                except subprocess.TimeoutExpired:
                    logger.warning("cancel: process still alive after terminate; killing")
                    try:
                        proc.kill()
                    except OSError:
                        logger.warning("kill failed", exc_info=True)
            except OSError:
                logger.warning("terminate/kill failed", exc_info=True)

        if process is not None and process.poll() is None:
            threading.Thread(
                target=_terminate_then_kill,
                args=(process,),
                name="train-export-cancel",
                daemon=True,
            ).start()
        with self._lock:
            return self._snapshot(self._job) if self._job is not None else None

    def apply_default_onnx(
        self,
        onnx_path: str | Path,
        *,
        update_workspace_model_path: bool = True,
        get_auto_label_status: AutoLabelStatusFn | None = None,
        set_workspace_model_path: SetWorkspaceModelPathFn | None = None,
        get_workspace_model_path: GetWorkspaceModelPathFn | None = None,
        workspace_root: str | Path | None = None,
    ) -> ApplyDefaultOnnxResult:
        status_fn = get_auto_label_status or self._get_auto_label_status
        if status_fn is not None:
            status = status_fn()
            if status in ("loading", "running"):
                raise errors.auto_label_busy(
                    "正在自动标注，请先停止后再更换默认模型"
                )

        source = require_allowed_existing(
            str(onnx_path),
            missing="找不到 ONNX 模型文件",
            kind="onnx",
        )
        if not _looks_like_onnx(source):
            raise errors.onnx_invalid("ONNX 文件无效或无法读取")

        target = FIXED_DEFAULT_ONNX.resolve()
        backup_path_abs: str | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if _file_exists(target):
                shutil.copy2(target, FIXED_DEFAULT_ONNX_BAK)
                backup_path_abs = str(FIXED_DEFAULT_ONNX_BAK.resolve())
            if source.resolve() != target:
                shutil.copy2(source, target)
        except OSError as exc:
            raise errors.storage_error(exc) from exc

        default_abs = str(target)
        if update_workspace_model_path:
            if set_workspace_model_path is not None:
                # Detector still needs an absolute filesystem path.
                set_workspace_model_path(default_abs)
            workspace_model_path = FIXED_DEFAULT_ONNX_REL
        else:
            raw = get_workspace_model_path() if get_workspace_model_path is not None else None
            workspace_model_path = to_wire_path(raw) or to_data_wire_path(
                raw, workspace_root=workspace_root
            )

        return ApplyDefaultOnnxResult(
            default_model_path=FIXED_DEFAULT_ONNX_REL,
            backup_path=FIXED_DEFAULT_ONNX_BAK_REL if backup_path_abs else None,
            workspace_model_path=workspace_model_path,
        )

    def _resolve_export_weights(self, model: str | None) -> tuple[Path, str | None]:
        if model is not None and str(model).strip():
            path = require_allowed_existing(
                str(model),
                missing="找不到权重文件；请确认 runs/train/weights/best.pt 存在，或指定允许目录内的权重",
                kind="pt",
            )
            return path, None

        best = FIXED_BEST_PT.resolve()
        if _file_exists(best):
            return best, None
        raise errors.weights_not_found(
            "找不到权重文件；请确认 runs/train/weights/best.pt 存在，或在高级参数中指定允许目录内的权重"
        )

    # -- subprocess ------------------------------------------------------------

    def _run_subprocess(self, job: TrainExportJob, argv: list[str]) -> None:
        logger.info("start %s: %s", job.kind, " ".join(argv))
        process: subprocess.Popen[str] | None = None
        try:
            try:
                process = subprocess.Popen(
                    argv,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    cwd=str(REPO_ROOT),
                    env=os.environ.copy(),
                )
            except OSError as exc:
                with self._lock:
                    if job.status == TrainExportStatus.CANCELLING or job._cancel_requested:
                        job.status = TrainExportStatus.CANCELLED
                        job.error = None
                    else:
                        job.status = TrainExportStatus.FAILED
                        job.error = f"训练环境不可用：无法启动进程（{exc.strerror or type(exc).__name__}）"
                return

            with self._lock:
                self._process = process
                if job._cancel_requested or job.status == TrainExportStatus.CANCELLING:
                    job.status = TrainExportStatus.CANCELLING
                    try:
                        process.terminate()
                    except OSError:
                        pass
                elif job.status == TrainExportStatus.STARTING:
                    job.status = TrainExportStatus.RUNNING

            assert process.stdout is not None
            for raw in process.stdout:
                line = raw.rstrip("\r\n")
                with self._lock:
                    self._append_log(job, line)
                    _parse_epoch(line, job)
                    _parse_metrics(line, job)
                    _parse_paths(line, job)
                    _refresh_artifact_paths(job)
                    if job._cancel_requested and job.status == TrainExportStatus.RUNNING:
                        job.status = TrainExportStatus.CANCELLING

            returncode = process.wait()
            with self._lock:
                _refresh_artifact_paths(job)
                if job.kind == TrainExportKind.EXPORT and job.onnx_path is None:
                    # Fallback: weights sidecar .onnx
                    if job.used_weights_path:
                        sibling = Path(job.used_weights_path).with_suffix(".onnx")
                        if sibling.is_file():
                            job.onnx_path = str(sibling.resolve())
                if job.kind == TrainExportKind.TRAIN:
                    # Path policy: only lock the fixed runs/train best.pt
                    if _file_exists(FIXED_BEST_PT):
                        self._locked_train_best_pt = FIXED_BEST_PT.resolve()
                        job.best_pt_path = str(self._locked_train_best_pt)
                if job._cancel_requested or job.status == TrainExportStatus.CANCELLING:
                    job.status = TrainExportStatus.CANCELLED
                    job.error = None
                elif returncode == 0:
                    job.status = TrainExportStatus.FINISHED
                    job.error = None
                    if job.kind == TrainExportKind.TRAIN and job.current_epoch is None:
                        # Finished without parseable epoch lines — still ok
                        pass
                else:
                    job.status = TrainExportStatus.FAILED
                    job.error = _summarize_child_failure(list(job.log_tail), returncode)
        except Exception:  # noqa: BLE001 — must never leave job stuck active
            logger.exception("train/export worker crashed")
            with self._lock:
                if job._cancel_requested or job.status == TrainExportStatus.CANCELLING:
                    job.status = TrainExportStatus.CANCELLED
                    job.error = None
                else:
                    job.status = TrainExportStatus.FAILED
                    if not job.error:
                        job.error = "任务失败，请查看后端日志"
        finally:
            if process is not None and process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass
            with self._lock:
                if self._process is process:
                    self._process = None
                # Hard guarantee: leave active set
                if job.status in ACTIVE_STATUSES:
                    if job._cancel_requested:
                        job.status = TrainExportStatus.CANCELLED
                    else:
                        job.status = TrainExportStatus.FAILED
                        if not job.error:
                            job.error = "任务异常结束"
            logger.info("end %s status=%s", job.kind, job.status)

    def _append_log(self, job: TrainExportJob, line: str) -> None:
        job.log_line_count += 1
        job.log_tail.append(line)
        overflow = len(job.log_tail) - LOG_BUFFER_LIMIT
        if overflow > 0:
            del job.log_tail[:overflow]
            job._log_buffer_start += overflow
            job.log_truncated = True

    def _snapshot(
        self,
        job: TrainExportJob,
        *,
        since_line: int = 0,
        workspace_root: str | Path | None = None,
    ) -> TrainExportJob:
        """Return a copy safe for the caller; path fields are wire-relative (no drive)."""
        if since_line < 0:
            since_line = 0
        buffer_start = job._log_buffer_start
        truncated = job.log_truncated
        if since_line < buffer_start:
            truncated = True
            start_offset = 0
        else:
            start_offset = since_line - buffer_start
        lines = list(job.log_tail[start_offset:])
        if len(lines) > 500:
            lines = lines[-500:]
            truncated = True

        used = to_wire_path(job.used_weights_path)
        return TrainExportJob(
            id=job.id,
            kind=job.kind,
            status=job.status,
            current_epoch=job.current_epoch,
            total_epochs=job.total_epochs,
            metrics_note=job.metrics_note,
            error=job.error,
            data_path=to_data_wire_path(job.data_path, workspace_root=workspace_root),
            run_dir=to_wire_path(job.run_dir) or (FIXED_RUN_REL if job.kind == TrainExportKind.TRAIN else None),
            best_pt_path=to_wire_path(job.best_pt_path),
            last_pt_path=to_wire_path(job.last_pt_path),
            onnx_path=to_wire_path(job.onnx_path),
            used_weights_path=used,
            log_tail=lines,
            log_line_count=job.log_line_count,
            log_truncated=truncated,
            project=FIXED_PROJECT_REL if job.kind == TrainExportKind.TRAIN else job.project,
            name=FIXED_NAME if job.kind == TrainExportKind.TRAIN else job.name,
            _log_buffer_start=buffer_start + start_offset,
            _cancel_requested=job._cancel_requested,
        )



def build_engine(
    *,
    get_auto_label_status: AutoLabelStatusFn | None = None,
) -> TrainExportEngine:
    return TrainExportEngine(get_auto_label_status=get_auto_label_status)
