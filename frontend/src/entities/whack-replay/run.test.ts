import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiUrl } from '../../shared/api'
import {
  SHUFFLE_SEED_MAX, SHUFFLE_TIMES, SHUFFLE_TIMES_MAX, changeReplayPlans, getReplayPlans, getReplaySessions, putReplayPlans, runReplay,
  runReplayAll, runReplayShuffle,
} from './api'
import { toReplayPlan } from './plan'
import {
  REPLAY_COLORS, REPLAY_SERIES_LABELS, fireCounts, ledgerGain, returnRate, toReplayAll, toReplayBoss, toReplayRun,
  toReplaySessionRow, toReplaySessions, toReplayShuffle, toReplayTotals,
} from './run'
import type {
  ReplayAllResponseWire, ReplayBossWire, ReplayNotesWire, ReplayPlanWire, ReplayPlansResponseWire, ReplayRunResponseWire,
  ReplaySessionRowWire, ReplaySessionsResponseWire, ReplayShuffleResponseWire, ReplaySumWire, ReplayTotalsWire,
} from './wire'

// 样本照后端接口给的样子写：一场打完的对局（231），实际亏 2.04 亿，换成方案以后亏 1.21 亿

const STARTED = '2026-12-24T07:15:57-07:00'
const ENDED = '2026-12-24T09:10:08-07:00'

const SESSION_ROW: ReplaySessionRowWire = {
  id: 231, started_at: STARTED, ended_at: ENDED, lasted_s: 6850.9, bosses: 174, kills: 120, timeouts: 40,
  start: 208_380_000, end: 3_890_400, stake_low: 1000, stake_boss: 100_000,
}

const TOTALS: ReplayTotalsWire = {
  gain: -204_489_600, low: -210_000_000, high: 5_000_000, boss_cost: 531_000_000, boss_reward: 330_000_000, taps: 16_120,
  kills: 120, timeouts: 40, net: -1234,
}
const BASE_TOTALS: ReplayTotalsWire = {
  ...TOTALS, gain: -152_000_000, low: -160_000_000, high: 2_500_000, boss_cost: 265_500_000, boss_reward: 165_000_000,
}
const RULE_TOTALS: ReplayTotalsWire = {
  ...TOTALS, gain: -121_000_000, low: -130_000_000, high: 4_000_000, boss_cost: 300_000_000, boss_reward: 200_000_000,
  net: -1100,
}

/** 超时的一只：149 下全受规则管，规则下用的是 5 万档。 */
const ESCAPED: ReplayBossWire = {
  id: 143_489, class_name: '白熊', slot: -2, result: 'escaped', reason: null, ours: false, t_appear: 7.93, t_first: 9.64,
  t_last: 59.14, t_decided: 60.05, sent: 149, paid: 141, controlled: 149, payout: null, payout_note: null, net: -141,
  actual: { stake: 100_000, mixed: false, cost: 14_100_000, reward: 0 },
  rule: { stake: 50_000, mixed: false, cost: 7_050_000, reward: 0 },
  fired: ['r1'], stake_after: 100_000,
}

/** 我们打掉的一只：300 倍，规则下用的是 20 万档。 */
const KILLED: ReplayBossWire = {
  id: 143_538, class_name: '龙龟', slot: 3, result: 'killed', reason: null, ours: true, t_appear: 3700.2, t_first: 3701,
  t_last: 3720.4, t_decided: 3721.5, sent: 60, paid: 58, controlled: 60, payout: 300, payout_note: 'refigured', net: 242,
  actual: { stake: 100_000, mixed: true, cost: 5_800_000, reward: 30_000_000 },
  rule: { stake: 200_000, mixed: false, cost: 11_600_000, reward: 60_000_000 },
  fired: ['r2', 'r3'], stake_after: 50_000,
}

const NOTES: ReplayNotesWire = {
  labels: { paid: 16_120, free: 610, unread: 380, na: 52 }, estimated: 1, odd: 0, refigured: 0, uncredited: 0, vaults: 3,
  vaults_scaled: 2, ledger_gap: 920_000,
}

/** 套了方案的一场。 */
const RUN: ReplayRunResponseWire = {
  ok: true,
  session: {
    id: 231, started_at: STARTED, ended_at: ENDED, duration_s: 6850.9, stake_low: 1000, stake_boss: 100_000,
    start: 208_380_000, end: 3_890_400,
  },
  actual: TOTALS,
  base: BASE_TOTALS,
  rule: RULE_TOTALS,
  diff: 83_489_600,
  fires: [{ rule_id: 'r1', count: 12 }, { rule_id: 'r2', count: 0 }],
  stopped: null,
  bosses: [ESCAPED, KILLED],
  bonuses: [{ id: 607, t: 784.11, stake: 200_000, payout: 50, reward: 10_000_000, scaled: true, rule_reward: 5_000_000 }],
  curve: [[9.5, 0, 0], [10.6, -100_000, -50_000], [6850.9, -204_489_600, -121_000_000]],
  lanes: { actual: [[9.64, 59.14, 100_000, 149]], rule: [[9.64, 59.14, 50_000, 149]] },
  notes: NOTES,
}

/** 不套规则（plan 为 null）的同一场：只有实际那一半。 */
const BARE_RUN: ReplayRunResponseWire = {
  ...RUN,
  base: null,
  rule: null,
  diff: null,
  fires: [],
  bosses: [{ ...ESCAPED, rule: null, fired: [], stake_after: null }],
  bonuses: [{ ...RUN.bonuses[0], rule_reward: null }],
  curve: [[9.5, 0, null], [10.6, -100_000, null]],
  lanes: { actual: RUN.lanes.actual, rule: null },
}

const SUM: ReplaySumWire = {
  gain: 661_000_000, boss_cost: 36_515_000_000, boss_reward: 35_400_000_000, taps: 518_000, kills: 4848, timeouts: 1194,
}

