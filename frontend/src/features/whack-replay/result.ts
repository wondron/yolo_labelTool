import { moneyText, percent, signedWhole } from '../../entities/whack'
import {
  REPLAY_SERIES_LABELS, SHUFFLE_SEED_MAX, SHUFFLE_TIMES, fireCounts, returnRate, ruleNumber, ruleSentence,
  type ReplayPlan, type ReplayRun, type ReplayShuffle, type ReplayStop, type ReplayStopWhy, type ReplayTotals,
} from '../../entities/whack-replay'
import { formatDuration } from '../../shared/lib'
import { count, gainScale, gainTick, gainUnit, textWidth } from '../whack-stats'

/**
 * 「重放结果」和「是规则，还是运气」两张卡上的字，和打乱结果那张小图的几何。都是纯函数；组件在 ResultCard.tsx、
 * ShuffleCard.tsx。
 *
 * 话不能说过头（上次研究的结论）：重放假定换了倍率以后每一下的结果不变；单场差多少大多是运气；拿同一批对局
 * 反复挑规则会挑出偶然。所以这里只说差多少、排在哪儿，不说哪套规则更好。三份数的叫法是固定的：实际、
 * 只用起始档、规则下。金额照游戏的写法（moneyText），盈亏带正负号（真正的减号）。
 */

const { actual: ACTUAL, base: BASE, rule: RULE } = REPLAY_SERIES_LABELS

/** 没有这个数（没读到余额、一分钱没扣）时写的。 */
const NONE = '—'

/** 金币；没有时写「—」。signed：正数带「+」。 */
function coins(value: number | null, signed = false): string {
  return value === null ? NONE : moneyText(value, signed)
}

// --- 重放结果 ---

/** 三份数；表格的列照这个先后。 */
export type ReplaySeries = keyof typeof REPLAY_SERIES_LABELS
export const RESULT_SERIES: readonly ReplaySeries[] = ['actual', 'base', 'rule']

/** 每一列是什么（指针停在列头上时的说明）；方案开着追分时用 seriesTitle。 */
export const SERIES_TITLES: Readonly<Record<ReplaySeries, string>> = {
  actual: '这一场真实发生的',
  base: '同一个方案去掉规则：归规则管的点击一直用起始档，别的照实际',
  rule: '归规则管的点击换成规则要的档，别的照实际',
}

/** 这个方案真会追分：填了追分的倍数，也设了至少一条「赚了就停」（没有目标就不追）。 */
function chasing(plan: ReplayPlan | null): boolean {
  return plan !== null && plan.chase > 0 && (plan.stopGainWan > 0 || plan.stopGainPct > 0)
}

/** 列头上的说明：方案会追分时，「只用起始档」和「规则下」都在档上照样加追分。 */
export function seriesTitle(series: ReplaySeries, plan: ReplayPlan | null): string {
  if (series === 'actual' || !chasing(plan)) return SERIES_TITLES[series]
  return series === 'base'
    ? '同一个方案去掉规则：归规则管的点击用起始档、追分照加，别的照实际'
    : '归规则管的点击换成规则要的档、追分照加，别的照实际'
}

export const RESULT_TITLE = '重放结果'
export const RESULT_READING = '正在读取…'
/** 一直写在卡上的那一句。 */
export const RESULT_CAVEAT = '重放假定换了倍率以后每一下的结果不变。单场差多少大多是运气，别只凭一场下结论。'
export const RESULT_FIRES_TITLE = '每条规则触发了几次'
export const RESULT_NO_RULES = '这个方案没有规则，一直用起始档'
export const RESULT_HOW_TITLE = '这是怎么算的'

/** 方案没有规则时「每条规则触发了几次」下面的那一句：会追分时说追分照加。 */
export function noRulesText(plan: ReplayPlan | null): string {
  return chasing(plan) ? '这个方案没有规则：用起始档，追分照加' : RESULT_NO_RULES
}

/** 副标题：「第 231 场」。 */
export function sessionTitle(sessionId: number): string {
  return `第 ${sessionId} 场`
}

