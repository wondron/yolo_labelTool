import { asFiniteNumber, asOneOf, untrusted } from '../../shared/lib'
import { WHACK_STAKES, stakeText } from '../whack'
import type {
  ReplayModeWire, ReplayOpWire, ReplayPlanWire, ReplayPlansBodyWire, ReplayPlansResponseWire, ReplayRuleWire,
  ReplaySideWire, ReplayThenKindWire, ReplayThenWire, ReplayWhenKindWire, ReplayWhenWire,
} from './wire'

/**
 * 倍率方案（后端 app/services/whack/stake_rules.py）：起始档、最低档和最高档、余额和止盈止损的限制，加一串
 * 「什么时候 → 倍率怎么变」的规则。每只大怪打完时，从上到下把规则看一遍，成立的都执行，后面的盖过前面的；
 * 档位不会超出最低档和最高档。方案只用来重放保存的对局，不接到实时的打法上。
 */
export type ReplayWhenKind = ReplayWhenKindWire
export type ReplayThenKind = ReplayThenKindWire
export type ReplayOp = ReplayOpWire
export type ReplaySide = ReplaySideWire
export type ReplayMode = ReplayModeWire

/** 条件的十种：前六种看刚打完的这一只，后四种看累计。 */
export const WHEN_KINDS: readonly ReplayWhenKind[] = [
  'timeout', 'kill', 'payout', 'loss', 'gain', 'taps', 'net', 'pnl', 'drawdown', 'high',
]
export const THEN_KINDS: readonly ReplayThenKind[] = ['step', 'set', 'base', 'stop']
export const WHEN_OPS: readonly ReplayOp[] = ['gte', 'lte']
export const WHEN_SIDES: readonly ReplaySide[] = ['loss', 'gain']
export const WHEN_MODES: readonly ReplayMode[] = ['reach', 'back']

// 后端接受的范围（和 stake_rules.py 里的常量同名、同数）
export const MAX_PLANS = 20
export const MAX_RULES = 20
export const NAME_MAX = 40
export const ID_PATTERN = /^[A-Za-z0-9_-]{1,40}$/
/** 满几只 */
export const COUNT_MAX = 50
/** 倍数 */
export const PAYOUT_MAX = 5000
/** 实扣的下数 */
export const TAPS_MAX = 2000
/** 大怪盈亏（次） */
export const NET_MAX = 1_000_000
/** 金额（万）：本场盈亏、回落、止盈止损 */
export const WAN_MAX = 10_000_000
/** 一次升降几档 */
export const STEP_MAX = 5
/** 余额倍数 */
export const BANKROLL_MAX = 1_000_000
/** 赚到本金的百分之几就停（和实时设置里的 stop_gain_pct 一样） */
export const GAIN_PCT_MAX = 10_000
/** 追分的倍数（和实时设置里的 stake_chase 一样） */
export const CHASE_MAX = 100_000

/** 看刚打完的这一只的六种：有「满几只」（count）和「连续 / 累计」（streak）。 */
export function isCountWhen(kind: ReplayWhenKind): kind is 'timeout' | 'kill' | 'payout' | 'loss' | 'gain' | 'taps' {
  return kind === 'timeout' || kind === 'kill' || kind === 'payout' || kind === 'loss' || kind === 'gain' || kind === 'taps'
}

/** 拿这一只的一个数和 value 比的两种：有「至少 / 至多」（op）。 */
export function isCompareWhen(kind: ReplayWhenKind): kind is 'payout' | 'taps' {
  return kind === 'payout' || kind === 'taps'
}

/** 看累计的盈亏到了哪儿的两种：有 side、mode 和「每多这么多再触发一次」（repeat）。 */
export function isTotalWhen(kind: ReplayWhenKind): kind is 'net' | 'pnl' {
  return kind === 'net' || kind === 'pnl'
}

/** 带一个数（value）的五种。 */
export type ReplayValueKind = 'payout' | 'taps' | 'net' | 'pnl' | 'drawdown'

export function isValueWhen(kind: ReplayWhenKind): kind is ReplayValueKind {
  return kind === 'payout' || kind === 'taps' || kind === 'net' || kind === 'pnl' || kind === 'drawdown'
}

/** value 的范围，两头都算在内（和后端一样）。 */
export const WHEN_VALUE_RANGES: Readonly<Record<ReplayValueKind, readonly [number, number]>> = {
  payout: [1, PAYOUT_MAX],
  taps: [1, TAPS_MAX],
  net: [0, NET_MAX],
  pnl: [0, WAN_MAX],
  drawdown: [1, WAN_MAX],
}

