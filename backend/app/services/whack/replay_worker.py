"""来财复盘里重的两样在后端之外的另一个进程里算：全部场次各重放一遍、整库的打乱顺序对照。

为什么另起一个进程：这两样要读几十万下点击、算好几秒，在后端进程里算会和正在进行的点击抢同一把解释器锁。
单场的重放轻（典型几十毫秒），在后端进程里直接算，不走这里。

    python -m app.services.whack.replay_worker

从标准输入读一个 JSON（一件活）：

    {"db": "库文件的绝对路径", "job": "run_all" | "shuffle", "plan": {...}, "skip": [正在打的那一场],
     "session_id": null, "times": 200, "seed": 1}        # 后三项只有 shuffle 用

把结果（replay.run_all / replay.shuffle 的返回值）作为一个 JSON 写到标准输出。出错：标准错误的最后一行是一句
能给用户看的中文，退出码不是 0（方案不合格是 3，别的是 2）。标准输入输出都是 UTF-8，自己编解码，不看控制台的
编码。

call() 是后端进程里调的那一头：起这个进程，把活交给它，等结果。

这个模块和它引的 replay、stake_rules 都只依赖标准库：进程起得快，也不会把图像库和整个引擎带进来。
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any

from app.services.whack import replay
from app.services.whack.stake_rules import PlanError, plan_from_json

logger = logging.getLogger("whack")

BACKEND_ROOT = Path(__file__).resolve().parents[3]  # backend 的根目录：子进程在这里才 import 得到 app
TIMEOUT_S = 180.0  # 一件活最多算这么久
EXIT_FAILED = 2
EXIT_BAD_PLAN = 3
RUN_ALL, SHUFFLE = "run_all", "shuffle"


class WorkerError(RuntimeError):
    """那一头没算出来；消息是能直接给用户看的一句中文。"""


# -- 子进程这一头 ---------------------------------------------------------------------------------


def run(job: Any) -> dict[str, Any]:
    """把一件活算完。方案不合格抛 PlanError，别的算不了的抛 WorkerError。"""
    if not isinstance(job, dict) or not isinstance(job.get("db"), str):
        raise WorkerError("交过来的活不完整")
    plan = plan_from_json(job.get("plan"))
    kind = job.get("job")
    try:
        skip = [int(one) for one in job.get("skip") or ()]
        session_id = job.get("session_id")
        session_id = None if session_id is None else int(session_id)
        times, seed = int(job.get("times", replay.SHUFFLE_TIMES)), int(job.get("seed", 1))
    except (TypeError, ValueError):
        raise WorkerError("交过来的活不完整") from None
    with replay.opened(job["db"]) as connection:
        if kind == RUN_ALL:
            return replay.run_all(connection, plan, skip=skip)
        if kind == SHUFFLE:
            try:
                result = replay.shuffle(connection, plan, session_id=session_id, times=times, seed=seed, skip=skip)
            except ValueError as exc:  # 打乱的次数出了范围
                raise WorkerError(str(exc)) from None
            if result is None:
                raise WorkerError("没有这一场的记录")
            return result
    raise WorkerError("不认识的活")


def _fail(message: str, code: int) -> int:
    """出错：最后一行是给用户看的那句话。"""
    sys.stderr.buffer.write(("\n" + message + "\n").encode("utf-8"))
    sys.stderr.buffer.flush()
    return code


def main() -> int:
    try:
        job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError:  # 不是 UTF-8、不是 JSON
        return _fail("交过来的活读不懂", EXIT_FAILED)
    try:
        result = run(job)
    except PlanError as exc:
        return _fail(str(exc), EXIT_BAD_PLAN)
    except WorkerError as exc:
        return _fail(str(exc), EXIT_FAILED)
    except Exception as exc:  # 完整的出错位置也写出去：后端把它记进日志
        sys.stderr.buffer.write(traceback.format_exc().encode("utf-8", errors="replace"))
        return _fail(f"重放时出错了（{type(exc).__name__}）", EXIT_FAILED)
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


# -- 后端进程这一头 --------------------------------------------------------------------------------


def call(job: dict[str, Any], *, timeout: float = TIMEOUT_S) -> dict[str, Any]:
    """起一个子进程把这件活算完，返回它的结果。算不出来抛 WorkerError：消息是那一头说的那句话；超过 timeout
    秒还没算完的停掉。子进程不弹窗口，优先级比后端低一档：机器忙的时候让着正在进行的点击。"""
    command = [sys.executable, "-X", "utf8", *(["-B"] if sys.dont_write_bytecode else []),
               "-m", "app.services.whack.replay_worker"]
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    try:
        done = subprocess.run(command, input=json.dumps(job, ensure_ascii=False).encode("utf-8"), capture_output=True,
                              cwd=BACKEND_ROOT, timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired:
        logger.warning("来财复盘的子进程算了 %.0f 秒还没完，已经停掉", timeout)
        raise WorkerError("算了太久，已经停了") from None
    except OSError as exc:
        logger.warning("来财复盘的子进程起不来：%s", exc)
        raise WorkerError(f"起不了重放的进程：{exc.strerror or type(exc).__name__}") from exc
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", errors="replace").strip()
        logger.warning("来财复盘的子进程没算出来（退出码 %d）：%s", done.returncode, said[-4000:])
        lines = said.splitlines()
        raise WorkerError(lines[-1].strip() if lines else f"重放的进程中途退出了（退出码 {done.returncode}）")
    try:
        result = json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        result = None
    if not isinstance(result, dict):
        logger.warning("来财复盘的子进程交回来的不是结果：%s", done.stdout[:200].decode("utf-8", errors="replace"))
        raise WorkerError("重放的进程交回来的结果读不懂")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
