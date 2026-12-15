import { describe, expect, it } from 'vitest'
import type { WhackDataPart, WhackDataPreview, WhackDataSession, WhackTrashEntry } from '../../entities/whack'
import {
  afterStartText, busyText, countedSeconds, entrySessions, entrySizeText, entryTitle, lowconfRuleText, momentText,
  outcomesOfSession, partText, picturesText, previewText, rangeProblem, recordsPhrase, recordsText, sessionText,
  sessionsText, shotOf, spanText, toInputEnd, toInputValue, toInstant, uncertainImportText, uncertainReasonsText,
  uncertainRuleText, windowRange,
} from './format'

// Moments without a zone are local time, like the page shows them: the tests read the same anywhere

function session(patch: Partial<WhackDataSession> = {}): WhackDataSession {
  return {
    id: 14, startedAt: '2026-12-08T11:52:03', endedAt: '2026-12-08T12:05:10', durationS: 787.2, lastedS: 787.2,
    purgedS: 0, device: 'SM G973F', model: 'yolo26.onnx', frameWidth: 1280, frameHeight: 592, moles: 300, killed: 190,
    stolen: 40, escaped: 60, uncertain: 10, clicks: 2100, until: '2026-12-08T12:05:10.200', keyframes: 900,
    keyframeBytes: 152_000_000, running: false, ...patch,
  }
}

function entry(patch: Partial<WhackTrashEntry> = {}): WhackTrashEntry {
  return {
    name: '20261208-130501', createdAt: '2026-12-08T13:05:01', scope: 'range', start: '2026-12-08T12:00:00',
    end: '2026-12-08T12:03:00', sessionIds: [14], wholeSessionIds: [], moles: 70, clicks: 480, keyframes: 210,
    bytes: 35_400_000, firstAt: '2026-12-08T12:00:02', lastAt: '2026-12-08T12:02:58', leftBehind: 0, problem: null,
    ...patch,
  }
}

function part(patch: Partial<WhackDataPart> = {}): WhackDataPart {
  return { sessionId: 14, startedAt: '2026-12-08T11:52:03', whole: false, moles: 70, clicks: 480, keyframes: 210, seconds: 180, ...patch }
}

function preview(patch: Partial<WhackDataPreview> = {}): WhackDataPreview {
  return { sessions: 1, wholeSessions: 0, moles: 70, clicks: 480, keyframes: 210, seconds: 180, parts: [part()], ...patch }
}

