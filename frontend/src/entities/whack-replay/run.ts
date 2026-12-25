import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'
import { RESULTS, type WhackResult } from '../whack'
import type {
  ReplayAllResponseWire, ReplayAllRowWire, ReplayBinWire, ReplayBonusWire, ReplayBossLedgerWire, ReplayBossWire,
  ReplayFireWire, ReplayLabelsWire, ReplayLanesWire, ReplayNotesWire, ReplayPayoutNoteWire, ReplayRunResponseWire,
  ReplayRunSessionWire, ReplaySessionRowWire, ReplaySessionsResponseWire, ReplayShuffleResponseWire,
  ReplaySkipWhyWire, ReplaySkippedWire, ReplayStopWhyWire, ReplayStopWire, ReplaySumWire, ReplayTotalsWire,
} from './wire'

/**
 * 重放的结果（后端 app/services/whack/replay.py）：保存的一场对局实际是怎样的，换成一个倍率方案又会怎样。
 *
 * 规则只管「独自打大怪」时的点击（点在六类大怪上、倍率高于那一场平时的倍率的），别的点击照实际。重放假定换了
 * 倍率以后每一下的结果不变；单场差多少大多是运气。三份数的叫法是固定的：实际、只用起始档、规则下。
 * 金额都是金币，时刻都是那一场开始后的秒数。
 */

export type ReplayStopWhy = ReplayStopWhyWire
export type ReplayPayoutNote = ReplayPayoutNoteWire
export type ReplaySkipWhy = ReplaySkipWhyWire

const STOP_WHYS: readonly ReplayStopWhy[] = ['rule', 'gain', 'loss', 'broke']
const PAYOUT_NOTES: readonly ReplayPayoutNote[] = ['estimated', 'odd', 'refigured']
const SKIP_WHYS: readonly ReplaySkipWhy[] = ['running', 'empty']

/** 三份数在页面上的叫法：前后一个说法。 */
export const REPLAY_SERIES_LABELS = { actual: '实际', base: '只用起始档', rule: '规则下' } as const

/**
 * 实际和规则下两条线的颜色（画在 fill、stroke 上，文字不用它）：实际和余额曲线是同一个蓝。橙色对白底不到 3:1，
 * 所以线的末端要直接标名字和数，图下面要有表格。
 */
export const REPLAY_COLORS = { actual: '#257de0', rule: '#f47230' } as const

// --- 读的时候用的 ---

