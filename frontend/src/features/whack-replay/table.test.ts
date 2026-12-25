import { describe, expect, it } from 'vitest'
import {
  blankWhen,
  type ReplayAll, type ReplayAllRow, type ReplayBoss, type ReplayPlan, type ReplayRule, type ReplaySkipped, type ReplaySum,
} from '../../entities/whack-replay'
import type { GainScale } from '../whack-stats'
import {
  EDGE_LABEL, MIXED_TITLE, PAYOUT_NOTES, STOP_NOTES, STOP_SHORT, actualCompare, actualTotal, allFacts, allReading,
  allSummary, bossPayout, edgeBarPath, edgeBarX, edgeFrame, edgeMark, edgeScale, edgeTicks, edgeTotal, edgeY, firedTags,
  gainStopText, hasLiveRules, hasRuleSide, ledgerText, lossStopText, moneyOrDash, newestFirst, oldestFirst, paidOfSent,
  resultParts, revealRow, ruleSide, runBlocked, scrollInto, skippedText, skippedTitle, slotAt, stakeMoves, startedShort,
  stepIndex, stopBreakdown, stopTally, tookText, type Scroller, type ScrollRow,
} from './table'

/** 一只超时的白熊：发了 149 下、扣了 141 下，实际 10 万档，规则下 5 万档。 */
function boss(patch: Partial<ReplayBoss> = {}): ReplayBoss {
  return {
    id: 1, className: '白熊', slot: -2, result: 'escaped', reason: null, ours: false,
    tAppear: 7.93, tFirst: 9.64, tLast: 59.14, tDecided: 60.05, sent: 149, paid: 141, controlled: 149,
    payout: null, payoutNote: null, net: -141,
    actual: { stake: 100_000, mixed: false, cost: 14_100_000, reward: 0 },
    rule: { stake: 50_000, mixed: false, cost: 7_050_000, reward: 0 },
    fired: [], stakeAfter: 50_000,
    ...patch,
  }
}

/** 「超时升一档，打掉回起始档」。 */
const RULES: readonly ReplayRule[] = [
  { id: 'r1', on: true, when: blankWhen('timeout'), then: { kind: 'step', by: 1, stake: 0 } },
  { id: 'r2', on: true, when: blankWhen('kill'), then: { kind: 'base', by: 1, stake: 0 } },
]
const PLAN: ReplayPlan = {
  id: 'p-test', name: '超时升一档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0,
  stopGainPct: 0, stopLossWan: 0, chase: 0, rules: RULES,
}

/** 「全部场次」里的一场：实际 −2.0449 亿，只用起始档 −1.52 亿，规则下 −1.21 亿。开始时间不带时区：按本地时间读。 */
function session(id: number, patch: Partial<ReplayAllRow> = {}): ReplayAllRow {
  return {
    id, startedAt: '2026-12-24T07:15:57', lastedS: 6850.9, bosses: 174, actual: -204_489_600, base: -152_000_000,
    rule: -121_000_000, edge: 31_000_000, taps: 16_120, fired: 15, stopped: null,
    ...patch,
  }
}

function sum(gain: number | null, patch: Partial<ReplaySum> = {}): ReplaySum {
  return { gain, bossCost: 36_515_000_000, bossReward: 35_400_000_000, taps: 518_000, kills: 4848, timeouts: 1194, ...patch }
}

const SKIPPED: readonly ReplaySkipped[] = [
  { id: 232, why: 'running' }, { id: 215, why: 'empty' }, { id: 101, why: 'empty' }, { id: 150, why: 'empty' },
  { id: 99, why: 'empty' }, { id: 120, why: 'empty' },
]

function allOf(patch: Partial<ReplayAll> = {}): ReplayAll {
  return {
    sessions: [session(229), session(230), session(231)],
    total: { sessions: 138, actual: sum(661_000_000), base: sum(-152_000_000), rule: sum(-121_000_000) },
    better: 60, worse: 70, same: 8, fires: [{ ruleId: 'r1', count: 812 }], skipped: SKIPPED, tookMs: 5321,
    ...patch,
  }
}

/** 纵轴 −100 到 100；画柱的那一块从 10 像素起、高 200 像素：0 在 110，100 在 10，−100 在 210。 */
const SCALE: GainScale = { bottom: -100, top: 100, step: 50, ticks: [-100, -50, 0, 50, 100] }