describe('moments', () => {
  it('writes a moment and a span of time', () => {
    expect(momentText('2026-12-08T11:52:03')).toBe('12/8 11:52')
    expect(momentText('2026-12-08T06:05:09', true)).toBe('12/8 06:05:09')
    expect(momentText(null)).toBe('—')
    expect(momentText('昨天')).toBe('昨天')
    // The day once when both ends are on it
    expect(spanText('2026-12-08T11:52:03', '2026-12-08T12:05:10')).toBe('12/8 11:52 – 12:05')
    expect(spanText('2026-12-07T23:50:00', '2026-12-08T00:10:00')).toBe('12/7 23:50 – 12/8 00:10')
    expect(spanText('2026-12-08T12:00:00', '2026-12-08T12:03:00', true)).toBe('12/8 12:00:00 – 12:03:00')
    expect(spanText('2026-12-08T11:52:03', null)).toBe('12/8 11:52 – —')
  })

  it('fills the inputs of a stretch', () => {
    expect(toInputValue('2026-12-08T11:52:03')).toBe('2026-12-08T11:52:03')
    expect(toInputValue('2026-01-02T03:04:05.678')).toBe('2026-01-02T03:04:05')
    expect(toInputValue(null)).toBe('')
    expect(toInputValue('昨天')).toBe('')
    // The end is not in the stretch: the last second goes in whole, so does one that ends on the second
    expect(toInputEnd('2026-12-08T12:05:10.200')).toBe('2026-12-08T12:05:11')
    expect(toInputEnd('2026-12-08T12:05:10')).toBe('2026-12-08T12:05:11')
    expect(toInputEnd('2026-12-08T23:59:59.900')).toBe('2026-12-09T00:00:00')
    expect(toInputEnd(null)).toBe('')
  })

  it('sends a stretch as moments that read the same anywhere', () => {
    expect(toInstant('2026-12-08T11:52:03')).toBe(new Date(2026, 11, 8, 11, 52, 3).toISOString())
    // An input whose seconds are zero may leave them out
    expect(toInstant('2026-12-08T11:52')).toBe(new Date(2026, 11, 8, 11, 52, 0).toISOString())
    expect(toInstant('')).toBeNull()
    expect(toInstant('2026-12-08T')).toBeNull()
  })

  it('says why a stretch cannot be asked for', () => {
    expect(rangeProblem('', '')).toBe('请填开始或结束时间，至少一边')
    expect(rangeProblem('2026-12-08T12:00', '')).toBeNull()
    expect(rangeProblem('', '2026-12-08T12:03:00')).toBeNull()
    expect(rangeProblem('2026-12-08T12:00:00', '2026-12-08T12:03:00')).toBeNull()
    expect(rangeProblem('2026-12-08T12:03:00', '2026-12-08T12:00:00')).toBe('结束时间要晚于开始时间')
    expect(rangeProblem('2026-12-08T12:00:00', '2026-12-08T12:00:00')).toBe('结束时间要晚于开始时间')
    expect(rangeProblem('2026-12-08T', '2026-12-08T12:00:00')).toBe('时间没有填完整')
  })

  it('turns a piece of a timeline into a stretch', () => {
    const played = session()
    // Minutes 2 to 4 of it
    expect(windowRange(played, 120, 240)).toEqual({ start: '2026-12-08T11:54:03', end: '2026-12-08T11:56:03' })
    // The first piece starts with the session, the last one holds its last record
    expect(windowRange(played, null, 120)).toEqual({ start: '2026-12-08T11:52:03', end: '2026-12-08T11:54:03' })
    expect(windowRange(played, 720, null)).toEqual({ start: '2026-12-08T12:04:03', end: '2026-12-08T12:05:11' })
    expect(windowRange(played, null, null)).toEqual({ start: '2026-12-08T11:52:03', end: '2026-12-08T12:05:11' })
    // Never narrower than the piece
    expect(windowRange(played, 60.4, 119.2)).toEqual({ start: '2026-12-08T11:53:03', end: '2026-12-08T11:54:03' })
    expect(windowRange(session({ startedAt: '不知道', until: null }), 60, null)).toEqual({ start: '', end: '' })
  })
})

describe('records', () => {
  it('names sessions and counts', () => {
    expect(sessionsText([])).toBe('—')
    expect(sessionsText([3, 4, 7])).toBe('第 3、4、7 次')
    expect(sessionsText([1, 2, 3, 4, 5, 6, 7, 8])).toBe('第 1、2、3、4、5、6 … 次（共 8 次）')
    expect(recordsText(8658, 74671)).toBe('8,658 只 · 74,671 下')
    expect(recordsPhrase(8658, 74671)).toBe('8,658 只动物、74,671 下点击')
    expect(picturesText(210, 35_400_000)).toBe('210 张 · 33.8 MB')
    expect(picturesText(0, 0)).toBe('没有图片')
    expect(outcomesOfSession(session())).toEqual({ killed: 190, stolen: 40, escaped: 60, uncertain: 10 })
  })

  it('leaves what was taken out of a session out of its length', () => {
    expect(countedSeconds(session())).toBe(787.2)
    expect(countedSeconds(session({ purgedS: 180 }))).toBeCloseTo(607.2)
    expect(countedSeconds(session({ lastedS: 10, purgedS: 12 }))).toBe(0)
  })

  it('says why the records cannot be changed', () => {
    expect(busyText('tapping')).toContain('正在点击')
    expect(busyText('tidying')).toContain('正在整理记录')
  })
})

