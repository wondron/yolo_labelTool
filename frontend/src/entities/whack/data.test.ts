import { describe, expect, it } from 'vitest'
import type { WhackDataResponseWire, WhackDataSessionRowWire, WhackTrashEntryWire } from '../../shared/api'
import {
  toSelectionBody, toWhackData, toWhackDataChange, toWhackDataPreview, toWhackKeyframesChange, toWhackTrashEntry,
  toWhackUncertainImport,
} from './data'

function session(patch: Partial<WhackDataSessionRowWire> = {}): WhackDataSessionRowWire {
  return {
    id: 14, started_at: '2026-12-08T11:52:03+08:00', ended_at: '2026-12-08T12:05:10+08:00', duration_s: 787.2,
    lasted_s: 787.2, purged_s: 180, device: 'SM G973F', model: 'yolo26.onnx', frame_width: 1280, frame_height: 592,
    moles: 300, killed: 190, stolen: 40, escaped: 60, uncertain: 10, clicks: 2100,
    until: '2026-12-08T12:05:10+08:00', keyframes: 900, keyframe_bytes: 152_000_000, running: false, ...patch,
  }
}

function entry(patch: Partial<WhackTrashEntryWire> = {}): WhackTrashEntryWire {
  return {
    name: '20261208-130501', created_at: '2026-12-08T13:05:01+08:00', scope: 'range',
    start: '2026-12-08T12:00:00+08:00', end: '2026-12-08T12:03:00+08:00', session_ids: [14], whole_session_ids: [],
    moles: 70, clicks: 480, keyframes: 210, bytes: 35_400_000, first_at: '2026-12-08T12:00:02+08:00',
    last_at: '2026-12-08T12:02:58+08:00', left_behind: 0, problem: null, ...patch,
  }
}

function data(patch: Partial<WhackDataResponseWire> = {}): WhackDataResponseWire {
  return {
    ok: true, busy: null,
    totals: { sessions: 1, moles: 300, clicks: 2100, keyframes: 900, keyframe_bytes: 152_000_000, db_bytes: 409_600,
      first_at: '2026-12-08T11:52:03+08:00', last_at: '2026-12-08T12:05:10+08:00' },
    sessions: [session()], trash: [entry()], trash_bytes: 35_400_000, ...patch,
  }
}

