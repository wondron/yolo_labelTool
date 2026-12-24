"""做标注质检的线程，一次一个检查。

检查和它的结果只存在于内存中：后端重启后要重新检查一遍。标注文件它只读不写。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime

from app.core import errors
from app.core.enums import LabelCheckStatus
from app.repositories.workspace import Workspace
from app.services.label_check import LabelCheckJob

logger = logging.getLogger("label_check")

# 足够长，以覆盖加载模型这一无法中断的步骤
_STOP_TIMEOUT_SECONDS = 20.0
# 写日志用的说法
_ENDED_TEXT = {
    LabelCheckStatus.FINISHED: "完成",
    LabelCheckStatus.CANCELLED: "已停止",
    LabelCheckStatus.FAILED: "失败",
}


class LabelCheckWorker:
    def __init__(self, check: Callable[[LabelCheckJob, Callable[[], bool]], None]) -> None:
        self._check = check
        self._stopping = False
        self._lock = threading.Lock()  # 保护下面两个
        self._job: LabelCheckJob | None = None
        self._thread: threading.Thread | None = None

    def start(self, job: LabelCheckJob) -> None:
        with self._lock:
            if self._job is not None and self._job.active:
                if self._job.workspace is not job.workspace:
                    raise errors.label_check_busy(
                        f"另一个保存位置（{self._job.workspace.root}）的标注质检还在进行，请等它完成，或切换过去停止它"
                    )
                raise errors.label_check_busy("标注质检正在进行，请等它完成或先停止")
            self._job = job
            self._thread = threading.Thread(target=self._run, args=(job,), name="label-check", daemon=True)
            self._thread.start()

    def active_status(self) -> str | None:
        """本进程中有检查正在加载模型或比对时的状态字符串；否则为 None。"""
        with self._lock:
            job = self._job
            if job is not None and job.active:
                return str(job.status)
            return None

    def job(self, workspace: Workspace) -> LabelCheckJob | None:
        """本进程中最近的检查，如果它属于这个保存位置。"""
        with self._lock:
            return self._job if self._job is not None and self._job.workspace is workspace else None

    def cancel(self, workspace: Workspace) -> None:
        """检查在它当前所在的那一帧之后结束。"""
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

    def _run(self, job: LabelCheckJob) -> None:
        logger.info("开始标注质检 %d 帧，模型 %s", len(job.frames), job.model_path)
        status, job.error = self._process(job)
        job.finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
        job.status = status  # 最后设置：看到检查已结束的人也会看到它的错误和全部结果
        logger.info("标注质检%s：检查了 %d 帧，其中 %d 帧和模型不一致", _ENDED_TEXT.get(status, status), job.done,
                    len(job.results))

    def _process(self, job: LabelCheckJob) -> tuple[LabelCheckStatus, str | None]:
        try:
            self._check(job, lambda: job.cancelled or self._stopping)
        except errors.AppError as exc:
            logger.warning("标注质检失败：%s", exc.detail)
            return LabelCheckStatus.FAILED, errors.client_detail(exc)
        except OSError as exc:
            logger.exception("标注质检失败")
            return LabelCheckStatus.FAILED, errors.storage_error(exc).detail
        except Exception:  # 没有别人会报告它
            logger.exception("标注质检失败")
            return LabelCheckStatus.FAILED, "标注质检失败，请查看后端日志"
        return (LabelCheckStatus.FINISHED if job.done == len(job.frames) else LabelCheckStatus.CANCELLED), None
