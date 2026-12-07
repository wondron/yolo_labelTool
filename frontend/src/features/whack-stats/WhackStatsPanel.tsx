import { useCallback, useEffect, useState } from 'react'
import { Ban, ChartColumn, Hammer, LoaderCircle, MousePointerClick, RefreshCw, Shapes, X } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  EFFECT_FILTERS, EFFECT_FILTER_LABELS, RESULTS, RESULT_LABELS, getWhackEvents, getWhackSessions, getWhackStats,
  isWhackTapping, percent, reasonLabel, slotLabel, type WhackClassStats, type WhackEffectFilter, type WhackEvent,
  type WhackRegion, type WhackResult, type WhackSessionRow, type WhackStats,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { formatDuration } from '../../shared/lib'
import { EmptyState, Metric } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import { EventDialog } from './EventDialog'
import { Histogram, columnLabel, columnsOf } from './Histogram'
import { TrendPanel } from './TrendPanel'
import type { TrendWindow } from './trend'
import './whack-stats.css'

/** While tapping, the numbers are read again this often. */
const LIVE_REFRESH_MS = 3000
/** Fewer samples than this: the mode is shown, with a note that it is not settled yet. */
const FEW_SAMPLES = 10
const EVENTS_PAGE = 50

function sessionLabel(session: WhackSessionRow): string {
  const started = new Date(session.startedAt)
  const when = Number.isNaN(started.getTime()) ? session.startedAt
    : started.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
  const length = session.durationS !== null ? ` · ${formatDuration(session.durationS)}` : ' · 进行中'
  return `第 ${session.id} 次 · ${when}${length} · 打掉 ${session.killed} · 被抢 ${session.stolen} / ${session.moles} 只`
}

function number(value: number | null, digits = 1): string {
  if (value === null) return '—'
  return Number.isInteger(value) ? String(value) : value.toFixed(digits)
}

/** 21,198 */
function count(value: number): string {
  return value.toLocaleString('zh-CN')
}

function eventNote(event: WhackEvent): string {
  if (event.result === 'uncertain') return reasonLabel(event.reason)
  return event.effectClass ? `特效：${event.effectClass}` : ''
}

function ClassRow({ entry, selected, effect, totalTaps, onSelect }: {
  entry: WhackClassStats
  selected: boolean
  effect: WhackEffectFilter
  /** Of every type in the range: this type's share of the taps. */
  totalTaps: number
  onSelect: () => void
}) {
  return (
    <tr className={`ws-row${selected ? ' ws-row-selected' : ''}`} onClick={onSelect} tabIndex={0} aria-selected={selected}
      onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect() } }}>
      <th scope="row">{entry.className}{entry.kind === 'boss' && <small className="ws-kind">大怪</small>}</th>
      <td className="mg-number ws-mode">{entry.mode !== null ? `${entry.mode} 下` : '—'}</td>
      <td className="mg-number">{percent(entry.modeShare)}</td>
      <td className="mg-number">
        {entry.samples}
        {entry.samples > 0 && entry.samples < FEW_SAMPLES && <small className="ws-few" title="样本还少，众数可能会变">样本少</small>}
        {effect === 'all' && entry.killOther > 0 && <small className="ws-effects">打掉 {entry.killSelf} · 被抢 {entry.killOther}</small>}
      </td>
      <td className="mg-number">{percent(entry.shareOfSamples)}</td>
      <td className="mg-number">{number(entry.mean)}</td>
      <td className="mg-number">{number(entry.median)}</td>
      <td className="mg-number ws-nowrap">{entry.min !== null && entry.max !== null ? `${entry.min}–${entry.max}` : '—'}</td>
      <td><Histogram bins={entry.histogram} mode={entry.mode} size="mini" /></td>
      <td className="mg-number">{entry.escaped}</td>
      <td className="mg-number">{entry.uncertain}</td>
      <td className="mg-number">
        {count(entry.taps)}
        {totalTaps > 0 && <small className="ws-effects">占 {percent(entry.taps / totalTaps)}</small>}
      </td>
    </tr>
  )
}

