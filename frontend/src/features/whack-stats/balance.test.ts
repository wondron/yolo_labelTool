import { describe, expect, it } from 'vitest'
import type { WhackBalanceCurve, WhackBalancePoint, WhackStakeRun } from '../../entities/whack'
import {
  axisMoney, curveLength, extremeIndex, gainPercent, moneyUnit, nearestReading, rangeScale, readingClock, stakeAt,
  stakeLanes, stepPath, timeAxis, timeTick,
} from './balance'

const POINTS: readonly WhackBalancePoint[] = [
  { t: 2, balance: 1000 }, { t: 10, balance: 1500 }, { t: 11, balance: 900 }, { t: 60, balance: 1200 },
]

/** 先 1000，20 秒起 50000，中间有一段没读到，70 秒回到 1000。 */
const RUNS: readonly WhackStakeRun[] = [
  { t: 1, stake: 1000, taps: 30 }, { t: 20, stake: 50_000, taps: 90 }, { t: 55, stake: null, taps: 4 },
  { t: 58, stake: 50_000, taps: 10 }, { t: 70, stake: 1000, taps: 20 },
]

function curve(patch: Partial<WhackBalanceCurve> = {}): WhackBalanceCurve {
  return {
    sessionId: 7, startedAt: '2026-12-11T20:15:02+08:00', endedAt: null, durationS: 90, source: 'samples', samples: 4,
    start: 1000, end: 1200, low: 900, high: 1500, points: POINTS, stakes: [], stakeRuns: 0, stakeLevels: [], ...patch,
  }
}

describe('纵轴', () => {
  it('贴着余额的范围取整，不从 0 起', () => {
    expect(rangeScale(7_677_600, 7_700_000)).toEqual({
      bottom: 7_670_000, top: 7_700_000, step: 10_000, ticks: [7_670_000, 7_680_000, 7_690_000, 7_700_000],
    })
  })

  it('余额跌到接近 0 的范围自然从 0 起', () => {
    expect(rangeScale(17_163_400, 141_000_000)).toEqual({
      bottom: 0, top: 150_000_000, step: 50_000_000, ticks: [0, 50_000_000, 100_000_000, 150_000_000],
    })
    expect(rangeScale(1000, 7_677_600).bottom).toBe(0)
  })

  it('余额没动过时上下各留一段', () => {
    const flat = rangeScale(5_000_000, 5_000_000)
    expect(flat.bottom).toBeLessThan(5_000_000)
    expect(flat.top).toBeGreaterThan(5_000_000)
    expect(flat.ticks).toContain(5_000_000)
    // 余额是 0 的也画得出来，下端不会是负的
    expect(rangeScale(0, 0)).toEqual({ bottom: 0, top: 1, step: 1, ticks: [0, 1] })
  })

  it('每段不小于 1 个金币', () => {
    expect(rangeScale(100, 102)).toEqual({ bottom: 100, top: 102, step: 1, ticks: [100, 101, 102] })
  })

  it('最低和最高都在范围里，刻度不多不少', () => {
    for (const [low, high] of [[0, 9], [123, 987_654], [99_999_999, 100_000_001], [1, 2_000_000_000]]) {
      const scale = rangeScale(low, high)
      expect(scale.bottom).toBeLessThanOrEqual(low)
      expect(scale.top).toBeGreaterThanOrEqual(high)
      expect(scale.bottom).toBeGreaterThanOrEqual(0)
      expect(scale.ticks.length).toBeGreaterThanOrEqual(2)
      expect(scale.ticks.length).toBeLessThanOrEqual(8)
      expect(scale.ticks[0]).toBe(scale.bottom)
      expect(scale.ticks.at(-1)).toBe(scale.top)
    }
  })

  it('一根轴上只用一种写法，小数够把相邻的刻度分开', () => {
    const yi = moneyUnit(150_000_000, 50_000_000)
    expect([0, 50_000_000, 100_000_000, 150_000_000].map(value => axisMoney(value, yi)))
      .toEqual(['0', '0.5亿', '1.0亿', '1.5亿'])
    const wan = moneyUnit(7_700_000, 10_000)
    expect([7_670_000, 7_680_000].map(value => axisMoney(value, wan))).toEqual(['767万', '768万'])
    const fine = moneyUnit(7_700_000, 5_000)
    expect([7_670_000, 7_675_000].map(value => axisMoney(value, fine))).toEqual(['767.0万', '767.5万'])
    const plain = moneyUnit(8_000, 2_000)
    expect([2_000, 8_000].map(value => axisMoney(value, plain))).toEqual(['2,000', '8,000'])
    // 再细也不超过四位小数（一个金币是万分之一万）
    expect(moneyUnit(20_000, 1).digits).toBe(4)
  })
})

