"""/api/whack/replay 的通信结构（来财复盘：重放保存的对局，试自己定的倍率规则）。

方案（ReplayPlanItem）在这里只看形状：是不是这些键、是不是数。数的范围、档位、跨字段的规矩都由
app.services.whack.stake_rules.plan_from_json 来查，它说的是能直接给用户看的那一句中文（页面上的检查说的是
同一句）。
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt

from app.services.whack.replay import SHUFFLE_TIMES, SHUFFLE_TIMES_MAX
from app.services.whack.stake_rules import (
    BANKROLL_MAX,
    CHASE_MAX,
    COUNT_MAX,
    GAIN_PCT_MAX,
    MAX_PLANS,
    MAX_RULES,
    NAME_MAX,
    NET_MAX,
    PAYOUT_MAX,
    STEP_MAX,
    TAPS_MAX,
    WAN_MAX,
)

# 整数、小数都收，布尔和写成字符串的数不收；是不是整数、在不在范围里由 plan_from_json 查
Number = StrictInt | StrictFloat
# 形状上的上限：比规矩里的上限（方案 20 个、规则 20 条、名字 40 个字）宽得多，只为挡住离谱的请求体；
# 不超过这些的，超了规矩时说的是 plan_from_json 的那一句
_MAX_LIST = 200
_MAX_TEXT = 200
SEED_MAX = 2**31 - 1

StopWhyWire = Literal["rule", "gain", "loss", "broke"]
BossResultWire = Literal["killed", "stolen", "escaped", "uncertain"]
PayoutNoteWire = Literal["estimated", "odd", "refigured"]
SkipWhyWire = Literal["running", "empty"]


# -- 倍率方案 -------------------------------------------------------------------------------------


class ReplayWhenItem(BaseModel):
    """一条规则的条件。只带它的种类用得上的字段；别的字段带了也不看。"""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=_MAX_TEXT, description=(
        "看刚打完的这一只：timeout 超时了、kill 被我们打掉了、payout 打掉的倍数、loss 这只亏了、gain 这只赚了、"
        "taps 这只实扣的下数；看累计：net 大怪盈亏（次）、pnl 本场盈亏（万）、drawdown 比本场最高点回落、"
        "high 回到本场最高点"))
    count: Number | None = Field(None, description=f"看这一只的六种：满几只触发一次（1–{COUNT_MAX}）；省略是 1")
    streak: StrictBool | None = Field(None, description="看这一只的六种：true 要连着满足，false 累计；省略是 true")
    op: str | None = Field(None, max_length=_MAX_TEXT, description="payout、taps：gte 至少、lte 至多；省略是 gte")
    value: Number | None = Field(None, description=(
        f"payout：倍数（1–{PAYOUT_MAX}）；taps：下数（1–{TAPS_MAX}）；net：次（0–{NET_MAX}）；"
        f"pnl：万（0–{WAN_MAX}）；drawdown：万（1–{WAN_MAX}）"))
    side: str | None = Field(None, max_length=_MAX_TEXT, description="net、pnl：loss 看亏的一边、gain 看赚的一边")
    mode: str | None = Field(None, max_length=_MAX_TEXT, description="net、pnl：reach 到了 value、back 回到 value 以内")
    repeat: StrictBool | None = Field(None, description=(
        "net、pnl：每多 value 再触发一次；只能和 reach 一起用，而且 value 至少是 1；省略是 false"))


class ReplayThenItem(BaseModel):
    """一条规则的动作。"""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=_MAX_TEXT, description=(
        "step 升或降几档、set 设成某一档、base 回到起始档、stop 这一场到此为止"))
    by: Number | None = Field(None, description=f"step：正数升、负数降，−{STEP_MAX} 到 {STEP_MAX}，不为 0")
    stake: Number | None = Field(None, description="set：设成哪一档；游戏的六档之一，在最低档和最高档之间")


class ReplayRuleItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(max_length=_MAX_TEXT, description="规则的标识：字母、数字、_ 和 -，1–40 个；一个方案里不重复")
    on: StrictBool = Field(description="关着的规则当它不存在")
    when: ReplayWhenItem
    then: ReplayThenItem


class ReplayPlanItem(BaseModel):
    """一个倍率方案：起始档，加一串「什么时候 → 倍率怎么变」的规则。只用于重放，不改实时的打法。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(max_length=_MAX_TEXT, description="方案的标识：字母、数字、_ 和 -，1–40 个")
    name: str = Field(max_length=_MAX_TEXT, description=f"名字：去掉首尾空白后 1–{NAME_MAX} 个字")
    base: Number = Field(description="起始档：每场开始时打大怪用的倍率，游戏的六档之一")
    floor: Number = Field(description="最低档：规则怎么变都不低于它；不高于起始档")
    cap: Number = Field(description="最高档：规则怎么变都不高于它；不低于起始档")
    bankroll: Number | None = Field(None, description=(
        f"余额至少是倍率的这么多倍才用这一档，不够就往下退；0：不管余额（0–{BANKROLL_MAX}）；省略是 100"))
    stop_gain_wan: Number | None = Field(None, description=f"本场赚到这么多万就停；0：不用（0–{WAN_MAX}）；省略是 0")
    stop_gain_pct: Number | None = Field(None, description=(
        f"本场赚到本金的百分之这么多就停（18 是 18%）；0：不用（0–{GAIN_PCT_MAX}）；和 stop_gain_wan 都设了时"
        "哪个先到按哪个；省略是 0"))
    stop_loss_wan: Number | None = Field(None, description=f"本场亏到这么多万就停；0：不用（0–{WAN_MAX}）；省略是 0")
    chase: Number | None = Field(None, description=(
        "追分：离最近的一条「赚了就停」（stop_gain_wan、stop_gain_pct）还差的金币够得上「倍率 × 这个数」的最高一档，"
        "就是独自打大怪时用的倍率；只往规则给的档上面加，不超过最高档，照样要余额够、不过亏损线；没设「赚了就停」"
        f"时不升档。和实时点击时的追分（stake_chase）是同一个算法；0：不用（0–{CHASE_MAX}）；省略是 0"))
    rules: list[ReplayRuleItem] = Field(default_factory=list, max_length=_MAX_LIST, description=(
        f"规则，最多 {MAX_RULES} 条；每只大怪打完时从上到下看一遍，成立的都执行，后面的盖过前面的"))


class ReplayPlansBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plans: list[ReplayPlanItem] = Field(max_length=_MAX_LIST, description=f"整份替换；最多 {MAX_PLANS} 个，id 不重复")


class ReplayPlansResponse(BaseModel):
    ok: bool = True
    plans: list[ReplayPlanItem] = Field(description="已保存的方案")
    examples: list[ReplayPlanItem] = Field(description="示例方案：不能改，可以拿来另存一份")


# -- 场次 ----------------------------------------------------------------------------------------


class ReplaySessionRow(BaseModel):
    id: int
    started_at: str
    ended_at: str | None = Field(description="还在打（或者后端在它进行中停了）时为 null")
    lasted_s: float = Field(description="持续了多少秒：到结束为止，没有正常结束时到最后一条记录或最后一笔余额为止")
    bosses: int = Field(description="六类大怪里点过至少一下的只数")
    kills: int = Field(description="其中我们打掉的")
    timeouts: int = Field(description="其中超时的")
    start: int | None = Field(description="本金：余额的第一笔；没读到为 null")
    end: int | None = Field(description="余额的最后一笔；没读到为 null")
    stake_low: int | None = Field(description="那一场开始时的设置：平时的倍率；没有为 null")
    stake_boss: int | None = Field(description="那一场开始时的设置：打大怪的倍率；没有为 null")


class ReplaySessionsResponse(BaseModel):
    ok: bool = True
    running: int | None = Field(description="正在打的那一场的 id；没在打为 null")
    sessions: list[ReplaySessionRow] = Field(description="最新的在前")


# -- 重放一场 -------------------------------------------------------------------------------------


class ReplayRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: int = Field(ge=1, description="重放哪一场")
    plan: ReplayPlanItem | None = Field(None, description="按哪个方案重放；null：不套方案，只看实际")


class ReplaySum(BaseModel):
    """几场相加的合计（实际 / 只用起始档 / 规则下各一份）。"""

    gain: int | None = Field(description="本场盈亏（金币）；没有余额时为 null")
    boss_cost: int = Field(description="六类大怪上扣的钱")
    boss_reward: int = Field(description="我们打掉的六类大怪拿回的钱")
    taps: int = Field(description="六类大怪上扣了钱的下数")
    kills: int = Field(description="我们打掉的只数")
    timeouts: int = Field(description="超时的只数")


class ReplayTotals(ReplaySum):
    """一场的合计。规则提前停了的，只算到停为止。"""

    low: int | None = Field(description="盈亏曲线的最低点（相对本金，不高于 0）；没有余额时为 null")
    high: int | None = Field(description="盈亏曲线的最高点（相对本金，不低于 0）；没有余额时为 null")
    net: float = Field(description="大怪盈亏（次）：我们打掉的大怪的倍数之和 − 扣了钱的下数")


