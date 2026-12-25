"""打地鼠：/api/whack。循环在后端运行；页面只显示它并操控它。

REST 用于命令、配置、洞校准、动作和触发条件（以及手动操作设备来
录制动作）、记录、数据管理（把记录从数据库移入回收站，以及移回；把记成不确定的画面放进保存位置）和
保留数据（把屏幕最近几秒写入保存位置，以便标注）；一个 WebSocket 每秒推送几次
状态；一个 MJPEG 流，传输画上了洞和检测结果的帧。
"""

import asyncio
import dataclasses
import json
import logging

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import StateDep, WorkspaceDep, refuse_while_checking_labels
from app.api.v1.videos import video_item
from app.bootstrap.state import ApplicationState
from app.clients.video_reader import make_thumbnail
from app.core import errors
from app.core.config.constant import THUMB_JPEG_QUALITY, THUMB_LONG_SIDE
from app.core.enums import ClassRole
from app.schemas.common import error_statuses
from app.schemas.whack import (
    EffectFilter,
    FrameSize,
    KindWire,
    ResultFilter,
    TrendAxis,
    WhackCalibrateRequest,
    WhackBalanceResponse,
    WhackClassItem,
    WhackClipResponse,
    WhackConfigItem,
    WhackConfigPatch,
    WhackConfigResponse,
    WhackConnectRequest,
    WhackDataChangeResponse,
    WhackDataPreviewResponse,
    WhackDataResponse,
    WhackDataSelection,
    WhackDevicesResponse,
    WhackEventResponse,
    WhackEventsResponse,
    WhackFlowItem,
    WhackFlowTriggerItem,
    WhackFlowsBody,
    WhackFlowsResponse,
    WhackGainsResponse,
    WhackHolesItem,
    WhackHolesResponse,
    WhackKeyframesDeleteRequest,
    WhackKeyframesDeleteResponse,
    WhackNotifyItem,
    WhackNotifyPatch,
    WhackNotifyResponse,
    WhackNotifySentItem,
    WhackNotifyTestRequest,
    WhackRemoteItem,
    WhackRemotePatch,
    WhackRemoteResponse,
    WhackRemoteTryRequest,
    WhackRemoteTryResponse,
    WhackOperateRequest,
    WhackSessionsResponse,
    WhackStakeRequest,
    WhackStatsResponse,
    WhackStatusResponse,
    WhackTrendResponse,
    WhackUncertainFramesResponse,
)
from app.services.whack.calibrate import reading_order
from app.services.whack.cleanup import Selection, selection
from app.services.whack.config import (
    DEFAULT_HOLES,
    LIMITS,
    Hole,
    Holes,
    WhackConfig,
    boss_regions_problem,
    config_problem,
    default_boss_regions,
    lowconf_skip_of,
    uncertain_reasons_of,
    with_default_lifetimes,
    with_default_roles,
    with_default_waits,
)
from app.clients.feishu import FeishuError
from app.services.whack.notify import notify_problem
from app.services.whack.remote import COMMANDS, RemoteUser, explain, parse, remote_problem
from app.services.whack.flows import (
    FlowError,
    check_flows,
    flow_from_json,
    flow_to_json,
    step_from_json,
    trigger_from_json,
    trigger_to_json,
)

logger = logging.getLogger("whack.api")
router = APIRouter(tags=["whack"])

_STATUS_PUSH_S = 0.25
_BOUNDARY = "frame"
# 关键帧以它所属地鼠的 id 只写一次，而 id 从不重复分配
_KEYFRAME_THUMB_CACHE = {"Cache-Control": "private, max-age=86400"}


def _status(state: ApplicationState) -> WhackStatusResponse:
    return WhackStatusResponse.model_validate(state.whack.snapshot())


# -- 设备与会话 ---------------------------------------------------------------------------


@router.get("/api/whack/devices", response_model=WhackDevicesResponse, summary="List adb devices")
def get_devices(state: StateDep) -> WhackDevicesResponse:
    return WhackDevicesResponse.model_validate(state.whack.devices())


@router.get("/api/whack/status", response_model=WhackStatusResponse, summary="Read the loop's status",
            description="与 WebSocket /api/whack/ws 推送的内容相同。")
def get_status(state: StateDep) -> WhackStatusResponse:
    return _status(state)