const ALL: ReplayAllResponseWire = {
  ok: true,
  sessions: [
    {
      id: 230, started_at: '2026-12-23T20:01:10-07:00', lasted_s: 3600.5, bosses: 90, actual: null, base: null, rule: null,
      edge: null, taps: 8000, fired: 0, stopped: 'broke',
    },
    {
      id: 231, started_at: STARTED, lasted_s: 6850.9, bosses: 174, actual: -204_489_600, base: -152_000_000,
      rule: -121_000_000, edge: 31_000_000, taps: 16_120, fired: 15, stopped: null,
    },
  ],
  total: {
    sessions: 138,
    actual: SUM,
    base: { ...SUM, gain: 480_000_000, boss_cost: 20_000_000_000, boss_reward: 19_500_000_000 },
    rule: { ...SUM, gain: 512_000_000, boss_cost: 24_000_000_000, boss_reward: 23_600_000_000, taps: 517_000 },
  },
  better: 60,
  worse: 70,
  same: 8,
  fires: [{ rule_id: 'r1', count: 812 }, { rule_id: 'r2', count: 0 }],
  skipped: [{ id: 232, why: 'running' }, { id: 215, why: 'empty' }],
  took_ms: 5321,
}

const SHUFFLE: ReplayShuffleResponseWire = {
  ok: true, session_id: 231, times: 200, seed: 1, sessions: 1, bosses: 174, real: 31_000_000, mean: -1_200_000,
  sd: 14_000_000, p5: -23_000_000, p50: -900_000, p95: 19_000_000, low: -40_100_000, high: 36_500_000, rank: 93,
  bins: [{ from: -42_000_000, to: -38_000_000, count: 3 }, { from: -38_000_000, to: -34_000_000, count: 0 }],
}

const PLAN_WIRE: ReplayPlanWire = {
  id: 'p-1', name: '超时升一档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stop_gain_wan: 0,
  stop_gain_pct: 0, stop_loss_wan: 0, chase: 0,
  rules: [{ id: 'r1', on: true, when: { kind: 'timeout', count: 1, streak: true }, then: { kind: 'step', by: 1 } }],
}

/** 去掉几个键的一份：后端没带这几项时的样子。 */
function without<T extends object>(value: T, ...keys: (keyof T)[]): Partial<T> {
  const copy: Partial<T> = { ...value }
  for (const key of keys) delete copy[key]
  return copy
}

/** 一处改坏了的样本：键是哪一项，值是改成了什么。 */
type Patch = Record<string, unknown>

describe('对局列表', () => {
  it('一行读成驼峰的', () => {
    expect(toReplaySessionRow(SESSION_ROW)).toEqual({
      id: 231, startedAt: STARTED, endedAt: ENDED, lastedS: 6850.9, bosses: 174, kills: 120, timeouts: 40,
      start: 208_380_000, end: 3_890_400, stakeLow: 1000, stakeBoss: 100_000,
    })
  })

  it('还在打的、没有余额的、没记下设置的：那几项是 null', () => {
    expect(toReplaySessionRow({ ...SESSION_ROW, ended_at: null, start: null, end: null, stake_low: null, stake_boss: null }))
      .toMatchObject({ id: 231, endedAt: null, start: null, end: null, stakeLow: null, stakeBoss: null })
    // 没带和 null 一样
    expect(toReplaySessionRow(without(SESSION_ROW, 'ended_at', 'start', 'end', 'stake_low', 'stake_boss')))
      .toMatchObject({ id: 231, endedAt: null, start: null, end: null, stakeLow: null, stakeBoss: null })
    // 一只大怪都没点过的一场也是一行
    expect(toReplaySessionRow({ ...SESSION_ROW, lasted_s: 0, bosses: 0, kills: 0, timeouts: 0 }))
      .toMatchObject({ lastedS: 0, bosses: 0, kills: 0, timeouts: 0 })
  })

  it('不是这种内容的行不要', () => {
    expect(toReplaySessionRow(null)).toBeNull()
    expect(toReplaySessionRow([SESSION_ROW])).toBeNull()
    const bad: Patch[] = [
      { id: '231' }, { id: -1 }, { id: 1.5 }, { started_at: '' }, { started_at: null }, { lasted_s: -1 }, { lasted_s: null },
      { bosses: 1.5 }, { kills: -1 }, { timeouts: '40' }, { start: 1.5 }, { end: -5 }, { stake_low: '1000' },
      { stake_boss: -1 },
      // 本金和最后一笔要么都有，要么都没有
      { start: null }, { end: null },
    ]
    for (const patch of bad) expect(toReplaySessionRow({ ...SESSION_ROW, ...patch }), JSON.stringify(patch)).toBeNull()
    for (const key of ['id', 'started_at', 'lasted_s', 'bosses', 'kills', 'timeouts'] as const) {
      expect(toReplaySessionRow(without(SESSION_ROW, key)), key).toBeNull()
    }
  })

  it('整个回答：正在打的是哪一场，和各场（最新的在前）', () => {
    const body: ReplaySessionsResponseWire = {
      ok: true, running: 232, sessions: [{ ...SESSION_ROW, id: 232, ended_at: null }, SESSION_ROW],
    }
    const list = toReplaySessions(body)!
    expect(list.running).toBe(232)
    expect(list.sessions.map(row => [row.id, row.endedAt])).toEqual([[232, null], [231, ENDED]])
    // 没在打、库是空的
    expect(toReplaySessions({ ok: true, running: null, sessions: [] })).toEqual({ running: null, sessions: [] })
    expect(toReplaySessions({ ok: true, sessions: [] })).toEqual({ running: null, sessions: [] })
  })

  it('有一行不对，或者不是这种回答：整个不要', () => {
    expect(toReplaySessions(null)).toBeNull()
    expect(toReplaySessions([SESSION_ROW])).toBeNull()
    expect(toReplaySessions({ ok: true, running: null })).toBeNull()
    expect(toReplaySessions({ ok: true, running: null, sessions: {} })).toBeNull()
    expect(toReplaySessions({ ok: true, running: '232', sessions: [] })).toBeNull()
    expect(toReplaySessions({ ok: true, running: -1, sessions: [] })).toBeNull()
    expect(toReplaySessions({ ok: true, running: null, sessions: [SESSION_ROW, { ...SESSION_ROW, id: null }] })).toBeNull()
  })
})