/**
 * 卡上现在该是什么：reading 还没有结果；actual 不套规则，只列实际的数；waiting 选了方案，手上的结果还是不套规则时
 * 算的（新的还没回来），先只列实际的数；blind 选了方案，可这一场一笔余额都没读到，后端不重放它，只有实际的数；
 * ruled 三份数并排。
 */
export type ResultState = 'reading' | 'actual' | 'waiting' | 'blind' | 'ruled'

export function resultState(run: ReplayRun | null, plan: ReplayPlan | null): ResultState {
  if (run === null) return 'reading'
  if (plan === null) return 'actual'
  if (run.base !== null && run.rule !== null) return 'ruled'
  // 没有本金：差额没有可加的曲线，每一下扣没扣钱也无从对起，这样的场次给了方案也只有实际那一半
  return run.session.start === null ? 'blind' : 'waiting'
}

/**
 * 方案不合格时，那句话下面的一句（和那句话一样不带句号）：手上还有改之前的结果时说一声；换了一场，方案还没改好，
 * 手上只有这一场实际的数（waiting、blind）时照实说。
 */
export function fixHint(state: ResultState): string {
  const below = state === 'ruled' ? '；下面是改之前的结果' : state === 'reading' ? '' : `；下面先只列${ACTUAL}的数`
  return `改好以后会自动重放${below}`
}

/** 改了方案以后重放没成：手上的还是改之前的结果。 */
export const RESULT_STALE = '这次重放没成，下面是改之前的结果。点「刷新」再试一次。'

/**
 * 表下面的一句引导：不套规则时说怎么开始，方案的结果还没回来时说在等什么，这一场重放不了时说为什么；别的时候没有。
 */
export function resultGuide(state: ResultState, loading: boolean, problem: string | null): string | null {
  if (state === 'actual') {
    return `现在只有${ACTUAL}的数。在「倍率方案」里选一个方案或新建一个，这里就会把${ACTUAL}、${BASE}、${RULE}三份数并排列出来。`
  }
  if (state === 'blind') {
    return `这一场一笔余额都没读到，没法按方案重放：只有${ACTUAL}的数。换一场有余额的对局，就能看到${BASE}和${RULE}。`
  }
  if (state !== 'waiting' || problem !== null) return null
  return loading ? '正在按这个方案重放…' : '这个方案的结果还没算出来。'
}

/** 这一场六类大怪上一共发出了几下、其中几下归规则管：每只大怪的加起来。 */
function tapsOf(run: ReplayRun): { sent: number; controlled: number } {
  let sent = 0
  let controlled = 0
  for (const boss of run.bosses) {
    sent += boss.sent
    controlled += boss.controlled
  }
  return { sent, controlled }
}

type RowKey = 'gain' | 'low' | 'cost' | 'reward' | 'rate' | 'taps' | 'net' | 'counts'

/** 每一行叫什么、是什么数。 */
const ROWS: Readonly<Record<RowKey, readonly [label: string, title: string]>> = {
  gain: ['本场盈亏', '这一场结束时比本金多（少）了多少：小怪、大怪、龙头和钥匙的输赢都在里面'],
  low: ['最低到过', '盈亏最低的时候比本金少了多少'],
  cost: ['大怪上扣的钱', '六类大怪上扣了钱的那些下一共花的钱；规则停了以后的不算'],
  reward: ['打掉拿回的钱', '我们打掉的大怪的奖励加起来'],
  rate: ['回本', '打掉拿回的钱 ÷ 大怪上扣的钱'],
  taps: ['实扣下数', '六类大怪上扣了钱的下数；规则停了以后的不算'],
  net: ['大怪盈亏（次）', '每只大怪的「倍数 − 实扣下数」加起来'],
  counts: ['打掉 / 超时（只）', '我们打掉的只数 / 超时的只数'],
}

/** 表格的一行。 */
export interface ResultRow {
  key: RowKey
  label: string
  /** 这个数是什么（指针停在行头上时的说明）。 */
  title: string
  /** 每一列的数，先后和 series 一样。 */
  cells: string[]
  /** 数下面的小字（只在只列实际时有）；没有为 null。 */
  detail: string | null
}

export interface ResultTable {
  /** 有哪几列：只列实际时一列，套了方案时三列。 */
  series: readonly ReplaySeries[]
  rows: ResultRow[]
}

