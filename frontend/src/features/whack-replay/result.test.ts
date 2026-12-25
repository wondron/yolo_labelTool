import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import {
  SHUFFLE_SEED_MAX, blankWhen,
  type ReplayBoss, type ReplayNotes, type ReplayPlan, type ReplayRule, type ReplayRun, type ReplayShuffle, type ReplayStop,
  type ReplayTotals,
} from '../../entities/whack-replay'
import { ResultCard } from './ResultCard'
import { ShuffleCard } from './ShuffleCard'
import {
  RESULT_CAVEAT, RESULT_FIRES_TITLE, RESULT_HOW_TITLE, RESULT_NO_RULES, RESULT_READING, RESULT_SERIES, RESULT_STALE,
  RESULT_TITLE, SERIES_TITLES, SHUFFLE_BUSY, SHUFFLE_CHART_HEIGHT, SHUFFLE_FOOTNOTE, SHUFFLE_INTRO, SHUFFLE_STALE,
  SHUFFLE_TITLE, SHUFFLE_WAIT, fireLines, fixHint, howLines, noRulesText, resultClaims, resultGuide, resultState, resultTable,
  seriesTitle, sessionTitle,
  shuffleBlocked, shuffleButton, shuffleChart, shuffleDrift, shuffleFlat, shuffleNote, shuffleOutdated, shufflePlotted,
  shuffleScope, shuffleSeed, shuffleSentence, shuffleSpread, shuffleVerdict, stopReason, stopText,
} from './result'

// --- 样本：第 231 场，三只大怪 ---
//
// 白熊超时（发 149 下、扣 141 下，都归规则管）、龙龟打掉（发 60 下、扣 58 下、300 倍，都归规则管）、
// 白熊超时（发 1,040 下、扣 1,001 下，桌上有别人，全照实际）。实际都用 10 万档；方案起始档 5 万，
// 「超时升一档」以后龙龟那只用的是 10 万档。
//
// 大怪的账：实际扣 1.2 亿、拿回 3000 万；只用起始档扣 1.1005 亿、拿回 1500 万；规则下扣 1.1295 亿、拿回 3000 万。
// 本金 3.2 亿，最后 2.25 亿：实际 −9500 万，其中 −500 万不在大怪的账上。

function boss(patch: Partial<ReplayBoss> = {}): ReplayBoss {
  return {
    id: 1, className: '白熊', slot: -2, result: 'escaped', reason: null, ours: false,
    tAppear: 7.93, tFirst: 9.64, tLast: 59.14, tDecided: 60.05, sent: 149, paid: 141, controlled: 149,
    payout: null, payoutNote: null, net: -141,
    actual: { stake: 100_000, mixed: false, cost: 14_100_000, reward: 0 },
    rule: { stake: 50_000, mixed: false, cost: 7_050_000, reward: 0 },
    fired: ['r1'], stakeAfter: 100_000,
    ...patch,
  }
}

const BOSSES: readonly ReplayBoss[] = [
  boss(),
  boss({
    id: 2, className: '龙龟', result: 'killed', ours: true, tAppear: 80, tFirst: 81.2, tLast: 101.5, tDecided: 101.9,
    sent: 60, paid: 58, controlled: 60, payout: 300, net: 242,
    actual: { stake: 100_000, mixed: false, cost: 5_800_000, reward: 30_000_000 },
    rule: { stake: 100_000, mixed: false, cost: 5_800_000, reward: 30_000_000 },
    fired: ['r2'], stakeAfter: 50_000,
  }),
  boss({
    id: 3, tAppear: 200, tFirst: 201, tLast: 520, tDecided: 521, sent: 1040, paid: 1001, controlled: 0, net: -1001,
    actual: { stake: 100_000, mixed: false, cost: 100_100_000, reward: 0 },
    rule: { stake: 100_000, mixed: false, cost: 100_100_000, reward: 0 },
    fired: ['r1'], stakeAfter: 100_000,
  }),
]

function totals(patch: Partial<ReplayTotals> = {}): ReplayTotals {
  return {
    gain: -95_000_000, low: -101_000_000, high: 2_000_000, bossCost: 120_000_000, bossReward: 30_000_000,
    taps: 1200, kills: 1, timeouts: 2, net: -900,
    ...patch,
  }
}

const ACTUAL = totals()
const BASE = totals({ gain: -100_050_000, low: -104_000_000, bossCost: 110_050_000, bossReward: 15_000_000 })
const RULE = totals({ gain: -87_950_000, low: -93_500_000, bossCost: 112_950_000 })

function notes(patch: Partial<ReplayNotes> = {}): ReplayNotes {
  return {
    labels: { paid: 1150, free: 39, unread: 10, na: 50 }, estimated: 0, odd: 0, refigured: 0, uncredited: 0,
    vaults: 0, vaultsScaled: 0, ledgerGap: -5_000_000,
    ...patch,
  }
}

/** 套了方案重放的结果。 */
function ruled(patch: Partial<ReplayRun> = {}): ReplayRun {
  return {
    session: {
      id: 231, startedAt: '2026-12-24T07:15:57', endedAt: '2026-12-24T09:10:08', durationS: 6850.9, stakeLow: 500,
      stakeBoss: 100_000, start: 320_000_000, end: 225_000_000,
    },
    actual: ACTUAL, base: BASE, rule: RULE, diff: 7_050_000,
    fires: [{ ruleId: 'r1', count: 12 }, { ruleId: 'r2', count: 3 }],
    stopped: null, bosses: BOSSES, bonuses: [], curve: [], lanes: { actual: [], rule: [] }, notes: notes(),
    ...patch,
  }
}

/** 不套规则时的结果：规则那一半全是 null。 */
function plain(patch: Partial<ReplayRun> = {}): ReplayRun {
  return ruled({
    base: null, rule: null, diff: null, fires: [], lanes: { actual: [], rule: null },
    bosses: BOSSES.map(entry => ({ ...entry, rule: null, fired: [], stakeAfter: null })),
    ...patch,
  })
}

/** 「超时升一档，打掉回起始档」。 */
const RULES: readonly ReplayRule[] = [
  { id: 'r1', on: true, when: blankWhen('timeout'), then: { kind: 'step', by: 1, stake: 0 } },
  { id: 'r2', on: true, when: blankWhen('kill'), then: { kind: 'base', by: 1, stake: 0 } },
]

function planOf(patch: Partial<ReplayPlan> = {}): ReplayPlan {
  return {
    id: 'p-test', name: '超时升一档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0,
    stopGainPct: 0, stopLossWan: 0, chase: 0, rules: RULES,
    ...patch,
  }
}

const PLAN = planOf()

/** 第 231 场打乱 200 次：八格，每格 1000 万，从 −4000 万到 +4000 万；真实顺序 +3100 万，只有 2 次比它高。 */
function shuffled(patch: Partial<ReplayShuffle> = {}): ReplayShuffle {
  return {
    sessionId: 231, times: 200, seed: 1, sessions: 1, bosses: 174, real: 31_000_000, mean: -1_200_000, sd: 14_000_000,
    p5: -23_000_000, p50: -900_000, p95: 19_000_000, low: -38_000_000, high: 34_000_000, rank: 99,
    bins: [2, 9, 31, 58, 54, 37, 7, 2].map((count, index) => ({
      from: -40_000_000 + index * 10_000_000, to: -30_000_000 + index * 10_000_000, count,
    })),
    ...patch,
  }
}