describe('合计', () => {
  it('一份合计读成驼峰的', () => {
    expect(toReplayTotals(TOTALS)).toEqual({
      gain: -204_489_600, low: -210_000_000, high: 5_000_000, bossCost: 531_000_000, bossReward: 330_000_000, taps: 16_120,
      kills: 120, timeouts: 40, net: -1234,
    })
  })

  it('没有余额时盈亏、最低点、最高点是 null；什么都没打的一场全是 0', () => {
    expect(toReplayTotals({ ...TOTALS, gain: null, low: null, high: null }))
      .toMatchObject({ gain: null, low: null, high: null, bossCost: 531_000_000, net: -1234 })
    expect(toReplayTotals(without(TOTALS, 'gain', 'low', 'high'))).toMatchObject({ gain: null, low: null, high: null })
    expect(toReplayTotals({ gain: 0, low: 0, high: 0, boss_cost: 0, boss_reward: 0, taps: 0, kills: 0, timeouts: 0, net: 0 }))
      .toEqual({ gain: 0, low: 0, high: 0, bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0, net: 0 })
    // 大怪盈亏（次）可以是小数
    expect(toReplayTotals({ ...TOTALS, net: -1234.5 })?.net).toBe(-1234.5)
  })

  it('不是这种内容的合计不要', () => {
    expect(toReplayTotals(null)).toBeNull()
    expect(toReplayTotals([TOTALS])).toBeNull()
    const bad: Patch[] = [
      { gain: '0' }, { low: Number.NaN }, { high: '5' }, { boss_cost: null }, { boss_cost: -1 }, { boss_reward: -1 },
      { boss_reward: '0' }, { taps: 1.5 }, { taps: -1 }, { kills: null }, { timeouts: '40' }, { net: null },
      { net: '-1234' },
    ]
    for (const patch of bad) expect(toReplayTotals({ ...TOTALS, ...patch }), JSON.stringify(patch)).toBeNull()
    for (const key of ['boss_cost', 'boss_reward', 'taps', 'kills', 'timeouts', 'net'] as const) {
      expect(toReplayTotals(without(TOTALS, key)), key).toBeNull()
    }
  })

  it('回本：拿回的钱 ÷ 扣的钱；一分钱没扣时没有', () => {
    expect(returnRate({ bossCost: 500, bossReward: 450 })).toBeCloseTo(0.9)
    expect(returnRate(toReplayTotals(TOTALS)!)).toBeCloseTo(330 / 531)
    expect(returnRate({ bossCost: 500, bossReward: 0 })).toBe(0)
    expect(returnRate({ bossCost: 0, bossReward: 0 })).toBeNull()
  })
})

describe('一只大怪', () => {
  it('超时的一只', () => {
    expect(toReplayBoss(ESCAPED)).toEqual({
      id: 143_489, className: '白熊', slot: -2, result: 'escaped', reason: null, ours: false, tAppear: 7.93, tFirst: 9.64,
      tLast: 59.14, tDecided: 60.05, sent: 149, paid: 141, controlled: 149, payout: null, payoutNote: null, net: -141,
      actual: { stake: 100_000, mixed: false, cost: 14_100_000, reward: 0 },
      rule: { stake: 50_000, mixed: false, cost: 7_050_000, reward: 0 },
      fired: ['r1'], stakeAfter: 100_000,
    })
  })

  it('我们打掉的一只：带着倍数、倍数是怎么来的、触发的规则', () => {
    expect(toReplayBoss(KILLED)).toMatchObject({
      id: 143_538, className: '龙龟', slot: 3, result: 'killed', ours: true, payout: 300, payoutNote: 'refigured', net: 242,
      actual: { stake: 100_000, mixed: true, cost: 5_800_000, reward: 30_000_000 },
      rule: { stake: 200_000, mixed: false, cost: 11_600_000, reward: 60_000_000 },
      fired: ['r2', 'r3'], stakeAfter: 50_000,
    })
  })

  it('没有方案（或者规则已经停了）时规则那一半是 null', () => {
    expect(toReplayBoss({ ...ESCAPED, rule: null, fired: [], stake_after: null }))
      .toMatchObject({ id: 143_489, rule: null, fired: [], stakeAfter: null })
    // 可以是 null 的几项没带也一样
    expect(toReplayBoss(without(ESCAPED, 'reason', 'payout', 'payout_note', 'rule', 'stake_after')))
      .toMatchObject({ id: 143_489, reason: null, payout: null, payoutNote: null, rule: null, stakeAfter: null })
  })

  it('不确定的带着原因；被抢的、只点了一下的、龙头那样的位置也读得进来', () => {
    expect(toReplayBoss({ ...ESCAPED, result: 'uncertain', reason: 'scene_change', ours: true, payout: 88.5, payout_note: 'odd' }))
      .toMatchObject({ result: 'uncertain', reason: 'scene_change', ours: true, payout: 88.5, payoutNote: 'odd' })
    expect(toReplayBoss({ ...ESCAPED, result: 'stolen' })?.result).toBe('stolen')
    expect(toReplayBoss({ ...KILLED, payout_note: 'estimated' })?.payoutNote).toBe('estimated')
    expect(toReplayBoss({ ...ESCAPED, class_name: '' })?.className).toBe('')
    expect(toReplayBoss({ ...ESCAPED, slot: -100, t_last: 9.64, sent: 1, paid: 0, controlled: 0, net: 0 }))
      .toMatchObject({ slot: -100, tFirst: 9.64, tLast: 9.64, sent: 1, paid: 0, controlled: 0, net: 0 })
  })

  it('不是这种内容的不要', () => {
    expect(toReplayBoss(null)).toBeNull()
    expect(toReplayBoss('白熊')).toBeNull()
    const bad: Patch[] = [
      { id: -1 }, { id: '143489' }, { class_name: null }, { class_name: 7 }, { slot: 1.5 }, { slot: null },
      { result: 'dead' }, { result: null }, { ours: 1 }, { ours: null }, { t_appear: null }, { t_first: '9.64' },
      { t_last: null }, { t_decided: Number.NaN },
      // 最后一下不会比第一下早
      { t_last: 9.63 },
      { sent: -1 }, { sent: 1.5 }, { paid: null }, { controlled: '149' }, { payout: '300' }, { payout_note: 'guess' },
      { net: null }, { actual: null }, { actual: { ...ESCAPED.actual, stake: -1 } },
      { actual: { ...ESCAPED.actual, mixed: 0 } }, { actual: { ...ESCAPED.actual, cost: null } },
      { actual: { ...ESCAPED.actual, reward: '0' } }, { rule: {} }, { rule: { ...ESCAPED.actual, mixed: 'no' } },
      { fired: null }, { fired: 'r1' }, { fired: ['r1', 2] }, { fired: [''] }, { stake_after: -1 }, { stake_after: 1.5 },
    ]
    for (const patch of bad) expect(toReplayBoss({ ...ESCAPED, ...patch }), JSON.stringify(patch)).toBeNull()
    const required = [
      'id', 'class_name', 'slot', 'result', 'ours', 't_appear', 't_first', 't_last', 't_decided', 'sent', 'paid',
      'controlled', 'net', 'actual', 'fired',
    ] as const
    for (const key of required) expect(toReplayBoss(without(ESCAPED, key)), key).toBeNull()
  })

  it('一只在一种打法里的金币盈亏：拿回的 − 扣的', () => {
    const killed = toReplayBoss(KILLED)!
    expect(ledgerGain(killed.actual)).toBe(24_200_000)
    expect(ledgerGain(killed.rule!)).toBe(48_400_000)
    expect(ledgerGain(toReplayBoss(ESCAPED)!.actual)).toBe(-14_100_000)
  })
})

