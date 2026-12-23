"""/api/whack 的通信结构（Android 设备上的打地鼠）。"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.videos import VideoItem
from app.services.whack.config import (
    LIMITS,
    MAX_BOSS_WAIT_MS,
    MAX_LIFETIME_MS,
    MAX_LOWCONF_SKIP,
    MAX_SKIP_NAME,
    UNCERTAIN_REASONS,
)
from app.services.whack.notify import MAX_BOSS_NET_THRESHOLD, MAX_SECRET, MAX_WEBHOOK, Kind
from app.services.whack.remote import MAX_APP, MAX_USER_ID, MAX_USER_NAME, MAX_USERS
from app.services.whack.flows import (
    FLOW_LIMITS,
    ID_PATTERN,
    MAX_BALANCE,
    MAX_CLASS_NAME,
    MAX_CLASSES,
    MAX_CONDITIONS,
    MAX_FLOWS,
    MAX_NAME,
    MAX_NOTE,
    MAX_STEP_MS,
    MAX_STEPS,
    MAX_TRIGGERS,
)

ClassRoleWire = Literal["mole", "boss", "skip", "kill_self", "kill_other", "boss_hit", "boss_reward", "boss_stolen",
                        "bonus", "ignore"]
OutcomeWire = Literal["killed", "escaped", "uncertain"]
EffectRoleWire = Literal["kill_self", "kill_other"]
ResultFilter = Literal["killed", "stolen", "escaped", "uncertain"]
HoleStateWire = Literal["empty", "confirmed", "hitting", "beaten", "ended", "cooldown"]
KeyframeModeWire = Literal["all", "uncertain", "none"]
StakeWire = Literal[100, 1000, 10000, 50000, 100000, 200000]  # 游戏拥有的倍率档位
StakeMethodWire = Literal["arrows", "panel"]
# 「不确定的画面」可以选的原因：config.UNCERTAIN_REASONS（tests.test_whack_uncertain_frames 核对两边一样）
UncertainReasonWire = Literal[
    "vanished_early", "type_unclear", "stood_up", "boss_unresolved", "contested_effect", "no_clicks", "hidden",
    "scene_change", "frame_gap", "max_clicks", "tap_failed", "tap_blocked", "started_midway", "stopped", "left",
]
StakeWhyWire = Literal["off", "misfit", "idle", "others", "unsure", "quiet", "boss", "poor", "dragon", "back"]
EffectFilter = Literal["all", "kill_self", "kill_other"]
KindWire = Literal["small", "boss"]
TrendAxis = Literal["timeline", "hour"]
DataScope = Literal["sessions", "range", "all"]
DataBusy = Literal["tapping", "tidying"]


def _limited(name: str, kind: type) -> Any:
    low, high = LIMITS[name]
    return Annotated[kind | None, Field(ge=low, le=high)]


# -- 配置 ---------------------------------------------------------------------------------------


class WhackConfigItem(BaseModel):
    confidence: float
    effect_confidence: float
    tap_interval_ms: int
    hole_interval_ms: int
    press_ms: int
    max_clicks_per_mole: int = Field(description="每只小怪最多点几下")
    max_clicks_per_boss: int = Field(description="每只大怪最多点几下")
    max_clicks_per_dragon: int = Field(description="每只龙头（横幅之后进场的龙）最多点几下")
    stop_profit: int = Field(description="本次点击里，我们打掉的大怪的倍数之和减去点在大怪上实际扣了钱的下数（龙头不算），"
                                         "达到这个数就自动停止点击（和按「停止」一样）；0：不自动停")
    stop_minutes: int = Field(description="点击满多少分钟就自动停止；0：不按时间停")
    stop_gain_wan: int = Field(description="余额比本金（开始点击后第一次读到的余额）多出多少万就自动停止；0：不用这一条")
    stop_gain_pct: int = Field(description="余额比本金多出本金的百分之多少就自动停止；0：不用这一条")
    stop_loss_wan: int = Field(description="余额比本金少了多少万就自动停止；0：不用这一条")
    stop_loss_pct: int = Field(description="余额比本金少了本金的百分之多少就自动停止；0：不用这一条")
    day_gain_wan: int = Field(description="余额比这个号今天的起点（北京时间零点起第一次读到的余额，按余额接上今天更早的"
                                          "场次）多出多少万就自动停止；0：不用这一条")
    day_loss_wan: int = Field(description="这个号今天的净亏再点一下就到多少万时自动停止，会让净亏到它的点击不发；设了它、"
                                          "又读不了余额时不让开始点击；0：不用这一条。游戏的规矩是一个号一天净亏到 2 亿"
                                          "分数就用不了了，填得比它小一点")
    appear_frames: int
    appear_ms: int
    vanish_frames: int
    vanish_ms: int
    switch_frames: int
    switch_ms: int
    cooldown_ms: int
    effect_wait_ms: int
    effect_lead_ms: int
    effect_margin: float
    reward_wait_ms: int
    plain_payout: float = Field(description="白熊、龙龟的奖励后面没有结算页，赢了多少写在头像旁的「白熊龙龟结算」上；模型不认识这一类时读不到，我们打掉的这两种按多少倍记；0：不记")
    life_tolerance_ms: int = Field(description="出场时长的容差：比出场时长早不到这么多就不见了算超时")
    dragon_stay_ms: int = Field(description="「龙」（强敌来袭）出现后，场上的动物最多再停留多久；本来剩得更少的照旧")
    min_vote_share: float
    max_frame_gap_ms: int
    stale_frame_ms: int
    scene_change_holes: int
    scene_change_ms: int
    keyframes: KeyframeModeWire
    preview_fps: int
    clip_seconds: int = Field(description="保留数据：内存里留最近多少秒的画面")
    clip_fps: int = Field(description="保留数据：每秒留几帧")
    lowconf: bool = Field(description="低置信度截图：点击时，有检测框的置信度在 lowconf_min 到 lowconf_max（不含）之间的画面"
                                      "自动存进保存位置，每次点击一个视频，模型找到的框是待确认的标注")
    lowconf_min: float = Field(description="低置信度截图：置信度不低于这个")
    lowconf_max: float = Field(description="低置信度截图：并且低于这个；要大于 lowconf_min")
    lowconf_gap_s: int = Field(description="低置信度截图：两张之间至少隔几秒")
    lowconf_max_frames: int = Field(description="低置信度截图：每次点击最多存几张")
    lowconf_skip_classes: list[str] = Field(
        description="低置信度截图不看这些类型（类别名）：它们的框落在区间里不算拿不准，只有它们拿不准的画面不存，"
                    "也不占 lowconf_gap_s 和 lowconf_max_frames 的名额；因为别的类型存下的画面里，它们的框照样是待确认的标注")
    uncertain_frames: bool = Field(description="不确定的画面：点击时，记成不确定、原因在 uncertain_reasons 里的动物，它的原始画面"
                                               "（不带框：第一帧没看到它的那一张、确认出现时的那一张，带特效的再加特效那一张）"
                                               "自动放进保存位置，每次点击一个视频，不带标注；和 keyframes 各管各的")
    uncertain_max_frames: int = Field(description="不确定的画面：每次点击最多放几张（点击时放的；「把记录里的放进来」不算在内）")
    uncertain_reasons: list[UncertainReasonWire] = Field(
        description="不确定的画面：只放这些原因的（mole_events.reason）；点击时和「把记录里的放进来」都按它。"
                    f"可以选的：{'、'.join(UNCERTAIN_REASONS)}")
    stake_auto: bool = Field(description="自动倍率：点击时自己调游戏里的倍率。桌上只有自己、又有大怪可打时用 stake_boss"
                                         "（只点大怪），其余时候用 stake_low；读不出倍率时不点；停止点击后调回 stake_low。"
                                         "关着时只管龙头：龙头在场时调到 stake_dragon，走了调回它出来之前游戏里的倍率")
    stake_low: StakeWire = Field(description="自动倍率：平时的倍率，也是桌上有别的玩家时的倍率")
    stake_boss: StakeWire = Field(description="自动倍率：独自打大怪时的倍率；不能低于 stake_low")
    stake_dragon: StakeWire = Field(description="龙头在场时的倍率，不看桌上有没有别人，自动倍率关着时也用它（龙头走了调回"
                                                "它出来之前游戏里的倍率）；比平时的倍率高时同样要余额够 stake_bankroll 倍。"
                                                "游戏里的倍率比它高时先不点龙头，调下来再点")
    stake_bankroll: int = Field(description="自动倍率：余额至少是倍率的多少倍才用这一档；不够就用低一档，直到 stake_low")
    stake_chase: int = Field(description="追分：离最近的一条「赚了就停」（stop_gain_wan、stop_gain_pct、day_gain_wan）还差的"
                                         "金币够得上「倍率 × 这个数」的最高一档，就是独自打大怪时的倍率（不低于 stake_boss，"
                                         "照样要余额够、不过当日亏损线）；0：不用，一直是 stake_boss")
    stake_method: StakeMethodWire = Field(description="自动倍率怎么切换：arrows 点倍率两边的箭头，一次一档；"
                                                      "panel 点倍率打开面板直接选，不成再用箭头")
    class_roles: dict[str, ClassRoleWire]
    class_life_ms: dict[str, int] = Field(description="每类的出场时长（毫秒，按类别名）：没被打掉时从出现到不见的时间；0 不知道")
    class_wait_ms: dict[str, int] = Field(description="每类大怪从第一次被看到起等多少毫秒才点它（按类别名）；0 一出来就点")


class WhackConfigPatch(BaseModel):
    """只包含要改动的内容；给出 class_roles、class_life_ms 和 class_wait_ms 时，它们会替换整张映射（它们
    没有列出的类别得到默认的作用、存活时长和等待时间；除此之外未列出的都是存活时长未知、不用等的地鼠）。
    uncertain_reasons、lowconf_skip_classes 也整张替换。"""

    model_config = ConfigDict(extra="forbid")

    confidence: _limited("confidence", float) = None
    effect_confidence: _limited("effect_confidence", float) = None
    tap_interval_ms: _limited("tap_interval_ms", int) = None
    hole_interval_ms: _limited("hole_interval_ms", int) = None
    press_ms: _limited("press_ms", int) = None
    max_clicks_per_mole: _limited("max_clicks_per_mole", int) = None
    max_clicks_per_boss: _limited("max_clicks_per_boss", int) = None
    max_clicks_per_dragon: _limited("max_clicks_per_dragon", int) = None
    stop_profit: _limited("stop_profit", int) = None
    stop_minutes: _limited("stop_minutes", int) = None
    stop_gain_wan: _limited("stop_gain_wan", int) = None
    stop_gain_pct: _limited("stop_gain_pct", int) = None
    stop_loss_wan: _limited("stop_loss_wan", int) = None
    stop_loss_pct: _limited("stop_loss_pct", int) = None
    day_gain_wan: _limited("day_gain_wan", int) = None
    day_loss_wan: _limited("day_loss_wan", int) = None
    appear_frames: _limited("appear_frames", int) = None
    appear_ms: _limited("appear_ms", int) = None
    vanish_frames: _limited("vanish_frames", int) = None
    vanish_ms: _limited("vanish_ms", int) = None
    switch_frames: _limited("switch_frames", int) = None
    switch_ms: _limited("switch_ms", int) = None
    cooldown_ms: _limited("cooldown_ms", int) = None
    effect_wait_ms: _limited("effect_wait_ms", int) = None
    effect_lead_ms: _limited("effect_lead_ms", int) = None
    effect_margin: _limited("effect_margin", float) = None
    reward_wait_ms: _limited("reward_wait_ms", int) = None
    plain_payout: _limited("plain_payout", float) = None
    life_tolerance_ms: _limited("life_tolerance_ms", int) = None
    dragon_stay_ms: _limited("dragon_stay_ms", int) = None
    min_vote_share: _limited("min_vote_share", float) = None
    max_frame_gap_ms: _limited("max_frame_gap_ms", int) = None
    stale_frame_ms: _limited("stale_frame_ms", int) = None
    scene_change_holes: _limited("scene_change_holes", int) = None
    scene_change_ms: _limited("scene_change_ms", int) = None
    keyframes: KeyframeModeWire | None = None
    preview_fps: _limited("preview_fps", int) = None
    clip_seconds: _limited("clip_seconds", int) = None
    clip_fps: _limited("clip_fps", int) = None
    lowconf: bool | None = None
    lowconf_min: _limited("lowconf_min", float) = None
    lowconf_max: _limited("lowconf_max", float) = None
    lowconf_gap_s: _limited("lowconf_gap_s", int) = None
    lowconf_max_frames: _limited("lowconf_max_frames", int) = None
    lowconf_skip_classes: Annotated[list[Annotated[str, Field(min_length=1, max_length=MAX_SKIP_NAME)]],
                                    Field(max_length=MAX_LOWCONF_SKIP)] | None = None
    uncertain_frames: bool | None = None
    uncertain_max_frames: _limited("uncertain_max_frames", int) = None
    uncertain_reasons: list[UncertainReasonWire] | None = None
    stake_auto: bool | None = None
    stake_low: StakeWire | None = None
    stake_boss: StakeWire | None = None
    stake_dragon: StakeWire | None = None
    stake_bankroll: _limited("stake_bankroll", int) = None
    stake_chase: _limited("stake_chase", int) = None
    stake_method: StakeMethodWire | None = None
    class_roles: dict[Annotated[str, Field(min_length=1, max_length=100)], ClassRoleWire] | None = None
    class_life_ms: dict[Annotated[str, Field(min_length=1, max_length=100)],
                        Annotated[int, Field(ge=0, le=MAX_LIFETIME_MS)]] | None = None
    class_wait_ms: dict[Annotated[str, Field(min_length=1, max_length=100)],
                        Annotated[int, Field(ge=0, le=MAX_BOSS_WAIT_MS)]] | None = None


class WhackClassItem(BaseModel):
    id: int
    name: str
    role: ClassRoleWire
    life_ms: int = Field(description="出场时长（毫秒）；0 不知道")


class WhackConfigResponse(BaseModel):
    ok: bool = True
    config: WhackConfigItem
    defaults: WhackConfigItem
    limits: dict[str, tuple[float, float]]
    classes: list[WhackClassItem]  # 模型的类别，以及每个类别的作用


# -- 通知 --------------------------------------------------------------------------------------


class WhackNotifyItem(BaseModel):
    feishu_webhook: str = Field(description="飞书群自定义机器人的 Webhook 地址；空的：不发")
    feishu_secret: str = Field(description="机器人的安全设置开了「签名校验」时的密钥；没开就空着")
    on_stop: bool = Field(description="自动停止点击时发一条")
    on_error: bool = Field(description="点击中出错、设备断开时发一条")
    boss_net_threshold: int = Field(description="本次大怪盈亏每多赚或多亏这么多就提醒一次，0 关闭")


class WhackNotifyPatch(BaseModel):
    """只包含要改动的内容。地址给空的就是不发。"""

    model_config = ConfigDict(extra="forbid")

    feishu_webhook: Annotated[str, Field(max_length=MAX_WEBHOOK)] | None = None
    feishu_secret: Annotated[str, Field(max_length=MAX_SECRET)] | None = None
    on_stop: bool | None = None
    on_error: bool | None = None
    boss_net_threshold: Annotated[int, Field(strict=True, ge=0, le=MAX_BOSS_NET_THRESHOLD)] | None = None


class WhackNotifyTestRequest(BaseModel):
    """发一条测试消息用的地址和密钥；不给的用存着的。"""

    model_config = ConfigDict(extra="forbid")

    feishu_webhook: Annotated[str, Field(max_length=MAX_WEBHOOK)] | None = None
    feishu_secret: Annotated[str, Field(max_length=MAX_SECRET)] | None = None


class WhackNotifySentItem(BaseModel):
    at: str = Field(description="发的时刻（本地时间）")
    kind: Kind = Field(description="boss_net：大怪盈亏提醒；stop：自动停止；error：点击中出错；test：测试消息")
    ok: bool
    error: str | None = Field(None, description="没发出去的原因")


class WhackNotifyResponse(BaseModel):
    ok: bool = True
    notify: WhackNotifyItem
    last: WhackNotifySentItem | None = Field(None, description="后端启动以来最近一次发送的结果；还没发过为 null")


# -- 遥控 --------------------------------------------------------------------------------------


class WhackRemoteUser(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, Field(min_length=1, max_length=MAX_USER_ID)] = Field(
        description="飞书给的 open_id（这个人在这个应用下的 ID）")
    name: Annotated[str, Field(max_length=MAX_USER_NAME)] = Field(
        "", description="当时问到的名字，只是给人看的；应用没有「获取用户基本信息」的权限时是空的")


class WhackRemoteItem(BaseModel):
    enabled: bool = Field(description="开着：后端连着飞书收指令")
    app_id: str = Field(description="飞书应用的 App ID（cli_ 开头）")
    app_secret: str = Field(description="飞书应用的 App Secret")
    users: list[WhackRemoteUser] = Field(description="允许发指令的人；别人发来的一概不做")


class WhackRemotePatch(BaseModel):
    """只包含要改动的内容。users 整个替换。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    app_id: Annotated[str, Field(max_length=MAX_APP)] | None = None
    app_secret: Annotated[str, Field(max_length=MAX_APP)] | None = None
    users: Annotated[list[WhackRemoteUser], Field(max_length=MAX_USERS)] | None = None