@router.post("/api/whack/connect", response_model=WhackStatusResponse, summary="Connect a device",
             description="启动 scrcpy（画面 + 触控）并加载模型，连上后开始检测但不点击；通常要几秒。"
                         "自动标注、训练导出、检测展示或标注质检在用显卡时返回 409。",
             responses=error_statuses(403, 404, 409, 502, 503))
def post_connect(state: StateDep, body: WhackConnectRequest) -> WhackStatusResponse:
    refuse_while_checking_labels(state)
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
                         "成为一个可以标注的视频（名字是「来财 + 第一帧的时间」）。存过的帧从内存里去掉，不会存两次。"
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


# -- 配置 --------------------------------------------------------------------------------


def _config_response(state: ApplicationState) -> WhackConfigResponse:
    engine = state.whack
    config = engine.config
    return WhackConfigResponse(
        config=WhackConfigItem.model_validate(config.to_json()),
        defaults=WhackConfigItem.model_validate(WhackConfig().to_json()),
        limits={name: (float(low), float(high)) for name, (low, high) in LIMITS.items()},
        classes=[WhackClassItem(id=class_id, name=name, role=config.role(name).value, life_ms=config.life_ms(name))
                 for class_id, name in sorted(engine.class_names().items())],
    )


@router.get("/api/whack/config", response_model=WhackConfigResponse, summary="Read the tunables")
def get_config(state: StateDep) -> WhackConfigResponse:
    return _config_response(state)


@router.put("/api/whack/config", response_model=WhackConfigResponse, summary="Change some tunables",
            description="只传要改的项；立即生效（点击中也可以改），并存到数据目录的 config.json。"
                        "class_roles、class_life_ms、class_wait_ms 整个替换，没列出的类别用默认的作用、出场时长和"
                        "大怪出来后先等的时间。uncertain_reasons 也整个替换（给空的就是哪种原因都不放），"
                        "lowconf_skip_classes 也是（给空的就是每一类都看；重复的只留一个）。"
                        "低置信度截图的下限 lowconf_min 要小于上限 lowconf_max，自动倍率打大怪的倍率 stake_boss "
                        "不能低于平时的 stake_low，否则 VALIDATION_ERROR（422）。点击中关掉自动倍率（stake_auto）时"
                        "先把倍率调回 stake_low。",
            responses=error_statuses(422))
def put_config(state: StateDep, body: WhackConfigPatch) -> WhackConfigResponse:
    changes = body.model_dump(exclude_none=True)
    if "class_roles" in changes:
        changes["class_roles"] = with_default_roles(
            {name: ClassRole(role) for name, role in changes["class_roles"].items()})
    if "class_life_ms" in changes:
        changes["class_life_ms"] = with_default_lifetimes(changes["class_life_ms"])
    if "class_wait_ms" in changes:
        changes["class_wait_ms"] = with_default_waits(changes["class_wait_ms"])
    if "uncertain_reasons" in changes:
        changes["uncertain_reasons"] = uncertain_reasons_of(changes["uncertain_reasons"])
    if "lowconf_skip_classes" in changes:
        changes["lowconf_skip_classes"] = lowconf_skip_of(changes["lowconf_skip_classes"])
    current = state.whack.config
    for name, value in changes.items():
        if isinstance(getattr(current, name), float) and not isinstance(value, float):
            changes[name] = float(value)
    config = dataclasses.replace(current, **changes)
    problem = config_problem(config)
    if problem is not None:
        raise errors.validation_error(problem)
    state.whack.set_config(config)
    return _config_response(state)


@router.delete("/api/whack/config", response_model=WhackConfigResponse, summary="Back to the default tunables")
def delete_config(state: StateDep) -> WhackConfigResponse:
    state.whack.set_config(WhackConfig())
    return _config_response(state)


# -- 通知 --------------------------------------------------------------------------------------


def _notify_response(state: ApplicationState) -> WhackNotifyResponse:
    notifier = state.whack.notify
    last = notifier.last
    return WhackNotifyResponse(
        notify=WhackNotifyItem.model_validate(notifier.config.to_json()),
        last=None if last is None else WhackNotifySentItem.model_validate(last.to_json()),
    )


