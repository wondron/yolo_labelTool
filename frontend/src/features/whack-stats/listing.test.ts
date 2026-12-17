import { describe, expect, it } from 'vitest'
import type { WhackEvent, WhackEventsPage, WhackEventsQuery } from '../../entities/whack'
import { MOST, NOT_READ, PAGE, readTop, refreshed, withOlder, type Listing } from './listing'

function mole(id: number, over: Partial<WhackEvent> = {}): WhackEvent {
  return {
    id, sessionId: 1, slot: 3, className: '老鼠', voteShare: 1, votes: [], frames: 10, outcome: 'killed',
    result: 'killed', reason: null, effectClass: null, effectRole: 'kill_self', clicks: 3,
    createdAt: '2026-12-16T10:00:00+08:00', confirmMs: null, firstClickMs: null, lastClickMs: null, lastSeenMs: null,
    vanishMs: null, effectMs: null, decidedMs: null, keyframes: { appear: null, last: null, effect: null },
    reward: null, rewardStake: null, payout: null, ...over,
  }
}

/** from、from − 1 … to：最新的在前。 */
function range(from: number, to: number): number[] {
  return Array.from({ length: from - to + 1 }, (_, index) => from - index)
}

const idsOf = (events: readonly WhackEvent[]) => events.map(event => event.id)

/** 和真后端一样翻页的记录：id 从大到小，before_id 只要更小的，满一页时 nextBeforeId 是这一页最后一只。 */
class Records {
  readonly ids: number[]
  readonly asked: { beforeId: number | null; limit: number }[] = []
  /** 记下以后又改过的（大怪结算以后补上倍数）。 */
  readonly changed = new Map<number, Partial<WhackEvent>>()

  constructor(ids: number[]) {
    this.ids = ids
  }

  readonly read = async (query: WhackEventsQuery): Promise<WhackEventsPage> =>
    this.page(query.beforeId ?? null, query.limit ?? 50)

  page(beforeId: number | null, limit: number): WhackEventsPage {
    this.asked.push({ beforeId, limit })
    const rows = [...this.ids].sort((a, b) => b - a).filter(id => beforeId === null || id < beforeId).slice(0, limit)
    return {
      events: rows.map(id => mole(id, this.changed.get(id))),
      nextBeforeId: rows.length === limit ? rows[rows.length - 1] : null,
    }
  }

  /** 页面上一开始列的那一页。 */
  first(): Listing {
    return { key: 'k', ...this.page(null, PAGE), more: false }
  }

  /** 又判定了这几只。 */
  add(...ids: number[]): void {
    this.ids.push(...ids)
  }
}

const QUERY: WhackEventsQuery = { sessionId: null, kind: 'small' }

describe('readTop', () => {
  it('没点过「再看」时只读最新的一页', async () => {
    const records = new Records(range(300, 1))
    const top = await readTop(records.read, QUERY, null)
    expect(idsOf(top.events)).toEqual(range(300, 251))
    expect(top.nextBeforeId).toBe(251)
    expect(records.asked).toEqual([{ beforeId: null, limit: PAGE }])
  })

  it('新判定的不到一页：读一页就和原来最新的那只接上了', async () => {
    const records = new Records(range(300, 1))
    const top = await readTop(records.read, QUERY, 290)
    expect(idsOf(top.events)).toEqual(range(300, 251))
    expect(records.asked).toHaveLength(1)
  })

  it('新判定的多于一页：接着往下读（一次读 MOST 只），读到原来最新的那只为止', async () => {
    const records = new Records(range(1200, 1))
    const top = await readTop(records.read, QUERY, 700)
    expect(records.asked).toEqual([{ beforeId: null, limit: PAGE }, { beforeId: 1151, limit: MOST }])
    expect(idsOf(top.events)).toEqual(range(1200, 651))
    expect(top.nextBeforeId).toBe(651)

    // 读了两次还没接上：接着读
    const deeper = new Records(range(1200, 1))
    const all = await readTop(deeper.read, QUERY, 600)
    expect(deeper.asked.map(ask => ask.beforeId)).toEqual([null, 1151, 651])
    expect(idsOf(all.events)).toEqual(range(1200, 151))
    expect(all.nextBeforeId).toBe(151)
  })

  it('读到底就停', async () => {
    const records = new Records(range(120, 1))
    const top = await readTop(records.read, QUERY, 0)
    expect(idsOf(top.events)).toEqual(range(120, 1))
    expect(top.nextBeforeId).toBeNull()
    expect(records.asked).toHaveLength(2)
  })

  it('接口给的下一页不往下走时不再读，不会一直读同一页', async () => {
    const stuck: WhackEventsPage = { events: [mole(100), mole(90)], nextBeforeId: 95 }
    let asked = 0
    const top = await readTop(async () => { asked += 1; return stuck }, QUERY, 10)
    expect(asked).toBe(2)
    expect(idsOf(top.events)).toEqual([100, 90, 100, 90])
  })
})

