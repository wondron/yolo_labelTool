import { describe, expect, it } from 'vitest'
import type { WhackClassStats, WhackForecast, WhackStats } from '../../entities/whack'
import { insightsOf } from './insights'

function forecast(over: Partial<WhackForecast> = {}): WhackForecast {
  return {
    expected: 4, low: 2, high: 6, p90: 8, recent: 30, recentMean: 4.2, before: 90, beforeMean: 4.1, trend: 'flat',
    pValue: 0.5, ...over,
  }
}

/** A type with `killed` knocked out by us, `stolen`, `escaped` and `uncertain` ones, and the taps on each. */
function classStats(
  className: string, counts: { killed?: number; stolen?: number; escaped?: number; uncertain?: number },
  over: Partial<WhackClassStats> = {},
): WhackClassStats {
  const killed = counts.killed ?? 0
  const stolen = counts.stolen ?? 0
  const escaped = counts.escaped ?? 0
  const uncertain = counts.uncertain ?? 0
  // Four taps on each knocked out, ten on each that timed out
  const tapSplit = { killed: killed * 4, stolen: stolen * 2, escaped: escaped * 10, uncertain: uncertain * 5 }
  return {
    className, kind: 'small', taps: tapSplit.killed + tapSplit.stolen + tapSplit.escaped + tapSplit.uncertain,
    tapSplit, forecast: null, killSeconds: null, samples: killed + stolen, mode: null, modeShare: null,
    shareOfSamples: null, mean: null, median: null, min: null, max: null, histogram: [], killed: killed + stolen,
    killSelf: killed, killOther: stolen, escaped, uncertain, payout: null, ...over,
  }
}

function stats(classes: WhackClassStats[], reasons: WhackStats['reasons'] = []): WhackStats {
  return {
    sessionId: null, effect: 'all', classes, reasons,
    totalSamples: classes.reduce((sum, entry) => sum + entry.samples, 0),
    totalMoles: classes.reduce((sum, entry) => sum + entry.killed + entry.escaped + entry.uncertain, 0),
    summary: { sessions: 1, seconds: 600, firstTapMs: 280 },
  }
}