class WhackRemoteLink(BaseModel):
    state: Literal["off", "connecting", "connected", "failed"] = Field(
        description="和飞书的连接：off 没开；connecting 正在连（断了也会自己重连）；connected 连着；failed 没连上")
    error: str | None = Field(None, description="没连上的原因")
    since: str = Field(description="从什么时候起是这样（本地时间）")


class WhackRemotePending(BaseModel):
    id: str
    name: str
    at: str = Field(description="他最近一次发消息的时刻（本地时间）")


class WhackRemoteHeard(BaseModel):
    at: str = Field(description="收到的时刻（本地时间）")
    name: str = Field(description="谁发的")
    text: str = Field(description="原话（太长的只留开头）")
    reply: str = Field(description="回的话的第一行")


class WhackRemoteUnsent(BaseModel):
    at: str = Field(description="那句话是什么时候回的（本地时间）")
    error: str = Field(description="没回出去的原因")


class WhackRemoteCommand(BaseModel):
    group: str = Field(description="归在哪一类：查看、点击、设备、动作、倍率")
    usage: str = Field(description="怎么写（一个例子）")
    what: str = Field(description="做什么")


class WhackRemoteResponse(BaseModel):
    ok: bool = True
    remote: WhackRemoteItem
    link: WhackRemoteLink
    pending: WhackRemotePending | None = Field(
        None, description="名单外的人里最近给机器人发过消息的一个：页面上可以把他加进 users；没有为 null")
    recent: list[WhackRemoteHeard] = Field(description="后端启动以来最近的指令，最新的在前，最多 20 条")
    unsent: WhackRemoteUnsent | None = Field(
        None, description="最近一句回话没发出去时是它（指令照做了，只是飞书里看不到回答）；之后回成了一句就又是 null")
    commands: list[WhackRemoteCommand] = Field(description="能发哪些指令，按类排好了：页面上的指令表照它画")


class WhackRemoteTryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(max_length=200)] = Field(description="要试的那句话")


class WhackRemoteTryResponse(BaseModel):
    ok: bool = True
    understood: bool = Field(description="认不认得这一句")
    meaning: str = Field(description="会做什么；不认得时是哪里不对")


# -- 洞 ----------------------------------------------------------------------------------------


class HolePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class WhackHolesItem(BaseModel):
    """每个洞里的地鼠站立的位置（其框的底部中央），以帧的比例表示。"""

    model_config = ConfigDict(extra="forbid")

    frame_width: int = Field(ge=16, le=20000, description="标定时的画面宽（像素）")
    frame_height: int = Field(ge=16, le=20000)
    radius: float = Field(gt=0, le=0.5, description="洞的半径，以画面高度为单位")
    points: list[HolePoint] = Field(min_length=1, max_length=50, description="洞号即下标，从 0 起")
    boss_regions: list[list[int]] | None = Field(
        None, description="大怪能站的位置，每个列出它占的洞号（从 0 起）；共享洞的位置不会同时有两只大怪。"
                          "保存时省略：洞数不变就沿用原来的，否则 10 个洞用默认的 1·4·5 / 2·5·6 / 3·6·7，别的洞数没有")


class FrameSize(BaseModel):
    width: int
    height: int


# -- 动作和触发条件（接口里动作叫 flow）----------------------------------------------------------

FlowConditionKindWire = Literal["seen", "absent", "players", "alone", "player_stake", "stake", "balance"]
FlowComparisonWire = Literal["gte", "lte", "eq", "ne"]
FlowStepKindWire = Literal["tap", "swipe", "back", "wait", "wait_for"]
FlowClassName = Annotated[str, Field(min_length=1, max_length=MAX_CLASS_NAME)]
_Fraction = Annotated[float, Field(ge=0, le=1)]


class WhackFlowConditionItem(BaseModel):
    """触发条件里的一个条件；某一种用不到的字段保持默认值。"""

    model_config = ConfigDict(extra="forbid")

    kind: FlowConditionKindWire = Field(
        description="seen：看到 classes 之一；absent：classes 都看不到（没列类别：看不到任何动物）；players：桌上有别的"
                    "玩家；alone：桌上只有自己；player_stake：有别的玩家的倍率和 value 相比满足 op；stake：自己的倍率"
                    "和 value 相比满足 op；balance：自己的余额和 value 相比满足 op。后五种读的是游戏自己的控件，控件"
                    "被奖励挡住的时候看不出来，那时既不算满足也不算中断")
    classes: list[FlowClassName] = Field(default_factory=list, max_length=MAX_CLASSES, description="seen、absent：类别名")
    confidence: float = Field(0.5, ge=FLOW_LIMITS["confidence"][0], le=FLOW_LIMITS["confidence"][1],
                              description="seen、absent：置信度下限；低于检测用的下限（两个置信度参数里小的那个）不起作用")
    op: FlowComparisonWire = Field("gte", description="player_stake、stake、balance：gte 至少、lte 至多、eq 等于、ne 不等于")
    value: int = Field(0, ge=0, le=MAX_BALANCE,
                       description="player_stake、stake：倍率，要是游戏里有的一档；balance：金币")