describe('每一只大怪：一格一格写什么', () => {
  it('结果按四种写', () => {
    expect(resultParts({ result: 'killed', ours: true })).toEqual({ label: '打掉', note: '' })
    expect(resultParts({ result: 'escaped', ours: false })).toEqual({ label: '超时', note: '' })
    expect(resultParts({ result: 'stolen', ours: false })).toEqual({ label: '被抢', note: '' })
    expect(resultParts({ result: 'uncertain', ours: false })).toEqual({ label: '不确定', note: '' })
  })

  it('不确定但奖励是我们的：后面说明算我们打掉', () => {
    const parts = resultParts({ result: 'uncertain', ours: true })
    expect(`${parts.label}${parts.note}`).toBe('不确定（算我们打掉）')
  })

  it('实扣在前，发出在后', () => {
    expect(paidOfSent({ paid: 141, sent: 149 })).toBe('141 / 149')
    expect(paidOfSent({ paid: 1200, sent: 1250 })).toBe('1,200 / 1,250')
  })

  it('不是我们打掉的没有倍数，那一格空着', () => {
    expect(bossPayout({ payout: null, payoutNote: null, ours: false })).toEqual({ text: '', title: '' })
  })

  it('我们打掉的写倍数', () => {
    expect(bossPayout({ payout: 300, payoutNote: null, ours: true })).toEqual({ text: '300', title: '' })
    expect(bossPayout({ payout: 1500, payoutNote: null, ours: true }).text).toBe('1,500')
    expect(bossPayout({ payout: null, payoutNote: null, ours: true }).text).toBe('—')
  })

  it('补的倍数前面加「约」，不是整数的后面加「?」，重算过的只在提示里说', () => {
    expect(bossPayout({ payout: 85, payoutNote: 'estimated', ours: true }))
      .toEqual({ text: '约 85', title: '奖励没读到，按同类的平均倍数补的' })
    expect(bossPayout({ payout: 85.5, payoutNote: 'odd', ours: true }))
      .toEqual({ text: '85.5?', title: '倍数不是整数，记录可能有错' })
    expect(bossPayout({ payout: 120, payoutNote: 'refigured', ours: true }))
      .toEqual({ text: '120', title: '倍数按打掉那一下的档重算过' })
    expect(Object.keys(PAYOUT_NOTES).sort()).toEqual(['estimated', 'odd', 'refigured'])
  })

  it('账写成档和金币盈亏：拿回的 − 扣的，带正负号', () => {
    expect(ledgerText({ stake: 100_000, mixed: false, cost: 14_100_000, reward: 0 })).toEqual({ stake: '100,000', gain: '−1410万' })
    expect(ledgerText({ stake: 50_000, mixed: false, cost: 2_000_000, reward: 8_500_000 })).toEqual({ stake: '50,000', gain: '+650万' })
    expect(ledgerText({ stake: 1000, mixed: false, cost: 0, reward: 0 })).toEqual({ stake: '1,000', gain: '0' })
  })

  it('用了不止一档：档后面加「等」', () => {
    expect(ledgerText({ stake: 100_000, mixed: true, cost: 100_000, reward: 0 }).stake).toBe('100,000 等')
    expect(MIXED_TITLE).toContain('用得最多')
  })

  it('没有方案的结果不出规则那两列', () => {
    expect(hasRuleSide({ rule: null })).toBe(false)
    expect(hasRuleSide({ rule: { ...sum(0), low: 0, high: 0, net: 0 } })).toBe(true)
  })

  it('规则下：有自己的账就写账', () => {
    expect(ruleSide(boss())).toEqual({ kind: 'own', ledger: { stake: '50,000', gain: '−705万' }, mixed: false })
    expect(ruleSide(boss({ rule: { stake: 50_000, mixed: true, cost: 1, reward: 0 } }))).toMatchObject({ kind: 'own', mixed: true })
  })

  it('规则下：规则停了以后的写「没打」，不归规则管的写「照实际」', () => {
    expect(ruleSide(boss({ rule: null }))).toMatchObject({ kind: 'none', text: '没打' })
    expect(ruleSide(boss({ controlled: 0, rule: boss().actual }))).toMatchObject({ kind: 'same', text: '照实际' })
    // 两样都占：没打说的是规则下根本没有这只，先说它
    expect(ruleSide(boss({ rule: null, controlled: 0 }))).toMatchObject({ kind: 'none', text: '没打' })
    // 两种都带着一句解释，不是空的
    expect(ruleSide(boss({ rule: null }))).toMatchObject({ title: expect.stringMatching(/\S/) })
    expect(ruleSide(boss({ controlled: 0 }))).toMatchObject({ title: expect.stringMatching(/\S/) })
  })
})