describe('重放一场', () => {
  it('套了方案：三份合计、差多少、触发、每只、钥匙、曲线、档位段、怎么算的', () => {
    const run = toReplayRun(RUN)!
    expect(run.session).toEqual({
      id: 231, startedAt: STARTED, endedAt: ENDED, durationS: 6850.9, stakeLow: 1000, stakeBoss: 100_000,
      start: 208_380_000, end: 3_890_400,
    })
    expect(run.actual).toEqual(toReplayTotals(TOTALS))
    expect(run.base).toEqual(toReplayTotals(BASE_TOTALS))
    expect(run.rule).toEqual(toReplayTotals(RULE_TOTALS))
    expect(run.diff).toBe(83_489_600)
    expect(run.fires).toEqual([{ ruleId: 'r1', count: 12 }, { ruleId: 'r2', count: 0 }])
    expect(run.stopped).toBeNull()
    expect(run.bosses).toEqual([toReplayBoss(ESCAPED), toReplayBoss(KILLED)])
    expect(run.bonuses).toEqual([
      { id: 607, t: 784.11, stake: 200_000, payout: 50, reward: 10_000_000, scaled: true, ruleReward: 5_000_000 },
    ])
    expect(run.curve).toEqual([[9.5, 0, 0], [10.6, -100_000, -50_000], [6850.9, -204_489_600, -121_000_000]])
    expect(run.lanes).toEqual({ actual: [[9.64, 59.14, 100_000, 149]], rule: [[9.64, 59.14, 50_000, 149]] })
    expect(run.notes).toEqual({
      labels: { paid: 16_120, free: 610, unread: 380, na: 52 }, estimated: 1, odd: 0, refigured: 0, uncredited: 0,
      vaults: 3, vaultsScaled: 2, ledgerGap: 920_000,
    })
    expect(Object.keys(run).sort()).toEqual([
      'actual', 'base', 'bonuses', 'bosses', 'curve', 'diff', 'fires', 'lanes', 'notes', 'rule', 'session', 'stopped',
    ])
  })

  it('不套规则：规则那一半全是 null，没有触发', () => {
    const run = toReplayRun(BARE_RUN)!
    expect(run).toMatchObject({ base: null, rule: null, diff: null, fires: [], stopped: null })
    expect(run.actual).toEqual(toReplayTotals(TOTALS))
    expect(run.bosses).toHaveLength(1)
    expect(run.bosses[0]).toMatchObject({ rule: null, fired: [], stakeAfter: null })
    expect(run.bonuses[0]).toMatchObject({ reward: 10_000_000, scaled: true, ruleReward: null })
    expect(run.curve).toEqual([[9.5, 0, null], [10.6, -100_000, null]])
    expect(run.lanes).toEqual({ actual: [[9.64, 59.14, 100_000, 149]], rule: null })
    // 可以是 null 的那几项没带也一样
    expect(toReplayRun(without(BARE_RUN, 'base', 'rule', 'diff', 'stopped')))
      .toMatchObject({ base: null, rule: null, diff: null, stopped: null })
  })

  it('规则提前停了：哪一刻、为什么、哪条规则、哪只大怪；之后曲线上规则那一项是 null', () => {
    const run = toReplayRun({
      ...RUN,
      stopped: { t: 3721.5, why: 'rule', rule_id: 'r3', boss_id: 143_538 },
      curve: [[9.5, 0, 0], [3721.5, -80_000_000, -40_000_000], [6850.9, -204_489_600, null]],
    })!
    expect(run.stopped).toEqual({ t: 3721.5, why: 'rule', ruleId: 'r3', bossId: 143_538 })
    expect(run.curve.map(point => point[2])).toEqual([0, -40_000_000, null])
    for (const why of ['gain', 'loss', 'broke'] as const) {
      expect(toReplayRun({ ...RUN, stopped: { t: 100, why, rule_id: null, boss_id: null } })?.stopped)
        .toEqual({ t: 100, why, ruleId: null, bossId: null })
    }
    // 只带了时刻和原因
    expect(toReplayRun({ ...RUN, stopped: { t: 100, why: 'broke' } })?.stopped)
      .toEqual({ t: 100, why: 'broke', ruleId: null, bossId: null })
  })

  it('一场什么都没有的对局（没有余额、没点过大怪、还在打）也读得进来', () => {
    const run = toReplayRun({
      ...BARE_RUN,
      session: { ...RUN.session, ended_at: null, stake_low: null, stake_boss: null, start: null, end: null },
      actual: { gain: null, low: null, high: null, boss_cost: 0, boss_reward: 0, taps: 0, kills: 0, timeouts: 0, net: 0 },
      bosses: [],
      bonuses: [],
      curve: [],
      lanes: { actual: [], rule: null },
      notes: { ...NOTES, ledger_gap: null },
    })!
    expect(run.session).toMatchObject({ id: 231, endedAt: null, stakeLow: null, stakeBoss: null, start: null, end: null })
    expect(run.actual).toMatchObject({ gain: null, low: null, high: null, bossCost: 0 })
    expect([run.bosses, run.bonuses, run.curve, run.lanes.actual]).toEqual([[], [], [], []])
    expect(run.notes.ledgerGap).toBeNull()
  })

  it('曲线和档位段：同一刻可以有两个点，多带的项不要', () => {
    const run = toReplayRun({
      ...RUN,
      curve: [[9.5, 0, 0], [9.5, -100_000, -50_000, 'extra']],
      lanes: { actual: [[9.64, 9.64, 100_000, 1, 'extra']], rule: [] },
    })!
    expect(run.curve).toEqual([[9.5, 0, 0], [9.5, -100_000, -50_000]])
    expect(run.lanes).toEqual({ actual: [[9.64, 9.64, 100_000, 1]], rule: [] })
  })

  it('有一处不是这种内容，整个回答都不要', () => {
    expect(toReplayRun(null)).toBeNull()
    expect(toReplayRun([RUN])).toBeNull()
    const [bonus] = RUN.bonuses
    const bad: Patch[] = [
      { session: null }, { session: { ...RUN.session, id: null } }, { session: { ...RUN.session, started_at: '' } },
      { session: { ...RUN.session, duration_s: -1 } }, { session: { ...RUN.session, duration_s: null } },
      // 本金和最后一笔要么都有，要么都没有
      { session: { ...RUN.session, start: null } },
      { session: { ...RUN.session, stake_boss: '100000' } },
      { actual: null }, { actual: { ...TOTALS, net: null } }, { base: { ...TOTALS, taps: -1 } }, { rule: [] },
      { diff: '0' },
      { fires: null }, { fires: [{ rule_id: '', count: 1 }] }, { fires: [{ rule_id: 'r1', count: -1 }] },
      { fires: [{ rule_id: 'r1' }] }, { fires: [null] },
      { stopped: { t: 100, why: 'bored', rule_id: null, boss_id: null } },
      { stopped: { why: 'rule', rule_id: 'r1', boss_id: 5 } },
      { stopped: { t: 100, why: 'rule', rule_id: 'r1', boss_id: -5 } }, { stopped: 'rule' },
      { bosses: null }, { bosses: [ESCAPED, { ...KILLED, result: 'dead' }] },
      { bonuses: null }, { bonuses: [{ ...bonus, scaled: 1 }] }, { bonuses: [{ ...bonus, reward: null }] },
      { bonuses: [{ ...bonus, stake: -1 }] }, { bonuses: [{ ...bonus, payout: '50' }] }, { bonuses: [{ ...bonus, t: null }] },
      { bonuses: [{ ...bonus, id: 1.5 }] }, { bonuses: [{ ...bonus, rule_reward: '5000000' }] },
      { curve: null }, { curve: [[9.5, 0]] }, { curve: [[9.5, null, 0]] }, { curve: [['9.5', 0, 0]] },
      { curve: [[9.5, 0, '0']] }, { curve: [{ t: 9.5, actual: 0, rule: 0 }] },
      // 曲线要按时间排
      { curve: [[10.6, 0, 0], [9.5, -100_000, -50_000]] },
      { lanes: null }, { lanes: { rule: [] } }, { lanes: { actual: [[9.64, 59.14, 100_000]], rule: null } },
      // 一段的最后一下不会比第一下早
      { lanes: { actual: [[59.14, 9.64, 100_000, 149]], rule: null } },
      { lanes: { actual: [[9.64, 59.14, 100_000, 1.5]], rule: null } },
      { lanes: { actual: [[9.64, 59.14, -1, 149]], rule: null } }, { lanes: { actual: [], rule: {} } },
      { lanes: { actual: [], rule: [[9.64, 59.14, '50000', 149]] } },
      { notes: null }, { notes: { ...NOTES, labels: null } }, { notes: { ...NOTES, labels: { ...NOTES.labels, na: -1 } } },
      { notes: { ...NOTES, labels: without(NOTES.labels, 'unread') } }, { notes: { ...NOTES, estimated: null } },
      { notes: { ...NOTES, odd: 1.5 } }, { notes: { ...NOTES, refigured: '0' } }, { notes: { ...NOTES, uncredited: -1 } },
      { notes: { ...NOTES, vaults: null } }, { notes: { ...NOTES, vaults_scaled: null } },
      { notes: { ...NOTES, ledger_gap: '920000' } },
    ]
    for (const patch of bad) expect(toReplayRun({ ...RUN, ...patch }), JSON.stringify(patch)).toBeNull()
    for (const key of ['session', 'actual', 'fires', 'bosses', 'bonuses', 'curve', 'lanes', 'notes'] as const) {
      expect(toReplayRun(without(RUN, key)), key).toBeNull()
    }
  })

  it('每条规则触发了几次，按规则的 id 查', () => {
    const counts = fireCounts(toReplayRun(RUN)!.fires)
    expect([counts.get('r1'), counts.get('r2'), counts.get('gone')]).toEqual([12, 0, undefined])
    expect(fireCounts(toReplayAll(ALL)!.fires).get('r1')).toBe(812)
    expect(fireCounts([]).size).toBe(0)
  })
})