class WhackFlowTriggerItem(BaseModel):
    """什么时候自动执行一个动作。只在点击进行中起作用。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ID_PATTERN, description="页面生成，触发条件之间不能重复")
    flow_id: str = Field(pattern=ID_PATTERN, description="条件满足时执行的动作")
    enabled: bool = Field(True, description="关掉后它不再启动动作；动作仍可以手动执行")
    conditions: list[WhackFlowConditionItem] = Field(min_length=1, max_length=MAX_CONDITIONS,
                                                     description="要全部满足")
    hold_ms: int = Field(500, ge=FLOW_LIMITS["hold_ms"][0], le=FLOW_LIMITS["hold_ms"][1],
                         description="条件要持续多久（中间偶尔漏一两帧不算断）")
    cooldown_ms: int = Field(10000, ge=FLOW_LIMITS["cooldown_ms"][0], le=FLOW_LIMITS["cooldown_ms"][1],
                             description="它的动作执行完（不论成败，手动执行的也算）后这么久内，它不再启动这个动作")
    once: bool = Field(False, description="条件一直满足时只执行一次：动作做完一次后，要等条件不满足并持续 hold_ms，"
                                          "之后再满足才会再执行；false：冷却一过、条件还满足就再执行")


class WhackFlowButtonItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: _Fraction = Field(description="快捷按钮的中心，画面宽的比例")
    y: _Fraction = Field(description="画面高的比例")


class WhackFlowStepItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: FlowStepKindWire = Field(description="tap 点击、swipe 滑动、back 返回键、wait 等待、wait_for 等类别出现或消失")
    x: _Fraction = Field(0.5, description="tap、swipe：位置（滑动的起点），画面宽的比例")
    y: _Fraction = Field(0.5, description="画面高的比例")
    x2: _Fraction = Field(0.5, description="swipe：终点")
    y2: _Fraction = 0.5
    ms: int | None = Field(None, ge=0, le=MAX_STEP_MS,
                           description="tap：按住多久（0：用参数 press_ms）；swipe：滑多久（50–10000）；wait：等多久；"
                                       "wait_for：最多等多久（100 起）。省略：tap 0、swipe 300、wait 1000、wait_for 5000")
    classes: list[FlowClassName] = Field(default_factory=list, max_length=MAX_CLASSES, description="wait_for：等哪些类别")
    gone: bool = Field(False, description="wait_for：等它们都消失；否则等其中一个出现")
    on_timeout: Literal["next", "stop"] = Field("next", description="wait_for 等满了：next 接着做下一步，stop 动作失败")
    note: str = Field("", max_length=MAX_NOTE, description="备注，比如「点退出」")


class WhackFlowItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ID_PATTERN, description="页面生成，动作之间不能重复")
    name: str = Field(min_length=1, max_length=MAX_NAME)
    steps: list[WhackFlowStepItem] = Field(min_length=1, max_length=MAX_STEPS)
    leaves_board: bool = Field(True, description="页面上的「重新计数」：动作会换到另一个棋盘（比如换房间），开始时场上的"
                                                 "动物按「离开了」结算，执行期间不跟踪；回来后从头计数，已经在场的记为中途"
                                                 "加入。false：接着计数，只当作画面被挡住一会儿（点倍率的箭头这类）")
    frame_width: int | None = Field(None, ge=FLOW_LIMITS["frame"][0], le=FLOW_LIMITS["frame"][1],
                                    description="选点时的画面尺寸；比例不同的画面上不执行。省略：不检查")
    frame_height: int | None = Field(None, ge=FLOW_LIMITS["frame"][0], le=FLOW_LIMITS["frame"][1])
    button: WhackFlowButtonItem | None = Field(
        None, description="页面的实时画面上，这个动作的快捷按钮放在哪里（点一下就执行）；省略或 null：不放")


class WhackFlowsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flows: list[WhackFlowItem] = Field(max_length=MAX_FLOWS, description="动作")
    triggers: list[WhackFlowTriggerItem] = Field(
        max_length=MAX_TRIGGERS, description="触发条件，各绑定 flows 里的一个动作；按顺序：同时到期时先执行前面的")


class WhackFlowsResponse(BaseModel):
    ok: bool = True
    flows: list[WhackFlowItem]
    triggers: list[WhackFlowTriggerItem]


class WhackOperateRequest(BaseModel):
    """现在手动对设备执行的一次操作（在页面上录制动作）。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["tap", "swipe", "back"]
    x: _Fraction = 0.5
    y: _Fraction = 0.5
    x2: _Fraction = 0.5
    y2: _Fraction = 0.5
    ms: int | None = Field(None, ge=0, le=MAX_STEP_MS, description="tap：按住多久（0：用参数 press_ms）；swipe：滑多久")


class WhackStakeRequest(BaseModel):
    """现在手动设置游戏的倍率。"""

    model_config = ConfigDict(extra="forbid")

    stake: StakeWire = Field(description="要调到的倍率")
    method: StakeMethodWire | None = Field(None, description="怎么切换；省略：用参数 stake_method")


class WhackHolesResponse(BaseModel):
    ok: bool = True
    holes: WhackHolesItem
    is_default: bool
    frame: FrameSize | None  # 当前帧，连接期间
    matches_frame: bool | None


class WhackCalibrateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seconds: float = Field(20.0, ge=5, le=120, description="收集多少秒的地鼠位置")


# -- 连接与状态 ------------------------------------------------------------------------


class WhackConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    serial: str | None = Field(None, max_length=200, pattern=r"^[\w.:\-]+$", description="adb 序列号；只连了一台时可省略")
    model_path: str | None = Field(None, max_length=500, description="ONNX 模型；省略时用默认模型")


class WhackDeviceEntry(BaseModel):
    serial: str
    state: str
    transport: Literal["usb", "tcp"]
    model: str | None
    product: str | None


class ScrcpyServerItem(BaseModel):
    version: str
    source: str


class WhackDevicesResponse(BaseModel):
    ok: bool = True
    adb: bool
    adb_error: str | None
    devices: list[WhackDeviceEntry]
    connected_serial: str | None
    scrcpy_server: ScrcpyServerItem | None
    scrcpy_error: str | None


class WhackDeviceInfo(BaseModel):
    model_config = ConfigDict(extra="allow")

    serial: str | None = None
    name: str | None = None
    label: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    frames: int | None = None
    decode_errors: int | None = None
    server_version: str | None = None
    server_source: str | None = None


class WhackModelInfo(BaseModel):
    name: str
    device: str
    classes: int


class WhackLoopInfo(BaseModel):
    fps: float
    detect_ms: float
    frame_age_ms: float
    frames: int
    taps: int
    tap_errors: int
    pending: int
    orphan_effects: int


class WhackSessionItem(BaseModel):
    id: int
    started_at: str
    ended_at: str | None
    elapsed_s: float
    taps: int
    killed: int = Field(description="打掉（自己）")
    stolen: int = Field(description="被抢")
    escaped: int = Field(description="超时")
    uncertain: int
    boss_taps: int = Field(0, description="击打数：点在大怪上实际扣了钱的下数（扣的钱 ÷ 倍率，按余额对出来；"
                                          "对不出来的、刚点出去还在等余额的按扣了钱算）。只算大怪，龙头、小怪不算")
    boss_sent: int = Field(0, description="点在大怪上发出去的下数；减去 boss_taps 是没扣钱的")
    boss_unread: int = Field(0, description="boss_taps 里从余额上对不出来、按发出去算的下数（和小怪同一档点的、"
                                            "倍率不知道的、扣的钱被奖励盖住的）")
    boss_kills: int = Field(0, description="我们打掉的大怪（奖励是我们的，记成不确定的也算；龙头不算）")
    boss_paid: int = Field(0, description="其中读到了倍数的")
    boss_payout: float = Field(0.0, description="它们的倍数加起来；减去 boss_taps 就是大怪赚了多少个倍率")
    balance_start: int | None = Field(None, description="本金：开始点击后第一次读到的余额；还没读到时为 null")
    balance: int | None = Field(None, description="点击期间最近读到的余额（停止后是停止时的）；还没读到时为 null")
    day_start: int | None = Field(None, description="这个号今天的起点：北京时间零点起它第一次读到的余额。本金接得上今天"
                                                    "更早某一场结束时的余额，就沿着往回找；接不上就是本金；过了零点换成"
                                                    "那时的余额。还没读到余额时为 null")
    day_first: int | None = Field(None, description="day_start 是今天哪一场开头的余额；null：就是这一场的")
    day_midnight: bool = Field(False, description="day_start 是零点那一刻的余额（那一场零点前就开始了）")