const SHUFFLE = shuffled()
/** 全部场次打乱的结果。 */
const SHUFFLE_ALL = shuffled({ sessionId: null, sessions: 138, bosses: 6497 })
/** 打乱多少次都是 0，真实顺序也是 0：规则一次都没触发。 */
const SHUFFLE_ZERO = shuffled({
  real: 0, mean: 0, sd: 0, p5: 0, p50: 0, p95: 0, low: 0, high: 0, rank: 50, bins: [{ from: 0, to: 0, count: 200 }],
})

describe('重放结果：卡上是哪一种样子', () => {
  it('副标题写第几场', () => {
    expect(sessionTitle(231)).toBe('第 231 场')
  })

  it('结果还没读到：正在读', () => {
    expect(resultState(null, null)).toBe('reading')
    expect(resultState(null, PLAN)).toBe('reading')
  })

  it('不套规则：只列实际的数', () => {
    expect(resultState(plain(), null)).toBe('actual')
  })

  it('刚去掉方案、手上还是套着规则的结果：也只列实际的数（实际的数和方案无关）', () => {
    expect(resultState(ruled(), null)).toBe('actual')
  })

  it('刚选了方案、手上还是不套规则的结果：先等着', () => {
    expect(resultState(plain(), PLAN)).toBe('waiting')
  })

  it('套了方案、结果也回来了：三份数并排', () => {
    expect(resultState(ruled(), PLAN)).toBe('ruled')
  })

  it('选了方案，可这一场一笔余额都没读到：重放不了，不是在等', () => {
    const blind = plain({ session: { ...plain().session, start: null, end: null }, actual: totals({ gain: null, low: null, high: null }) })
    expect(resultState(blind, PLAN)).toBe('blind')
    // 不套规则时它和别的场次一样，只列实际的数
    expect(resultState(blind, null)).toBe('actual')
  })

  it('不套规则时有一句引导，说怎么开始', () => {
    expect(resultGuide('actual', false, null)).toBe(
      '现在只有实际的数。在「倍率方案」里选一个方案或新建一个，这里就会把实际、只用起始档、规则下三份数并排列出来。',
    )
  })

  it('等方案的结果时说在等什么', () => {
    expect(resultGuide('waiting', true, null)).toBe('正在按这个方案重放…')
    expect(resultGuide('waiting', false, null)).toBe('这个方案的结果还没算出来。')
  })

  it('这一场重放不了时说为什么，不管是不是正在重算', () => {
    const said = '这一场一笔余额都没读到，没法按方案重放：只有实际的数。换一场有余额的对局，就能看到只用起始档和规则下。'
    expect(resultGuide('blind', false, null)).toBe(said)
    expect(resultGuide('blind', true, null)).toBe(said)
  })

  it('方案不合格时不说在等：上面已经写着那句话了', () => {
    expect(resultGuide('waiting', false, '第 1 条规则：满几只要在 1 到 50 之间')).toBeNull()
  })

  it('三份数并排、还没读到时没有引导', () => {
    expect(resultGuide('ruled', false, null)).toBeNull()
    expect(resultGuide('ruled', true, null)).toBeNull()
    expect(resultGuide('reading', true, null)).toBeNull()
  })

  it('方案不合格：改好以后会自动重放；手上有改之前的结果时说一声，只有这一场实际的数时照实说', () => {
    expect(fixHint('reading')).toBe('改好以后会自动重放')
    expect(fixHint('ruled')).toBe('改好以后会自动重放；下面是改之前的结果')
    for (const state of ['waiting', 'blind'] as const) expect(fixHint(state)).toBe('改好以后会自动重放；下面先只列实际的数')
  })
})

describe('重放结果：表', () => {
  it('列的先后是实际、只用起始档、规则下，每一列都有说明', () => {
    expect(RESULT_SERIES).toEqual(['actual', 'base', 'rule'])
    for (const series of RESULT_SERIES) expect(SERIES_TITLES[series].length).toBeGreaterThan(0)
  })

  it('方案会追分时，「只用起始档」和「规则下」的说明说追分照加；不追分时照旧', () => {
    const chase = planOf({ chase: 800, stopGainWan: 3500 })
    expect(seriesTitle('actual', chase)).toBe(SERIES_TITLES.actual)
    expect(seriesTitle('base', chase)).toBe('同一个方案去掉规则：归规则管的点击用起始档、追分照加，别的照实际')
    expect(seriesTitle('rule', chase)).toBe('归规则管的点击换成规则要的档、追分照加，别的照实际')
    // 没填追分、没设「赚了就停」（没有目标不追）、不套规则：和原来一样
    for (const plan of [PLAN, planOf({ chase: 800 }), null]) {
      for (const series of RESULT_SERIES) expect(seriesTitle(series, plan)).toBe(SERIES_TITLES[series])
    }
  })

  it('不套规则：只有实际一列，六行', () => {
    const table = resultTable(plain(), null)
    expect(table.series).toEqual(['actual'])
    expect(table.rows.map(row => [row.label, row.cells, row.detail])).toEqual([
      ['本场盈亏', ['−9500万'], '本金 3.2亿 → 最后 2.25亿'],
      ['大怪上扣的钱', ['1.2亿'], null],
      ['打掉拿回的钱', ['3000万'], null],
      ['回本', ['25.0%'], null],
      ['实扣下数', ['1,200 / 发出 1,249'], null],
      ['大怪盈亏（次）', ['−900'], '打掉 1 只，超时 2 只'],
    ])
  })

  it('每一行的 key 不重复，都有说明', () => {
    for (const table of [resultTable(plain(), null), resultTable(ruled(), PLAN)]) {
      expect(new Set(table.rows.map(row => row.key)).size).toBe(table.rows.length)
      for (const row of table.rows) expect(row.title.length).toBeGreaterThan(0)
    }
  })

  it('套了方案：三列七行，盈亏带正负号', () => {
    const table = resultTable(ruled(), PLAN)
    expect(table.series).toEqual(['actual', 'base', 'rule'])
    expect(table.rows.map(row => [row.label, row.cells])).toEqual([
      ['本场盈亏', ['−9500万', '−1.0005亿', '−8795万']],
      ['最低到过', ['−1.01亿', '−1.04亿', '−9350万']],
      ['大怪上扣的钱', ['1.2亿', '1.1005亿', '1.1295亿']],
      ['打掉拿回的钱', ['3000万', '1500万', '3000万']],
      ['回本', ['25.0%', '13.6%', '26.6%']],
      ['实扣下数', ['1,200', '1,200', '1,200']],
      ['打掉 / 超时（只）', ['1 / 2', '1 / 2', '1 / 2']],
    ])
    expect(table.rows.every(row => row.detail === null)).toBe(true)
  })

  it('赚了的写加号', () => {
    const table = resultTable(ruled({ rule: totals({ gain: 12_340_000, low: 0 }) }), PLAN)
    expect(table.rows[0].cells[2]).toBe('+1234万')
    expect(table.rows[1].cells[2]).toBe('0')
  })

  it('没读到余额：本场盈亏和最低到过写「—」，别的照常', () => {
    const blind = { gain: null, low: null, high: null }
    const run = ruled({
      session: { ...ruled().session, start: null, end: null },
      actual: totals(blind), base: { ...BASE, ...blind }, rule: { ...RULE, ...blind },
    })
    const table = resultTable(run, PLAN)
    expect(table.rows[0].cells).toEqual(['—', '—', '—'])
    expect(table.rows[1].cells).toEqual(['—', '—', '—'])
    expect(table.rows[2].cells).toEqual(['1.2亿', '1.1005亿', '1.1295亿'])

    const alone = resultTable(plain({ session: run.session, actual: totals(blind) }), null)
    expect(alone.rows[0].cells).toEqual(['—'])
    expect(alone.rows[0].detail).toBe('没读到余额')
  })

  it('一分钱没扣：回本写「—」', () => {
    const free = totals({ bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0, net: 0 })
    expect(resultTable(plain({ actual: free, bosses: [] }), null).rows[3].cells).toEqual(['—'])
    expect(resultTable(ruled({ rule: free }), PLAN).rows[4].cells).toEqual(['25.0%', '13.6%', '—'])
  })

  it('没有点过大怪：下数都是 0', () => {
    const none = totals({ bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0, net: 0 })
    const table = resultTable(plain({ actual: none, bosses: [] }), null)
    expect(table.rows[4].cells).toEqual(['0 / 发出 0'])
    expect(table.rows[5].cells).toEqual(['0'])
    expect(table.rows[5].detail).toBe('打掉 0 只，超时 0 只')
  })

  it('选了方案但结果还是不套规则的：先只列实际一列', () => {
    expect(resultTable(plain(), PLAN).series).toEqual(['actual'])
  })

  it('去掉了方案但结果还是套着规则的：也只列实际一列', () => {
    const table = resultTable(ruled(), null)
    expect(table.series).toEqual(['actual'])
    expect(table.rows).toHaveLength(6)
  })
})