describe('the trash', () => {
  it('says how an entry was picked', () => {
    expect(entryTitle(entry())).toBe('按时间段：12/8 12:00:00 – 12:03:00')
    expect(entryTitle(entry({ end: null }))).toBe('按时间段：12/8 12:00:00 之后')
    expect(entryTitle(entry({ start: null }))).toBe('按时间段：12/8 12:03:00 之前')
    expect(entryTitle(entry({ scope: 'sessions', start: null, end: null, sessionIds: [3, 4] }))).toBe('按场次：第 3、4 次')
    expect(entryTitle(entry({ scope: 'all', start: null, end: null }))).toBe('全部记录')
    expect(entryTitle(entry({ scope: 'unknown', start: null, end: null }))).toBe('不是在这个页面清理的')
  })

  it('says what an entry holds of which sessions', () => {
    expect(entrySessions(entry())).toBe('第 14 次（一段）')
    expect(entrySessions(entry({ sessionIds: [14, 15], wholeSessionIds: [15] }))).toBe('第 14 次（一段）、第 15 次（整场）')
    expect(entrySessions(entry({ sessionIds: [15], wholeSessionIds: [15] }))).toBe('第 15 次（整场）')
    expect(entrySessions(entry({ sessionIds: [1, 2, 3], wholeSessionIds: [1, 2, 3] }))).toBe('第 1、2、3 次，都是整场')
    expect(entrySessions(entry({ sessionIds: [1, 2, 3, 4, 5, 6], wholeSessionIds: [2, 3, 4, 5] })))
      .toBe('第 1 次（一段）、第 2 次（整场）、第 3 次（整场）、第 4 次（整场） 等 6 次')
    expect(entrySessions(entry({ sessionIds: [] }))).toBe('—')
  })

  it('says what an entry takes on the disk', () => {
    expect(entrySizeText(entry())).toBe('210 张图 · 33.8 MB')
    expect(entrySizeText(entry({ keyframes: 0, bytes: 409_600 }))).toBe('400 KB')
  })
})

describe('a preview', () => {
  it('says what goes of a session', () => {
    expect(partText(part())).toBe('70 只 · 480 下，这一次留下，点击时长少 3 分钟')
    expect(partText(part({ whole: true, moles: 300, clicks: 2100, seconds: 787.2 }))).toBe('300 只 · 2,100 下，整场移走')
    expect(partText(part({ whole: true, moles: 0, clicks: 0, seconds: 12 }))).toBe('没有动物的空场次，整场移走')
  })

  it('adds a selection up in a sentence', () => {
    expect(previewText(preview())).toBe('70 只动物、480 下点击、210 张关键帧，涉及 1 次')
    expect(previewText(preview({ sessions: 2, wholeSessions: 1, moles: 370, clicks: 2580, keyframes: 0 })))
      .toBe('370 只动物、2,580 下点击，涉及 2 次，其中 1 次整场移走')
    expect(previewText(preview({ sessions: 3, wholeSessions: 3, moles: 900, clicks: 6300, keyframes: 2700 })))
      .toBe('900 只动物、6,300 下点击、2,700 张关键帧，涉及 3 次，整场移走')
    expect(previewText(preview({ sessions: 0, moles: 0, clicks: 0, keyframes: 0, seconds: 0, parts: [] }))).toBeNull()
  })
})

describe('自动截图', () => {
  const keyframes = { appear: '/api/whack/keyframes/14/7_appear.jpg', last: '/api/whack/keyframes/14/7_last.jpg', effect: null }

  it('shows the kind of keyframe asked for, else the one the mole has', () => {
    expect(shotOf(keyframes, 'appear')).toEqual({ kind: 'appear', url: keyframes.appear })
    expect(shotOf(keyframes, 'effect')).toEqual({ kind: 'last', url: keyframes.last })
    expect(shotOf({ ...keyframes, last: null }, 'effect')?.kind).toBe('appear')
    expect(shotOf({ appear: null, last: null, effect: null }, 'last')).toBeNull()
  })

  it('names a session to pick', () => {
    expect(sessionText(session())).toBe('第 14 次 · 12/8 11:52')
  })
})

