"""打地鼠: /api/whack. The loop runs in the backend; the page only shows it and steers it.

REST for commands, configuration, hole calibration, records and 保留数据 (the last seconds of the screen
into the save directory, to be annotated); a WebSocket that pushes the status a few times a second; an
MJPEG stream of the frames with the holes and detections drawn on.
"""

import asyncio
import dataclasses
import json
import logging

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import StateDep, WorkspaceDep
from app.api.v1.videos import video_item
from app.bootstrap.state import ApplicationState
from app.core import errors
from app.core.enums import ClassRole
from app.schemas.common import error_statuses
from app.schemas.whack import (
    EffectFilter,
    FrameSize,
    ResultFilter,
    TrendAxis,
    WhackCalibrateRequest,
    WhackClassItem,
    WhackClipResponse,
    WhackConfigItem,
    WhackConfigPatch,
    WhackConfigResponse,
    WhackConnectRequest,
    WhackDevicesResponse,
    WhackEventResponse,
    WhackEventsResponse,
    WhackHolesItem,
    WhackHolesResponse,
    WhackSessionsResponse,
    WhackStatsResponse,
    WhackStatusResponse,
    WhackTrendResponse,
)
from app.services.whack.calibrate import reading_order
from app.services.whack.config import (
    DEFAULT_HOLES,
    LIMITS,
    Hole,
    Holes,
    WhackConfig,
    boss_regions_problem,
    default_boss_regions,
    with_default_roles,
)

logger = logging.getLogger("whack.api")
router = APIRouter(tags=["whack"])

_STATUS_PUSH_S = 0.25
_BOUNDARY = "frame"


def _status(state: ApplicationState) -> WhackStatusResponse:
    return WhackStatusResponse.model_validate(state.whack.snapshot())


# -- device and session ---------------------------------------------------------------------------


@router.get("/api/whack/devices", response_model=WhackDevicesResponse, summary="List adb devices")
def get_devices(state: StateDep) -> WhackDevicesResponse:
    return WhackDevicesResponse.model_validate(state.whack.devices())


@router.get("/api/whack/status", response_model=WhackStatusResponse, summary="Read the loop's status",
            description="与 WebSocket /api/whack/ws 推送的内容相同。")
def get_status(state: StateDep) -> WhackStatusResponse:
    return _status(state)


@router.post("/api/whack/connect", response_model=WhackStatusResponse, summary="Connect a device",
             description="启动 scrcpy（画面 + 触控）并加载模型，连上后开始检测但不点击；通常要几秒。",
             responses=error_statuses(403, 404, 409, 502, 503))
def post_connect(state: StateDep, body: WhackConnectRequest) -> WhackStatusResponse:
    state.whack.connect(serial=body.serial, model_path=body.model_path)
    return _status(state)


@router.post("/api/whack/disconnect", response_model=WhackStatusResponse, summary="Let go of the device")
def post_disconnect(state: StateDep) -> WhackStatusResponse:
    state.whack.disconnect()
    return _status(state)


@router.post("/api/whack/start", response_model=WhackStatusResponse, summary="Start tapping (a session)",
             responses=error_statuses(409, 422))
def post_start(state: StateDep) -> WhackStatusResponse:
    state.whack.start()
    return _status(state)


@router.post("/api/whack/stop", response_model=WhackStatusResponse, summary="Stop tapping",
             description="正在进行的一次点击做完后停止；还在场的地鼠记为 uncertain（stopped）。")
def post_stop(state: StateDep) -> WhackStatusResponse:
    state.whack.stop()
    return _status(state)


@router.post("/api/whack/estop", response_model=WhackStatusResponse, summary="Emergency stop",
             description="立即抬起手指、结束点击，并断开设备。")
def post_estop(state: StateDep) -> WhackStatusResponse:
    state.whack.estop()
    return _status(state)


# -- 保留数据 --------------------------------------------------------------------------------------


@router.post("/api/whack/clip", response_model=WhackClipResponse, status_code=201,
             summary="Keep the last seconds of the screen as annotation data",
             description="把内存里最近 clip_seconds 秒的画面（每秒 clip_fps 帧，原始画面，不带框）存进当前保存位置，"
                         "成为一个可以标注的视频（名字是「打地鼠 + 第一帧的时间」）。存过的帧从内存里去掉，不会存两次。"
                         "连接设备后开始缓存；断开（包括急停）后仍可以保存断开前的画面，直到下次连接的画面把它们挤掉。"
                         "内存里没有画面时返回 WHACK_CLIP_EMPTY（422）。",
             responses=error_statuses(422, 503, 507))
