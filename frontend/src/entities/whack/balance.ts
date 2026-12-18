import type {
  WhackBalancePointWire, WhackBalanceResponseWire, WhackBalanceSourceWire, WhackStakeLevelWire, WhackStakeRunWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * 一次点击的余额曲线（后端 app/services/whack/store.py 的 balance_curve）：余额是画面左下角读到的金币数，
 * 小怪、大怪、钥匙的输赢都在里面。曲线下面是点击时的倍率：每一下点击时游戏里显示的那一档。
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
  /** 点击时的倍率，按时间排；这一次没有点击（或者后端不给倍率）时为空。 */
  stakes: readonly WhackStakeRun[]
  /** 倍率一共换了多少段；stakes 比它少时是后端按时间并过的（每格算作点得最多的那一档）。 */
  stakeRuns: number
  /** 每一档一共点了几下，从低到高；没读到倍率的那些下不在里面。 */
  stakeLevels: readonly WhackStakeLevel[]
}

/** 连着用同一档倍率点的一段：从第一下起，保持到下一段开始。 */
export interface WhackStakeRun {
  /** 这一段的第一下在这一次开始后的第几秒。 */
  t: number
  /** 倍率；这一段的点击没读到倍率时为 null。 */
  stake: number | null
  /** 这一段点了几下。 */
  taps: number
}

export interface WhackStakeLevel {
  stake: number
  taps: number
}

function toPoint(value: unknown): WhackBalancePoint | null {
  const body = untrusted<WhackBalancePointWire>(value)
  const t = asFiniteNumber(body?.t)
  const balance = asCount(body?.balance)
  if (t === null || t < 0 || balance === null) return null
  return { t, balance }
}

/** 倍率的段：按时间排，每段至少点了一下，倍率要么没读到（null）要么大于 0。不是这样时为 null。 */
function toStakeRuns(value: unknown): WhackStakeRun[] | null {
  if (!Array.isArray(value)) return null
  const runs: WhackStakeRun[] = []
  for (const entry of value as unknown[]) {
    const body = untrusted<WhackStakeRunWire>(entry)
    const t = asFiniteNumber(body?.t)
    const taps = asCount(body?.taps)
    const stake = body?.stake === null ? null : asCount(body?.stake)
    if (!body || t === null || t < 0 || taps === null || taps < 1) return null
    if (body.stake !== null && (stake === null || stake < 1)) return null
    if (runs.length > 0 && t < runs[runs.length - 1].t) return null
    runs.push({ t, stake, taps })
  }
  return runs
}

/** 每一档点了几下：从低到高，一档一行。不是这样时为 null。 */
function toStakeLevels(value: unknown): WhackStakeLevel[] | null {
  if (!Array.isArray(value)) return null
  const levels: WhackStakeLevel[] = []
  for (const entry of value as unknown[]) {
    const body = untrusted<WhackStakeLevelWire>(entry)
    const stake = asCount(body?.stake)
    const taps = asCount(body?.taps)
    if (stake === null || stake < 1 || taps === null || taps < 1) return null
    if (levels.length > 0 && stake <= levels[levels.length - 1].stake) return null
    levels.push({ stake, taps })
  }
  return levels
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
  // 倍率是后来加的：还没给它的后端当作这一次没有倍率
  const stakes = body.stakes === undefined ? [] : toStakeRuns(body.stakes)
  const stakeLevels = body.stake_levels === undefined ? [] : toStakeLevels(body.stake_levels)
  const stakeRuns = body.stake_runs === undefined ? stakes?.length ?? null : asCount(body.stake_runs)
  if (stakes === null || stakeLevels === null || stakeRuns === null || stakeRuns < stakes.length) return null
  return {
    sessionId, startedAt, endedAt: asText(body.ended_at), durationS, source, samples, points, stakes, stakeRuns,
    stakeLevels,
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