class WhackSlotItem(BaseModel):
    slot: int = Field(description="洞号从 0 起；大怪位置 -2、-3 …（按 boss_regions 的顺序）；没有大怪位置时大怪都在 -1；"
                                  "龙头（模型认识这一类才有）是 -100")
    holes: list[int] = Field(description="洞：它自己；大怪位置：它占的洞；龙头：空")
    state: HoleStateWire
    class_name: str | None
    clicks: int
    confidence: float | None
    last_outcome: OutcomeWire | None
    last_effect_role: EffectRoleWire | None = Field(description="上一只是 killed 时：kill_self 打掉，kill_other 被抢")
    last_class_name: str | None
    last_clicks: int | None


class WhackRegionItem(BaseModel):
    slot: int
    holes: list[int]


class WhackLayoutItem(BaseModel):
    """洞（按洞编辑器中的样子）和大怪位置，用于绘制棋盘。"""

    points: list[HolePoint]
    regions: list[WhackRegionItem]


class WhackRecentItem(BaseModel):
    id: int | None
    session_id: int
    slot: int
    class_name: str | None
    outcome: OutcomeWire
    reason: str | None
    clicks: int
    effect_class: str | None
    effect_role: EffectRoleWire | None
    at: str
    reward: int | None = Field(None, description="我们打掉的大怪：牌子上读到的赢得的金币（结算页上的，白熊、龙龟头像旁的「白熊龙龟结算」）；还没读到或读不到时为 null")
    reward_stake: int | None = Field(None, description="打倒它时的倍率")
    payout: float | None = Field(None, description="倍数：reward ÷ reward_stake；白熊、龙龟的牌子读不到时（模型不认识「白熊龙龟结算」）按默认倍数；我们打掉的小怪是它固定的倍数")


class WhackBonusItem(BaseModel):
    """一次随机奖励（「钥匙奖励」）：钥匙飞过，接着是宝库开奖，最后是写着开出多少的「奖励结算」。"""

    id: int | None = Field(description="它的记录（bonus_events）；没能写进数据库时为 null")
    session_id: int
    class_name: str = Field(description="模型的类别名：钥匙奖励")
    at: str = Field(description="它被认出来的时刻（本地时间）")
    stake: int | None = Field(description="那时的倍率：最后一下点击的（钥匙是一下攻击带来的）；没读到时为 null")
    reward: int | None = Field(description="宝库开出的金币，结算牌子上读到的；还没读到或没读出来时为 null")
    payout: float | None = Field(description="倍数：reward ÷ stake；哪个不知道时为 null")


class WhackCalibrationItem(BaseModel):
    status: Literal["running", "computing", "done", "failed"]
    seconds: float
    elapsed_s: float
    frames: int
    samples: int
    holes: int | None
    error: str | None


class WhackClipItem(BaseModel):
    """保留数据：当前在内存中的帧。从连接开始一直保留；连接结束后仍在。"""

    frames: int = Field(description="内存里有几帧")
    seconds: float = Field(description="这些帧覆盖多少秒")
    bytes: int = Field(description="占多少内存（JPEG）")
    keep_seconds: int = Field(description="参数 clip_seconds：最多留最近多少秒")
    fps: int = Field(description="参数 clip_fps：每秒留几帧")


class WhackLowconfItem(BaseModel):
    """保留了任何低置信度截图的最近一个场次的低置信度截图（正在进行的那个，否则是它之前的那个）。"""

    session_id: int | None = Field(description="下面的数是第几次点击的；这次运行后端以来还没存过时为 null")
    saved: int = Field(description="存进保存位置的张数")
    full: bool = Field(description="存满了参数 lowconf_max_frames，这一次不再存")
    video_key: str | None = Field(description="存成的视频（这一次换过保存位置或画面尺寸时是最新的那个）")
    video_name: str | None
    dropped: int = Field(description="挑出来了却没存下的张数：硬盘太慢来不及写，或没有可用的保存位置")
    error: str | None = Field(description="最近一张没存成的原因；之后存成了一张就清掉")


class WhackFlowRunItem(BaseModel):
    """已下达或正在运行的动作。"""

    flow_id: str
    name: str
    trigger: Literal["auto", "manual"]
    trigger_id: str | None = Field(None, description="auto：启动它的触发条件")
    status: Literal["waiting", "running"] = Field(description="waiting：等正在进行的那次点击做完")
    leaves_board: bool
    step: int = Field(description="正在做第几步，从 0 起")
    steps: int
    step_kind: FlowStepKindWire
    step_note: str | None
    elapsed_s: float
    cancelling: bool = Field(description="已经要求停止，正在停下")


class WhackFlowLogItem(BaseModel):
    flow_id: str
    name: str
    trigger: Literal["auto", "manual"]
    trigger_id: str | None = Field(None, description="auto：启动它的触发条件")
    status: Literal["done", "cancelled", "failed"]
    error: str | None = Field(description="失败或取消的原因")
    started_at: str
    elapsed_s: float
    steps_done: int
    steps: int


class WhackTriggerStateItem(BaseModel):
    """一个触发条件现在的情况。"""

    id: str
    holds: bool | None = Field(description="最新一帧上它的条件满不满足（不看已持续多久，也不看启用没有）；null：看不出来"
                                           "（游戏的控件被挡住或读不了），或没有连接")
    rest_s: float = Field(description="冷却还剩几秒；0：不在冷却")
    spent: bool = Field(False, description="只执行一次的触发条件已经执行过，在等条件变化（不满足够久之后再满足）")


class WhackStakeChange(BaseModel):
    """已下达或正在进行的倍率更改。"""

    target: int
    origin: Literal["auto", "manual", "restore"] = Field(description="auto：自动倍率；manual：手动；restore：停止后调回低倍率")
    method: StakeMethodWire
    status: Literal["waiting", "running"] = Field(description="waiting：等正在进行的那次点击做完")
    taps: int = Field(description="已经点了几下控件")
    elapsed_s: float
    cancelling: bool


class WhackStakeLogItem(BaseModel):
    target: int
    origin: Literal["auto", "manual", "restore"]
    method: StakeMethodWire
    fell_back: bool = Field(description="面板没切成，改用了箭头")
    status: Literal["done", "cancelled", "failed"]
    error: str | None = Field(description="失败或取消的原因")
    started_at: str
    elapsed_s: float
    taps: int = Field(description="点了几下控件")
    before: int | None = Field(description="开始时读到的倍率")
    after: int | None = Field(description="做完后读到的倍率；没做完为 null")