class ReplaySessionInfo(BaseModel):
    id: int
    started_at: str
    ended_at: str | None
    duration_s: float = Field(description="持续了多少秒")
    stake_low: int | None = Field(description="那一场开始时的设置：平时的倍率；没有为 null")
    stake_boss: int | None = Field(description="那一场开始时的设置：打大怪的倍率；没有为 null")
    start: int | None = Field(description="本金；没读到为 null")
    end: int | None = Field(description="最后一笔余额；没读到为 null")


class ReplayFire(BaseModel):
    rule_id: str
    count: int = Field(description="触发了几次")


class ReplayStop(BaseModel):
    """规则提前停了：之后的大怪在规则下没打。"""

    t: float = Field(description="开始后的秒")
    why: StopWhyWire = Field(description="rule 有规则说了到此为止、gain 赚到了设的数、loss 再点一下就亏到设的数、"
                                         "broke 余额不够点一下")
    rule_id: str | None = Field(description="why 是 rule：是哪条规则")
    boss_id: int | None = Field(description="是在哪只大怪判定时停的；在一下点击之前停的为 null")


class ReplayBossLedger(BaseModel):
    """一只大怪在一种打法下的账。"""

    stake: int = Field(description="它的点击里用得最多的档（一样多取高的）")
    mixed: bool = Field(description="用了不止一档")
    cost: int = Field(description="扣的钱（金币）")
    reward: int = Field(description="拿回的钱（金币）")


class ReplayBoss(BaseModel):
    id: int
    class_name: str
    slot: int
    result: BossResultWire = Field(description="killed 我们打掉、stolen 被抢、escaped 超时、uncertain 不确定")
    reason: str | None = Field(description="不确定的原因")
    ours: bool = Field(description="我们打掉的（记成不确定、但奖励是我们的也算）")
    t_appear: float = Field(description="出现；这四个时刻都是开始后的秒")
    t_first: float = Field(description="第一下点击")
    t_last: float = Field(description="最后一下点击")
    t_decided: float = Field(description="判定")
    sent: int = Field(description="发出的下数")
    paid: int = Field(description="算扣了钱的下数")
    controlled: int = Field(description="发出的下数里受规则管的（倍率比那一场平时的高）；0：这只全照实际")
    payout: float | None = Field(description="倍数 = 奖励 ÷ 打掉那一下的倍率；不是我们打掉的为 null")
    payout_note: PayoutNoteWire | None = Field(description=(
        "estimated 奖励没读到、按同类的平均倍数补的；odd 倍数不是整数；refigured 和库里记的倍数不一样"
        "（库里除的是最后一下点击的倍率）"))
    net: float = Field(description="这只的盈亏（次）：倍数 − 实扣下数；不是我们打掉的是 −实扣下数")
    actual: ReplayBossLedger
    rule: ReplayBossLedger | None = Field(description="规则下的账；没有方案、或者它的点击全在规则停了以后：null")
    fired: list[str] = Field(description="它判定时触发的规则 id，按执行的先后")
    stake_after: int | None = Field(description="它判定后规则要用的档；没有方案、或者规则已经停了：null")


class ReplayBonus(BaseModel):
    """一把钥匙（宝库）。"""

    id: int
    t: float = Field(description="出现的时刻：开始后的秒")
    stake: int = Field(description="它来的时候的倍率")
    payout: float
    reward: int = Field(description="实际开出的金币")
    scaled: bool = Field(description="随规则缩放：带来它的那一下受规则管、倍率对得上、倍数在常见的范围里")
    rule_reward: int | None = Field(description=(
        "规则下的奖励（不缩放的等于 reward）；没有方案、或者规则在带来它的那一下之前已经停了：null"))


class ReplayLanes(BaseModel):
    """六类大怪上的点击并成的档位段：[第一下, 最后一下, 档, 发出的下数]，时刻是开始后的秒。"""

    actual: list[tuple[float, float, int, int]]
    rule: list[tuple[float, float, int, int]] | None = Field(description="规则下的；没有方案为 null；停了以后没有")


class ReplayLabels(BaseModel):
    """六类大怪上的点击，每一下扣没扣钱的结论各有多少下。"""

    paid: int = Field(description="对上了扣款")
    free: int = Field(description="没扣")
    unread: int = Field(description="看不出（大多是打倒以后还在点、被奖励盖住的那几下）：按没扣算")
    na: int = Field(description="分不清的档（不高于平时的倍率）：按扣了算")


