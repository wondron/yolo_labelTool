import { describe, expect, it } from 'vitest'
import type { WhackBonus, WhackRecent } from '../../entities/whack'
import {
  ALL_RECENT, RECENT_SHOWN, classFilter, emptyNote, filterRows, isRecentFilter, kindFilter, missingClass, recentGroups,
  recentRows,
} from './recent'

function mole(id: number, slot: number, className: string | null, second: number): WhackRecent {
  return {
    id, sessionId: 3, slot, className, outcome: 'killed', effectRole: 'kill_self', result: 'killed', reason: null,
    clicks: 3, effectClass: '小怪打掉', at: `2026-12-11T10:00:${String(second).padStart(2, '0')}+08:00`,
    reward: null, rewardStake: null, payout: 2,
  }
}

function key(id: number, second: number, patch: Partial<WhackBonus> = {}): WhackBonus {
  return {
    id, sessionId: 3, className: '钥匙奖励', at: `2026-12-11T10:00:${String(second).padStart(2, '0')}+08:00`,
    stake: 100, reward: 5000, payout: 50, ...patch,
  }
}

// 两边都是最新的在前，和后端推来的一样
const RECENT = [mole(6, 2, '老鼠', 50), mole(5, -3, '狮子', 40), mole(4, 0, '小狗', 30), mole(3, -2, '白熊', 20),
  mole(2, 5, '老鼠', 10), mole(1, 1, null, 5)]
const BONUSES = [key(2, 45), key(1, 10)]

const ids = (rows: ReturnType<typeof recentRows>) => rows.map(row => row.key)

describe('最近判定', () => {
  it('puts the animals and the keys in one list, newest first', () => {
    // 同一秒的，动物在前
    expect(ids(recentRows(RECENT, BONUSES))).toEqual(['m6', 'b2', 'm5', 'm4', 'm3', 'm2', 'b1', 'm1'])
    expect(ids(recentRows([], BONUSES))).toEqual(['b2', 'b1'])
    expect(ids(recentRows([{ ...mole(9, 0, '老鼠', 1), id: null }], []))).toEqual(['m-0'])
  })

  it('narrows to a kind or a type', () => {
    const rows = recentRows(RECENT, BONUSES)
    expect(ids(filterRows(rows, ALL_RECENT))).toEqual(ids(rows))
    expect(ids(filterRows(rows, kindFilter('small')))).toEqual(['m6', 'm4', 'm2', 'm1'])  // 按它被记在哪：洞
    expect(ids(filterRows(rows, kindFilter('boss')))).toEqual(['m5', 'm3'])  // 大怪位置
    expect(ids(filterRows(rows, kindFilter('bonus')))).toEqual(['b2', 'b1'])
    expect(ids(filterRows(rows, classFilter('老鼠')))).toEqual(['m6', 'm2'])
    expect(ids(filterRows(rows, classFilter('钥匙奖励')))).toEqual(['b2', 'b1'])
    expect(ids(filterRows(rows, classFilter('龙龟')))).toEqual([])
    expect(ids(filterRows(rows, 'kind:dragon'))).toEqual(ids(rows))  // 认不得的：不筛选
  })

  it('shows the newest few unless narrowed, then all that the page keeps', () => {
    const many = Array.from({ length: 50 }, (_, index) => mole(100 - index, index % 2 ? -2 : 0, '老鼠', 59 - index))
    const rows = recentRows(many, [])
    expect(filterRows(rows, ALL_RECENT)).toHaveLength(RECENT_SHOWN)
    expect(filterRows(rows, classFilter('老鼠'))).toHaveLength(50)
    expect(filterRows(rows, kindFilter('boss'))).toHaveLength(25)
  })

  it('lists the types seen lately by kind, the key always among the bonuses', () => {
    expect(recentGroups(RECENT, [])).toEqual([
      { kind: 'small', classes: ['老鼠', '小狗'].sort((a, b) => a.localeCompare(b, 'zh-CN')) },
      { kind: 'boss', classes: ['白熊', '狮子'].sort((a, b) => a.localeCompare(b, 'zh-CN')) },
      { kind: 'bonus', classes: ['钥匙奖励'] },
    ])
    expect(recentGroups([], [])).toEqual([
      { kind: 'small', classes: [] }, { kind: 'boss', classes: [] }, { kind: 'bonus', classes: ['钥匙奖励'] },
    ])
    const groups = recentGroups(RECENT, BONUSES)
    expect(missingClass(classFilter('龙龟'), groups)).toBe('龙龟')
    expect(missingClass(classFilter('狮子'), groups)).toBeNull()
    expect(missingClass(kindFilter('boss'), groups)).toBeNull()
  })

  it('knows its filters and says when nothing matches', () => {
    for (const value of ['', 'kind:small', 'kind:boss', 'kind:bonus', 'class:老鼠']) expect(isRecentFilter(value)).toBe(true)
    for (const value of ['kind:', 'kind:dragon', 'class:', '老鼠', 'boss']) expect(isRecentFilter(value)).toBe(false)
    expect(emptyNote(kindFilter('bonus'))).toContain('最近没有钥匙奖励')
    expect(emptyNote(classFilter('钥匙奖励'))).toContain('最近没有钥匙奖励')
    expect(emptyNote(kindFilter('boss'))).toBe('最近没有判定过的大怪。')
    expect(emptyNote(classFilter('龙龟'))).toBe('最近没有「龙龟」。')
  })
})
