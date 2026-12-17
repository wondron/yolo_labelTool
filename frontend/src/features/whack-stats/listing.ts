import type { WhackEvent, WhackEventsPage, WhackEventsQuery } from '../../entities/whack'

/** 「每一只」一开始列几只，「再看」一次多列几只。 */
export const PAGE = 50
/** 接口一次最多给这么多只（/api/whack/events 的 limit 上限）。 */
export const MOST = 500

/** 「每一只」列着的那些。 */
export interface Listing {
  /** 读它们时的筛选（类型、大类、结果、场次和时间段）写成的字符串；null：还没读过 */
  key: string | null
  /** 最新判定的在前 */
  events: readonly WhackEvent[]
  /** 「再看」从这只往下接着读；null：已经列到底了 */
  nextBeforeId: number | null
  /** 点过「再看」：刷新时已经列出来的都留着；没点过时刷新只列最新的一页 */
  more: boolean
}

export const NOT_READ: Listing = { key: null, events: [], nextBeforeId: null, more: false }

export type ReadEvents = (query: WhackEventsQuery, signal?: AbortSignal) => Promise<WhackEventsPage>

/**
 * 从最新的一只读起，先读一页。downTo 不是 null 时接着往下读，读到 id 不大于它的那只（或者读到底）为止，这样读回来的
 * 和原来列着的接得上，中间不会空一段。返回读到的全部（最新的在前），nextBeforeId 是接着往下读从哪只读起。
 */
export async function readTop(read: ReadEvents, query: WhackEventsQuery, downTo: number | null,
  signal?: AbortSignal): Promise<WhackEventsPage> {
  const events: WhackEvent[] = []
  let beforeId: number | null = null
  for (;;) {
    const page: WhackEventsPage = await read({ ...query, beforeId, limit: beforeId === null ? PAGE : MOST }, signal)
    events.push(...page.events)
    const last = page.events.at(-1)
    const next = page.nextBeforeId
    // 下一页总在这一页下面；给的不是这样时不再往下读，免得一直读同一页
    if (downTo === null || last === undefined || last.id <= downTo || next === null
      || (beforeId !== null && next >= beforeId)) {
      return { events, nextBeforeId: next }
    }
    beforeId = next
  }
}

/**
 * 刷新时读回来的最上面一段（readTop 读的）放进列表。没点过「再看」：就列这一段。点过：新判定的接在最上面，读回来的这一段
 * 换成新读的（大怪的倍数是结算以后才补上的），往下原来列着的照旧。读回来的和原来最新的那只接不上时（发请求时还没点
 * 「再看」，这期间又多了一页以上）先不动，等下一次刷新。
 * 刷新不会两个同时在路上（新的一次开始时上一次就不要了），所以读回来的不会比列着的旧；id 是判定时依次给的，新判定的
 * 只会在最上面。
 */
export function refreshed(current: Listing, top: WhackEventsPage): Listing {
  const last = top.events.at(-1)
  // 一只也没有了，或者读到了底：读回来的就是全部
  if (!current.more || last === undefined || top.nextBeforeId === null) {
    return { ...current, events: top.events, nextBeforeId: top.nextBeforeId }
  }
  const newest = current.events[0]
  if (newest !== undefined && last.id > newest.id) return current
  const older = current.events.filter(event => event.id < last.id)
  return {
    ...current,
    events: [...top.events, ...older],
    nextBeforeId: older.length > 0 ? current.nextBeforeId : top.nextBeforeId,
  }
}

/** 「再看」读到的更早的那些接在最下面（已经列着的不重复列）。 */
export function withOlder(current: Listing, page: WhackEventsPage): Listing {
  const oldest = current.events.at(-1)?.id ?? Number.POSITIVE_INFINITY
  return {
    ...current,
    events: [...current.events, ...page.events.filter(event => event.id < oldest)],
    nextBeforeId: page.nextBeforeId,
    more: true,
  }
}