function row(key: RowKey, cells: string[], detail: string | null = null, title: string = ROWS[key][1]): ResultRow {
  return { key, label: ROWS[key][0], title, cells, detail }
}

/**
 * 结果卡的表。不套规则（或者方案的结果还没回来）：只有「实际」一列，六行：本场盈亏、大怪上扣的钱、打掉拿回的钱、
 * 回本、实扣下数（带发出的下数）、大怪盈亏（次）。套了方案：实际、只用起始档、规则下三列，七行：本场盈亏、
 * 最低到过、大怪上扣的钱、打掉拿回的钱、回本、实扣下数、打掉和超时的只数。
 */
export function resultTable(run: ReplayRun, plan: ReplayPlan | null): ResultTable {
  const { actual, base, rule, session } = run
  if (plan === null || base === null || rule === null) {
    const balance = session.start !== null && session.end !== null
      ? `本金 ${moneyText(session.start)} → 最后 ${moneyText(session.end)}` : '没读到余额'
    return {
      series: ['actual'],
      rows: [
        row('gain', [coins(actual.gain, true)], balance),
        row('cost', [moneyText(actual.bossCost)]),
        row('reward', [moneyText(actual.bossReward)]),
        row('rate', [percent(returnRate(actual), 1)]),
        row('taps', [`${count(actual.taps)} / 发出 ${count(tapsOf(run).sent)}`], null,
          '六类大怪上扣了钱的下数 / 发出的下数'),
        row('net', [signedWhole(actual.net)], `打掉 ${count(actual.kills)} 只，超时 ${count(actual.timeouts)} 只`),
      ],
    }
  }
  const each = (read: (totals: ReplayTotals) => string) => [actual, base, rule].map(read)
  return {
    series: RESULT_SERIES,
    rows: [
      row('gain', each(totals => coins(totals.gain, true))),
      row('low', each(totals => coins(totals.low, true))),
      row('cost', each(totals => moneyText(totals.bossCost))),
      row('reward', each(totals => moneyText(totals.bossReward))),
      row('rate', each(totals => percent(returnRate(totals), 1))),
      row('taps', each(totals => count(totals.taps))),
      row('counts', each(totals => `${count(totals.kills)} / ${count(totals.timeouts)}`)),
    ],
  }
}

/** 表下面的一句「什么：多少」：lead 加 value 就是整句。 */
export interface ResultClaim {
  key: 'diff' | 'edge'
  /** 冒号和它前面的。 */
  lead: string
  /** 带正负号的金币；算不出时是「—」。 */
  value: string
  /** 为什么算不出；算得出为 null。 */
  note: string | null
}

/**
 * 表下面的两句：「规则下 − 实际：+8348.96万」和「规则带来的（规则下 − 只用起始档）：+3100万」。前一个是后端给的
 * （没读到余额、规则又提前停了时算不出），后一个是两份本场盈亏的差（没读到余额时算不出）。不套规则时没有。
 */
export function resultClaims(run: ReplayRun, plan: ReplayPlan | null): ResultClaim[] {
  const { base, rule } = run
  if (plan === null || base === null || rule === null) return []
  const edge = rule.gain !== null && base.gain !== null ? rule.gain - base.gain : null
  return [
    {
      key: 'diff', lead: `${RULE} − ${ACTUAL}：`, value: coins(run.diff, true),
      note: run.diff === null ? '这一场没读到余额，规则又提前停了，算不出' : null,
    },
    {
      key: 'edge', lead: `规则带来的（${RULE} − ${BASE}）：`, value: coins(edge, true),
      note: edge === null ? '这一场没读到余额，算不出' : null,
    },
  ]
}

const STOP_REASONS: Readonly<Record<Exclude<ReplayStopWhy, 'rule'>, string>> = {
  gain: '赚到了设的数',
  loss: '再点一下就亏到设的数',
  broke: '余额不够点一下',
}