@router.get("/api/whack/notify", response_model=WhackNotifyResponse, summary="Read where messages are sent",
            description="通知的设置：大怪盈亏达标、自动停止点击、点击中出错或设备断开时，往飞书群的自定义机器人发一条消息；"
                        "on_reply 开着时，遥控（/api/whack/remote）收到指令后的回话也由它发到群里。"
                        "存在数据目录的 notify.json 里，和可调参数分开（恢复默认参数不动它）。")
def get_notify(state: StateDep) -> WhackNotifyResponse:
    return _notify_response(state)


@router.put("/api/whack/notify", response_model=WhackNotifyResponse, summary="Change where messages are sent",
            description="只传要改的项，立即生效。feishu_webhook 要是飞书机器人的整条地址"
                        "（https://open.feishu.cn/open-apis/bot/v2/hook/…），给空的就是不发；"
                        "不是这样的地址返回 VALIDATION_ERROR（422）。前后的空白会去掉。",
            responses=error_statuses(422))
def put_notify(state: StateDep, body: WhackNotifyPatch) -> WhackNotifyResponse:
    notifier = state.whack.notify
    changes = {name: value.strip() if isinstance(value, str) else value
               for name, value in body.model_dump(exclude_none=True).items()}
    config = dataclasses.replace(notifier.config, **changes)
    problem = notify_problem(config)
    if problem is not None:
        raise errors.validation_error(problem)
    try:
        notifier.set_config(config)
    except OSError as exc:
        raise errors.storage_error(exc) from exc
    return _notify_response(state)


@router.post("/api/whack/notify/test", response_model=WhackNotifyResponse, summary="Send a test message now",
             description="现在就发一条测试消息，发完才返回（通常几秒，连不上时最多半分钟）。用请求里给的地址和密钥，没给的用存着的："
                         "页面上填好了可以先试再保存。地址空着或不对返回 VALIDATION_ERROR（422）；连不上飞书、"
                         "飞书不收（关键词、签名不对，机器人被删了）返回 WHACK_NOTIFY_FAILED（502），detail 里是原因。",
             responses=error_statuses(422, 502))
def post_notify_test(state: StateDep, body: WhackNotifyTestRequest | None = None) -> WhackNotifyResponse:
    notifier = state.whack.notify
    saved = notifier.config
    given = body.model_dump(exclude_none=True) if body is not None else {}
    config = dataclasses.replace(saved, **{name: value.strip() for name, value in given.items()})
    if not config.feishu_webhook:
        raise errors.validation_error("还没有填飞书机器人的 Webhook 地址")
    problem = notify_problem(config)
    if problem is not None:
        raise errors.validation_error(problem)
    try:
        notifier.test(config.feishu_webhook, config.feishu_secret)
    except FeishuError as exc:
        raise errors.whack_notify_failed(exc.detail) from exc
    return _notify_response(state)


# -- 遥控 --------------------------------------------------------------------------------------


def _remote_response(state: ApplicationState) -> WhackRemoteResponse:
    remote = state.whack.remote
    return WhackRemoteResponse(remote=WhackRemoteItem.model_validate(remote.config.to_json()),
                               commands=[spec.to_json() for spec in COMMANDS], **remote.status())


@router.get("/api/whack/remote", response_model=WhackRemoteResponse, summary="Read the remote control by Feishu",
            description="飞书遥控的设置和现在的情况：在飞书里给机器人发一句话（「开始」「停止」「换房间」「倍率 5万」…），"
                        "后端照着做再回一句。机器人是飞书「企业自建应用」的机器人（用长连接收消息），和发通知的群机器人"
                        "不是一个。回话：通知（/api/whack/notify）填了群机器人的地址、on_reply 开着时由群机器人发到群里，"
                        "第一行写着回的是哪一句，不然回在那条消息下面；会改变状态的指令，回话最后接上现在的情况。"
                        "只有 users 里的人发的才做。存在数据目录的 remote.json 里，和可调参数分开。")
def get_remote(state: StateDep) -> WhackRemoteResponse:
    return _remote_response(state)