def post_clip(state: StateDep, workspace: WorkspaceDep) -> WhackClipResponse:
    frames = state.whack.clip.frames()
    if not frames:
        raise errors.whack_clip_empty("没有可以保留的画面：连接设备后才会缓存最近的画面，已经保留过的不会再存一次")
    fps = state.whack.config.clip_fps
    record = state.import_clip.save(workspace, frames, fps=fps)
    state.whack.clip.drop_through(frames[-1].t)
    view = state.browse_videos.view(workspace, record)
    return WhackClipResponse(video=video_item(view), frames=view.frame_count, seconds=round(record.duration_seconds, 1))


# -- configuration --------------------------------------------------------------------------------


def _config_response(state: ApplicationState) -> WhackConfigResponse:
    engine = state.whack
    config = engine.config
    return WhackConfigResponse(
        config=WhackConfigItem.model_validate(config.to_json()),
        defaults=WhackConfigItem.model_validate(WhackConfig().to_json()),
        limits={name: (float(low), float(high)) for name, (low, high) in LIMITS.items()},
        classes=[WhackClassItem(id=class_id, name=name, role=config.role(name).value)
                 for class_id, name in sorted(engine.class_names().items())],
    )


@router.get("/api/whack/config", response_model=WhackConfigResponse, summary="Read the tunables")
def get_config(state: StateDep) -> WhackConfigResponse:
    return _config_response(state)


@router.put("/api/whack/config", response_model=WhackConfigResponse, summary="Change some tunables",
            description="只传要改的项；立即生效（点击中也可以改），并存到数据目录的 config.json。"
                        "class_roles 整个替换，没列出的类别用默认作用。")
def put_config(state: StateDep, body: WhackConfigPatch) -> WhackConfigResponse:
    changes = body.model_dump(exclude_none=True)
    if "class_roles" in changes:
        changes["class_roles"] = with_default_roles(
            {name: ClassRole(role) for name, role in changes["class_roles"].items()})
    current = state.whack.config
    for name, value in changes.items():
        if isinstance(getattr(current, name), float) and not isinstance(value, float):
            changes[name] = float(value)
    state.whack.set_config(dataclasses.replace(current, **changes))
    return _config_response(state)


@router.delete("/api/whack/config", response_model=WhackConfigResponse, summary="Back to the default tunables")
def delete_config(state: StateDep) -> WhackConfigResponse:
    state.whack.set_config(WhackConfig())
    return _config_response(state)


# -- holes ----------------------------------------------------------------------------------------


def _holes_response(state: ApplicationState) -> WhackHolesResponse:
    engine = state.whack
    holes = engine.holes
    size = engine.frame_size()
    return WhackHolesResponse(
        holes=WhackHolesItem.model_validate(holes.to_json()),
        is_default=holes == DEFAULT_HOLES,
        frame=FrameSize(width=size[0], height=size[1]) if size else None,
        matches_frame=holes.aspect_matches(*size) if size else None,
    )


@router.get("/api/whack/holes", response_model=WhackHolesResponse, summary="Read the hole positions")
def get_holes(state: StateDep) -> WhackHolesResponse:
    return _holes_response(state)


@router.put("/api/whack/holes", response_model=WhackHolesResponse, summary="Set the hole positions",
            description="洞号即 points 的下标。没给 boss_regions 时，洞按从上到下、从左往右重新编号，"
                        "大怪位置在洞数不变时沿用原来的。点击进行中不能改。", responses=error_statuses(409, 422))
def put_holes(state: StateDep, body: WhackHolesItem) -> WhackHolesResponse:
    points = [(point.x, point.y) for point in body.points]
    if body.boss_regions is not None:
        problem = boss_regions_problem(body.boss_regions, len(points))
        if problem is not None:
            raise errors.validation_error(problem)
        regions = tuple(tuple(region) for region in body.boss_regions)
    else:
        points = reading_order(points, row_gap=body.radius)
        current = state.whack.holes
        regions = current.boss_regions if len(current.points) == len(points) else default_boss_regions(len(points))
    state.whack.set_holes(Holes(frame_width=body.frame_width, frame_height=body.frame_height, radius=body.radius,
                                points=tuple(Hole(x, y) for x, y in points), boss_regions=regions))
    return _holes_response(state)