function asInteger(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

/** null、没带 → null；带了就得读得出来，读不出来给 undefined：整个回答都不要。 */
function orNull<T>(value: unknown, read: (value: unknown) => T | null): T | null | undefined {
  if (value === null || value === undefined) return null
  const mapped = read(value)
  return mapped === null ? undefined : mapped
}

/** 每一项都得读得出来的列表。 */
function listOf<T>(value: unknown, read: (value: unknown) => T | null): T[] | null {
  if (!Array.isArray(value)) return null
  const list: T[] = []
  for (const entry of value as unknown[]) {
    const mapped = read(entry)
    if (mapped === null) return null
    list.push(mapped)
  }
  return list
}

// --- 对局 ---

/** 对局列表里的一场。 */
export interface ReplaySessionRow {
  id: number
  startedAt: string
  /** 还在打（或者后端在它进行中停了）时为 null。 */
  endedAt: string | null
  /** 持续了多少秒：到结束为止；没结束的到最后一条记录或最后一笔余额为止。 */
  lastedS: number
  /** 六类大怪里点过的只数。 */
  bosses: number
  /** 其中我们打掉的、超时的。 */
  kills: number
  timeouts: number
  /** 本金（余额的第一笔）和最后一笔；一笔余额都没有时两个都是 null。 */
  start: number | null
  end: number | null
  /** 那一场开始时的设置：平时的倍率、打大怪的倍率；没记下为 null。 */
  stakeLow: number | null
  stakeBoss: number | null
}

/** 不是后端给的那种内容时为 null：本金和最后一笔要么都有，要么都没有。 */
export function toReplaySessionRow(value: unknown): ReplaySessionRow | null {
  const body = untrusted<ReplaySessionRowWire>(value)
  const id = asCount(body?.id)
  const startedAt = asText(body?.started_at)
  const lastedS = asFiniteNumber(body?.lasted_s)
  const bosses = asCount(body?.bosses)
  const kills = asCount(body?.kills)
  const timeouts = asCount(body?.timeouts)
  if (
    !body || id === null || !startedAt || lastedS === null || lastedS < 0 || bosses === null || kills === null
    || timeouts === null
  ) {
    return null
  }
  const start = orNull(body.start, asCount)
  const end = orNull(body.end, asCount)
  const stakeLow = orNull(body.stake_low, asCount)
  const stakeBoss = orNull(body.stake_boss, asCount)
  if (start === undefined || end === undefined || stakeLow === undefined || stakeBoss === undefined) return null
  if ((start === null) !== (end === null)) return null
  return { id, startedAt, endedAt: asText(body.ended_at), lastedS, bosses, kills, timeouts, start, end, stakeLow, stakeBoss }
}

/** 库里保存的对局，最新的在前。 */
export interface ReplaySessionList {
  /** 正在打的那一场的 id；没在打为 null。它只有已经判定的大怪，「全部场次」不算它。 */
  running: number | null
  sessions: readonly ReplaySessionRow[]
}

/** GET /api/whack/replay/sessions；一行不对，整个回答都不要。 */
export function toReplaySessions(value: unknown): ReplaySessionList | null {
  const body = untrusted<ReplaySessionsResponseWire>(value)
  const sessions = listOf(body?.sessions, toReplaySessionRow)
  const running = orNull(body?.running, asCount)
  if (!body || !sessions || running === undefined) return null
  return { running, sessions }
}

// --- 合计 ---

/** 「全部场次」的合计里一份的数：各场相加。 */
export interface ReplaySum {
  /** 本场盈亏：实际是余额的首尾差，规则下是重放出来的；没有余额时为 null。 */
  gain: number | null
  /** 六类大怪上扣的钱（受规则管的按这一份的档，别的照实际）；规则停了以后的不算。 */
  bossCost: number
  /** 我们打掉的六类大怪拿回的钱。 */
  bossReward: number
  /** 六类大怪上扣了钱的下数（实扣）。 */
  taps: number
  /** 我们打掉的只数。 */
  kills: number
  /** 超时的只数。 */
  timeouts: number
}

/** 一场的合计：实际、只用起始档、规则下各一份。 */
export interface ReplayTotals extends ReplaySum {
  /** 曲线的最低点、最高点，相对本金（所以最低不高于 0，最高不低于 0）；没有余额时为 null。 */
  low: number | null
  high: number | null
  /** 大怪盈亏（次）：每只的「倍数 − 实扣下数」之和。 */
  net: number
}

function toSum(value: unknown): ReplaySum | null {
  const body = untrusted<ReplaySumWire>(value)
  const bossCost = asFiniteNumber(body?.boss_cost)
  const bossReward = asFiniteNumber(body?.boss_reward)
  const taps = asCount(body?.taps)
  const kills = asCount(body?.kills)
  const timeouts = asCount(body?.timeouts)
  const gain = orNull(body?.gain, asFiniteNumber)
  if (
    !body || bossCost === null || bossCost < 0 || bossReward === null || bossReward < 0 || taps === null
    || kills === null || timeouts === null || gain === undefined
  ) {
    return null
  }
  return { gain, bossCost, bossReward, taps, kills, timeouts }
}

export function toReplayTotals(value: unknown): ReplayTotals | null {
  const body = untrusted<ReplayTotalsWire>(value)
  const sum = toSum(value)
  const net = asFiniteNumber(body?.net)
  const low = orNull(body?.low, asFiniteNumber)
  const high = orNull(body?.high, asFiniteNumber)
  if (!sum || net === null || low === undefined || high === undefined) return null
  return { ...sum, low, high, net }
}

/** 回本：拿回的钱 ÷ 扣的钱；一分钱没扣时为 null。 */
export function returnRate(sum: Pick<ReplaySum, 'bossCost' | 'bossReward'>): number | null {
  return sum.bossCost > 0 ? sum.bossReward / sum.bossCost : null
}

// --- 重放一场 ---

/** 一条规则触发了几次。 */
export interface ReplayFire {
  ruleId: string
  count: number
}

function toFire(value: unknown): ReplayFire | null {
  const body = untrusted<ReplayFireWire>(value)
  const ruleId = asText(body?.rule_id)
  const count = asCount(body?.count)
  if (!ruleId || count === null) return null
  return { ruleId, count }
}

/** 每条规则触发了几次，按规则的 id 查。 */
export function fireCounts(fires: readonly ReplayFire[]): Map<string, number> {
  return new Map(fires.map(fire => [fire.ruleId, fire.count]))
}

/** 规则提前停了：之后的大怪在规则下没打。 */
export interface ReplayStop {
  /** 开始后的秒。 */
  t: number
  /** rule：有规则说了到此为止；gain：赚到了设的数；loss：再点一下就亏到设的数；broke：余额不够点一下。 */
  why: ReplayStopWhy
  /** why 是 rule 时：是哪条规则。 */
  ruleId: string | null
  /** 是在哪只大怪判定时停的；别的停法为 null。 */
  bossId: number | null
}

function toStop(value: unknown): ReplayStop | null {
  const body = untrusted<ReplayStopWire>(value)
  const t = asFiniteNumber(body?.t)
  const why = asOneOf(body?.why, STOP_WHYS)
  const bossId = orNull(body?.boss_id, asCount)
  if (!body || t === null || !why || bossId === undefined) return null
  return { t, why, ruleId: asText(body.rule_id), bossId }
}

/** 一只大怪在一种打法（实际，或者规则下）里的账。 */
export interface ReplayBossLedger {
  /** 这只的点击里用得最多的档（一样多取高的）。 */
  stake: number
  /** 用了不止一档。 */
  mixed: boolean
  /** 扣的钱。 */
  cost: number
  /** 拿回的钱；不是我们打掉的是 0。 */
  reward: number
}

function toLedger(value: unknown): ReplayBossLedger | null {
  const body = untrusted<ReplayBossLedgerWire>(value)
  const stake = asCount(body?.stake)
  const cost = asFiniteNumber(body?.cost)
  const reward = asFiniteNumber(body?.reward)
  if (!body || stake === null || cost === null || reward === null || typeof body.mixed !== 'boolean') return null
  return { stake, mixed: body.mixed, cost, reward }
}

/** 这只在这种打法里的金币盈亏：拿回的 − 扣的。 */
export function ledgerGain(ledger: Pick<ReplayBossLedger, 'cost' | 'reward'>): number {
  return ledger.reward - ledger.cost
}

/** 时间线上的一只大怪：六类大怪里点过至少一下的。 */
export interface ReplayBoss {
  /** 记录的 id：「每一下」的弹窗（EventDialog）按它读。 */
  id: number
  className: string
  slot: number
  /** 打掉 / 被抢 / 超时 / 不确定。 */
  result: WhackResult
  /** 不确定的原因（库里的 reason）。 */
  reason: string | null
  /** 奖励是我们的（result 是不确定时也可能为真）。 */
  ours: boolean
  /** 开始后的秒：出现、第一下点击、最后一下点击、判定。 */
  tAppear: number
  tFirst: number
  tLast: number
  tDecided: number
  /** 发出的下数。 */
  sent: number
  /** 算扣了钱的下数（实扣）。 */
  paid: number
  /** 发出的下数里受规则管的；0：这只全照实际。 */
  controlled: number
  /** 倍数；不是我们打掉的为 null。 */
  payout: number | null
  /** estimated：奖励没读到，按同类的平均倍数补的；odd：倍数不是整数，记录可能有错；refigured：倍数按打掉那一下的档重算过。 */
  payoutNote: ReplayPayoutNote | null
  /** 这只的盈亏（次）：我们打掉的是倍数 − 实扣下数，否则是 −实扣下数。 */
  net: number
  actual: ReplayBossLedger
  /** 规则下的；没有方案、或者它的点击全在规则停了以后（规则下没打）为 null。 */
  rule: ReplayBossLedger | null
  /** 这只判定时触发的规则 id，按执行的先后。 */
  fired: readonly string[]
  /** 判定以后规则要用的档；没有方案或规则已经停了为 null。 */
  stakeAfter: number | null
}

export function toReplayBoss(value: unknown): ReplayBoss | null {
  const body = untrusted<ReplayBossWire>(value)
  const id = asCount(body?.id)
  const slot = asInteger(body?.slot)
  const result = asOneOf(body?.result, RESULTS)
  const tAppear = asFiniteNumber(body?.t_appear)
  const tFirst = asFiniteNumber(body?.t_first)
  const tLast = asFiniteNumber(body?.t_last)
  const tDecided = asFiniteNumber(body?.t_decided)
  const sent = asCount(body?.sent)
  const paid = asCount(body?.paid)
  const controlled = asCount(body?.controlled)
  const net = asFiniteNumber(body?.net)
  const actual = toLedger(body?.actual)
  if (
    !body || id === null || typeof body.class_name !== 'string' || slot === null || !result
    || typeof body.ours !== 'boolean' || tAppear === null || tFirst === null || tLast === null || tLast < tFirst
    || tDecided === null || sent === null || paid === null || controlled === null || net === null || !actual
  ) {
    return null
  }
  const payout = orNull(body.payout, asFiniteNumber)
  const payoutNote = orNull(body.payout_note, entry => asOneOf(entry, PAYOUT_NOTES))
  const rule = orNull(body.rule, toLedger)
  const fired = listOf(body.fired, asText)
  const stakeAfter = orNull(body.stake_after, asCount)
  if (payout === undefined || payoutNote === undefined || rule === undefined || !fired || stakeAfter === undefined) return null
  return {
    id, className: body.class_name, slot, result, reason: asText(body.reason), ours: body.ours, tAppear, tFirst, tLast,
    tDecided, sent, paid, controlled, payout, payoutNote, net, actual, rule, fired, stakeAfter,
  }
}

/** 一把钥匙（宝库）。 */
export interface ReplayBonus {
  id: number
  /** 开始后的秒。 */
  t: number
  /** 那时的倍率。 */
  stake: number
  /** 倍数：奖励 ÷ 倍率。 */
  payout: number
  /** 实际开出的金币。 */
  reward: number
  /** 随规则的档缩放（它是受规则管的点击带来的，而且是按倍数给的）。 */
  scaled: boolean
  /** 规则下的奖励：不缩放的等于 reward；没有方案或规则已经停了为 null。 */
  ruleReward: number | null
}

function toBonus(value: unknown): ReplayBonus | null {
  const body = untrusted<ReplayBonusWire>(value)
  const id = asCount(body?.id)
  const t = asFiniteNumber(body?.t)
  const stake = asCount(body?.stake)
  const payout = asFiniteNumber(body?.payout)
  const reward = asFiniteNumber(body?.reward)
  const ruleReward = orNull(body?.rule_reward, asFiniteNumber)
  if (
    !body || id === null || t === null || stake === null || payout === null || reward === null
    || typeof body.scaled !== 'boolean' || ruleReward === undefined
  ) {
    return null
  }
  return { id, t, stake, payout, reward, scaled: body.scaled, ruleReward }
}

/** 盈亏曲线上的一个点：开始后的秒、实际盈亏、规则下盈亏（没有方案、或者规则停了以后为 null）。每个点保持到下一个点。 */
export type ReplayCurvePoint = readonly [t: number, actual: number, rule: number | null]

/** 连着用同一档点大怪的一段：第一下和最后一下在开始后的第几秒、档、发出的下数。 */
export type ReplayLane = readonly [t0: number, t1: number, stake: number, taps: number]

/** 大怪上用的倍率，实际一份、规则下一份。 */
export interface ReplayLanes {
  actual: readonly ReplayLane[]
  /** 没有方案为 null；规则停了以后没有段。 */
  rule: readonly ReplayLane[] | null
}

/** 曲线一个点一个点验：三项都得是数（第三项可以是 null），而且按时间排。 */
function toCurve(value: unknown): ReplayCurvePoint[] | null {
  if (!Array.isArray(value)) return null
  const points: ReplayCurvePoint[] = []
  for (const entry of value as unknown[]) {
    if (!Array.isArray(entry) || entry.length < 3) return null
    const t = asFiniteNumber(entry[0])
    const actual = asFiniteNumber(entry[1])
    const rule = orNull(entry[2], asFiniteNumber)
    if (t === null || actual === null || rule === undefined) return null
    if (points.length > 0 && t < points[points.length - 1][0]) return null
    points.push([t, actual, rule])
  }
  return points
}

function toLane(value: unknown): ReplayLane | null {
  if (!Array.isArray(value) || value.length < 4) return null
  const t0 = asFiniteNumber(value[0])
  const t1 = asFiniteNumber(value[1])
  const stake = asCount(value[2])
  const taps = asCount(value[3])
  if (t0 === null || t1 === null || t1 < t0 || stake === null || taps === null) return null
  return [t0, t1, stake, taps]
}

function toLanes(value: unknown): ReplayLanes | null {
  const body = untrusted<ReplayLanesWire>(value)
  const actual = listOf(body?.actual, toLane)
  const rule = orNull(body?.rule, entry => listOf(entry, toLane))
  if (!actual || rule === undefined) return null
  return { actual, rule }
}

/** 这一场是怎么算出来的：给「这是怎么算的」那几条用的数。 */
export interface ReplayNotes {
  /** 六类大怪上的点击，各种结论的下数：paid 对上了扣款、free 没扣、unread 看不出、na 分不清的档（不高于平时的倍率）。 */
  labels: { paid: number; free: number; unread: number; na: number }
  /** 奖励没读到、按同类的平均倍数补的只数。 */
  estimated: number
  /** 倍数不是整数的只数。 */
  odd: number
  /** 倍数按打掉那一下的档重算过的只数。 */
  refigured: number
  /** 在余额里没找到进账的只数。 */
  uncredited: number
  /** 这一场的钥匙数。 */
  vaults: number
  /** 其中随规则的档缩放的。 */
  vaultsScaled: number
  /** 余额首尾差里不在大怪账上的那一块（小怪、龙头、没记下的奖励、对不上的几下）；没有余额为 null。 */
  ledgerGap: number | null
}

function toNotes(value: unknown): ReplayNotes | null {
  const body = untrusted<ReplayNotesWire>(value)
  const labels = untrusted<ReplayLabelsWire>(body?.labels)
  const paid = asCount(labels?.paid)
  const free = asCount(labels?.free)
  const unread = asCount(labels?.unread)
  const na = asCount(labels?.na)
  const estimated = asCount(body?.estimated)
  const odd = asCount(body?.odd)
  const refigured = asCount(body?.refigured)
  const uncredited = asCount(body?.uncredited)
  const vaults = asCount(body?.vaults)
  const vaultsScaled = asCount(body?.vaults_scaled)
  const ledgerGap = orNull(body?.ledger_gap, asFiniteNumber)
  if (
    paid === null || free === null || unread === null || na === null || estimated === null || odd === null
    || refigured === null || uncredited === null || vaults === null || vaultsScaled === null || ledgerGap === undefined
  ) {
    return null
  }
  return { labels: { paid, free, unread, na }, estimated, odd, refigured, uncredited, vaults, vaultsScaled, ledgerGap }
}

/** 重放的是哪一场。 */
export interface ReplayRunSession {
  id: number
  startedAt: string
  /** 还在打时为 null：这时只有已经判定的大怪。 */
  endedAt: string | null
  durationS: number
  /** 那一场开始时的设置：平时的倍率、打大怪的倍率；没记下为 null。 */
  stakeLow: number | null
  stakeBoss: number | null
  /** 本金和最后一笔余额；一笔都没读到时两个都是 null。 */
  start: number | null
  end: number | null
}

function toRunSession(value: unknown): ReplayRunSession | null {
  const body = untrusted<ReplayRunSessionWire>(value)
  const id = asCount(body?.id)
  const startedAt = asText(body?.started_at)
  const durationS = asFiniteNumber(body?.duration_s)
  if (!body || id === null || !startedAt || durationS === null || durationS < 0) return null
  const stakeLow = orNull(body.stake_low, asCount)
  const stakeBoss = orNull(body.stake_boss, asCount)
  const start = orNull(body.start, asCount)
  const end = orNull(body.end, asCount)
  if (stakeLow === undefined || stakeBoss === undefined || start === undefined || end === undefined) return null
  if ((start === null) !== (end === null)) return null
  return { id, startedAt, endedAt: asText(body.ended_at), durationS, stakeLow, stakeBoss, start, end }
}

/** 一场对局重放的结果；没有方案时只有实际那一半。 */
export interface ReplayRun {
  session: ReplayRunSession
  actual: ReplayTotals
  /** 只用起始档（同一个方案去掉规则）；没有方案为 null。 */
  base: ReplayTotals | null
  /** 规则下；没有方案为 null。 */
  rule: ReplayTotals | null
  /** 规则下 − 实际；没有方案或算不出为 null。 */
  diff: number | null
  /** 方案里每条规则一项，顺序同方案；没有方案是空的。 */
  fires: readonly ReplayFire[]
  /** 规则提前停了；没停为 null。 */
  stopped: ReplayStop | null
  /** 按第一下点击的时刻排。 */
  bosses: readonly ReplayBoss[]
  /** 钥匙。 */
  bonuses: readonly ReplayBonus[]
  /** 盈亏曲线，按时间排，最多 1200 个点；没有余额时是空的。 */
  curve: readonly ReplayCurvePoint[]
  lanes: ReplayLanes
  notes: ReplayNotes
}

/** POST /api/whack/replay/run；有一处不是后端给的那种内容，整个回答都不要。 */
export function toReplayRun(value: unknown): ReplayRun | null {
  const body = untrusted<ReplayRunResponseWire>(value)
  if (!body) return null
  const session = toRunSession(body.session)
  const actual = toReplayTotals(body.actual)
  const base = orNull(body.base, toReplayTotals)
  const rule = orNull(body.rule, toReplayTotals)
  const diff = orNull(body.diff, asFiniteNumber)
  const fires = listOf(body.fires, toFire)
  const stopped = orNull(body.stopped, toStop)
  const bosses = listOf(body.bosses, toReplayBoss)
  const bonuses = listOf(body.bonuses, toBonus)
  const curve = toCurve(body.curve)
  const lanes = toLanes(body.lanes)
  const notes = toNotes(body.notes)
  if (
    !session || !actual || base === undefined || rule === undefined || diff === undefined || !fires
    || stopped === undefined || !bosses || !bonuses || !curve || !lanes || !notes
  ) {
    return null
  }
  return { session, actual, base, rule, diff, fires, stopped, bosses, bonuses, curve, lanes, notes }
}

// --- 全部场次 ---

/** 「全部场次」里的一场。 */
export interface ReplayAllRow {
  id: number
  startedAt: string
  lastedS: number
  /** 六类大怪里点过的只数。 */
  bosses: number
  /** 这一场的盈亏：实际、只用起始档、规则下；没有余额为 null。 */
  actual: number | null
  base: number | null
  rule: number | null
  /** 规则带来的：规则下 − 只用起始档；有一边没有则为 null。 */
  edge: number | null
  /** 规则下六类大怪上扣了钱的下数。 */
  taps: number
  /** 规则一共触发了几次。 */
  fired: number
  /** 规则提前停的原因；没停为 null。 */
  stopped: ReplayStopWhy | null
}

function toAllRow(value: unknown): ReplayAllRow | null {
  const body = untrusted<ReplayAllRowWire>(value)
  const id = asCount(body?.id)
  const startedAt = asText(body?.started_at)
  const lastedS = asFiniteNumber(body?.lasted_s)
  const bosses = asCount(body?.bosses)
  const taps = asCount(body?.taps)
  const fired = asCount(body?.fired)
  if (!body || id === null || !startedAt || lastedS === null || lastedS < 0 || bosses === null || taps === null || fired === null) {
    return null
  }
  const actual = orNull(body.actual, asFiniteNumber)
  const base = orNull(body.base, asFiniteNumber)
  const rule = orNull(body.rule, asFiniteNumber)
  const edge = orNull(body.edge, asFiniteNumber)
  const stopped = orNull(body.stopped, entry => asOneOf(entry, STOP_WHYS))
  if (actual === undefined || base === undefined || rule === undefined || edge === undefined || stopped === undefined) return null
  return { id, startedAt, lastedS, bosses, actual, base, rule, edge, taps, fired, stopped }
}

/** 没算的一场：running 是正在打的那一场，empty 是重放不了（没有独自打大怪的点击，或者一笔余额都没读到）。 */
export interface ReplaySkipped {
  id: number
  why: ReplaySkipWhy
}

function toSkipped(value: unknown): ReplaySkipped | null {
  const body = untrusted<ReplaySkippedWire>(value)
  const id = asCount(body?.id)
  const why = asOneOf(body?.why, SKIP_WHYS)
  if (id === null || !why) return null
  return { id, why }
}

/** 同一个方案把全部场次重放一遍。 */
export interface ReplayAll {
  /** 算了的场次，id 从小到大（从早到晚）。 */
  sessions: readonly ReplayAllRow[]
  /** 各场相加：算了几场，实际、只用起始档、规则下各一份（盈亏只加有余额的那些场）。 */
  total: { sessions: number; actual: ReplaySum; base: ReplaySum; rule: ReplaySum }
  /** 规则比只用起始档好的、差的、一样（或比不了）的场次数。 */
  better: number
  worse: number
  same: number
  /** 方案里每条规则在全部场次里一共触发了几次。 */
  fires: readonly ReplayFire[]
  /** 没算的场次。 */
  skipped: readonly ReplaySkipped[]
  /** 后端算了多少毫秒。 */
  tookMs: number
}

/** POST /api/whack/replay/run-all；有一处不对，整个回答都不要。 */
export function toReplayAll(value: unknown): ReplayAll | null {
  const body = untrusted<ReplayAllResponseWire>(value)
  if (!body) return null
  const sessions = listOf(body.sessions, toAllRow)
  const total = untrusted<ReplayAllResponseWire['total']>(body.total)
  const counted = asCount(total?.sessions)
  const actual = toSum(total?.actual)
  const base = toSum(total?.base)
  const rule = toSum(total?.rule)
  const better = asCount(body.better)
  const worse = asCount(body.worse)
  const same = asCount(body.same)
  const fires = listOf(body.fires, toFire)
  const skipped = listOf(body.skipped, toSkipped)
  const tookMs = asFiniteNumber(body.took_ms)
  if (
    !sessions || counted === null || !actual || !base || !rule || better === null || worse === null || same === null
    || !fires || !skipped || tookMs === null || tookMs < 0
  ) {
    return null
  }
  return { sessions, total: { sessions: counted, actual, base, rule }, better, worse, same, fires, skipped, tookMs }
}

// --- 打乱顺序对照 ---

/** 打乱结果的一格：落在 from 到 to 之间的有几次。 */
export interface ReplayBin {
  from: number
  to: number
  count: number
}

function toBin(value: unknown): ReplayBin | null {
  const body = untrusted<ReplayBinWire>(value)
  const from = asFiniteNumber(body?.from)
  const to = asFiniteNumber(body?.to)
  const count = asCount(body?.count)
  if (from === null || to === null || to < from || count === null) return null
  return { from, to, count }
}

/**
 * 打乱顺序对照：把大怪的先后顺序随机打乱，再用同一套规则算。金币的数都是「规则下 − 只用起始档」，用的是
 * 一只一只算的简化账（每只从头到尾用同一档，只算大怪），和重放一场的数会差一点。
 */
export interface ReplayShuffle {
  /** 打乱的是哪一场；null：全部场次（各场在场内打乱）。 */
  sessionId: number | null
  /** 打乱了几次、用的种子。 */
  times: number
  seed: number
  /** 涉及的场次数、大怪只数。 */
  sessions: number
  bosses: number
  /** 真实顺序的。 */
  real: number
  /** 打乱以后的：平均、标准差、5% / 50% / 95% 分位、最低、最高。 */
  mean: number
  sd: number
  p5: number
  p50: number
  p95: number
  low: number
  high: number
  /** 真实顺序排在打乱结果里的百分位，0–100。 */
  rank: number
  /** 打乱结果的分布，从低到高，至多 24 格。 */
  bins: readonly ReplayBin[]
}

/** POST /api/whack/replay/shuffle；有一处不对，整个回答都不要。 */
export function toReplayShuffle(value: unknown): ReplayShuffle | null {
  const body = untrusted<ReplayShuffleResponseWire>(value)
  const times = asCount(body?.times)
  const seed = asCount(body?.seed)
  const sessions = asCount(body?.sessions)
  const bosses = asCount(body?.bosses)
  const real = asFiniteNumber(body?.real)
  const mean = asFiniteNumber(body?.mean)
  const sd = asFiniteNumber(body?.sd)
  const p5 = asFiniteNumber(body?.p5)
  const p50 = asFiniteNumber(body?.p50)
  const p95 = asFiniteNumber(body?.p95)
  const low = asFiniteNumber(body?.low)
  const high = asFiniteNumber(body?.high)
  const rank = asFiniteNumber(body?.rank)
  const sessionId = orNull(body?.session_id, asCount)
  const bins = listOf(body?.bins, toBin)
  if (
    !body || times === null || times < 1 || seed === null || sessions === null || bosses === null || real === null
    || mean === null || sd === null || sd < 0 || p5 === null || p50 === null || p95 === null || low === null
    || high === null || rank === null || rank < 0 || rank > 100 || sessionId === undefined || !bins
  ) {
    return null
  }
  return { sessionId, times, seed, sessions, bosses, real, mean, sd, p5, p50, p95, low, high, rank, bins }
}
