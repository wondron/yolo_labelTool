import { describe, expect, it } from 'vitest'
import type { WhackGainRow } from '../../entities/whack'
import {
  DEFAULT_GAIN_VIEW, bucketsOf, dayKey, dayStart, gainScale, gainTick, gainUnit, gainsIn, hoursParts, spanDays, spanOf,
  spanText, startedText, summarize, toGainView, type GainView,
} from './gain'
import type { Zone } from './zone'

/** 2026 年 12 月 `day` 日（本地时间）几点几分。 */
function at(day: number, hours = 0, minutes = 0, year = 2026): string {
  return new Date(year, 11, day, hours, minutes).toISOString()
}

/** 一次点击：本金 100 万，赚（亏）了 `gain`；null：没读到余额。 */
function row(sessionId: number, startedAt: string, gain: number | null, patch: Partial<WhackGainRow> = {}): WhackGainRow {
  return {
    sessionId, startedAt, endedAt: startedAt, lastedS: 600, purgedS: 0, source: 'samples',
    start: gain === null ? null : 1_000_000, end: gain === null ? null : 1_000_000 + gain,
    ...patch,
  }
}

const NOW = new Date(2026, 11, 17, 15, 30)

function view(patch: Partial<GainView>): GainView {
  return { ...DEFAULT_GAIN_VIEW, ...patch }
}

/** 一段时间的两头各是哪一天（`zone` 那个时区的日期）。 */
function days(span: { from: Date | null; to: Date | null }, zone: Zone = 'local'): (string | null)[] {
  return [span.from && dayKey(span.from, zone), span.to && dayKey(span.to, zone)]
}

describe('盈亏的范围', () => {
  it('全部：两头都不限', () => {
    expect(spanOf(view({ preset: 'all' }), NOW)).toEqual({ from: null, to: null })
  })

  it('今天、昨天是整天，从零点到第二天零点', () => {
    const today = spanOf(view({ preset: 'today' }), NOW)
    expect(days(today)).toEqual(['2026-12-17', '2026-12-18'])
    expect([today.from!.getHours(), today.from!.getMinutes(), today.to!.getHours()]).toEqual([0, 0, 0])
    expect(days(spanOf(view({ preset: 'yesterday' }), NOW))).toEqual(['2026-12-16', '2026-12-17'])
  })

  it('近 7 天、近 30 天连今天在内', () => {
    expect(days(spanOf(view({ preset: 'week' }), NOW))).toEqual(['2026-12-11', '2026-12-18'])
    expect(days(spanOf(view({ preset: 'month' }), NOW))).toEqual(['2026-11-18', '2026-12-18'])
  })

  it('跨月、跨年按日历算', () => {
    expect(days(spanOf(view({ preset: 'week' }), new Date(2027, 0, 2, 9)))).toEqual(['2026-12-27', '2027-01-03'])
    expect(days(spanOf(view({ preset: 'yesterday' }), new Date(2027, 0, 1, 0, 5)))).toEqual(['2026-12-31', '2027-01-01'])
  })

  it('自选：两头的日子都算在内', () => {
    expect(days(spanOf(view({ preset: 'custom', from: '2026-12-10', to: '2026-12-12' }), NOW)))
      .toEqual(['2026-12-10', '2026-12-13'])
    expect(days(spanOf(view({ preset: 'custom', from: '2026-12-12', to: '2026-12-12' }), NOW)))
      .toEqual(['2026-12-12', '2026-12-13'])
  })

  it('自选：两头写反了也认，空着的那一头不限', () => {
    expect(days(spanOf(view({ preset: 'custom', from: '2026-12-12', to: '2026-12-10' }), NOW)))
      .toEqual(['2026-12-10', '2026-12-13'])
    expect(days(spanOf(view({ preset: 'custom', from: '2026-12-10', to: '' }), NOW))).toEqual(['2026-12-10', null])
    expect(days(spanOf(view({ preset: 'custom', from: '', to: '2026-12-10' }), NOW))).toEqual([null, '2026-12-11'])
    expect(spanOf(view({ preset: 'custom' }), NOW)).toEqual({ from: null, to: null })
  })

  it('不是日期的不认', () => {
    for (const zone of ['local', -7, 8] as const) {
      expect(dayStart('2026-02-31', zone)).toBeNull()
      expect(dayStart('2026-13-01', zone)).toBeNull()
      expect(dayStart('12/17', zone)).toBeNull()
      expect(dayStart('', zone)).toBeNull()
      expect(dayKey(dayStart('2026-02-28', zone)!, zone)).toBe('2026-02-28')
    }
  })
})