describe('重放结果：差多少', () => {
  it('表下面两句：规则下 − 实际，和规则带来的', () => {
    expect(resultClaims(ruled(), PLAN)).toEqual([
      { key: 'diff', lead: '规则下 − 实际：', value: '+705万', note: null },
      { key: 'edge', lead: '规则带来的（规则下 − 只用起始档）：', value: '+1210万', note: null },
    ])
  })

  it('规则下更差时是负的，一样时是 0', () => {
    const worse = resultClaims(ruled({ diff: -83_489_600, rule: totals({ gain: -183_489_600 }) }), PLAN)
    expect(worse.map(claim => claim.value)).toEqual(['−8348.96万', '−8343.96万'])
    const same = resultClaims(ruled({ diff: 0, rule: BASE }), PLAN)
    expect(same.map(claim => claim.value)).toEqual(['0', '0'])
  })

  it('不套规则、结果还没回来时没有这两句', () => {
    expect(resultClaims(plain(), null)).toEqual([])
    expect(resultClaims(plain(), PLAN)).toEqual([])
    expect(resultClaims(ruled(), null)).toEqual([])
  })

  it('没读到余额、规则又提前停了：算不出，写「—」并说为什么', () => {
    const blind = { gain: null, low: null, high: null }
    const claims = resultClaims(ruled({ diff: null, base: { ...BASE, ...blind }, rule: { ...RULE, ...blind } }), PLAN)
    expect(claims).toEqual([
      { key: 'diff', lead: '规则下 − 实际：', value: '—', note: '这一场没读到余额，规则又提前停了，算不出' },
      { key: 'edge', lead: '规则带来的（规则下 − 只用起始档）：', value: '—', note: '这一场没读到余额，算不出' },
    ])
  })

  it('没读到余额但没停：规则下 − 实际照样有，规则带来的算不出', () => {
    const blind = { gain: null, low: null, high: null }
    const claims = resultClaims(ruled({ base: { ...BASE, ...blind }, rule: { ...RULE, ...blind } }), PLAN)
    expect(claims[0]).toMatchObject({ value: '+705万', note: null })
    expect(claims[1]).toMatchObject({ value: '—', note: '这一场没读到余额，算不出' })
  })
})

describe('重放结果：规则提前停了', () => {
  const stop = (patch: Partial<ReplayStop> = {}): ReplayStop => ({ t: 3733, why: 'rule', ruleId: 'r2', bossId: 2, ...patch })

  it('有规则说到此为止：用它在方案里的序号', () => {
    expect(stopReason(stop(), PLAN)).toBe('第 2 条规则说到此为止')
    expect(stopReason(stop({ ruleId: 'r1' }), PLAN)).toBe('第 1 条规则说到此为止')
  })

  it('方案改过、找不到那条规则了：不说第几条', () => {
    expect(stopReason(stop({ ruleId: 'gone' }), PLAN)).toBe('有一条规则说到此为止')
    expect(stopReason(stop({ ruleId: null }), PLAN)).toBe('有一条规则说到此为止')
    expect(stopReason(stop(), null)).toBe('有一条规则说到此为止')
  })

  it('止盈、止损、余额不够各有各的说法', () => {
    expect(stopReason(stop({ why: 'gain', ruleId: null, bossId: null }), PLAN)).toBe('赚到了设的数')
    expect(stopReason(stop({ why: 'loss', ruleId: null, bossId: null }), PLAN)).toBe('再点一下就亏到设的数')
    expect(stopReason(stop({ why: 'broke', ruleId: null, bossId: null }), PLAN)).toBe('余额不够点一下')
  })

  it('没停、不套规则、结果还没回来时不写这一段', () => {
    expect(stopText(ruled(), PLAN)).toBeNull()
    expect(stopText(ruled({ stopped: stop() }), null)).toBeNull()
    expect(stopText(plain({ stopped: stop() }), PLAN)).toBeNull()
  })

  it('什么时候停的、为什么，还有这时「规则下 − 实际」比的是什么', () => {
    expect(stopText(ruled({ stopped: stop() }), PLAN)).toBe(
      '规则在开始后 1:02:13 停了：第 2 条规则说到此为止。'
      + '上面的「规则下 − 实际」比的是规则停在这里的数和实际打到最后的数。',
    )
  })

  it('后面有大怪在规则下没打：说有几只', () => {
    const bosses = [BOSSES[0], BOSSES[1], { ...BOSSES[2], rule: null, fired: [], stakeAfter: null }]
    expect(stopText(ruled({ stopped: stop({ t: 101.9, why: 'gain', ruleId: null, bossId: null }), bosses }), PLAN)).toBe(
      '规则在开始后 1:42 停了：赚到了设的数。后面的 1 只大怪在规则下没打。'
      + '上面的「规则下 − 实际」比的是规则停在这里的数和实际打到最后的数。',
    )
  })
})

