import { describe, expect, it } from 'vitest'
import type { WhackBalanceResponseWire } from '../../shared/api'
import { balanceGain, toWhackBalance } from './balance'

function wire(patch: Partial<WhackBalanceResponseWire> = {}): WhackBalanceResponseWire {
  return {
    ok: true, session_id: 31, started_at: '2026-12-11T20:15:02+08:00', ended_at: '2026-12-11T21:40:10+08:00',
    duration_s: 5108.2, source: 'samples', samples: 4, start: 140_590_000, end: 17_163_400, low: 17_163_400,
    high: 141_000_000,
    points: [
      { t: 0.4, balance: 140_590_000 }, { t: 61.25, balance: 141_000_000 }, { t: 3000, balance: 60_000_000 },
      { t: 5100.9, balance: 17_163_400 },
    ],
    ...patch,
  }
}

describe('一次点击的余额曲线', () => {
  it('照后端给的读出来', () => {
    const curve = toWhackBalance(wire())!
    expect(curve).toMatchObject({
      sessionId: 31, startedAt: '2026-12-11T20:15:02+08:00', endedAt: '2026-12-11T21:40:10+08:00', durationS: 5108.2,
      source: 'samples', samples: 4, start: 140_590_000, end: 17_163_400, low: 17_163_400, high: 141_000_000,
    })
    expect(curve.points).toEqual([
      { t: 0.4, balance: 140_590_000 }, { t: 61.25, balance: 141_000_000 }, { t: 3000, balance: 60_000_000 },
      { t: 5100.9, balance: 17_163_400 },
    ])
    expect(balanceGain(curve)).toBe(17_163_400 - 140_590_000)
  })

  it('还在进行的那一次没有结束时间', () => {
    expect(toWhackBalance(wire({ ended_at: null }))!.endedAt).toBeNull()
  })

  it('旧记录的曲线来自每一下点击前的余额', () => {
    expect(toWhackBalance(wire({ source: 'clicks' }))!.source).toBe('clicks')
  })

  it('一笔余额都没读到时没有第一笔、最后一笔、最低和最高', () => {
    const empty = toWhackBalance(wire({ samples: 0, start: null, end: null, low: null, high: null, points: [] }))!
    expect([empty.start, empty.end, empty.low, empty.high, empty.points.length]).toEqual([null, null, null, null, 0])
    expect(balanceGain(empty)).toBeNull()
  })

  it('不是后端给的那种内容就不要', () => {
    expect(toWhackBalance(null)).toBeNull()
    expect(toWhackBalance({ ...wire(), session_id: '31' })).toBeNull()
    expect(toWhackBalance({ ...wire(), started_at: '' })).toBeNull()
    expect(toWhackBalance({ ...wire(), duration_s: -1 })).toBeNull()
    expect(toWhackBalance({ ...wire(), source: 'guess' })).toBeNull()
    expect(toWhackBalance({ ...wire(), samples: 1.5 })).toBeNull()
    expect(toWhackBalance({ ...wire(), points: null })).toBeNull()
    expect(toWhackBalance({ ...wire(), points: [{ t: 1, balance: -5 }] })).toBeNull()
    expect(toWhackBalance({ ...wire(), points: [{ t: -1, balance: 5 }] })).toBeNull()
    expect(toWhackBalance({ ...wire(), points: [{ t: 1, balance: 5.5 }] })).toBeNull()
  })

  it('点没按时间排的不要', () => {
    expect(toWhackBalance(wire({ points: [{ t: 5, balance: 141_000_000 }, { t: 2, balance: 140_590_000 }] }))).toBeNull()
    // 同一刻的两笔可以（按点击画的旧记录里会有）
    expect(toWhackBalance(wire({ points: [{ t: 5, balance: 141_000_000 }, { t: 5, balance: 140_590_000 }] }))).not.toBeNull()
  })

  it('有点却缺第一笔、最后一笔、最低或最高的不要，和点对不上的也不要', () => {
    expect(toWhackBalance(wire({ start: null }))).toBeNull()
    expect(toWhackBalance(wire({ end: null }))).toBeNull()
    expect(toWhackBalance(wire({ low: null }))).toBeNull()
    expect(toWhackBalance(wire({ high: null }))).toBeNull()
    expect(toWhackBalance(wire({ low: 20_000_000 }))).toBeNull()  // 有一个点比它还低
    expect(toWhackBalance(wire({ high: 140_000_000 }))).toBeNull()  // 有一个点比它还高
    expect(toWhackBalance(wire({ low: 141_000_001, high: 141_000_000 }))).toBeNull()
  })
})
