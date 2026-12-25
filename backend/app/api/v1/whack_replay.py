"""来财复盘：/api/whack/replay。拿库里保存的对局，按自己定的倍率方案重放，和实际对比。

只读库、只算账，不碰设备，也不改实时的打法：点击进行中也可以用。方案存在数据目录的 replay_plans.json。

单场的重放轻，在后端进程里直接算；全部场次、整库的打乱对照要算好几秒，交给另一个进程
（app.services.whack.replay_worker），不和正在进行的点击抢。
"""

import logging
import sqlite3
import threading
from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter

from app.api.deps import StateDep
from app.bootstrap.state import ApplicationState
from app.core import errors
from app.schemas.common import error_statuses
from app.schemas.whack_replay import (
    ReplayAllResponse,
    ReplayPlanItem,
    ReplayPlansBody,
    ReplayPlansResponse,
    ReplayRunAllRequest,
    ReplayRunRequest,
    ReplayRunResponse,
    ReplaySessionsResponse,
    ReplayShuffleRequest,
    ReplayShuffleResponse,
)
from app.services.whack import replay, replay_worker
from app.services.whack.config import ConfigFiles
from app.services.whack.stake_rules import (
    EXAMPLE_PLANS,
    Plan,
    PlanError,
    check_plans,
    plan_from_json,
    plan_to_json,
    plans_from_json,
    plans_to_json,
)

logger = logging.getLogger("whack.api")
router = APIRouter(tags=["whack"])

_plans_lock = threading.Lock()  # 读方案和存方案不同时进行：Windows 上文件正开着就换不成新的
_heavy_lock = threading.Lock()  # 交给另一个进程的活一次只算一件：连着点几次不会同时起好几个进程
_HEAVY_WAIT_S = 120.0  # 前面那一件还在算时最多等这么久


def _files(state: ApplicationState) -> ConfigFiles:
    return ConfigFiles(state.settings.whack.data_dir)


def _plans_response(plans: Sequence[Plan]) -> ReplayPlansResponse:
    return ReplayPlansResponse(
        plans=[ReplayPlanItem.model_validate(plan_to_json(plan)) for plan in plans],
        examples=[ReplayPlanItem.model_validate(plan_to_json(plan)) for plan in EXAMPLE_PLANS])


def _plan(item: ReplayPlanItem) -> Plan:
    """请求里的方案；不合格：VALIDATION_ERROR，detail 是那一句中文。"""
    try:
        return plan_from_json(item.model_dump(exclude_none=True))
    except PlanError as exc:
        raise errors.validation_error(str(exc)) from exc


def _running(state: ApplicationState) -> int | None:
    """正在打的那一场的 id；没在打：None。"""
    session = state.whack.snapshot().get("session")
    return session["id"] if session is not None and session.get("ended_at") is None else None


def _unreadable(exc: sqlite3.Error) -> errors.AppError:
    logger.warning("来财复盘读不了对局的记录：%s", exc)
    return errors.whack_replay_failed("读不了对局的记录，过一会儿再试")


def _heavy(job: dict[str, Any]) -> dict[str, Any]:
    """交给另一个进程算的一件活；算不出来：WHACK_REPLAY_FAILED，detail 是那一头说的那句话。"""
    if not _heavy_lock.acquire(timeout=_HEAVY_WAIT_S):
        raise errors.whack_replay_failed("前面的一次重放还没算完，过一会儿再试")
    try:
        return replay_worker.call(job)
    except replay_worker.WorkerError as exc:
        raise errors.whack_replay_failed(str(exc)) from exc
    finally:
        _heavy_lock.release()


# -- 方案 ----------------------------------------------------------------------------------------


@router.get("/api/whack/replay/plans", response_model=ReplayPlansResponse, response_model_exclude_none=True,
            summary="Read the saved stake plans",
            description="已保存的倍率方案，和几个示例（examples：不能改，可以拿来另存一份）。方案只用于重放，"
                        "不改实时的打法。文件里读不出来的方案略过（记入日志）；文件在但这一刻读不了返回 STORAGE_ERROR"
                        "（500），不当成一个方案都没有。",
            responses=error_statuses(500))
def get_replay_plans(state: StateDep) -> ReplayPlansResponse:
    with _plans_lock:
        try:
            data = _files(state).load_replay_plans()
        except OSError as exc:
            raise errors.storage_error(exc) from exc
    return _plans_response(plans_from_json(data))


@router.put("/api/whack/replay/plans", response_model=ReplayPlansResponse, response_model_exclude_none=True,
            summary="Replace the saved stake plans",
            description="整份替换，存到数据目录的 replay_plans.json。有一个不合格就都不存，返回 VALIDATION_ERROR（422），"
                        "detail 是哪里不对的那一句（不止一个方案时前面带「第 N 个方案：」）。",
            responses=error_statuses(422, 500))