/** value 后面跟的单位。 */
export const WHEN_VALUE_UNITS: Readonly<Record<ReplayValueKind, string>> = {
  payout: '倍', taps: '下', net: '次', pnl: '万', drawdown: '万',
}

// --- 下拉里的标签 ---

export const WHEN_KIND_LABELS: Readonly<Record<ReplayWhenKind, string>> = {
  timeout: '这只超时了',
  kill: '这只打掉了',
  payout: '打掉的倍数',
  loss: '这只亏了',
  gain: '这只赚了',
  taps: '这只实扣的下数',
  net: '大怪盈亏（次）',
  pnl: '本场盈亏（万）',
  drawdown: '比最高点回落',
  high: '回到最高点',
}

/** 条件下拉的两组（<optgroup>）；合起来就是 WHEN_KINDS，顺序也一样。 */
export const WHEN_GROUPS: readonly { label: string; kinds: readonly ReplayWhenKind[] }[] = [
  { label: '看这一只', kinds: ['timeout', 'kill', 'payout', 'loss', 'gain', 'taps'] },
  { label: '看累计', kinds: ['net', 'pnl', 'drawdown', 'high'] },
]

export const WHEN_OP_LABELS: Readonly<Record<ReplayOp, string>> = { gte: '至少', lte: '至多' }

/** 满几只前面的下拉：streak 为真是「连续」，为假是「累计」。 */
export const STREAK_LABELS = { streak: '连续', total: '累计' } as const

/** net、pnl 的勾选：只有「亏到」「赚到」后面有。 */
export const REPEAT_LABEL = '每多这么多再触发一次'

/** net、pnl 的下拉：side 和 mode 合成的四种。 */
export type ReplayLine = `${ReplaySide}_${ReplayMode}`
export const WHEN_LINES: readonly ReplayLine[] = ['loss_reach', 'gain_reach', 'loss_back', 'gain_back']
export const WHEN_LINE_LABELS: Readonly<Record<ReplayLine, string>> = {
  loss_reach: '亏到',
  gain_reach: '赚到',
  loss_back: '亏损回到…以内',
  gain_back: '盈利回落到…以内',
}
const LINE_PARTS: Readonly<Record<ReplayLine, readonly [ReplaySide, ReplayMode]>> = {
  loss_reach: ['loss', 'reach'], gain_reach: ['gain', 'reach'], loss_back: ['loss', 'back'], gain_back: ['gain', 'back'],
}

/** 动作下拉的五项：升和降都是 step，看 by 的正负。 */
export type ReplayThenChoice = 'up' | 'down' | 'set' | 'base' | 'stop'
export const THEN_CHOICES: readonly ReplayThenChoice[] = ['up', 'down', 'set', 'base', 'stop']
export const THEN_CHOICE_LABELS: Readonly<Record<ReplayThenChoice, string>> = {
  up: '升', down: '降', set: '设成', base: '回到起始档', stop: '这一场到此为止',
}

// --- 模型 ---

/** 一条规则的条件；这一种用不到的字段留在缺省值上（count 1、streak 真、op gte、value 0、side loss、mode reach、repeat 假）。 */
export interface ReplayWhen {
  kind: ReplayWhenKind
  /** timeout、kill、payout、loss、gain、taps：满几只才触发（1–50）；触发以后从头数 */
  count: number
  /** 同上：真是要连着（中间有一只不成立就从头数），假是累计 */
  streak: boolean
  /** payout、taps：至少，还是至多 */
  op: ReplayOp
  /** payout 倍数、taps 下数、net 次、pnl 万、drawdown 万；可以是小数 */
  value: number
  /** net、pnl：看亏的一边，还是赚的一边 */
  side: ReplaySide
  /** net、pnl：reach 到了 value；back 回到 value 以内 */
  mode: ReplayMode
  /** net、pnl 的 reach：每多 value 再触发一次（一下跨过几格就触发几次）；假：到了触发一次，回去再到再触发 */
  repeat: boolean
}

/** 一条规则的动作；这一种用不到的字段留在缺省值上（by 1、stake 0）。 */
export interface ReplayThen {
  kind: ReplayThenKind
  /** step：升（正数）或降（负数）几档，−5…5，不为 0 */
  by: number
  /** set：设成哪一档（金币），在最低档和最高档之间 */
  stake: number
}

export interface ReplayRule {
  /** 一个方案里不重复；重放的结果按它说是哪条规则触发的 */
  id: string
  /** 关着的规则完全跳过，计数也不动 */
  on: boolean
  when: ReplayWhen
  then: ReplayThen
}

