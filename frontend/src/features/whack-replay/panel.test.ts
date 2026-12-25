import { describe, expect, it } from 'vitest'
import { blankPlan, blankRule, type ReplayPlan, type ReplaySessionRow } from '../../entities/whack-replay'
import {
  FIRST_VIEW, SCOPES, SCOPE_LABELS, ZOOMS, ZOOM_KEYS, ZOOM_LABELS, firstSession, keptSession, liveNote, neighbourSession,
  parseView, planKey, sessionOption, shuffleStale, withSaved, withoutPlan,
} from './panel'
import { startedShort } from './table'

function session(id: number, patch: Partial<ReplaySessionRow> = {}): ReplaySessionRow {
  return {
    id, startedAt: '2026-12-24T07:15:57', endedAt: '2026-12-24T09:10:08', lastedS: 6850.9, bosses: 174, kills: 61,
    timeouts: 98, start: 320_000_000, end: 225_000_000, stakeLow: 500, stakeBoss: 100_000,
    ...patch,
  }
}

/** 最新的在前，和后端给的一样。 */
const SESSIONS: readonly ReplaySessionRow[] = [session(232, { bosses: 0 }), session(231), session(229), session(86)]

function plan(id: string, patch: Partial<ReplayPlan> = {}): ReplayPlan {
  return { ...blankPlan([]), id, name: `方案 ${id}`, ...patch }
}

describe('来财复盘：先看哪一场', () => {
  it('最新的、点过大怪的那一场', () => {
    expect(firstSession(SESSIONS)).toBe(231)
  })

  it('都没点过大怪：最新的那一场', () => {
    expect(firstSession([session(5, { bosses: 0 }), session(4, { bosses: 0 })])).toBe(5)
  })

  it('一场都没有：没有', () => {
    expect(firstSession([])).toBeNull()
  })

  it('重读列表以后，原来那一场还在就还看它', () => {
    expect(keptSession(SESSIONS, 86)).toBe(86)
    expect(keptSession(SESSIONS, 232)).toBe(232)
  })

  it('原来那一场不在了（被清理掉了），或者还没选过：回到先看的那一场', () => {
    expect(keptSession(SESSIONS, 100)).toBe(231)
    expect(keptSession(SESSIONS, null)).toBe(231)
    expect(keptSession([], 231)).toBeNull()
  })
})

describe('来财复盘：上一场、下一场', () => {
  it('上一场是更早的那一场，下一场是更晚的', () => {
    expect(neighbourSession(SESSIONS, 231, -1)).toBe(229)
    expect(neighbourSession(SESSIONS, 231, 1)).toBe(232)
  })

  it('最早的那一场没有上一场，最新的没有下一场', () => {
    expect(neighbourSession(SESSIONS, 86, -1)).toBeNull()
    expect(neighbourSession(SESSIONS, 232, 1)).toBeNull()
  })

  it('现在这一场不在列表里：两边都没有', () => {
    expect(neighbourSession(SESSIONS, 100, -1)).toBeNull()
    expect(neighbourSession(SESSIONS, null, 1)).toBeNull()
  })
})

describe('来财复盘：页面上的几句话', () => {
  const started = startedShort('2026-12-24T07:15:57')

  it('对局下拉里的一项：第几场、什么时候、多久、大怪几只', () => {
    expect(sessionOption(session(231), null)).toBe(`第 231 场 · ${started} · 1 小时 54 分钟 · 大怪 174 只`)
  })

  it('正在打的那一场后面注明', () => {
    expect(sessionOption(session(232, { bosses: 12, lastedS: 300 }), 232)).toBe(`第 232 场 · ${started} · 5 分钟 · 大怪 12 只（还在打）`)
    expect(sessionOption(session(231), 232)).not.toContain('还在打')
  })

  it('选着的是正在打的那一场：说明它只有一部分', () => {
    expect(liveNote(232, 232, 'one')).toBe('这一场还在打，只有已经判定的大怪')
    expect(liveNote(231, 232, 'one')).toBeNull()
    expect(liveNote(231, null, 'one')).toBeNull()
    expect(liveNote(null, null, 'one')).toBeNull()
  })

  it('看全部场次时：说明正在打的那一场不算', () => {
    expect(liveNote(231, 232, 'all')).toBe('正在打的第 232 场不算在全部场次里')
    expect(liveNote(232, null, 'all')).toBeNull()
  })

  it('两个范围、四档放大各有名字', () => {
    expect(SCOPES.map(scope => SCOPE_LABELS[scope])).toEqual(['这一场', '全部场次'])
    expect(ZOOM_KEYS.map(zoom => ZOOM_LABELS[zoom])).toEqual(['1×', '2×', '4×', '8×'])
    expect(ZOOM_KEYS.map(Number)).toEqual(ZOOMS)
  })
})

