import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { ChartColumn, LoaderCircle, RefreshCw } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  EFFECT_FILTERS, EFFECT_FILTER_LABELS, getWhackSessions, getWhackStats, isWhackTapping, type WhackEffectFilter,
  type WhackKind, type WhackRegion, type WhackResult, type WhackSessionRow, type WhackStats,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import { BalancePanel } from './BalancePanel'
import { ClassTable } from './ClassTable'
import { EventsTab } from './EventsTab'
import { sessionLabel, sessionNote } from './format'
import { GainPanel } from './GainPanel'
import type { InsightAction } from './insights'
import { Overview } from './Overview'
import { TrendPanel } from './TrendPanel'
import { loadTrendView, saveTrendView, type TrendView, type TrendWindow } from './trend'
import './whack-stats.css'

/** While tapping, the numbers are read again this often. */
const LIVE_REFRESH_MS = 3000

export type StatsTab = 'classes' | 'trend' | 'balance' | 'gain' | 'events'

const TABS: readonly { key: StatsTab; label: string }[] = [
  { key: 'classes', label: '每类要打几下' },
  { key: 'trend', label: '随时间变化' },
  { key: 'balance', label: '余额曲线' },
  { key: 'gain', label: '盈亏' },
  { key: 'events', label: '每一只' },
]

const TAB_KEY = 'yolo26-annotation.whack-stats-tab'

/** 打开这一页时「每一只」先列哪一种：全部大怪。 */
const FIRST_KIND: WhackKind = 'boss'

function loadTab(): StatsTab {
  try {
    const saved = window.localStorage.getItem(TAB_KEY)
    return TABS.find(entry => entry.key === saved)?.key ?? 'classes'
  } catch {
    return 'classes'
  }
}

function saveTab(tab: StatsTab): void {
  try {
    window.localStorage.setItem(TAB_KEY, tab)
  } catch {
    // Private mode or full storage: the tab is simply not remembered
  }
}

/** 下次打开「打地鼠统计」页时先看哪个页签：别的页面跳过来之前调用。 */
export function showStatsTab(tab: StatsTab): void {
  saveTab(tab)
}

/**
 * The records of the whack-a-mole loop. One row of filters scopes everything; under it the range in a row of
 * figures with what stands out in it, then the tabs: how many taps each type takes (and what the next one
 * will take), how that changes over time, 一次点击的余额曲线, 盈亏（全部记录或一段时间里一共赚了、亏了多少：
 * 它的范围是那个页签自己的）, and every mole.
 */