describe('insights', () => {
  it('finds nothing in a range where all goes well', () => {
    expect(insightsOf(stats([classStats('老鼠', { killed: 95, stolen: 2, escaped: 3 })]))).toEqual([])
    expect(insightsOf(stats([]))).toEqual([])
  })

  it('says which type got harder to knock out, with the taps behind it', () => {
    const harder = forecast({ trend: 'up', recentMean: 16, beforeMean: 10.5, pValue: 0.002 })
    const [first] = insightsOf(stats([classStats('狼人', { killed: 120, escaped: 5 }, { forecast: harder })]))
    expect(first.kind).toBe('harder')
    expect(first.tone).toBe('bad')
    expect(first.title).toBe('狼人最近变难打了')
    expect(first.detail).toBe('最近 30 只平均 16 下，之前 90 只平均 10.5 下（+5.5）')
    expect(first.action).toEqual({ label: '看它的变化', tab: 'trend', className: '狼人', result: null })
  })

  it('says which type got easier', () => {
    const easier = forecast({ trend: 'down', recentMean: 2.43, beforeMean: 3.23, pValue: 0.0092 })
    const [first] = insightsOf(stats([classStats('老鼠', { killed: 120 }, { forecast: easier })]))
    expect(first.kind).toBe('easier')
    expect(first.tone).toBe('good')
    expect(first.title).toBe('老鼠最近变好打了')
    expect(first.detail).toBe('最近 30 只平均 2.4 下，之前 90 只平均 3.2 下（−0.8）')
  })

  it('keeps averages that point the other way out of the sentence', () => {
    const odd = forecast({ trend: 'up', recentMean: 10, beforeMean: 12, pValue: 0.004 })
    const [first] = insightsOf(stats([classStats('狼人', { killed: 120 }, { forecast: odd })]))
    expect(first.detail).toBe('最近 30 只普遍比之前 90 只要多点几下')
  })

  it('puts the bigger change first', () => {
    const found = insightsOf(stats([
      classStats('老鼠', { killed: 120 }, { forecast: forecast({ trend: 'up', recentMean: 3.3, beforeMean: 3 }) }),
      classStats('狼人', { killed: 120 }, { forecast: forecast({ trend: 'down', recentMean: 8, beforeMean: 16 }) }),
    ]))
    expect(found.map(insight => insight.title)).toEqual(['狼人最近变好打了', '老鼠最近变难打了'])
  })

  it('says so when no type changed, and how many could not be compared', () => {
    const found = insightsOf(stats([
      classStats('老鼠', { killed: 120 }, { forecast: forecast() }),
      classStats('鼹鼠', { killed: 120 }, { forecast: forecast() }),
      classStats('狮子', { killed: 8 }, { forecast: forecast({ recent: 8, before: 0, beforeMean: null, trend: null }) }),
    ]))
    expect(found).toHaveLength(1)
    expect(found[0].kind).toBe('steady')
    expect(found[0].title).toBe('2 类要打的下数都平稳')
    expect(found[0].detail).toBe('各自最近 30 只和之前的相比，差别都在正常波动之内；另有 1 类样本还不够比较')
    expect(found[0].action.tab).toBe('trend')
  })

  it('does not call it steady while one type changed', () => {
    const found = insightsOf(stats([
      classStats('老鼠', { killed: 120 }, { forecast: forecast() }),
      classStats('狼人', { killed: 120 }, { forecast: forecast({ trend: 'up', recentMean: 16, beforeMean: 10 }) }),
    ]))
    expect(found.map(insight => insight.kind)).toEqual(['harder'])
  })

  it('says where the taps that knocked nothing out went', () => {
    // 100 × 4 + 30 × 10 taps on 狼人, 300 of them on the ones that timed out; 200 × 4 + 4 × 10 on 老鼠
    const found = insightsOf(stats([
      classStats('老鼠', { killed: 200, escaped: 4 }), classStats('狼人', { killed: 100, escaped: 30 }),
    ]))
    expect(found.map(insight => insight.kind)).toEqual(['wasted'])
    expect(found[0].title).toBe('22% 的点击落在最后超时的动物上')
    expect(found[0].detail).toBe('共 340 下没换来打掉，最多的是狼人 300 下、老鼠 40 下')
    expect(found[0].action).toEqual({ label: '看超时的那些', tab: 'events', className: null, result: 'escaped' })
  })

  it('names the types rarely knocked out, the least first, with what became of the rest', () => {
    const found = insightsOf(stats([
      classStats('老鼠', { killed: 300 }),
      classStats('狮子', { killed: 8, stolen: 10, escaped: 6 }),
      classStats('火焰鸟', { killed: 5, stolen: 2, escaped: 18 }),
      classStats('白熊', { killed: 3, escaped: 2 }), // too few to rate
    ]))
    const insight = found.find(entry => entry.kind === 'rarely')
    expect(insight?.title).toBe('火焰鸟、狮子不到一半被打掉')
    expect(insight?.detail).toBe('火焰鸟打掉 20%（超时 72%）、狮子打掉 33%（被抢 42%）')
    expect(insight?.action).toEqual({ label: '看火焰鸟', tab: 'classes', className: '火焰鸟', result: null })
  })

  it('counts the types beyond the three it names', () => {
    const boss = (name: string, killed: number) => classStats(name, { killed, escaped: 30 - killed })
    const found = insightsOf(stats([boss('甲', 3), boss('乙', 6), boss('丙', 9), boss('丁', 12)]))
    expect(found.find(entry => entry.kind === 'rarely')?.title).toBe('甲、乙、丙 等 4 类不到一半被打掉')
  })

  it('says how much was stolen and from which types', () => {
    const found = insightsOf(stats([
      classStats('老鼠', { killed: 80, stolen: 12 }), classStats('鼹鼠', { killed: 90, stolen: 3 }),
    ]))
    expect(found.map(insight => insight.kind)).toEqual(['stolen'])
    expect(found[0].title).toBe('8% 被别人抢了')
    expect(found[0].detail).toBe('共 15 只，最多的是老鼠 12 只、鼹鼠 3 只')
    expect(found[0].action.result).toBe('stolen')
  })

  it('says how many are uncertain and mostly why', () => {
    const found = insightsOf(stats(
      [classStats('老鼠', { killed: 80, uncertain: 20 })],
      [{ reason: 'started_midway', count: 6 }, { reason: 'scene_change', count: 14 }],
    ))
    expect(found.map(insight => insight.kind)).toEqual(['uncertain'])
    expect(found[0].title).toBe('20% 判断不了，没计入统计')
    expect(found[0].detail).toBe('共 20 只，最多的原因：多个洞同时清空（换场景），没再回来（14 只）')
    expect(found[0].action.result).toBe('uncertain')
  })

  it('says nothing of rates with too few animals behind them', () => {
    expect(insightsOf(stats([classStats('老鼠', { killed: 4, stolen: 5, escaped: 6, uncertain: 4 })]))).toEqual([])
  })

  it('puts a change before what is merely worth a look', () => {
    const found = insightsOf(stats([
      classStats('狼人', { killed: 100, escaped: 60, uncertain: 30 }, {
        forecast: forecast({ trend: 'up', recentMean: 16, beforeMean: 10 }),
      }),
    ]))
    expect(found.map(insight => insight.kind)).toEqual(['harder', 'wasted', 'uncertain'])
  })
})
