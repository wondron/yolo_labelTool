import type { WhackGainRowWire, WhackGainsResponseWire } from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'
import type { WhackBalanceSource } from './balance'
import { listOf } from './model'

/**
 * 每一次点击的盈亏（后端 app/services/whack/store.py 的 gains）：它的本金（读到的第一笔余额）和最后一笔，
 * 和那一次余额曲线的第一笔、最后一笔是同一个数。两次之间余额的变化（充值、转出、在别处玩）不在任何一次里。
 */

const SOURCES: readonly WhackBalanceSource[] = ['samples', 'clicks']

export interface WhackGainRow {
  sessionId: number
  startedAt: string
  /** 还在进行（或者后端在它进行中停了）时为 null。 */
  endedAt: string | null
  /** 这一次持续了多少秒：到结束为止；没结束的到最后一条记录或最后一笔余额为止。 */
  lastedS: number
  /** 其中已在「数据管理」里清理掉的秒数：不再算点了多久。 */
  purgedS: number
  /** samples：点击进行中存下的余额；clicks：旧记录，用每一下点击前读到的余额。 */
  source: WhackBalanceSource
  /** 本金；一笔余额都没读到时为 null，end 也是。 */
  start: number | null
  /** 最后一笔；还在进行的那一次是最近存下的一笔。 */
  end: number | null
}

/** 不是后端给的那种内容时为 null：本金和最后一笔要么都有，要么都没有。 */
export function toWhackGainRow(value: unknown): WhackGainRow | null {
  const body = untrusted<WhackGainRowWire>(value)
  const sessionId = asCount(body?.session_id)
  const startedAt = asText(body?.started_at)
  const lastedS = asFiniteNumber(body?.lasted_s)
  const source = asOneOf(body?.source, SOURCES)
  if (!body || sessionId === null || !startedAt || lastedS === null || lastedS < 0 || !source) return null
  const start = asCount(body.start)
  const end = asCount(body.end)
  if ((body.start ?? null) !== start || (body.end ?? null) !== end || (start === null) !== (end === null)) return null
  const purgedS = asFiniteNumber(body.purged_s) ?? 0
  return {
    sessionId, startedAt, lastedS, source, start, end,
    endedAt: asText(body.ended_at),
    // 清理掉的不会比这一次还长
    purgedS: Math.min(Math.max(0, purgedS), lastedS),
  }
}

export function toWhackGains(value: unknown): WhackGainRow[] | null {
  const body = untrusted<WhackGainsResponseWire>(value)
  return listOf(body?.sessions, toWhackGainRow)
}

/** 这一次最后一笔比本金多（负数：少）了多少金币；没读到余额时为 null。 */
export function gainOf(row: WhackGainRow): number | null {
  return row.start === null || row.end === null ? null : row.end - row.start
}

/** 这一次算点了多少秒：在「数据管理」里清理掉的那一段不算。 */
export function gainSeconds(row: WhackGainRow): number {
  return Math.max(0, row.lastedS - row.purgedS)
}