export function WhackStatsPanel({ onLive, onPurge }: {
  onLive: () => void
  /** Takes a piece of a session's timeline to the records page, to be taken out there. */
  onPurge?: (piece: { sessionId: number; fromS: number | null; toS: number | null }) => void
}) {
  const { whack } = useWorkbench()
  const [banner, setBanner] = useState<string | null>(null)
  const [sessions, setSessions] = useState<WhackSessionRow[] | null>(null)
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [effect, setEffect] = useState<WhackEffectFilter>('all')
  const [stats, setStats] = useState<WhackStats | null>(null)
  const [loading, setLoading] = useState(false)
  const [tick, setTick] = useState(0)
  const [tab, setTab] = useState<StatsTab>(loadTab)
  /** The type opened in the table; the trend marks it and the list of moles shows only it. */
  const [selected, setSelected] = useState<string | null>(null)
  /**
   * 「每一只」没选具体类型时列哪些：全部大怪、全部小怪，null 是全部类型。一开始是全部大怪；别处选中一类时那里只列那一类，
   * 取消以后还是这里原来的。
   */
  const [kind, setKind] = useState<WhackKind | null>(FIRST_KIND)
  const [result, setResult] = useState<WhackResult | null>(null)
  /** A piece of time picked on the trend: the list of moles shows only it. */
  const [picked, setPicked] = useState<TrendWindow | null>(null)
  const [trendView, setTrendView] = useState<TrendView>(loadTrendView)
  const tabRefs = useRef<Partial<Record<StatsTab, HTMLButtonElement | null>>>({})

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

  const open = useCallback((next: StatsTab) => {
    setTab(next)
    saveTab(next)
  }, [])

  const changeView = useCallback((patch: Partial<TrendView>) => {
    setTrendView(current => {
      const next = { ...current, ...patch }
      saveTrendView(next)
      return next
    })
  }, [])

  // 「每一只」里选全部大怪、全部小怪或全部类型（null）：选着的那一类不再选着
  const selectKind = useCallback((next: WhackKind | null) => {
    setKind(next)
    setSelected(null)
  }, [])

  const pick = useCallback((window: TrendWindow | null, className?: string) => {
    setPicked(window)
    if (window && className !== undefined) setSelected(className)
  }, [])

  // An insight leads to the tab that shows it, narrowed to what it is about
  const follow = useCallback((action: InsightAction) => {
    if (action.tab === 'trend') {
      if (action.className !== null) setSelected(action.className)
      // The change it tells of is in how many taps a kill takes, type by type
      changeView({ group: 'class', metric: 'kill_taps' })
    } else if (action.tab === 'events' && action.className === null) {
      // 「看超时 / 被抢 / 不确定的那些」：数的是所有类型，列表也列所有类型
      selectKind(null)
    } else {
      setSelected(action.className)
    }
    if (action.tab === 'events') {
      setResult(action.result)
      setPicked(null)
    }
    open(action.tab)
    // The keyboard goes along, to the tab just opened
    tabRefs.current[action.tab]?.focus({ preventScroll: true })
    const behavior = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
    if (action.tab === 'classes' && action.className !== null) {
      // The type it opens may be far down the table: once its row is drawn, bring it to the middle
      window.requestAnimationFrame(() => {
        document.querySelector('.ws-row-open')?.scrollIntoView({ behavior, block: 'center' })
      })
    } else {
      // The tabs sit under the overview: bring them to the top, with what they now show under them
      document.getElementById('ws-tabs')?.scrollIntoView({ behavior, block: 'start' })
    }
  }, [changeView, open, selectKind])

  // Arrow keys move between the tabs, as in any tab list
  const onTabKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = TABS.findIndex(entry => entry.key === tab)
    let next: number
    if (event.key === 'ArrowRight') next = (index + 1) % TABS.length
    else if (event.key === 'ArrowLeft') next = (index - 1 + TABS.length) % TABS.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = TABS.length - 1
    else return
    event.preventDefault()
    open(TABS[next].key)
    tabRefs.current[TABS[next].key]?.focus()
  }

  // 「盈亏」的表格里点「看余额曲线」：把「记录」选成那一次，换到余额曲线
  const openBalance = useCallback((id: number) => {
    setSessionId(id)
    // 时间线上选的那一段属于原来的那一次
    setPicked(null)
    open('balance')
    tabRefs.current.balance?.focus({ preventScroll: true })
  }, [open])

  const session = sessions?.find(entry => entry.id === sessionId) ?? null
  /** 正在点击的那一次；没在点击时为 null。 */
  const liveId = tapping ? whack?.session?.id ?? null : null
  const regions: readonly WhackRegion[] = whack?.layout?.regions ?? []
  const refreshing = loading && stats !== null ? ' ws-refreshing' : ''

  return (
    <div className="mg-page ws-page">
      {banner && <MessageBanner kind="error" onClose={() => setBanner(null)}>{banner}</MessageBanner>}

      <div className="mg-page-toolbar ws-toolbar">
        <label className="ws-select">记录
          <select value={sessionId ?? ''} onChange={event => {
            setSessionId(event.target.value ? Number(event.target.value) : null)
            // A piece of time belongs to one session
            setPicked(null)
          }}>
            <option value="">全部记录{sessions && sessions.length > 0 ? `（${sessions.length} 次）` : ''}</option>
            {/* 从「盈亏」的表格里点过来的那一次可能比这里列的（最近的那些）更早：单给它一项 */}
            {sessionId !== null && sessions && !sessions.some(entry => entry.id === sessionId) && (
              <option value={sessionId}>第 {sessionId} 次</option>
            )}
            {sessions?.map(entry => <option key={entry.id} value={entry.id}>{sessionLabel(entry)}</option>)}
          </select>
        </label>
        <div className="ws-control" title="算「打掉要几下」用哪些被打掉的：被抢的那只里也有别人的点击">
          <span className="ws-control-label" id="ws-effect-label">样本</span>
          <div className="segmented ws-seg" role="group" aria-labelledby="ws-effect-label">
            {EFFECT_FILTERS.map(option => (
              <button key={option} type="button" className={effect === option ? 'selected' : undefined}
                aria-pressed={effect === option} onClick={() => setEffect(option)}>
                {EFFECT_FILTER_LABELS[option]}
              </button>
            ))}
          </div>
        </div>
        <button type="button" className="mg-btn mg-small mg-secondary" disabled={loading}
          onClick={() => setTick(value => value + 1)}>
          {loading ? <LoaderCircle size={14} className="ws-spin" /> : <RefreshCw size={14} />}刷新
        </button>
        {tapping && <span className="mg-toolbar-summary">正在点击，每 {LIVE_REFRESH_MS / 1000} 秒自动刷新</span>}
      </div>

      {sessionId === null && stats && stats.totalMoles === 0 ? (
        <section className="mg-panel">
          <EmptyState icon={ChartColumn} title="还没有记录"
            description="在「打地鼠」页连接设备并开始点击；每只地鼠判定后都会记下来，这里按类型统计打掉要几下。">
            <button type="button" className="mg-btn mg-primary" onClick={onLive}>去打地鼠</button>
          </EmptyState>
        </section>
      ) : (
        <>
          <div className={`ws-fade-wrap${refreshing}`}>
            <Overview stats={stats} note={session ? sessionNote(session) : null} onAct={follow} />
          </div>

          <div className="ws-tabs" id="ws-tabs" role="tablist" aria-label="统计内容" onKeyDown={onTabKey}>
            {TABS.map(entry => {
              const current = entry.key === tab
              return (
                <button key={entry.key} ref={element => { tabRefs.current[entry.key] = element }} type="button"
                  role="tab" id={`ws-tab-${entry.key}`} aria-selected={current}
                  aria-controls={current ? 'ws-tabpanel' : undefined} tabIndex={current ? 0 : -1}
                  className="ws-tab" onClick={() => open(entry.key)}>
                  {entry.label}
                </button>
              )
            })}
          </div>

          <div className="ws-tabpanel" role="tabpanel" id="ws-tabpanel" aria-labelledby={`ws-tab-${tab}`}>
            {tab === 'classes' && (
              <div className={`ws-fade-wrap${refreshing}`}>
                <ClassTable stats={stats} effect={effect} selected={selected} onSelect={setSelected}
                  onShowEvents={() => { setResult(null); setPicked(null); open('events') }}
                  onShowTrend={() => { changeView({ group: 'class' }); open('trend') }} />
              </div>
            )}
            {tab === 'trend' && (
              <TrendPanel sessionId={sessionId} effect={effect} tick={tick} view={trendView} onView={changeView}
                selected={selected} onSelect={setSelected} picked={picked} onPick={pick}
                onShowEvents={() => open('events')} onError={setBanner}
                onPurge={onPurge && !tapping
                  ? piece => onPurge({ sessionId: piece.sessionId, fromS: piece.fromS, toS: piece.toS }) : undefined} />
            )}
            {tab === 'balance' && (
              <BalancePanel sessionId={sessionId} sessions={sessions} liveId={liveId} tick={tick} onError={setBanner} />
            )}
            {tab === 'gain' && (
              <GainPanel sessionId={sessionId} liveId={liveId} tick={tick} onError={setBanner} onOpenSession={openBalance} />
            )}
            {tab === 'events' && (
              <EventsTab sessionId={sessionId} classes={stats?.classes ?? []} selected={selected} onSelect={setSelected}
                kind={kind} onKind={selectKind} result={result} onResult={setResult} picked={picked} onPick={setPicked} tick={tick} regions={regions}
                reasons={stats?.reasons ?? []} onError={setBanner} />
            )}
          </div>
        </>
      )}
    </div>
  )
}