/** 规则为什么停了：是哪条规则说的，用它在方案里的序号（方案改过、找不到它了就不说第几条）。 */
export function stopReason(stopped: ReplayStop, plan: ReplayPlan | null): string {
  if (stopped.why !== 'rule') return STOP_REASONS[stopped.why]
  const number = stopped.ruleId === null ? null : ruleNumber(plan, stopped.ruleId)
  return number === null ? '有一条规则说到此为止' : `第 ${number} 条规则说到此为止`
}

/**
 * 规则提前停了时的那一段：什么时候停的、为什么；后面有几只大怪在规则下没打；还有这时「规则下 − 实际」比的是什么
 * （规则停在那里的数，和实际打到最后的数）。没停、不套规则时为 null。
 */
export function stopText(run: ReplayRun, plan: ReplayPlan | null): string | null {
  const { stopped } = run
  if (plan === null || run.rule === null || stopped === null) return null
  const unplayed = run.bosses.filter(boss => boss.rule === null).length
  return `规则在开始后 ${formatDuration(stopped.t)} 停了：${stopReason(stopped, plan)}。`
    + (unplayed > 0 ? `后面的 ${count(unplayed)} 只大怪在规则下没打。` : '')
    + `上面的「${RULE} − ${ACTUAL}」比的是规则停在这里的数和${ACTUAL}打到最后的数。`
}

/** 一条规则触发了几次。 */
export interface FireLine {
  key: string
  /** 「1. 大怪超时 → 升 1 档 —— 触发 12 次」 */
  text: string
  /** 这条规则关着：写得淡一些。 */
  off: boolean
}

/**
 * 方案里的规则一条一行，照方案里的先后和序号：「N. 句子 —— 触发 12 次」。关着的规则写「关着」；方案刚改过、
 * 手上的结果里还没有这条规则时写「还没算」。不套规则、方案没有规则时是空的。
 */
export function fireLines(run: ReplayRun, plan: ReplayPlan | null): FireLine[] {
  if (plan === null) return []
  const fired = fireCounts(run.fires)
  return plan.rules.map((rule, index) => {
    const times = fired.get(rule.id)
    const outcome = !rule.on ? '关着' : times === undefined ? '还没算' : `触发 ${count(times)} 次`
    return { key: `${index}:${rule.id}`, text: `${index + 1}. ${ruleSentence(rule)} —— ${outcome}`, off: !rule.on }
  })
}

/** 追分的目标：「赚到 500 万」「赚到本金的 18%」，两条都设了时说近的那一条。 */
function goalText(plan: ReplayPlan): string {
  const wan = `「赚到 ${count(plan.stopGainWan)} 万」`
  const share = `「赚到本金的 ${count(plan.stopGainPct)}%」`
  if (plan.stopGainWan > 0 && plan.stopGainPct > 0) return `${wan}和${share}里近的那一条`
  return plan.stopGainWan > 0 ? wan : share
}

/** 「这是怎么算的」里讲追分的那一条（方案填了追分的倍数时才有）。 */
function chaseLine(plan: ReplayPlan): string {
  if (!chasing(plan)) return `追分填了 ${count(plan.chase)} 倍，可这个方案没设「赚了就停」，没有目标，所以没追。`
  return `追分：离${goalText(plan)}还差的金币至少是倍率的 ${count(plan.chase)} 倍时往上加档，和实时点击时一样；`
    + '差多少按重放账上的余额算，前面换了档，后面追不追也跟着变。实际打的时候点击中改过的设置这里看不到。'
}

/**
 * 「这是怎么算的」里的条目，一条一句。前几条总在（方案填了追分的还有一条讲追分）；补的、重算的、钥匙、不在大怪账上的
 * 那一块，这一场有才写。
 */