@router.put("/api/whack/remote", response_model=WhackRemoteResponse, summary="Change the remote control by Feishu",
            description="只传要改的项，立即生效；users 整个替换。开关或凭据变了，后端会换一条和飞书的连接"
                        "（旧的那条要等它停下，最多几秒），连没连上看返回里的 link（刚改完多半还是 connecting，"
                        "过一两秒再读）。enabled 为 true 而 App ID 或 App Secret 空着、users 里有重复的，"
                        "返回 VALIDATION_ERROR（422）。前后的空白会去掉。",
            responses=error_statuses(422))
def put_remote(state: StateDep, body: WhackRemotePatch) -> WhackRemoteResponse:
    remote = state.whack.remote
    changes = body.model_dump(exclude_none=True)
    for name in ("app_id", "app_secret"):
        if name in changes:
            changes[name] = changes[name].strip()
    if "users" in changes:
        changes["users"] = tuple(RemoteUser(user["id"].strip(), user["name"].strip()) for user in changes["users"])
    config = dataclasses.replace(remote.config, **changes)
    problem = remote_problem(config)
    if problem is not None:
        raise errors.validation_error(problem)
    try:
        remote.set_config(config)
    except OSError as exc:
        raise errors.storage_error(exc) from exc
    return _remote_response(state)


@router.post("/api/whack/remote/reconnect", response_model=WhackRemoteResponse,
             summary="Connect to Feishu again",
             description="重新连一次飞书：凭据不对之类的拒绝之后后端不会自己再试，在飞书那边改好了用它。"
                         "遥控关着时什么都不做。连没连上看返回里的 link（多半还是 connecting，过一两秒再读）。")
def post_remote_reconnect(state: StateDep) -> WhackRemoteResponse:
    state.whack.remote.reconnect()
    return _remote_response(state)


@router.post("/api/whack/remote/try", response_model=WhackRemoteTryResponse, summary="See what a sentence would do",
             description="这一句发给机器人会被认成什么、会做什么：只认，不真的去做（页面上的「试一句」）。"
                         "动作的名字按现在存着的动作认。")
def post_remote_try(state: StateDep, body: WhackRemoteTryRequest) -> WhackRemoteTryResponse:
    names = [flow.name for flow in state.whack.flows]
    understood, meaning = explain(parse(body.text, names), names)
    return WhackRemoteTryResponse(understood=understood, meaning=meaning)


# -- 洞 ----------------------------------------------------------------------------------------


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


# -- 动作和触发条件（接口里动作叫 flow）----------------------------------------------------------


def _flows_response(state: ApplicationState) -> WhackFlowsResponse:
    engine = state.whack
    return WhackFlowsResponse(
        flows=[WhackFlowItem.model_validate(flow_to_json(flow)) for flow in engine.flows],
        triggers=[WhackFlowTriggerItem.model_validate(trigger_to_json(trigger)) for trigger in engine.triggers])


@router.get("/api/whack/flows", response_model=WhackFlowsResponse, summary="Read the actions and their triggers")
def get_flows(state: StateDep) -> WhackFlowsResponse:
    return _flows_response(state)


@router.put("/api/whack/flows", response_model=WhackFlowsResponse, summary="Replace the actions and their triggers",
            description="动作（flows）和触发条件（triggers）整份替换。每个触发条件绑定一个动作（flow_id），它的条件全部"
                        "满足并持续 hold_ms 时执行那个动作；触发条件的顺序就是优先级：几个同时到期时先执行前面的。"
                        "立即生效（点击中也可以改），存到数据目录的 flows.json；正在执行的动作按改之前的做完。",
            responses=error_statuses(422, 507))
def put_flows(state: StateDep, body: WhackFlowsBody) -> WhackFlowsResponse:
    try:
        flows = [flow_from_json(item.model_dump(exclude_none=True)) for item in body.flows]
        triggers = [trigger_from_json(item.model_dump(), f"第 {number} 个触发条件")
                    for number, item in enumerate(body.triggers, 1)]
        check_flows(flows, triggers)
    except FlowError as exc:
        raise errors.validation_error(str(exc)) from exc
    state.whack.set_flows(flows, triggers)
    return _flows_response(state)


@router.post("/api/whack/flows/cancel", response_model=WhackStatusResponse, summary="Stop the action that runs",
             description="正在执行的动作停下（按住的手指立即抬起），没有在执行的动作时什么也不做。")
def post_cancel_flow(state: StateDep) -> WhackStatusResponse:
    state.whack.cancel_flow()
    return _status(state)