describe('重放结果：每条规则触发了几次', () => {
  it('一条规则一行，照方案里的先后和序号', () => {
    expect(fireLines(ruled(), PLAN)).toEqual([
      { key: '0:r1', text: '1. 大怪超时 → 升 1 档 —— 触发 12 次', off: false },
      { key: '1:r2', text: '2. 打掉大怪 → 回到起始档 —— 触发 3 次', off: false },
    ])
  })

  it('序号跟着方案，不跟着结果里的先后', () => {
    const run = ruled({ fires: [{ ruleId: 'r2', count: 3 }, { ruleId: 'r1', count: 1200 }] })
    expect(fireLines(run, PLAN).map(line => line.text)).toEqual([
      '1. 大怪超时 → 升 1 档 —— 触发 1,200 次',
      '2. 打掉大怪 → 回到起始档 —— 触发 3 次',
    ])
  })

  it('一次都没触发的写 0 次', () => {
    const run = ruled({ fires: [{ ruleId: 'r1', count: 0 }, { ruleId: 'r2', count: 3 }] })
    expect(fireLines(run, PLAN)[0].text).toBe('1. 大怪超时 → 升 1 档 —— 触发 0 次')
  })

  it('关着的规则写「关着」，不写次数', () => {
    const plan = planOf({ rules: [{ ...RULES[0], on: false }, RULES[1]] })
    const lines = fireLines(ruled({ fires: [{ ruleId: 'r1', count: 0 }, { ruleId: 'r2', count: 3 }] }), plan)
    expect(lines[0]).toEqual({ key: '0:r1', text: '1. 大怪超时 → 升 1 档 —— 关着', off: true })
    expect(lines[1].off).toBe(false)
  })

  it('方案刚加了一条、结果里还没有它：写「还没算」', () => {
    const plan = planOf({ rules: [...RULES, { id: 'r3', on: true, when: blankWhen('loss'), then: { kind: 'stop', by: 1, stake: 0 } }] })
    expect(fireLines(ruled(), plan)[2]).toEqual({ key: '2:r3', text: '3. 这只亏了 → 这一场到此为止 —— 还没算', off: false })
  })

  it('不套规则、方案没有规则时是空的', () => {
    expect(fireLines(plain(), null)).toEqual([])
    expect(fireLines(ruled({ fires: [] }), planOf({ rules: [] }))).toEqual([])
  })
})

describe('重放结果：这是怎么算的', () => {
  it('套了方案：归规则管的下数、只用起始档是什么、实扣、每一下怎么算、奖励、不在大怪账上的那一块', () => {
    expect(howLines(ruled(), PLAN)).toEqual([
      '规则只管独自打大怪时的点击（这一场大怪上发出 1,249 下，其中 209 下归规则管）；小怪、龙头、桌上有别人时的点击照实际。',
      '「只用起始档」是同一个方案去掉规则，归规则管的点击一直用起始档。「规则下」和它的差才是规则带来的；和「实际」的差里还有档位大小不一样的那一份。',
      '成本按余额对出来的实扣算：发出 1,249 下，扣了钱的 1,200 下。',
      '每一下扣没扣钱：对上了扣款的 1,150 下；没扣的 39 下和看不出来的 10 下算没扣；按平时的倍率点的 50 下分不出来，算扣了；打掉的那一下总算扣了。',
      '奖励 = 倍数 × 打掉那一下的档。',
      '这一场余额的变化里有 −500万 不在大怪的账上（小怪、龙头、没记下的奖励、对不上的几下）。',
    ])
  })

  it('方案填了追分：「只用起始档」也带着追分，再加一条讲追分；没有目标时说没追', () => {
    const both = howLines(ruled(), planOf({ chase: 800, stopGainWan: 3500, stopGainPct: 18 }))
    expect(both[1]).toBe('「只用起始档」是同一个方案去掉规则：归规则管的点击用起始档，追分照加。「规则下」和它的差才是规则带来的；'
      + '和「实际」的差里还有档位大小不一样的那一份。')
    expect(both[2]).toBe('追分：离「赚到 3,500 万」和「赚到本金的 18%」里近的那一条还差的金币至少是倍率的 800 倍时往上加档，'
      + '和实时点击时一样；差多少按重放账上的余额算，前面换了档，后面追不追也跟着变。实际打的时候点击中改过的设置这里看不到。')
    expect(howLines(ruled(), planOf({ chase: 300, stopGainWan: 500 }))[2]).toContain('追分：离「赚到 500 万」还差的金币至少是倍率的 300 倍时')
    expect(howLines(ruled(), planOf({ chase: 300, stopGainPct: 18 }))[2]).toContain('追分：离「赚到本金的 18%」还差的金币')
    expect(howLines(ruled(), planOf({ chase: 800 }))[2]).toBe('追分填了 800 倍，可这个方案没设「赚了就停」，没有目标，所以没追。')
    expect(howLines(ruled(), planOf({ chase: 800 }))[1]).toContain('归规则管的点击一直用起始档')
    // 没填追分：没有这一条
    expect(howLines(ruled(), PLAN).some(line => line.includes('追分'))).toBe(false)
    expect(howLines(plain(), planOf({ chase: 800, stopGainWan: 3500 })).some(line => line.includes('追分'))).toBe(false)
  })

  it('不套规则时不解释「只用起始档」', () => {
    const lines = howLines(plain(), null)
    expect(lines).toHaveLength(5)
    expect(lines.some(line => line.includes('只用起始档'))).toBe(false)
    expect(lines[0]).toContain('发出 1,249 下，其中 209 下归规则管')
  })

  it('补的、不是整数的、重算的、没找到进账的：这一场有才写', () => {
    const lines = howLines(ruled({ notes: notes({ estimated: 1, odd: 2, refigured: 3, uncredited: 4 }) }), PLAN)
    expect(lines.slice(5, 9)).toEqual([
      '有 1 只的奖励没读到，按同类的平均倍数补的。',
      '有 2 只的倍数不是整数，记录可能有错。',
      '有 3 只的倍数按打掉那一下的档重算过。',
      '有 4 只打掉的大怪没在余额里找到奖励进账的那一笔，曲线上它进账的时刻是估的。',
    ])
    expect(howLines(ruled(), PLAN).some(line => line.startsWith('有 '))).toBe(false)
  })

  it('钥匙：有几把随档位缩放', () => {
    const key = (vaults: number, vaultsScaled: number) =>
      howLines(ruled({ notes: notes({ vaults, vaultsScaled }) }), PLAN).find(line => line.includes('钥匙'))
    expect(key(3, 2)).toBe('3 把钥匙里有 2 把随档位缩放，别的照实际。')
    expect(key(3, 3)).toBe('3 把钥匙里有 3 把随档位缩放。')
    expect(key(3, 0)).toBe('3 把钥匙都照实际，不随档位缩放。')
    expect(key(0, 0)).toBeUndefined()
  })

  it('一下点击都没有标过时不写「每一下扣没扣钱」', () => {
    const lines = howLines(ruled({ notes: notes({ labels: { paid: 0, free: 0, unread: 0, na: 0 } }) }), PLAN)
    expect(lines.some(line => line.startsWith('每一下扣没扣钱'))).toBe(false)
  })

  it('余额的变化都在大怪的账上、多出来的、没读到余额，各有各的写法', () => {
    const last = (ledgerGap: number | null) => howLines(ruled({ notes: notes({ ledgerGap }) }), PLAN).at(-1)
    expect(last(0)).toBe('这一场余额的变化都在大怪的账上。')
    expect(last(920_000)).toBe('这一场余额的变化里有 +92万 不在大怪的账上（小怪、龙头、没记下的奖励、对不上的几下）。')
    expect(last(null)).toBe('这一场没读到余额，本场盈亏算不出来。')
  })

  it('每一条都不一样（界面上拿它当 key）', () => {
    const lines = howLines(ruled({ notes: notes({ estimated: 1, odd: 1, refigured: 1, uncredited: 1, vaults: 2, vaultsScaled: 1 }) }), PLAN)
    expect(new Set(lines).size).toBe(lines.length)
  })
})