describe('每一只大怪：触发的规则', () => {
  it('标签是规则在方案里的序号，提示是它的一句话', () => {
    expect(firedTags(['r1'], PLAN, [])).toEqual([{ ruleId: 'r1', label: '1', title: '第 1 条规则：大怪超时 → 升 1 档' }])
    expect(firedTags([], PLAN, [])).toEqual([])
  })

  it('一只触发了几条：按执行的先后', () => {
    const tags = firedTags(['r2', 'r1'], PLAN, [])
    expect(tags.map(tag => tag.label)).toEqual(['2', '1'])
    expect(tags[0].title).toBe('第 2 条规则：打掉大怪 → 回到起始档')
  })

  it('序号跟着现在的方案走：规则调过先后就是新的序号', () => {
    const swapped = { rules: [RULES[1], RULES[0]] }
    const fires = [{ ruleId: 'r1', count: 3 }, { ruleId: 'r2', count: 1 }]
    expect(firedTags(['r1'], swapped, fires)[0].label).toBe('2')
  })

  it('方案里已经没有这条规则：按算这次结果时的先后', () => {
    const fires = [{ ruleId: 'r1', count: 3 }, { ruleId: 'r2', count: 1 }, { ruleId: 'r9', count: 2 }]
    expect(firedTags(['r9'], PLAN, fires)).toEqual([
      { ruleId: 'r9', label: '3', title: '第 3 条规则（方案改过了，现在的方案里没有它）' },
    ])
    expect(firedTags(['r2'], null, fires)[0].label).toBe('2')
  })

  it('哪儿都查不到的写问号', () => {
    expect(firedTags(['gone'], PLAN, [])).toEqual([
      { ruleId: 'gone', label: '?', title: '方案改过了，现在的方案里没有这条规则' },
    ])
  })

  it('档位变了的才记：超时升了一档，后面没触发的那只不算，打掉回起始档的算', () => {
    const moves = stakeMoves([
      boss({ id: 1, tDecided: 60, fired: ['r1'], stakeAfter: 100_000 }),
      boss({ id: 2, tDecided: 120, fired: [], stakeAfter: 100_000 }),
      boss({ id: 3, tDecided: 180, fired: ['r2'], stakeAfter: 50_000 }),
    ], 50_000)
    expect([...moves]).toEqual([[1, 100_000], [3, 50_000]])
  })

  it('触发了但档位没动的不记：已经在最高档还要升，本来就在起始档还要回', () => {
    expect(stakeMoves([boss({ fired: ['r1'], stakeAfter: 200_000 })], 200_000).size).toBe(0)
    expect(stakeMoves([boss({ fired: ['r2'], stakeAfter: 50_000 })], 50_000).size).toBe(0)
  })

  it('按判定的先后比，不按开打的先后', () => {
    // 第 1 只先开打、后判定：它判定时档已经被第 2 只升到 10 万，回起始档是真的变了
    const moves = stakeMoves([
      boss({ id: 1, tFirst: 10, tDecided: 200, fired: ['r2'], stakeAfter: 50_000 }),
      boss({ id: 2, tFirst: 20, tDecided: 150, fired: ['r1'], stakeAfter: 100_000 }),
    ], 50_000)
    expect(moves.get(1)).toBe(50_000)
    expect(moves.get(2)).toBe(100_000)
  })

  it('同一刻判定的按表里的先后', () => {
    const moves = stakeMoves([
      boss({ id: 1, tDecided: 100, fired: ['r1'], stakeAfter: 100_000 }),
      boss({ id: 2, tDecided: 100, fired: ['r1'], stakeAfter: 200_000 }),
    ], 50_000)
    expect([...moves]).toEqual([[1, 100_000], [2, 200_000]])
  })

  it('规则已经停了（或者没有方案）的那些只不记', () => {
    const moves = stakeMoves([
      boss({ id: 1, tDecided: 60, fired: ['r1'], stakeAfter: 100_000 }),
      boss({ id: 2, tDecided: 120, fired: ['r3'], stakeAfter: null }),
      boss({ id: 3, tDecided: 180, fired: [], stakeAfter: null }),
    ], 50_000)
    expect([...moves.keys()]).toEqual([1])
  })

  it('不知道起始档：第一只触发了规则的当成变了，之后照常比', () => {
    expect([...stakeMoves([boss({ id: 1, fired: ['r1'], stakeAfter: 50_000 })], null)]).toEqual([[1, 50_000]])
    const moves = stakeMoves([
      boss({ id: 1, tDecided: 60, fired: [], stakeAfter: 50_000 }),
      boss({ id: 2, tDecided: 120, fired: ['r2'], stakeAfter: 50_000 }),
      boss({ id: 3, tDecided: 180, fired: ['r1'], stakeAfter: 100_000 }),
    ], null)
    expect([...moves]).toEqual([[3, 100_000]])
  })
})