@router.post("/api/whack/flows/{flow_id}/run", response_model=WhackStatusResponse, summary="Run an action now",
             description="手动执行一次动作，不看触发条件，点击进行中也可以（页面上的快捷按钮就是它）。正在进行的那次点击"
                         "做完后开始，执行期间不点地鼠；进度在状态的 flow 里，结果在 flow_runs 里。选点时的画面比例和现在"
                         "不同时返回 WHACK_FLOW_MISFIT。",
             responses=error_statuses(404, 409))
def post_run_flow(state: StateDep, flow_id: str) -> WhackStatusResponse:
    state.whack.run_flow(flow_id)
    return _status(state)


@router.post("/api/whack/operate", response_model=WhackStatusResponse, summary="Tap, swipe or press back by hand",
             description="立即在设备上点一下、滑一下或按返回键（坐标是画面的比例），做完才返回。给页面录制动作用："
                         "点击进行中或动作执行中不能用。", responses=error_statuses(409, 422))
def post_operate(state: StateDep, body: WhackOperateRequest) -> WhackStatusResponse:
    try:
        step = step_from_json(body.model_dump(exclude_none=True), "操作")
    except FlowError as exc:
        raise errors.validation_error(str(exc)) from exc
    state.whack.operate(step)
    return _status(state)


@router.post("/api/whack/stake", response_model=WhackStatusResponse, status_code=202,
             summary="Set the game's stake by hand",
             description="把游戏里的倍率调到 stake：点游戏自己的控件（箭头一次一档，或面板直接选），每点一下都按画面上"
                         "读到的倍率核对。马上返回；进度在状态的 stake.changing 里，结果是 stake.log 的第一条。用来确认控件"
                         "的位置对、点得动。点击进行中、动作执行中或另一次切换还没结束时返回 WHACK_BUSY；画面比例和控件"
                         "布局对不上（读不了倍率）时返回 WHACK_STAKE_UNREADABLE。",
             responses=error_statuses(409, 422))
def post_stake(state: StateDep, body: WhackStakeRequest) -> WhackStatusResponse:
    state.whack.set_stake(body.stake, body.method)
    return _status(state)


# -- 记录 --------------------------------------------------------------------------------------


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
    """类型名 → 它在模型类别中的位置。"""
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


@router.get("/api/whack/sessions/{session_id}/balance", response_model=WhackBalanceResponse,
            summary="How the balance moved during a session",
            description="这一次的余额曲线：点击进行中读到的余额，变了就存一笔（每秒最多一笔），还在进行的那一次也能看。"
                        "有余额曲线之前的记录用每一下点击前读到的余额（source=clicks）。同时给点击时的倍率：stakes 是连着用"
                        "同一档点的一段一段（一段保持到下一段开始），stake_levels 是每一档一共点了几下。"
                        "没有这一次返回 NOT_FOUND（404）。",
            responses=error_statuses(404))
def get_session_balance(state: StateDep, session_id: int) -> WhackBalanceResponse:
    curve = state.whack.store.balance_curve(session_id)
    if curve is None:
        raise errors.AppError("NOT_FOUND", "没有这一次的记录")
    return WhackBalanceResponse.model_validate(curve)


@router.get("/api/whack/gains", response_model=WhackGainsResponse, summary="What each session won or lost",
            description="每一次点击的本金（读到的第一笔余额）和最后一笔余额，最早的在前，不限个数：盈亏 = end − start，"
                        "和那一次余额曲线的第一笔、最后一笔是同一个数。页面按范围（全部，或一段时间里开始的那些）把它们"
                        "加起来。两次之间余额的变化（充值、转出、在别处玩）不在任何一次里，不算盈亏。一笔余额都没读到的"
                        "那一次 start、end 为 null。")
def get_gains(state: StateDep) -> WhackGainsResponse:
    return WhackGainsResponse.model_validate({"sessions": state.whack.store.gains()})


@router.get("/api/whack/events", response_model=WhackEventsResponse, summary="List the moles, newest first",
            responses=error_statuses(422))
