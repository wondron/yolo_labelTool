import { describe, expect, it } from 'vitest'
import type { WhackGainRowWire } from '../../shared/api'
import { gainOf, gainSeconds, toWhackGainRow, toWhackGains } from './gains'

function wire(patch: Partial<WhackGainRowWire> = {}): WhackGainRowWire {
  return {
    session_id: 93, started_at: '2026-12-17T01:39:01-07:00', ended_at: '2026-12-17T01:50:31-07:00', lasted_s: 690.4,
    purged_s: 0, source: 'samples', start: 140_590_000, end: 152_000_000,
    ...patch,
  }
}

describe('每一次点击的盈亏', () => {
  it('照后端给的读出来', () => {
    const row = toWhackGainRow(wire())!
    expect(row).toEqual({
      sessionId: 93, startedAt: '2026-12-17T01:39:01-07:00', endedAt: '2026-12-17T01:50:31-07:00', lastedS: 690.4,
      purgedS: 0, source: 'samples', start: 140_590_000, end: 152_000_000,
    })
    expect(gainOf(row)).toBe(11_410_000)
    expect(gainSeconds(row)).toBe(690.4)
  })

  it('亏了的是负数', () => {
    expect(gainOf(toWhackGainRow(wire({ start: 9000, end: 8400 }))!)).toBe(-600)
  })

  it('还在进行的那一次没有结束时间', () => {
    expect(toWhackGainRow(wire({ ended_at: null }))!.endedAt).toBeNull()
  })

  it('没读到余额的那一次没有本金和最后一笔，盈亏也没有', () => {
    const row = toWhackGainRow(wire({ start: null, end: null }))!
    expect([row.start, row.end, gainOf(row)]).toEqual([null, null, null])
  })

  it('输光了读到的 0 也是余额', () => {
    expect(gainOf(toWhackGainRow(wire({ start: 500, end: 0 }))!)).toBe(-500)
  })

  it('清理掉的那一段不算点了多久，也不会比这一次还长', () => {
    expect(gainSeconds(toWhackGainRow(wire({ lasted_s: 600, purged_s: 180 }))!)).toBe(420)
    const over = toWhackGainRow(wire({ lasted_s: 600, purged_s: 900 }))!
    expect([over.purgedS, gainSeconds(over)]).toEqual([600, 0])
    expect(toWhackGainRow(wire({ purged_s: -5 }))!.purgedS).toBe(0)
  })

  it('不是后端给的那种内容就不要', () => {
    expect(toWhackGainRow(null)).toBeNull()
    expect(toWhackGainRow({ ...wire(), session_id: '93' })).toBeNull()
    expect(toWhackGainRow({ ...wire(), started_at: '' })).toBeNull()
    expect(toWhackGainRow({ ...wire(), lasted_s: -1 })).toBeNull()
    expect(toWhackGainRow({ ...wire(), source: 'guess' })).toBeNull()
    expect(toWhackGainRow({ ...wire(), start: 5.5 })).toBeNull()
    expect(toWhackGainRow({ ...wire(), end: -5 })).toBeNull()
    expect(toWhackGainRow({ ...wire(), end: '8400' })).toBeNull()
  })

  it('本金和最后一笔要么都有，要么都没有', () => {
    expect(toWhackGainRow(wire({ start: null }))).toBeNull()
    expect(toWhackGainRow(wire({ end: null }))).toBeNull()
  })

  it('一行不对，整个回答都不要', () => {
    expect(toWhackGains({ ok: true, sessions: [wire(), wire({ session_id: 94 })] })!.map(row => row.sessionId)).toEqual([93, 94])
    expect(toWhackGains({ ok: true, sessions: [] })).toEqual([])
    expect(toWhackGains({ ok: true, sessions: [wire(), { ...wire(), source: 'guess' }] })).toBeNull()
    expect(toWhackGains({ ok: true })).toBeNull()
    expect(toWhackGains(null)).toBeNull()
  })
})