@router.delete("/api/whack/holes", response_model=WhackHolesResponse, summary="Back to the default holes",
               responses=error_statuses(409))
def delete_holes(state: StateDep) -> WhackHolesResponse:
    state.whack.reset_holes()
    return _holes_response(state)


@router.post("/api/whack/holes/auto", response_model=WhackStatusResponse, status_code=202,
             summary="Calibrate the holes from where moles show up",
             description="在游戏进行中收集 seconds 秒地鼠的位置，然后聚类成洞；进度和结果在状态的 calibration 里。",
             responses=error_statuses(409))
def post_holes_auto(state: StateDep, body: WhackCalibrateRequest) -> WhackStatusResponse:
    state.whack.start_calibration(body.seconds)
    return _status(state)


# -- records --------------------------------------------------------------------------------------


@router.get("/api/whack/stats", response_model=WhackStatsResponse, summary="How many taps each type takes",
            description="只统计被打掉（killed）的：打掉和被抢；超时和 uncertain 不计入。effect 只看其中一种。")
def get_stats(
    state: StateDep,
    session_id: int | None = Query(None, ge=1, description="只看这一次；省略时是全部"),
    effect: EffectFilter = Query("all", description="all：打掉和被抢都算；kill_self：只算打掉；kill_other：只算被抢"),
) -> WhackStatsResponse:
    stats = state.whack.store.stats(session_id=session_id, effect_role=None if effect == "all" else effect)
    order = _class_order(state)
    stats["classes"].sort(key=lambda item: (item["samples"] == 0, order.get(item["class_name"], 1_000_000)))
    return WhackStatsResponse(session_id=session_id, effect=effect, **stats)


def _class_order(state: ApplicationState) -> dict[str, int]:
    """Type name → its place among the model's classes."""
    return {name: index for index, name in sorted(state.whack.class_names().items())}


@router.get("/api/whack/trend", response_model=WhackTrendResponse, summary="How the numbers change over time",
            description="把地鼠按第一次看到的时间分段，每段按小怪 / 大怪和每个类型统计：出现几只、各种结果几只、"
                        "一共点了几下、被打掉的要几下（中位数和四分位，按 effect 筛选）。"
                        "axis=timeline：每次从开始起按 bucket_s 切段，各次按先后排；axis=hour：按一天中的几点，"
                        "所有记录合在一起。每段的 seconds 是实际在点击的秒数，算每分钟多少用它。",
            responses=error_statuses(422))
def get_trend(
    state: StateDep,
    session_id: int | None = Query(None, ge=1, description="只看这一次；省略时是全部"),
    effect: EffectFilter = Query("all", description="哪些被打掉的计入「要几下」：all / kill_self（打掉）/ kill_other（被抢）"),
    axis: TrendAxis = Query("timeline", description="timeline：按时间先后；hour：按一天中的几点"),
    bucket_s: int | None = Query(None, ge=0, le=86400,
                                 description="timeline 每段多少秒（60–86400）；0 为每次一段；省略时自动选，全部不超过 30 段"),
) -> WhackTrendResponse:
    if bucket_s is not None and 0 < bucket_s < 60:
        raise errors.validation_error("每段至少 60 秒")
    trend = state.whack.store.trend(session_id=session_id, effect_role=None if effect == "all" else effect,
                                    axis=axis, width=bucket_s)
    order = _class_order(state)
    trend["classes"].sort(key=lambda item: (item["kind"] == "boss", order.get(item["key"], 1_000_000), item["key"]))
    return WhackTrendResponse(session_id=session_id, effect=effect, axis=axis, bucket_s=trend["width"],
                              buckets=trend["buckets"], kinds=trend["kinds"], classes=trend["classes"])


@router.get("/api/whack/sessions", response_model=WhackSessionsResponse, summary="List the sessions")
def get_sessions(state: StateDep, limit: int = Query(100, ge=1, le=1000)) -> WhackSessionsResponse:
    return WhackSessionsResponse.model_validate({"sessions": state.whack.store.sessions(limit)})


@router.get("/api/whack/events", response_model=WhackEventsResponse, summary="List the moles, newest first",
            responses=error_statuses(422))
