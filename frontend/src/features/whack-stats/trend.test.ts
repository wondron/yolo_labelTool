import { describe, expect, it } from 'vitest'
import type { WhackTrend, WhackTrendBucket, WhackTrendCell, WhackTrendSeries } from '../../entities/whack'
import {
  DEFAULT_TREND_VIEW, bucketLabel, cellDetail, columnsOf, formatValue, metricBand, metricValue, minutesText,
  niceScale, runsOf, seriesSummary, shareScale, spansOf, textWidth, tickIndices, toTrendView, withUnit,
  type TrendColumn,
} from './trend'

function cell(over: Partial<WhackTrendCell> = {}): WhackTrendCell {
  return {
    moles: 0, killed: 0, stolen: 0, escaped: 0, uncertain: 0, taps: 0, samples: 0, median: null, p25: null,
    p75: null, mean: null, ...over,
  }
}

function piece(seconds: number, over: Partial<WhackTrendBucket> = {}): WhackTrendBucket {
  return { sessionId: 1, start: null, offsetS: 0, hour: null, spanS: null, seconds, ...over }
}

/** Built from local time, so the ticks read the same in every time zone. */
function at(day: number, hours: number, minutes: number, seconds = 0): string {
  return new Date(2026, 11, day, hours, minutes, seconds).toISOString()
}

function trendOf(over: Partial<WhackTrend>): WhackTrend {
  return { sessionId: null, effect: 'all', axis: 'timeline', bucketS: 60, buckets: [], kinds: [], classes: [], ...over }
}

function column(group: number, joinsPrevious: boolean, tick = '00:00'): TrendColumn {
  return { tick, title: tick, group, joinsPrevious, window: null }
}

describe('trend values', () => {
  it('reads each metric off a cell, and nothing where it would be noise', () => {
    const minute = piece(60)
    expect(metricValue('taps_per_min', cell({ taps: 30 }), piece(120))).toBe(15)
    expect(metricValue('taps_per_min', cell({ taps: 30 }), piece(59))).toBeNull() // a few seconds: no rate
    expect(metricValue('moles_per_min', cell({ moles: 6 }), piece(90))).toBe(4)
    expect(metricValue('taps_per_mole', cell({ taps: 14, moles: 4 }), minute)).toBe(3.5)
    expect(metricValue('taps_per_mole', cell(), minute)).toBeNull()
    expect(metricValue('kill_taps', cell({ samples: 3, median: 4 }), minute)).toBe(4)
    expect(metricValue('kill_taps', cell({ samples: 2, median: 4 }), minute)).toBeNull()
    // Uncertain ones are not judged
    expect(metricValue('kill_rate', cell({ killed: 2, stolen: 1, uncertain: 5 }), minute)).toBeCloseTo(2 / 3)
    expect(metricValue('kill_rate', cell({ killed: 1, escaped: 1, uncertain: 5 }), minute)).toBeNull()
  })

  it('bands only 打掉要几下, from three samples', () => {
    const many = cell({ samples: 3, median: 3, p25: 2.5, p75: 4 })
    expect(metricBand('kill_taps', many)).toEqual({ low: 2.5, high: 4 })
    expect(metricBand('taps_per_mole', many)).toBeNull()
    expect(metricBand('kill_taps', { ...many, samples: 2 })).toBeNull()
  })

  it('writes values and units', () => {
    expect(formatValue('kill_rate', 2 / 3)).toBe('67%')
    expect(formatValue('kill_taps', 3)).toBe('3')
    expect(formatValue('taps_per_min', 123.4)).toBe('123')
    expect(formatValue('taps_per_mole', 3.456)).toBe('3.5')
    expect(withUnit('taps_per_min', 15)).toBe('15 下/分')
    expect(withUnit('kill_rate', 0.5)).toBe('50%')
    expect([minutesText(45), minutesText(300), minutesText(330)]).toEqual(['45 秒', '5 分钟', '5.5 分钟'])
    expect(BUCKETS.map(bucketLabel)).toEqual(['自动', '每次一段', '1 分钟', '5 分钟', '1 小时', '2 小时'])
  })

  it('says what a value is made of', () => {
    expect(cellDetail('kill_taps', cell(), piece(60))).toBe('没有被打掉的')
    expect(cellDetail('kill_taps', cell({ samples: 2, median: 3 }), piece(60))).toBe('2 个样本，太少不画')
    expect(cellDetail('kill_taps', cell({ samples: 5, median: 3, p25: 2, p75: 4 }), piece(60)))
      .toBe('5 个样本 · 中间一半 2–4 下')
    expect(cellDetail('taps_per_min', cell({ taps: 9 }), piece(30))).toBe('只点了 30 秒，不算每分钟')
    expect(cellDetail('taps_per_min', cell({ taps: 9 }), piece(90))).toBe('共 9 下 · 1.5 分钟')
    expect(cellDetail('kill_rate', cell({ killed: 2, stolen: 1, escaped: 3 }), piece(60))).toBe('打掉 2 · 被抢 1 · 超时 3')
  })

  it('sums a series over the whole range', () => {
    const series: WhackTrendSeries = {
      key: 'small', kind: 'small', className: null,
      cells: [cell({ moles: 4, taps: 10, killed: 1, samples: 1 }), cell({ moles: 1, taps: 20, escaped: 1 })],
    }
    const buckets = [piece(60), piece(60, { offsetS: 60 })]
    expect(seriesSummary('taps_per_min', series, buckets)).toBe('平均 15 下/分')
    expect(seriesSummary('taps_per_mole', series, buckets)).toBe('平均 6 下')
    expect(seriesSummary('kill_taps', series, buckets)).toBe('共 1 个样本')
    expect(seriesSummary('kill_rate', series, buckets)).toBe('合计 50%')
    expect(seriesSummary('taps_per_min', series, [piece(20), piece(20)])).toBe('—')
  })
})