describe('全部场次', () => {
  it('一场一行、各场相加、规则好坏的场次数、没算的', () => {
    expect(toReplayAll(ALL)).toEqual({
      sessions: [
        {
          id: 230, startedAt: '2026-12-23T20:01:10-07:00', lastedS: 3600.5, bosses: 90, actual: null, base: null, rule: null,
          edge: null, taps: 8000, fired: 0, stopped: 'broke',
        },
        {
          id: 231, startedAt: STARTED, lastedS: 6850.9, bosses: 174, actual: -204_489_600, base: -152_000_000,
          rule: -121_000_000, edge: 31_000_000, taps: 16_120, fired: 15, stopped: null,
        },
      ],
      total: {
        sessions: 138,
        actual: { gain: 661_000_000, bossCost: 36_515_000_000, bossReward: 35_400_000_000, taps: 518_000, kills: 4848, timeouts: 1194 },
        base: { gain: 480_000_000, bossCost: 20_000_000_000, bossReward: 19_500_000_000, taps: 518_000, kills: 4848, timeouts: 1194 },
        rule: { gain: 512_000_000, bossCost: 24_000_000_000, bossReward: 23_600_000_000, taps: 517_000, kills: 4848, timeouts: 1194 },
      },
      better: 60,
      worse: 70,
      same: 8,
      fires: [{ ruleId: 'r1', count: 812 }, { ruleId: 'r2', count: 0 }],
      skipped: [{ id: 232, why: 'running' }, { id: 215, why: 'empty' }],
      tookMs: 5321,
    })
  })

  it('合计只有相加得出来的那几项：多带的最低点、最高点不要；回本照样算', () => {
    const all = toReplayAll({ ...ALL, total: { ...ALL.total, actual: { ...SUM, low: -1, high: 1, net: 5 } } })!
    expect(Object.keys(all.total.actual).sort()).toEqual(['bossCost', 'bossReward', 'gain', 'kills', 'taps', 'timeouts'])
    expect(returnRate(all.total.actual)).toBeCloseTo(35_400 / 36_515)
  })

  it('一场都没算（库是空的）也读得进来', () => {
    const zero: ReplaySumWire = { gain: null, boss_cost: 0, boss_reward: 0, taps: 0, kills: 0, timeouts: 0 }
    const all = toReplayAll({
      ...ALL, sessions: [], total: { sessions: 0, actual: zero, base: zero, rule: zero }, better: 0, worse: 0, same: 0,
      fires: [], skipped: [], took_ms: 12.5,
    })!
    expect(all).toMatchObject({ sessions: [], better: 0, worse: 0, same: 0, fires: [], skipped: [], tookMs: 12.5 })
    expect(all.total).toEqual({
      sessions: 0,
      actual: { gain: null, bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0 },
      base: { gain: null, bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0 },
      rule: { gain: null, bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0 },
    })
    expect(returnRate(all.total.rule)).toBeNull()
  })

  it('一场的规则提前停的四种原因都认', () => {
    const [, row] = ALL.sessions
    for (const stopped of ['rule', 'gain', 'loss', 'broke'] as const) {
      expect(toReplayAll({ ...ALL, sessions: [{ ...row, stopped }] })?.sessions[0].stopped).toBe(stopped)
    }
    expect(toReplayAll({ ...ALL, sessions: [without(row, 'actual', 'base', 'rule', 'edge', 'stopped')] })?.sessions[0])
      .toMatchObject({ id: 231, actual: null, base: null, rule: null, edge: null, stopped: null })
  })

  it('有一处不对，整个回答都不要', () => {
    expect(toReplayAll(null)).toBeNull()
    expect(toReplayAll([ALL])).toBeNull()
    const [, row] = ALL.sessions
    const bad: Patch[] = [
      { sessions: null }, { sessions: [{ ...row, id: null }] }, { sessions: [{ ...row, started_at: '' }] },
      { sessions: [{ ...row, lasted_s: -1 }] }, { sessions: [{ ...row, bosses: 1.5 }] },
      { sessions: [{ ...row, actual: '0' }] }, { sessions: [{ ...row, base: Number.NaN }] },
      { sessions: [{ ...row, rule: {} }] }, { sessions: [{ ...row, edge: '31000000' }] },
      { sessions: [{ ...row, taps: null }] }, { sessions: [{ ...row, fired: -1 }] },
      { sessions: [{ ...row, stopped: 'bored' }] }, { sessions: [row, null] },
      { total: null }, { total: { ...ALL.total, sessions: null } }, { total: { ...ALL.total, actual: null } },
      { total: { ...ALL.total, base: { ...SUM, boss_cost: -1 } } }, { total: { ...ALL.total, rule: { ...SUM, kills: 1.5 } } },
      { total: without(ALL.total, 'rule') },
      { better: null }, { worse: -1 }, { same: 1.5 }, { fires: {} }, { fires: [{ rule_id: 7, count: 1 }] },
      { skipped: null }, { skipped: [{ id: 232, why: 'bored' }] }, { skipped: [{ id: -1, why: 'empty' }] },
      { skipped: [{ why: 'empty' }] }, { took_ms: null }, { took_ms: -1 },
    ]
    for (const patch of bad) expect(toReplayAll({ ...ALL, ...patch }), JSON.stringify(patch)).toBeNull()
    for (const key of ['sessions', 'total', 'better', 'worse', 'same', 'fires', 'skipped', 'took_ms'] as const) {
      expect(toReplayAll(without(ALL, key)), key).toBeNull()
    }
  })
})