describe('横轴', () => {
  it('不到两分钟的按秒，其余按分钟', () => {
    const short = timeAxis(90, 10)
    expect(short.unit).toBe('seconds')
    expect(short.caption).toBe('开始后（秒）')
    expect(short.ticks).toEqual([0, 10, 20, 30, 40, 50, 60, 70, 80, 90])
    expect(short.ticks.map(t => timeTick(t, short))).toEqual(['0', '10', '20', '30', '40', '50', '60', '70', '80', '90'])
    const long = timeAxis(5108, 10)
    expect(long.unit).toBe('minutes')
    expect(long.caption).toBe('开始后（分钟）')
    expect(long.ticks.map(t => timeTick(t, long))).toEqual(['0', '10', '20', '30', '40', '50', '60', '70', '80'])
  })

  it('地方窄就少几个刻度', () => {
    expect(timeAxis(5108, 5).ticks.map(t => t / 60)).toEqual([0, 30, 60])
    expect(timeAxis(90, 4).ticks).toEqual([0, 30, 60, 90])
    // 再窄也至少按能放下两个来挑
    expect(timeAxis(5108, 0).ticks.map(t => t / 60)).toEqual([0, 60])
  })

  it('很长的场次用最大的间隔', () => {
    expect(timeAxis(40 * 3600, 3).ticks.map(t => t / 3600)).toEqual([0, 12, 24, 36])
  })

  it('刚开始的场次只有一个刻度', () => {
    expect(timeAxis(0, 10).ticks).toEqual([0])
    expect(timeAxis(-5, 10).ticks).toEqual([0])
  })
})

describe('线和读数', () => {
  it('横轴画到场次结束，至少到最后一笔', () => {
    expect(curveLength(curve())).toBe(90)
    expect(curveLength(curve({ durationS: 30 }))).toBe(60)
    expect(curveLength(curve({ durationS: 0, points: [] }))).toBe(1)
  })

  it('每一笔保持到下一笔，最后一笔保持到结束', () => {
    const x = (t: number) => t * 2
    const y = (balance: number) => 2000 - balance
    expect(stepPath(POINTS, x, y, 90)).toBe('M4.0,1000.0H20.0V500.0H22.0V1100.0H120.0V800.0H180.0')
    // 最后一笔就在结束的时候：不再往后画
    expect(stepPath(POINTS, x, y, 60)).toBe('M4.0,1000.0H20.0V500.0H22.0V1100.0H120.0V800.0')
    expect(stepPath([POINTS[0]], x, y, 90)).toBe('M4.0,1000.0H180.0')
    expect(stepPath([], x, y, 90)).toBe('')
  })

  it('指针指着的时刻读离它最近的那一笔', () => {
    expect(nearestReading(POINTS, 0)).toBe(0)
    expect(nearestReading(POINTS, 2)).toBe(0)
    expect(nearestReading(POINTS, 5.9)).toBe(0)
    expect(nearestReading(POINTS, 6)).toBe(0)  // 一样近：取前面那笔
    expect(nearestReading(POINTS, 6.1)).toBe(1)
    expect(nearestReading(POINTS, 10.4)).toBe(1)
    expect(nearestReading(POINTS, 10.6)).toBe(2)
    expect(nearestReading(POINTS, 35)).toBe(2)
    expect(nearestReading(POINTS, 36)).toBe(3)
    expect(nearestReading(POINTS, 500)).toBe(3)
    expect(nearestReading([POINTS[0]], 500)).toBe(0)
    expect(nearestReading([], 5)).toBeNull()
  })

  it('最低和最高是第一次到那个数的时候', () => {
    expect(extremeIndex(POINTS, 900)).toBe(2)
    expect(extremeIndex(POINTS, 1500)).toBe(1)
    expect(extremeIndex([...POINTS, { t: 70, balance: 900 }], 900)).toBe(2)
    expect(extremeIndex(POINTS, 12345)).toBeNull()
    expect(extremeIndex(POINTS, null)).toBeNull()
  })
})

