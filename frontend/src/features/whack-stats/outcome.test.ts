import { describe, expect, it } from 'vitest'
import type { WhackClassStats, WhackSessionRow, WhackStats } from '../../entities/whack'
import {
  count, countedSeconds, decimal, delayParts, delayText, durationText, sessionLabel, sessionNote, sharePercent,
} from './format'
import {
  addOutcomes, decidedOf, groupsOf, killRateOf, molesOf, outcomeSummary, outcomesOf, overviewOf, segmentsOf,
} from './outcome'

function classStats(over: Partial<WhackClassStats> = {}): WhackClassStats {
  return {
    className: '老鼠', kind: 'small', taps: 0, tapSplit: null, forecast: null, killSeconds: null, samples: 0,
    mode: null, modeShare: null, shareOfSamples: null, mean: null, median: null, min: null, max: null, histogram: [],
    killed: 0, killSelf: 0, killOther: 0, escaped: 0, uncertain: 0, payout: null, ...over,
  }
}

function session(over: Partial<WhackSessionRow> = {}): WhackSessionRow {
  return {
    // Local time, so the text reads the same in every time zone
    id: 3, startedAt: new Date(2026, 11, 7, 6, 27).toISOString(), endedAt: null, durationS: null, lastedS: 0,
    purgedS: 0, device: null,
    model: null, frameWidth: null, frameHeight: null, moles: 2112, killed: 0, stolen: 0, escaped: 0, uncertain: 0,
    clicks: 0, ...over,
  }
}

describe('outcomes', () => {
  it('splits a type into 打掉, 被抢, 超时 and 不确定', () => {
    const counts = outcomesOf(classStats({ killed: 888, killSelf: 857, killOther: 31, escaped: 126, uncertain: 52 }))
    expect(counts).toEqual({ killed: 857, stolen: 31, escaped: 126, uncertain: 52 })
    expect(molesOf(counts)).toBe(1066)
  })

  it('counts a kill without an effect role (old records) as 打掉', () => {
    // 5 killed: 3 by us, 1 stolen, 1 from before 被抢 was told apart
    expect(outcomesOf(classStats({ killed: 5, killSelf: 3, killOther: 1 })).killed).toBe(4)
  })

  it('draws the parts in a fixed order, leaving out the empty ones', () => {
    const parts = segmentsOf({ killed: 6, stolen: 0, escaped: 3, uncertain: 1 })
    expect(parts.map(part => part.result)).toEqual(['killed', 'escaped', 'uncertain'])
    expect(parts.map(part => part.share)).toEqual([0.6, 0.3, 0.1])
    expect(segmentsOf({ killed: 0, stolen: 0, escaped: 0, uncertain: 0 })).toEqual([])
  })

  it('names every part with its number and share for a screen reader', () => {
    expect(outcomeSummary({ killed: 2766, stolen: 128, escaped: 810, uncertain: 291 }))
      .toBe('打掉 2,766 只（69%），被抢 128 只（3%），超时 810 只（20%），不确定 291 只（7%）')
    expect(outcomeSummary({ killed: 0, stolen: 0, escaped: 0, uncertain: 0 })).toBe('没有')
  })

  it('rates 打掉 among the ones a result is known of', () => {
    const counts = { killed: 6, stolen: 1, escaped: 1, uncertain: 12 }
    expect(decidedOf(counts)).toBe(8)
    expect(killRateOf(counts)).toBe(0.75)
    expect(killRateOf({ killed: 0, stolen: 0, escaped: 0, uncertain: 3 })).toBeNull()
  })

  it('adds counts up', () => {
    expect(addOutcomes([
      { killed: 1, stolen: 2, escaped: 3, uncertain: 4 },
      { killed: 10, stolen: 0, escaped: 0, uncertain: 1 },
    ])).toEqual({ killed: 11, stolen: 2, escaped: 3, uncertain: 5 })
  })
})