export function howLines(run: ReplayRun, plan: ReplayPlan | null): string[] {
  const { notes } = run
  const { labels } = notes
  const { sent, controlled } = tapsOf(run)
  const lines = [
    `规则只管独自打大怪时的点击（这一场大怪上发出 ${count(sent)} 下，其中 ${count(controlled)} 下归规则管）；`
      + '小怪、龙头、桌上有别人时的点击照实际。',
  ]
  if (resultState(run, plan) === 'ruled') {
    lines.push(
      (chasing(plan) ? `「${BASE}」是同一个方案去掉规则：归规则管的点击用起始档，追分照加。`
        : `「${BASE}」是同一个方案去掉规则，归规则管的点击一直用起始档。`)
        + `「${RULE}」和它的差才是规则带来的；和「${ACTUAL}」的差里还有档位大小不一样的那一份。`,
    )
    if (plan !== null && plan.chase > 0) lines.push(chaseLine(plan))
  }
  lines.push(`成本按余额对出来的实扣算：发出 ${count(sent)} 下，扣了钱的 ${count(run.actual.taps)} 下。`)
  if (labels.paid + labels.free + labels.unread + labels.na > 0) {
    lines.push(
      `每一下扣没扣钱：对上了扣款的 ${count(labels.paid)} 下；没扣的 ${count(labels.free)} 下和看不出来的 `
        + `${count(labels.unread)} 下算没扣；按平时的倍率点的 ${count(labels.na)} 下分不出来，算扣了；`
        + '打掉的那一下总算扣了。',
    )
  }
  lines.push('奖励 = 倍数 × 打掉那一下的档。')
  if (notes.estimated > 0) lines.push(`有 ${count(notes.estimated)} 只的奖励没读到，按同类的平均倍数补的。`)
  if (notes.odd > 0) lines.push(`有 ${count(notes.odd)} 只的倍数不是整数，记录可能有错。`)
  if (notes.refigured > 0) lines.push(`有 ${count(notes.refigured)} 只的倍数按打掉那一下的档重算过。`)
  if (notes.uncredited > 0) {
    lines.push(`有 ${count(notes.uncredited)} 只打掉的大怪没在余额里找到奖励进账的那一笔，曲线上它进账的时刻是估的。`)
  }
  if (notes.vaults > 0) {
    const scaled = notes.vaultsScaled
    lines.push(
      scaled === 0 ? `${count(notes.vaults)} 把钥匙都照实际，不随档位缩放。`
        : `${count(notes.vaults)} 把钥匙里有 ${count(scaled)} 把随档位缩放${scaled < notes.vaults ? '，别的照实际' : ''}。`,
    )
  }
  if (notes.ledgerGap === null) {
    lines.push('这一场没读到余额，本场盈亏算不出来。')
  } else if (notes.ledgerGap === 0) {
    lines.push('这一场余额的变化都在大怪的账上。')
  } else {
    lines.push(
      `这一场余额的变化里有 ${moneyText(notes.ledgerGap, true)} 不在大怪的账上（小怪、龙头、没记下的奖励、对不上的几下）。`,
    )
  }
  return lines
}

// --- 是规则，还是运气 ---

export const SHUFFLE_TITLE = '是规则，还是运气'
export const SHUFFLE_INTRO = '把大怪的先后顺序随机打乱，再用同一套规则算。真实顺序要是没比打乱的更好，规则就没从先后顺序里看出什么。'
/** 「全部场次」的按钮旁边。 */
export const SHUFFLE_WAIT = '要等几秒'
export const SHUFFLE_BUSY = '正在打乱…'
export const SHUFFLE_STALE = '方案或对局改过了，这是改之前的结果'
export const SHUFFLE_FOOTNOTE = '这里用的是一只一只算的简化账（每只从头到尾用同一档，只算大怪），和上面的数会差一点。'
/** 图上那条竖线旁边写的。 */
export const SHUFFLE_REAL_LABEL = '真实顺序'

const SHUFFLE_NEEDS_RULES = '先选一个带规则的方案'

/**
 * 现在为什么不能打乱对照（按钮禁用，旁边写这一句）；能打乱为 null。没有方案、方案没有规则（或者规则都关着：
 * 打乱了也全是 0）时让人先选一个带规则的；方案不合格时让人先改好。
 */
export function shuffleBlocked(plan: ReplayPlan | null, problem: string | null): string | null {
  if (plan === null) return SHUFFLE_NEEDS_RULES
  if (problem !== null) return '方案还不合格，改好以后才能对照'
  if (plan.rules.length === 0) return `${SHUFFLE_NEEDS_RULES}（这个方案没有规则）`
  if (!plan.rules.some(rule => rule.on)) return `${SHUFFLE_NEEDS_RULES}（这个方案的规则都关着）`
  return null
}