describe('低置信度截图', () => {
  it('tells when a picture was taken, from the start of its session', () => {
    expect(afterStartText(0)).toBe('0:00.0')
    expect(afterStartText(12.34)).toBe('0:12.3')
    expect(afterStartText(62.3)).toBe('1:02.3')
    expect(afterStartText(599.96)).toBe('10:00.0')
  })

  it('says which frames are kept', () => {
    const rule = {
      lowconf: true, lowconfMin: 0.15, lowconfMax: 0.5, lowconfGapS: 2, lowconfMaxFrames: 500, lowconfSkipClasses: [],
    }
    expect(lowconfRuleText(rule)).toContain('不低于 0.15、低于 0.50')
    expect(lowconfRuleText(rule)).toContain('至少隔 2 秒，每次点击最多 500 张')
    expect(lowconfRuleText(rule)).not.toContain('不算')
    expect(lowconfRuleText({ ...rule, lowconf: false })).toBe('现在是关闭的：点击时不存。')
    // 不看的类型写在最后
    expect(lowconfRuleText({ ...rule, lowconfSkipClasses: ['小怪打掉', '白熊龙龟结算'] }))
      .toMatch(/10 秒内只存一张。「小怪打掉」「白熊龙龟结算」拿不准不算。$/)
  })
})

describe('不确定的画面', () => {
  const none = { videos: 0, added: 0, existing: 0, beforeStart: 0, missing: 0, otherSize: 0, otherReason: 0 }

  it('says what went in and why the rest did not', () => {
    expect(uncertainImportText({ ...none, videos: 25, added: 1519, existing: 407, beforeStart: 86 }))
      .toBe('放进了 1,519 张（25 次点击）；同一帧已经有了的 407 张、开始点击之前的 86 张没放。')
    expect(uncertainImportText({ ...none, videos: 1, added: 2 })).toBe('放进了 2 张（1 次点击）。')
    expect(uncertainImportText({ ...none, existing: 3, missing: 1, otherSize: 2 }))
      .toBe('没有新的可放；同一帧已经有了的 3 张、关键帧文件不在了的 1 张、画面尺寸不一样的 2 张没放。')
    expect(uncertainImportText(none)).toBe('没有新的可放。')
    // 原因没勾的排在最前面：通常是最多的一种
    expect(uncertainImportText({ ...none, videos: 3, added: 40, otherReason: 1283, existing: 5 }))
      .toBe('放进了 40 张（3 次点击）；原因没勾的 1,283 张、同一帧已经有了的 5 张没放。')
    expect(uncertainImportText({ ...none, otherReason: 9 })).toBe('没有新的可放；原因没勾的 9 张没放。')
  })

  it('says what goes in while tapping', () => {
    const rule = {
      uncertainFrames: true, uncertainMaxFrames: 1500, uncertainReasons: ['vanished_early', 'type_unclear'] as const,
    }
    expect(uncertainRuleText(rule)).toContain('点击时自动放：记成不确定、原因勾了的动物')
    expect(uncertainRuleText(rule)).toContain('每次点击最多 1,500 张。')
    expect(uncertainRuleText({ ...rule, uncertainFrames: false })).toBe('现在是关闭的：点击时不放。')
    expect(uncertainRuleText({ ...rule, uncertainReasons: [] })).toBe('点击时自动放开着，但一种原因都没勾，所以不会放。')
    // 开关关着时不管勾了几种
    expect(uncertainRuleText({ ...rule, uncertainFrames: false, uncertainReasons: [] })).toBe('现在是关闭的：点击时不放。')
  })

  it('lists the reasons chosen in words', () => {
    expect(uncertainReasonsText(['vanished_early', 'type_unclear']))
      .toBe('只放勾了的 2 种原因：没到出场时长就不见了，也没看到击杀特效；类型投票不明确。')
    expect(uncertainReasonsText([])).toBe('一种原因都没勾：「把记录里的放进来」也放不进来。')
  })
})
