import { RESULT_LABELS, moneyText, payoutText, percent, stakeText } from '../../entities/whack'
import {
  REPLAY_SERIES_LABELS, findRule, ledgerGain, returnRate, ruleNumber, ruleSentence,
  type ReplayAll, type ReplayAllRow, type ReplayBoss, type ReplayBossLedger, type ReplayFire, type ReplayPayoutNote,
  type ReplayPlan, type ReplayRun, type ReplaySkipped, type ReplayStopWhy, type ReplaySum,
} from '../../entities/whack-replay'
import { count, durationText, gainScale, textWidth, type GainScale } from '../whack-stats'

/**
 * 「来财复盘」两张表里的字和几何：这一场的每一只大怪（BossTable.tsx），和同一个方案重放全部场次（AllSessions.tsx）。
 * 除了最后的 revealRow 要碰页面上的元素，别的都是纯函数。
 *
 * 三份数的叫法是固定的：实际、只用起始档、规则下。金额是金币，时刻是那一场开始后的秒数。
 */

// --- 每一只大怪：一格一格写什么 ---

/** 这次重放有没有规则那一半：没有方案时表格不出「规则下」「触发」两列。看的是结果，不是现在选着的方案。 */
export function hasRuleSide(run: Pick<ReplayRun, 'rule'>): boolean {
  return run.rule !== null
}

/** 结果那一格：打掉 / 被抢 / 超时 / 不确定；不确定但奖励是我们的，后面跟一句「（算我们打掉）」。 */
export function resultParts(boss: Pick<ReplayBoss, 'result' | 'ours'>): { label: string; note: string } {
  return { label: RESULT_LABELS[boss.result], note: boss.result === 'uncertain' && boss.ours ? '（算我们打掉）' : '' }
}

/** 「141 / 149」：扣了钱的下数 / 发出的下数。 */
export function paidOfSent(boss: Pick<ReplayBoss, 'paid' | 'sent'>): string {
  return `${count(boss.paid)} / ${count(boss.sent)}`
}

/** 倍数旁边的记号是什么意思：鼠标停在那一格上说的。 */
export const PAYOUT_NOTES: Readonly<Record<ReplayPayoutNote, string>> = {
  estimated: '奖励没读到，按同类的平均倍数补的',
  odd: '倍数不是整数，记录可能有错',
  refigured: '倍数按打掉那一下的档重算过',
}

/**
 * 倍数那一格：补的前面加「约」，不是整数的后面加「?」，重算过的只在提示里说。不是我们打掉的没有倍数，空着。
 */
export function bossPayout(boss: Pick<ReplayBoss, 'payout' | 'payoutNote' | 'ours'>): { text: string; title: string } {
  if (boss.payout === null) return { text: boss.ours ? '—' : '', title: '' }
  const text = payoutText(boss.payout)
  const note = boss.payoutNote
  return {
    text: note === 'estimated' ? `约 ${text}` : note === 'odd' ? `${text}?` : text,
    title: note === null ? '' : PAYOUT_NOTES[note],
  }
}

/** 一只在一种打法里的账，写成两段：用的档，和这只的金币盈亏。 */
export interface LedgerText {
  /** 「100,000」；用了不止一档时是用得最多的那一档，后面加「等」。 */
  stake: string
  /** 拿回的 − 扣的，带正负号：「−1,410万」。 */
  gain: string
}

export function ledgerText(ledger: ReplayBossLedger): LedgerText {
  return { stake: `${stakeText(ledger.stake)}${ledger.mixed ? ' 等' : ''}`, gain: moneyText(ledgerGain(ledger), true) }
}

/** 用了不止一档时那一格的提示。 */
export const MIXED_TITLE = '这只用了不止一档，写的是用得最多的那一档'

/** 「规则下」那一格：规则下没打、全照实际，或者它自己的账。 */
export type RuleSide =
  | { kind: 'none'; text: string; title: string }
  | { kind: 'same'; text: string; title: string }
  | { kind: 'own'; ledger: LedgerText; mixed: boolean }