describe('行和柱：键盘、滚动', () => {
  it('表格的行用上下方向键，到头就不动', () => {
    expect(stepIndex('ArrowDown', 0, 3, 'rows')).toBe(1)
    expect(stepIndex('ArrowDown', 2, 3, 'rows')).toBe(2)
    expect(stepIndex('ArrowUp', 1, 3, 'rows')).toBe(0)
    expect(stepIndex('ArrowUp', 0, 3, 'rows')).toBe(0)
    expect(stepIndex('Home', 2, 3, 'rows')).toBe(0)
    expect(stepIndex('End', 0, 3, 'rows')).toBe(2)
  })

  it('柱图的柱用左右方向键', () => {
    expect(stepIndex('ArrowRight', 0, 3, 'bars')).toBe(1)
    expect(stepIndex('ArrowLeft', 2, 3, 'bars')).toBe(1)
    expect(stepIndex('ArrowDown', 0, 3, 'bars')).toBeNull()
    expect(stepIndex('ArrowRight', 0, 3, 'rows')).toBeNull()
  })

  it('还没选：往后从第一个起，往前从最后一个起', () => {
    expect(stepIndex('ArrowDown', -1, 3, 'rows')).toBe(0)
    expect(stepIndex('ArrowUp', -1, 3, 'rows')).toBe(2)
    expect(stepIndex('ArrowRight', -1, 3, 'bars')).toBe(0)
    expect(stepIndex('ArrowLeft', -1, 3, 'bars')).toBe(2)
  })

  it('别的键、一个都没有时不动', () => {
    expect(stepIndex('a', 0, 3, 'rows')).toBeNull()
    expect(stepIndex('Enter', 0, 3, 'rows')).toBeNull()
    expect(stepIndex('ArrowDown', -1, 0, 'rows')).toBeNull()
    expect(stepIndex('Home', 0, 0, 'bars')).toBeNull()
  })

  it('已经看得见的不滚', () => {
    expect(scrollInto(100, 130, 0, 300, 36)).toBeNull()
    expect(scrollInto(236, 500, 200, 300, 36)).toBeNull()
    expect(scrollInto(150, 153, 100, 200)).toBeNull()
  })

  it('在上面（或者被吸顶的表头挡着）：滚到正好露在表头下面', () => {
    expect(scrollInto(100, 130, 200, 300, 36)).toBe(64)
    expect(scrollInto(220, 250, 200, 300, 36)).toBe(184)
    expect(scrollInto(30, 33, 100, 200)).toBe(30)
    // 不会滚到负的
    expect(scrollInto(10, 40, 200, 300, 36)).toBe(0)
  })

  it('在下面：滚到它的底边贴着看得见的那一截的底边', () => {
    expect(scrollInto(600, 630, 200, 300, 36)).toBe(330)
    expect(scrollInto(400, 403, 100, 200)).toBe(203)
  })
})

describe('把一行滚进来', () => {
  function scroller(patch: Partial<Scroller> = {}): Scroller {
    return {
      scrollTop: 200, clientHeight: 300, scrollHeight: 2000,
      getBoundingClientRect: () => ({ top: 500 }),
      querySelector: () => ({ getBoundingClientRect: () => ({ height: 36 }) }),
      ...patch,
    }
  }

  /** 一行：`top` 是它在窗口里的位置（容器的上沿在 500）。 */
  function row(top: number): ScrollRow & { asked: number } {
    const fake: ScrollRow & { asked: number } = {
      asked: 0,
      getBoundingClientRect: () => ({ top, height: 30 }),
      scrollIntoView: () => { fake.asked += 1 },
    }
    return fake
  }

  it('表格自己能滚：只滚它自己，不去动外面', () => {
    // 窗口里的 900 = 内容里的 900 − 500 + 200 = 600：在看得见的 200–500 下面
    const below = scroller()
    const target = row(900)
    revealRow(below, target)
    expect(below.scrollTop).toBe(330)
    expect(target.asked).toBe(0)
  })

  it('被吸顶的表头挡着的也算看不见', () => {
    // 窗口里的 520 = 内容里的 220：在表头（200–236）后面
    const hidden = scroller()
    revealRow(hidden, row(520))
    expect(hidden.scrollTop).toBe(184)
  })

  it('已经看得见：不动', () => {
    const shown = scroller()
    revealRow(shown, row(600))
    expect(shown.scrollTop).toBe(200)
  })

  it('没有表头时不留表头的地方', () => {
    const bare = scroller({ querySelector: () => null })
    revealRow(bare, row(520))
    expect(bare.scrollTop).toBe(200)
  })

  it('表格没有自己的滚动条：交给浏览器把它带进来', () => {
    const flat = scroller({ scrollTop: 0, clientHeight: 2000, scrollHeight: 2000 })
    const target = row(900)
    revealRow(flat, target)
    expect(target.asked).toBe(1)
    expect(flat.scrollTop).toBe(0)
  })
})