const BUCKETS = [null, 0, 60, 300, 3600, 7200]

describe('trend x axis', () => {
  const sessions = [
    piece(60, { sessionId: 1, start: at(7, 6, 27, 45), offsetS: 0 }),
    piece(70, { sessionId: 1, start: at(7, 6, 28, 45), offsetS: 60 }),
    piece(60, { sessionId: 2, start: at(7, 7, 0), offsetS: 0 }),
  ]

  it('cuts sessions into pieces, each with the moles it holds', () => {
    const columns = columnsOf(trendOf({ buckets: sessions }))
    expect(columns.map(one => one.tick)).toEqual(['06:27', '06:28', '07:00'])
    expect(columns[1].title).toBe('第 1 次 · 06:28–06:29 · 第 1–2.2 分钟')
    expect(columns.map(one => [one.group, one.joinsPrevious])).toEqual([[1, false], [1, true], [2, false]])
    // A session's first piece also holds the ones seen before it, its last one the tail
    expect(columns.map(one => one.window && [one.window.sessionId, one.window.fromS, one.window.toS])).toEqual([
      [1, null, 60], [1, 60, null], [2, null, null],
    ])
    expect(columns[0].window?.label).toBe(columns[0].title)
    expect(spansOf(trendOf({ buckets: sessions }), columns)).toEqual([
      { from: 0, to: 1, label: '第 1 次' }, { from: 2, to: 2, label: '第 2 次' },
    ])
    // One session needs no names under the ticks
    const one = trendOf({ buckets: sessions.slice(0, 2) })
    expect(spansOf(one, columnsOf(one))).toEqual([])
  })

  it('keeps a piece as long as it is when records were taken out of it', () => {
    // Four minutes of the session's first five were cleaned away: tapping counts for one
    const cleaned = [
      piece(60, { sessionId: 1, start: at(7, 6, 0), offsetS: 0, spanS: 300 }),
      piece(300, { sessionId: 1, start: at(7, 6, 5), offsetS: 300, spanS: 300 }),
      piece(290, { sessionId: 1, start: at(7, 6, 10), offsetS: 600, spanS: 320 }),
    ]
    const columns = columnsOf(trendOf({ bucketS: 300, buckets: cleaned }))
    expect(columns.map(one => one.title)).toEqual([
      '第 1 次 · 06:00–06:05 · 第 0–5 分钟 · 已清理 4 分钟',
      '第 1 次 · 06:05–06:10 · 第 5–10 分钟',
      '第 1 次 · 06:10–06:15 · 第 10–15.3 分钟 · 已清理 30 秒',
    ])
    // The list under the chart asks for the whole piece, not only the part that still counts
    expect(columns.map(one => one.window && [one.window.fromS, one.window.toS])).toEqual([
      [null, 300], [300, 600], [600, null],
    ])
    // The rate is over the time that counts
    expect(metricValue('moles_per_min', cell({ moles: 10 }), cleaned[0])).toBe(10)
    const whole = columnsOf(trendOf({ bucketS: 0, buckets: [piece(650, { start: at(7, 6, 0), spanS: 920 })] }))
    expect(whole[0].title).toBe('第 1 次 · 12/7 06:00–06:15 · 共 10.8 分钟 · 已清理 4.5 分钟')
  })

  it('names the day at each session start when the sessions span days', () => {
    const days = [sessions[0], sessions[1], { ...sessions[2], start: at(8, 7, 0) }]
    expect(columnsOf(trendOf({ buckets: days })).map(one => one.tick)).toEqual(['12/7 06:27', '06:28', '12/8 07:00'])
  })

  it('joins whole sessions into one line', () => {
    const trend = trendOf({
      bucketS: 0,
      buckets: [piece(130, { sessionId: 1, start: at(7, 6, 27, 45) }), piece(60, { sessionId: 2, start: at(7, 7, 0) })],
    })
    const columns = columnsOf(trend)
    expect(columns.map(one => one.tick)).toEqual(['第 1 次', '第 2 次'])
    expect(columns[0].title).toBe('第 1 次 · 12/7 06:27–06:29 · 共 2.2 分钟')
    expect(columns.map(one => [one.group, one.joinsPrevious])).toEqual([[0, false], [0, true]])
    expect(columns[1].window).toMatchObject({ sessionId: 2, fromS: null, toS: null })
    expect(spansOf(trend, columns)).toEqual([])
  })

  it('joins hours of the day only when they follow each other', () => {
    const trend = trendOf({
      axis: 'hour', bucketS: null,
      buckets: [6, 7, 9].map(hour => piece(600, { sessionId: null, offsetS: null, hour })),
    })
    const columns = columnsOf(trend)
    expect(columns.map(one => one.tick)).toEqual(['6 时', '7 时', '9 时'])
    expect(columns[0].title).toBe('6:00–7:00 · 共点了 10 分钟')
    expect(columns.map(one => [one.group, one.joinsPrevious, one.window])).toEqual([[0, false, null], [0, true, null], [1, false, null]])
    expect(spansOf(trend, columns)).toEqual([])
  })

  it('labels ticks evenly, without crowding, and every session start', () => {
    expect(textWidth('06:27')).toBeCloseTo(33)
    expect(textWidth('第 1 次')).toBeCloseTo(41.8)
    const one = Array.from({ length: 10 }, (_, index) => column(1, index > 0))
    expect(tickIndices(one, 200)).toEqual([0, 3, 6, 9])
    // The second session starts at 5: its label wins over the one at 3 that would crowd it
    const two = Array.from({ length: 10 }, (_, index) => column(index < 5 ? 1 : 2, index !== 0 && index !== 5))
    expect(tickIndices(two, 200)).toEqual([0, 5, 8])
    expect(tickIndices([], 200)).toEqual([])
  })

  it('runs a line through joined columns that have a value', () => {
    const columns = [column(1, false), column(1, true), column(1, true), column(1, true), column(2, false)]
    expect(runsOf([true, true, false, true, true], columns)).toEqual([[0, 1], [3], [4]])
  })
})

