import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { LoaderCircle, X } from 'lucide-react'
import {
  KINDS, KIND_LABELS, RESULTS, RESULT_LABELS, evidenceNote, getWhackEvents, payoutCell, payoutSource, reasonLabel,
  slotLabel, type WhackClassStats, type WhackEvent, type WhackEventsQuery, type WhackKind, type WhackRegion,
  type WhackResult,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { EventDialog } from './EventDialog'
import { count, payoutTone, sharePercent } from './format'
import { NOT_READ, PAGE, readTop, refreshed, withOlder, type Listing } from './listing'
import { OUTCOME_COLORS, groupsOf } from './outcome'
import type { TrendWindow } from './trend'

function eventNote(event: WhackEvent): string {
  if (event.result === 'uncertain') return reasonLabel(event.reason)
  return evidenceNote(event.result, event.effectClass)
}

function clockOf(text: string): string {
  const date = new Date(text)
  return Number.isNaN(date.getTime()) ? text : date.toLocaleTimeString('zh-CN', { hour12: false })
}

// The type list holds every type, all of one kind, or one type: each value says which, so no type's name
// can pass for a kind
const kindValue = (kind: WhackKind) => `kind:${kind}`
const classValue = (className: string) => `class:${className}`

/**
 * Every mole on its own, newest first, narrowed by type (or all 大怪, all 小怪), result and a piece of the
 * timeline; one opens with its type vote, timeline, taps and keyframes. Beside it: why the uncertain ones are
 * uncertain.
 */
export function EventsTab({
  sessionId, classes, selected, onSelect, kind, onKind, result, onResult, picked, onPick, tick, regions, reasons,
  onError,
}: {
  sessionId: number | null
  /** The types in the range, to pick one from. */
  classes: readonly WhackClassStats[]
  selected: string | null
  onSelect: (className: string | null) => void
  /** All moles of one kind, while no type is picked: told by where each was recorded, as the statistics tell them. */
  kind: WhackKind | null
  /** 选了全部大怪、全部小怪，或全部类型（null）。 */
  onKind: (kind: WhackKind | null) => void
  result: WhackResult | null
  onResult: (result: WhackResult | null) => void
  /** A piece of the timeline picked on the trend. */
  picked: TrendWindow | null
  onPick: (window: TrendWindow | null) => void
  /** Changes whenever the page reads everything anew. */
  tick: number
  regions: readonly WhackRegion[]
  reasons: readonly { reason: string; count: number }[]
  onError: (message: string) => void
}) {
  const [listing, setListing] = useState<Listing>(NOT_READ)
  /** 和 listing 是同一份，发请求、请求回来时读它：总是最新的 */
  const listingRef = useRef<Listing>(NOT_READ)
  /** 换了筛选，正在从头读一页 */
  const [replacing, setReplacing] = useState(false)
  /** 正在读的「再看」那一页 */
  const moreRef = useRef<AbortController | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const [opened, setOpened] = useState<number | null>(null)

  // 选着类型时只看类型（比大类窄）；大类留着，取消类型以后接着用
  const wholeKind = selected === null ? kind : null
  const listedSession = picked?.sessionId ?? sessionId
  const fromS = picked?.fromS ?? null
  const toS = picked?.toS ?? null
  const query = useMemo<WhackEventsQuery>(() => ({
    sessionId: listedSession, className: selected, kind: wholeKind, result, fromS, toS,
  }), [listedSession, selected, wholeKind, result, fromS, toS])
  const key = JSON.stringify(query)

  const commit = useCallback((change: (current: Listing) => Listing) => {
    listingRef.current = change(listingRef.current)
    setListing(listingRef.current)
  }, [])

  // 第一次读、换了筛选：从头列一页。只是 tick 变了是刷新（点击中每几秒一次）：已经列出来的照旧，
  // 最上面这些重读一遍，新判定的接在最上面
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const shown = listingRef.current
    const fresh = shown.key !== key
    setReplacing(fresh)
    if (fresh) {
      // 原来那张表的「再看」不要了
      moreRef.current?.abort()
      moreRef.current = null
      setLoadingMore(false)
    }
    // 点过「再看」时一直读到原来最新的那只，和下面列着的接上
    const downTo = !fresh && shown.more ? shown.events[0]?.id ?? null : null
    void (async () => {
      try {
        const top = await readTop(getWhackEvents, query, downTo, signal)
        if (signal.aborted) return
        commit(current => fresh ? { key, ...top, more: false } : refreshed(current, top))
      } catch (error) {
        if (!isAbort(error)) onError(errorMessage(error))
      } finally {
        if (fresh && !signal.aborted) setReplacing(false)
      }
    })()
    return () => controller.abort()
  }, [query, key, tick, commit, onError])

  // 离开时还在读的「再看」不要了
  useEffect(() => () => moreRef.current?.abort(), [])

  function showMore() {
    const shown = listingRef.current
    if (shown.key !== key || shown.nextBeforeId === null || moreRef.current !== null) return
    const controller = new AbortController()
    moreRef.current = controller
    setLoadingMore(true)
    // 从现在起刷新时已经列出来的都留着：这一页还在路上时刷新回来，也不会把它要接上的那些去掉
    commit(current => ({ ...current, more: true }))
    getWhackEvents({ ...query, beforeId: shown.nextBeforeId, limit: PAGE }, controller.signal)
      .then(page => {
        if (!controller.signal.aborted) commit(current => current.key === shown.key ? withOlder(current, page) : current)
      }, error => {
        if (!isAbort(error)) onError(errorMessage(error))
      })
      .finally(() => {
        if (moreRef.current !== controller) return
        moreRef.current = null
        setLoadingMore(false)
      })
  }

  const { events, nextBeforeId } = listing
  // 列着的还是换筛选以前的：变淡，等这次的读回来
  const stale = listing.key !== key

  const groups = groupsOf(classes)
  // A type picked elsewhere that this range does not have still shows as picked; so does a kind it has no type of
  const missing = selected !== null && !classes.some(entry => entry.className === selected) ? selected : null
  const missingKind = wholeKind !== null && !groups.some(group => group.kind === wholeKind) ? wholeKind : null
  const uncertain = reasons.reduce((sum, entry) => sum + entry.count, 0)

  function choose(value: string) {
    const pickedKind = KINDS.find(option => value === kindValue(option))
    if (pickedKind !== undefined) onKind(pickedKind)
    else if (value.startsWith('class:')) onSelect(value.slice('class:'.length))
    else onKind(null) // 全部类型
  }

  return (
    <div className="ws-events-layout">
      <section className="mg-panel">
        <div className="mg-panel-heading">
          <div>
            <h2>每一只地鼠</h2>
            <p className="ws-subtitle">最新判定的在最上面。点一行看它的类型投票、时间线、每一下和关键帧。</p>
          </div>
        </div>
        <div className="ws-filters">
          <label className="ws-select">类型
            <select value={selected !== null ? classValue(selected) : wholeKind !== null ? kindValue(wholeKind) : ''}
              onChange={event => choose(event.target.value)}>
              <option value="">全部类型</option>
              {missingKind !== null && <option value={kindValue(missingKind)}>全部{KIND_LABELS[missingKind]}</option>}
              {missing !== null && <option value={classValue(missing)}>{missing}</option>}
              {groups.map(group => (
                <optgroup key={group.kind} label={KIND_LABELS[group.kind]}>
                  <option value={kindValue(group.kind)}>全部{KIND_LABELS[group.kind]}</option>
                  {group.classes.map(entry => (
                    <option key={entry.className} value={classValue(entry.className)}>{entry.className}</option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
          <div className="ws-control">
            <span className="ws-control-label" id="ws-result-label">结果</span>
            <div className="segmented ws-seg" role="group" aria-labelledby="ws-result-label">
              <button type="button" className={result === null ? 'selected' : undefined} aria-pressed={result === null}
                onClick={() => onResult(null)}>全部</button>
              {RESULTS.map(option => (
                <button key={option} type="button" className={result === option ? 'selected' : undefined}
                  aria-pressed={result === option} onClick={() => onResult(option)}>{RESULT_LABELS[option]}</button>
              ))}
            </div>
          </div>
          {picked && (
            <span className="ws-window-group">
              <span className="ws-window">
                只看 {picked.label}
                <button type="button" aria-label="不只看这一段" title="不只看这一段" onClick={() => onPick(null)}>
                  <X size={12} />
                </button>
              </span>
              <span className="ws-window-note">这一段里出现的；时间列是判定的时刻，可能稍晚于这一段</span>
            </span>
          )}
          {replacing && <LoaderCircle size={14} className="ws-spin" aria-label="正在读取" />}
        </div>

        {events.length === 0 ? (
          <p className="ws-panel-body ws-muted">{stale ? '正在读取…' : '没有符合条件的记录。'}</p>
        ) : (
          <div className={`mg-table-scroll${stale ? ' ws-refreshing' : ''}`}>
            <table className="mg-table ws-events">
              <thead>
                <tr>
                  <th scope="col">时间</th><th scope="col" className="mg-number">第几次</th><th scope="col">位置</th>
                  <th scope="col">类型</th><th scope="col">结果</th><th scope="col" className="mg-number">点了</th>
                  <th scope="col" className="mg-number"
                    title="我们打掉的这一只赢了倍率的几倍：小怪是固定的；大怪是结算页上赢得的金币 ÷ 打倒它时的倍率">
                    倍数
                  </th>
                  <th scope="col">说明</th>
                </tr>
              </thead>
              <tbody>
                {events.map(event => (
                  <tr key={event.id} className="ws-row" tabIndex={0} onClick={() => setOpened(event.id)}
                    onKeyDown={key => { if (key.key === 'Enter') setOpened(event.id) }}>
                    <td className="ws-nowrap">{clockOf(event.createdAt)}</td>
                    <td className="mg-number">{event.sessionId}</td>
                    <td className="ws-nowrap">{slotLabel(event.slot, regions)}</td>
                    <td>{event.className ?? '未知'}</td>
                    <td className="ws-nowrap">
                      <span className="ws-result">
                        <i className="ws-swatch" style={{ background: OUTCOME_COLORS[event.result] }} />
                        {RESULT_LABELS[event.result]}
                      </span>
                    </td>
                    <td className="mg-number">{event.clicks}</td>
                    <td className={`mg-number ${payoutTone(event)}`} title={payoutSource(event) || undefined}>
                      {payoutCell(event)}
                    </td>
                    <td className="ws-muted">{eventNote(event)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {nextBeforeId !== null && (
          <div className="ws-more">
            <button type="button" className="mg-btn mg-small mg-secondary" disabled={loadingMore || stale}
              onClick={showMore}>
              {loadingMore ? <LoaderCircle size={14} className="ws-spin" /> : null}再看 {PAGE} 只
            </button>
          </div>
        )}
      </section>

      <aside className="mg-panel mg-aside ws-reasons">
        <h2>为什么不确定</h2>
        <p>判断不了是打掉、被抢还是超时的{uncertain > 0 ? ` ${count(uncertain)} 只` : ''}，不计入统计。</p>
        {reasons.length > 0 ? (
          <>
            <ul>
              {reasons.map(entry => (
                <li key={entry.reason}>
                  <span>{reasonLabel(entry.reason)}</span>
                  <strong>{count(entry.count)}</strong>
                  <small>{sharePercent(entry.count / uncertain)}</small>
                </li>
              ))}
            </ul>
            {result !== 'uncertain' && (
              <button type="button" className="mg-text-button ws-reasons-more" onClick={() => onResult('uncertain')}>
                只看不确定的
              </button>
            )}
          </>
        ) : (
          <p className="ws-muted">没有。</p>
        )}
      </aside>

      {opened !== null && <EventDialog id={opened} regions={regions} onClose={() => setOpened(null)} />}
    </div>
  )
}
