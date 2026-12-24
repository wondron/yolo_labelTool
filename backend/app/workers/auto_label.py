"""用模型标注帧的线程，一次一个运行。

运行只存在于内存中。如果进程中途结束，到那时已做出的建议会保留，
再次启动时会遍历每一帧没有人决定过的帧。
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

# 足够长，以覆盖加载模型这一无法中断的步骤
_STOP_TIMEOUT_SECONDS = 20.0
# 写日志用的说法
_ENDED_TEXT = {
    AutoLabelStatus.FINISHED: "完成",
    AutoLabelStatus.CANCELLED: "已停止",
    AutoLabelStatus.FAILED: "失败",
}


class AutoLabelWorker:
    def __init__(self, label: Callable[[AutoLabelJob, Callable[[], bool]], None]) -> None:
        self._label = label
        self._stopping = False
        self._lock = threading.Lock()  # 保护下面两个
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
        """本进程中有运行正在加载/运行时的状态字符串；否则为 None。"""
        with self._lock:
            job = self._job
            if job is not None and job.active:
                return str(job.status)
            return None

    def job(self, workspace: Workspace) -> AutoLabelJob | None:
        """本进程中最近的运行，如果它属于这个保存位置。"""
        with self._lock:
            return self._job if self._job is not None and self._job.workspace is workspace else None

    def cancel(self, workspace: Workspace) -> None:
        """运行在它当前所在的那一帧之后结束。"""
        job = self.job(workspace)
        if job is not None:
            job.cancelled = True

    def stop(self) -> None:
        self._stopping = True
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(_STOP_TIMEOUT_SECONDS)

    # -- 线程 -----------------------------------------------------------------------

    def _run(self, job: AutoLabelJob) -> None:
        logger.info("开始自动标注 %d 帧，模型 %s", len(job.frames), job.model_path)
        status, job.error = self._process(job)
        job.status = status  # 最后设置：看到运行已结束的人也会看到它的错误
        logger.info("自动标注%s：处理了 %d 帧，其中 %d 帧有框", _ENDED_TEXT.get(status, status), job.done, job.labelled)

    def _process(self, job: AutoLabelJob) -> tuple[AutoLabelStatus, str | None]:
        try:
            self._label(job, lambda: job.cancelled or self._stopping)
        except errors.AppError as exc:
            logger.warning("自动标注失败：%s", exc.detail)
            return AutoLabelStatus.FAILED, errors.client_detail(exc)
        except OSError as exc:
            logger.exception("自动标注失败")
            return AutoLabelStatus.FAILED, errors.storage_error(exc).detail
        except Exception:  # 没有别人会报告它
            logger.exception("自动标注失败")
            return AutoLabelStatus.FAILED, "自动标注失败，请查看后端日志"
        return (AutoLabelStatus.FINISHED if job.done == len(job.frames) else AutoLabelStatus.CANCELLED), None