describe('打乱对照：能不能点、按钮上写什么', () => {
  it('没有方案：先选一个带规则的方案', () => {
    expect(shuffleBlocked(null, null)).toBe('先选一个带规则的方案')
  })

  it('方案不合格：改好以后才能对照', () => {
    expect(shuffleBlocked(PLAN, '第 1 条规则：满几只要在 1 到 50 之间')).toBe('方案还不合格，改好以后才能对照')
  })

  it('方案没有规则、规则都关着：也要先选一个带规则的', () => {
    expect(shuffleBlocked(planOf({ rules: [] }), null)).toBe('先选一个带规则的方案（这个方案没有规则）')
    const off = planOf({ rules: RULES.map(rule => ({ ...rule, on: false })) })
    expect(shuffleBlocked(off, null)).toBe('先选一个带规则的方案（这个方案的规则都关着）')
  })

  it('有一条开着的规则就能打乱', () => {
    expect(shuffleBlocked(PLAN, null)).toBeNull()
    expect(shuffleBlocked(planOf({ rules: [{ ...RULES[0], on: false }, RULES[1]] }), null)).toBeNull()
  })

  it('手上的结果是不是现在这个方案、这个范围的', () => {
    expect(shuffleOutdated(SHUFFLE, 'one', false)).toBe(false)
    expect(shuffleOutdated(SHUFFLE_ALL, 'all', false)).toBe(false)
    expect(shuffleOutdated(SHUFFLE, 'one', true)).toBe(true)
    expect(shuffleOutdated(SHUFFLE, 'all', false)).toBe(true)
    expect(shuffleOutdated(SHUFFLE_ALL, 'one', false)).toBe(true)
  })

  it('结果是改之前的：在上面说一声', () => {
    expect(shuffleNote(SHUFFLE, 'one', true)).toBe('方案或对局改过了，这是改之前的结果')
    expect(shuffleNote(SHUFFLE, 'all', true)).toBe(SHUFFLE_STALE)
  })

  it('结果是另一个范围的：说它是哪个范围的', () => {
    expect(shuffleNote(SHUFFLE, 'all', false)).toBe('这是第 231 场的结果，全部场次的还没算')
    expect(shuffleNote(SHUFFLE_ALL, 'one', false)).toBe('这是全部场次的结果，这一场的还没算')
  })

  it('结果就是现在的：什么都不说', () => {
    expect(shuffleNote(SHUFFLE, 'one', false)).toBeNull()
    expect(shuffleNote(SHUFFLE_ALL, 'all', false)).toBeNull()
  })

  it('按钮：第一次写打乱多少次，全部场次时写明，已经有结果时是再打乱一次', () => {
    expect(shuffleButton('one', false)).toBe('打乱 200 次对照')
    expect(shuffleButton('all', false)).toBe('全部场次打乱 200 次对照')
    expect(shuffleButton('one', true)).toBe('再打乱一次')
    expect(shuffleButton('all', true)).toBe('再打乱一次')
  })

  it('种子：第一次是 1，再打乱一次是上一次的加 1', () => {
    expect(shuffleSeed(null, false)).toBe(1)
    expect(shuffleSeed(SHUFFLE, true)).toBe(2)
    expect(shuffleSeed(shuffled({ seed: 41 }), true)).toBe(42)
  })

  it('种子：手上的结果是改之前的（不是再来一次）时从 1 重新开始', () => {
    expect(shuffleSeed(shuffled({ seed: 41 }), false)).toBe(1)
  })

  it('种子：到头了回到 1，不超出后端收的范围', () => {
    expect(shuffleSeed(shuffled({ seed: SHUFFLE_SEED_MAX }), true)).toBe(1)
    expect(shuffleSeed(shuffled({ seed: SHUFFLE_SEED_MAX - 1 }), true)).toBe(SHUFFLE_SEED_MAX)
  })
})