/**
 * 手上的打乱结果是不是现在这个方案、这个范围的：上层说它是改之前的，或者它的范围（这一场 / 全部场次）和现在选的
 * 不一样，都不是。
 */
export function shuffleOutdated(shuffle: ReplayShuffle, scope: 'one' | 'all', stale: boolean): boolean {
  return stale || (shuffle.sessionId === null) !== (scope === 'all')
}

/**
 * 结果上面的那句提醒：这个结果是改之前的；或者它是另一个范围的（切了「这一场 / 全部场次」以后，手上的还是
 * 原来那个范围的结果）。结果就是现在这个方案、这个范围的时为 null。
 */
export function shuffleNote(shuffle: ReplayShuffle, scope: 'one' | 'all', stale: boolean): string | null {
  if (stale) return SHUFFLE_STALE
  if (!shuffleOutdated(shuffle, scope, stale)) return null
  return shuffle.sessionId === null
    ? '这是全部场次的结果，这一场的还没算'
    : `这是${sessionTitle(shuffle.sessionId)}的结果，全部场次的还没算`
}

/** 按钮上的字。again：手上已经有现在这个方案的结果，再来一次。 */
export function shuffleButton(scope: 'one' | 'all', again: boolean): string {
  if (again) return '再打乱一次'
  return `${scope === 'all' ? '全部场次' : ''}打乱 ${SHUFFLE_TIMES} 次对照`
}

/** 这一次打乱用的种子：第一次是 1，「再打乱一次」是上一次的加 1（到头了回到 1）。 */
export function shuffleSeed(shuffle: ReplayShuffle | null, again: boolean): number {
  if (shuffle === null || !again) return 1
  return shuffle.seed >= SHUFFLE_SEED_MAX ? 1 : shuffle.seed + 1
}

/** 打乱多少次都是同一个数，真实顺序也是它：先后顺序在这里不起作用，没有分布可画。 */
export function shuffleFlat(shuffle: ReplayShuffle): boolean {
  return shuffle.low === shuffle.high && shuffle.real === shuffle.low
}

/** 有没有分布可画：打乱的结果不全是同一个数（全一样、真实顺序也是它时，一句话就说完了），而且后端给了分布。 */
export function shufflePlotted(shuffle: ReplayShuffle): boolean {
  return !shuffleFlat(shuffle) && shuffle.bins.length > 0
}

/** 这个结果打乱的是什么：「第 231 场：174 只大怪」「全部场次：138 场，6,497 只大怪，每一场在自己里面打乱」。 */
export function shuffleScope(shuffle: ReplayShuffle): string {
  const bosses = `${count(shuffle.bosses)} 只大怪`
  return shuffle.sessionId === null
    ? `全部场次：${count(shuffle.sessions)} 场，${bosses}，每一场在自己里面打乱`
    : `${sessionTitle(shuffle.sessionId)}：${bosses}`
}

/** 数字句：「真实顺序：规则比只用起始档 +3100万。打乱 200 次：平均 −120万，九成落在 −2300万 ～ +1900万。」 */
export function shuffleSentence(shuffle: ReplayShuffle): string {
  const lead = `真实顺序：规则比${BASE} ${moneyText(shuffle.real, true)}。打乱 ${count(shuffle.times)} 次：`
  if (shuffle.low === shuffle.high) return `${lead}每一次都是 ${moneyText(shuffle.low, true)}。`
  return `${lead}平均 ${moneyText(shuffle.mean, true)}，九成落在 ${moneyText(shuffle.p5, true)} ～ ${moneyText(shuffle.p95, true)}。`
}

/** 百分位写成「第 N 位」：只在中间那一档用，夹在 6 到 94 之间，不和两头的说法打架（94.6 不写成第 95 位）。 */
function rankPlace(rank: number): number {
  return Math.min(94, Math.max(6, Math.round(rank)))
}

/**
 * 结论句，按真实顺序排在打乱结果里的百分位：5 到 95 之间是分不出来；95 以上、5 以下各说一句，都提醒可能只是碰巧。
 * 打乱多少次都一样时没有排名可说，直说先后顺序没有影响。
 */
