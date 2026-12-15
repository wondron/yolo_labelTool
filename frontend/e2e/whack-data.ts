import type { WhackDataResponseWire, WhackDataSessionRowWire } from '../src/shared/api'

const MB = 1024 ** 2

function row(id: number, startedAt: string, patch: Partial<WhackDataSessionRowWire>): WhackDataSessionRowWire {
  return {
    id, started_at: startedAt, ended_at: null, duration_s: 600, lasted_s: 600, purged_s: 0, device: 'phone',
    model: 'yolo26.onnx', frame_width: 1280, frame_height: 592, moles: 200, killed: 150, stolen: 20, escaped: 20,
    uncertain: 10, clicks: 1500, until: null, keyframes: 0, keyframe_bytes: 0, running: false, ...patch,
  }
}

/**
 * 「打地鼠数据」页的记录：正在点第 73 次（它没有关键帧，也选不了），第 68、27 次带着关键帧。
 * GET /api/whack/data 的样子，按 backend/app/schemas/whack.py 的 WhackDataResponse 写的。
 */
export function whackData(): WhackDataResponseWire {
  const sessions = [
    row(73, '2026-12-15T02:10:01-07:00', { running: true, moles: 40, clicks: 300 }),
    row(68, '2026-12-14T22:08:00-07:00', { ended_at: '2026-12-14T22:18:00-07:00', keyframes: 32, keyframe_bytes: Math.round(5.3 * MB) }),
    row(27, '2026-12-11T05:46:00-07:00', { ended_at: '2026-12-11T05:56:00-07:00', keyframes: 411, keyframe_bytes: 66 * MB }),
  ]
  return {
    ok: true, busy: 'tapping', sessions, trash: [], trash_bytes: 0,
    totals: {
      sessions: sessions.length, moles: sessions.reduce((sum, entry) => sum + entry.moles, 0),
      clicks: sessions.reduce((sum, entry) => sum + entry.clicks, 0),
      keyframes: sessions.reduce((sum, entry) => sum + entry.keyframes, 0),
      keyframe_bytes: sessions.reduce((sum, entry) => sum + entry.keyframe_bytes, 0), db_bytes: 51 * MB,
      first_at: '2026-12-11T05:46:00-07:00', last_at: '2026-12-15T02:20:00-07:00',
    },
  }
}