class WhackStakeItem(BaseModel):
    """倍率：游戏自身控件显示的内容（连接期间从每一帧读取），以及 自动倍率
    据此得出的结果。"""

    ready: bool = Field(description="读数能用：数字模板加载了。false 时什么都读不了")
    auto: bool = Field(description="参数 stake_auto")
    stakes: list[int] = Field(description="游戏里有的倍率，从低到高")
    panel: bool = Field(description="控件布局里有倍率面板的位置：可以用面板切换")
    layout_width: int = Field(description="控件位置是在多大的画面上量的；比例不同的画面读不了")
    layout_height: int
    fits: bool | None = Field(description="现在的画面和控件布局对得上；没连接时为 null")
    current: int | None = Field(description="游戏里现在的倍率；读不出（或刚点过控件还没再读到）为 null")
    sure: bool = Field(description="current 现在可以作数：两秒内看到过，而且最新一帧没有显示别的倍率")
    seen: bool = Field(description="最新一帧读到了倍率：控件看得见、点得动")
    wanted: int | None = Field(description="自动倍率现在想用的倍率；没在管（没开、没在点击、画面对不上）为 null")
    why: StakeWhyWire = Field(description="为什么：off 没开；idle 没在点击；misfit 画面和控件布局对不上；others 桌上有别的玩家；"
                                          "unsure 还不确定有没有别的玩家；quiet 只有自己、没有大怪；boss 只有自己、有大怪；"
                                          "poor 只有自己、有大怪，但余额不够（或读不出余额）；dragon 龙头在场，用 stake_dragon；"
                                          "back 自动倍率关着，龙头走了，调回它出来之前游戏里的倍率")
    taps: Literal["all", "bosses", "nothing"] | None = Field(
        description="按现在的倍率可以点什么：all 都点；bosses 只点大怪；nothing 不点（读不出倍率，或倍率比想用的高）；"
                    "null：自动倍率没在管，照常都点")
    others: int | None = Field(description="桌上别的玩家有几个；还不确定为 null")
    seats: list[int | None] = Field(description="每个玩家位上的人用的倍率；没人为 null")
    balance: int | None = Field(description="余额；读不出为 null")
    changing: WhackStakeChange | None = Field(description="正在切换倍率（期间不点地鼠）")
    error: str | None = Field(description="最近一次切换失败的原因；之后切成了一次就清掉")
    changes: int = Field(description="这次连接以来切换成功的次数")
    log: list[WhackStakeLogItem] = Field(description="最近的切换，新的在前")


class WhackStatusResponse(BaseModel):
    """也是 /api/whack/ws 每秒推送几次的内容。"""

    ok: bool = True
    state: Literal["idle", "connecting", "connected", "error"]
    error: str | None
    notice: str | None
    device: WhackDeviceInfo | None
    model: WhackModelInfo | None
    loop: WhackLoopInfo | None
    frame: FrameSize | None
    holes_match: bool | None
    session: WhackSessionItem | None
    last_session: WhackSessionItem | None
    stop_profit: int = Field(
        0, description="大怪的「倍数 − 击打数」达到多少就自动停止点击（设置里的 stop_profit），0 表示不自动停")
    stop_minutes: int = Field(0, description="点击满多少分钟就自动停止（设置里的 stop_minutes），0 表示不按时间停")
    stop_gain_wan: int = Field(0, description="余额比本金多出多少万就自动停止，0 表示不用这一条")
    stop_gain_pct: int = Field(0, description="余额比本金多出本金的百分之多少就自动停止，0 表示不用这一条")
    stop_loss_wan: int = Field(0, description="余额比本金少了多少万就自动停止，0 表示不用这一条")
    stop_loss_pct: int = Field(0, description="余额比本金少了本金的百分之多少就自动停止，0 表示不用这一条")
    day_gain_wan: int = Field(0, description="余额比这个号今天的起点多出多少万就自动停止，0 表示不用这一条")
    day_loss_wan: int = Field(0, description="这个号今天的净亏再点一下就到多少万时自动停止，0 表示不用这一条")
    slots: list[WhackSlotItem]
    reward_showing: bool = Field(
        description="奖励页（大怪的「X奖励」、钥匙这类随机奖励，或它们后面的「奖励结算」）正在屏幕上：屏幕点不了，暂停点击")
    reward_due: bool = Field(description="我们点过的大怪被打倒了，它的奖励还没出来（也还没判定被抢）：暂停点击")
    layout: WhackLayoutItem
    recent: list[WhackRecentItem] = Field(description="最近判定的动物，最新的在前：小怪、大怪各最多 30 只")
    bonuses: list[WhackBonusItem] = Field(
        default_factory=list, description="最近的随机奖励（钥匙），最新的在前，最多 30 次")
    calibration: WhackCalibrationItem | None
    clip: WhackClipItem
    lowconf: WhackLowconfItem
    flow: WhackFlowRunItem | None = Field(None, description="正在执行（或等着执行）的动作；执行期间不点地鼠")
    flow_runs: list[WhackFlowLogItem] = Field(default_factory=list, description="最近执行过的动作，新的在前")
    triggers: list[WhackTriggerStateItem] = Field(
        default_factory=list, description="每个触发条件现在的情况，顺序和 GET /api/whack/flows 的 triggers 相同")
    stake: WhackStakeItem
    store_error: str | None


class WhackClipResponse(BaseModel):
    ok: bool = True
    video: VideoItem = Field(description="存成的视频，和 /api/videos 列出的一样，可以直接标注")
    frames: int = Field(description="存了几帧")
    seconds: float = Field(description="覆盖多少秒")


# -- 记录 --------------------------------------------------------------------------------------


class HistogramBin(BaseModel):
    clicks: int
    count: int


class WhackTapSplit(BaseModel):
    """对某个类型的点击分别落到了哪里，按被点到的动物的结果划分。"""

    killed: int = Field(description="点在自己打掉的那些上")
    stolen: int = Field(description="点在被抢的那些上")
    escaped: int = Field(description="点在超时的那些上")
    uncertain: int = Field(description="点在不确定的那些上")


class WhackForecast(BaseModel):
    """根据最近的样本，某个类型的下一只需要多少次点击。"""

    expected: float = Field(description="预计要几下：最近 recent 个样本的中位数")
    low: float = Field(description="多数落在的范围：最近样本的下四分位")
    high: float = Field(description="上四分位")
    p90: float = Field(description="最近样本里九成不超过这么多下")
    recent: int = Field(description="用了最近多少个样本（最多 30）")
    recent_mean: float = Field(description="这些样本的平均下数")
    before: int = Field(description="拿来对比的、在它们之前的样本数（最多 90）")
    before_mean: float | None = Field(description="对比样本的平均下数；两边不足 10 个不比较，为 null")
    trend: Literal["up", "down", "flat"] | None = Field(
        description="和之前比：up 要打的下数变多了，down 变少了，flat 没有明显变化（秩和检验，p < 0.01 才算变了）；"
                    "null：样本不够比较")
    p_value: float | None = Field(description="秩和检验的双侧 p 值；没比较时为 null")


class WhackPayoutStats(BaseModel):
    """倍数 = 牌子上读到的赢得的金币 ÷ 打倒它时的倍率：大怪读结算页，白熊、龙龟读奖励之后头像旁的「白熊龙龟结算」
    （模型还不认识它时按默认倍数记）；小怪的倍数是固定的。有读出来的就只算读出来的。"""

    samples: int = Field(description="算进平均、中位数和范围的只数")
    read: int = Field(description="其中从牌子上读出来的只数；一只都没有时，算进来的全是按默认倍数记的（小怪全是）")
    left_out: int = Field(0, description="按默认倍数记、因为这一类有读出来的而没算进来的只数")
    mean: float
    median: float
    min: float
    max: float