class ReplayNotes(BaseModel):
    """这一场重放得有多准：页面上的小字用。"""

    labels: ReplayLabels
    estimated: int = Field(description="奖励没读到、按同类平均补的只数")
    odd: int = Field(description="倍数不是整数的只数")
    refigured: int = Field(description="倍数按打掉那一下的档重算过的只数")
    uncredited: int = Field(description="在余额里没找到进账的只数")
    vaults: int = Field(description="这一场的钥匙数")
    vaults_scaled: int = Field(description="其中随规则缩放的")
    ledger_gap: int | None = Field(description=(
        "余额首尾差 −（六类大怪按实际档算的账 + 记下的钥匙奖励）：小怪、龙头和没记下的；没有余额为 null"))


class ReplayRunResponse(BaseModel):
    ok: bool = True
    session: ReplaySessionInfo
    actual: ReplayTotals
    base: ReplayTotals | None = Field(description="只用起始档（同一个方案去掉规则）；没有方案为 null")
    rule: ReplayTotals | None = Field(description="规则下；没有方案为 null")
    diff: int | None = Field(description="规则下 − 实际（金币）；没有方案或算不出为 null")
    fires: list[ReplayFire] = Field(description="方案里每条规则一项，顺序同方案；没有方案为空")
    stopped: ReplayStop | None
    bosses: list[ReplayBoss] = Field(description="六类大怪里点过的，按第一下点击的先后")
    bonuses: list[ReplayBonus]
    curve: list[tuple[float, int, int | None]] = Field(description=(
        "盈亏曲线：[开始后的秒, 实际盈亏, 规则下盈亏]，最多 1200 个点；没有方案、规则停了以后第三项为 null"))
    lanes: ReplayLanes
    notes: ReplayNotes


# -- 全部场次 -------------------------------------------------------------------------------------


class ReplayRunAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan: ReplayPlanItem


class ReplayAllRow(BaseModel):
    id: int
    started_at: str
    lasted_s: float
    bosses: int = Field(description="六类大怪里点过的只数")
    actual: int | None = Field(description="实际盈亏；没有余额为 null")
    base: int | None = Field(description="只用起始档")
    rule: int | None = Field(description="规则下")
    edge: int | None = Field(description="规则下 − 只用起始档；有一边是 null 则 null")
    taps: int = Field(description="规则下六类大怪上扣了钱的下数")
    fired: int = Field(description="规则触发的总次数")
    stopped: StopWhyWire | None = Field(description="规则提前停的原因；没停为 null")


class ReplayAllTotal(BaseModel):
    sessions: int = Field(description="算了几场")
    actual: ReplaySum
    base: ReplaySum
    rule: ReplaySum


class ReplaySkipped(BaseModel):
    id: int
    why: SkipWhyWire = Field(description="running 正在打；empty 没有受规则管的点击，或者一笔余额都没读到")


class ReplayAllResponse(BaseModel):
    ok: bool = True
    sessions: list[ReplayAllRow] = Field(description="每场一行，id 从小到大")
    total: ReplayAllTotal = Field(description="各场相加（gain 只加有余额的）")
    better: int = Field(description="规则下比只用起始档好的场次数")
    worse: int = Field(description="更差的场次数")
    same: int = Field(description="一样（或者比不了）的场次数")
    fires: list[ReplayFire]
    skipped: list[ReplaySkipped] = Field(description="没算的场次")
    took_ms: int


# -- 打乱顺序对照 ----------------------------------------------------------------------------------


class ReplayShuffleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan: ReplayPlanItem
    session_id: int | None = Field(None, ge=1, description="打乱哪一场；null：全部场次，各场在场内打乱")
    times: int = Field(SHUFFLE_TIMES, ge=1, le=SHUFFLE_TIMES_MAX, description="打乱几次")
    seed: int = Field(1, ge=0, le=SEED_MAX, description="随机数的种子：同一个种子结果相同")


class ReplayShuffleBin(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: int = Field(alias="from", description="这一格的下界（金币）")
    to: int = Field(description="这一格的上界；正好落在边界上的归右边那一格，最右边的边界归最后一格")
    count: int = Field(description="落在这一格里的打乱结果有几个")


class ReplayShuffleResponse(BaseModel):
    """把大怪的先后随机打乱再算：看的数是「按只算的账，规则下 − 只用起始档」。"""

    ok: bool = True
    session_id: int | None
    times: int
    seed: int
    sessions: int = Field(description="涉及几场")
    bosses: int = Field(description="一共几只大怪")
    real: int = Field(description="真实顺序的")
    mean: int
    sd: int
    p5: int
    p50: int
    p95: int
    low: int
    high: int
    rank: float = Field(description="真实顺序排在打乱结果里的百分位，0–100：比它小的算一个、和它相等的算半个")
    bins: list[ReplayShuffleBin] = Field(description="打乱结果的分布，最多 24 格")