describe('打乱顺序对照', () => {
  it('读成驼峰的', () => {
    expect(toReplayShuffle(SHUFFLE)).toEqual({
      sessionId: 231, times: 200, seed: 1, sessions: 1, bosses: 174, real: 31_000_000, mean: -1_200_000, sd: 14_000_000,
      p5: -23_000_000, p50: -900_000, p95: 19_000_000, low: -40_100_000, high: 36_500_000, rank: 93,
      bins: [{ from: -42_000_000, to: -38_000_000, count: 3 }, { from: -38_000_000, to: -34_000_000, count: 0 }],
    })
  })

  it('全部场次一起打乱时 session_id 是 null', () => {
    expect(toReplayShuffle({ ...SHUFFLE, session_id: null, sessions: 138, bosses: 6042 }))
      .toMatchObject({ sessionId: null, sessions: 138, bosses: 6042 })
    expect(toReplayShuffle(without(SHUFFLE, 'session_id'))?.sessionId).toBeNull()
  })

  it('规则什么都没变时各个数都一样，只有一格；百分位两头都算在内', () => {
    const flat = toReplayShuffle({
      ...SHUFFLE, times: 1, seed: 0, real: 0, mean: 0, sd: 0, p5: 0, p50: 0, p95: 0, low: 0, high: 0, rank: 100,
      bins: [{ from: 0, to: 0, count: 1 }],
    })!
    expect(flat).toMatchObject({ times: 1, seed: 0, sd: 0, rank: 100, bins: [{ from: 0, to: 0, count: 1 }] })
    expect(toReplayShuffle({ ...SHUFFLE, rank: 0, bins: [] })).toMatchObject({ rank: 0, bins: [] })
    expect(toReplayShuffle({ ...SHUFFLE, rank: 12.5 })?.rank).toBe(12.5)
  })

  it('不是这种内容的不要', () => {
    expect(toReplayShuffle(null)).toBeNull()
    expect(toReplayShuffle([SHUFFLE])).toBeNull()
    const bad: Patch[] = [
      { session_id: '231' }, { session_id: -1 }, { times: 0 }, { times: 1.5 }, { times: null }, { seed: -1 },
      { seed: null }, { sessions: null }, { bosses: -1 }, { real: null }, { mean: '0' }, { sd: -1 }, { sd: null },
      { p5: null }, { p50: Number.NaN }, { p95: '1' }, { low: null }, { high: null }, { rank: -0.1 }, { rank: 100.1 },
      { rank: null }, { bins: null }, { bins: {} }, { bins: [{ from: 0, to: 1 }] },
      // 一格的上沿不会比下沿低
      { bins: [{ from: 1, to: 0, count: 1 }] },
      { bins: [{ from: 0, to: 1, count: -1 }] }, { bins: [{ from: '0', to: 1, count: 1 }] }, { bins: [null] },
    ]
    for (const patch of bad) expect(toReplayShuffle({ ...SHUFFLE, ...patch }), JSON.stringify(patch)).toBeNull()
    const required = [
      'times', 'seed', 'sessions', 'bosses', 'real', 'mean', 'sd', 'p5', 'p50', 'p95', 'low', 'high', 'rank', 'bins',
    ] as const
    for (const key of required) expect(toReplayShuffle(without(SHUFFLE, key)), key).toBeNull()
  })
})