describe('范围里的那些次', () => {
  const rows = [row(1, at(15, 23, 50), 100), row(2, at(16, 0, 0), 200), row(3, at(16, 23, 59), 300), row(4, at(17, 8), 400)]

  it('一次点击算在它开始的那一天', () => {
    const span = spanOf(view({ preset: 'custom', from: '2026-12-16', to: '2026-12-16' }), NOW)
    expect(gainsIn(rows, span).map(entry => entry.sessionId)).toEqual([2, 3])
  })

  it('今天、昨天、近 7 天', () => {
    expect(gainsIn(rows, spanOf(view({ preset: 'today' }), NOW)).map(entry => entry.sessionId)).toEqual([4])
    expect(gainsIn(rows, spanOf(view({ preset: 'yesterday' }), NOW)).map(entry => entry.sessionId)).toEqual([2, 3])
    expect(gainsIn(rows, spanOf(view({ preset: 'week' }), NOW))).toHaveLength(4)
  })

  it('全部：都算，开始时间读不出来的也算', () => {
    const odd = [...rows, row(5, '不是时间', 50)]
    expect(gainsIn(odd, { from: null, to: null })).toHaveLength(5)
    expect(gainsIn(odd, spanOf(view({ preset: 'month' }), NOW)).map(entry => entry.sessionId)).toEqual([1, 2, 3, 4])
  })

  it('范围写给人看', () => {
    expect(spanText(spanOf(view({ preset: 'week' }), NOW), rows, NOW, 'local')).toBe('12/11 至 12/17')
    expect(spanText(spanOf(view({ preset: 'today' }), NOW), rows, NOW, 'local')).toBe('12/17')
    // 全部：有记录的第一天到最后一天
    expect(spanText({ from: null, to: null }, rows, NOW, 'local')).toBe('12/15 至 12/17')
    expect(spanText({ from: null, to: null }, [rows[3]], NOW, 'local')).toBe('12/17')
    expect(spanText({ from: null, to: null }, [], NOW, 'local')).toBe('')
    expect(spanText(spanOf(view({ preset: 'custom', from: '2026-12-10' }), NOW), rows, NOW, 'local')).toBe('12/10 起')
    expect(spanText(spanOf(view({ preset: 'custom', to: '2026-12-10' }), NOW), rows, NOW, 'local')).toBe('到 12/10 为止')
  })

  it('不在今年的日子带上年份', () => {
    expect(spanText(spanOf(view({ preset: 'week' }), new Date(2027, 0, 2, 9)), rows, new Date(2027, 0, 2, 9), 'local'))
      .toBe('2026/12/27 至 2027/1/2')
  })

  it('第一次用自选时两个日期先填成现在看着的范围', () => {
    expect(spanDays(spanOf(view({ preset: 'week' }), NOW), rows, NOW, 'local')).toEqual({ from: '2026-12-11', to: '2026-12-17' })
    expect(spanDays(spanOf(view({ preset: 'yesterday' }), NOW), rows, NOW, 'local')).toEqual({ from: '2026-12-16', to: '2026-12-16' })
    // 全部：从有记录的第一天到今天；没有记录时就是今天
    expect(spanDays({ from: null, to: null }, rows, NOW, 'local')).toEqual({ from: '2026-12-15', to: '2026-12-17' })
    expect(spanDays({ from: null, to: null }, [], NOW, 'local')).toEqual({ from: '2026-12-17', to: '2026-12-17' })
  })
})

