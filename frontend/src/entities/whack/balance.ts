import type { WhackBalancePointWire, WhackBalanceResponseWire, WhackBalanceSourceWire } from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * 一次点击的余额曲线（后端 app/services/whack/store.py 的 balance_curve）：余额是画面左下角读到的金币数，
 * 小怪、大怪、钥匙的输赢都在里面。
 */

/** samples：点击进行中存下的余额（变了才存，每秒最多一笔）；clicks：旧记录，用每一下点击前读到的余额。 */
export type WhackBalanceSource = WhackBalanceSourceWire

const SOURCES: readonly WhackBalanceSource[] = ['samples', 'clicks']

export interface WhackBalancePoint {
  /** 这一次开始后的秒数。 */
  t: number
  /** 那一刻读到的余额：一直保持到下一个点。 */
  balance: number
}

export interface WhackBalanceCurve {
  sessionId: number
  startedAt: string
  /** 还在进行（或者后端在它进行中停了）时为 null。 */
  endedAt: string | null
  /** 这一次持续了多少秒；还在进行时到最后一条记录或最后一笔余额为止。 */
  durationS: number
  source: WhackBalanceSource
  /** 余额变了多少次；points 最多约 800 个，更多时后端按时间抽稀（每段留头、尾、最低、最高）。 */
  samples: number
  /** 读到的第一笔余额（本金）；一笔都没读到时为 null，end、low、high 也是。 */
  start: number | null
  end: number | null
  low: number | null
  high: number | null
  /** 按时间排。 */
  points: readonly WhackBalancePoint[]
}

function toPoint(value: unknown): WhackBalancePoint | null {
  const body = untrusted<WhackBalancePointWire>(value)
  const t = asFiniteNumber(body?.t)
  const balance = asCount(body?.balance)
  if (t === null || t < 0 || balance === null) return null
  return { t, balance }
}

/** 不是后端给的那种内容时为 null：点要按时间排；有点的话第一笔、最后一笔、最低、最高都要有，而且对得上。 */
export function toWhackBalance(value: unknown): WhackBalanceCurve | null {
  const body = untrusted<WhackBalanceResponseWire>(value)
  const sessionId = asCount(body?.session_id)
  const startedAt = asText(body?.started_at)
  const durationS = asFiniteNumber(body?.duration_s)
  const source = asOneOf(body?.source, SOURCES)
  const samples = asCount(body?.samples)
  if (
    !body || sessionId === null || !startedAt || durationS === null || durationS < 0 || !source || samples === null
    || !Array.isArray(body.points)
  ) {
    return null
  }
  const points: WhackBalancePoint[] = []
  for (const entry of body.points as unknown[]) {
    const point = toPoint(entry)
    if (point === null || (points.length > 0 && point.t < points[points.length - 1].t)) return null
    points.push(point)
  }
  const start = asCount(body.start)
  const end = asCount(body.end)
  const low = asCount(body.low)
  const high = asCount(body.high)
  if (points.length > 0) {
    if (start === null || end === null || low === null || high === null || low > high) return null
    // 抽稀留着每段的最低和最高：图上的点不会比这两个数更低、更高
    if (points.some(point => point.balance < low || point.balance > high)) return null
  }
  return {
    sessionId, startedAt, endedAt: asText(body.ended_at), durationS, source, samples, points,
    start: points.length > 0 ? start : null,
    end: points.length > 0 ? end : null,
    low: points.length > 0 ? low : null,
    high: points.length > 0 ? high : null,
  }
}

/** 最后一笔比第一笔多（负数：少）了多少金币；没读到余额时为 null。 */
export function balanceGain(curve: WhackBalanceCurve): number | null {
  return curve.start === null || curve.end === null ? null : curve.end - curve.start
}