class WhackClassStats(BaseModel):
    class_name: str
    kind: KindWire = Field(description="small：小怪（记在洞里）；boss：大怪（记在大怪位置上）")
    taps: int = Field(description="点在这一类上的总下数：打掉、被抢、超时、不确定都算")
    tap_split: WhackTapSplit = Field(description="这些点击按动物的结果分")
    samples: int = Field(description="计入统计的样本数：被打掉（按 effect 筛选打掉 / 被抢）且不是 uncertain")
    mode: int | None = Field(description="众数：最常见的打掉所需下数")
    mode_share: float | None = Field(description="众数在样本里的占比")
    share_of_samples: float | None = Field(description="这一类占全部样本的比例")
    mean: float | None
    median: float | None
    min: int | None
    max: int | None
    histogram: list[HistogramBin]
    forecast: WhackForecast | None = Field(description="预计下一只要打几下；样本不足 5 个时为 null")
    kill_seconds: float | None = Field(description="样本从出现到最后一次被看到的秒数：中位数")
    killed: int = Field(description="被打掉的：kill_self（打掉）+ kill_other（被抢）")
    kill_self: int
    kill_other: int
    escaped: int = Field(description="超时")
    uncertain: int
    payout: WhackPayoutStats | None = Field(None, description="我们打掉的这一类的倍数（小怪是固定的）；一只都没有时为 null")


class WhackStatsSummary(BaseModel):
    sessions: int = Field(description="范围里有记录的次数")
    seconds: float = Field(description="这些次一共点了多少秒；算每分钟多少用它")
    first_tap_ms: float | None = Field(description="从第一次看到一只到第一下点在它上面：中位数（毫秒）；不确定的不算")


class WhackStatsResponse(BaseModel):
    ok: bool = True
    session_id: int | None
    effect: EffectFilter
    classes: list[WhackClassStats]
    total_samples: int
    total_moles: int
    reasons: dict[str, int]
    summary: WhackStatsSummary


class WhackTrendBucket(BaseModel):
    """一段时间：一个场次的一段（timeline），或一天中的一个小时（hour）。"""

    session_id: int | None = Field(description="timeline：这一段属于第几次；hour：null")
    start: str | None = Field(description="timeline：这一段开始的本地时间（ISO 8601）")
    offset_s: float | None = Field(description="timeline：这一段从这次开始后第几秒起")
    hour: int | None = Field(description="hour：几点（0–23，记录时的本地时间）")
    span_s: float | None = Field(description="timeline：这一段有多长（秒）：每段的宽度，最后一段到这一次结束；hour：null")
    seconds: float = Field(description="这一段里实际在点击的秒数；算每分钟多少用它。在「数据管理」里清理掉的时间不算，"
                                       "所以可能比 span_s 短")


class WhackTrendCell(BaseModel):
    """某个系列在一段时间内首次出现的地鼠。"""

    moles: int
    killed: int = Field(description="打掉（自己）")
    stolen: int = Field(description="被抢")
    escaped: int = Field(description="超时")
    uncertain: int
    taps: int = Field(description="点在它们上的总下数：各种结果都算")
    samples: int = Field(description="计入「打掉要几下」的只数：被打掉的，按 effect 筛选")
    median: float | None = Field(description="这些样本要几下：中位数")
    p25: float | None = Field(description="四分位：样本中间一半的下沿")
    p75: float | None = Field(description="四分位：样本中间一半的上沿")
    mean: float | None


class WhackTrendSeries(BaseModel):
    key: str = Field(description="small / boss，或类型名")
    kind: KindWire
    class_name: str | None = Field(description="按类型时是类型名；大怪 / 小怪两条线为 null")
    cells: list[WhackTrendCell] = Field(description="与 buckets 一一对应")


class WhackTrendResponse(BaseModel):
    ok: bool = True
    session_id: int | None
    effect: EffectFilter
    axis: TrendAxis
    bucket_s: int | None = Field(description="timeline：每段多少秒，0 为每次一段；hour：null")
    buckets: list[WhackTrendBucket]
    kinds: list[WhackTrendSeries] = Field(description="小怪、大怪各一条（范围里没有的不列）")
    classes: list[WhackTrendSeries] = Field(description="每个类型一条：先小怪后大怪，各按模型里的类别顺序")


class WhackSessionRow(BaseModel):
    id: int
    started_at: str
    ended_at: str | None
    duration_s: float | None = Field(description="从开始到结束的秒数；没有正常结束（后端中途停了）时为 null")
    lasted_s: float = Field(description="这一次持续了多少秒：到结束为止，没有正常结束时到最后一条记录为止")
    purged_s: float = Field(description="其中已在「数据管理」里清理掉的秒数；算每分钟多少时要从 lasted_s 里减掉")
    device: str | None
    model: str | None
    frame_width: int | None
    frame_height: int | None
    moles: int
    killed: int = Field(description="打掉（自己）")
    stolen: int = Field(description="被抢")
    escaped: int = Field(description="超时")
    uncertain: int
    clicks: int


class WhackSessionsResponse(BaseModel):
    ok: bool = True
    sessions: list[WhackSessionRow]


class WhackBalancePoint(BaseModel):
    t: float = Field(description="这一次开始后的秒数")
    balance: int


class WhackStakeRun(BaseModel):
    """连着用同一档倍率点的一段。"""

    t: float = Field(description="这一段的第一下在这一次开始后的第几秒")
    stake: int | None = Field(description="倍率；这一段的点击没读到倍率时为 null")
    taps: int = Field(description="这一段点了几下")


class WhackStakeLevel(BaseModel):
    stake: int
    taps: int


class WhackBalanceResponse(BaseModel):
    ok: bool = True
    session_id: int
    started_at: str
    ended_at: str | None
    duration_s: float = Field(description="这一次持续了多少秒；还在进行时到最后一条记录或最后一笔余额为止")
    source: Literal["samples", "clicks"] = Field(
        description="samples：点击进行中存下的余额（变了才存，每秒最多一笔）；"
                    "clicks：有余额曲线之前的记录，用每一下点击前读到的余额（读成 0 的当没读到）")
    samples: int = Field(description="余额变了多少次；points 最多约 800 个，更多时按时间分段，每段留头、尾、最低、最高")
    start: int | None = Field(description="这一次读到的第一笔余额；一笔都没读到时为 null（end、low、high 也是）")
    end: int | None = Field(description="最后一笔")
    low: int | None
    high: int | None
    points: list[WhackBalancePoint] = Field(description="按时间排；余额没变的不重复给，每个点的余额一直保持到下一个点")
    stake_runs: int = Field(description="点击时的倍率换了多少段；stakes 最多约 1200 段，更多时按时间分格并起来")
    stakes: list[WhackStakeRun] = Field(description="点击时的倍率，按时间排：连着用同一档点的算一段，一段保持到下一段开始")
    stake_levels: list[WhackStakeLevel] = Field(description="这一次里每一档倍率一共点了几下，从低到高；没读到倍率的不在里面")


class WhackGainRow(BaseModel):
    """一次点击的本金和最后一笔余额：盈亏 = end − start。"""

    session_id: int
    started_at: str
    ended_at: str | None = Field(description="还在进行（或后端在它进行中停了）时为 null")
    lasted_s: float = Field(description="这一次持续了多少秒：到结束为止；没结束的到最后一条记录或最后一笔余额为止")
    purged_s: float = Field(description="其中已在「数据管理」里清理掉的秒数；算每小时多少时要从 lasted_s 里减掉")
    source: Literal["samples", "clicks"] = Field(
        description="samples：点击进行中存下的余额；clicks：有余额曲线之前的记录，用每一下点击前读到的余额（读成 0 的当没读到）")
    start: int | None = Field(description="本金：这一次读到的第一笔余额；一笔都没读到时为 null（end 也是）")
    end: int | None = Field(description="最后一笔；还在进行的那一次是最近存下的一笔")


class WhackGainsResponse(BaseModel):
    ok: bool = True
    sessions: list[WhackGainRow] = Field(description="每一次点击一行，最早的在前，不限个数")