describe('打乱对照：结果的字', () => {
  it('打乱的是什么：这一场，或者全部场次', () => {
    expect(shuffleScope(SHUFFLE)).toBe('第 231 场：174 只大怪')
    expect(shuffleScope(SHUFFLE_ALL)).toBe('全部场次：138 场，6,497 只大怪，每一场在自己里面打乱')
  })

  it('数字句：真实顺序差多少，打乱以后平均多少、九成落在哪儿', () => {
    expect(shuffleSentence(SHUFFLE)).toBe(
      '真实顺序：规则比只用起始档 +3100万。打乱 200 次：平均 −120万，九成落在 −2300万 ～ +1900万。',
    )
  })

  it('数字句：次数照结果里的写', () => {
    expect(shuffleSentence(shuffled({ times: 2000 }))).toContain('打乱 2,000 次：')
  })

  it('打乱多少次都是同一个数：不说平均和九成', () => {
    expect(shuffleSentence(SHUFFLE_ZERO)).toBe('真实顺序：规则比只用起始档 0。打乱 200 次：每一次都是 0。')
    expect(shuffleSentence(shuffled({ real: 5_000_000, low: 2_000_000, high: 2_000_000 }))).toBe(
      '真实顺序：规则比只用起始档 +500万。打乱 200 次：每一次都是 +200万。',
    )
  })

  it('结论：排在中间，和打乱以后分不出来', () => {
    expect(shuffleVerdict(shuffled({ rank: 62 }))).toBe('排在第 62 位（满分 100），和打乱以后分不出来：这个差是运气。')
    expect(shuffleVerdict(shuffled({ rank: 62.5 }))).toBe('排在第 63 位（满分 100），和打乱以后分不出来：这个差是运气。')
  })

  it('结论：比 95% 的打乱结果都高，提醒先别当真', () => {
    const high = '比 95% 的打乱结果都高。先别当真：多试几套规则总会碰上一两套这样的，换一批对局再看。'
    expect(shuffleVerdict(SHUFFLE)).toBe(high)
    expect(shuffleVerdict(shuffled({ rank: 95 }))).toBe(high)
    expect(shuffleVerdict(shuffled({ rank: 100 }))).toBe(high)
  })

  it('结论：比 95% 的打乱结果都低，同样可能只是碰巧', () => {
    const low = '比 95% 的打乱结果都低：这套规则在这些对局上比乱来还差，同样可能只是碰巧。'
    expect(shuffleVerdict(shuffled({ rank: 5 }))).toBe(low)
    expect(shuffleVerdict(shuffled({ rank: 0 }))).toBe(low)
  })

  it('结论：贴着两头但还在中间的，位次不写成 95、5（不和两头的说法打架）', () => {
    expect(shuffleVerdict(shuffled({ rank: 94.9 }))).toBe('排在第 94 位（满分 100），和打乱以后分不出来：这个差是运气。')
    expect(shuffleVerdict(shuffled({ rank: 5.2 }))).toBe('排在第 6 位（满分 100），和打乱以后分不出来：这个差是运气。')
  })

  it('打乱多少次都是 0：多半是规则一次都没触发', () => {
    expect(shuffleFlat(SHUFFLE_ZERO)).toBe(true)
    expect(shuffleVerdict(SHUFFLE_ZERO)).toBe('打乱多少次都是 0：这套规则在这些对局上没带来差别，多半是一次都没触发。')
  })

  it('打乱多少次都是同一个不是 0 的数：先后顺序对这套规则没有影响', () => {
    const same = shuffled({
      real: 5_000_000, mean: 5_000_000, sd: 0, p5: 5_000_000, p50: 5_000_000, p95: 5_000_000, low: 5_000_000,
      high: 5_000_000, rank: 50, bins: [{ from: 5_000_000, to: 5_000_000, count: 200 }],
    })
    expect(shuffleFlat(same)).toBe(true)
    expect(shuffleVerdict(same)).toBe('打乱多少次都是同一个数：在这些对局上，大怪的先后顺序对这套规则没有影响。')
  })

  it('打乱的结果都一样、真实顺序不一样：不算全一样，照排名说', () => {
    const apart = shuffled({ real: 5_000_000, low: 2_000_000, high: 2_000_000, rank: 100 })
    expect(shuffleFlat(apart)).toBe(false)
    expect(shuffleVerdict(apart)).toContain('比 95% 的打乱结果都高')
  })

  it('打乱以后九成的结果也在 0 的同一边：提醒这个差靠的不是先后顺序', () => {
    const up = shuffleDrift(shuffled({ real: 60_000_000, mean: 55_000_000, p5: 12_000_000, p50: 54_000_000, p95: 98_000_000, low: -3_000_000, high: 120_000_000 }))
    expect(up).toBe(
      '打乱以后九成的结果也是多赚：这个差主要不是靠先后顺序，是规则改了平均用的档，把这些对局里大怪整体的输赢放大或缩小了。'
      + '换一批对局，方向可能反过来。',
    )
    const down = shuffleDrift(shuffled({ real: -60_000_000, mean: -55_000_000, p5: -98_000_000, p50: -54_000_000, p95: -12_000_000, low: -120_000_000, high: 3_000_000 }))
    expect(down).toContain('打乱以后九成的结果也是少赚：')
  })

  it('打乱的结果跨着 0、贴着 0、全一样时没有这句提醒', () => {
    expect(shuffleDrift(SHUFFLE)).toBeNull()
    expect(shuffleDrift(shuffled({ p5: 0, p95: 19_000_000 }))).toBeNull()
    expect(shuffleDrift(shuffled({ p5: -23_000_000, p95: 0 }))).toBeNull()
    expect(shuffleDrift(SHUFFLE_ZERO)).toBeNull()
    // 打乱多少次都是同一个不是 0 的数：结论句已经说了先后顺序没有影响
    expect(shuffleDrift(shuffled({ real: 5_000_000, mean: 2_000_000, p5: 2_000_000, p50: 2_000_000, p95: 2_000_000, low: 2_000_000, high: 2_000_000 }))).toBeNull()
  })

  it('有分布才画图：全一样、后端没给分布时不画', () => {
    expect(shufflePlotted(SHUFFLE)).toBe(true)
    expect(shufflePlotted(SHUFFLE_ZERO)).toBe(false)
    expect(shufflePlotted(shuffled({ bins: [] }))).toBe(false)
  })

  it('图下面的一句：打乱的结果从哪儿到哪儿', () => {
    expect(shuffleSpread(SHUFFLE)).toBe('打乱以后规则比只用起始档多赚的：最低 −3800万，中位 −90万，最高 +3400万。')
  })

  it('不说哪套规则更好', () => {
    const said = [
      shuffleSentence(SHUFFLE), shuffleSpread(SHUFFLE), SHUFFLE_INTRO, SHUFFLE_FOOTNOTE, RESULT_CAVEAT,
      ...[0, 5, 30, 62, 95, 100].map(rank => shuffleVerdict(shuffled({ rank }))),
    ].join('')
    for (const word of ['更好的规则', '最好', '最优', '稳赚', '必胜', '有效']) expect(said).not.toContain(word)
  })
})

