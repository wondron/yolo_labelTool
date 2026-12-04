"""The thread that labels frames with a model, one run at a time.

The run lives in memory. If the process ends halfway, the suggestions made so far are kept, and
starting again goes through every frame nobody has decided.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from app.core import errors
from app.core.enums import AutoLabelStatus
from app.repositories.workspace import Workspace
from app.services.auto_label import AutoLabelJob

logger = logging.getLogger("auto_label")

# Long enough for loading a model, the one step that cannot be interrupted
_STOP_TIMEOUT_SECONDS = 20.0


class AutoLabelWorker:
    def __init__(self, label: Callable[[AutoLabelJob, Callable[[], bool]], None]) -> None:
        self._label = label
        self._stopping = False
        self._lock = threading.Lock()  # guards the two below
        self._job: AutoLabelJob | None = None
        self._thread: threading.Thread | None = None

    def start(self, job: AutoLabelJob) -> None:
        with self._lock:
            if self._job is not None and self._job.active:
                if self._job.workspace is not job.workspace:
                    raise errors.auto_label_busy(
                        f"另一个保存位置（{self._job.workspace.root}）的自动标注还在进行，请等它完成，或切换过去停止它"
                    )
                raise errors.auto_label_busy("自动标注正在进行，请等它完成或先停止")
            self._job = job
            self._thread = threading.Thread(target=self._run, args=(job,), name="auto-label", daemon=True)
            self._thread.start()

    def active_status(self) -> str | None:
        """Status string when a run is loading/running in this process; else None."""
        with self._lock:
            job = self._job
            if job is not None and job.active:
                return str(job.status)
            return None

    def job(self, workspace: Workspace) -> AutoLabelJob | None:
        """The latest run in this process, if it belongs to this save directory."""
        with self._lock:
            return self._job if self._job is not None and self._job.workspace is workspace else None

    def cancel(self, workspace: Workspace) -> None:
        """The run ends after the frame it is at."""
        job = self.job(workspace)
        if job is not None:
            job.cancelled = True

    def stop(self) -> None:
        self._stopping = True
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(_STOP_TIMEOUT_SECONDS)

    # -- the thread -----------------------------------------------------------------------

    def _run(self, job: AutoLabelJob) -> None:
        logger.info("labelling %d frames with %s", len(job.frames), job.model_path)
        status, job.error = self._process(job)
        job.status = status  # last: whoever sees the run ended sees its error too
        logger.info("%s after %d frames, %d of them with boxes", status, job.done, job.labelled)

    def _process(self, job: AutoLabelJob) -> tuple[AutoLabelStatus, str | None]:
        try:
            self._label(job, lambda: job.cancelled or self._stopping)
        except errors.AppError as exc:
            logger.warning("failed: %s", exc.detail)
            return AutoLabelStatus.FAILED, errors.client_detail(exc)
        except OSError as exc:
            logger.exception("failed")
            return AutoLabelStatus.FAILED, errors.storage_error(exc).detail
        except Exception:  # nobody else would report it
            logger.exception("failed")
            return AutoLabelStatus.FAILED, "自动标注失败，请查看后端日志"
        return (AutoLabelStatus.FINISHED if job.done == len(job.frames) else AutoLabelStatus.CANCELLED), None