describe('全部场次：字', () => {
  it('金币带正负号，没有的写「—」', () => {
    expect(moneyOrDash(31_000_000)).toBe('+3100万')
    expect(moneyOrDash(-204_489_600)).toBe('−2.0449亿')
    expect(moneyOrDash(0)).toBe('0')
    expect(moneyOrDash(null)).toBe('—')
  })

  it('开始的时刻按本地时间写成月/日 时:分', () => {
    expect(startedShort('2026-12-24T07:15:57')).toBe('12/24 07:15')
    expect(startedShort(new Date(2026, 0, 5, 23, 4).toISOString())).toBe('1/5 23:04')
  })

  it('不是时间的照原样给', () => {
    expect(startedShort('不知道')).toBe('不知道')
  })

  it('算了多久写成秒，一位小数', () => {
    expect(tookText(5321)).toBe('用了 5.3 秒')
    expect(tookText(900)).toBe('用了 0.9 秒')
    expect(tookText(72_400)).toBe('用了 72.4 秒')
    expect(tookText(30)).toBe('用了不到 0.1 秒')
    expect(tookText(0)).toBe('用了不到 0.1 秒')
  })

  it('没有方案、方案不合格时不能重放全部场次，各说各的原因', () => {
    expect(runBlocked(null, null)).toBe('先在右边选一个方案')
    expect(runBlocked(PLAN, '第 1 条规则：满几只要在 1 到 50 之间'))
      .toBe('右边的方案还不合格：第 1 条规则：满几只要在 1 到 50 之间')
    expect(runBlocked(PLAN, null)).toBeNull()
  })

  it('表格最新的在前，图从早到晚，都不动原来的数组', () => {
    const rows = [session(230), session(86), session(231)]
    expect(newestFirst(rows).map(row => row.id)).toEqual([231, 230, 86])
    expect(oldestFirst(rows).map(row => row.id)).toEqual([86, 230, 231])
    expect(rows.map(row => row.id)).toEqual([230, 86, 231])
  })

  it('没算的：正在打的那一场写出是哪一场，重放不了的只说几场，是哪几场、为什么写在提示里', () => {
    expect(skippedText(SKIPPED)).toBe('没算：正在打的第 232 场；重放不了的 5 场。')
    expect(skippedTitle(SKIPPED))
      .toBe('重放不了的（没有独自打大怪的点击，或者一笔余额都没读到）：第 99、101、120、150、215 场')
  })

  it('没算的只有一种时只说那一种，都算了什么都不说', () => {
    expect(skippedText([{ id: 232, why: 'running' }])).toBe('没算：正在打的第 232 场。')
    expect(skippedText([{ id: 215, why: 'empty' }])).toBe('没算：重放不了的 1 场。')
    expect(skippedText([])).toBe('')
    expect(skippedTitle([{ id: 232, why: 'running' }])).toBe('')
  })

  it('规则带来的合计 = 规则下合计 − 只用起始档合计；有一边没有就没有', () => {
    expect(edgeTotal({ base: sum(-152_000_000), rule: sum(-121_000_000) })).toBe(31_000_000)
    expect(edgeTotal({ base: sum(null), rule: sum(-121_000_000) })).toBeNull()
    expect(edgeTotal({ base: sum(-152_000_000), rule: sum(null) })).toBeNull()
  })

  it('一排数字：场次、三份合计、规则带来的、规则好的和差的、比实际好的和差的、止盈、止损', () => {
    const facts = allFacts(allOf(), PLAN)
    expect(facts.map(fact => fact.label)).toEqual([
      '场次', '实际合计', '只用起始档合计', '规则下合计', '规则带来的', '规则好的 / 差的', '比实际好的 / 差的', '止盈', '止损',
    ])
    // 每一场规则下 −1.21 亿都比实际 −2.0449 亿多赚；合计（138 场）是规则下比实际少 7.82 亿
    expect(facts.map(fact => fact.value)).toEqual(['138', '+6.61亿', '−1.52亿', '−1.21亿', '+3100万', '60 / 70', '3 / 0', '—', '—'])
    expect(facts.map(fact => fact.unit)).toEqual(['场', undefined, undefined, undefined, undefined, '场', '场', undefined, undefined])
    expect(facts[0].detail).toBe('另有 6 场没算')
    expect(facts[1].detail).toBe('大怪回本 96.9%')
    expect(facts[4].detail).toBe('规则下 − 只用起始档')
    expect(facts[5].detail).toBe('另有 8 场一样或比不了')
    expect(facts[6].detail).toBe('规则下 − 实际：−7.82亿')
    // 方案没设止盈止损
    expect(facts[7].detail).toBe('方案没设赚到多少就停')
    expect(facts[8].detail).toBe('方案没设亏到多少就停')
    expect(facts.every(fact => fact.title !== '')).toBe(true)
  })

  it('一排数字：没有的写「—」，都算了、没有一样的各有说法', () => {
    const facts = allFacts(allOf({
      total: { sessions: 3, actual: sum(null, { bossCost: 0, bossReward: 0 }), base: sum(null), rule: sum(null) },
      skipped: [], same: 0,
    }), PLAN)
    expect(facts.map(fact => fact.value)).toEqual(['3', '—', '—', '—', '—', '60 / 70', '3 / 0', '—', '—'])
    expect(facts[0].detail).toBe('保存的对局都算了')
    // 一分钱没扣：回本算不出
    expect(facts[1].detail).toBe('大怪回本 —')
    expect(facts[5].detail).toBe('没有一样的')
    expect(facts[6].detail).toBe('规则下 − 实际：—')
  })

  it('止盈、止损：占算了的场次的百分之几，下面是几场、停在多少；余额不够停的跟在止损后面；提示里是全部的停法', () => {
    const stops = ['gain', 'gain', 'gain', 'loss', 'loss', 'broke', null, null] as const
    const all = allOf({ sessions: stops.map((stopped, index) => session(200 + index, { stopped })) })
    const facts = allFacts(all, { ...PLAN, stopGainWan: 4000, stopLossWan: 8000 })
    expect(facts[7]).toMatchObject({ label: '止盈', value: '37.5%', detail: '3 场赚到 4,000 万停了' })
    expect(facts[8]).toMatchObject({ label: '止损', value: '25.0%', detail: '2 场亏到 8,000 万停了；1 场余额不够停了' })
    const breakdown = '按这个方案重放的 8 场里：止盈 3 场，止损 2 场，余额不够点一下 1 场，打到了最后 2 场'
    expect(facts[7].title).toBe(breakdown)
    expect(facts[8].title).toBe(breakdown)
    // 只设了本金的百分之几；没设止损，余额不够停的照样说
    const byShare = allFacts(all, { ...PLAN, stopGainPct: 18 })
    expect(byShare[7]).toMatchObject({ value: '37.5%', detail: '3 场赚到本金的 18% 停了' })
    expect(byShare[8]).toMatchObject({ value: '—', detail: '方案没设亏到多少就停；1 场余额不够停了' })
  })

  it('止盈、止损：不知道是哪个方案时只说设的数；一场都没算时百分比写「—」', () => {
    const facts = allFacts(allOf({ sessions: [session(1, { stopped: 'gain' }), session(2)] }), null)
    expect(facts[7]).toMatchObject({ value: '50.0%', detail: '1 场赚到设的数停了' })
    expect(facts[8]).toMatchObject({ value: '0.0%', detail: '0 场亏到设的数停了' })
    const none = allFacts(allOf({ sessions: [] }), { ...PLAN, stopGainWan: 100 })
    expect(none[7]).toMatchObject({ value: '—', detail: '0 场赚到 100 万停了', title: '没有算了的场次' })
  })

  it('方案没有开着的规则：规则带来的、规则好的和差的说清楚为什么都是 0', () => {
    for (const rules of [[], RULES.map(rule => ({ ...rule, on: false }))]) {
      const facts = allFacts(allOf({ better: 0, worse: 0, same: 138 }), { ...PLAN, rules })
      expect(facts[4].detail).toBe('方案里没有开着的规则')
      expect(facts[5]).toMatchObject({ value: '0 / 0', detail: '没有规则可比，138 场都一样' })
    }
    // 不知道是哪个方案：当有规则
    expect(allFacts(allOf(), null)[4].detail).toBe('规则下 − 只用起始档')
  })

  it('有没有开着的规则', () => {
    expect(hasLiveRules(PLAN)).toBe(true)
    expect(hasLiveRules({ rules: [] })).toBe(false)
    expect(hasLiveRules({ rules: [{ ...RULES[0], on: false }, RULES[1]] })).toBe(true)
    expect(hasLiveRules({ rules: RULES.map(rule => ({ ...rule, on: false })) })).toBe(false)
    expect(hasLiveRules(null)).toBe(true)
  })

  it('和实际比：多赚、少赚、一样各几场，有一边没读到余额的算比不了；合计的差有一边没有就没有', () => {
    expect(actualCompare([
      { actual: 1, rule: 2 }, { actual: 2, rule: 1 }, { actual: 5, rule: 1 }, { actual: 1, rule: 1 },
      { actual: null, rule: 1 }, { actual: 1, rule: null },
    ])).toEqual({ ahead: 1, behind: 2, even: 1, blind: 2 })
    expect(actualCompare([])).toEqual({ ahead: 0, behind: 0, even: 0, blind: 0 })
    // 一样的、比不了的分开说，没有的不说
    const facts = allFacts(allOf({
      sessions: [session(1), session(2, { rule: -204_489_600 }), session(3, { actual: null, rule: null, edge: null })],
    }), PLAN)
    expect(facts[6]).toMatchObject({ value: '1 / 0', detail: '规则下 − 实际：−7.82亿；另有 1 场一样；1 场没读到余额，比不了' })
    expect(actualTotal({ actual: sum(661_000_000), rule: sum(-121_000_000) })).toBe(-782_000_000)
    expect(actualTotal({ actual: sum(null), rule: sum(1) })).toBeNull()
    expect(actualTotal({ actual: sum(1), rule: sum(null) })).toBeNull()
  })

  it('停法各几场：没停的算打到了最后；分项只说有的那几种', () => {
    const tally = stopTally([{ stopped: 'gain' }, { stopped: 'rule' }, { stopped: null }, { stopped: 'gain' }])
    expect(tally).toEqual({ rule: 1, gain: 2, loss: 0, broke: 0, none: 1 })
    expect(stopBreakdown(tally)).toBe('止盈 2 场，规则说到此为止 1 场，打到了最后 1 场')
    expect(stopBreakdown(stopTally([]))).toBe('')
  })

  it('止盈止损的说法：万和本金的百分之几都设了时两个都说；没设为 null', () => {
    expect(gainStopText({ stopGainWan: 4000, stopGainPct: 0 })).toBe('赚到 4,000 万')
    expect(gainStopText({ stopGainWan: 0, stopGainPct: 18 })).toBe('赚到本金的 18%')
    expect(gainStopText({ stopGainWan: 4000, stopGainPct: 18 })).toBe('赚到 4,000 万或本金的 18%')
    expect(gainStopText({ stopGainWan: 0, stopGainPct: 0 })).toBeNull()
    expect(lossStopText({ stopLossWan: 7200 })).toBe('亏到 7,200 万')
    expect(lossStopText({ stopLossWan: 0 })).toBeNull()
  })

  it('柱图的一句话：多少场，多赚少赚各几场，合计差多少', () => {
    expect(allSummary(allOf())).toBe('共 138 场：规则多赚的 60 场，少赚的 70 场，一样或比不了的 8 场；规则带来的合计 +3100万')
    expect(allSummary(allOf({ same: 0, total: { sessions: 130, actual: sum(1), base: sum(null), rule: sum(2) } })))
      .toBe('共 130 场：规则多赚的 60 场，少赚的 70 场')
  })

  it('一场的读数：是哪一场，三份数，规则带来的，时长和触发', () => {
    const reading = allReading(session(231))
    expect(reading.title).toBe('第 231 场 · 12/24 07:15')
    expect(reading.lines).toEqual([
      { label: '实际', value: '−2.0449亿' }, { label: '只用起始档', value: '−1.52亿' }, { label: '规则下', value: '−1.21亿' },
    ])
    expect(reading.edge).toBe('+3100万')
    expect(reading.note).toBe('1 小时 54 分钟 · 大怪 174 只 · 规则触发 15 次')
    expect(reading.spoken).toBe('第 231 场 · 12/24 07:15：实际 −2.0449亿，只用起始档 −1.52亿，规则下 −1.21亿，规则带来的 +3100万')
    expect(EDGE_LABEL).toBe('规则带来的')
  })

  it('一场的读数：规则提前停了说原因', () => {
    expect(allReading(session(231, { stopped: 'loss' })).note)
      .toBe('1 小时 54 分钟 · 大怪 174 只 · 规则触发 15 次 · 提前停了：再点一下就亏到设的数')
  })

  it('一场的读数：没读到余额的写「—」，读出来时说清楚', () => {
    const reading = allReading(session(90, { actual: null, base: null, rule: null, edge: null }))
    expect(reading.lines.map(line => line.value)).toEqual(['—', '—', '—'])
    expect(reading.edge).toBe('—')
    expect(reading.spoken).toBe('第 90 场 · 12/24 07:15：实际 没读到余额，只用起始档 没读到余额，规则下 没读到余额，规则带来的 算不出')
  })

  it('停的原因四种都有短写和完整的一句', () => {
    expect(STOP_SHORT).toEqual({ rule: '规则', gain: '止盈', loss: '止损', broke: '余额' })
    expect(Object.keys(STOP_NOTES).sort()).toEqual(['broke', 'gain', 'loss', 'rule'])
  })
})