def put_replay_plans(state: StateDep, body: ReplayPlansBody) -> ReplayPlansResponse:
    plans: list[Plan] = []
    for number, item in enumerate(body.plans, 1):
        try:
            plans.append(plan_from_json(item.model_dump(exclude_none=True)))
        except PlanError as exc:
            where = f"第 {number} 个方案：" if len(body.plans) > 1 else ""
            raise errors.validation_error(f"{where}{exc}") from exc
    try:
        check_plans(plans)
    except PlanError as exc:
        raise errors.validation_error(str(exc)) from exc
    with _plans_lock:
        try:
            _files(state).save_replay_plans(plans_to_json(plans))
        except OSError as exc:
            raise errors.storage_error(exc) from exc
    return _plans_response(plans)


# -- 场次 ----------------------------------------------------------------------------------------


@router.get("/api/whack/replay/sessions", response_model=ReplaySessionsResponse,
            summary="List the sessions that can be replayed",
            description="库里保存的对局，最新的在前；running 是正在打的那一场（没在打为 null）。还没有记录时是空的。",
            responses=error_statuses(500))
def get_replay_sessions(state: StateDep) -> ReplaySessionsResponse:
    try:
        with replay.opened(state.whack.store.path) as connection:
            sessions = replay.list_sessions(connection)
    except sqlite3.Error as exc:
        raise _unreadable(exc) from exc
    return ReplaySessionsResponse.model_validate({"running": _running(state), "sessions": sessions})


# -- 重放 ----------------------------------------------------------------------------------------


@router.post("/api/whack/replay/run", response_model=ReplayRunResponse, summary="Replay one session",
             description="把一场对局按一个方案重放一遍：每一下还是原来的结果（扣没扣钱、打没打掉、倍数都不变），只是"
                         "受规则管的点击（点在六类大怪上、倍率比那一场平时的高的）换成规则要的档。plan 为 null："
                         "只出实际的那一半。金额都是金币，时刻都是开始后的秒。没有这一场返回 NOT_FOUND（404），"
                         "方案不合格返回 VALIDATION_ERROR（422）。正在打的那一场也可以放：算到眼下为止。",
             responses=error_statuses(404, 422, 500))
def post_replay_run(state: StateDep, body: ReplayRunRequest) -> ReplayRunResponse:
    plan = None if body.plan is None else _plan(body.plan)
    try:
        with replay.opened(state.whack.store.path) as connection:
            result = replay.run_session(connection, body.session_id, plan)
    except sqlite3.Error as exc:
        raise _unreadable(exc) from exc
    if result is None:
        raise errors.AppError("NOT_FOUND", "没有这一场的记录")
    return ReplayRunResponse.model_validate(result)


@router.post("/api/whack/replay/run-all", response_model=ReplayAllResponse, summary="Replay every session",
             description="用这个方案把全部场次各重放一遍（另外各按「只用起始档」放一遍），只要合计；在另一个进程里算，"
                         "通常几秒。正在打的那一场、没有受规则管的点击的场次不算，列在 skipped 里。算不出来返回 "
                         "WHACK_REPLAY_FAILED（500），detail 是原因。",
             responses=error_statuses(422, 500))
def post_replay_run_all(state: StateDep, body: ReplayRunAllRequest) -> ReplayAllResponse:
    plan = _plan(body.plan)
    running = _running(state)
    result = _heavy({"db": str(state.whack.store.path), "job": replay_worker.RUN_ALL, "plan": plan_to_json(plan),
                     "skip": [] if running is None else [running]})
    return ReplayAllResponse.model_validate(result)


@router.post("/api/whack/replay/shuffle", response_model=ReplayShuffleResponse,
             summary="Shuffle the order of the bosses and replay",
             description="打乱顺序对照：规则比「只用起始档」多赚（或多亏）的，是它看出了先后顺序里的什么，还是换一种"
                         "先后也差不多。把大怪的先后随机打乱 times 次，每次按同一个方案算（按只算的账：一只大怪从头到"
                         "尾用它开打时的那一档），给出这些结果的分布，以及真实顺序排在里面的百分位。session_id 为 "
                         "null：全部场次（各场在场内打乱，在另一个进程里算，通常几秒；正在打的那一场不算）。没有这一场"
                         "返回 NOT_FOUND（404）。",
             responses=error_statuses(404, 422, 500))
def post_replay_shuffle(state: StateDep, body: ReplayShuffleRequest) -> ReplayShuffleResponse:
    plan = _plan(body.plan)
    if body.session_id is None:
        running = _running(state)
        result = _heavy({"db": str(state.whack.store.path), "job": replay_worker.SHUFFLE, "plan": plan_to_json(plan),
                         "skip": [] if running is None else [running], "session_id": None, "times": body.times,
                         "seed": body.seed})
        return ReplayShuffleResponse.model_validate(result)
    try:
        with replay.opened(state.whack.store.path) as connection:
            found = replay.shuffle(connection, plan, session_id=body.session_id, times=body.times, seed=body.seed)
    except sqlite3.Error as exc:
        raise _unreadable(exc) from exc
    if found is None:
        raise errors.AppError("NOT_FOUND", "没有这一场的记录")
    return ReplayShuffleResponse.model_validate(found)