export function ruleSide(boss: Pick<ReplayBoss, 'rule' | 'controlled'>): RuleSide {
  if (boss.rule === null) return { kind: 'none', text: '没打', title: '规则已经停了，这只在规则下没打' }
  if (boss.controlled === 0) {
    return { kind: 'same', text: '照实际', title: '这只的点击都不归规则管（不是独自打大怪时点的），照实际' }
  }
  return { kind: 'own', ledger: ledgerText(boss.rule), mixed: boss.rule.mixed }
}

/** 「触发」那一格里的一个小标签：一条规则。 */
export interface FiredTag {
  ruleId: string
  /** 这条规则在方案里是第几条；哪儿都查不到时是「?」。 */
  label: string
  /** 鼠标停在上面说的：这条规则的一句话。 */
  title: string
}

/**
 * 这只判定时触发的规则，按执行的先后。序号按现在的方案；方案改过、里面已经没有它时（结果还是改之前的），
 * 按算这次结果时的先后（`fires` 和那时的方案同一个顺序）。
 */
export function firedTags(
  fired: readonly string[], plan: Pick<ReplayPlan, 'rules'> | null, fires: readonly ReplayFire[],
): FiredTag[] {
  return fired.map(ruleId => {
    const rule = findRule(plan, ruleId)
    const then = fires.findIndex(fire => fire.ruleId === ruleId)
    const at = ruleNumber(plan, ruleId) ?? (then >= 0 ? then + 1 : null)
    const label = at === null ? '?' : String(at)
    if (rule) return { ruleId, label, title: `第 ${label} 条规则：${ruleSentence(rule)}` }
    return {
      ruleId, label,
      title: at === null ? '方案改过了，现在的方案里没有这条规则' : `第 ${label} 条规则（方案改过了，现在的方案里没有它）`,
    }
  })
}

/**
 * 哪几只判定以后档位变了、变成了哪一档（大怪的 id → 档）。规则是按判定的先后一只一只看的，表格是按开打的先后排的，
 * 两只大怪叠在一起时先后可能不一样：这里按判定的先后比。`base`：方案的起始档，第一只判定之前用的就是它；
 * 不知道（null）时，第一只触发了规则的就当成变了。触发了规则而档位没动的（已经在最高档还要升）不在里面。
 */
export function stakeMoves(
  bosses: readonly Pick<ReplayBoss, 'id' | 'tDecided' | 'fired' | 'stakeAfter'>[], base: number | null,
): Map<number, number> {
  const moves = new Map<number, number>()
  const settled = bosses
    .map((boss, index) => ({ boss, index }))
    .sort((one, other) => one.boss.tDecided - other.boss.tDecided || one.index - other.index)
  let before = base
  for (const { boss } of settled) {
    const after = boss.stakeAfter
    // 没有方案，或者规则已经停了
    if (after === null) continue
    if (boss.fired.length > 0 && after !== before) moves.set(boss.id, after)
    before = after
  }
  return moves
}

// --- 行和柱：键盘、滚动 ---

/**
 * 方向键、Home、End 把第 `index` 个换到第几个；别的键、或者一个都没有时为 null。`index` 是 −1：还没选，
 * 往后从第一个起，往前从最后一个起。表格的行用 ↑ ↓（rows），柱图的柱用 ← →（bars）。
 */
export function stepIndex(key: string, index: number, size: number, axis: 'rows' | 'bars'): number | null {
  if (size <= 0) return null
  const [back, forward] = axis === 'rows' ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight']
  const last = size - 1
  if (key === forward) return index < 0 ? 0 : Math.min(last, index + 1)
  if (key === back) return index < 0 ? last : Math.max(0, index - 1)
  if (key === 'Home') return 0
  if (key === 'End') return last
  return null
}

/**
 * 要让 [from, to] 这一段在滚动容器里看得见，容器该滚到哪儿；已经看得见为 null。`at`：容器现在滚到哪儿；
 * `size`：看得见的那一截多长；`lead`：那一截开头被挡住的（吸顶的表头）。
 */
export function scrollInto(from: number, to: number, at: number, size: number, lead = 0): number | null {
  if (from < at + lead) return Math.max(0, from - lead)
  if (to > at + size) return to - size
  return null
}

// --- 全部场次：字 ---

/** 「规则下 − 只用起始档」在页面上的叫法。 */
export const EDGE_LABEL = '规则带来的'

