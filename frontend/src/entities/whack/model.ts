import type {
  VideoItemWire, WhackCalibrationStatusWire, WhackCalibrationWire, WhackClassRoleWire, WhackClassStatsWire, WhackClassWire,
  WhackClipResponseWire, WhackClipWire, WhackLowconfWire,
  WhackConfigPatchWire, WhackConfigResponseWire, WhackConfigWire, WhackDeviceEntryWire, WhackDeviceInfoWire,
  WhackForecastWire, WhackStatsSummaryWire, WhackTrendDirectionWire,
  WhackDevicesResponseWire, WhackEffectFilterWire, WhackEffectRoleWire, WhackEngineStateWire, WhackEventDetailWire, WhackEventWire,
  WhackEventsResponseWire, WhackFrameSizeWire, WhackHistogramBinWire, WhackHoleStateWire, WhackHolesResponseWire,
  WhackHolesWire, WhackKeyframeModeWire, WhackKeyframesWire, WhackLayoutWire, WhackLoopInfoWire,
  WhackKindWire, WhackModelInfoWire, WhackOutcomeWire, WhackPayoutStatsWire, WhackRecentWire, WhackRegionWire,
  WhackResultWire, WhackBonusWire,
  WhackScrcpyServerWire, WhackSessionRowWire, WhackSessionsResponseWire, WhackSessionWire, WhackSlotWire,
  WhackStakeValueWire, WhackStatsResponseWire, WhackStatusWire, WhackTapWire, WhackTrendAxisWire, WhackTrendBucketWire,
  WhackTrendCellWire, WhackTrendResponseWire, WhackTrendSeriesWire, WhackUncertainReasonWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'
import {
  toFlowLog, toFlowRun, toTriggerState, type WhackFlowLog, type WhackFlowRun, type WhackTriggerState,
} from './flows'
import { STAKE_METHODS, asGameStake, toStake, type WhackStake, type WhackStakeMethod } from './stake'

export type WhackClassRole = WhackClassRoleWire
export type WhackOutcome = WhackOutcomeWire
export type WhackEffectRole = WhackEffectRoleWire
/** 打掉 (killed by us), 被抢 (killed by someone else), 超时 (escaped), 不确定. */
export type WhackResult = WhackResultWire
export type WhackHoleState = WhackHoleStateWire
export type WhackKeyframeMode = WhackKeyframeModeWire
/** 「不确定的画面」可以选的原因：一只动物记成不确定的原因。 */
export type WhackUncertainReason = WhackUncertainReasonWire
export type WhackEffectFilter = WhackEffectFilterWire
export type WhackEngineState = WhackEngineStateWire
export type WhackCalibrationStatus = WhackCalibrationStatusWire
/** 小怪 (one hole) or 大怪 (a boss place), as the record was tracked. */
export type WhackKind = WhackKindWire
/** timeline: the sessions one after the other; hour: the hours of the day. */
export type WhackTrendAxis = WhackTrendAxisWire
export type WhackTrendDirection = WhackTrendDirectionWire

/** A place a boss can stand: its slot (-2, -3 …) and the holes it covers (from 0). */
export interface WhackRegion {
  slot: number
  holes: readonly number[]
}

/** The slot of every boss when the holes have no boss places. */
export const BOSS_SLOT = -1
/** 龙头的槽位：「龙」的横幅之后进场的那条龙，它不站在哪个大怪位置上，也不盖住洞。和后端的 DRAGON_SLOT 一致。 */
export const DRAGON_SLOT = -100

/** The boss places of the 10 default holes (3-4-3): 1·4·5, 2·5·6 and 3·6·7 as the page numbers them. */
export const DEFAULT_REGIONS: readonly WhackRegion[] = [
  { slot: -2, holes: [0, 3, 4] },
  { slot: -3, holes: [1, 4, 5] },
  { slot: -4, holes: [2, 5, 6] },
]

export const CLASS_ROLES: readonly WhackClassRole[] = [
  'mole', 'boss', 'skip', 'kill_self', 'kill_other', 'boss_hit', 'boss_reward', 'boss_stolen', 'bonus', 'ignore',
]
export const OUTCOMES: readonly WhackOutcome[] = ['killed', 'escaped', 'uncertain']
export const EFFECT_ROLES: readonly WhackEffectRole[] = ['kill_self', 'kill_other']
export const RESULTS: readonly WhackResult[] = ['killed', 'stolen', 'escaped', 'uncertain']
export const HOLE_STATES: readonly WhackHoleState[] = ['empty', 'confirmed', 'hitting', 'beaten', 'ended', 'cooldown']
export const KEYFRAME_MODES: readonly WhackKeyframeMode[] = ['all', 'uncertain', 'none']
export const EFFECT_FILTERS: readonly WhackEffectFilter[] = ['all', 'kill_self', 'kill_other']
export const KINDS: readonly WhackKind[] = ['small', 'boss']
export const TREND_AXES: readonly WhackTrendAxis[] = ['timeline', 'hour']
export const TREND_DIRECTIONS: readonly WhackTrendDirection[] = ['up', 'down', 'flat']
const ENGINE_STATES: readonly WhackEngineState[] = ['idle', 'connecting', 'connected', 'error']
const CALIBRATION_STATUSES: readonly WhackCalibrationStatus[] = ['running', 'computing', 'done', 'failed']
const TRANSPORTS = ['usb', 'tcp'] as const

export const ROLE_LABELS: Record<WhackClassRole, string> = {
  mole: '小怪：要点',
  boss: '大怪：要点',
  skip: '不能点',
  kill_self: '小怪特效：打掉',
  kill_other: '小怪特效：被抢',
  boss_hit: '大怪特效：被打倒',
  boss_reward: '大怪特效：奖励',
  boss_stolen: '大怪特效：被抢',
  bonus: '随机奖励、奖励结算：暂停点击',
  ignore: '不参与',
}

export const RESULT_LABELS: Record<WhackResult, string> = {
  killed: '打掉',
  stolen: '被抢',
  escaped: '超时',
  uncertain: '不确定',
}

/** A killed one is 打掉 or 被抢 by the effect that said so (old records without one count as 打掉). */
export function resultOf(outcome: WhackOutcome, effectRole: WhackEffectRole | null): WhackResult {
  if (outcome !== 'killed') return outcome
  return effectRole === 'kill_other' ? 'stolen' : 'killed'
}

export const HOLE_STATE_LABELS: Record<WhackHoleState, string> = {
  empty: '空',
  confirmed: '确认出现',
  hitting: '打击中',
  beaten: '已打倒',
  ended: '等判定',
  cooldown: '冷却',
}

export const EFFECT_FILTER_LABELS: Record<WhackEffectFilter, string> = {
  all: '打掉和被抢都算',
  kill_self: '只算打掉',
  kill_other: '只算被抢',
}

export const KIND_LABELS: Record<WhackKind, string> = {
  small: '小怪',
  boss: '大怪',
}

export const KEYFRAME_MODE_LABELS: Record<WhackKeyframeMode, string> = {
  all: '每只都存',
  uncertain: '只存不确定的',
  none: '不存',
}

/** Why a mole is uncertain (not counted). */
export const REASON_LABELS: Record<string, string> = {
  frame_gap: '画面中断',
  scene_change: '多个洞同时清空（换场景），没再回来',
  contested_effect: '击杀特效分不清是谁的',
  type_unclear: '类型投票不明确',
  no_clicks: '没点过却被打掉',
  tap_failed: '有点击没发出去',
  tap_blocked: '有一下点在奖励画面上，可能没点到',
  max_clicks: '点满上限、停手之后才被打掉，要几下说不准',
  started_midway: '开始时（或动作换了场景回来时）已经在场',
  stopped: '停止时还在场',
  vanished_early: '没到出场时长就不见了，也没看到击杀特效',
  hidden: '画面被挡住时不见了（或击杀特效可能被挡住），分不清打掉还是超时',
  reward_block: '大怪奖励出现时还在场（旧记录）',
  boss_unresolved: '大怪打倒后没等到奖励，也没有被抢的迹象',
  stood_up: '大怪判为打倒后又站了起来（误读，或同类大怪紧接着出现）',
  left: '执行要重新计数的动作（如换房间）时还在场或在等结果',
}

export function reasonLabel(reason: string | null): string {
  if (!reason) return ''
  return REASON_LABELS[reason] ?? reason
}

/**
 * 「不确定的画面」可以选的原因，按页面上列出的顺序，和后端 config.UNCERTAIN_REASONS 一样：可能是模型漏认、认错
 * 造成的那四种在最前面（默认只选它们）。只有旧记录才有的 reward_block 不在里面。
 */
export const UNCERTAIN_REASONS: readonly WhackUncertainReason[] = [
  'vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved', 'contested_effect', 'no_clicks', 'hidden',
  'scene_change', 'frame_gap', 'max_clicks', 'tap_failed', 'tap_blocked', 'started_midway', 'stopped', 'left',
]

/** 选了的原因，按 UNCERTAIN_REASONS 的顺序、不重复；不认识的不要。 */
export function uncertainReasonsOf(reasons: Iterable<unknown>): WhackUncertainReason[] {
  const picked = new Set(reasons)
  return UNCERTAIN_REASONS.filter(reason => picked.has(reason))
}

/** 低置信度截图不看的类型：按给的顺序、不重复；不是名字的（空的、不是字符串的）不要。 */
export function lowconfSkipOf(names: Iterable<unknown>): string[] {
  const kept = new Set<string>()
  for (const name of names) if (typeof name === 'string' && name !== '') kept.add(name)
  return [...kept]
}

/** 被抢却没有证据类别的：奖励页挡住棋盘时不见了，出场时长又没到（奖励页期间我们点不了，是别人打掉的）。 */
export const STOLEN_UNSEEN = '奖励页期间不见了，没到出场时长'

/** 结果凭的是什么：它的特效；没有特效的被抢是它在奖励页期间不见了。 */
export function evidenceNote(result: WhackResult, effectClass: string | null): string {
  if (effectClass) return `特效：${effectClass}`
  return result === 'stolen' ? STOLEN_UNSEEN : ''
}

/** 倍数只写数字，最多一位小数：「120」「57.6」「2」「1,260」。 */
export function payoutText(payout: number): string {
  return payout.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
}

/** 白熊、龙龟：奖励后面没有结算页，赢了多少写在之后头像旁的小牌子（「白熊龙龟结算」）上。和后端的 NO_SETTLEMENT 一致。 */
export const PLAIN_BOSSES: readonly string[] = ['白熊', '龙龟']

/** 最近判定和每一只里的一只：它的倍数写什么、从哪来，看这几项。 */
export interface WhackPaid {
  /** 洞（小怪）从 0 起；大怪的位置是负数。 */
  slot: number
  /** 类别名：白熊、龙龟赢了多少写在头像旁的牌子上，不在结算页上。 */
  className?: string | null
  result: WhackResult
  reward: number | null
  rewardStake: number | null
  payout: number | null
}

/** 表格里「倍数」一格：有倍数写数字；我们打掉的、倍数却没有（大怪的结算页还没读到）写「—」；别的空着。 */
export function payoutCell(entry: WhackPaid): string {
  if (entry.payout !== null) return payoutText(entry.payout)
  return entry.result === 'killed' ? '—' : ''
}

/**
 * 一只的倍数从哪来，给鼠标停留的提示和单只的详情用：小怪「小怪的倍数是固定的」；大怪「结算页上赢 12,000 ÷ 倍率 100」，
 * 白熊、龙龟「头像旁的牌子上赢 …」，没读那块牌子的按默认倍数记。我们打掉的、倍数却没有的，说缺了什么；别的为 ''。
 */
export function payoutSource(entry: WhackPaid): string {
  const { reward, rewardStake, payout } = entry
  if (entry.slot >= 0) {
    if (payout !== null) return '小怪的倍数是固定的'
    return entry.result === 'killed' ? '这一类没有固定的倍数' : ''
  }
  const where = entry.className && PLAIN_BOSSES.includes(entry.className) ? '头像旁的牌子上' : '结算页上'
  if (reward !== null) {
    const won = `${where}赢 ${reward.toLocaleString('zh-CN')}`
    if (payout !== null && rewardStake !== null) return `${won} ÷ 倍率 ${rewardStake.toLocaleString('zh-CN')}`
    return `${won}，倍率不知道，或者算出来的倍数不像话`
  }
  // 只有白熊、龙龟会这样：没读它头像旁的牌子（模型不认识「白熊龙龟结算」），按默认倍数记
  if (payout !== null) return '没读头像旁写着赢了多少的牌子（模型不认识「白熊龙龟结算」），按「参数 → 判定」里的默认倍数记'
  return entry.result === 'killed' ? `${where}赢了多少还没读到，或者没读出来` : ''
}

/** 随机奖励（钥匙）的类别名：钥匙飞过，接着是宝库开奖，最后是写着开出多少的「奖励结算」。 */
export const KEY_CLASS = '钥匙奖励'

/** 一次随机奖励（钥匙）：它来的时刻、那时的倍率，和宝库开出了多少。 */
export interface WhackBonus {
  id: number | null
  sessionId: number
  className: string
  at: string
  /** 那时的倍率：最后一下点击的（钥匙是一下攻击带来的）；没读到时为 null。 */
  stake: number | null
  /** 宝库开出的金币，结算牌子上读到的；还没读到或没读出来时为 null。 */
  reward: number | null
  /** 倍数：reward ÷ stake。 */
  payout: number | null
}

/** 最近判定里一次随机奖励的「说明」：宝库开出多少 ÷ 那时的倍率；缺什么说什么。 */
export function bonusNote(bonus: WhackBonus): string {
  if (bonus.reward === null) return '宝库开出多少还没读到'
  const won = `宝库开出 ${bonus.reward.toLocaleString('zh-CN')}`
  return bonus.stake !== null ? `${won} ÷ 倍率 ${bonus.stake.toLocaleString('zh-CN')}` : `${won}，倍率没读到`
}

/** 它的「倍数」从哪来，给鼠标停留的提示用。 */
export function bonusSource(bonus: WhackBonus): string {
  if (bonus.reward === null) return '宝库开奖后结算牌子上开出多少还没读到，或者没读出来'
  if (bonus.payout === null) return `${bonusNote(bonus)}：算不出倍数`
  return `${bonusNote(bonus)}。规则里小奖 50 倍、大奖 100 倍，巨奖是奖池的一成`
}

/** The holes of a boss place as the page numbers them (from 1): 「1·4·5」. */
export function regionHoles(holes: readonly number[]): string {
  return holes.map(hole => hole + 1).join('·')
}

/**
 * 「3 号洞」 for a hole; a boss place by the holes it covers (「大怪 1·4·5」), looked up in `regions` and then in
 * the default places; 「大怪」 for the one boss slot of holes without places；龙头的槽位写「龙头」。
 */
export function slotLabel(slot: number, regions: readonly WhackRegion[] = DEFAULT_REGIONS): string {
  if (slot >= 0) return `${slot + 1} 号洞`
  if (slot === DRAGON_SLOT) return '龙头'
  const holes = regions.find(region => region.slot === slot)?.holes
    ?? DEFAULT_REGIONS.find(region => region.slot === slot)?.holes
  return holes && holes.length > 0 ? `大怪 ${regionHoles(holes)}` : '大怪'
}

// --- status ---

export interface WhackFrameSize {
  width: number
  height: number
}

export interface WhackDeviceInfo {
  serial: string | null
  name: string | null
  label: string | null
  width: number | null
  height: number | null
  fps: number | null
  frames: number | null
  decodeErrors: number | null
  serverVersion: string | null
  serverSource: string | null
}

export interface WhackModelInfo {
  name: string
  device: string
  classes: number
}

export interface WhackLoopInfo {
  fps: number
  detectMs: number
  frameAgeMs: number
  frames: number
  taps: number
  tapErrors: number
  pending: number
  orphanEffects: number
}

export interface WhackSession {
  id: number
  startedAt: string
  endedAt: string | null
  elapsedS: number
  taps: number
  /** 打掉 */
  killed: number
  /** 被抢 */
  stolen: number
  /** 超时 */
  escaped: number
  uncertain: number
  /**
   * 击打数：点在大怪上实际扣了钱的下数（扣的钱 ÷ 倍率，后端按余额对出来；对不出来的、刚点出去还在等余额的按扣了钱
   * 算）。只算大怪，龙头、小怪不算
   */
  bossTaps: number
  /** 点在大怪上发出去的下数；旧后端不报，为 null（那时 bossTaps 就是发出去的下数） */
  bossSent: number | null
  /** bossTaps 里从余额上对不出来、按发出去算的下数 */
  bossUnread: number
  /** 我们打掉的大怪（奖励是我们的，记成不确定的也算；龙头不算） */
  bossKills: number
  /** 其中读到了倍数的 */
  bossPaid: number
  /** 它们的倍数之和：减去 bossTaps 是大怪赚了多少个倍率（bossNet） */
  bossPayout: number
  /** 本金：开始点击后第一次读到的余额；还没读到（旧后端也是）为 null */
  balanceStart: number | null
  /** 点击期间最近读到的余额，停止后是停止时的；还没读到为 null */
  balance: number | null
  /**
   * 这个号今天（北京时间）的起点：当日赚、亏多少就停和它比。同一个号今天更早打过，就是今天最早那一场开头的余额；
   * 点着点着过了零点，换成那时的余额；还没读到（旧后端也是）为 null
   */
  dayStart: number | null
  /** dayStart 是今天哪一场开头的余额；null：就是这一场的 */
  dayFirst: number | null
  /** dayStart 是零点那一刻的余额 */
  dayMidnight: boolean
}

/** 大怪赚了多少个倍率：读到的倍数之和减去击打数（「参数 → 点击 → 自动停止」比的就是它）。 */
export function bossNet(session: WhackSession): number {
  return session.bossPayout - session.bossTaps
}

/**
 * 点在大怪上、游戏没收钱的下数：发出去的减去击打数（大怪刚被打倒、超时退场时还在点的那些）。旧后端不报发出去的
 * 下数，为 null。
 */
export function bossFree(session: WhackSession): number | null {
  return session.bossSent === null ? null : Math.max(0, session.bossSent - session.bossTaps)
}

/** 「+1,234」「−35」「0」：赚了（亏了）多少个倍率，取整，带正负号（真正的减号）。 */
export function signedWhole(value: number): string {
  const whole = Math.round(value)
  if (whole === 0) return '0'
  return `${whole < 0 ? '−' : '+'}${Math.abs(whole).toLocaleString('zh-CN')}`
}

/** 余额比本金多（负数：少）了多少金币；本金或余额还没读到时为 null。 */
export function sessionGain(session: WhackSession): number | null {
  return session.balanceStart === null || session.balance === null ? null : session.balance - session.balanceStart
}

/** 这个号今天净赚（负数：净亏）了多少金币：余额比今天的起点多了多少；起点或余额还没读到时为 null。 */
export function dayGain(session: WhackSession): number | null {
  return session.dayStart === null || session.balance === null ? null : session.balance - session.dayStart
}

/**
 * 这个号今天的起点和净盈亏，几个字：「今天起点 3.02亿（接第 208 场） · 今天 −1200万 · 离当日亏损线 1.86亿」。
 * 起点就是这一场的本金、又没设当日的两条时不用说，为空；lossWan：设的当日亏损（万），0：没设。
 */
export function dayText(session: WhackSession, lossWan: number, gainWan = 0): string {
  const start = session.dayStart
  const gain = dayGain(session)
  if (start === null || gain === null) return ''
  const own = session.dayFirst === null && !session.dayMidnight
  if (own && lossWan <= 0 && gainWan <= 0) return ''
  const from = session.dayMidnight
    ? (session.dayFirst === null ? '零点时的余额' : `第 ${session.dayFirst} 场零点时的余额`)
    : session.dayFirst === null ? '' : `接第 ${session.dayFirst} 场`
  const parts = [`今天起点 ${moneyText(start)}${from ? `（${from}）` : ''}`]
  if (!own) parts.push(`今天 ${gain === 0 ? '持平' : moneyText(gain, true)}`)
  if (lossWan > 0) {
    const room = gain + lossWan * 10_000
    parts.push(room > 0 ? `离当日亏损线 ${moneyText(room)}` : '到了当日亏损线')
  }
  return parts.join(' · ')
}

/**
 * 金币，照游戏的写法：「1.0345亿」「767.76万」「8,500」，取整到金币。负数带真正的减号；signed 时正数带「+」，
 * 0 什么都不带。
 */
export function moneyText(coins: number, signed = false): string {
  const value = Math.abs(Math.round(coins))
  const sign = value === 0 ? '' : coins < 0 ? '−' : signed ? '+' : ''
  const trim = (text: string) => text.replace(/\.?0+$/, '')
  if (value >= 100_000_000) return `${sign}${trim((value / 100_000_000).toFixed(4))}亿`
  if (value >= 10_000) return `${sign}${trim((value / 10_000).toFixed(2))}万`
  return `${sign}${value.toLocaleString('zh-CN')}`
}

/** 现在设的另外几种自动停止（「参数 → 点击 → 自动停止」）；0：不用那一种。 */
export interface WhackAutoStop {
  /** 点击满这么多分钟 */
  minutes: number
  /** 余额比本金多出这么多万 */
  gainWan: number
  /** 余额比本金多出本金的这么多 % */
  gainPct: number
  /** 余额比本金少了这么多万 */
  lossWan: number
  /** 余额比本金少了本金的这么多 % */
  lossPct: number
  /** 余额比这个号今天的起点多出这么多万 */
  dayGainWan: number
  /** 这个号今天的净亏再点一下就到这么多万 */
  dayLossWan: number
}

export const NO_AUTO_STOP: WhackAutoStop = {
  minutes: 0, gainWan: 0, gainPct: 0, lossWan: 0, lossPct: 0, dayGainWan: 0, dayLossWan: 0,
}

/** 设了的按余额自动停，几个字：「赚 100万或 20%、亏 30%、当日赚 3,500万、当日亏 19,800万 自动停」；都没设为空。 */
export function balanceStopText(stop: WhackAutoStop): string {
  const wanText = (wan: number) => `${wan.toLocaleString('zh-CN')}万`
  const either = (wan: number, pct: number) =>
    [wan > 0 ? wanText(wan) : '', pct > 0 ? `${pct}%` : ''].filter(Boolean).join('或 ')
  const parts: string[] = []
  const gain = either(stop.gainWan, stop.gainPct)
  const loss = either(stop.lossWan, stop.lossPct)
  if (gain) parts.push(`赚 ${gain}`)
  if (loss) parts.push(`亏 ${loss}`)
  if (stop.dayGainWan > 0) parts.push(`当日赚 ${wanText(stop.dayGainWan)}`)
  if (stop.dayLossWan > 0) parts.push(`当日亏 ${wanText(stop.dayLossWan)}`)
  return parts.length > 0 ? `${parts.join('、')} 自动停` : ''
}

export interface WhackSlot {
  /** A hole from 0; a boss place -2, -3 …; -1 every boss when there are no places；DRAGON_SLOT：龙头。 */
  slot: number
  /** A hole: itself; a boss place: the holes it covers；龙头的槽位：空。 */
  holes: readonly number[]
  state: WhackHoleState
  className: string | null
  clicks: number
  confidence: number | null
  lastOutcome: WhackOutcome | null
  lastEffectRole: WhackEffectRole | null
  /** lastOutcome told apart into 打掉 / 被抢. */
  lastResult: WhackResult | null
  lastClassName: string | null
  lastClicks: number | null
}

export interface WhackRecent {
  id: number | null
  sessionId: number
  slot: number
  className: string | null
  outcome: WhackOutcome
  effectRole: WhackEffectRole | null
  result: WhackResult
  reason: string | null
  clicks: number
  effectClass: string | null
  at: string
  /** 我们打掉的大怪：牌子上读到的赢得的金币（结算页上的，白熊、龙龟头像旁的）；还没读到、或读不到时为 null。 */
  reward: number | null
  /** 打倒它时的倍率。 */
  rewardStake: number | null
  /** 倍数：reward ÷ rewardStake；白熊、龙龟的牌子读不到时按默认倍数；我们打掉的小怪是它固定的倍数。 */
  payout: number | null
}

/** What the board is drawn from: where each hole is (fractions of the frame; the index is the hole) and the boss places. */
export interface WhackLayout {
  points: readonly WhackHolePoint[]
  regions: readonly WhackRegion[]
}

export interface WhackCalibration {
  status: WhackCalibrationStatus
  seconds: number
  elapsedS: number
  frames: number
  samples: number
  holes: number | null
  error: string | null
}

/** 保留数据: the last seconds of the screen in memory, ready to be saved as a video. */
export interface WhackClip {
  frames: number
  /** The time the frames cover. */
  seconds: number
  bytes: number
  /** The settings: at most this many seconds, this many frames of each. */
  keepSeconds: number
  fps: number
}

/** 低置信度截图 of the latest session that kept any (the one under way, else the one before). */
export interface WhackLowconf {
  /** null: none kept since the backend started. */
  sessionId: number | null
  saved: number
  /** As many as a session may keep: no more of it. */
  full: boolean
  videoKey: string | null
  videoName: string | null
  /** Picked but not written: the disk too slow, or no save directory. */
  dropped: number
  /** Why the latest one was not written; cleared by the next one that is. */
  error: string | null
}

export interface WhackStatus {
  state: WhackEngineState
  error: string | null
  notice: string | null
  device: WhackDeviceInfo | null
  model: WhackModelInfo | null
  loop: WhackLoopInfo | null
  frame: WhackFrameSize | null
  holesMatch: boolean | null
  session: WhackSession | null
  lastSession: WhackSession | null
  slots: readonly WhackSlot[]
  /** A reward (a boss's, or a bonus such as the key) is on the screen: it takes no taps, so none are sent. */
  rewardShowing: boolean
  /** 我们点过的大怪被打倒了，它的奖励还没出来（也还没判定被抢）：这期间不点。 */
  rewardDue: boolean
  layout: WhackLayout | null
  /** 最近判定的动物，最新的在前：小怪、大怪各最多 30 只。 */
  recent: readonly WhackRecent[]
  /** 最近的随机奖励（钥匙），最新的在前；旧后端没有：[]。 */
  bonuses: readonly WhackBonus[]
  calibration: WhackCalibration | null
  /** null from a backend that keeps nothing in memory. */
  clip: WhackClip | null
  /** null from a backend that keeps no 低置信度截图. */
  lowconf: WhackLowconf | null
  /** The flow ordered or running: no mole is tapped meanwhile. */
  flow: WhackFlowRun | null
  /** The flows run lately, newest first. */
  flowRuns: readonly WhackFlowLog[]
  /** 每个触发条件现在的情况（条件满不满足、冷却还剩多久），顺序和触发条件的列表相同 */
  triggers: readonly WhackTriggerState[]
  /** 倍率: the game's stake and what 自动倍率 makes of it; null from a backend that does not read it. */
  stake: WhackStake | null
  /** 现在设的自动停止：大怪的「倍数 − 击打数」达到这个数就停止点击；0（旧后端也是）：不自动停。 */
  stopProfit: number
  /** 现在设的另外几种自动停止；旧后端都是 0 */
  autoStop: WhackAutoStop
  storeError: string | null
}

/** null or undefined → null; anything else must pass `read`, else the whole body is rejected. */
function optional<T>(value: unknown, read: (value: unknown) => T | null): T | null | undefined {
  if (value === null || value === undefined) return null
  const mapped = read(value)
  return mapped === null ? undefined : mapped
}

/** A list where every entry must map. */
export function listOf<T>(value: unknown, read: (value: unknown) => T | null): T[] | null {
  if (!Array.isArray(value)) return null
  const list: T[] = []
  for (const entry of value) {
    const mapped = read(entry)
    if (mapped === null) return null
    list.push(mapped)
  }
  return list
}

function asInteger(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function toFrameSize(value: unknown): WhackFrameSize | null {
  const body = untrusted<WhackFrameSizeWire>(value)
  const width = asCount(body?.width)
  const height = asCount(body?.height)
  if (width === null || height === null || width === 0 || height === 0) return null
  return { width, height }
}

function toDeviceInfo(value: unknown): WhackDeviceInfo | null {
  const body = untrusted<WhackDeviceInfoWire>(value)
  if (!body) return null
  return {
    serial: asText(body.serial),
    name: asText(body.name),
    label: asText(body.label),
    width: asCount(body.width),
    height: asCount(body.height),
    fps: asFiniteNumber(body.fps),
    frames: asCount(body.frames),
    decodeErrors: asCount(body.decode_errors),
    serverVersion: asText(body.server_version),
    serverSource: asText(body.server_source),
  }
}

function toModelInfo(value: unknown): WhackModelInfo | null {
  const body = untrusted<WhackModelInfoWire>(value)
  const name = asText(body?.name)
  const device = asText(body?.device)
  const classes = asCount(body?.classes)
  if (!name || !device || classes === null) return null
  return { name, device, classes }
}

function toLoopInfo(value: unknown): WhackLoopInfo | null {
  const body = untrusted<WhackLoopInfoWire>(value)
  const fps = asFiniteNumber(body?.fps)
  const detectMs = asFiniteNumber(body?.detect_ms)
  const frameAgeMs = asFiniteNumber(body?.frame_age_ms)
  const frames = asCount(body?.frames)
  const taps = asCount(body?.taps)
  const tapErrors = asCount(body?.tap_errors)
  const pending = asCount(body?.pending)
  const orphanEffects = asCount(body?.orphan_effects)
  if (
    fps === null || detectMs === null || frameAgeMs === null || frames === null || taps === null
    || tapErrors === null || pending === null || orphanEffects === null
  ) {
    return null
  }
  return { fps, detectMs, frameAgeMs, frames, taps, tapErrors, pending, orphanEffects }
}

function toSession(value: unknown): WhackSession | null {
  const body = untrusted<WhackSessionWire>(value)
  const id = asCount(body?.id)
  const startedAt = asText(body?.started_at)
  const elapsedS = asFiniteNumber(body?.elapsed_s)
  const taps = asCount(body?.taps)
  const killed = asCount(body?.killed)
  const stolen = asCount(body?.stolen)
  const escaped = asCount(body?.escaped)
  const uncertain = asCount(body?.uncertain)
  if (
    !body || id === null || !startedAt || elapsedS === null || taps === null || killed === null || stolen === null
    || escaped === null || uncertain === null
  ) {
    return null
  }
  // 大怪的那几个数旧后端没有：当 0
  const bossTaps = asCount(body.boss_taps) ?? 0
  const bossSent = asCount(body.boss_sent)
  const bossUnread = asCount(body.boss_unread) ?? 0
  const bossKills = asCount(body.boss_kills) ?? 0
  const bossPaid = asCount(body.boss_paid) ?? 0
  const bossPayout = asFiniteNumber(body.boss_payout) ?? 0
  return {
    id, startedAt, endedAt: asText(body.ended_at), elapsedS, taps, killed, stolen, escaped, uncertain,
    bossTaps, bossSent, bossUnread, bossKills, bossPaid, bossPayout,
    balanceStart: asCount(body.balance_start), balance: asCount(body.balance),
    dayStart: asCount(body.day_start), dayFirst: asCount(body.day_first), dayMidnight: body.day_midnight === true,
  }
}

function toSlot(value: unknown): WhackSlot | null {
  const body = untrusted<WhackSlotWire>(value)
  const slot = asInteger(body?.slot)
  const state = asOneOf(body?.state, HOLE_STATES)
  const clicks = asCount(body?.clicks)
  if (!body || slot === null || !state || clicks === null) return null
  const holes = body.holes === undefined ? (slot >= 0 ? [slot] : []) : listOf(body.holes, asCount)
  const lastOutcome = optional(body.last_outcome, entry => asOneOf(entry, OUTCOMES))
  if (!holes || lastOutcome === undefined) return null
  const lastEffectRole = asOneOf(body.last_effect_role, EFFECT_ROLES)
  return {
    slot, holes, state, clicks, lastOutcome, lastEffectRole,
    lastResult: lastOutcome ? resultOf(lastOutcome, lastEffectRole) : null,
    className: asText(body.class_name),
    confidence: asFiniteNumber(body.confidence),
    lastClassName: asText(body.last_class_name),
    lastClicks: asCount(body.last_clicks),
  }
}

function toRecent(value: unknown): WhackRecent | null {
  const body = untrusted<WhackRecentWire>(value)
  const sessionId = asCount(body?.session_id)
  const slot = asInteger(body?.slot)
  const outcome = asOneOf(body?.outcome, OUTCOMES)
  const clicks = asCount(body?.clicks)
  const at = asText(body?.at)
  if (!body || sessionId === null || slot === null || !outcome || clicks === null || !at) return null
  const effectRole = asOneOf(body.effect_role, EFFECT_ROLES)
  return {
    id: asCount(body.id), sessionId, slot, outcome, effectRole, clicks, at,
    result: resultOf(outcome, effectRole),
    className: asText(body.class_name),
    reason: asText(body.reason),
    effectClass: asText(body.effect_class),
    reward: asCount(body.reward),
    rewardStake: asCount(body.reward_stake),
    payout: asFiniteNumber(body.payout),
  }
}

function toBonus(value: unknown): WhackBonus | null {
  const body = untrusted<WhackBonusWire>(value)
  const sessionId = asCount(body?.session_id)
  const className = asText(body?.class_name)
  const at = asText(body?.at)
  if (!body || sessionId === null || !className || !at) return null
  return {
    id: asCount(body.id), sessionId, className, at,
    stake: asCount(body.stake),
    reward: asCount(body.reward),
    payout: asFiniteNumber(body.payout),
  }
}

function toRegion(value: unknown): WhackRegion | null {
  const body = untrusted<WhackRegionWire>(value)
  const slot = asInteger(body?.slot)
  const holes = listOf(body?.holes, asCount)
  if (slot === null || slot >= 0 || !holes) return null
  return { slot, holes }
}

function toLayout(value: unknown): WhackLayout | null {
  const body = untrusted<WhackLayoutWire>(value)
  const points = listOf(body?.points, toHolePoint)
  const regions = listOf(body?.regions, toRegion)
  if (!points || !regions) return null
  return { points, regions }
}

function toCalibration(value: unknown): WhackCalibration | null {
  const body = untrusted<WhackCalibrationWire>(value)
  const status = asOneOf(body?.status, CALIBRATION_STATUSES)
  const seconds = asFiniteNumber(body?.seconds)
  const elapsedS = asFiniteNumber(body?.elapsed_s)
  const frames = asCount(body?.frames)
  const samples = asCount(body?.samples)
  if (!body || !status || seconds === null || elapsedS === null || frames === null || samples === null) return null
  return { status, seconds, elapsedS, frames, samples, holes: asCount(body.holes), error: asText(body.error) }
}

function toClip(value: unknown): WhackClip | null {
  const body = untrusted<WhackClipWire>(value)
  const frames = asCount(body?.frames)
  const seconds = asFiniteNumber(body?.seconds)
  const bytes = asCount(body?.bytes)
  const keepSeconds = asCount(body?.keep_seconds)
  const fps = asCount(body?.fps)
  if (frames === null || seconds === null || seconds < 0 || bytes === null || keepSeconds === null || fps === null) {
    return null
  }
  return { frames, seconds, bytes, keepSeconds, fps }
}

function toLowconf(value: unknown): WhackLowconf | null {
  const body = untrusted<WhackLowconfWire>(value)
  const saved = asCount(body?.saved)
  const dropped = asCount(body?.dropped)
  if (!body || saved === null || dropped === null || typeof body.full !== 'boolean') return null
  return {
    sessionId: asCount(body.session_id), saved, full: body.full, videoKey: asText(body.video_key),
    videoName: asText(body.video_name), dropped, error: asText(body.error),
  }
}

/** 保留数据 done: the frames in memory became this video of the save directory. */
export interface WhackKeptClip {
  videoKey: string
  videoName: string
  frames: number
  seconds: number
}

export function toWhackKeptClip(value: unknown): WhackKeptClip | null {
  const body = untrusted<WhackClipResponseWire>(value)
  const video = untrusted<VideoItemWire>(body?.video)
  const videoKey = asText(video?.key)
  const frames = asCount(body?.frames)
  const seconds = asFiniteNumber(body?.seconds)
  if (!videoKey || frames === null || seconds === null) return null
  return { videoKey, videoName: asText(video?.name) ?? videoKey, frames, seconds }
}

export function toWhackStatus(value: unknown): WhackStatus | null {
  const body = untrusted<WhackStatusWire>(value)
  const state = asOneOf(body?.state, ENGINE_STATES)
  const slots = listOf(body?.slots, toSlot)
  const recent = listOf(body?.recent, toRecent)
  if (!body || !state || !slots || !recent) return null
  const device = optional(body.device, toDeviceInfo)
  const model = optional(body.model, toModelInfo)
  const loop = optional(body.loop, toLoopInfo)
  const frame = optional(body.frame, toFrameSize)
  const session = optional(body.session, toSession)
  const lastSession = optional(body.last_session, toSession)
  const calibration = optional(body.calibration, toCalibration)
  const layout = optional(body.layout, toLayout)
  const clip = optional(body.clip, toClip)
  const lowconf = optional(body.lowconf, toLowconf)
  const flow = optional(body.flow, toFlowRun)
  const flowRuns = body.flow_runs === undefined ? [] : listOf(body.flow_runs, toFlowLog)  // [] from an older backend
  const triggers = body.triggers === undefined ? [] : listOf(body.triggers, toTriggerState)
  const bonuses = body.bonuses === undefined ? [] : listOf(body.bonuses, toBonus)  // 旧后端没有
  const stake = optional(body.stake, toStake)
  if (
    device === undefined || model === undefined || loop === undefined || frame === undefined
    || session === undefined || lastSession === undefined || calibration === undefined || layout === undefined
    || clip === undefined || lowconf === undefined || flow === undefined || !flowRuns || !triggers || !bonuses
    || stake === undefined
  ) {
    return null
  }
  return {
    state, device, model, loop, frame, session, lastSession, slots, recent, bonuses, calibration, layout, clip, lowconf,
    flow, flowRuns, triggers, stake,
    rewardShowing: body.reward_showing === true,
    rewardDue: body.reward_due === true,
    error: asText(body.error),
    notice: asText(body.notice),
    holesMatch: typeof body.holes_match === 'boolean' ? body.holes_match : null,
    stopProfit: asCount(body.stop_profit) ?? 0,
    autoStop: {
      minutes: asCount(body.stop_minutes) ?? 0, gainWan: asCount(body.stop_gain_wan) ?? 0,
      gainPct: asCount(body.stop_gain_pct) ?? 0, lossWan: asCount(body.stop_loss_wan) ?? 0,
      lossPct: asCount(body.stop_loss_pct) ?? 0, dayGainWan: asCount(body.day_gain_wan) ?? 0,
      dayLossWan: asCount(body.day_loss_wan) ?? 0,
    },
    storeError: asText(body.store_error),
  }
}

/** 低置信度截图 of the session under way; null while not tapping, or before it kept any. */
export function lowconfOfSession(status: WhackStatus): WhackLowconf | null {
  const lowconf = status.lowconf
  return lowconf && status.session && lowconf.sessionId === status.session.id ? lowconf : null
}

/** Connected or connecting: the page and the background pill keep watching. */
export function isWhackActive(status: WhackStatus | null | undefined): boolean {
  return status?.state === 'connecting' || status?.state === 'connected' || Boolean(status?.session)
}

/** Tapping right now. */
export function isWhackTapping(status: WhackStatus | null | undefined): boolean {
  return status?.state === 'connected' && Boolean(status.session)
}

export function deviceLabel(device: WhackDeviceInfo | null): string {
  if (!device) return '设备'
  return device.label ?? device.name ?? device.serial ?? '设备'
}

/** What the page title line says about the connection. */
export function statusTitle(status: WhackStatus): string {
  if (status.state === 'connecting') return '正在连接设备…'
  if (status.state === 'error') return '连接出错'
  if (status.state === 'idle') return '没有连接设备'
  if (status.calibration?.status === 'running') return '正在标定洞位…'
  if (status.session) return '正在点击'
  return '已连接，只检测不点击'
}

// --- devices ---

export interface WhackDeviceEntry {
  serial: string
  state: string
  transport: 'usb' | 'tcp'
  model: string | null
  product: string | null
}

export interface WhackDevices {
  adb: boolean
  adbError: string | null
  devices: readonly WhackDeviceEntry[]
  connectedSerial: string | null
  scrcpyServer: { version: string; source: string } | null
  scrcpyError: string | null
}

function toDeviceEntry(value: unknown): WhackDeviceEntry | null {
  const body = untrusted<WhackDeviceEntryWire>(value)
  const serial = asText(body?.serial)
  const state = asText(body?.state)
  const transport = asOneOf(body?.transport, TRANSPORTS)
  if (!body || !serial || !state || !transport) return null
  return { serial, state, transport, model: asText(body.model), product: asText(body.product) }
}

export function toWhackDevices(value: unknown): WhackDevices | null {
  const body = untrusted<WhackDevicesResponseWire>(value)
  const devices = listOf(body?.devices, toDeviceEntry)
  if (!body || typeof body.adb !== 'boolean' || !devices) return null
  const server = untrusted<WhackScrcpyServerWire>(body.scrcpy_server)
  const version = asText(server?.version)
  const source = asText(server?.source)
  return {
    adb: body.adb,
    adbError: asText(body.adb_error),
    devices,
    connectedSerial: asText(body.connected_serial),
    scrcpyServer: version && source ? { version, source } : null,
    scrcpyError: asText(body.scrcpy_error),
  }
}

/** Only a device in adb state 「device」 can be connected (not unauthorized / offline). */
export function isDeviceUsable(device: WhackDeviceEntry): boolean {
  return device.state === 'device'
}

export function deviceEntryLabel(device: WhackDeviceEntry): string {
  const name = device.model ?? device.product
  const transport = device.transport === 'usb' ? 'USB' : '网络'
  return name ? `${name}（${device.serial}，${transport}）` : `${device.serial}（${transport}）`
}

export function deviceStateLabel(state: string): string {
  if (state === 'device') return '可用'
  if (state === 'unauthorized') return '未授权：请在设备上允许 USB 调试'
  if (state === 'offline') return '离线'
  return state
}

// --- config ---

export interface WhackConfig {
  confidence: number
  effectConfidence: number
  tapIntervalMs: number
  holeIntervalMs: number
  pressMs: number
  maxClicksPerMole: number
  /** A boss takes many more taps than a small mole: a limit of its own. */
  maxClicksPerBoss: number
  /** 龙头（「龙」的横幅之后进场的那条龙）单独一个上限。 */
  maxClicksPerDragon: number
  /** 自动停止：本次点击里大怪的「倍数 − 击打数」达到这个数就停止点击；0：不自动停。 */
  stopProfit: number
  /** 自动停止：点击满这么多分钟；0：不按时间停。 */
  stopMinutes: number
  /** 自动停止：余额比本金多出这么多万；0：不用这一条。 */
  stopGainWan: number
  /** 自动停止：余额比本金多出本金的这么多 %；0：不用这一条。 */
  stopGainPct: number
  /** 自动停止：余额比本金少了这么多万；0：不用这一条。 */
  stopLossWan: number
  /** 自动停止：余额比本金少了本金的这么多 %；0：不用这一条。 */
  stopLossPct: number
  /** 自动停止：余额比这个号今天的起点多出这么多万；0：不用这一条。 */
  dayGainWan: number
  /** 自动停止：这个号今天的净亏再点一下就到这么多万；0：不用这一条。 */
  dayLossWan: number
  appearFrames: number
  appearMs: number
  vanishFrames: number
  vanishMs: number
  switchFrames: number
  switchMs: number
  cooldownMs: number
  effectWaitMs: number
  effectLeadMs: number
  effectMargin: number
  rewardWaitMs: number
  /** 白熊、龙龟的奖励后面没有结算页，赢了多少写在头像旁的「白熊龙龟结算」上；模型不认识这一类时，我们打掉的这两种按这个倍数记；0：不记。 */
  plainPayout: number
  /** Gone no earlier than this before its lifetime is up, and no kill effect: timed out. */
  lifeToleranceMs: number
  /** 「龙」（强敌来袭）出现后，场上的动物最多再停留这么久；本来剩得更少的照旧。 */
  dragonStayMs: number
  minVoteShare: number
  maxFrameGapMs: number
  staleFrameMs: number
  sceneChangeHoles: number
  sceneChangeMs: number
  keyframes: WhackKeyframeMode
  previewFps: number
  /** 保留数据: seconds of the screen kept in memory. */
  clipSeconds: number
  /** 保留数据: frames kept of each second. */
  clipFps: number
  /** 低置信度截图: while tapping, frames with a box of confidence lowconfMin up to below lowconfMax are kept. */
  lowconf: boolean
  lowconfMin: number
  lowconfMax: number
  /** At most one frame every this many seconds. */
  lowconfGapS: number
  /** At most this many frames of a session. */
  lowconfMaxFrames: number
  /**
   * 低置信度截图不看这些类型（类别名）：它们的框落在区间里不算拿不准，只有它们拿不准的画面不存，也不占间隔和张数的
   * 名额。现在的模型里没有的名字也留着（换了模型以后可能又有了）。
   */
  lowconfSkipClasses: readonly string[]
  /**
   * 不确定的画面：点击时，记成不确定、原因在 uncertainReasons 里的动物，它的原始画面（不带框）自动放进保存位置；
   * 和 keyframes 各管各的。
   */
  uncertainFrames: boolean
  /** 不确定的画面：每次点击最多放这么多张（点击时放的；「把记录里的放进来」不算在内）。 */
  uncertainMaxFrames: number
  /** 不确定的画面：只放这些原因的，按 UNCERTAIN_REASONS 的顺序；点击时和「把记录里的放进来」都按它。 */
  uncertainReasons: readonly WhackUncertainReason[]
  /** 自动倍率: while tapping, the stake is kept at stakeLow and raised to stakeBoss while alone with a boss up. */
  stakeAuto: boolean
  /** One of the game's stakes. */
  stakeLow: number
  /** One of the game's stakes, not below stakeLow. */
  stakeBoss: number
  /** 游戏的倍率之一：龙头在场时用它，不看桌上有没有别人；和 stakeLow 谁高谁低都行。 */
  stakeDragon: number
  /** The balance has to be this many times a stake for it to be played at. */
  stakeBankroll: number
  /** 追分：离「赚了就停」还差的金币够得上「倍率 × 这个数」的最高一档，就是独自打大怪时的倍率；0：不用。 */
  stakeChase: number
  stakeMethod: WhackStakeMethod
  classRoles: Readonly<Record<string, WhackClassRole>>
  /** By class name: how long an animal of it stays up when nobody knocks it out (ms); missing or 0: not known. */
  classLifeMs: Readonly<Record<string, number>>
  /** 按类别名：这类大怪从第一次被看到起等这么久（ms）才点它；没有或 0：一出来就点。 */
  classWaitMs: Readonly<Record<string, number>>
}

/** The numeric tunables, by their name in the page model: the numbers that are typed, not picked from a list. */
export type WhackNumberKey = Exclude<
  keyof WhackConfig,
  'keyframes' | 'lowconf' | 'classRoles' | 'classLifeMs' | 'classWaitMs' | 'stakeAuto' | 'stakeLow' | 'stakeBoss'
  | 'stakeDragon' | 'stakeMethod' | 'uncertainFrames' | 'uncertainReasons' | 'lowconfSkipClasses'
>

export interface WhackClass {
  id: number
  name: string
  role: WhackClassRole
  /** Its lifetime (ms); 0: not known. */
  lifeMs: number
}

export interface WhackConfigState {
  config: WhackConfig
  defaults: WhackConfig
  limits: Readonly<Partial<Record<WhackNumberKey, readonly [number, number]>>>
  classes: readonly WhackClass[]
}

/** Page name → wire name of every numeric tunable. */
export const NUMBER_KEYS: Readonly<Record<WhackNumberKey, keyof WhackConfigWire>> = {
  confidence: 'confidence',
  effectConfidence: 'effect_confidence',
  tapIntervalMs: 'tap_interval_ms',
  holeIntervalMs: 'hole_interval_ms',
  pressMs: 'press_ms',
  maxClicksPerMole: 'max_clicks_per_mole',
  maxClicksPerBoss: 'max_clicks_per_boss',
  maxClicksPerDragon: 'max_clicks_per_dragon',
  stopProfit: 'stop_profit',
  stopMinutes: 'stop_minutes',
  stopGainWan: 'stop_gain_wan',
  stopGainPct: 'stop_gain_pct',
  stopLossWan: 'stop_loss_wan',
  stopLossPct: 'stop_loss_pct',
  dayGainWan: 'day_gain_wan',
  dayLossWan: 'day_loss_wan',
  appearFrames: 'appear_frames',
  appearMs: 'appear_ms',
  vanishFrames: 'vanish_frames',
  vanishMs: 'vanish_ms',
  switchFrames: 'switch_frames',
  switchMs: 'switch_ms',
  cooldownMs: 'cooldown_ms',
  effectWaitMs: 'effect_wait_ms',
  effectLeadMs: 'effect_lead_ms',
  effectMargin: 'effect_margin',
  rewardWaitMs: 'reward_wait_ms',
  plainPayout: 'plain_payout',
  lifeToleranceMs: 'life_tolerance_ms',
  dragonStayMs: 'dragon_stay_ms',
  minVoteShare: 'min_vote_share',
  maxFrameGapMs: 'max_frame_gap_ms',
  staleFrameMs: 'stale_frame_ms',
  sceneChangeHoles: 'scene_change_holes',
  sceneChangeMs: 'scene_change_ms',
  previewFps: 'preview_fps',
  clipSeconds: 'clip_seconds',
  clipFps: 'clip_fps',
  lowconfMin: 'lowconf_min',
  lowconfMax: 'lowconf_max',
  lowconfGapS: 'lowconf_gap_s',
  lowconfMaxFrames: 'lowconf_max_frames',
  uncertainMaxFrames: 'uncertain_max_frames',
  stakeBankroll: 'stake_bankroll',
  stakeChase: 'stake_chase',
}

/** Fractions (0..1, shown with two decimals); the rest are whole numbers. */
export const FRACTION_KEYS: ReadonlySet<WhackNumberKey> = new Set<WhackNumberKey>([
  'confidence', 'effectConfidence', 'effectMargin', 'minVoteShare', 'lowconfMin', 'lowconfMax',
])

function toClassRoles(value: unknown): Record<string, WhackClassRole> | null {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return null
  const roles: Record<string, WhackClassRole> = {}
  for (const [name, role] of Object.entries(value)) {
    const mapped = asOneOf(role, CLASS_ROLES)
    if (!mapped || !name.trim()) return null
    roles[name] = mapped
  }
  return roles
}

/** The longest lifetime the backend takes (ms). */
export const MAX_LIFETIME_MS = 600_000
/** 后端收的最长的「大怪出来后先等」（ms）。 */
export const MAX_BOSS_WAIT_MS = 30_000

/** 按类别名的毫秒数（出场时长、出来后先等）；不是这样一张表时为 null。 */
function toMsByClass(value: unknown): Record<string, number> | null {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return null
  const out: Record<string, number> = {}
  for (const [name, entry] of Object.entries(value)) {
    const ms = asCount(entry)
    if (ms === null || !name.trim()) return null
    out[name] = ms
  }
  return out
}

/** A lifetime as typed on the page: seconds (「10.6」); empty for one not known. */
export function lifetimeText(ms: number): string {
  return ms > 0 ? String(ms / 1000) : ''
}

/** 按秒填的一段时间换成毫秒：空着是 0；不是数、小于 0 或超过 maxMs 时为 null。 */
function parseSeconds(text: string, maxMs: number): number | null {
  const trimmed = text.trim()
  if (trimmed === '') return 0
  const seconds = Number(trimmed)
  if (!Number.isFinite(seconds) || seconds < 0) return null
  const ms = Math.round(seconds * 1000)
  return ms <= maxMs ? ms : null
}

/** Milliseconds of a lifetime typed in seconds: empty is 0 (not known); null when it is not one. */
export function parseLifetime(text: string): number | null {
  return parseSeconds(text, MAX_LIFETIME_MS)
}

/** 「出来后先等」在页面上的写法：秒（「1.5」）；不等的空着。 */
export function waitText(ms: number): string {
  return lifetimeText(ms)
}

/** 按秒填的「出来后先等」换成毫秒：空着是 0（一出来就点）；不是能用的时间时为 null。 */
export function parseWait(text: string): number | null {
  return parseSeconds(text, MAX_BOSS_WAIT_MS)
}

export function toWhackConfig(value: unknown): WhackConfig | null {
  const body = untrusted<WhackConfigWire>(value)
  const keyframes = asOneOf(body?.keyframes, KEYFRAME_MODES)
  const classRoles = toClassRoles(body?.class_roles)
  const classLifeMs = toMsByClass(body?.class_life_ms)
  const classWaitMs = toMsByClass(body?.class_wait_ms)
  const stakeLow = asGameStake(body?.stake_low)
  const stakeBoss = asGameStake(body?.stake_boss)
  const stakeDragon = asGameStake(body?.stake_dragon)
  const stakeMethod = asOneOf(body?.stake_method, STAKE_METHODS)
  if (
    !body || !keyframes || !classRoles || !classLifeMs || !classWaitMs || typeof body.lowconf !== 'boolean'
    || typeof body.stake_auto !== 'boolean' || stakeLow === null || stakeBoss === null || stakeDragon === null
    || !stakeMethod || typeof body.uncertain_frames !== 'boolean' || !Array.isArray(body.uncertain_reasons)
    || !Array.isArray(body.lowconf_skip_classes)
  ) {
    return null
  }
  const numbers: Partial<Record<WhackNumberKey, number>> = {}
  for (const [key, wireKey] of Object.entries(NUMBER_KEYS) as [WhackNumberKey, keyof WhackConfigWire][]) {
    const number = asFiniteNumber(body[wireKey])
    if (number === null) return null
    numbers[key] = number
  }
  return {
    ...(numbers as Record<WhackNumberKey, number>), keyframes, lowconf: body.lowconf,
    lowconfSkipClasses: lowconfSkipOf(body.lowconf_skip_classes), classRoles, classLifeMs,
    classWaitMs, stakeAuto: body.stake_auto, stakeLow, stakeBoss, stakeDragon, stakeMethod,
    // 不认识的原因（比这个页面新的后端才有的）不要：页面上列不出来
    uncertainFrames: body.uncertain_frames, uncertainReasons: uncertainReasonsOf(body.uncertain_reasons),
  }
}

function toLimits(value: unknown): WhackConfigState['limits'] | null {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return null
  const wire = value as Record<string, unknown>
  const limits: Partial<Record<WhackNumberKey, readonly [number, number]>> = {}
  for (const [key, wireKey] of Object.entries(NUMBER_KEYS) as [WhackNumberKey, string][]) {
    const pair = wire[wireKey]
    if (!Array.isArray(pair) || pair.length !== 2) continue
    const low = asFiniteNumber(pair[0])
    const high = asFiniteNumber(pair[1])
    if (low !== null && high !== null && low <= high) limits[key] = [low, high]
  }
  return limits
}

function toClass(value: unknown): WhackClass | null {
  const body = untrusted<WhackClassWire>(value)
  const id = asCount(body?.id)
  const name = asText(body?.name)
  const role = asOneOf(body?.role, CLASS_ROLES)
  if (id === null || !name || !role) return null
  return { id, name, role, lifeMs: asCount(body?.life_ms) ?? 0 }
}

export function toWhackConfigState(value: unknown): WhackConfigState | null {
  const body = untrusted<WhackConfigResponseWire>(value)
  const config = toWhackConfig(body?.config)
  const defaults = toWhackConfig(body?.defaults)
  const limits = toLimits(body?.limits)
  const classes = listOf(body?.classes, toClass)
  if (!config || !defaults || !limits || !classes) return null
  return { config, defaults, limits, classes }
}

/** The wire body for PUT /api/whack/config: only the keys in `patch`. */
export function toConfigPatch(patch: Partial<WhackConfig>): WhackConfigPatchWire {
  const body: WhackConfigPatchWire = {}
  for (const [key, wireKey] of Object.entries(NUMBER_KEYS) as [WhackNumberKey, keyof WhackConfigWire][]) {
    const number = patch[key]
    if (number !== undefined) (body as Record<string, unknown>)[wireKey] = number
  }
  if (patch.keyframes !== undefined) body.keyframes = patch.keyframes
  if (patch.lowconf !== undefined) body.lowconf = patch.lowconf
  if (patch.lowconfSkipClasses !== undefined) body.lowconf_skip_classes = lowconfSkipOf(patch.lowconfSkipClasses)
  if (patch.stakeAuto !== undefined) body.stake_auto = patch.stakeAuto
  if (patch.stakeLow !== undefined) body.stake_low = patch.stakeLow as WhackStakeValueWire
  if (patch.stakeBoss !== undefined) body.stake_boss = patch.stakeBoss as WhackStakeValueWire
  if (patch.stakeDragon !== undefined) body.stake_dragon = patch.stakeDragon as WhackStakeValueWire
  if (patch.stakeMethod !== undefined) body.stake_method = patch.stakeMethod
  if (patch.classRoles !== undefined) body.class_roles = { ...patch.classRoles }
  if (patch.classLifeMs !== undefined) body.class_life_ms = { ...patch.classLifeMs }
  if (patch.classWaitMs !== undefined) body.class_wait_ms = { ...patch.classWaitMs }
  if (patch.uncertainFrames !== undefined) body.uncertain_frames = patch.uncertainFrames
  if (patch.uncertainReasons !== undefined) body.uncertain_reasons = uncertainReasonsOf(patch.uncertainReasons)
  return body
}

/** A whole or fractional number of the tunable, clamped to its limits; null when not a number. */
export function clampTunable(key: WhackNumberKey, value: number, state: WhackConfigState): number | null {
  if (!Number.isFinite(value)) return null
  const limits = state.limits[key]
  const rounded = FRACTION_KEYS.has(key) ? Math.round(value * 100) / 100 : Math.round(value)
  if (!limits) return rounded
  return Math.min(limits[1], Math.max(limits[0], rounded))
}

// --- holes ---

export interface WhackHolePoint {
  x: number
  y: number
}

export interface WhackHoles {
  frameWidth: number
  frameHeight: number
  /** In frame heights. */
  radius: number
  points: readonly WhackHolePoint[]
}

export interface WhackHolesState {
  holes: WhackHoles
  isDefault: boolean
  frame: WhackFrameSize | null
  matchesFrame: boolean | null
}

function toHolePoint(value: unknown): WhackHolePoint | null {
  const body = untrusted<WhackHolesWire['points'][number]>(value)
  const x = asFiniteNumber(body?.x)
  const y = asFiniteNumber(body?.y)
  if (x === null || y === null || x < 0 || x > 1 || y < 0 || y > 1) return null
  return { x, y }
}

export function toWhackHoles(value: unknown): WhackHoles | null {
  const body = untrusted<WhackHolesWire>(value)
  const frameWidth = asCount(body?.frame_width)
  const frameHeight = asCount(body?.frame_height)
  const radius = asFiniteNumber(body?.radius)
  const points = listOf(body?.points, toHolePoint)
  if (!frameWidth || !frameHeight || radius === null || radius <= 0 || !points || points.length === 0) return null
  return { frameWidth, frameHeight, radius, points }
}

export function toWhackHolesState(value: unknown): WhackHolesState | null {
  const body = untrusted<WhackHolesResponseWire>(value)
  const holes = toWhackHoles(body?.holes)
  if (!body || !holes || typeof body.is_default !== 'boolean') return null
  const frame = optional(body.frame, toFrameSize)
  if (frame === undefined) return null
  return {
    holes, frame, isDefault: body.is_default,
    matchesFrame: typeof body.matches_frame === 'boolean' ? body.matches_frame : null,
  }
}

export function toHolesBody(holes: WhackHoles): WhackHolesWire {
  const round = (value: number) => Math.round(Math.min(1, Math.max(0, value)) * 10000) / 10000
  return {
    frame_width: holes.frameWidth,
    frame_height: holes.frameHeight,
    radius: Math.round(holes.radius * 10000) / 10000,
    points: holes.points.map(point => ({ x: round(point.x), y: round(point.y) })),
  }
}

/** The hole positions moved onto another frame size: same fractions, the radius stays in frame heights. */
export function holesForFrame(holes: WhackHoles, frame: WhackFrameSize): WhackHoles {
  return { ...holes, frameWidth: frame.width, frameHeight: frame.height }
}

// --- records ---

export interface WhackHistogramBin {
  clicks: number
  count: number
}

/** How many taps the next one of a type will take, from its latest killed ones. */
export interface WhackForecast {
  /** Their median. */
  expected: number
  /** Their middle half. */
  low: number
  high: number
  /** Nine in ten of them took no more. */
  p90: number
  /** How many of them it reads (30 at most). */
  recent: number
  recentMean: number
  /** How many before them it compares them with; 0: none. */
  before: number
  beforeMean: number | null
  /** They took more taps than those before (up), fewer (down) or neither (flat); null: too few to tell. */
  trend: WhackTrendDirection | null
  pValue: number | null
}

/** Taps by what became of the animal they fell on. */
export type WhackTapSplit = Readonly<Record<WhackResult, number>>

export interface WhackClassStats {
  className: string
  kind: WhackKind
  /** Every tap on the type, whatever the outcome. */
  taps: number
  /** null: the backend did not say (an older one). */
  tapSplit: WhackTapSplit | null
  /** null: too few samples. */
  forecast: WhackForecast | null
  /** How long the samples were up, first seen to last seen: the median, in seconds. */
  killSeconds: number | null
  samples: number
  mode: number | null
  modeShare: number | null
  shareOfSamples: number | null
  mean: number | null
  median: number | null
  min: number | null
  max: number | null
  histogram: readonly WhackHistogramBin[]
  killed: number
  killSelf: number
  killOther: number
  escaped: number
  uncertain: number
  /** 我们打掉的这一类的倍数（小怪是固定的）；一只都没有（或后端没给）时为 null。 */
  payout: WhackPayoutStats | null
}

/**
 * 一类的倍数：大怪是牌子上赢得的金币 ÷ 打倒它时的倍率（白熊、龙龟读头像旁的「白熊龙龟结算」，模型不认识它时按默认倍数记）；
 * 小怪是固定的。有读出来的就只算读出来的。
 */
export interface WhackPayoutStats {
  /** 算进平均、中位数和范围的只数。 */
  samples: number
  /** 其中从牌子上读出来的只数；一只都没有时，算进来的全是按默认倍数记的（小怪全是）。 */
  read: number
  /** 按默认倍数记、因为这一类有读出来的而没算进来的只数（旧后端不给：0）。 */
  leftOut: number
  mean: number
  median: number
  min: number
  max: number
}

export interface WhackStatsSummary {
  /** Sessions with records in the range. */
  sessions: number
  /** How long tapping went on in them, in seconds. */
  seconds: number
  /** From first seen to our first tap on it: the median, in ms. */
  firstTapMs: number | null
}

export interface WhackStats {
  sessionId: number | null
  effect: WhackEffectFilter
  classes: readonly WhackClassStats[]
  totalSamples: number
  totalMoles: number
  reasons: readonly { reason: string; count: number }[]
  /** null: the backend did not say (an older one). */
  summary: WhackStatsSummary | null
}

function toForecast(value: unknown): WhackForecast | null {
  const body = untrusted<WhackForecastWire>(value)
  const expected = asFiniteNumber(body?.expected)
  const low = asFiniteNumber(body?.low)
  const high = asFiniteNumber(body?.high)
  const p90 = asFiniteNumber(body?.p90)
  const recent = asCount(body?.recent)
  const recentMean = asFiniteNumber(body?.recent_mean)
  if (!body || expected === null || low === null || high === null || p90 === null || !recent || recentMean === null) {
    return null
  }
  return {
    expected, low, high, p90, recent, recentMean,
    before: asCount(body.before) ?? 0,
    beforeMean: asFiniteNumber(body.before_mean),
    trend: asOneOf(body.trend, TREND_DIRECTIONS),
    pValue: asFiniteNumber(body.p_value),
  }
}

function toTapSplit(value: unknown): WhackTapSplit | null {
  const body = untrusted<Record<WhackResult, number>>(value)
  const killed = asCount(body?.killed)
  const stolen = asCount(body?.stolen)
  const escaped = asCount(body?.escaped)
  const uncertain = asCount(body?.uncertain)
  if (killed === null || stolen === null || escaped === null || uncertain === null) return null
  return { killed, stolen, escaped, uncertain }
}

function toStatsSummary(value: unknown): WhackStatsSummary | null {
  const body = untrusted<WhackStatsSummaryWire>(value)
  const sessions = asCount(body?.sessions)
  const seconds = asFiniteNumber(body?.seconds)
  if (!body || sessions === null || seconds === null || seconds < 0) return null
  return { sessions, seconds, firstTapMs: asFiniteNumber(body.first_tap_ms) }
}

function toHistogramBin(value: unknown): WhackHistogramBin | null {
  const body = untrusted<WhackHistogramBinWire>(value)
  const clicks = asCount(body?.clicks)
  const count = asCount(body?.count)
  if (clicks === null || count === null) return null
  return { clicks, count }
}

function toPayoutStats(value: unknown): WhackPayoutStats | null {
  const body = untrusted<WhackPayoutStatsWire>(value)
  const samples = asCount(body?.samples)
  const read = asCount(body?.read)
  const mean = asFiniteNumber(body?.mean)
  const median = asFiniteNumber(body?.median)
  const min = asFiniteNumber(body?.min)
  const max = asFiniteNumber(body?.max)
  if (!body || !samples || read === null || mean === null || median === null || min === null || max === null) {
    return null
  }
  return { samples, read, leftOut: asCount(body.left_out) ?? 0, mean, median, min, max }
}

function toClassStats(value: unknown): WhackClassStats | null {
  const body = untrusted<WhackClassStatsWire>(value)
  const className = asText(body?.class_name)
  const kind = asOneOf(body?.kind, KINDS)
  const taps = asCount(body?.taps)
  const samples = asCount(body?.samples)
  const histogram = listOf(body?.histogram, toHistogramBin)
  const killed = asCount(body?.killed)
  const killSelf = asCount(body?.kill_self)
  const killOther = asCount(body?.kill_other)
  const escaped = asCount(body?.escaped)
  const uncertain = asCount(body?.uncertain)
  if (
    !body || !className || !kind || taps === null || samples === null || !histogram || killed === null
    || killSelf === null || killOther === null || escaped === null || uncertain === null
  ) {
    return null
  }
  return {
    className, kind, taps, samples, histogram, killed, killSelf, killOther, escaped, uncertain,
    tapSplit: toTapSplit(body.tap_split),
    forecast: toForecast(body.forecast),
    killSeconds: asFiniteNumber(body.kill_seconds),
    mode: asCount(body.mode),
    modeShare: asFiniteNumber(body.mode_share),
    shareOfSamples: asFiniteNumber(body.share_of_samples),
    mean: asFiniteNumber(body.mean),
    median: asFiniteNumber(body.median),
    min: asCount(body.min),
    max: asCount(body.max),
    payout: toPayoutStats(body.payout),
  }
}

export function toWhackStats(value: unknown): WhackStats | null {
  const body = untrusted<WhackStatsResponseWire>(value)
  const effect = asOneOf(body?.effect, EFFECT_FILTERS)
  const classes = listOf(body?.classes, toClassStats)
  const totalSamples = asCount(body?.total_samples)
  const totalMoles = asCount(body?.total_moles)
  if (!body || !effect || !classes || totalSamples === null || totalMoles === null) return null
  const reasons: { reason: string; count: number }[] = []
  if (body.reasons !== null && typeof body.reasons === 'object' && !Array.isArray(body.reasons)) {
    for (const [reason, count] of Object.entries(body.reasons)) {
      const n = asCount(count)
      if (n !== null && n > 0) reasons.push({ reason, count: n })
    }
  }
  reasons.sort((a, b) => b.count - a.count)
  return {
    sessionId: asCount(body.session_id), effect, classes, totalSamples, totalMoles, reasons,
    summary: toStatsSummary(body.summary),
  }
}

/** One piece of time: a piece of one session (timeline) or an hour of the day (hour). */
export interface WhackTrendBucket {
  /** timeline: the session it belongs to. */
  sessionId: number | null
  /** timeline: local time it starts (ISO 8601). */
  start: string | null
  /** timeline: seconds after its session started. */
  offsetS: number | null
  /** hour: 0–23. */
  hour: number | null
  /** timeline: how long the piece is; null for an hour of the day, and from a backend that does not say. */
  spanS: number | null
  /** How long tapping went on in it: the base of every per-minute rate. Records taken out (数据管理) make it shorter than the piece. */
  seconds: number
}

/** The moles of one series first seen in one piece of time. */
export interface WhackTrendCell {
  moles: number
  /** 打掉 */
  killed: number
  /** 被抢 */
  stolen: number
  /** 超时 */
  escaped: number
  uncertain: number
  /** Taps on all of them, whatever the outcome. */
  taps: number
  /** Killed ones counted for 打掉要几下 (by the effect filter). */
  samples: number
  median: number | null
  p25: number | null
  p75: number | null
  mean: number | null
}

export interface WhackTrendSeries {
  /** small / boss, or the type's name. */
  key: string
  kind: WhackKind
  /** null for the two kind series. */
  className: string | null
  /** One per bucket. */
  cells: readonly WhackTrendCell[]
}

export interface WhackTrend {
  sessionId: number | null
  effect: WhackEffectFilter
  axis: WhackTrendAxis
  /** timeline: seconds per piece, 0 one piece per session; hour: null. */
  bucketS: number | null
  buckets: readonly WhackTrendBucket[]
  /** 小怪 and 大怪, those that showed up. */
  kinds: readonly WhackTrendSeries[]
  /** One per type: small ones first. */
  classes: readonly WhackTrendSeries[]
}

function toTrendBucket(value: unknown, axis: WhackTrendAxis): WhackTrendBucket | null {
  const body = untrusted<WhackTrendBucketWire>(value)
  const seconds = asFiniteNumber(body?.seconds)
  if (!body || seconds === null || seconds < 0) return null
  const sessionId = asCount(body.session_id)
  const offsetS = asFiniteNumber(body.offset_s)
  const hour = asCount(body.hour)
  if (axis === 'timeline' && (sessionId === null || offsetS === null || offsetS < 0)) return null
  if (axis === 'hour' && (hour === null || hour > 23)) return null
  const spanS = asFiniteNumber(body.span_s)
  return { sessionId, start: asText(body.start), offsetS, hour, spanS: spanS !== null && spanS >= 0 ? spanS : null, seconds }
}

function toTrendCell(value: unknown): WhackTrendCell | null {
  const body = untrusted<WhackTrendCellWire>(value)
  const moles = asCount(body?.moles)
  const killed = asCount(body?.killed)
  const stolen = asCount(body?.stolen)
  const escaped = asCount(body?.escaped)
  const uncertain = asCount(body?.uncertain)
  const taps = asCount(body?.taps)
  const samples = asCount(body?.samples)
  if (
    !body || moles === null || killed === null || stolen === null || escaped === null || uncertain === null
    || taps === null || samples === null
  ) {
    return null
  }
  return {
    moles, killed, stolen, escaped, uncertain, taps, samples,
    median: asFiniteNumber(body.median),
    p25: asFiniteNumber(body.p25),
    p75: asFiniteNumber(body.p75),
    mean: asFiniteNumber(body.mean),
  }
}

function toTrendSeries(value: unknown, buckets: number): WhackTrendSeries | null {
  const body = untrusted<WhackTrendSeriesWire>(value)
  const key = asText(body?.key)
  const kind = asOneOf(body?.kind, KINDS)
  const cells = listOf(body?.cells, toTrendCell)
  if (!body || !key || !kind || !cells || cells.length !== buckets) return null
  return { key, kind, className: asText(body.class_name), cells }
}

export function toWhackTrend(value: unknown): WhackTrend | null {
  const body = untrusted<WhackTrendResponseWire>(value)
  const effect = asOneOf(body?.effect, EFFECT_FILTERS)
  const axis = asOneOf(body?.axis, TREND_AXES)
  if (!body || !effect || !axis) return null
  const buckets = listOf(body.buckets, entry => toTrendBucket(entry, axis))
  if (!buckets) return null
  const kinds = listOf(body.kinds, entry => toTrendSeries(entry, buckets.length))
  const classes = listOf(body.classes, entry => toTrendSeries(entry, buckets.length))
  if (!kinds || !classes) return null
  return { sessionId: asCount(body.session_id), effect, axis, bucketS: asCount(body.bucket_s), buckets, kinds, classes }
}

export interface WhackSessionRow {
  id: number
  startedAt: string
  endedAt: string | null
  /** Start to end; null when it never ended (still going on, or the backend stopped under it). */
  durationS: number | null
  /** How long it went on: till it ended, or its last record. */
  lastedS: number
  /** How much of lastedS was taken out since (数据管理): it no longer counts as time spent tapping. */
  purgedS: number
  device: string | null
  model: string | null
  frameWidth: number | null
  frameHeight: number | null
  moles: number
  /** 打掉 */
  killed: number
  /** 被抢 */
  stolen: number
  /** 超时 */
  escaped: number
  uncertain: number
  clicks: number
}

export function toWhackSessionRow(value: unknown): WhackSessionRow | null {
  const body = untrusted<WhackSessionRowWire>(value)
  const id = asCount(body?.id)
  const startedAt = asText(body?.started_at)
  const moles = asCount(body?.moles)
  const killed = asCount(body?.killed)
  const stolen = asCount(body?.stolen)
  const escaped = asCount(body?.escaped)
  const uncertain = asCount(body?.uncertain)
  const clicks = asCount(body?.clicks)
  if (
    !body || id === null || !startedAt || moles === null || killed === null || stolen === null || escaped === null
    || uncertain === null || clicks === null
  ) {
    return null
  }
  const durationS = asFiniteNumber(body.duration_s)
  return {
    id, startedAt, moles, killed, stolen, escaped, uncertain, clicks, durationS,
    endedAt: asText(body.ended_at),
    // An older backend says neither: as long as it was, nothing taken out
    lastedS: Math.max(0, asFiniteNumber(body.lasted_s) ?? durationS ?? 0),
    purgedS: Math.max(0, asFiniteNumber(body.purged_s) ?? 0),
    device: asText(body.device),
    model: asText(body.model),
    frameWidth: asCount(body.frame_width),
    frameHeight: asCount(body.frame_height),
  }
}

export function toWhackSessions(value: unknown): WhackSessionRow[] | null {
  const body = untrusted<WhackSessionsResponseWire>(value)
  return listOf(body?.sessions, toWhackSessionRow)
}

export interface WhackKeyframes {
  appear: string | null
  last: string | null
  effect: string | null
}

export interface WhackEvent {
  id: number
  sessionId: number
  slot: number
  className: string | null
  voteShare: number
  votes: readonly { name: string; frames: number }[]
  frames: number
  outcome: WhackOutcome
  /** outcome told apart into 打掉 / 被抢. */
  result: WhackResult
  reason: string | null
  effectClass: string | null
  effectRole: WhackEffectRole | null
  clicks: number
  createdAt: string
  confirmMs: number | null
  firstClickMs: number | null
  lastClickMs: number | null
  lastSeenMs: number | null
  vanishMs: number | null
  effectMs: number | null
  decidedMs: number | null
  keyframes: WhackKeyframes
  /** 我们打掉的大怪：牌子上读到的赢得的金币（结算页上的，白熊、龙龟头像旁的）；没读到、或读不到时为 null。 */
  reward: number | null
  /** 打倒它时的倍率。 */
  rewardStake: number | null
  /** 倍数：reward ÷ rewardStake；白熊、龙龟的牌子读不到时按默认倍数；我们打掉的小怪是它固定的倍数。 */
  payout: number | null
}

export interface WhackTap {
  n: number
  x: number
  y: number
  frameWidth: number
  frameHeight: number
  frameSeq: number
  tFrame: number
  tSent: number
  tDown: number | null
  tUp: number | null
  ok: boolean
  error: string | null
  /** The game's stake and the balance read off the frame the tap was decided on; null: not read (or an older record). */
  stake: number | null
  balance: number | null
}

export interface WhackEventDetail extends WhackEvent {
  taps: readonly WhackTap[]
}

export interface WhackEventsPage {
  events: readonly WhackEvent[]
  nextBeforeId: number | null
}

/** Keyframe links come from our own API; anything else is dropped. */
function toKeyframeUrl(value: unknown): string | null {
  const url = asText(value)
  return url && url.startsWith('/api/whack/keyframes/') ? url : null
}

function toKeyframes(value: unknown): WhackKeyframes {
  const body = untrusted<WhackKeyframesWire>(value)
  return { appear: toKeyframeUrl(body?.appear), last: toKeyframeUrl(body?.last), effect: toKeyframeUrl(body?.effect) }
}

function toVotes(value: unknown): { name: string; frames: number }[] {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return []
  const votes: { name: string; frames: number }[] = []
  for (const [name, frames] of Object.entries(value)) {
    const n = asCount(frames)
    if (n !== null && name.trim()) votes.push({ name, frames: n })
  }
  return votes.sort((a, b) => b.frames - a.frames)
}

export function toWhackEvent(value: unknown): WhackEvent | null {
  const body = untrusted<WhackEventWire>(value)
  const id = asCount(body?.id)
  const sessionId = asCount(body?.session_id)
  const slot = asInteger(body?.slot)
  const voteShare = asFiniteNumber(body?.vote_share)
  const frames = asCount(body?.frames)
  const outcome = asOneOf(body?.outcome, OUTCOMES)
  const clicks = asCount(body?.clicks)
  const createdAt = asText(body?.created_at)
  if (
    !body || id === null || sessionId === null || slot === null || voteShare === null || frames === null
    || !outcome || clicks === null || !createdAt
  ) {
    return null
  }
  const effectRole = asOneOf(body.effect_role, EFFECT_ROLES)
  return {
    id, sessionId, slot, voteShare, frames, outcome, effectRole, clicks, createdAt,
    result: resultOf(outcome, effectRole),
    className: asText(body.class_name),
    votes: toVotes(body.votes),
    reason: asText(body.reason),
    effectClass: asText(body.effect_class),
    confirmMs: asFiniteNumber(body.confirm_ms),
    firstClickMs: asFiniteNumber(body.first_click_ms),
    lastClickMs: asFiniteNumber(body.last_click_ms),
    lastSeenMs: asFiniteNumber(body.last_seen_ms),
    vanishMs: asFiniteNumber(body.vanish_ms),
    effectMs: asFiniteNumber(body.effect_ms),
    decidedMs: asFiniteNumber(body.decided_ms),
    keyframes: toKeyframes(body.keyframes),
    reward: asCount(body.reward),
    rewardStake: asCount(body.reward_stake),
    payout: asFiniteNumber(body.payout),
  }
}

function toTap(value: unknown): WhackTap | null {
  const body = untrusted<WhackTapWire>(value)
  const n = asCount(body?.n)
  const x = asFiniteNumber(body?.x)
  const y = asFiniteNumber(body?.y)
  const frameWidth = asCount(body?.frame_width)
  const frameHeight = asCount(body?.frame_height)
  const frameSeq = asCount(body?.frame_seq)
  const tFrame = asFiniteNumber(body?.t_frame)
  const tSent = asFiniteNumber(body?.t_sent)
  if (
    !body || n === null || x === null || y === null || frameWidth === null || frameHeight === null
    || frameSeq === null || tFrame === null || tSent === null || typeof body.ok !== 'boolean'
  ) {
    return null
  }
  return {
    n, x, y, frameWidth, frameHeight, frameSeq, tFrame, tSent, ok: body.ok,
    tDown: asFiniteNumber(body.t_down),
    tUp: asFiniteNumber(body.t_up),
    error: asText(body.error),
    stake: asCount(body.stake),
    balance: asCount(body.balance),
  }
}

export function toWhackEventDetail(value: unknown): WhackEventDetail | null {
  const event = toWhackEvent(value)
  const taps = listOf(untrusted<WhackEventDetailWire>(value)?.taps, toTap)
  if (!event || !taps) return null
  return { ...event, taps }
}

export function toWhackEventsPage(value: unknown): WhackEventsPage | null {
  const body = untrusted<WhackEventsResponseWire>(value)
  const events = listOf(body?.events, toWhackEvent)
  if (!body || !events) return null
  return { events, nextBeforeId: asCount(body.next_before_id) }
}

export function percent(share: number | null, digits = 0): string {
  return share === null ? '—' : `${(share * 100).toFixed(digits)}%`
}