describe('页面上的叫法', () => {
  it('三份数前后一个说法；实际和规则下两条线各一个颜色', () => {
    expect(REPLAY_SERIES_LABELS).toEqual({ actual: '实际', base: '只用起始档', rule: '规则下' })
    expect(REPLAY_COLORS).toEqual({ actual: '#257de0', rule: '#f47230' })
  })
})

describe('接口函数', () => {
  const PLAN = toReplayPlan(PLAN_WIRE)!
  const BOOK: ReplayPlansResponseWire = { ok: true, plans: [PLAN_WIRE], examples: [{ ...PLAN_WIRE, id: 'ex-timeout' }] }

  /** 把 fetch 换成假的：不管问什么都回这一份。测试里不会真的发请求。 */
  function answer(body: unknown, status = 200) {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), {
      status, headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  /** 发出去的那一个请求：地址、方法、请求体（没有请求体为 undefined）。 */
  function sent(fetchMock: ReturnType<typeof answer>) {
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    const body: unknown = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    return { url, method: init?.method, body }
  }

  /** 这次调用抛出来的东西。 */
  async function thrown(call: Promise<unknown>): Promise<unknown> {
    return call.then(() => null, (error: unknown) => error)
  }

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('读取对局：GET sessions', async () => {
    const fetchMock = answer({ ok: true, running: 232, sessions: [SESSION_ROW] })
    const list = await getReplaySessions()
    expect(list.running).toBe(232)
    expect(list.sessions.map(row => row.id)).toEqual([231])
    expect(sent(fetchMock)).toEqual({ url: apiUrl('/api/whack/replay/sessions'), method: 'GET', body: undefined })
  })

  it('读取方案：GET plans，回来的是已保存的和示例', async () => {
    const fetchMock = answer(BOOK)
    const book = await getReplayPlans()
    expect(book.plans).toEqual([PLAN])
    expect(book.examples.map(plan => plan.id)).toEqual(['ex-timeout'])
    expect(sent(fetchMock)).toEqual({ url: apiUrl('/api/whack/replay/plans'), method: 'GET', body: undefined })
  })

  it('保存方案：PUT plans，整份发过去，每个方案都是规范形式', async () => {
    const fetchMock = answer(BOOK)
    // 草稿里名字带着空白、用不上的字段有别的数：发出去的还是规范形式
    const draft = { ...PLAN, name: ' 超时升一档 ', rules: PLAN.rules.map(rule => ({ ...rule, when: { ...rule.when, value: 9 } })) }
    const book = await putReplayPlans([draft])
    expect(book.plans).toEqual([PLAN])
    const request = sent(fetchMock)
    expect(request).toMatchObject({ url: apiUrl('/api/whack/replay/plans'), method: 'PUT' })
    expect(request.body).toStrictEqual({ plans: [PLAN_WIRE] })
  })

  it('改已保存的方案：先读后端现在的那一份，在它上面改，再整份存回去', async () => {
    // 后端存着两个（有一个是别的标签页刚存的，页面手上没有）；存什么就回什么
    const other = { ...PLAN_WIRE, id: 'p-other', name: '别处刚存的' }
    let stored: unknown[] = [PLAN_WIRE, other]
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') stored = (JSON.parse(init.body as string) as { plans: unknown[] }).plans
      return new Response(JSON.stringify({ ok: true, plans: stored, examples: [] }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)
    const seen: string[][] = []
    const book = await changeReplayPlans(plans => {
      seen.push(plans.map(plan => plan.id))
      return [...plans, { ...PLAN, id: 'p-new' }]
    })
    expect(seen).toEqual([[PLAN.id, 'p-other']])
    expect(book.plans.map(plan => plan.id)).toEqual([PLAN.id, 'p-other', 'p-new'])
    expect(fetchMock.mock.calls.map(([url, init]) => [url, init?.method])).toEqual([
      [apiUrl('/api/whack/replay/plans'), 'GET'], [apiUrl('/api/whack/replay/plans'), 'PUT'],
    ])
  })

  it('改已保存的方案：读不出来就不存，报的是保存方案失败', async () => {
    const change = vi.fn((plans: readonly unknown[]) => [...plans, PLAN] as (typeof PLAN)[])
    for (const [body, status, message] of [
      [{ ok: false, error: 'STORAGE_ERROR', detail: '读写保存目录失败：Permission denied' }, 500, '保存方案失败：读写保存目录失败：Permission denied'],
      [{ ok: true }, 200, '保存方案失败：接口返回的数据不完整，请确认前后端是同一版本。'],
    ] as const) {
      const fetchMock = answer(body, status)
      expect(await thrown(changeReplayPlans(change))).toMatchObject({ message })
      expect(sent(fetchMock).method).toBe('GET')
    }
    expect(change).not.toHaveBeenCalled()
  })

  it('重放一场：POST run，带着哪一场和方案；不套规则时方案是 null', async () => {
    const withPlan = answer(RUN)
    const run = await runReplay(231, PLAN)
    expect(run.diff).toBe(83_489_600)
    const request = sent(withPlan)
    expect(request).toMatchObject({ url: apiUrl('/api/whack/replay/run'), method: 'POST' })
    expect(request.body).toStrictEqual({ session_id: 231, plan: PLAN_WIRE })

    const noPlan = answer(BARE_RUN)
    expect((await runReplay(231, null)).rule).toBeNull()
    expect(sent(noPlan).body).toStrictEqual({ session_id: 231, plan: null })
  })

  it('重放全部场次：POST run-all，只带方案', async () => {
    const fetchMock = answer(ALL)
    const all = await runReplayAll(PLAN)
    expect(all.total.sessions).toBe(138)
    const request = sent(fetchMock)
    expect(request).toMatchObject({ url: apiUrl('/api/whack/replay/run-all'), method: 'POST' })
    expect(request.body).toStrictEqual({ plan: PLAN_WIRE })
  })

  it('打乱对照：POST shuffle；不说打乱几次、用哪个种子时是 200 次、种子 1', async () => {
    const single = answer(SHUFFLE)
    const shuffle = await runReplayShuffle({ plan: PLAN, sessionId: 231 })
    expect(shuffle.rank).toBe(93)
    const request = sent(single)
    expect(request).toMatchObject({ url: apiUrl('/api/whack/replay/shuffle'), method: 'POST' })
    expect(request.body).toStrictEqual({ plan: PLAN_WIRE, session_id: 231, times: 200, seed: 1 })

    // 全部场次：session_id 是 null
    const every = answer({ ...SHUFFLE, session_id: null, times: 500, seed: 7 })
    expect((await runReplayShuffle({ plan: PLAN, sessionId: null, times: 500, seed: 7 })).sessionId).toBeNull()
    expect(sent(every).body).toStrictEqual({ plan: PLAN_WIRE, session_id: null, times: 500, seed: 7 })
    expect([SHUFFLE_TIMES, SHUFFLE_TIMES_MAX, SHUFFLE_SEED_MAX]).toEqual([200, 2000, 2_147_483_647])
  })

  it('停止的信号原样交给 fetch', async () => {
    const fetchMock = answer({ ok: true, running: null, sessions: [] })
    const controller = new AbortController()
    await getReplaySessions(controller.signal)
    expect(fetchMock.mock.calls[0][1]?.signal).toBe(controller.signal)
  })

  it('后端说不行：报的是「做什么失败：后端的那一句」，带着状态码和错误码', async () => {
    answer({ ok: false, error: 'NOT_FOUND', detail: '没有这一场的记录' }, 404)
    const missing = await thrown(runReplay(999, null))
    expect(missing).toBeInstanceOf(ApiError)
    expect(missing).toMatchObject({ message: '重放失败：没有这一场的记录', status: 404, code: 'NOT_FOUND' })

    answer({ ok: false, error: 'VALIDATION_ERROR', detail: '第 2 个方案：方案要有名字' }, 422)
    expect(await thrown(putReplayPlans([PLAN]))).toMatchObject({
      message: '保存方案失败：第 2 个方案：方案要有名字', status: 422, code: 'VALIDATION_ERROR',
    })

    answer({ ok: false, error: 'WHACK_REPLAY_FAILED', detail: '重放的进程没有算完' }, 500)
    expect(await thrown(runReplayAll(PLAN))).toMatchObject({
      message: '重放全部场次失败：重放的进程没有算完', status: 500, code: 'WHACK_REPLAY_FAILED',
    })
  })

  it('旧后端没有这些接口：抛出来的错误 status 是 404', async () => {
    answer({ detail: 'Not Found' }, 404)
    const error = await thrown(getReplaySessions())
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ message: '读取对局失败：Not Found', status: 404, code: null })
  })

  it('回来的不是说好的那种内容：每个接口都说数据不完整，各带各的名字', async () => {
    const calls: readonly (readonly [string, () => Promise<unknown>])[] = [
      ['读取对局', () => getReplaySessions()],
      ['读取方案', () => getReplayPlans()],
      ['保存方案', () => putReplayPlans([PLAN])],
      ['重放', () => runReplay(231, PLAN)],
      ['重放全部场次', () => runReplayAll(PLAN)],
      ['打乱对照', () => runReplayShuffle({ plan: PLAN, sessionId: 231 })],
    ]
    for (const [action, call] of calls) {
      answer({ ok: true })
      const error = await thrown(call())
      expect(error, action).toBeInstanceOf(ApiError)
      expect(error, action).toMatchObject({
        message: `${action}失败：接口返回的数据不完整，请确认前后端是同一版本。`, status: null, code: null,
      })
    }
  })
})