describe('盈亏的合计', () => {
  it('没有记录时都是 0', () => {
    expect(summarize([])).toEqual({
      sessions: 0, read: 0, total: 0, won: { count: 0, sum: 0 }, lost: { count: 0, sum: 0 }, even: 0, best: null,
      worst: null, seconds: 0, perHour: null,
    })
  })

  it('赚的、亏的分开数，合计是它们的和', () => {
    const rows = [row(1, at(15), 500), row(2, at(15), -200), row(3, at(16), 900), row(4, at(16), 0), row(5, at(17), -700)]
    const summary = summarize(rows)
    expect([summary.sessions, summary.read, summary.total]).toEqual([5, 5, 500])
    expect(summary.won).toEqual({ count: 2, sum: 1400 })
    expect(summary.lost).toEqual({ count: 2, sum: -900 })
    expect(summary.even).toBe(1)
    expect([summary.best?.sessionId, summary.worst?.sessionId]).toEqual([3, 5])
  })

  it('没读到余额的不计入盈亏，点了多久照算', () => {
    const summary = summarize([row(1, at(15), 500), row(2, at(15), null), row(3, at(16), null, { lastedS: 300 })])
    expect([summary.sessions, summary.read, summary.total, summary.seconds]).toEqual([3, 1, 500, 1500])
    // 每小时多少只按读到余额的那一次（10 分钟赚 500）
    expect(summary.perHour).toBe(3000)
  })

  it('清理掉的那一段不算点了多久', () => {
    const summary = summarize([row(1, at(15), 1200, { lastedS: 3600, purgedS: 1800 })])
    expect([summary.seconds, summary.perHour]).toEqual([1800, 2400])
  })

  it('一共点了不到一分钟不算每小时多少', () => {
    expect(summarize([row(1, at(15), 500, { lastedS: 40 })]).perHour).toBeNull()
    expect(summarize([row(1, at(15), 500, { lastedS: 40 }), row(2, at(15), 100, { lastedS: 20 })]).perHour).toBe(36_000)
  })

  it('全是赚的时没有亏得最多的一次', () => {
    const summary = summarize([row(1, at(15), 500), row(2, at(15), 0)])
    expect([summary.best?.sessionId, summary.worst]).toEqual([1, null])
  })

  it('加起来的时长写成一个数加单位', () => {
    expect(hoursParts(0)).toEqual({ value: '0', unit: '秒' })
    expect(hoursParts(45.4)).toEqual({ value: '45', unit: '秒' })
    expect(hoursParts(60)).toEqual({ value: '1', unit: '分钟' })
    expect(hoursParts(48 * 60 + 20)).toEqual({ value: '48', unit: '分钟' })
    // 四舍五入到 60 分钟的就按小时写
    expect(hoursParts(59 * 60 + 40)).toEqual({ value: '1.0', unit: '小时' })
    expect(hoursParts(10 * 3600 + 48 * 60)).toEqual({ value: '10.8', unit: '小时' })
    expect(hoursParts(128.75 * 3600)).toEqual({ value: '128.8', unit: '小时' })
  })
})