def get_events(
    state: StateDep,
    session_id: int | None = Query(None, ge=1),
    class_name: str | None = Query(None, max_length=100),
    kind: KindWire | None = Query(None, description="small：小怪；boss：大怪。按记录时在哪：在洞里的算小怪，在大怪位置上的算大怪（龙头也算），和统计一样"),
    outcome: ResultFilter | None = Query(None, description="killed：打掉（自己）；stolen：被抢；escaped：超时；uncertain：不确定"),
    before_id: int | None = Query(None, ge=1, description="翻页：只要 id 小于它的"),
    limit: int = Query(100, ge=1, le=500),
    from_s: float | None = Query(None, ge=0, le=10_000_000,
                                 description="只要这一次开始后这么多秒及以后才出现的（要同时给 session_id）"),
    to_s: float | None = Query(None, gt=0, le=10_000_000,
                               description="只要这一次开始后这么多秒以前出现的（要同时给 session_id）"),
    keyframes: bool = Query(False, description="只要存了关键帧的（自动截图）"),
) -> WhackEventsResponse:
    if (from_s is not None or to_s is not None) and session_id is None:
        raise errors.validation_error("按时段筛选要同时给 session_id")
    events = state.whack.store.events(session_id=session_id, class_name=class_name, kind=kind, result=outcome,
                                      before_id=before_id, limit=limit, from_s=from_s, to_s=to_s,
                                      with_keyframes=keyframes)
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
            description="thumb=true 时给缩略图：长边 320 像素，现做（不存盘，浏览器缓存一天）。",
            responses=error_statuses(404))
def get_keyframe(state: StateDep, session_id: int, name: str,
                 thumb: bool = Query(False, description="要缩略图")) -> Response:
    path = state.whack.store.keyframe(session_id, name)
    if not thumb:
        return FileResponse(path, media_type="image/jpeg")
    try:
        jpeg = path.read_bytes()
    except FileNotFoundError as exc:  # 中途被移到了回收站
        raise errors.keyframe_not_found("没有这张关键帧（可能已被删除）") from exc
    return Response(make_thumbnail(jpeg, THUMB_LONG_SIDE, THUMB_JPEG_QUALITY), media_type="image/jpeg",
                    headers=_KEYFRAME_THUMB_CACHE)


# -- 数据管理 --------------------------------------------------------------------------------------


def _selection(body: WhackDataSelection) -> Selection:
    return selection(body.scope, session_ids=body.session_ids, start=body.start, end=body.end)


def _data_changed(state: ApplicationState, *, entry: dict | None = None, discarded: int = 0) -> WhackDataChangeResponse:
    return WhackDataChangeResponse.model_validate(
        {**state.whack.records_overview(), "entry": entry, "discarded": discarded})


@router.get("/api/whack/data", response_model=WhackDataResponse, summary="The records and the trash",
            description="「数据管理」页用：每一次的记录数和占的空间（新的在前）、合计、回收站里的每一条，"
                        "以及现在能不能改（busy）。")
def get_data(state: StateDep) -> WhackDataResponse:
    return WhackDataResponse.model_validate(state.whack.records_overview())


@router.post("/api/whack/data/preview", response_model=WhackDataPreviewResponse,
             summary="What a selection would take out",
             description="只算不动：按场次（整场）、按时间段（这段时间里第一次看到的动物和点在它们上的每一下）或全部，"
                         "会涉及哪几次、多少只、多少下、多少张关键帧。时间段把某一次的记录取完时，那一次整场移走。",
             responses=error_statuses(422))
def post_data_preview(state: StateDep, body: WhackDataSelection) -> WhackDataPreviewResponse:
    return WhackDataPreviewResponse.model_validate(state.whack.cleanup.preview(_selection(body)))


@router.post("/api/whack/data/purge", response_model=WhackDataChangeResponse,
             summary="Take records out, into the trash",
             description="把选中的记录连同关键帧移进回收站（数据目录的 trash/ 下，一次一条），之后可以恢复或彻底删除；"
                         "磁盘空间要彻底删除后才腾出来。按时间段清理而那一次还留着时，被清理的那段时间不再计入点击时长，"
                         "每分钟多少照样算得对。点击进行中返回 WHACK_BUSY；范围里没有记录返回 VALIDATION_ERROR。",
             responses=error_statuses(409, 422, 500))
def post_data_purge(state: StateDep, body: WhackDataSelection) -> WhackDataChangeResponse:
    return _data_changed(state, entry=state.whack.purge_records(_selection(body)))