describe('来财复盘：记在浏览器里的', () => {
  it('没记过：不套规则，不放大', () => {
    expect(parseView(null)).toEqual(FIRST_VIEW)
    expect(parseView('')).toEqual(FIRST_VIEW)
    expect(FIRST_VIEW).toEqual({ planId: null, zoom: 1 })
  })

  it('记过的照原样读回', () => {
    expect(parseView(JSON.stringify({ planId: 'p-1', zoom: 4 }))).toEqual({ planId: 'p-1', zoom: 4 })
    expect(parseView(JSON.stringify({ planId: null, zoom: 8 }))).toEqual({ planId: null, zoom: 8 })
  })

  it('读不懂的各自回到缺省，另一样照旧', () => {
    expect(parseView('不是 JSON')).toEqual(FIRST_VIEW)
    expect(parseView('[1, 2]')).toEqual(FIRST_VIEW)
    expect(parseView('null')).toEqual(FIRST_VIEW)
    expect(parseView(JSON.stringify({ planId: 'p-1', zoom: 3 }))).toEqual({ planId: 'p-1', zoom: 1 })
    expect(parseView(JSON.stringify({ planId: 'p-1', zoom: '4' }))).toEqual({ planId: 'p-1', zoom: 1 })
    expect(parseView(JSON.stringify({ planId: 7, zoom: 2 }))).toEqual({ planId: null, zoom: 2 })
    expect(parseView(JSON.stringify({ planId: '有 空格', zoom: 2 }))).toEqual({ planId: null, zoom: 2 })
  })
})

describe('来财复盘：一个结果还认不认现在的方案', () => {
  it('不套规则是空串', () => {
    expect(planKey(null)).toBe('')
  })

  it('改名不算改了方案', () => {
    expect(planKey(plan('p-1', { name: '甲' }))).toBe(planKey(plan('p-1', { name: '乙' })))
  })

  it('别的都算：档、限制、规则', () => {
    const base = plan('p-1')
    const key = planKey(base)
    expect(planKey({ ...base, base: 100_000 })).not.toBe(key)
    expect(planKey({ ...base, bankroll: 0 })).not.toBe(key)
    expect(planKey({ ...base, stopLossWan: 3000 })).not.toBe(key)
    const ruled = { ...base, rules: [blankRule(base)] }
    expect(planKey(ruled)).not.toBe(key)
    expect(planKey({ ...ruled, rules: [{ ...ruled.rules[0], on: false }] })).not.toBe(planKey(ruled))
    // 另一个方案（id 不一样）内容一样也不算同一个：规则触发了几次是按它自己的规则记的
    expect(planKey(plan('p-2'))).not.toBe(key)
  })

  it('内容一样的两份是同一个串', () => {
    expect(planKey(plan('p-1'))).toBe(planKey({ ...plan('p-1') }))
  })

  it('打乱的结果：方案改过了、或者换了一场，就是改之前的', () => {
    const held = { result: { sessionId: 231 }, key: 'k1' }
    expect(shuffleStale(held, 'k1', 231)).toBe(false)
    expect(shuffleStale(held, 'k2', 231)).toBe(true)
    expect(shuffleStale(held, 'k1', 229)).toBe(true)
    expect(shuffleStale(held, 'k1', null)).toBe(true)
  })

  it('打乱全部场次的结果和现在选着哪一场无关', () => {
    const held = { result: { sessionId: null }, key: 'k1' }
    expect(shuffleStale(held, 'k1', 231)).toBe(false)
    expect(shuffleStale(held, 'k1', 229)).toBe(false)
    expect(shuffleStale(held, 'k2', 229)).toBe(true)
  })
})

describe('来财复盘：保存和删除方案', () => {
  const one = plan('p-1')
  const two = plan('p-2')

  it('已经有它：原地换掉，顺序不变', () => {
    const changed = { ...one, name: '改过的' }
    expect(withSaved([one, two], changed)).toEqual([changed, two])
  })

  it('新的：加在最后', () => {
    const three = plan('p-3')
    expect(withSaved([one, two], three)).toEqual([one, two, three])
    expect(withSaved([], one)).toEqual([one])
  })

  it('删除：去掉这一个，别的不动；没有它时原样', () => {
    expect(withoutPlan([one, two], 'p-1')).toEqual([two])
    expect(withoutPlan([one, two], 'p-9')).toEqual([one, two])
  })

  it('不动原来的数组', () => {
    const saved = [one, two]
    withSaved(saved, plan('p-3'))
    withSaved(saved, { ...one, name: '改过的' })
    withoutPlan(saved, 'p-1')
    expect(saved).toEqual([one, two])
  })
})