describe('按天、按次分格', () => {
  const rows = [
    row(1, at(15, 23, 50), 500), row(2, at(16, 0, 10), -200), row(3, at(16, 20), 900, { lastedS: 1200 }),
    row(4, at(17, 8), null), row(5, at(17, 9), -700),
  ]

  it('按次：一次一格，带着到它为止的累计', () => {
    const buckets = bucketsOf(rows, 'session', 'local')
    expect(buckets.map(bucket => bucket.key)).toEqual(['s1', 's2', 's3', 's4', 's5'])
    expect(buckets.map(bucket => bucket.gain)).toEqual([500, -200, 900, null, -700])
    expect(buckets.map(bucket => bucket.cumulative)).toEqual([500, 300, 1200, 1200, 500])
    expect([buckets[0].tick, buckets[0].title, buckets[0].when]).toEqual(['第 1 次', '第 1 次 · 12/15 23:50', '12/15 23:50'])
    expect(buckets.map(bucket => bucket.unread)).toEqual([0, 0, 0, 1, 0])
    expect(buckets.every(bucket => bucket.day === null)).toBe(true)
  })

  it('按天：只有点过的那些天，一天里各次加起来', () => {
    const buckets = bucketsOf(rows, 'day', 'local')
    expect(buckets.map(bucket => bucket.day)).toEqual(['2026-12-15', '2026-12-16', '2026-12-17'])
    expect(buckets.map(bucket => bucket.rows.map(entry => entry.sessionId))).toEqual([[1], [2, 3], [4, 5]])
    expect(buckets.map(bucket => bucket.gain)).toEqual([500, 700, -700])
    expect(buckets.map(bucket => bucket.cumulative)).toEqual([500, 1200, 500])
    expect(buckets.map(bucket => bucket.seconds)).toEqual([600, 1800, 1200])
    expect(buckets.map(bucket => bucket.unread)).toEqual([0, 0, 1])
    expect([buckets[1].tick, buckets[1].title, buckets[1].when]).toEqual(['12/16', '12/16 周三', '12/16 周三'])
  })

  it('一天里都没读到余额：没有盈亏，累计不动', () => {
    const buckets = bucketsOf([row(1, at(15), 500), row(2, at(16), null), row(3, at(17), 100)], 'day', 'local')
    expect(buckets.map(bucket => bucket.gain)).toEqual([500, null, 100])
    expect(buckets.map(bucket => bucket.cumulative)).toEqual([500, 500, 600])
  })

  it('最后一格的累计就是合计', () => {
    for (const group of ['day', 'session'] as const) {
      const buckets = bucketsOf(rows, group, 'local')
      expect(buckets[buckets.length - 1].cumulative).toBe(summarize(rows).total)
    }
  })

  it('跨了年的日期带上年份', () => {
    const buckets = bucketsOf([row(1, at(31, 22), 100), row(2, new Date(2027, 0, 1, 9).toISOString(), 50)], 'day', 'local')
    expect(buckets.map(bucket => bucket.tick)).toEqual(['2026/12/31', '2027/1/1'])
    expect(bucketsOf([row(1, at(31, 22), 100)], 'session', 'local')[0].title).toBe('第 1 次 · 12/31 22:00')
  })

  it('没有记录时没有格', () => {
    expect(bucketsOf([], 'day', 'local')).toEqual([])
    expect(bucketsOf([], 'session', 'local')).toEqual([])
  })

  it('开始时间写给人看', () => {
    expect(startedText(row(1, at(7, 6, 5), 0), 'local')).toBe('12/7 06:05')
    expect(startedText(row(1, at(7, 6, 5), 0), 'local', true)).toBe('2026/12/7 06:05')
    expect(startedText(row(1, '不是时间', 0), 'local')).toBe('不是时间')
  })
})