def get_events(
    state: StateDep,
    session_id: int | None = Query(None, ge=1),
    class_name: str | None = Query(None, max_length=100),
    outcome: ResultFilter | None = Query(None, description="killed：打掉（自己）；stolen：被抢；escaped：超时；uncertain：不确定"),
    before_id: int | None = Query(None, ge=1, description="翻页：只要 id 小于它的"),
    limit: int = Query(100, ge=1, le=500),
    from_s: float | None = Query(None, ge=0, le=10_000_000,
                                 description="只要这一次开始后这么多秒及以后才出现的（要同时给 session_id）"),
    to_s: float | None = Query(None, gt=0, le=10_000_000,
                               description="只要这一次开始后这么多秒以前出现的（要同时给 session_id）"),
) -> WhackEventsResponse:
    if (from_s is not None or to_s is not None) and session_id is None:
        raise errors.validation_error("按时段筛选要同时给 session_id")
    events = state.whack.store.events(session_id=session_id, class_name=class_name, result=outcome,
                                      before_id=before_id, limit=limit, from_s=from_s, to_s=to_s)
    return WhackEventsResponse.model_validate({
        "events": events, "next_before_id": events[-1]["id"] if len(events) == limit else None,
    })


@router.get("/api/whack/events/{mole_id}", response_model=WhackEventResponse, summary="One mole with its taps",
            responses=error_statuses(404))
def get_event(state: StateDep, mole_id: int) -> WhackEventResponse:
    event = state.whack.store.event(mole_id)
    if event is None:
        raise errors.AppError("NOT_FOUND", "没有这只地鼠的记录")
    return WhackEventResponse.model_validate({"event": event})


@router.get("/api/whack/keyframes/{session_id}/{name}", summary="A keyframe (JPEG)", response_class=FileResponse,
            responses=error_statuses(404))
def get_keyframe(state: StateDep, session_id: int, name: str) -> FileResponse:
    return FileResponse(state.whack.store.keyframe(session_id, name), media_type="image/jpeg")


# -- preview --------------------------------------------------------------------------------------


@router.get("/api/whack/preview.jpg", summary="The newest preview frame (JPEG)", responses=error_statuses(409),
            response_class=Response)
async def get_preview_jpeg(state: StateDep) -> Response:
    engine = state.whack
    if not engine.connected:
        raise errors.whack_not_connected("没有连接设备")
    engine.preview.poke()
    seq, jpeg = engine.preview.latest()
    if jpeg is None:
        seq, jpeg = await run_in_threadpool(engine.preview.wait, seq, 2.0)
    if jpeg is None:
        raise errors.whack_not_connected("还没有画面")
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/whack/preview.mjpg", summary="Live preview (MJPEG)", response_class=StreamingResponse,
            description="multipart/x-mixed-replace，可直接放进 <img src>。帧率按配置 preview_fps（10–15 合适）。",
            responses=error_statuses(409))
async def get_preview_stream(
    state: StateDep,
    limit: int | None = Query(None, ge=1, le=1_000_000, description="发这么多帧后结束（调试用）"),
) -> StreamingResponse:
    engine = state.whack
    if not engine.connected:
        raise errors.whack_not_connected("没有连接设备")

    async def parts():
        engine.preview.attach()
        try:
            sent, last = 0, -1
            while engine.connected:
                seq, jpeg = engine.preview.latest()
                if jpeg is not None and seq != last:
                    last = seq
                    yield (f"--{_BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n"
                           .encode("ascii") + jpeg + b"\r\n")
                    sent += 1
                    if limit is not None and sent >= limit:
                        return
                await asyncio.sleep(1.0 / max(engine.config.preview_fps, 1) / 2)
        finally:
            engine.preview.detach()

    return StreamingResponse(parts(), media_type=f"multipart/x-mixed-replace; boundary={_BOUNDARY}",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.websocket("/api/whack/ws")
async def whack_status_socket(websocket: WebSocket) -> None:
    """The status as JSON (same as GET /api/whack/status), on connecting and whenever it changed."""
    state = getattr(websocket.app.state, "runtime", None)
    if not isinstance(state, ApplicationState):
        await websocket.close(code=1011)
        return
    await websocket.accept()
    last = None
    try:
        while True:
            text = json.dumps(_status(state).model_dump(mode="json"), ensure_ascii=False)
            if text != last:
                await websocket.send_text(text)
                last = text
            # Waiting on the client instead of sleeping: a closed page ends this at once
            try:
                message = await asyncio.wait_for(websocket.receive(), _STATUS_PUSH_S)
            except asyncio.TimeoutError:
                continue
            if message["type"] == "websocket.disconnect":
                return
    except (WebSocketDisconnect, RuntimeError):
        return