export function shuffleVerdict(shuffle: ReplayShuffle): string {
  if (shuffleFlat(shuffle)) {
    return shuffle.real === 0
      ? '打乱多少次都是 0：这套规则在这些对局上没带来差别，多半是一次都没触发。'
      : '打乱多少次都是同一个数：在这些对局上，大怪的先后顺序对这套规则没有影响。'
  }
  if (shuffle.rank >= 95) return '比 95% 的打乱结果都高。先别当真：多试几套规则总会碰上一两套这样的，换一批对局再看。'
  if (shuffle.rank <= 5) return '比 95% 的打乱结果都低：这套规则在这些对局上比乱来还差，同样可能只是碰巧。'
  return `排在第 ${rankPlace(shuffle.rank)} 位（满分 100），和打乱以后分不出来：这个差是运气。`
}

/**
 * 结论下面的一句提醒：打乱以后九成的结果也落在 0 的同一边时才有。顺序是乱的，规则看不出什么，还是稳定地多赚
 * （或少赚），那这个差靠的不是先后：规则把平均用的档改了（多半时间用得比起始档高或者低），这些对局里大怪整体的
 * 输赢就被放大或缩小了。换一批对局，方向可能反过来。别的时候为 null。
 */
export function shuffleDrift(shuffle: ReplayShuffle): string | null {
  if (shuffleFlat(shuffle) || shuffle.low === shuffle.high) return null
  const side = shuffle.p5 > 0 ? '多赚' : shuffle.p95 < 0 ? '少赚' : null
  if (side === null) return null
  return `打乱以后九成的结果也是${side}：这个差主要不是靠先后顺序，是规则改了平均用的档，把这些对局里大怪整体的输赢放大或缩小了。`
    + '换一批对局，方向可能反过来。'
}

/** 图下面的一句：横轴是什么，打乱的结果从哪儿到哪儿。 */
export function shuffleSpread(shuffle: ReplayShuffle): string {
  return `打乱以后规则比${BASE}多赚的：最低 ${moneyText(shuffle.low, true)}，中位 ${moneyText(shuffle.p50, true)}，`
    + `最高 ${moneyText(shuffle.high, true)}。`
}

// --- 打乱结果的小图 ---

/** 整张图的高，轴上的字也在里面。 */
export const SHUFFLE_CHART_HEIGHT = 92
/** 柱子上面留的空：「真实顺序」四个字写在这里。 */
const CHART_TOP = 18
/** 基线下面留的空：横轴的刻度。 */
const CHART_BOTTOM = 22
const TICK_SIZE = 11
/** 横轴上相邻两个刻度的字之间至少隔这么多像素。 */
const TICK_GAP = 8
/** 「真实顺序」离它那条线这么远。 */
const LABEL_OFFSET = 5
/** 再少的次数也画这么高、再窄的格也画这么宽：不然看不见。 */
const BAR_MIN_HEIGHT = 2
const BAR_MIN_WIDTH = 3

/** 一根柱子：打乱结果落在这一格里的次数。 */
export interface ShuffleBar {
  x: number
  y: number
  width: number
  height: number
  /** 指针停在上面时的提示：「−4200万 ～ −3800万：3 次」。 */
  title: string
}

/** 横轴上的一个刻度。 */
export interface ShuffleTick {
  x: number
  label: string
  /** 这是 0：规则和只用起始档一样。 */
  zero: boolean
}

/** 打乱结果的小图：灰色的柱子是分布，一条竖线是真实顺序，横轴是金额、标着 0。坐标都是像素，保留一位小数。 */
export interface ShuffleChart {
  width: number
  height: number
  /** 柱子那一块的上沿，和柱子立着的基线。 */
  top: number
  baseline: number
  /** 横轴的两头。 */
  left: number
  right: number
  bars: ShuffleBar[]
  ticks: ShuffleTick[]
  /** 0 在哪儿：横轴一定带着它。 */
  zeroX: number
  /** 真实顺序的那条线，和「真实顺序」写在线的哪一边（朝着图的中间）。 */
  real: { x: number; labelX: number; anchor: 'start' | 'end' }
  /** 给读屏的一句：分布从哪儿到哪儿，真实顺序在哪儿。 */
  label: string
}