/** 规则提前停的原因，表格里的短写。 */
export const STOP_SHORT: Readonly<Record<ReplayStopWhy, string>> = { rule: '规则', gain: '止盈', loss: '止损', broke: '余额' }

/** 同上，完整的一句（鼠标停在短写上说的）。这里只知道原因，不知道是哪条规则。 */
export const STOP_NOTES: Readonly<Record<ReplayStopWhy, string>> = {
  rule: '有规则说到此为止',
  gain: '赚到了设的数',
  loss: '再点一下就亏到设的数',
  broke: '余额不够点一下',
}

/** 金币，带正负号；没有（那一场没读到余额）写「—」。 */
export function moneyOrDash(value: number | null): string {
  return value === null ? '—' : moneyText(value, true)
}

/** 一场是什么时候开始的，本地时间：「12/24 07:15」；不是时间时照原样给。 */
export function startedShort(startedAt: string): string {
  const started = new Date(startedAt)
  if (Number.isNaN(started.getTime())) return startedAt
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${started.getMonth() + 1}/${started.getDate()} ${pad(started.getHours())}:${pad(started.getMinutes())}`
}

/** 「用了 5.3 秒」。 */
export function tookText(ms: number): string {
  const seconds = Math.max(0, ms) / 1000
  return seconds < 0.05 ? '用了不到 0.1 秒' : `用了 ${seconds.toFixed(1)} 秒`
}

/** 为什么现在不能重放全部场次：没有方案，或者方案不合格（`problem` 是那句话）；可以时为 null。 */
export function runBlocked(plan: ReplayPlan | null, problem: string | null): string | null {
  if (plan === null) return '先在右边选一个方案'
  if (problem !== null) return `右边的方案还不合格：${problem}`
  return null
}

/** 表格里的先后：最新的在前。不动原来的数组。 */
export function newestFirst(rows: readonly ReplayAllRow[]): ReplayAllRow[] {
  return [...rows].sort((one, other) => other.id - one.id)
}

/** 图上的先后：从早到晚。不动原来的数组。 */
export function oldestFirst(rows: readonly ReplayAllRow[]): ReplayAllRow[] {
  return [...rows].sort((one, other) => one.id - other.id)
}

/**
 * 「没算：正在打的第 232 场；重放不了的 5 场。」；都算了为空串。重放不了的：没有独自打大怪的点击（没有归规则
 * 管的），或者一笔余额都没读到（没有可以对着算的实际曲线）。
 */
export function skippedText(skipped: readonly ReplaySkipped[]): string {
  const running = skipped.filter(entry => entry.why === 'running').map(entry => entry.id)
  const empty = skipped.filter(entry => entry.why === 'empty')
  const parts: string[] = []
  if (running.length > 0) parts.push(`正在打的第 ${running.join('、')} 场`)
  if (empty.length > 0) parts.push(`重放不了的 ${count(empty.length)} 场`)
  return parts.length > 0 ? `没算：${parts.join('；')}。` : ''
}

/** 重放不了的是哪几场、为什么（鼠标停在「没算」那一句上说的）；没有为空串。 */
export function skippedTitle(skipped: readonly ReplaySkipped[]): string {
  const empty = skipped.filter(entry => entry.why === 'empty').map(entry => entry.id).sort((one, other) => one - other)
  return empty.length > 0
    ? `重放不了的（没有独自打大怪的点击，或者一笔余额都没读到）：第 ${empty.join('、')} 场`
    : ''
}

/** 规则带来的合计：规则下合计 − 只用起始档合计；有一边没有为 null。 */
export function edgeTotal(total: { base: Pick<ReplaySum, 'gain'>; rule: Pick<ReplaySum, 'gain'> }): number | null {
  return total.base.gain === null || total.rule.gain === null ? null : total.rule.gain - total.base.gain
}

/** 规则下合计 − 实际合计；有一边没有为 null。 */
export function actualTotal(total: { actual: Pick<ReplaySum, 'gain'>; rule: Pick<ReplaySum, 'gain'> }): number | null {
  return total.actual.gain === null || total.rule.gain === null ? null : total.rule.gain - total.actual.gain
}

/**
 * 方案里有没有开着的规则。没有时「规则下」和「只用起始档」每一场都是同一个数：起始档、余额倍数、止盈止损、追分
 * 两边都算，规则带来的都是 0。不知道是哪个方案（null）时当有。
 */
export function hasLiveRules(plan: Pick<ReplayPlan, 'rules'> | null): boolean {
  return plan === null || plan.rules.some(rule => rule.on)
}

/** 每一场规则下和实际比：多赚的、少赚的、一样的场次数，和有一边没读到余额、比不了的。 */
export interface ActualCompare {
  ahead: number
  behind: number
  even: number
  blind: number
}

export function actualCompare(rows: readonly Pick<ReplayAllRow, 'actual' | 'rule'>[]): ActualCompare {
  const tally = { ahead: 0, behind: 0, even: 0, blind: 0 }
  for (const row of rows) {
    if (row.actual === null || row.rule === null) tally.blind += 1
    else if (row.rule > row.actual) tally.ahead += 1
    else if (row.rule < row.actual) tally.behind += 1
    else tally.even += 1
  }
  return tally
}

/** 规则下每一种停法各有几场；none 是没提前停、打到了最后。 */
export type StopTally = Readonly<Record<ReplayStopWhy | 'none', number>>

export function stopTally(rows: readonly Pick<ReplayAllRow, 'stopped'>[]): StopTally {
  const tally = { rule: 0, gain: 0, loss: 0, broke: 0, none: 0 }
  for (const row of rows) tally[row.stopped ?? 'none'] += 1
  return tally
}

/** 停法在提示里的叫法，按这个先后列。 */
const TALLY_NAMES: readonly (readonly [keyof StopTally, string])[] = [
  ['gain', '止盈'], ['loss', '止损'], ['broke', '余额不够点一下'], ['rule', '规则说到此为止'], ['none', '打到了最后'],
]

/** 「止盈 83 场，止损 53 场，余额不够点一下 2 场，打到了最后 8 场」：没有的那几种不说；一场都没有为空串。 */
export function stopBreakdown(tally: StopTally): string {
  return TALLY_NAMES.filter(([key]) => tally[key] > 0).map(([key, name]) => `${name} ${count(tally[key])} 场`).join('，')
}

/** 方案的「赚了就停」：「赚到 4,000 万」「赚到本金的 18%」「赚到 4,000 万或本金的 18%」；没设为 null。 */
export function gainStopText(plan: Pick<ReplayPlan, 'stopGainWan' | 'stopGainPct'>): string | null {
  // 数字前后空一格：「赚到 4,000 万」「赚到本金的 18%」
  const parts = [
    plan.stopGainWan > 0 ? ` ${count(plan.stopGainWan)} 万` : '',
    plan.stopGainPct > 0 ? `本金的 ${count(plan.stopGainPct)}%` : '',
  ].filter(Boolean)
  return parts.length > 0 ? `赚到${parts.join('或')}` : null
}

/** 方案的「亏了就停」：「亏到 8,000 万」；没设为 null。 */
export function lossStopText(plan: Pick<ReplayPlan, 'stopLossWan'>): string | null {
  return plan.stopLossWan > 0 ? `亏到 ${count(plan.stopLossWan)} 万` : null
}

/** 一排数字里的一个。 */
export interface AllFact {
  label: string
  value: string
  unit?: string
  detail: string
  title: string
}

/** 合计的一份（实际 / 只用起始档 / 规则下）：盈亏加起来是多少，下面是大怪的回本。 */
function sumFact(label: string, sum: ReplaySum, title: string): AllFact {
  return { label: `${label}合计`, value: moneyOrDash(sum.gain), detail: `大怪回本 ${percent(returnRate(sum), 1)}`, title }
}

/**
 * 全部场次上面的一排数字，三个一行：算了几场；实际、只用起始档、规则下各自的合计；规则带来的；规则好的和差的场次；
 * 规则下比实际好的和差的场次；止盈、止损的场次占多少。
 *
 * `plan`：算这份结果时用的方案（方案改过以后，结果还是改之前的，说的也是那时的止盈止损）；不知道为 null，这时
 * 只说「设的数」。方案没有开着的规则时，规则带来的、规则好的和差的都是 0，下面那行小字说清楚为什么。
 */
export function allFacts(all: ReplayAll, plan: ReplayPlan | null): AllFact[] {
  const { total, skipped, better, worse, same, sessions } = all
  const { actual: ACTUAL, base: BASE, rule: RULE } = REPLAY_SERIES_LABELS
  const ruled = hasLiveRules(plan)
  const versus = actualCompare(sessions)
  const tally = stopTally(sessions)
  const share = (part: number) => percent(sessions.length > 0 ? part / sessions.length : null, 1)
  const breakdown = sessions.length > 0
    ? `按这个方案重放的 ${count(sessions.length)} 场里：${stopBreakdown(tally)}` : '没有算了的场次'
  const gain = plan === null ? '赚到设的数' : gainStopText(plan)
  const loss = plan === null ? '亏到设的数' : lossStopText(plan)
  const broke = tally.broke > 0 ? `；${count(tally.broke)} 场余额不够停了` : ''
  // 「18%」和后面的字之间空一格，「万」后面不空
  const stopped = (times: number, line: string) => `${count(times)} 场${line}${line.endsWith('%') ? ' ' : ''}停了`
  return [
    {
      label: '场次', value: count(total.sessions), unit: '场',
      detail: skipped.length > 0 ? `另有 ${count(skipped.length)} 场没算` : '保存的对局都算了',
      title: '用这个方案重放了的场次',
    },
    sumFact(ACTUAL, total.actual, '每一场实际的盈亏（最后一笔余额 − 本金）加起来；没读到余额的场次不在里面'),
    sumFact(BASE, total.base, '同一个方案去掉规则（大怪上用起始档，方案开了追分的照加），每一场重放出来的盈亏加起来'),
    sumFact(RULE, total.rule, '每一场按这个方案重放出来的盈亏加起来'),
    {
      label: EDGE_LABEL, value: moneyOrDash(edgeTotal(total)),
      detail: ruled ? `${RULE} − ${BASE}` : '方案里没有开着的规则',
      title: '同样的起始档，有规则比没规则多赚（负数：少赚）了多少。起始档、止盈止损这些两边都算，不在这个差里',
    },
    {
      label: '规则好的 / 差的', value: `${count(better)} / ${count(worse)}`, unit: '场',
      detail: !ruled ? `没有规则可比，${count(same)} 场都一样`
        : same > 0 ? `另有 ${count(same)} 场一样或比不了` : '没有一样的',
      title: '规则下比只用起始档多赚的场次 / 少赚的场次',
    },
    {
      label: '比实际好的 / 差的', value: `${count(versus.ahead)} / ${count(versus.behind)}`, unit: '场',
      detail: [
        `${RULE} − ${ACTUAL}：${moneyOrDash(actualTotal(total))}`,
        versus.even > 0 ? `另有 ${count(versus.even)} 场一样` : '',
        versus.blind > 0 ? `${count(versus.blind)} 场没读到余额，比不了` : '',
      ].filter(Boolean).join('；'),
      title: `${RULE}比${ACTUAL}多赚的场次 / 少赚的场次。和${ACTUAL}的差里还有档位大小不一样的那一份，不全是规则和止盈止损带来的`,
    },
    {
      label: '止盈', value: gain === null ? '—' : share(tally.gain),
      detail: gain === null ? '方案没设赚到多少就停' : stopped(tally.gain, gain),
      title: breakdown,
    },
    {
      label: '止损', value: loss === null ? '—' : share(tally.loss),
      detail: (loss === null ? '方案没设亏到多少就停' : stopped(tally.loss, loss)) + broke,
      title: breakdown,
    },
  ]
}

/** 柱图的一句话（读屏读的）：多少场，规则多赚、少赚的各几场，合计差多少。 */
export function allSummary(all: ReplayAll): string {
  const { total, better, worse, same } = all
  const parts = [`规则多赚的 ${count(better)} 场`, `少赚的 ${count(worse)} 场`]
  if (same > 0) parts.push(`一样或比不了的 ${count(same)} 场`)
  const edge = edgeTotal(total)
  return `共 ${count(total.sessions)} 场：${parts.join('，')}${edge === null ? '' : `；${EDGE_LABEL}合计 ${moneyText(edge, true)}`}`
}

/** 柱图上一场的读数：指针停在它的柱上，或者方向键走到它时写出来的。 */
export interface AllReading {
  /** 「第 231 场 · 12/24 07:15」。 */
  title: string
  /** 实际、只用起始档、规则下，各一行。 */
  lines: readonly { label: string; value: string }[]
  /** 规则带来的那一行的数。 */
  edge: string
  /** 时长、大怪只数、规则触发了几次、有没有提前停。 */
  note: string
  /** 读屏读的一整句。 */
  spoken: string
}

export function allReading(row: ReplayAllRow): AllReading {
  const title = `第 ${row.id} 场 · ${startedShort(row.startedAt)}`
  const lines = [
    { label: REPLAY_SERIES_LABELS.actual, value: moneyOrDash(row.actual) },
    { label: REPLAY_SERIES_LABELS.base, value: moneyOrDash(row.base) },
    { label: REPLAY_SERIES_LABELS.rule, value: moneyOrDash(row.rule) },
  ]
  const edge = moneyOrDash(row.edge)
  const note = [
    durationText(row.lastedS), `大怪 ${count(row.bosses)} 只`, `规则触发 ${count(row.fired)} 次`,
    row.stopped === null ? '' : `提前停了：${STOP_NOTES[row.stopped]}`,
  ].filter(Boolean).join(' · ')
  // 读出来时「—」没有意思：说清楚是没读到余额
  const said = (value: number | null) => (value === null ? '没读到余额' : moneyText(value, true))
  const spoken = `${title}：${REPLAY_SERIES_LABELS.actual} ${said(row.actual)}，${REPLAY_SERIES_LABELS.base} ${said(row.base)}，`
    + `${REPLAY_SERIES_LABELS.rule} ${said(row.rule)}，${EDGE_LABEL} ${row.edge === null ? '算不出' : moneyText(row.edge, true)}`
  return { title, lines, edge, note, spoken }
}

// --- 全部场次：柱图的几何 ---

/** 柱最宽、最窄这么多像素。 */
export const EDGE_BAR_MAX = 24
export const EDGE_BAR_MIN = 2
/** 一格至少这么宽：最窄的柱加 1 像素的缝。再挤就不压了，整张图变宽、横向滚。 */
export const EDGE_SLOT_MIN = 3
/** 再小的差也画这么高：不然看不见。 */
export const EDGE_BAR_LOW = 2

/** 柱横向怎么排。 */
export interface EdgeFrame {
  /** 一格多宽（一场一格）。 */
  slot: number
  /** 柱多宽：在格子正中。 */
  bar: number
  /** 画柱的那一块一共多宽；比给的地方宽时横向滚。 */
  width: number
}

/**
 * `size` 场排进 `room` 像素宽的地方：柱最宽 24 像素，场次多了变窄，最窄 2 像素；连 2 像素加 1 像素的缝也排不下时，
 * 一格固定 3 像素，图比给的地方宽。
 */
export function edgeFrame(size: number, room: number): EdgeFrame {
  const space = Math.max(1, room)
  if (size <= 0) return { slot: space, bar: 0, width: space }
  const fit = space / size
  if (fit < EDGE_SLOT_MIN) return { slot: EDGE_SLOT_MIN, bar: EDGE_BAR_MIN, width: size * EDGE_SLOT_MIN }
  // 柱宽了缝也宽一点
  const gap = fit >= 6 ? 2 : 1
  return { slot: fit, bar: Math.min(EDGE_BAR_MAX, Math.max(EDGE_BAR_MIN, fit - gap)), width: space }
}

/** 第 `index` 根柱的左边在哪儿（从画柱的那一块的左边量）。 */
export function edgeBarX(index: number, frame: EdgeFrame): number {
  return frame.slot * index + (frame.slot - frame.bar) / 2
}

/** 那一块里横坐标 `x` 的地方是第几格；出了两头的算最近的一格。 */
export function slotAt(x: number, slot: number, size: number): number {
  return Math.min(size - 1, Math.max(0, Math.floor(x / slot)))
}

/** 纵轴：盖住每一场的差，总带着 0。没有一场算得出差时也给一根只有 0 往上一段的轴。 */
export function edgeScale(rows: readonly Pick<ReplayAllRow, 'edge'>[]): GainScale {
  const edges = rows.map(row => row.edge).filter((edge): edge is number => edge !== null)
  return edges.length > 0 ? gainScale(Math.min(...edges), Math.max(...edges)) : gainScale(0, 0)
}

/** 这个数画在纵向的哪儿：`top` 是画柱的那一块的上沿，`plotHeight` 是它的高。 */
export function edgeY(value: number, scale: GainScale, top: number, plotHeight: number): number {
  return top + plotHeight * (1 - (value - scale.bottom) / (scale.top - scale.bottom))
}

/** 一场在图上画什么：没有差空着；一样画一道短横；别的是一根柱，从 0 那条线往上（多赚）或往下（少赚）。 */
export type EdgeMark =
  | { kind: 'none' }
  | { kind: 'flat'; y: number }
  | { kind: 'bar'; up: boolean; from: number; to: number }

export function edgeMark(edge: number | null, scale: GainScale, top: number, plotHeight: number): EdgeMark {
  if (edge === null) return { kind: 'none' }
  const zero = edgeY(0, scale, top, plotHeight)
  if (edge === 0) return { kind: 'flat', y: zero }
  const up = edge > 0
  const level = edgeY(edge, scale, top, plotHeight)
  const to = Math.abs(level - zero) >= EDGE_BAR_LOW ? level : zero + (up ? -EDGE_BAR_LOW : EDGE_BAR_LOW)
  return { kind: 'bar', up, from: zero, to }
}

/** 一根柱的轮廓：从 `from`（0 那条线）画到 `to`，到的那一头是圆角，起的那一头是方的。 */
export function edgeBarPath(x: number, width: number, from: number, to: number): string {
  const radius = Math.min(3, width / 2, Math.abs(to - from))
  // 往上画（多赚）时圆角在上面，往下画（少赚）时在下面
  const inward = to < from ? radius : -radius
  const right = x + width
  const at = (value: number) => value.toFixed(1)
  return `M${at(x)},${at(from)}V${at(to + inward)}Q${at(x)},${at(to)} ${at(x + radius)},${at(to)}`
    + `H${at(right - radius)}Q${at(right)},${at(to)} ${at(right)},${at(to + inward)}V${at(from)}Z`
}

/** 横轴上哪几格写字：均匀地隔着写，最新的一场一定写，字之间不挤。 */
export function edgeTicks(labels: readonly string[], slot: number, size = 11, gap = 10): Set<number> {
  if (labels.length === 0) return new Set()
  const widest = Math.max(...labels.map(label => textWidth(label, size)))
  const every = Math.max(1, Math.ceil((widest + gap) / Math.max(slot, 1e-6)))
  const last = labels.length - 1
  return new Set(labels.map((_, index) => index).filter(index => (last - index) % every === 0))
}

// --- 碰页面的 ---

/** 滚动容器里要量的那几样：页面上的元素都有，单测里用假的。 */
export interface Scroller {
  scrollTop: number
  readonly clientHeight: number
  readonly scrollHeight: number
  getBoundingClientRect(): { top: number }
  querySelector(selectors: string): { getBoundingClientRect(): { height: number } } | null
}

/** 表格里的一行。 */
export interface ScrollRow {
  getBoundingClientRect(): { top: number; height: number }
  scrollIntoView(options: { block: 'nearest' }): void
}

/**
 * 把表格里的一行滚进看得见的地方，不让吸顶的表头挡着。表格自己能滚时只滚它自己：外面那一栏不跟着动，正在看的
 * 时间线不会被带走。它没有自己的滚动条时（外面把它的高度放开了）才交给浏览器，让外面的容器把这一行带进来。
 */
export function revealRow(scroller: Scroller, row: ScrollRow): void {
  if (scroller.scrollHeight <= scroller.clientHeight + 1) {
    row.scrollIntoView({ block: 'nearest' })
    return
  }
  const box = row.getBoundingClientRect()
  const top = box.top - scroller.getBoundingClientRect().top + scroller.scrollTop
  const head = scroller.querySelector('thead')?.getBoundingClientRect().height ?? 0
  const target = scrollInto(top, top + box.height, scroller.scrollTop, scroller.clientHeight, head)
  if (target !== null) scroller.scrollTop = target
}