function Distribution({ entry }: { entry: WhackClassStats }) {
  const columns = columnsOf(entry.histogram, entry.mode, 60)
  const total = columns.reduce((sum, column) => sum + column.count, 0)
  return (
    <section className="mg-panel">
      <div className="mg-panel-heading">
        <div>
          <h2>{entry.className}：打掉要几下</h2>
          <p className="ws-subtitle">
            {entry.samples} 个样本{entry.mode !== null ? ` · 众数 ${entry.mode} 下，占 ${percent(entry.modeShare)}` : ''}
            {entry.median !== null ? ` · 中位数 ${number(entry.median)} 下` : ''}
          </p>
        </div>
      </div>
      <div className="ws-panel-body ws-distribution">
        {columns.length === 0 ? <p className="ws-muted">还没有打掉的样本。</p> : (
          <>
            <Histogram bins={entry.histogram} mode={entry.mode} size="full" />
            <div className="mg-table-scroll ws-bins">
              <table className="mg-table">
                <thead><tr><th>下数</th><th className="mg-number">只数</th><th className="mg-number">占比</th></tr></thead>
                <tbody>
                  {columns.filter(column => column.count > 0).map(column => (
                    <tr key={column.from} className={column.mode ? 'ws-bin-mode' : undefined}>
                      <td>{columnLabel(column)}{column.mode ? '（众数）' : ''}</td>
                      <td className="mg-number">{column.count}</td>
                      <td className="mg-number">{percent(total > 0 ? column.count / total : null)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  )
}

/** How many taps each type of mole takes: the mode, its share and the sample size, per session or overall. */
export function WhackStatsPanel({ onLive }: { onLive: () => void }) {
  const { whack } = useWorkbench()
  const [banner, setBanner] = useState<string | null>(null)
  const [sessions, setSessions] = useState<WhackSessionRow[] | null>(null)
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [effect, setEffect] = useState<WhackEffectFilter>('all')
  const [stats, setStats] = useState<WhackStats | null>(null)
  const [loading, setLoading] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [result, setResult] = useState<WhackResult | null>(null)
  const [events, setEvents] = useState<WhackEvent[]>([])
  const [nextBeforeId, setNextBeforeId] = useState<number | null>(null)
  const [eventsLoading, setEventsLoading] = useState(false)
  const [opened, setOpened] = useState<number | null>(null)
  const [tick, setTick] = useState(0)
  /** A piece of time picked on the trend: the list of moles shows only it. */
  const [picked, setPicked] = useState<TrendWindow | null>(null)

  const tapping = isWhackTapping(whack)
  useEffect(() => {
    if (!tapping) return
    const timer = window.setInterval(() => setTick(value => value + 1), LIVE_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [tapping])

  useEffect(() => {
    const controller = new AbortController()
    getWhackSessions(controller.signal)
      .then(setSessions)
      .catch(error => { if (!isAbort(error)) setBanner(errorMessage(error)) })
    return () => controller.abort()
  }, [tick])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    getWhackStats({ sessionId, effect }, controller.signal)
      .then(next => { setStats(next); setLoading(false) })
      .catch(error => {
        if (isAbort(error)) return
        setBanner(errorMessage(error))
        setLoading(false)
      })
    return () => controller.abort()
  }, [sessionId, effect, tick])

  const loadEvents = useCallback(async (beforeId: number | null, signal?: AbortSignal) => {
    setEventsLoading(true)
    try {
      const page = await getWhackEvents({
        sessionId: picked?.sessionId ?? sessionId, className: selected, result, beforeId, limit: EVENTS_PAGE,
        fromS: picked?.fromS ?? null, toS: picked?.toS ?? null,
      }, signal)
      setEvents(current => beforeId === null ? [...page.events] : [...current, ...page.events])
      setNextBeforeId(page.nextBeforeId)
    } catch (error) {
      if (!isAbort(error)) setBanner(errorMessage(error))
    } finally {
      if (!signal?.aborted) setEventsLoading(false)
    }
  }, [sessionId, selected, result, picked])

  useEffect(() => {
    const controller = new AbortController()
    void loadEvents(null, controller.signal)
    return () => controller.abort()
  }, [loadEvents, tick])

  const chosen = stats?.classes.find(entry => entry.className === selected) ?? null
  const uncertain = stats ? stats.classes.reduce((sum, entry) => sum + entry.uncertain, 0) : 0
  const taps = stats ? stats.classes.reduce((sum, entry) => sum + entry.taps, 0) : 0
  const bossTaps = stats ? stats.classes.reduce((sum, entry) => sum + (entry.kind === 'boss' ? entry.taps : 0), 0) : 0
  const session = sessions?.find(entry => entry.id === sessionId) ?? null
  const regions: readonly WhackRegion[] = whack?.layout?.regions ?? []

  const pick = useCallback((window: TrendWindow | null, className?: string) => {
    setPicked(window)
    if (window && className !== undefined) setSelected(className)
  }, [])

  return (
    <div className="mg-page ws-page">
      {banner && <MessageBanner kind="error" onClose={() => setBanner(null)}>{banner}</MessageBanner>}

      <div className="mg-page-toolbar ws-toolbar">
        <label className="ws-select">记录
          <select value={sessionId ?? ''} onChange={event => {
            setSessionId(event.target.value ? Number(event.target.value) : null)
            setSelected(null)
            setPicked(null)
          }}>
            <option value="">全部记录</option>
            {sessions?.map(entry => <option key={entry.id} value={entry.id}>{sessionLabel(entry)}</option>)}
          </select>
        </label>
        <div className="segmented ws-effect" role="group" aria-label="按击杀特效筛选">
          {EFFECT_FILTERS.map(option => (
            <button key={option} type="button" className={effect === option ? 'selected' : undefined}
              aria-pressed={effect === option} onClick={() => setEffect(option)}>
              {EFFECT_FILTER_LABELS[option]}
            </button>
          ))}
        </div>
        <button type="button" className="mg-btn mg-small mg-secondary" disabled={loading}
          onClick={() => setTick(value => value + 1)}>
          {loading ? <LoaderCircle size={14} className="ws-spin" /> : <RefreshCw size={14} />}刷新
        </button>
        {tapping && <span className="mg-toolbar-summary">正在点击，每 {LIVE_REFRESH_MS / 1000} 秒自动刷新</span>}
      </div>

      {stats && stats.totalMoles === 0 ? (
        <section className="mg-panel">
          <EmptyState icon={ChartColumn} title="还没有记录"
            description="在「打地鼠」页连接设备并开始点击；每只地鼠判定后都会记下来，这里按类型统计打掉要几下。">
            <button type="button" className="mg-btn mg-primary" onClick={onLive}>去打地鼠</button>
          </EmptyState>
        </section>
      ) : (
        <div className={`ws-body${loading && stats ? ' ws-refreshing' : ''}`}>
          <div className="mg-metrics ws-metrics">
            <Metric label="样本" value={stats ? String(stats.totalSamples) : '—'} icon={Hammer}
              detail={effect === 'all' ? '被打掉的（打掉和被抢）' : `被打掉的（${EFFECT_FILTER_LABELS[effect]}）`} />
            <Metric label="判定" value={stats ? String(stats.totalMoles) : '—'} icon={Shapes}
              detail={session ? `第 ${session.id} 次，共点 ${session.clicks} 下` : '打掉、被抢、超时和不确定'} />
            <Metric label="不确定" value={stats ? String(uncertain) : '—'} icon={Ban}
              detail={stats && stats.totalMoles > 0 ? `占 ${percent(uncertain / stats.totalMoles)}，不计入统计` : '不计入统计'} />
            <Metric label="点击" value={stats ? count(taps) : '—'} icon={MousePointerClick}
              detail={taps > 0 ? `点在大怪上的占 ${percent(bossTaps / taps)}` : '各种结果的都算'} />
          </div>

          <section className="mg-panel">
            <div className="mg-panel-heading">
              <div>
                <h2>每类地鼠要打几下</h2>
                <p className="ws-subtitle">只统计被打掉的（打掉和被抢）；超时和不确定的另列，不计入众数。点一行看分布和每一只。</p>
              </div>
            </div>
            {stats && stats.classes.length > 0 ? (
              <div className="mg-table-scroll">
                <table className="mg-table ws-table">
                  <thead>
                    <tr>
                      <th scope="col">类型</th>
                      <th scope="col" className="mg-number">众数</th>
                      <th scope="col" className="mg-number">众数占比</th>
                      <th scope="col" className="mg-number">样本数</th>
                      <th scope="col" className="mg-number">占全部样本</th>
                      <th scope="col" className="mg-number">平均</th>
                      <th scope="col" className="mg-number">中位数</th>
                      <th scope="col" className="mg-number">范围</th>
                      <th scope="col">分布</th>
                      <th scope="col" className="mg-number">超时</th>
                      <th scope="col" className="mg-number">不确定</th>
                      <th scope="col" className="mg-number" title="点在这一类上的总下数：打掉、被抢、超时、不确定都算">点击</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stats.classes.map(entry => (
                      <ClassRow key={entry.className} entry={entry} effect={effect} selected={entry.className === selected}
                        totalTaps={taps}
                        onSelect={() => setSelected(current => current === entry.className ? null : entry.className)} />
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="ws-panel-body ws-muted">{stats ? '这个范围里没有记录。' : '正在读取…'}</p>
            )}
            {effect !== 'kill_self' && stats && stats.classes.some(entry => entry.killOther > 0) && (
              <p className="ws-panel-body ws-note">「被抢」的那只里也有别人的点击，下数可能偏少；只想看自己打掉要几下，选「只算打掉」。</p>
            )}
          </section>

          <TrendPanel sessionId={sessionId} effect={effect} tick={tick} selected={selected} onSelect={setSelected}
            picked={picked} onPick={pick} onError={setBanner} />

          <div className="ws-split">
            <div className="ws-main">
              {chosen && <Distribution entry={chosen} />}

              <section className="mg-panel">
                <div className="mg-panel-heading">
                  <div>
                    <h2>{selected ? `${selected}：每一只` : '每一只地鼠'}</h2>
                    {picked && (
                      <span className="ws-window">
                        只看 {picked.label}
                        <button type="button" aria-label="不只看这一段" title="不只看这一段" onClick={() => setPicked(null)}>
                          <X size={12} />
                        </button>
                      </span>
                    )}
                  </div>
                  <div className="segmented ws-outcome" role="group" aria-label="按结果筛选">
                    <button type="button" className={result === null ? 'selected' : undefined} aria-pressed={result === null}
                      onClick={() => setResult(null)}>全部</button>
                    {RESULTS.map(option => (
                      <button key={option} type="button" className={result === option ? 'selected' : undefined}
                        aria-pressed={result === option} onClick={() => setResult(option)}>{RESULT_LABELS[option]}</button>
                    ))}
                  </div>
                </div>
                {events.length === 0 ? (
                  <p className="ws-panel-body ws-muted">{eventsLoading ? '正在读取…' : '没有符合条件的记录。'}</p>
                ) : (
                  <div className="mg-table-scroll">
                    <table className="mg-table ws-events">
                      <thead>
                        <tr><th>时间</th><th className="mg-number">次</th><th>位置</th><th>类型</th><th>结果</th>
                          <th className="mg-number">点了</th><th>说明</th></tr>
                      </thead>
                      <tbody>
                        {events.map(event => (
                          <tr key={event.id} className="ws-row" tabIndex={0} onClick={() => setOpened(event.id)}
                            onKeyDown={key => { if (key.key === 'Enter') setOpened(event.id) }}>
                            <td className="ws-nowrap">{new Date(event.createdAt).toLocaleTimeString('zh-CN', { hour12: false })}</td>
                            <td className="mg-number">{event.sessionId}</td>
                            <td className="ws-nowrap">{slotLabel(event.slot, regions)}</td>
                            <td>{event.className ?? '未知'}</td>
                            <td className={`ws-nowrap ws-result-${event.result}`}>{RESULT_LABELS[event.result]}</td>
                            <td className="mg-number">{event.clicks}</td>
                            <td className="ws-muted">{eventNote(event)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {nextBeforeId !== null && (
                  <div className="ws-more">
                    <button type="button" className="mg-btn mg-small mg-secondary" disabled={eventsLoading}
                      onClick={() => void loadEvents(nextBeforeId)}>
                      {eventsLoading ? <LoaderCircle size={14} className="ws-spin" /> : null}再看 {EVENTS_PAGE} 只
                    </button>
                  </div>
                )}
              </section>
            </div>

            <aside className="mg-panel mg-aside ws-reasons">
              <h2>为什么不确定</h2>
              <p>这些判断不了是打掉、被抢还是超时，不计入统计。</p>
              {stats && stats.reasons.length > 0 ? (
                <ul>
                  {stats.reasons.map(entry => (
                    <li key={entry.reason}><span>{reasonLabel(entry.reason)}</span><strong>{entry.count}</strong></li>
                  ))}
                </ul>
              ) : (
                <p className="ws-muted">没有。</p>
              )}
            </aside>
          </div>
        </div>
      )}

      {opened !== null && <EventDialog id={opened} regions={regions} onClose={() => setOpened(null)} />}
    </div>
  )
}