function tenth(value: number): number {
  return Math.round(value * 10) / 10
}

/**
 * 把打乱的结果排成一张 `width` 宽的小图。横轴盖住每一格、真实顺序和 0，刻度是整齐的金额（一根轴一种单位，带正负号）；
 * 柱子按次数定高，最多的那一格顶到上沿，相邻两根之间留一道缝；刻度的字挤不下时隔着写，0 一定写。
 * 没有宽度、或者没有一格时为 null。
 */
export function shuffleChart(shuffle: ReplayShuffle, width: number, height = SHUFFLE_CHART_HEIGHT): ShuffleChart | null {
  const { bins } = shuffle
  if (!(width > 0) || bins.length === 0) return null
  const scale = gainScale(
    Math.min(shuffle.real, shuffle.low, ...bins.map(bin => bin.from)),
    Math.max(shuffle.real, shuffle.high, ...bins.map(bin => bin.to)),
    4,
  )
  const unit = gainUnit(scale)
  const labels = scale.ticks.map(tick => gainTick(tick, unit))
  const widest = Math.max(...labels.map(label => textWidth(label, TICK_SIZE)))
  // 两头各留半个刻度的字那么宽：靠边的刻度不被切掉（− 1e-9：字宽是小数加出来的，别因为尾数多进一格）
  const pad = Math.min(Math.ceil(widest / 2 - 1e-9) + 2, width / 4)
  const left = pad
  const right = width - pad
  const plotWidth = right - left
  const top = CHART_TOP
  const baseline = Math.max(top + 1, height - CHART_BOTTOM)
  const plotHeight = baseline - top
  const x = (value: number) => left + (plotWidth * (value - scale.bottom)) / (scale.top - scale.bottom)

  // 刻度的字挤不下时隔着写，从 0 往两边数
  const spacing = plotWidth / Math.max(1, scale.ticks.length - 1)
  const every = Math.max(1, Math.ceil((widest + TICK_GAP) / spacing - 1e-9))
  const zeroAt = Math.max(0, scale.ticks.indexOf(0))
  const ticks = scale.ticks
    .map((tick, index) => ({ index, x: tenth(x(tick)), label: labels[index], zero: tick === 0 }))
    .filter(tick => (tick.index - zeroAt) % every === 0)
    .map(({ x: at, label, zero }) => ({ x: at, label, zero }))

  const most = Math.max(...bins.map(bin => bin.count))
  const bars: ShuffleBar[] = []
  for (const bin of bins) {
    if (bin.count <= 0) continue
    const from = x(bin.from)
    const span = x(bin.to) - from
    const gap = span >= 8 ? 2 : span >= 4 ? 1 : 0
    const barWidth = Math.max(BAR_MIN_WIDTH, span - gap)
    const barHeight = Math.max(BAR_MIN_HEIGHT, (plotHeight * bin.count) / most)
    bars.push({
      x: tenth(from + span / 2 - barWidth / 2),
      y: tenth(baseline - barHeight),
      width: tenth(barWidth),
      height: tenth(barHeight),
      title: `${moneyText(bin.from, true)} ～ ${moneyText(bin.to, true)}：${count(bin.count)} 次`,
    })
  }

  const realX = x(shuffle.real)
  // 字写在朝着图中间的那一边：线靠哪头都不出图
  const leftward = realX > (left + right) / 2
  const rank = shuffle.rank.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
  return {
    width, height, top, baseline, left: tenth(left), right: tenth(right), bars, ticks, zeroX: tenth(x(0)),
    real: {
      x: tenth(realX),
      labelX: tenth(realX + (leftward ? -LABEL_OFFSET : LABEL_OFFSET)),
      anchor: leftward ? 'end' : 'start',
    },
    label: `打乱 ${count(shuffle.times)} 次的结果：最低 ${moneyText(shuffle.low, true)}，中位 ${moneyText(shuffle.p50, true)}，`
      + `最高 ${moneyText(shuffle.high, true)}；真实顺序 ${moneyText(shuffle.real, true)}，排在第 ${rank} 位（满分 100）`,
  }
}