export interface ReplayPlan {
  id: string
  /** 编辑时打的是什么就是什么；发给后端时去掉首尾的空白 */
  name: string
  /** 起始档：每场开始时大怪用的倍率 */
  base: number
  /** 最低档、最高档：规则怎么升降都不出这个范围 */
  floor: number
  cap: number
  /** 余额至少是倍率的这么多倍才用那一档，不够就退一档；0：不管余额 */
  bankroll: number
  /** 本场赚到（亏到）这么多万就停；0：不用 */
  stopGainWan: number
  /** 本场赚到本金的百分之这么多就停；0：不用。和 stopGainWan 都设了时哪个先到按哪个 */
  stopGainPct: number
  stopLossWan: number
  /**
   * 追分：离近的那一条「赚了就停」还差的金币至少是倍率的这么多倍时，往规则给的档上面加档（不超过最高档），
   * 和实时点击时的追分一样；0：不用，没设「赚了就停」时也不追
   */
  chase: number
  /** 从上到下依次看 */
  rules: readonly ReplayRule[]
}

/** 已保存的方案，和后端给的示例（示例不能改，「从示例新建」时换一个新 id）。 */
export interface ReplayPlanBook {
  plans: readonly ReplayPlan[]
  examples: readonly ReplayPlan[]
}

const WHEN_DEFAULTS: Readonly<Omit<ReplayWhen, 'kind'>> = {
  count: 1, streak: true, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false,
}
const THEN_DEFAULTS: Readonly<Omit<ReplayThen, 'kind'>> = { by: 1, stake: 0 }

// --- 读 ---

