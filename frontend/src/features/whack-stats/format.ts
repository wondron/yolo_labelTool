import type { WhackSessionRow } from '../../entities/whack'

/** 21,198 */
export function count(value: number): string {
  return value.toLocaleString('zh-CN')
}

/** 2, 2.5, 13.3; — when there is nothing. */
export function decimal(value: number | null, digits = 1): string {
  if (value === null || !Number.isFinite(value)) return '—'
  return Number.isInteger(value) ? String(value) : value.toFixed(digits)
}

/** 「倍数」的样式：大怪的醒目一些，没有的「—」淡一些。 */
export function payoutTone(entry: { slot: number; payout: number | null }): string {
  if (entry.payout === null) return 'ws-payout ws-payout-none'
  return entry.slot < 0 ? 'ws-payout ws-payout-boss' : 'ws-payout'
}

/** A whole percent; a share under 1% that is not nothing reads 「<1%」, never a misleading 0%. */
export function sharePercent(share: number): string {
  if (share > 0 && share < 0.005) return '<1%'
  return `${Math.round(share * 100)}%`
}

/** A wait as a number and its unit: 276 毫秒; 1.2 秒 from a second on. */
export function delayParts(ms: number): { value: string; unit: string } {
  return ms < 1000 ? { value: String(Math.round(ms)), unit: '毫秒' } : { value: (ms / 1000).toFixed(1), unit: '秒' }
}

export function delayText(ms: number): string {
  const { value, unit } = delayParts(ms)
  return `${value} ${unit}`
}

/** 45 秒, 7 分钟, 1 小时 14 分钟. */
export function durationText(seconds: number): string {
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} 秒`
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest > 0 ? `${hours} 小时 ${rest} 分钟` : `${hours} 小时`
}

/** 12/7 11:52, local time; the text as given when it is not a date. */
function startedText(session: WhackSessionRow): string {
  const started = new Date(session.startedAt)
  if (Number.isNaN(started.getTime())) return session.startedAt
  const minutes = String(started.getMinutes()).padStart(2, '0')
  return `${started.getMonth() + 1}/${started.getDate()} ${String(started.getHours()).padStart(2, '0')}:${minutes}`
}

/** How long tapping counts in a session: what was taken out of it since (数据管理) is not in it. */
export function countedSeconds(session: WhackSessionRow): number | null {
  return session.durationS === null ? null : Math.max(0, session.durationS - session.purgedS)
}

/** An option of the session picker: when, how long and how many. */
export function sessionLabel(session: WhackSessionRow): string {
  const counted = countedSeconds(session)
  const length = counted !== null ? durationText(counted) : '进行中'
  return `第 ${session.id} 次 · ${startedText(session)} · ${length} · ${count(session.moles)} 只`
}

/** Under the overview's figures while one session is picked. */
export function sessionNote(session: WhackSessionRow): string {
  const counted = countedSeconds(session)
  const length = counted !== null ? `点了 ${durationText(counted)}` : '还在进行'
  const purged = session.purgedS >= 1 ? `（另有 ${durationText(session.purgedS)}的记录已清理，不计入）` : ''
  return `第 ${session.id} 次：${startedText(session)} 开始，${length}${purged}`
}