describe('按选的时区分日子', () => {
  // 三次点击，时刻写成 UTC：在哪台电脑上跑都一样
  const rows = [
    // 西七区 12/16 05:00，西六区 12/16 06:00，东八区 12/16 20:00
    row(1, '2026-12-16T12:00:00Z', 200),
    // 西七区 12/16 23:30，西六区已经是 12/17 00:30，东八区 12/17 14:30
    row(2, '2026-12-17T06:30:00Z', 100),
    // 西七区 12/17 09:00，西六区 12/17 10:00，东八区已经是 12/18 00:00
    row(3, '2026-12-17T16:00:00Z', -50),
  ]
  /** 西七区 12/17 11:00，西六区 12/17 12:00，东八区 12/18 02:00。 */
  const now = new Date('2026-12-17T18:00:00Z')
  const ids = (list: readonly WhackGainRow[]) => list.map(entry => entry.sessionId)

  it('一天从那个时区的零点到第二天零点', () => {
    expect(dayStart('2026-12-17', -7)?.toISOString()).toBe('2026-12-17T07:00:00.000Z')
    expect(dayStart('2026-12-17', -6)?.toISOString()).toBe('2026-12-17T06:00:00.000Z')
    expect(dayStart('2026-12-17', 0)?.toISOString()).toBe('2026-12-17T00:00:00.000Z')
    expect(dayStart('2026-12-17', 8)?.toISOString()).toBe('2026-12-16T16:00:00.000Z')
    const today = spanOf(view({ preset: 'today', zone: -7 }), now)
    expect([today.from?.toISOString(), today.to?.toISOString()])
      .toEqual(['2026-12-17T07:00:00.000Z', '2026-12-18T07:00:00.000Z'])
  })

  it('同一个时刻在不同的时区是不同的日子', () => {
    const late = new Date('2026-12-17T06:30:00Z')
    expect([dayKey(late, -7), dayKey(late, -6), dayKey(late, 0), dayKey(late, 8)])
      .toEqual(['2026-12-16', '2026-12-17', '2026-12-17', '2026-12-17'])
    expect(dayKey(new Date('2026-12-31T20:00:00Z'), 8)).toBe('2027-01-01')
    expect(dayKey(new Date('2027-01-01T03:00:00Z'), -7)).toBe('2026-12-31')
  })

  it('「今天」「昨天」是那个时区的今天、昨天', () => {
    expect(days(spanOf(view({ preset: 'today', zone: -7 }), now), -7)).toEqual(['2026-12-17', '2026-12-18'])
    expect(days(spanOf(view({ preset: 'today', zone: 8 }), now), 8)).toEqual(['2026-12-18', '2026-12-19'])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'today', zone: -7 }), now)))).toEqual([3])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'today', zone: -6 }), now)))).toEqual([2, 3])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'today', zone: 8 }), now)))).toEqual([3])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'yesterday', zone: -7 }), now)))).toEqual([1, 2])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'yesterday', zone: -6 }), now)))).toEqual([1])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'yesterday', zone: 8 }), now)))).toEqual([2])
  })

  it('近 7 天、跨月跨年也按那个时区的日历算', () => {
    expect(days(spanOf(view({ preset: 'week', zone: 8 }), now), 8)).toEqual(['2026-12-12', '2026-12-19'])
    expect(days(spanOf(view({ preset: 'month', zone: -7 }), now), -7)).toEqual(['2026-11-18', '2026-12-18'])
    // 西七区还在 2026 年的最后一天，东八区已经是元旦
    const eve = new Date('2027-01-01T03:00:00Z')
    expect(days(spanOf(view({ preset: 'yesterday', zone: -7 }), eve), -7)).toEqual(['2026-12-30', '2026-12-31'])
    expect(days(spanOf(view({ preset: 'yesterday', zone: 8 }), eve), 8)).toEqual(['2026-12-31', '2027-01-01'])
  })

  it('自选的日期是那个时区的日期', () => {
    const picked = { preset: 'custom', from: '2026-12-16', to: '2026-12-16' } as const
    expect(ids(gainsIn(rows, spanOf(view({ ...picked, zone: -7 }), now)))).toEqual([1, 2])
    expect(ids(gainsIn(rows, spanOf(view({ ...picked, zone: -6 }), now)))).toEqual([1])
    expect(ids(gainsIn(rows, spanOf(view({ preset: 'custom', from: '2026-12-18', to: '', zone: 8 }), now)))).toEqual([3])
    expect(gainsIn(rows, spanOf(view({ preset: 'custom', from: '2026-12-18', to: '', zone: -7 }), now))).toEqual([])
  })

  it('按天分格：跨零点前后开始的那一次，换一个时区就算到另一天', () => {
    const west7 = bucketsOf(rows, 'day', -7)
    expect(west7.map(bucket => bucket.day)).toEqual(['2026-12-16', '2026-12-17'])
    expect(west7.map(bucket => ids(bucket.rows))).toEqual([[1, 2], [3]])
    expect(west7.map(bucket => bucket.gain)).toEqual([300, -50])
    expect(west7.map(bucket => bucket.when)).toEqual(['12/16 周三', '12/17 周四'])

    const west6 = bucketsOf(rows, 'day', -6)
    expect(west6.map(bucket => ids(bucket.rows))).toEqual([[1], [2, 3]])
    expect(west6.map(bucket => bucket.gain)).toEqual([200, 50])
    expect(west6.map(bucket => bucket.cumulative)).toEqual([200, 250])

    const east8 = bucketsOf(rows, 'day', 8)
    expect(east8.map(bucket => bucket.day)).toEqual(['2026-12-16', '2026-12-17', '2026-12-18'])
    expect(east8.map(bucket => bucket.tick)).toEqual(['12/16', '12/17', '12/18'])
    expect(east8[2].when).toBe('12/18 周五')
  })

  it('怎么分都是那些次：合计不变', () => {
    for (const zone of ['local', -12, -7, -6, 0, 8, 14] as const) {
      const buckets = bucketsOf(rows, 'day', zone)
      expect(buckets[buckets.length - 1].cumulative).toBe(250)
      expect(buckets.flatMap(bucket => ids(bucket.rows))).toEqual([1, 2, 3])
    }
  })

  it('时刻按那个时区写', () => {
    expect(startedText(rows[1], -7)).toBe('12/16 23:30')
    expect(startedText(rows[1], -6)).toBe('12/17 00:30')
    expect(startedText(rows[1], 8, true)).toBe('2026/12/17 14:30')
    expect(bucketsOf(rows, 'session', -6).map(bucket => bucket.when)).toEqual(['12/16 06:00', '12/17 00:30', '12/17 10:00'])
    expect(bucketsOf(rows, 'session', 8)[2].title).toBe('第 3 次 · 12/18 00:00')
  })

  it('范围写给人看、自选先填的日期也按那个时区', () => {
    const all = { from: null, to: null }
    expect(spanText(all, rows, now, -7)).toBe('12/16 至 12/17')
    expect(spanText(all, rows, now, 8)).toBe('12/16 至 12/18')
    expect(spanText(spanOf(view({ preset: 'week', zone: 8 }), now), rows, now, 8)).toBe('12/12 至 12/18')
    expect(spanText(spanOf(view({ preset: 'today', zone: -7 }), now), rows, now, -7)).toBe('12/17')
    expect(spanDays(all, rows, now, -7)).toEqual({ from: '2026-12-16', to: '2026-12-17' })
    expect(spanDays(all, rows, now, 8)).toEqual({ from: '2026-12-16', to: '2026-12-18' })
    expect(spanDays(spanOf(view({ preset: 'yesterday', zone: -6 }), now), rows, now, -6))
      .toEqual({ from: '2026-12-16', to: '2026-12-16' })
  })

  it('是不是今年、跨没跨年也看那个时区', () => {
    // 西七区 2026/12/31 20:00，东八区 2027/1/1 11:00
    const eve = new Date('2027-01-01T03:00:00Z')
    expect(spanText(spanOf(view({ preset: 'today', zone: -7 }), eve), [], eve, -7)).toBe('12/31')
    expect(spanText(spanOf(view({ preset: 'today', zone: 8 }), eve), [], eve, 8)).toBe('1/1')
    expect(spanText(spanOf(view({ preset: 'yesterday', zone: 8 }), eve), [], eve, 8)).toBe('2026/12/31')
    // 西七区 12/31 03:00 和 22:00 是同一天；东八区是 12/31 18:00 和第二年的 1/1 13:00
    const turn = [row(1, '2026-12-31T10:00:00Z', 100), row(2, '2027-01-01T05:00:00Z', 50)]
    expect(bucketsOf(turn, 'day', -7).map(bucket => bucket.tick)).toEqual(['12/31'])
    expect(bucketsOf(turn, 'day', 8).map(bucket => bucket.tick)).toEqual(['2026/12/31', '2027/1/1'])
  })

  /** 这台电脑 12 月比 UTC 快几个小时。 */
  const here = -new Date(2026, 11, 17).getTimezoneOffset() / 60

  it.skipIf(!Number.isInteger(here))('选这台电脑现在的那个时区，和跟着这台电脑分得一样', () => {
    const local = [row(1, at(15, 23, 50), 500), row(2, at(16, 0, 10), -200), row(3, at(17, 8), 900)]
    expect(bucketsOf(local, 'day', here)).toEqual(bucketsOf(local, 'day', 'local'))
    expect(bucketsOf(local, 'session', here)).toEqual(bucketsOf(local, 'session', 'local'))
    expect(spanOf(view({ preset: 'week', zone: here }), NOW)).toEqual(spanOf(view({ preset: 'week' }), NOW))
    expect(spanText(spanOf(view({ preset: 'week', zone: here }), NOW), local, NOW, here)).toBe('12/11 至 12/17')
  })
})