describe('groups and overview', () => {
  const classes = [
    classStats({ className: '老鼠', killed: 10, killSelf: 9, killOther: 1, escaped: 2, taps: 30, samples: 10 }),
    classStats({ className: '狮子', kind: 'boss', killed: 1, killOther: 1, escaped: 5, uncertain: 1, taps: 200, samples: 1 }),
    classStats({ className: '鼹鼠', killed: 4, killSelf: 4, uncertain: 2, taps: 20, samples: 4 }),
  ]

  it('puts the small ones first, then the bosses, each with its totals', () => {
    const groups = groupsOf(classes)
    expect(groups.map(group => group.kind)).toEqual(['small', 'boss'])
    expect(groups[0].classes.map(entry => entry.className)).toEqual(['老鼠', '鼹鼠'])
    expect(groups[0].outcomes).toEqual({ killed: 13, stolen: 1, escaped: 2, uncertain: 2 })
    expect(groups[0].moles).toBe(18)
    expect(groups[0].taps).toBe(50)
    expect(groups[1].moles).toBe(7)
  })

  it('leaves out a kind nothing belongs to', () => {
    expect(groupsOf([classes[0]]).map(group => group.kind)).toEqual(['small'])
    expect(groupsOf([])).toEqual([])
  })

  it('sums the whole range up', () => {
    const stats: WhackStats = {
      sessionId: null, effect: 'all', classes, totalSamples: 15, totalMoles: 25, reasons: [], summary: null,
    }
    const overview = overviewOf(stats)
    expect(overview.moles).toBe(25)
    expect(overview.outcomes).toEqual({ killed: 13, stolen: 2, escaped: 7, uncertain: 3 })
    expect(overview.decided).toBe(22)
    expect(overview.killRate).toBeCloseTo(13 / 22)
    expect(overview.taps).toBe(250)
    expect(overview.bossTaps).toBe(200)
    expect(overview.tapsPerKill).toBeCloseTo(250 / 13)
    expect(overview.samples).toBe(15)
  })

  it('leaves out what an older backend does not say', () => {
    const overview = overviewOf({
      sessionId: null, effect: 'all', classes, totalSamples: 15, totalMoles: 25, reasons: [], summary: null,
    })
    expect(overview.tapSplit).toBeNull()
    expect(overview.sessions).toBeNull()
    expect(overview.seconds).toBeNull()
    expect(overview.killsPerMinute).toBeNull()
    expect(overview.firstTapMs).toBeNull()
  })

  it('says where the taps went, how fast it killed and how soon it tapped', () => {
    const split = (killed: number, escaped: number) => ({ killed, stolen: 0, escaped, uncertain: 0 })
    const overview = overviewOf({
      sessionId: 3, effect: 'all', totalSamples: 14, totalMoles: 20, reasons: [],
      classes: [
        classStats({ killed: 10, killSelf: 10, escaped: 2, taps: 30, tapSplit: split(24, 6) }),
        classStats({ className: '鼹鼠', killed: 4, killSelf: 4, escaped: 4, taps: 20, tapSplit: split(12, 8) }),
      ],
      summary: { sessions: 1, seconds: 120, firstTapMs: 276 },
    })
    expect(overview.tapSplit).toEqual({ killed: 36, stolen: 0, escaped: 14, uncertain: 0 })
    expect(overview.sessions).toBe(1)
    expect(overview.killsPerMinute).toBe(7)
    expect(overview.firstTapMs).toBe(276)
  })
})

describe('format', () => {
  it('writes counts, decimals and shares', () => {
    expect(count(26050)).toBe('26,050')
    expect(decimal(2)).toBe('2')
    expect(decimal(2.6667)).toBe('2.7')
    expect(decimal(null)).toBe('—')
    expect(sharePercent(0.6924)).toBe('69%')
    expect(sharePercent(0.003)).toBe('<1%') // not nothing: never a misleading 0%
    expect(sharePercent(0)).toBe('0%')
  })

  it('says how long a wait was', () => {
    expect(delayText(276.4)).toBe('276 毫秒')
    expect(delayText(1240)).toBe('1.2 秒')
    expect(delayParts(276.4)).toEqual({ value: '276', unit: '毫秒' })
  })

  it('says how long, the way people say it', () => {
    expect(durationText(45)).toBe('45 秒')
    expect(durationText(385.1)).toBe('6 分钟')
    expect(durationText(4451.7)).toBe('1 小时 14 分钟')
    expect(durationText(7200)).toBe('2 小时')
  })

  it('labels a session by when, how long and how many', () => {
    expect(sessionLabel(session({ durationS: 4451.7 }))).toBe('第 3 次 · 12/7 06:27 · 1 小时 14 分钟 · 2,112 只')
    expect(sessionLabel(session())).toBe('第 3 次 · 12/7 06:27 · 进行中 · 2,112 只')
    expect(sessionNote(session({ durationS: 385 }))).toBe('第 3 次：12/7 06:27 开始，点了 6 分钟')
    expect(sessionNote(session())).toBe('第 3 次：12/7 06:27 开始，还在进行')
  })

  it('leaves what was taken out of a session out of its length', () => {
    const cleaned = session({ durationS: 600, lastedS: 600, purgedS: 180 })
    expect(countedSeconds(cleaned)).toBe(420)
    expect(sessionLabel(cleaned)).toBe('第 3 次 · 12/7 06:27 · 7 分钟 · 2,112 只')
    expect(sessionNote(cleaned)).toBe('第 3 次：12/7 06:27 开始，点了 7 分钟（另有 3 分钟的记录已清理，不计入）')
    expect(countedSeconds(session())).toBeNull()
  })
})