describe('打乱对照：小图', () => {
  // 400 宽：两头各留 24（半个「−4000万」那么宽再加 2），横轴 24–376，一格（1000 万）44 像素；
  // 高 92：柱子那一块从 18 到 70，高 52。
  const chart = shuffleChart(SHUFFLE, 400)

  it('没有宽度、没有一格时不画', () => {
    expect(shuffleChart(SHUFFLE, 0)).toBeNull()
    expect(shuffleChart(SHUFFLE, -10)).toBeNull()
    expect(shuffleChart(SHUFFLE, Number.NaN)).toBeNull()
    expect(shuffleChart(shuffled({ bins: [] }), 400)).toBeNull()
  })

  it('整张图多大、柱子那一块在哪儿', () => {
    expect(chart).toMatchObject({ width: 400, height: SHUFFLE_CHART_HEIGHT, top: 18, baseline: 70, left: 24, right: 376 })
  })

  it('横轴是带正负号的金额，一根轴一种单位，标着 0', () => {
    expect(chart?.ticks).toEqual([
      { x: 24, label: '−4000万', zero: false },
      { x: 112, label: '−2000万', zero: false },
      { x: 200, label: '0', zero: true },
      { x: 288, label: '+2000万', zero: false },
      { x: 376, label: '+4000万', zero: false },
    ])
    expect(chart?.zeroX).toBe(200)
  })

  it('一格一根柱子，相邻两根之间留一道缝', () => {
    expect(chart?.bars).toHaveLength(8)
    expect(chart?.bars.map(bar => bar.x)).toEqual([25, 69, 113, 157, 201, 245, 289, 333])
    expect(chart?.bars.every(bar => bar.width === 42)).toBe(true)
  })

  it('次数最多的那一格顶到上沿，别的按次数定高，都立在基线上', () => {
    expect(chart?.bars[3]).toEqual({ x: 157, y: 18, width: 42, height: 52, title: '−1000万 ～ 0：58 次' })
    // 54 次：52 × 54 ÷ 58 ≈ 48.4
    expect(chart?.bars[4]).toMatchObject({ height: 48.4, y: 21.6, title: '0 ～ +1000万：54 次' })
    for (const bar of chart?.bars ?? []) expect(bar.y + bar.height).toBeCloseTo(70, 5)
  })

  it('再少的次数也画 2 像素高', () => {
    // 2 次：52 × 2 ÷ 58 ≈ 1.8，不到 2
    expect(chart?.bars[0]).toEqual({ x: 25, y: 68, width: 42, height: 2, title: '−4000万 ～ −3000万：2 次' })
  })

  it('一次都没落进去的格不画', () => {
    const gappy = shuffled({ bins: SHUFFLE.bins.map((bin, index) => (index === 1 || index === 6 ? { ...bin, count: 0 } : bin)) })
    const drawn = shuffleChart(gappy, 400)
    expect(drawn?.bars).toHaveLength(6)
    expect(drawn?.bars.map(bar => bar.x)).toEqual([25, 113, 157, 201, 245, 333])
  })

  it('真实顺序是一条竖线，字写在朝着图中间的那一边', () => {
    // +3100 万：24 + 352 × 71 ÷ 80 = 336.4，在右半边，字写在线的左边
    expect(chart?.real).toEqual({ x: 336.4, labelX: 331.4, anchor: 'end' })
    // −3100 万：24 + 352 × 9 ÷ 80 = 63.6，在左半边，字写在线的右边
    expect(shuffleChart(shuffled({ real: -31_000_000, rank: 3 }), 400)?.real).toEqual({ x: 63.6, labelX: 68.6, anchor: 'start' })
  })

  it('真实顺序在打乱的范围外面时，横轴也盖得住它', () => {
    // 打乱的结果在 ±4000 万里，真实顺序 +7500 万：要盖住 −4000 万到 +7500 万，大约四段，每段 5000 万，
    // 横轴就是 −5000 万到 +1 亿；最远的刻度到了亿，这根轴上都按亿写
    const far = shuffleChart(shuffled({ real: 75_000_000, rank: 100 }), 400)
    expect(far?.ticks.map(tick => tick.label)).toEqual(['−0.5亿', '0', '+0.5亿', '+1.0亿'])
    expect(far?.real.x).toBeLessThanOrEqual(far?.right ?? 0)
    expect(far?.real.x).toBeGreaterThan(far?.ticks.at(-2)?.x ?? Infinity)
    // 柱子也都还在横轴的两头之间
    for (const bar of far?.bars ?? []) {
      expect(bar.x).toBeGreaterThanOrEqual(far?.left ?? Infinity)
      expect(bar.x + bar.width).toBeLessThanOrEqual(far?.right ?? 0)
    }
  })

  it('打乱的结果全在 0 的一边时，横轴照样从 0 起', () => {
    const above = shuffled({
      real: 45_000_000, low: 12_000_000, high: 38_000_000, p5: 14_000_000, p50: 24_000_000, p95: 35_000_000, mean: 24_500_000,
      bins: [40, 90, 70].map((count, index) => ({ from: 10_000_000 + index * 10_000_000, to: 20_000_000 + index * 10_000_000, count })),
    })
    const drawn = shuffleChart(above, 400)
    expect(drawn?.ticks[0]).toMatchObject({ label: '0', zero: true })
    expect(drawn?.zeroX).toBe(drawn?.left)
    expect(drawn?.bars[0].x).toBeGreaterThan(drawn?.zeroX ?? Infinity)
  })

  it('图窄了刻度隔着写，0 一定写', () => {
    // 200 宽：相邻刻度隔 38 像素，放不下 44 像素宽的字，隔一个写一个
    expect(shuffleChart(SHUFFLE, 200)?.ticks.map(tick => tick.label)).toEqual(['−4000万', '0', '+4000万'])
    // 80 宽：只写得下 0
    const tiny = shuffleChart(SHUFFLE, 80)
    expect(tiny?.ticks).toEqual([{ x: 40, label: '0', zero: true }])
    expect(tiny).toMatchObject({ left: 20, right: 60 })
  })

  it('图窄了柱子之间的缝跟着变小，柱子不会细得看不见', () => {
    // 80 宽：一格 5 像素，缝 1 像素
    expect(shuffleChart(SHUFFLE, 80)?.bars.every(bar => bar.width === 4)).toBe(true)
    // 40 宽：一格 2.5 像素，不留缝，至少画 3 像素宽
    expect(shuffleChart(SHUFFLE, 40)?.bars.every(bar => bar.width === 3)).toBe(true)
  })

  it('打乱的结果都是同一个数、真实顺序不一样：一根细柱，一条线', () => {
    const apart = shuffled({
      real: 20_000_000, mean: 5_000_000, sd: 0, p5: 5_000_000, p50: 5_000_000, p95: 5_000_000, low: 5_000_000,
      high: 5_000_000, rank: 100, bins: [{ from: 5_000_000, to: 5_000_000, count: 200 }],
    })
    const drawn = shuffleChart(apart, 400)
    expect(drawn?.ticks.map(tick => tick.label)).toEqual(['0', '+500万', '+1000万', '+1500万', '+2000万'])
    // +500 万在 24 + 352 ÷ 4 = 112；柱子 3 像素宽，正中在它上面
    expect(drawn?.bars).toEqual([{ x: 110.5, y: 18, width: 3, height: 52, title: '+500万 ～ +500万：200 次' }])
    expect(drawn?.real).toEqual({ x: 376, labelX: 371, anchor: 'end' })
  })

  it('金额小的时候横轴直接写数', () => {
    // 三格盖住 −4,500 到 +4,500：大约四段，每段 5,000；不到一万的不带「万」
    const small = shuffled({
      real: 3000, mean: 0, sd: 2000, p5: -3500, p50: 0, p95: 3500, low: -4000, high: 4000, rank: 90,
      bins: [50, 100, 50].map((count, index) => ({ from: -4500 + index * 3000, to: -1500 + index * 3000, count })),
    })
    expect(shuffleChart(small, 400)?.ticks.map(tick => tick.label)).toEqual(['−5,000', '0', '+5,000'])
  })

  it('给读屏的一句：分布从哪儿到哪儿，真实顺序在哪儿', () => {
    expect(chart?.label).toBe('打乱 200 次的结果：最低 −3800万，中位 −90万，最高 +3400万；真实顺序 +3100万，排在第 99 位（满分 100）')
    expect(shuffleChart(shuffled({ rank: 62.5 }), 400)?.label).toContain('排在第 62.5 位（满分 100）')
  })

  it('可以另给一个高度', () => {
    const tall = shuffleChart(SHUFFLE, 400, 140)
    expect(tall).toMatchObject({ height: 140, top: 18, baseline: 118 })
    expect(tall?.bars[3]).toMatchObject({ y: 18, height: 100 })
  })
})