describe('全部场次：柱图的几何', () => {
  it('地方宽裕：柱最宽 24 像素，在格子正中', () => {
    const frame = edgeFrame(10, 600)
    expect(frame).toEqual({ slot: 60, bar: 24, width: 600 })
    expect(edgeBarX(0, frame)).toBe(18)
    expect(edgeBarX(2, frame)).toBe(138)
  })

  it('场次多了柱变窄，缝也变窄', () => {
    expect(edgeFrame(100, 600)).toEqual({ slot: 6, bar: 4, width: 600 })
    expect(edgeFrame(150, 600)).toEqual({ slot: 4, bar: 3, width: 600 })
    expect(edgeFrame(200, 600)).toEqual({ slot: 3, bar: 2, width: 600 })
  })

  it('最窄 2 像素：再多就不压了，图比给的地方宽，横向滚', () => {
    expect(edgeFrame(250, 600)).toEqual({ slot: 3, bar: 2, width: 750 })
    expect(edgeFrame(5, 0)).toEqual({ slot: 3, bar: 2, width: 15 })
  })

  it('一场都没有也不出错', () => {
    expect(edgeFrame(0, 600)).toEqual({ slot: 600, bar: 0, width: 600 })
  })

  it('横坐标是第几格；出了两头的算最近的一格', () => {
    expect(slotAt(0, 60, 10)).toBe(0)
    expect(slotAt(125, 60, 10)).toBe(2)
    expect(slotAt(599, 60, 10)).toBe(9)
    expect(slotAt(-5, 60, 10)).toBe(0)
    expect(slotAt(9999, 60, 10)).toBe(9)
  })

  it('纵轴盖住每一场的差，总带着 0', () => {
    const scale = edgeScale([{ edge: 31_000_000 }, { edge: -70_000_000 }, { edge: null }])
    expect(scale.bottom).toBe(-100_000_000)
    expect(scale.top).toBe(50_000_000)
    expect(scale.ticks).toEqual([-100_000_000, -50_000_000, 0, 50_000_000])
    const gains = edgeScale([{ edge: 3_000_000 }, { edge: 8_000_000 }])
    expect(gains.bottom).toBe(0)
    expect(gains.ticks).toContain(0)
  })

  it('没有一场算得出差：纵轴只有 0 往上的一段', () => {
    const scale = edgeScale([{ edge: null }])
    expect(scale.bottom).toBe(0)
    expect(scale.top).toBeGreaterThan(0)
    expect(edgeScale([])).toEqual(scale)
  })

  it('数越大画得越靠上', () => {
    expect(edgeY(0, SCALE, 10, 200)).toBe(110)
    expect(edgeY(100, SCALE, 10, 200)).toBe(10)
    expect(edgeY(-100, SCALE, 10, 200)).toBe(210)
    expect(edgeY(50, SCALE, 10, 200)).toBe(60)
  })

  it('多赚的从 0 那条线往上画，少赚的往下画', () => {
    expect(edgeMark(50, SCALE, 10, 200)).toEqual({ kind: 'bar', up: true, from: 110, to: 60 })
    expect(edgeMark(-100, SCALE, 10, 200)).toEqual({ kind: 'bar', up: false, from: 110, to: 210 })
  })

  it('再小的差也画 2 像素高，方向不变', () => {
    expect(edgeMark(0.5, SCALE, 10, 200)).toEqual({ kind: 'bar', up: true, from: 110, to: 108 })
    expect(edgeMark(-0.5, SCALE, 10, 200)).toEqual({ kind: 'bar', up: false, from: 110, to: 112 })
  })

  it('一样的画一道短横，没有差的空着', () => {
    expect(edgeMark(0, SCALE, 10, 200)).toEqual({ kind: 'flat', y: 110 })
    expect(edgeMark(null, SCALE, 10, 200)).toEqual({ kind: 'none' })
  })

  it('柱到的那一头是圆角：往上画的在上面，往下画的在下面', () => {
    expect(edgeBarPath(10, 4, 110, 60)).toBe('M10.0,110.0V62.0Q10.0,60.0 12.0,60.0H12.0Q14.0,60.0 14.0,62.0V110.0Z')
    expect(edgeBarPath(10, 4, 110, 160)).toBe('M10.0,110.0V158.0Q10.0,160.0 12.0,160.0H12.0Q14.0,160.0 14.0,158.0V110.0Z')
  })

  it('很矮的柱圆角不超过它的高', () => {
    expect(edgeBarPath(0, 24, 110, 108)).toBe('M0.0,110.0V110.0Q0.0,108.0 2.0,108.0H22.0Q24.0,108.0 24.0,110.0V110.0Z')
  })

  it('横轴的字隔着写，最新的一场一定写', () => {
    const labels = ['227', '228', '229', '230', '231']
    // 一个三位数约 20 像素宽，加 10 像素的空：10 像素一格时每 3 格写一个
    expect([...edgeTicks(labels, 10)].sort()).toEqual([1, 4])
    expect([...edgeTicks(labels, 60)].sort()).toEqual([0, 1, 2, 3, 4])
    expect(edgeTicks(labels, 3).has(4)).toBe(true)
    expect(edgeTicks([], 10).size).toBe(0)
  })
})