@router.post("/api/whack/data/trash/{name}/restore", response_model=WhackDataChangeResponse,
             summary="Bring a trash entry back",
             description="把回收站里的一条放回记录里（编号不变，关键帧移回原处），这一条从回收站消失。"
                         "点击进行中返回 WHACK_BUSY；和现在的记录对不上（所属的那一次已不在等）返回 "
                         "WHACK_DATA_CONFLICT，什么也不改。",
             responses=error_statuses(404, 409, 500))
def post_data_restore(state: StateDep, name: str) -> WhackDataChangeResponse:
    return _data_changed(state, entry=state.whack.restore_records(name))


@router.delete("/api/whack/data/trash/{name}", response_model=WhackDataChangeResponse,
               summary="Throw a trash entry away for good",
               description="彻底删除回收站里的一条：不能再恢复，磁盘空间腾出来。点击进行中也可以。",
               responses=error_statuses(404, 409, 500))
def delete_data_trash_entry(state: StateDep, name: str) -> WhackDataChangeResponse:
    return _data_changed(state, discarded=state.whack.discard_records(name))


@router.post("/api/whack/data/keyframes/delete", response_model=WhackKeyframesDeleteResponse,
             summary="Delete the keyframes of some sessions, keeping their records",
             description="彻底删除这几次的关键帧（数据目录 keyframes/ 下的图片），不进回收站、不能恢复，磁盘空间马上腾出来。"
                         "记录本身不动：每一只的类型、结果、每一下点击、倍数和余额曲线都还在，统计照常，只是看它们时"
                         "没有画面了，也不能再从记录里把它们放进保存位置。回收站里的关键帧不动。点击进行中也可以，"
                         "正在进行的那一次除外（WHACK_BUSY）；这几次都没有关键帧时返回 VALIDATION_ERROR。",
             responses=error_statuses(409, 422, 500))
def post_data_keyframes_delete(state: StateDep, body: WhackKeyframesDeleteRequest) -> WhackKeyframesDeleteResponse:
    deleted = state.whack.drop_keyframes(body.session_ids)
    return WhackKeyframesDeleteResponse.model_validate({**state.whack.records_overview(), "deleted": deleted})


@router.post("/api/whack/data/uncertain-frames", response_model=WhackUncertainFramesResponse,
             summary="Put the pictures of the uncertain moles into the save directory",
             description="把记录里每只记成不确定的动物「确认出现时」的关键帧（这一张没有画框）放进当前保存位置，"
                         "每次点击一个视频（「来财不确定 第N次 …」），帧号是开始点击后的第几个 0.1 秒，不带标注。"
                         "只放记成不确定的原因在设置的 uncertain_reasons 里的；不看 uncertain_frames 开没开，"
                         "也不算进 uncertain_max_frames。"
                         "另外两张关键帧画着框和点击位置，不放。可以重复做：已经有的、在页面上删掉了的、同一个 0.1 秒里"
                         "已经有一张的都不再放；开始点击之前的画面不放。点击进行中也可以。",
             responses=error_statuses(500, 503, 507))
def post_data_uncertain_frames(state: StateDep, workspace: WorkspaceDep) -> WhackUncertainFramesResponse:
    result = state.keep_uncertain_frames.import_records(
        workspace, state.whack.store.uncertain_keyframes(), reasons=state.whack.config.uncertain_reasons)
    return WhackUncertainFramesResponse.model_validate(result.to_json())


@router.delete("/api/whack/data/trash", response_model=WhackDataChangeResponse, summary="Empty the trash",
               description="彻底删除回收站里的每一条。", responses=error_statuses(409, 500))
def delete_data_trash(state: StateDep) -> WhackDataChangeResponse:
    return _data_changed(state, discarded=state.whack.discard_records())


# -- 预览 --------------------------------------------------------------------------------------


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
    """以 JSON 给出状态（与 GET /api/whack/status 相同），连接时以及每次状态变化时推送。"""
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
            # 等待客户端而不是睡眠：页面关闭时这里立刻结束
            try:
                message = await asyncio.wait_for(websocket.receive(), _STATUS_PUSH_S)
            except asyncio.TimeoutError:
                continue
            if message["type"] == "websocket.disconnect":
                return
    except (WebSocketDisconnect, RuntimeError):
        return