describe('盈亏的纵轴', () => {
  it('总是带着 0', () => {
    expect(gainScale(2_000_000, 9_000_000).ticks).toEqual([0, 2_000_000, 4_000_000, 6_000_000, 8_000_000, 10_000_000])
    expect(gainScale(-9_000_000, -2_000_000).ticks).toEqual([-10_000_000, -8_000_000, -6_000_000, -4_000_000, -2_000_000, 0])
  })

  it('有赚有亏时两头都盖住', () => {
    const scale = gainScale(-3_400_000, 12_000_000)
    expect([scale.bottom, scale.top, scale.step]).toEqual([-5_000_000, 15_000_000, 5_000_000])
    expect(scale.ticks).toEqual([-5_000_000, 0, 5_000_000, 10_000_000, 15_000_000])
  })

  it('全是 0 时上面留一段', () => {
    expect(gainScale(0, 0).ticks).toEqual([0, 1])
  })

  it('每段至少 1 个金币', () => {
    const scale = gainScale(-2, 1)
    expect(scale.step).toBe(1)
    expect(scale.ticks).toEqual([-2, -1, 0, 1])
  })

  it('刻度带正负号，一根轴上一种单位', () => {
    const scale = gainScale(-30_000_000, 180_000_000)
    const unit = gainUnit(scale)
    expect(unit).toEqual({ divisor: 100_000_000, suffix: '亿', digits: 1 })
    expect(scale.ticks.map(tick => gainTick(tick, unit))).toEqual(['−0.5亿', '0', '+0.5亿', '+1.0亿', '+1.5亿', '+2.0亿'])
    const small = gainScale(-6000, 2500)
    expect(small.ticks.map(tick => gainTick(tick, gainUnit(small)))).toEqual(['−6,000', '−4,000', '−2,000', '0', '+2,000', '+4,000'])
  })

  it('往下比往上远时按往下的选单位', () => {
    const scale = gainScale(-250_000_000, 3_000_000)
    expect(gainUnit(scale).suffix).toBe('亿')
  })
})