describe('两张卡渲染出来的样子（静态渲染，不量宽度：没有图）', () => {
  const result = (props: Partial<Parameters<typeof ResultCard>[0]> = {}) =>
    renderToStaticMarkup(createElement(ResultCard, {
      run: null, plan: null, loading: false, problem: null, stale: false, ...props,
    }))
  const shuffle = (props: Partial<Parameters<typeof ShuffleCard>[0]> = {}) =>
    renderToStaticMarkup(createElement(ShuffleCard, {
      plan: PLAN, problem: null, scope: 'one', shuffle: null, stale: false, loading: false, onRun: () => undefined, ...props,
    }))
  /** 表头有几列（第一列是行头）。 */
  const columns = (html: string) => html.split('scope="col"').length - 1
  /** 那个按钮的开头标签。 */
  const button = (html: string) => /<button[^>]*>/.exec(html)?.[0] ?? ''

  it('结果卡：还没读到时写正在读取', () => {
    const html = result()
    expect(html).toContain(`aria-label="${RESULT_TITLE}"`)
    expect(html).toContain(`<h2>${RESULT_TITLE}</h2>`)
    expect(html).toContain(RESULT_READING)
    expect(html).toContain('aria-busy="true"')
    expect(html).not.toContain('<table')
  })

  it('结果卡：不套规则时只有实际一列，带一句引导和常驻的那一句', () => {
    const html = result({ run: plain() })
    expect(html).toContain('第 231 场')
    expect(columns(html)).toBe(2)
    expect(html).toContain('1,200 / 发出 1,249')
    expect(html).toContain('现在只有实际的数。')
    expect(html).toContain(RESULT_CAVEAT)
    expect(html).toContain(RESULT_HOW_TITLE)
    expect(html).not.toContain(RESULT_FIRES_TITLE)
    expect(html).not.toContain('规则下 − 实际：')
    expect(html).toContain('aria-busy="false"')
  })

  it('结果卡：套了方案时三列，下面是差多少和每条规则触发了几次', () => {
    const html = result({ run: ruled(), plan: PLAN })
    expect(columns(html)).toBe(4)
    for (const text of ['实际', '只用起始档', '规则下', '−1.0005亿', '−8795万', '26.6%']) expect(html).toContain(text)
    expect(html).toContain('规则下 − 实际：<strong>+705万</strong>')
    expect(html).toContain('规则带来的（规则下 − 只用起始档）：<strong>+1210万</strong>')
    expect(html).toContain(RESULT_FIRES_TITLE)
    expect(html).toContain('1. 大怪超时 → 升 1 档 —— 触发 12 次')
    expect(html).toContain('2. 打掉大怪 → 回到起始档 —— 触发 3 次')
    expect(html).toContain(RESULT_CAVEAT)
    expect(html).not.toContain('现在只有实际的数。')
    expect(html).not.toContain('ws-refreshing')
  })

  it('结果卡：方案没有规则时说一直用起始档', () => {
    const html = result({ run: ruled({ fires: [] }), plan: planOf({ rules: [] }) })
    expect(html).toContain(RESULT_NO_RULES)
    // 会追分：用起始档，追分照加；列头的说明也说
    const chase = planOf({ rules: [], chase: 800, stopGainWan: 3500 })
    expect(noRulesText(chase)).toBe('这个方案没有规则：用起始档，追分照加')
    expect(noRulesText(planOf({ rules: [], chase: 800 }))).toBe(RESULT_NO_RULES)
    expect(noRulesText(null)).toBe(RESULT_NO_RULES)
    const chased = result({ run: ruled({ fires: [] }), plan: chase })
    expect(chased).toContain('这个方案没有规则：用起始档，追分照加')
    expect(chased).not.toContain(RESULT_NO_RULES)
    expect(chased).toContain('title="同一个方案去掉规则：归规则管的点击用起始档、追分照加，别的照实际"')
  })

  it('结果卡：规则提前停了时写什么时候停的、为什么', () => {
    const html = result({ run: ruled({ stopped: { t: 3733, why: 'rule', ruleId: 'r2', bossId: 2 } }), plan: PLAN })
    expect(html).toContain('规则在开始后 1:02:13 停了：第 2 条规则说到此为止')
  })

  it('结果卡：正在重算时旧结果留着、变淡', () => {
    const html = result({ run: ruled(), plan: PLAN, loading: true })
    expect(html).toContain('ws-refreshing')
    expect(html).toContain('aria-label="正在重放"')
    expect(html).toContain('−8795万')
    expect(html).toContain('aria-busy="true"')
  })

  it('结果卡：方案不合格时写那句话和「改好以后会自动重放」，改之前的结果留着、变淡', () => {
    const problem = '第 1 条规则：满几只要在 1 到 50 之间'
    const html = result({ run: ruled(), plan: PLAN, problem })
    expect(html).toContain(problem)
    expect(html).toContain('改好以后会自动重放；下面是改之前的结果')
    expect(html).toContain('ws-refreshing')
    expect(html).toContain('−8795万')

    const empty = result({ plan: PLAN, problem })
    expect(empty).toContain(problem)
    expect(empty).toContain('改好以后会自动重放')
    expect(empty).not.toContain('下面是改之前的结果')
    expect(empty).not.toContain(RESULT_READING)
    expect(empty).toContain('aria-busy="false"')

    // 方案还没改好就换了一场：先列这一场实际的数，不说它是改之前的结果
    const moved = result({ run: plain(), plan: PLAN, problem })
    expect(moved).toContain('改好以后会自动重放；下面先只列实际的数')
    expect(columns(moved)).toBe(2)
    expect(moved).not.toContain('下面是改之前的结果')
  })

  it('结果卡：改了方案以后重放没成，说清楚手上的是改之前的，变淡', () => {
    const html = result({ run: ruled(), plan: PLAN, stale: true })
    expect(html).toContain(`<p class="wr-result-stale" role="status">${RESULT_STALE}</p>`)
    expect(html).toContain('ws-refreshing')
    expect(html).toContain('−8795万')
    expect(result({ run: ruled(), plan: PLAN })).not.toContain(RESULT_STALE)
  })

  it('结果卡：刚选了方案、结果还没回来时先列实际，说在等', () => {
    const html = result({ run: plain(), plan: PLAN, loading: true })
    expect(columns(html)).toBe(2)
    expect(html).toContain('正在按这个方案重放…')
    expect(html).not.toContain(RESULT_FIRES_TITLE)
  })

  it('打乱卡：能点时按钮写打乱 200 次对照，还没有结果', () => {
    const html = shuffle()
    expect(html).toContain(`aria-label="${SHUFFLE_TITLE}"`)
    expect(html).toContain(SHUFFLE_INTRO)
    expect(html).toContain('打乱 200 次对照')
    expect(button(html)).not.toContain('disabled')
    expect(html).not.toContain(SHUFFLE_FOOTNOTE)
    expect(html).not.toContain(SHUFFLE_WAIT)
  })

  it('打乱卡：没有方案时按钮禁用，旁边说先选一个带规则的方案', () => {
    const html = shuffle({ plan: null })
    expect(button(html)).toContain('disabled')
    expect(button(html)).toContain('aria-describedby')
    expect(html).toContain('先选一个带规则的方案')
  })

  it('打乱卡：全部场次时按钮写明，旁边提示要等几秒', () => {
    const html = shuffle({ scope: 'all' })
    expect(html).toContain('全部场次打乱 200 次对照')
    expect(html).toContain(SHUFFLE_WAIT)
    expect(button(html)).not.toContain('disabled')
  })

  it('打乱卡：正在打乱时按钮禁用，写正在打乱', () => {
    const html = shuffle({ loading: true })
    expect(button(html)).toContain('disabled')
    expect(html).toContain(SHUFFLE_BUSY)
    expect(html).toContain('aria-busy="true"')
  })

  it('打乱卡：有结果时写数字句、结论句和小字，按钮变成再打乱一次', () => {
    const html = shuffle({ shuffle: SHUFFLE })
    expect(html).toContain('第 231 场：174 只大怪')
    expect(html).toContain(shuffleSentence(SHUFFLE))
    expect(html).toContain(shuffleSpread(SHUFFLE))
    expect(html).toContain(shuffleVerdict(SHUFFLE))
    expect(html).toContain(SHUFFLE_FOOTNOTE)
    expect(html).toContain('再打乱一次')
    expect(html).not.toContain(SHUFFLE_STALE)
  })

  it('打乱卡：结果是改之前的时在上面说一声，按钮回到打乱 200 次对照', () => {
    const html = shuffle({ shuffle: SHUFFLE, stale: true })
    expect(html).toContain(SHUFFLE_STALE)
    expect(html).toContain('打乱 200 次对照')
    expect(html).not.toContain('再打乱一次')
    expect(html).toContain(shuffleVerdict(SHUFFLE))
  })

  it('打乱卡：打乱多少次都一样时不画图', () => {
    const html = shuffle({ shuffle: SHUFFLE_ZERO })
    expect(html).toContain('每一次都是 0。')
    expect(html).toContain('多半是一次都没触发')
    expect(html).not.toContain('<figure')
    expect(shuffle({ shuffle: SHUFFLE })).toContain('<figure')
  })
})