describe('点击时的倍率', () => {
  const staked = curve({
    stakes: RUNS, stakeRuns: 5, stakeLevels: [{ stake: 1000, taps: 50 }, { stake: 50_000, taps: 100 }],
  })

  it('一档一行，从低到高，带着一共点了几下、占多少', () => {
    const lanes = stakeLanes(staked, 90)!
    expect(lanes.levels).toEqual([
      { stake: 1000, taps: 50, share: 50 / 150 }, { stake: 50_000, taps: 100, share: 100 / 150 },
    ])
  })

  it('每一段画到下一段开始，最后一段画到结束；没读到倍率的那一段空着', () => {
    const lanes = stakeLanes(staked, 90)!
    expect(lanes.segments).toEqual([
      { from: 1, to: 20, row: 0, stake: 1000, taps: 30 },
      { from: 20, to: 55, row: 1, stake: 50_000, taps: 90 },
      { from: 58, to: 70, row: 1, stake: 50_000, taps: 10 },
      { from: 70, to: 90, row: 0, stake: 1000, taps: 20 },
    ])
  })

  it('不画到结束以后', () => {
    const lanes = stakeLanes(staked, 60)!
    expect(lanes.segments.map(segment => [segment.from, segment.to])).toEqual([[1, 20], [20, 55], [58, 60], [60, 60]])
  })

  it('每一档点了几下用后端数好的：段被并过时也是准的', () => {
    // 并过以后图上只剩 50000 的一段，1000 的那些下还是数在它自己那一档
    const merged = curve({
      stakes: [{ t: 1, stake: 50_000, taps: 150 }], stakeRuns: 5,
      stakeLevels: [{ stake: 1000, taps: 50 }, { stake: 50_000, taps: 100 }],
    })
    const lanes = stakeLanes(merged, 90)!
    expect(lanes.levels.map(level => [level.stake, level.taps])).toEqual([[1000, 50], [50_000, 100]])
    expect(lanes.segments).toEqual([{ from: 1, to: 90, row: 1, stake: 50_000, taps: 150 }])
  })

  it('后端没数的那一档按段加', () => {
    const lanes = stakeLanes(curve({ stakes: RUNS, stakeRuns: 5 }), 90)!
    expect(lanes.levels.map(level => [level.stake, level.taps])).toEqual([[1000, 50], [50_000, 100]])
  })

  it('一段倍率都没读到就不画', () => {
    expect(stakeLanes(curve(), 90)).toBeNull()
    expect(stakeLanes(curve({ stakes: [{ t: 1, stake: null, taps: 38 }], stakeRuns: 1 }), 90)).toBeNull()
  })

  it('某一刻用的是最后一段不晚于它开始的', () => {
    expect(stakeAt(RUNS, 0.5)).toBeNull()  // 第一下点击之前
    expect(stakeAt(RUNS, 1)?.stake).toBe(1000)
    expect(stakeAt(RUNS, 19.9)?.stake).toBe(1000)
    expect(stakeAt(RUNS, 20)?.stake).toBe(50_000)
    expect(stakeAt(RUNS, 56)?.stake).toBeNull()  // 那一段没读到
    expect(stakeAt(RUNS, 56)?.taps).toBe(4)
    expect(stakeAt(RUNS, 500)?.stake).toBe(1000)
    expect(stakeAt([], 5)).toBeNull()
  })
})

describe('写法', () => {
  it('比本金多了少了百分之几，带正负号', () => {
    expect(gainPercent(1123, 1000)).toBe('+12.3%')
    expect(gainPercent(17_163_400, 140_590_000)).toBe('−87.8%')
    expect(gainPercent(1000, 1000)).toBe('0%')
    expect(gainPercent(2000, 1000)).toBe('+100.0%')
    expect(gainPercent(0, 1000)).toBe('−100.0%')
  })

  it('很小的变化不写成 0', () => {
    expect(gainPercent(1_000_400, 1_000_000)).toBe('+0.04%')
    expect(gainPercent(999_000, 1_000_000)).toBe('−0.1%')
    expect(gainPercent(100_000_001, 100_000_000)).toBe('+<0.01%')
    expect(gainPercent(99_999_999, 100_000_000)).toBe('−<0.01%')
  })

  it('没有本金就不写', () => {
    expect(gainPercent(1000, null)).toBe('')
    expect(gainPercent(1000, 0)).toBe('')
  })

  it('一笔是几点读到的', () => {
    const started = new Date(2026, 11, 11, 20, 15, 2).toISOString()
    expect(readingClock(started, 0)).toBe('20:15:02')
    expect(readingClock(started, 40.9)).toBe('20:15:42')
    expect(readingClock(started, 3600 + 59)).toBe('21:16:01')
    expect(readingClock('不是时间', 5)).toBe('')
  })
})
