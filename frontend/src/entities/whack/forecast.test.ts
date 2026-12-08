import { describe, expect, it } from 'vitest'
import {
  forecastComparison, forecastSpread, forecastText, forecastTitle, signed, tapsRange, tapsText, trendChange,
} from './forecast'
import type { WhackForecast } from './model'

function forecast(over: Partial<WhackForecast> = {}): WhackForecast {
  return {
    expected: 12, low: 4.5, high: 17.5, p90: 24.7, recent: 30, recentMean: 12.73, before: 90, beforeMean: 11.41,
    trend: 'flat', pValue: 0.562, ...over,
  }
}

describe('taps in words', () => {
  it('never says a part of a tap', () => {
    expect(tapsText(12)).toBe('12')
    expect(tapsText(4.5)).toBe('4–5') // a median halfway between two
    expect(tapsRange(2.25, 7.75)).toBe('2–8')
    expect(tapsRange(2, 4)).toBe('2–4')
    expect(tapsRange(3, 3)).toBe('3')
  })

  it('writes a change with its sign', () => {
    expect(signed(5.48)).toBe('+5.5')
    expect(signed(-0.84)).toBe('−0.8')
    expect(signed(3)).toBe('+3')
  })
})

describe('a forecast in words', () => {
  it('says what the next one takes and where the latest ones fell', () => {
    expect(forecastText(forecast())).toBe('约 12 下')
    expect(forecastText(forecast({ expected: 3.5 }))).toBe('约 3–4 下')
    expect(forecastSpread(forecast())).toBe('一半左右在 4–18 下之间，九成不超过 24 下')
    expect(forecastTitle('猫头鹰', forecast()))
      .toBe('猫头鹰：照最近被打掉的 30 只，下一只约 12 下（一半左右在 4–18 下之间，九成不超过 24 下）')
  })

  it('never puts nine in ten under the middle half', () => {
    expect(forecastSpread(forecast({ low: 2, high: 7.75, p90: 7.9 }))).toBe('一半左右在 2–8 下之间，九成不超过 8 下')
  })

  it('compares the latest ones with those before them', () => {
    expect(forecastComparison(forecast())).toBe('和之前 90 只相比，差别在正常波动之内（平均 11.4 → 12.7 下）')
    expect(forecastComparison(forecast({ trend: 'up', recentMean: 16, beforeMean: 10.5 })))
      .toBe('比之前 90 只明显多（平均 10.5 → 16 下）')
    expect(forecastComparison(forecast({ trend: 'down', recentMean: 2.43, beforeMean: 3.23 })))
      .toBe('比之前 90 只明显少（平均 3.2 → 2.4 下）')
    expect(forecastComparison(forecast({ before: 4, beforeMean: null, trend: null, pValue: null })))
      .toBe('之前的样本还不够，暂时看不出有没有变化')
  })

  it('gives the change in taps only when the averages agree with the ranks', () => {
    expect(trendChange(forecast({ trend: 'up', recentMean: 16, beforeMean: 10.5 }))).toBe(5.5)
    expect(trendChange(forecast({ trend: 'down', recentMean: 2.5, beforeMean: 3.25 }))).toBe(-0.75)
    expect(trendChange(forecast())).toBeNull() // flat
    expect(trendChange(forecast({ trend: null, beforeMean: null }))).toBeNull()
    // By ranks they took more, though one long fight before them pulls the average the other way
    const odd = forecast({ trend: 'up', recentMean: 10, beforeMean: 12 })
    expect(trendChange(odd)).toBeNull()
    expect(forecastComparison(odd)).toBe('比之前 90 只普遍要多点几下')
  })
})