class WhackKeyframes(BaseModel):
    appear: str | None
    last: str | None
    effect: str | None


class WhackEventItem(BaseModel):
    id: int
    session_id: int
    slot: int
    class_name: str | None
    vote_share: float
    votes: dict[str, int]
    frames: int
    outcome: OutcomeWire
    reason: str | None
    effect_class: str | None
    effect_role: EffectRoleWire | None
    clicks: int
    created_at: str
    confirm_ms: float | None = Field(description="以下各时刻都是首次看到它之后的毫秒数")
    first_click_ms: float | None
    last_click_ms: float | None
    last_seen_ms: float | None
    vanish_ms: float | None
    effect_ms: float | None
    decided_ms: float | None
    keyframes: WhackKeyframes
    reward: int | None = Field(None, description="我们打掉的大怪：牌子上读到的赢得的金币（结算页上的，白熊、龙龟头像旁的「白熊龙龟结算」）；没读到或读不到时为 null")
    reward_stake: int | None = Field(None, description="打倒它时的倍率")
    payout: float | None = Field(None, description="倍数：reward ÷ reward_stake；白熊、龙龟的牌子读不到时（模型不认识「白熊龙龟结算」）按默认倍数；我们打掉的小怪是它固定的倍数")


class WhackTapItem(BaseModel):
    n: int
    x: float
    y: float
    frame_width: int
    frame_height: int
    frame_seq: int
    t_frame: float
    t_sent: float
    t_down: float | None
    t_up: float | None
    ok: bool
    error: str | None
    stake: int | None = Field(None, description="这一下的倍率（下单时游戏里显示的）；没读到为 null")
    balance: int | None = Field(None, description="这一下之前最近读到的余额；没读到为 null")


class WhackEventDetail(WhackEventItem):
    taps: list[WhackTapItem]


class WhackEventsResponse(BaseModel):
    ok: bool = True
    events: list[WhackEventItem]
    next_before_id: int | None


class WhackEventResponse(BaseModel):
    ok: bool = True
    event: WhackEventDetail


# -- 数据管理 --------------------------------------------------------------------------------------


class WhackDataSelection(BaseModel):
    """要从记录中移出的内容。"""

    model_config = ConfigDict(extra="forbid")

    scope: DataScope = Field(description="sessions：按场次，给 session_ids；range：按时间段，给 start 和 / 或 end；all：全部记录")
    session_ids: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list, max_length=100_000,
                                                           description="scope=sessions：要整场清理的场次")
    start: datetime | None = Field(None, description="scope=range：从这个时刻起（含）第一次看到的动物；ISO 8601，"
                                                     "不带时区按本机时间。省略：从最早的记录起")
    end: datetime | None = Field(None, description="scope=range：到这个时刻为止（不含）。省略：到最新的记录")


class WhackDataPart(BaseModel):
    """一个选择会从一个场次中移出的内容。"""

    session_id: int
    started_at: str
    whole: bool = Field(description="这一次的记录全在范围里：整场移走。否则只移走范围里的，这一次留下")
    moles: int
    clicks: int
    keyframes: int = Field(description="这些记录带的关键帧张数")
    seconds: float = Field(description="跟着移走的点击时长（秒）")


class WhackDataPreviewResponse(BaseModel):
    ok: bool = True
    sessions: int = Field(description="涉及几次")
    whole_sessions: int = Field(description="其中整场移走的")
    moles: int
    clicks: int
    keyframes: int
    seconds: float
    parts: list[WhackDataPart]


class WhackDataSessionRow(WhackSessionRow):
    until: str | None = Field(description="这一次的记录到什么时刻为止（本地时间）：started_at 之后 lasted_s 秒")
    keyframes: int = Field(description="关键帧张数（磁盘上的）")
    keyframe_bytes: int
    running: bool = Field(description="正在进行的那一次")


class WhackTrashEntry(BaseModel):
    """一次移出记录的操作：回收站中属于它的内容。"""

    name: str = Field(description="这一条的名字（清理的时刻），恢复和彻底删除时用它")
    created_at: str = Field(description="什么时候清理的")
    scope: Literal["sessions", "range", "all", "unknown"] = Field(description="当时是怎么选的；unknown：不是页面清理进来的")
    start: str | None = Field(description="scope=range：当时给的开始时刻")
    end: str | None = Field(description="scope=range：当时给的结束时刻")
    session_ids: list[int] = Field(description="里面的记录属于哪几次")
    whole_session_ids: list[int] = Field(description="其中整场移走的；其余几次还在记录里，只是少了一段")
    moles: int
    clicks: int
    keyframes: int
    bytes: int = Field(description="这一条占的磁盘空间：彻底删除后才腾出来")
    first_at: str | None = Field(description="里面最早的一条记录是什么时刻的")
    last_at: str | None
    left_behind: int = Field(description="清理时正被占用、没能移进回收站的关键帧张数（留在原处，不影响恢复）")
    problem: str | None = Field(description="这一条读不出来时的说明：只能彻底删除")


class WhackDataTotals(BaseModel):
    sessions: int
    moles: int
    clicks: int
    keyframes: int
    keyframe_bytes: int
    db_bytes: int = Field(description="whack.db 的大小")
    first_at: str | None = Field(description="最早一次的开始时刻")
    last_at: str | None = Field(description="最新一条记录的时刻")


class WhackDataResponse(BaseModel):
    ok: bool = True
    busy: DataBusy | None = Field(description="tapping：正在点击，停止后才能清理和恢复；tidying：正在整理记录；null：可以操作")
    totals: WhackDataTotals
    sessions: list[WhackDataSessionRow] = Field(description="新的在前")
    trash: list[WhackTrashEntry] = Field(description="回收站，新的在前")
    trash_bytes: int


class WhackDataChangeResponse(WhackDataResponse):
    entry: WhackTrashEntry | None = Field(description="清理：新进回收站的那一条；恢复：刚恢复的那一条；彻底删除：null")
    discarded: int = Field(description="彻底删除了几条")


class WhackKeyframesDeleteRequest(BaseModel):
    """要删关键帧的场次：只删图片，记录留着。"""

    model_config = ConfigDict(extra="forbid")

    session_ids: list[Annotated[int, Field(ge=1)]] = Field(min_length=1, max_length=100_000,
                                                           description="要删关键帧的场次；正在进行的那一次不能选")


class WhackKeyframesDeleted(BaseModel):
    """删了多少关键帧。"""

    session_ids: list[int] = Field(description="真的删了东西的场次")
    moles: int = Field(description="不再带关键帧的动物（它们的记录都还在）")
    keyframes: int = Field(description="删掉的图片张数")
    bytes: int = Field(description="腾出的磁盘空间（字节）")
    left_behind: int = Field(description="有人正在读、没删掉的张数：留在原处，再删一次就行")


class WhackKeyframesDeleteResponse(WhackDataResponse):
    deleted: WhackKeyframesDeleted


class WhackUncertainFramesResponse(BaseModel):
    ok: bool = True
    videos: int = Field(description="放进了画面的视频（每次点击一个）")
    added: int = Field(description="这次放进去几张")
    existing: int = Field(description="已经在保存位置里的（同一帧，或同一个 0.1 秒里的另一帧），或在页面上删掉了的：不再放")
    before_start: int = Field(description="开始点击之前的画面：没有帧号，不放")
    missing: int = Field(description="关键帧文件不在了或读不出来")
    other_size: int = Field(description="画面尺寸和那次点击的视频不一样：不放")
    other_reason: int = Field(description="记成不确定的原因不在设置的 uncertain_reasons 里：不放")