function asWhole(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function asFlag(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

/** 没带（或是 null）就用缺省的；带了就得读得出来，读不出来给 undefined：整个方案都不要。 */
function orDefault<T>(value: unknown, read: (value: unknown) => T | null, fallback: T): T | undefined {
  if (value === undefined || value === null) return fallback
  const mapped = read(value)
  return mapped === null ? undefined : mapped
}

function toWhen(value: unknown): ReplayWhen | null {
  const body = untrusted<ReplayWhenWire>(value)
  const kind = asOneOf(body?.kind, WHEN_KINDS)
  if (!body || !kind) return null
  // 这种条件用不上的字段不读（带了也当没带），留在缺省值上
  const counted = isCountWhen(kind)
  const total = isTotalWhen(kind)
  const count = counted ? orDefault(body.count, asWhole, WHEN_DEFAULTS.count) : WHEN_DEFAULTS.count
  const streak = counted ? orDefault(body.streak, asFlag, WHEN_DEFAULTS.streak) : WHEN_DEFAULTS.streak
  const op = isCompareWhen(kind) ? orDefault(body.op, entry => asOneOf(entry, WHEN_OPS), WHEN_DEFAULTS.op) : WHEN_DEFAULTS.op
  const amount = isValueWhen(kind) ? orDefault(body.value, asFiniteNumber, WHEN_DEFAULTS.value) : WHEN_DEFAULTS.value
  const side = total ? orDefault(body.side, entry => asOneOf(entry, WHEN_SIDES), WHEN_DEFAULTS.side) : WHEN_DEFAULTS.side
  const mode = total ? orDefault(body.mode, entry => asOneOf(entry, WHEN_MODES), WHEN_DEFAULTS.mode) : WHEN_DEFAULTS.mode
  const repeat = total ? orDefault(body.repeat, asFlag, WHEN_DEFAULTS.repeat) : WHEN_DEFAULTS.repeat
  if (
    count === undefined || streak === undefined || op === undefined || amount === undefined || side === undefined
    || mode === undefined || repeat === undefined
  ) {
    return null
  }
  return { kind, count, streak, op, value: amount, side, mode, repeat }
}

function toThen(value: unknown): ReplayThen | null {
  const body = untrusted<ReplayThenWire>(value)
  const kind = asOneOf(body?.kind, THEN_KINDS)
  if (!body || !kind) return null
  const by = kind === 'step' ? orDefault(body.by, asWhole, THEN_DEFAULTS.by) : THEN_DEFAULTS.by
  const stake = kind === 'set' ? orDefault(body.stake, asWhole, THEN_DEFAULTS.stake) : THEN_DEFAULTS.stake
  if (by === undefined || stake === undefined) return null
  return { kind, by, stake }
}

function toRule(value: unknown): ReplayRule | null {
  const body = untrusted<ReplayRuleWire>(value)
  const when = toWhen(body?.when)
  const then = toThen(body?.then)
  const on = orDefault(body?.on, asFlag, true)
  if (!body || typeof body.id !== 'string' || !when || !then || on === undefined) return null
  return { id: body.id, on, when, then }
}

/**
 * 后端给的一个方案。缺的字段补缺省的（规则里按种类省掉的那些、余额倍数 100、止盈止损 0、追分 0、没有规则）；形状不对
 * （不是对象，没有 id、名字或三个档，哪个字段不是该有的那种东西，不认识的条件或动作）为 null。数在不在范围里
 * 这里不管，那是 planProblem 的事。
 */
export function toReplayPlan(value: unknown): ReplayPlan | null {
  const body = untrusted<ReplayPlanWire>(value)
  const base = asWhole(body?.base)
  const floor = asWhole(body?.floor)
  const cap = asWhole(body?.cap)
  if (!body || typeof body.id !== 'string' || typeof body.name !== 'string' || base === null || floor === null || cap === null) {
    return null
  }
  const bankroll = orDefault(body.bankroll, asWhole, 100)
  const stopGainWan = orDefault(body.stop_gain_wan, asWhole, 0)
  const stopGainPct = orDefault(body.stop_gain_pct, asWhole, 0)
  const stopLossWan = orDefault(body.stop_loss_wan, asWhole, 0)
  const chase = orDefault(body.chase, asWhole, 0)
  if (
    bankroll === undefined || stopGainWan === undefined || stopGainPct === undefined || stopLossWan === undefined
    || chase === undefined
  ) {
    return null
  }
  const rules: ReplayRule[] = []
  if (body.rules !== undefined && body.rules !== null) {
    if (!Array.isArray(body.rules)) return null
    for (const entry of body.rules as unknown[]) {
      const rule = toRule(entry)
      if (!rule) return null
      rules.push(rule)
    }
  }
  return { id: body.id, name: body.name, base, floor, cap, bankroll, stopGainWan, stopGainPct, stopLossWan, chase, rules }
}

function toPlans(value: unknown): ReplayPlan[] | null {
  if (!Array.isArray(value)) return null
  const plans: ReplayPlan[] = []
  for (const entry of value as unknown[]) {
    const plan = toReplayPlan(entry)
    if (!plan) return null
    plans.push(plan)
  }
  return plans
}

/** GET、PUT /api/whack/replay/plans 的回答；有一个方案读不出来，整个都不要。 */
export function toReplayPlanBook(value: unknown): ReplayPlanBook | null {
  const body = untrusted<ReplayPlansResponseWire>(value)
  const plans = toPlans(body?.plans)
  const examples = toPlans(body?.examples)
  if (!plans || !examples) return null
  return { plans, examples }
}

// --- 写 ---

function toWhenWire(when: ReplayWhen): ReplayWhenWire {
  const { kind } = when
  if (isCompareWhen(kind)) return { kind, op: when.op, value: when.value, count: when.count, streak: when.streak }
  if (isCountWhen(kind)) return { kind, count: when.count, streak: when.streak }
  if (isTotalWhen(kind)) return { kind, side: when.side, mode: when.mode, value: when.value, repeat: when.repeat }
  if (kind === 'drawdown') return { kind, value: when.value }
  return { kind }
}

function toThenWire(then: ReplayThen): ReplayThenWire {
  if (then.kind === 'step') return { kind: 'step', by: then.by }
  if (then.kind === 'set') return { kind: 'set', stake: then.stake }
  return { kind: then.kind }
}

function toRuleWire(rule: ReplayRule): ReplayRuleWire {
  return { id: rule.id, on: rule.on, when: toWhenWire(rule.when), then: toThenWire(rule.then) }
}

/** 发给后端的方案，就是后端的规范形式：条件和动作只带那一种用得上的字段，名字去掉首尾的空白。 */
export function toPlanWire(plan: ReplayPlan): ReplayPlanWire {
  return {
    id: plan.id,
    name: plan.name.trim(),
    base: plan.base,
    floor: plan.floor,
    cap: plan.cap,
    bankroll: plan.bankroll,
    stop_gain_wan: plan.stopGainWan,
    stop_gain_pct: plan.stopGainPct,
    stop_loss_wan: plan.stopLossWan,
    chase: plan.chase,
    rules: plan.rules.map(toRuleWire),
  }
}

/** PUT /api/whack/replay/plans 的请求体：整份替换。 */
export function toPlansBody(plans: readonly ReplayPlan[]): ReplayPlansBodyWire {
  return { plans: plans.map(toPlanWire) }
}

/**
 * 两个方案的内容是不是一样，用来看有没有没保存的修改。比的是发给后端的那一份：名字首尾的空白、那一种条件或
 * 动作用不上的字段不算。两个都是 null（不套规则）也算一样。
 */
export function samePlan(a: ReplayPlan | null, b: ReplayPlan | null): boolean {
  if (a === null || b === null) return a === b
  return a === b || JSON.stringify(toPlanWire(a)) === JSON.stringify(toPlanWire(b))
}

// --- 校验 ---

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

/**
 * 方案这一层的形状：id 和名字是文字，八个数都是数，规则是一个列表。是数就行：不是整数、出了范围的，后面各有
 * 各的那句话（后端也是这样：3.5 算一个数，只是哪个范围里都没有它）。
 */
function planShaped(value: unknown): boolean {
  if (!isRecord(value)) return false
  const numbers = [
    value.base, value.floor, value.cap, value.bankroll, value.stopGainWan, value.stopGainPct, value.stopLossWan, value.chase,
  ]
  return typeof value.id === 'string' && typeof value.name === 'string' && Array.isArray(value.rules)
    && numbers.every(entry => typeof entry === 'number')
}

/** 一条规则这一层的形状：id 合格，开关是 true 或 false，条件和动作各是一个写着种类的对象。 */
function ruleShaped(value: unknown): boolean {
  return isRecord(value) && typeof value.id === 'string' && ID_PATTERN.test(value.id) && typeof value.on === 'boolean'
    && isRecord(value.when) && typeof value.when.kind === 'string'
    && isRecord(value.then) && typeof value.then.kind === 'string'
}

const BAD_SHAPE = '格式不对'

/** low 到 high 之间的整数，两头都算在内；小数、NaN 都不是。 */
function wholeWithin(value: number, low: number, high: number): boolean {
  return Number.isInteger(value) && value >= low && value <= high
}

/** value 出了范围时说的是什么数；金额带「万」。 */
const VALUE_WORDS: Readonly<Record<ReplayValueKind, readonly [what: string, unit: string]>> = {
  payout: ['倍数', ''], taps: ['下数', ''], net: ['次数', ''], pnl: ['金额', '万'], drawdown: ['金额', '万'],
}

/** 这一种条件用得上的字段是不是该有的那种东西（内容还没看）；别的字段后端不读，这里也不看。 */
function whenShaped(when: ReplayWhen): boolean {
  const { kind } = when
  return (!isCountWhen(kind) || (typeof when.count === 'number' && typeof when.streak === 'boolean'))
    && (!isCompareWhen(kind) || WHEN_OPS.includes(when.op))
    && (!isTotalWhen(kind)
      || (WHEN_SIDES.includes(when.side) && WHEN_MODES.includes(when.mode) && typeof when.repeat === 'boolean'))
    && (!isValueWhen(kind) || typeof when.value === 'number')
}

function thenShaped(then: ReplayThen): boolean {
  return (then.kind !== 'step' || typeof then.by === 'number') && (then.kind !== 'set' || typeof then.stake === 'number')
}

/** 条件的内容：满几只 → 数的范围 → 「每多这么多再触发一次」。 */
function whenProblem(when: ReplayWhen): string | null {
  const { kind, value } = when
  if (isCountWhen(kind) && !wholeWithin(when.count, 1, COUNT_MAX)) return `满几只要在 1 到 ${COUNT_MAX} 之间`
  if (isValueWhen(kind)) {
    const [low, high] = WHEN_VALUE_RANGES[kind]
    const [what, unit] = VALUE_WORDS[kind]
    // 写成「不在里面」：NaN 哪里都不在
    if (!(value >= low && value <= high)) return `${what}要在 ${low} 到 ${high} ${unit}之间`
  }
  if (isTotalWhen(kind) && when.repeat) {
    if (when.mode === 'back') return `「回到…以内」不能和「${REPEAT_LABEL}」一起用`
    if (value < 1) return `「${REPEAT_LABEL}」的数不能小于 1`
  }
  return null
}

/** 动作的内容：升降几档，或者要设成的那一档。 */
function thenProblem(then: ReplayThen, plan: Pick<ReplayPlan, 'floor' | 'cap'>): string | null {
  if (then.kind === 'step' && (then.by === 0 || !wholeWithin(then.by, -STEP_MAX, STEP_MAX))) {
    return `升降的档数要在 1 到 ${STEP_MAX} 之间`
  }
  if (then.kind === 'set' && !(WHACK_STAKES.includes(then.stake) && wholeWithin(then.stake, plan.floor, plan.cap))) {
    return '要设成的档不在最低档和最高档之间'
  }
  return null
}

/** 一条形状对了的规则：先认条件和动作的种类，再看字段是不是该有的那种东西，再看条件的内容，最后看动作的内容。 */
function ruleProblem(rule: ReplayRule, plan: Pick<ReplayPlan, 'floor' | 'cap'>): string | null {
  if (!WHEN_KINDS.includes(rule.when.kind)) return '不认识的条件'
  if (!THEN_KINDS.includes(rule.then.kind)) return '不认识的动作'
  if (!whenShaped(rule.when) || !thenShaped(rule.then)) return BAD_SHAPE
  return whenProblem(rule.when) ?? thenProblem(rule.then, plan)
}

/**
 * 这个方案第一处不合格的地方，文字和后端 stake_rules.plan_from_json 抛的那一句一字不差；没问题为 null。
 * 规则里的问题前面带着「第 N 条规则：」。不合格的方案不发去重放，也不能保存。
 *
 * 看的先后也和后端一样，这样有几处不对时两边说的是同一句：方案的形状 → 名字 → id → 起始档、最低档、最高档 →
 * 三个档的大小 → 余额倍数 → 赚到多少万、赚到本金的百分之几、亏到多少万就停 → 追分 → 规则的条数 → 每条规则的形状
 * → 规则的 id 重复 → 一条一条看内容。
 */
export function planProblem(plan: ReplayPlan): string | null {
  if (!planShaped(plan)) return '方案的格式不对'
  const name = plan.name.trim()
  if (!name) return '方案要有名字'
  // 按字数，不按 UTF-16 的码元数：和后端的 len() 一样
  if ([...name].length > NAME_MAX) return `方案名最多 ${NAME_MAX} 个字`
  if (!ID_PATTERN.test(plan.id)) return '方案的 id 不合格'
  if (!WHACK_STAKES.includes(plan.base)) return '起始档要是游戏里有的档'
  if (!WHACK_STAKES.includes(plan.floor)) return '最低档要是游戏里有的档'
  if (!WHACK_STAKES.includes(plan.cap)) return '最高档要是游戏里有的档'
  if (plan.floor > plan.base) return '最低档不能高于起始档'
  if (plan.cap < plan.base) return '最高档不能低于起始档'
  if (!wholeWithin(plan.bankroll, 0, BANKROLL_MAX)) return `余额倍数要在 0 到 ${BANKROLL_MAX} 之间`
  if (!wholeWithin(plan.stopGainWan, 0, WAN_MAX)) return `赚到多少万就停要在 0 到 ${WAN_MAX} 之间`
  if (!wholeWithin(plan.stopGainPct, 0, GAIN_PCT_MAX)) return `赚到本金的百分之几就停要在 0 到 ${GAIN_PCT_MAX} 之间`
  if (!wholeWithin(plan.stopLossWan, 0, WAN_MAX)) return `亏到多少万就停要在 0 到 ${WAN_MAX} 之间`
  if (!wholeWithin(plan.chase, 0, CHASE_MAX)) return `追分的倍数要在 0 到 ${CHASE_MAX} 之间`
  if (plan.rules.length > MAX_RULES) return `规则最多 ${MAX_RULES} 条`
  for (const [index, rule] of plan.rules.entries()) {
    if (!ruleShaped(rule)) return `第 ${index + 1} 条规则：${BAD_SHAPE}`
  }
  if (new Set(plan.rules.map(rule => rule.id)).size < plan.rules.length) return '规则的 id 重复了'
  for (const [index, rule] of plan.rules.entries()) {
    const problem = ruleProblem(rule, plan)
    if (problem) return `第 ${index + 1} 条规则：${problem}`
  }
  return null
}

/**
 * 整份方案（要保存的那一份）第一处不合格的地方，和后端 PUT 时说的一样：先一个一个方案看（不止一个方案时前面带着
 * 「第 N 个方案：」），再看个数和 id 重不重复。没问题为 null。
 */
export function plansProblem(plans: readonly ReplayPlan[]): string | null {
  for (const [index, plan] of plans.entries()) {
    const problem = planProblem(plan)
    if (problem) return plans.length > 1 ? `第 ${index + 1} 个方案：${problem}` : problem
  }
  if (plans.length > MAX_PLANS) return `方案最多 ${MAX_PLANS} 个`
  if (new Set(plans.map(plan => plan.id)).size !== plans.length) return '方案的 id 重复了'
  return null
}

// --- 造东西 ---

function randomText(length: number): string {
  const random = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID().replace(/-/g, '')
    : Math.random().toString(36).slice(2) + Date.now().toString(36)
  return random.slice(0, length)
}

/** 一个新方案的 id（「p-」加 8 个字母数字）；taken：已经用掉的 id，不会和它们重复。 */
export function newPlanId(taken: Iterable<string>): string {
  const used = new Set(taken)
  for (;;) {
    const id = `p-${randomText(8)}`
    if (!used.has(id)) return id
  }
}

/** 这个方案里一条新规则的 id：「r」加一个数，比已有的都大（删掉中间的一条再加，不会用回它的 id）。 */
export function newRuleId(plan: Pick<ReplayPlan, 'rules'>): string {
  const used = new Set(plan.rules.map(rule => rule.id))
  let top = 0
  for (const id of used) {
    const match = /^r(\d{1,9})$/.exec(id)
    if (match) top = Math.max(top, Number(match[1]))
  }
  let id = `r${top + 1}`
  while (used.has(id)) {
    top += 1
    id = `r${top + 1}`
  }
  return id
}

/** 新选一种条件时 value 先写的数。 */
const VALUE_START: Readonly<Record<ReplayValueKind, number>> = { payout: 300, taps: 150, net: 300, pnl: 2000, drawdown: 3000 }

/** 一个新的这种条件：满 1 只、连续、至少、亏到，数先写一个常用的（带数的那几种），都存得了。 */
export function blankWhen(kind: ReplayWhenKind): ReplayWhen {
  return { ...WHEN_DEFAULTS, kind, value: isValueWhen(kind) ? VALUE_START[kind] : WHEN_DEFAULTS.value }
}

/**
 * 空白方案：名字「新方案」，起始档 50,000、最低档 10,000、最高档 200,000，余额倍数 100，不设止盈止损，不追分，
 * 没有规则。
 */
export function blankPlan(taken: Iterable<string>): ReplayPlan {
  return {
    id: newPlanId(taken), name: '新方案', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0,
    stopGainPct: 0, stopLossWan: 0, chase: 0, rules: [],
  }
}

/** 加一条规则时先给的：这只超时了 → 升 1 档，开着。 */
export function blankRule(plan: Pick<ReplayPlan, 'rules'>): ReplayRule {
  return { id: newRuleId(plan), on: true, when: blankWhen('timeout'), then: { kind: 'step', ...THEN_DEFAULTS } }
}

function copyRules(rules: readonly ReplayRule[]): ReplayRule[] {
  return rules.map(rule => ({ ...rule, when: { ...rule.when }, then: { ...rule.then } }))
}

const COPY_SUFFIX = ' 副本'

/** 复制一个方案：换一个新 id，名字后面加「 副本」（原来的名字太长时截短，加上以后还在 40 个字以内）。 */
export function copyPlan(plan: ReplayPlan, taken: Iterable<string>): ReplayPlan {
  const room = NAME_MAX - [...COPY_SUFFIX].length
  const name = [...plan.name.trim()].slice(0, room).join('').trimEnd()
  return { ...plan, id: newPlanId(taken), name: `${name}${COPY_SUFFIX}`, rules: copyRules(plan.rules) }
}

/** 从示例新建：内容和名字照示例，换一个新 id。 */
export function fromExample(example: ReplayPlan, taken: Iterable<string>): ReplayPlan {
  return { ...example, id: newPlanId(taken), rules: copyRules(example.rules) }
}

// --- 改种类时把字段归位 ---

/**
 * 换成另一种条件：两种都用的字段留着（满几只和连续 / 累计；倍数和下数之间还有至少 / 至多；大怪盈亏和本场盈亏之间
 * 是亏到 / 赚到那一项和「每多这么多再触发一次」），数不是一回事，重新写一个常用的；别的字段回到缺省值。
 */
export function changeWhenKind(when: ReplayWhen, kind: ReplayWhenKind): ReplayWhen {
  if (when.kind === kind) return when
  const next = blankWhen(kind)
  if (isCountWhen(kind) && isCountWhen(when.kind)) {
    next.count = when.count
    next.streak = when.streak
    if (isCompareWhen(kind) && isCompareWhen(when.kind)) next.op = when.op
  }
  if (isTotalWhen(kind) && isTotalWhen(when.kind)) {
    next.side = when.side
    next.mode = when.mode
    next.repeat = when.repeat
  }
  return next
}

/** 换成另一种动作：字段回到缺省值；设成某一档时先用这个方案的起始档。 */
export function changeThenKind(then: ReplayThen, kind: ReplayThenKind, plan: Pick<ReplayPlan, 'base'>): ReplayThen {
  if (then.kind === kind) return then
  return { kind, ...THEN_DEFAULTS, stake: kind === 'set' ? plan.base : THEN_DEFAULTS.stake }
}

/** net、pnl 的下拉现在选的是哪一项。 */
export function lineOf(when: Pick<ReplayWhen, 'side' | 'mode'>): ReplayLine {
  return `${when.side}_${when.mode}`
}

/** net、pnl 的下拉选了另一项；「回到…以内」没有「每多这么多再触发一次」，换过去时把它去掉。 */
export function withLine(when: ReplayWhen, line: ReplayLine): ReplayWhen {
  const [side, mode] = LINE_PARTS[line]
  return { ...when, side, mode, repeat: mode === 'reach' && when.repeat }
}

/** 动作下拉现在选的是哪一项。 */
export function thenChoiceOf(then: ReplayThen): ReplayThenChoice {
  if (then.kind === 'step') return then.by < 0 ? 'down' : 'up'
  return then.kind
}

/** 动作下拉选了另一项：升和降之间换时档数留着，别的照 changeThenKind。 */
export function changeThenChoice(then: ReplayThen, choice: ReplayThenChoice, plan: Pick<ReplayPlan, 'base'>): ReplayThen {
  if (thenChoiceOf(then) === choice) return then
  if (choice !== 'up' && choice !== 'down') return changeThenKind(then, choice, plan)
  const size = then.kind === 'step' && then.by !== 0 ? Math.abs(then.by) : THEN_DEFAULTS.by
  return { kind: 'step', ...THEN_DEFAULTS, by: choice === 'up' ? size : -size }
}

/** 「设成」能选的档：最低档到最高档之间的那几档，从低到高。 */
export function stakesWithin(plan: Pick<ReplayPlan, 'floor' | 'cap'>): number[] {
  return WHACK_STAKES.filter(stake => stake >= plan.floor && stake <= plan.cap)
}

// --- 找规则 ---

/** 方案里这个 id 的规则；没有（方案改过了，结果还是改之前的）为 null。 */
export function findRule(plan: Pick<ReplayPlan, 'rules'> | null, ruleId: string): ReplayRule | null {
  return plan?.rules.find(rule => rule.id === ruleId) ?? null
}

/** 这条规则在方案里是第几条，从 1 起；方案里没有它为 null。 */
export function ruleNumber(plan: Pick<ReplayPlan, 'rules'> | null, ruleId: string): number | null {
  const index = plan ? plan.rules.findIndex(rule => rule.id === ruleId) : -1
  return index >= 0 ? index + 1 : null
}

// --- 一句话 ---

/** 句子里的数：带千分位，小数照写（最多 4 位）。 */
function numberText(value: number): string {
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
}

/** 条件，一句话：「大怪超时」「连续 2 只超时」「打出至少 300 倍」「大怪盈亏每多亏 300 次」「本场亏到 2,000 万」。 */
export function whenSentence(when: ReplayWhen): string {
  // 满 1 只：每一只都算，连续和累计是一回事
  const many = when.count > 1
  const how = when.streak ? '连续' : '累计'
  const run = `${how} ${numberText(when.count)} 只`
  const value = numberText(when.value)
  const op = WHEN_OP_LABELS[when.op] ?? ''
  const loss = when.side === 'loss'
  switch (when.kind) {
    case 'timeout':
      return many ? `${run}超时` : '大怪超时'
    case 'kill':
      return many ? `${how}打掉 ${numberText(when.count)} 只` : '打掉大怪'
    case 'payout':
      return `${many ? run : ''}打出${op} ${value} 倍`
    case 'loss':
      return many ? `${run}亏` : '这只亏了'
    case 'gain':
      return many ? `${run}赚` : '这只赚了'
    case 'taps':
      return `${many ? run : '一只'}实扣${op} ${value} 下`
    case 'net':
      if (when.mode === 'back') return `大怪盈亏的${loss ? '亏损回到' : '盈利回落到'} ${value} 次以内`
      return `大怪盈亏${when.repeat ? '每多' : ''}${loss ? '亏' : '赚'}${when.repeat ? '' : '到'} ${value} 次`
    case 'pnl':
      if (when.mode === 'back') return `本场${loss ? '亏损回到' : '盈利回落到'} ${value} 万以内`
      return `本场${when.repeat ? '每多' : ''}${loss ? '亏' : '赚'}${when.repeat ? '' : '到'} ${value} 万`
    case 'drawdown':
      return `比本场最高点回落 ${value} 万`
    case 'high':
      return '回到本场最高点'
  }
}

/** 动作，一句话：「升 1 档」「降 2 档」「设成 200,000」「回到起始档」「这一场到此为止」。 */
export function thenSentence(then: ReplayThen): string {
  switch (then.kind) {
    case 'step':
      return `${then.by < 0 ? '降' : '升'} ${Math.abs(then.by)} 档`
    case 'set':
      return `设成 ${stakeText(then.stake)}`
    case 'base':
      return '回到起始档'
    case 'stop':
      return '这一场到此为止'
  }
}

/** 一条规则，一句话：条件 → 动作。 */
export function ruleSentence(rule: Pick<ReplayRule, 'when' | 'then'>): string {
  return `${whenSentence(rule.when)} → ${thenSentence(rule.then)}`
}
