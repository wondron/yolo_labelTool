import { useCallback, useEffect, useState } from 'react'
import { Camera, ImageOff, LoaderCircle, RefreshCw } from 'lucide-react'
import {
  RESULTS, RESULT_LABELS, getWhackEvents, slotLabel, whackKeyframeThumbUrl, type WhackDataSession, type WhackEvent,
  type WhackRegion, type WhackResult,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { EmptyState } from '../../shared/ui'
import { EventDialog, OUTCOME_COLORS, count } from '../whack-stats'
import { SHOT_LABELS, momentText, sessionText, shotOf, type Shot } from './format'

/** Four rows of six on a wide screen. */
const PAGE = 48

const SHOTS: readonly { key: Shot; title: string }[] = [
  { key: 'appear', title: '确认出现时的画面' },
  { key: 'last', title: '最后看到它的画面：红框是它，圆点是每一下' },
  { key: 'effect', title: '打掉或被抢的特效：绿框是特效' },
]

function ShotCard({ event, shot, ratio, regions, onOpen }: {
  event: WhackEvent
  shot: Shot
  /** The shape of its session's screen, as a CSS aspect-ratio; undefined when not known. */
  ratio: string | undefined
  regions: readonly WhackRegion[]
  onOpen: () => void
}) {
  const picture = shotOf(event.keyframes, shot)
  const name = event.className ?? '类型未知'
  return (
    <li>
      <button type="button" className="wd-shot" onClick={onOpen}
        aria-label={`第 ${event.sessionId} 次 ${slotLabel(event.slot, regions)} ${name}，${RESULT_LABELS[event.result]}，看详情`}>
        <span className="wd-shot-picture" style={ratio ? { aspectRatio: ratio } : undefined}>
          {picture
            ? <img src={whackKeyframeThumbUrl(picture.url)} alt="" loading="lazy" decoding="async" />
            : <ImageOff size={22} strokeWidth={1.5} />}
          {picture && picture.kind !== shot && <small className="wd-shot-kind">{SHOT_LABELS[picture.kind]}</small>}
        </span>
        <span className="wd-shot-body">
          <span className="wd-shot-title">
            <strong>{name}</strong>
            <span className="wd-shot-result">
              <i className="ws-swatch" style={{ background: OUTCOME_COLORS[event.result] }} />
              {RESULT_LABELS[event.result]}
            </span>
          </span>
          <span>{slotLabel(event.slot, regions)} · 点了 {event.clicks} 下</span>
          <span>第 {event.sessionId} 次 · {momentText(event.createdAt, true)}</span>
        </span>
      </button>
    </li>
  )
}

/**
 * 自动截图: the keyframes the loop kept of each mole, as a wall of pictures, newest first, narrowed by session
 * and result. One opens with its timeline, taps and the three pictures at full size.
 */
export function KeyframeGallery({ sessions, pictures, regions, changed, onError, onLive }: {
  /** The sessions in the records, to pick one from. */
  sessions: readonly WhackDataSession[]
  /** Keyframes on the disk, all sessions together; null until the records were read. */
  pictures: number | null
  regions: readonly WhackRegion[]
  /** Changes when the records changed (taken out, brought back): what is shown is read again. */
  changed: number
  onError: (message: string) => void
  onLive: () => void
}) {
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [result, setResult] = useState<WhackResult | null>(null)
  const [shot, setShot] = useState<Shot>('last')
  const [events, setEvents] = useState<WhackEvent[]>([])
  const [nextBeforeId, setNextBeforeId] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [again, setAgain] = useState(0)
  const [opened, setOpened] = useState<number | null>(null)

  const load = useCallback(async (beforeId: number | null, signal?: AbortSignal) => {
    setLoading(true)
    try {
      const page = await getWhackEvents({ sessionId, result, beforeId, limit: PAGE, keyframes: true }, signal)
      setEvents(current => beforeId === null ? [...page.events] : [...current, ...page.events])
      setNextBeforeId(page.nextBeforeId)
      setLoaded(true)
    } catch (error) {
      if (!isAbort(error)) onError(errorMessage(error))
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [sessionId, result, onError])

  useEffect(() => {
    const controller = new AbortController()
    void load(null, controller.signal)
    return () => controller.abort()
  }, [load, changed, again])

  const ratios = new Map(sessions.flatMap(session => session.frameWidth && session.frameHeight
    ? [[session.id, `${session.frameWidth} / ${session.frameHeight}`] as const] : []))

  // A session picked before it was taken out is no filter any more
  const missing = sessionId !== null && !sessions.some(session => session.id === sessionId)
  useEffect(() => { if (missing) setSessionId(null) }, [missing])

  if (pictures === 0 && loaded && events.length === 0) {
    return (
      <section className="mg-panel">
        <EmptyState icon={Camera} title="还没有自动截图"
          description="点击时每只地鼠判定后会存下关键帧：确认出现、最后看到和特效三张，最后一张上画着它的框和每一下点在哪里。在「打地鼠」页的参数「画面 → 关键帧截图」里选全存、只存不确定的或不存。">
          <button type="button" className="mg-btn mg-primary" onClick={onLive}>去打地鼠</button>
        </EmptyState>
      </section>
    )
  }

  return (
    <section className="mg-panel" aria-label="自动截图">
      <div className="mg-panel-heading">
        <div>
          <h2>自动截图</h2>
          <p className="ws-subtitle">每只地鼠的关键帧，最新的在最前面；点一张看它的时间线、每一下和三张原图</p>
        </div>
        {pictures !== null && <span className="ws-muted wd-shots-count">共 {count(pictures)} 张</span>}
      </div>
      <div className="ws-filters wd-shots-filters">
        <label className="ws-select">场次
          <select value={sessionId ?? ''} onChange={event => setSessionId(event.target.value ? Number(event.target.value) : null)}>
            <option value="">全部场次</option>
            {sessions.map(session => (
              <option key={session.id} value={session.id} disabled={session.keyframes === 0}>
                {sessionText(session)}（{count(session.keyframes)} 张）
              </option>
            ))}
          </select>
        </label>
        <div className="ws-control">
          <span className="ws-control-label" id="wd-result-label">结果</span>
          <div className="segmented ws-seg" role="group" aria-labelledby="wd-result-label">
            <button type="button" className={result === null ? 'selected' : undefined} aria-pressed={result === null}
              onClick={() => setResult(null)}>全部</button>
            {RESULTS.map(option => (
              <button key={option} type="button" className={result === option ? 'selected' : undefined}
                aria-pressed={result === option} onClick={() => setResult(option)}>{RESULT_LABELS[option]}</button>
            ))}
          </div>
        </div>
        <div className="ws-control">
          <span className="ws-control-label" id="wd-shot-label">显示</span>
          <div className="segmented ws-seg" role="group" aria-labelledby="wd-shot-label">
            {SHOTS.map(option => (
              <button key={option.key} type="button" title={option.title} className={shot === option.key ? 'selected' : undefined}
                aria-pressed={shot === option.key} onClick={() => setShot(option.key)}>{SHOT_LABELS[option.key]}</button>
            ))}
          </div>
        </div>
        <button type="button" className="mg-btn mg-small mg-secondary" disabled={loading} onClick={() => setAgain(value => value + 1)}>
          {loading ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}刷新
        </button>
      </div>

      {events.length === 0 ? (
        <p className="ws-muted wd-none">{!loaded || loading ? '正在读取…' : '没有符合条件的截图。'}</p>
      ) : (
        <ul className={`wd-shots${loading ? ' ws-refreshing' : ''}`}>
          {events.map(event => (
            <ShotCard key={event.id} event={event} shot={shot} ratio={ratios.get(event.sessionId)} regions={regions}
              onOpen={() => setOpened(event.id)} />
          ))}
        </ul>
      )}
      {nextBeforeId !== null && (
        <div className="ws-more">
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={loading}
            onClick={() => void load(nextBeforeId)}>
            {loading ? <LoaderCircle size={14} className="spin" /> : null}再看 {PAGE} 只
          </button>
        </div>
      )}

      {opened !== null && <EventDialog id={opened} regions={regions} onClose={() => setOpened(null)} />}
    </section>
  )
}