describe('盈亏页签记着的', () => {
  it('照存着的读回来', () => {
    expect(toGainView({ preset: 'custom', from: '2026-12-10', to: '2026-12-12', group: 'session', zone: -6 }))
      .toEqual({ preset: 'custom', from: '2026-12-10', to: '2026-12-12', group: 'session', zone: -6 })
  })

  it('缺的、不认识的用默认的', () => {
    expect(toGainView(null)).toEqual(DEFAULT_GAIN_VIEW)
    expect(toGainView({ preset: 'year', group: 'week', from: 5, to: '12/17' })).toEqual(DEFAULT_GAIN_VIEW)
    expect(toGainView({ preset: 'week' })).toEqual({ ...DEFAULT_GAIN_VIEW, preset: 'week' })
    expect(toGainView([])).toEqual(DEFAULT_GAIN_VIEW)
  })

  it('时区：没存过的（加时区之前存下的）跟着这台电脑，不认识的也是', () => {
    expect(DEFAULT_GAIN_VIEW.zone).toBe('local')
    expect(toGainView({ preset: 'today', group: 'session' }).zone).toBe('local')
    expect(toGainView({ zone: 'local' }).zone).toBe('local')
    expect([toGainView({ zone: -7 }).zone, toGainView({ zone: 0 }).zone, toGainView({ zone: 14 }).zone]).toEqual([-7, 0, 14])
    for (const odd of [-13, 15, 5.5, '-7', '西七区', null, Number.NaN]) expect(toGainView({ zone: odd }).zone).toBe('local')
  })
})