describe('refreshed', () => {
  it('没点过「再看」：刷新后照旧只列最新的一页', () => {
    const records = new Records(range(300, 1))
    const shown = records.first()
    records.add(301, 302)
    const next = refreshed(shown, records.page(null, PAGE))
    expect(idsOf(next.events)).toEqual(range(302, 253))
    expect(next.nextBeforeId).toBe(253)
    expect(next.more).toBe(false)
  })

  it('点过「再看」：已经列出来的都留着，新判定的接在最上面，「再看」接着从原来最下面那只往下读', () => {
    const records = new Records(range(300, 1))
    const shown = withOlder({ ...records.first(), more: true }, records.page(251, PAGE))
    expect(idsOf(shown.events)).toEqual(range(300, 201))
    records.add(301, 302)
    // 最上面这些重读一遍：大怪结算以后补上的倍数要换上
    records.changed.set(299, { payout: 12 })
    const next = refreshed(shown, records.page(null, PAGE))
    expect(idsOf(next.events)).toEqual(range(302, 201))
    expect(next.events.find(event => event.id === 299)?.payout).toBe(12)
    expect(next.nextBeforeId).toBe(201)
    expect(next.more).toBe(true)
    expect(idsOf(withOlder(next, records.page(next.nextBeforeId, PAGE)).events)).toEqual(range(302, 151))
  })

  it('点过「再看」、没有新判定的：读回来的就是原来那些，下一页照旧从最后一只往下', () => {
    const records = new Records(range(300, 1))
    const shown: Listing = { ...records.first(), more: true }
    const next = refreshed(shown, records.page(null, PAGE))
    expect(idsOf(next.events)).toEqual(range(300, 251))
    expect(next.nextBeforeId).toBe(251)
  })

  it('点过「再看」、已经列到底：新判定的接在最上面，下面照旧列到底', () => {
    const records = new Records(range(60, 1))
    const shown = withOlder({ ...records.first(), more: true }, records.page(11, PAGE))
    expect(idsOf(shown.events)).toEqual(range(60, 1))
    expect(shown.nextBeforeId).toBeNull()
    records.add(61)
    const next = refreshed(shown, records.page(null, PAGE))
    expect(idsOf(next.events)).toEqual(range(61, 1))
    expect(next.nextBeforeId).toBeNull()
  })

  it('读到了底：原来列着、现在已经不在了的不再列', () => {
    const shown: Listing = { key: 'k', events: range(100, 41).map(id => mole(id)), nextBeforeId: 41, more: true }
    const next = refreshed(shown, { events: range(100, 71).map(id => mole(id)), nextBeforeId: null })
    expect(idsOf(next.events)).toEqual(range(100, 71))
    expect(next.nextBeforeId).toBeNull()
  })

  it('一只也没有了：列表空了', () => {
    const shown: Listing = { key: 'k', events: range(100, 41).map(id => mole(id)), nextBeforeId: 41, more: true }
    expect(refreshed(shown, { events: [], nextBeforeId: null })).toEqual({ ...shown, events: [], nextBeforeId: null })
  })

  it('读回来的和原来最新的那只接不上：先不动，等下一次刷新', () => {
    const records = new Records(range(300, 1))
    const shown = withOlder({ ...records.first(), more: true }, records.page(251, PAGE))
    records.add(...range(400, 301))
    // 只读了一页（发请求时还没点「再看」）：400–351，和原来最新的 300 之间空着 350–301
    expect(refreshed(shown, records.page(null, PAGE))).toBe(shown)
  })
})

describe('withOlder', () => {
  it('接在最下面，已经列着的不重复列', () => {
    const shown: Listing = { key: 'k', events: range(100, 51).map(id => mole(id)), nextBeforeId: 51, more: false }
    const next = withOlder(shown, { events: range(52, 3).map(id => mole(id)), nextBeforeId: 3 })
    expect(idsOf(next.events)).toEqual(range(100, 3))
    expect(next.nextBeforeId).toBe(3)
    expect(next.more).toBe(true)
  })

  it('还没列出过的也能接', () => {
    expect(idsOf(withOlder(NOT_READ, { events: [mole(5)], nextBeforeId: null }).events)).toEqual([5])
  })
})

describe('刷新和「再看」同时在路上', () => {
  it('「再看」先回来，刷新后回来：新判定的、原来的和更早的一只不少', async () => {
    const records = new Records(range(300, 1))
    // 点「再看」时就记下了 more：之后发出的刷新要读到原来最新的那只
    let shown: Listing = { ...records.first(), more: true }
    const older = records.page(shown.nextBeforeId, PAGE)
    records.add(301, 302)
    const top = await readTop(records.read, QUERY, shown.events[0].id)
    shown = withOlder(shown, older)
    shown = refreshed(shown, top)
    expect(idsOf(shown.events)).toEqual(range(302, 201))
    expect(shown.nextBeforeId).toBe(201)
  })

  it('刷新先回来，「再看」后回来：中间不空', () => {
    const records = new Records(range(300, 1))
    let shown: Listing = { ...records.first(), more: true }
    const older = records.page(shown.nextBeforeId, PAGE)
    records.add(301, 302)
    shown = refreshed(shown, records.page(null, PAGE))
    expect(idsOf(shown.events)).toEqual(range(302, 251))
    shown = withOlder(shown, older)
    expect(idsOf(shown.events)).toEqual(range(302, 201))
    expect(shown.nextBeforeId).toBe(201)
  })

  it('发刷新时还没点「再看」、回来时点了：接得上就按点过的接，「再看」的那页回来也接得上', async () => {
    const records = new Records(range(300, 1))
    let shown = records.first()
    records.add(301)
    const top = await readTop(records.read, QUERY, null)
    // 这时点了「再看」
    shown = { ...shown, more: true }
    const older = records.page(shown.nextBeforeId, PAGE)
    shown = refreshed(shown, top)
    expect(idsOf(shown.events)).toEqual(range(301, 251))
    expect(shown.nextBeforeId).toBe(251)
    shown = withOlder(shown, older)
    expect(idsOf(shown.events)).toEqual(range(301, 201))
  })
})