describe('数据管理', () => {
  it('maps the records and the trash', () => {
    const mapped = toWhackData(data())!
    expect(mapped.busy).toBeNull()
    expect(mapped.totals).toEqual({
      sessions: 1, moles: 300, clicks: 2100, keyframes: 900, keyframeBytes: 152_000_000, dbBytes: 409_600,
      firstAt: '2026-12-08T11:52:03+08:00', lastAt: '2026-12-08T12:05:10+08:00',
    })
    const [row] = mapped.sessions
    expect([row.id, row.moles, row.lastedS, row.purgedS, row.until, row.keyframes, row.keyframeBytes, row.running])
      .toEqual([14, 300, 787.2, 180, '2026-12-08T12:05:10+08:00', 900, 152_000_000, false])
    expect(mapped.trash[0]).toEqual({
      name: '20261208-130501', createdAt: '2026-12-08T13:05:01+08:00', scope: 'range',
      start: '2026-12-08T12:00:00+08:00', end: '2026-12-08T12:03:00+08:00', sessionIds: [14], wholeSessionIds: [],
      moles: 70, clicks: 480, keyframes: 210, bytes: 35_400_000, firstAt: '2026-12-08T12:00:02+08:00',
      lastAt: '2026-12-08T12:02:58+08:00', leftBehind: 0, problem: null,
    })
    expect(mapped.trashBytes).toBe(35_400_000)
    expect(toWhackData(data({ busy: 'tapping', sessions: [session({ running: true })] }))!.busy).toBe('tapping')
  })

  it('rejects what is not the contract', () => {
    expect(toWhackData(null)).toBeNull()
    expect(toWhackData(data({ busy: 'sleeping' as never }))).toBeNull()
    expect(toWhackData({ ...data(), totals: undefined })).toBeNull()
    expect(toWhackData(data({ sessions: [session({ keyframes: -1 })] }))).toBeNull()
    expect(toWhackData(data({ sessions: [{ ...session(), running: 'no' as never }] }))).toBeNull()
    expect(toWhackData(data({ trash: [entry({ scope: 'week' as never })] }))).toBeNull()
    expect(toWhackData(data({ trash: [entry({ session_ids: ['14'] as never })] }))).toBeNull()
    expect(toWhackData(data({ trash_bytes: 1.5 }))).toBeNull()
  })

  it('reads an entry nobody can read, and one from somewhere else', () => {
    const broken = toWhackTrashEntry(entry({
      scope: 'unknown', start: null, end: null, session_ids: [], moles: 0, clicks: 0, keyframes: 0,
      first_at: null, last_at: null, problem: '读不出这一条里的记录（数据库损坏或打不开）：只能彻底删除',
    }))!
    expect([broken.scope, broken.sessionIds, broken.firstAt, broken.problem])
      .toEqual(['unknown', [], null, '读不出这一条里的记录（数据库损坏或打不开）：只能彻底删除'])
    expect(toWhackTrashEntry(entry({ left_behind: 3 }))!.leftBehind).toBe(3)
  })

  it('maps the records after a change', () => {
    const taken = toWhackDataChange({ ...data(), entry: entry(), discarded: 0 })!
    expect([taken.entry?.name, taken.discarded, taken.sessions.length]).toEqual(['20261208-130501', 0, 1])
    const emptied = toWhackDataChange({ ...data({ trash: [], trash_bytes: 0 }), entry: null, discarded: 2 })!
    expect([emptied.entry, emptied.discarded, emptied.trash]).toEqual([null, 2, []])
    expect(toWhackDataChange({ ...data(), entry: { name: 'x' }, discarded: 0 })).toBeNull()
    expect(toWhackDataChange({ ...data({ sessions: undefined as never }), entry: null, discarded: 0 })).toBeNull()
  })

  it('只删关键帧以后：记录和删了多少', () => {
    const after = data({ sessions: [session({ keyframes: 0, keyframe_bytes: 0 })] })
    const done = toWhackKeyframesChange({
      ...after, deleted: { session_ids: [14], moles: 280, keyframes: 900, bytes: 152_000_000, left_behind: 2 },
    })!
    expect(done.deleted).toEqual({ sessionIds: [14], moles: 280, keyframes: 900, bytes: 152_000_000, leftBehind: 2 })
    expect([done.sessions[0].keyframes, done.sessions[0].moles, done.trash.length]).toEqual([0, 300, 1])
    // 不合约定的都不认
    const deleted = { session_ids: [14], moles: 280, keyframes: 900, bytes: 152_000_000, left_behind: 0 }
    expect(toWhackKeyframesChange(after)).toBeNull()
    expect(toWhackKeyframesChange({ ...after, deleted: { ...deleted, left_behind: undefined } })).toBeNull()
    expect(toWhackKeyframesChange({ ...after, deleted: { ...deleted, bytes: -1 } })).toBeNull()
    expect(toWhackKeyframesChange({ ...after, deleted: { ...deleted, session_ids: ['14'] } })).toBeNull()
    expect(toWhackKeyframesChange({ ...data({ totals: undefined as never }), deleted })).toBeNull()
  })

  it('maps what a selection would take out', () => {
    const preview = toWhackDataPreview({
      ok: true, sessions: 2, whole_sessions: 1, moles: 370, clicks: 2580, keyframes: 1110, seconds: 967.2,
      parts: [
        { session_id: 14, started_at: '2026-12-08T11:52:03+08:00', whole: false, moles: 70, clicks: 480, keyframes: 210, seconds: 180 },
        { session_id: 15, started_at: '2026-12-08T12:10:00+08:00', whole: true, moles: 300, clicks: 2100, keyframes: 900, seconds: 787.2 },
      ],
    })!
    expect([preview.sessions, preview.wholeSessions, preview.moles, preview.clicks, preview.keyframes, preview.seconds])
      .toEqual([2, 1, 370, 2580, 1110, 967.2])
    expect(preview.parts[0]).toEqual({
      sessionId: 14, startedAt: '2026-12-08T11:52:03+08:00', whole: false, moles: 70, clicks: 480, keyframes: 210, seconds: 180,
    })
    expect(toWhackDataPreview({ ok: true, sessions: 0, whole_sessions: 0, moles: 0, clicks: 0, keyframes: 0, seconds: 0, parts: [] })!.parts)
      .toEqual([])
    expect(toWhackDataPreview({ ok: true, sessions: 1, whole_sessions: 0, moles: 1, clicks: 1, keyframes: 0, seconds: 1,
      parts: [{ session_id: 14, started_at: 'x', whole: 1, moles: 1, clicks: 1, keyframes: 0, seconds: 1 }] })).toBeNull()
  })

  it('writes a selection as the backend reads it', () => {
    expect(toSelectionBody({ scope: 'sessions', sessionIds: [14, 15] })).toEqual({ scope: 'sessions', session_ids: [14, 15] })
    expect(toSelectionBody({ scope: 'all' })).toEqual({ scope: 'all' })
    expect(toSelectionBody({ scope: 'range', start: '2026-12-08T12:00:00', end: '2026-12-08T12:03:00' }))
      .toEqual({ scope: 'range', start: '2026-12-08T12:00:00', end: '2026-12-08T12:03:00' })
    // A side left open is simply not sent
    expect(toSelectionBody({ scope: 'range', start: null, end: '2026-12-08T12:03:00' }))
      .toEqual({ scope: 'range', end: '2026-12-08T12:03:00' })
    expect(toSelectionBody({ scope: 'range', start: '2026-12-08T12:00', end: '' })).toEqual({ scope: 'range', start: '2026-12-08T12:00' })
  })
})

describe('不确定的画面', () => {
  it('reads what went in and why the rest did not', () => {
    expect(toWhackUncertainImport({
      ok: true, videos: 3, added: 120, existing: 40, before_start: 5, missing: 1, other_size: 0, other_reason: 77,
    })).toEqual({ videos: 3, added: 120, existing: 40, beforeStart: 5, missing: 1, otherSize: 0, otherReason: 77 })
  })

  it('没给的那几样当 0', () => {
    expect(toWhackUncertainImport({ ok: true, videos: 1, added: 2, existing: 0 }))
      .toEqual({ videos: 1, added: 2, existing: 0, beforeStart: 0, missing: 0, otherSize: 0, otherReason: 0 })
  })

  it('rejects a body that is not the contract', () => {
    expect(toWhackUncertainImport({ ok: true, videos: 3, existing: 0 })).toBeNull()
    expect(toWhackUncertainImport({ ok: true, videos: -1, added: 0, existing: 0 })).toBeNull()
    expect(toWhackUncertainImport(null)).toBeNull()
  })
})