describe('trend y axis', () => {
  it('rounds the top up in steps of 1, 2 or 5', () => {
    expect(niceScale(7, 4)).toEqual({ top: 8, ticks: [0, 2, 4, 6, 8] })
    expect(niceScale(0.37, 4)).toEqual({ top: 0.4, ticks: [0, 0.1, 0.2, 0.3, 0.4] })
    expect(niceScale(100, 4)).toEqual({ top: 100, ticks: [0, 50, 100] })
    expect(niceScale(1.2, 4, true)).toEqual({ top: 2, ticks: [0, 1, 2] })
    expect(niceScale(0, 4)).toEqual({ top: 1, ticks: [0, 1] })
    expect(shareScale(true)).toEqual({ top: 1, ticks: [0, 0.5, 1] })
  })
})

describe('trend view', () => {
  it('keeps what it knows and falls back on the rest', () => {
    const view = { metric: 'kill_rate', group: 'class', axis: 'hour', bucket: 300 }
    expect(toTrendView(view)).toEqual(view)
    expect(toTrendView({ ...view, bucket: 0 }).bucket).toBe(0)
    expect(toTrendView({ metric: 'speed', group: 'class', bucket: 45 })).toEqual({ ...DEFAULT_TREND_VIEW, group: 'class' })
    expect(toTrendView(null)).toEqual(DEFAULT_TREND_VIEW)
    expect(toTrendView(['kill_rate'])).toEqual(DEFAULT_TREND_VIEW)
  })
})
