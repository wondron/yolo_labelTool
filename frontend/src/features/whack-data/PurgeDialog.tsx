import { useEffect, useMemo, useState } from 'react'
import { LoaderCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import {
  previewWhackPurge, purgeWhackData, toSelectionBody, type WhackDataChange, type WhackDataPreview,
  type WhackDataSelection, type WhackDataSession,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import {
  momentText, partText, previewText, rangeProblem, sessionsText, spanText, toInputEnd, toInputValue, toInstant,
} from './format'

/** What the page asks to take out. A stretch starts from the two inputs as given ('' leaves a side open). */
export type PurgeAsk =
  | { kind: 'sessions'; ids: readonly number[] }
  | { kind: 'all' }
  | { kind: 'range'; start: string; end: string }

/** A stretch is looked up this long after the last change to it. */
const PREVIEW_DELAY_MS = 300

/** What a selection came to; `body` says which selection it was. */
interface Looked {
  body: string
  value: WhackDataPreview | null
  problem: string | null
}

function titleOf(ask: PurgeAsk): string {
  if (ask.kind === 'range') return '按时间段清理'
  if (ask.kind === 'all') return '清空全部记录'
  return ask.ids.length === 1 ? `清理第 ${ask.ids[0]} 次` : `清理选中的 ${ask.ids.length} 次`
}

/**
 * Takes records out, into the trash, after showing what that comes to: whole sessions, everything, or the
 * animals first seen in a stretch of time. The numbers are the backend's, read again whenever the stretch
 * changes; nothing can be confirmed before they are there.
 */
export function PurgeDialog({ ask, sessions, blocked, onDone, onClose }: {
  ask: PurgeAsk
  /** For filling a stretch with the times of one of them. */
  sessions: readonly WhackDataSession[]
  /** Why nothing can be taken out right now; the numbers still show. */
  blocked: string | null
  onDone: (change: WhackDataChange) => void
  onClose: () => void
}) {
  const [start, setStart] = useState(ask.kind === 'range' ? ask.start : '')
  const [end, setEnd] = useState(ask.kind === 'range' ? ask.end : '')
  /** The session whose times the inputs hold, until one of them is changed. */
  const [applied, setApplied] = useState<number | null>(null)
  const [looked, setLooked] = useState<Looked | null>(null)
  const [round, setRound] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const problem = ask.kind === 'range' ? rangeProblem(start, end) : null
  const selection = useMemo<WhackDataSelection | null>(() => {
    if (ask.kind === 'sessions') return { scope: 'sessions', sessionIds: ask.ids }
    if (ask.kind === 'all') return { scope: 'all' }
    return rangeProblem(start, end) === null ? { scope: 'range', start: toInstant(start), end: toInstant(end) } : null
  }, [ask, start, end])
  const body = selection ? JSON.stringify(toSelectionBody(selection)) : null

  useEffect(() => {
    if (!selection || body === null) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      previewWhackPurge(selection, controller.signal)
        .then(value => setLooked({ body, value, problem: null }))
        .catch(cause => { if (!isAbort(cause)) setLooked({ body, value: null, problem: errorMessage(cause) }) })
    }, ask.kind === 'range' ? PREVIEW_DELAY_MS : 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
    // `selection` is what `body` is written from: it changes when and only when `body` does
  }, [body, round])

  const fresh = looked !== null && looked.body === body ? looked : null
  const preview = fresh?.value ?? null
  const ready = preview !== null && preview.sessions > 0 && blocked === null

  async function submit() {
    if (!selection || !ready) return
    setBusy(true)
    setError(null)
    try {
      onDone(await purgeWhackData(selection))
    } catch (cause) {
      setError(errorMessage(cause))
      setBusy(false)
      // What is there may have changed under the numbers shown
      setLooked(null)
      setRound(value => value + 1)
    }
  }

  function apply(id: number | null) {
    setApplied(id)
    const session = sessions.find(entry => entry.id === id)
    if (!session) return
    setStart(toInputValue(session.startedAt))
    setEnd(toInputEnd(session.until))
  }

  const fillable = sessions.filter(session => !session.running && toInputValue(session.startedAt) !== '')
  const sum = preview ? previewText(preview) : null

  return (
    <Dialog title={titleOf(ask)} wide={ask.kind === 'range'} dismissDisabled={busy} onClose={onClose}>
      <div className="dialog-content wd-dialog">
        {ask.kind === 'range' ? (
          <>
            <p>
              {'清理这段时间里出现的动物和打在它们身上的点击，按每只第一次被看到的时间算。'}
              {'这段时间也不再计入点击时长，所以「每分钟打掉」这类数字不会被拉低。'}
            </p>
            {fillable.length > 0 && (
              <label className="mg-field">套用某一次的起止时间，再改成要清理的那一段
                <select value={applied ?? ''} disabled={busy}
                  onChange={event => apply(event.target.value ? Number(event.target.value) : null)}>
                  <option value="">不套用</option>
                  {fillable.map(session => (
                    <option key={session.id} value={session.id}>
                      第 {session.id} 次 · {spanText(session.startedAt, session.until)}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <div className="wd-range">
              <label className="mg-field">从
                <input type="datetime-local" step={1} value={start} disabled={busy} data-dialog-initial-focus
                  aria-invalid={problem !== null && start !== ''}
                  onChange={event => { setStart(event.target.value); setApplied(null) }} />
              </label>
              <label className="mg-field">到（不含这一刻）
                <input type="datetime-local" step={1} value={end} disabled={busy}
                  aria-invalid={problem !== null && end !== ''}
                  onChange={event => { setEnd(event.target.value); setApplied(null) }} />
              </label>
            </div>
            <p className="wd-hint">
              空着一边就是不限：只填「到」是这之前的全部，只填「从」是这之后的全部。
              {(start !== '' || end !== '') && (
                <>
                  {start !== '' && <button type="button" className="mg-text-button" disabled={busy} onClick={() => { setStart(''); setApplied(null) }}>清空「从」</button>}
                  {end !== '' && <button type="button" className="mg-text-button" disabled={busy} onClick={() => { setEnd(''); setApplied(null) }}>清空「到」</button>}
                </>
              )}
            </p>
          </>
        ) : (
          <p>
            {ask.kind === 'all' ? '把现在的全部记录移进回收站。' : `把${sessionsText(ask.ids)}的记录整场移进回收站。`}
          </p>
        )}

        <div className="wd-preview" role="status">
          {problem !== null ? (
            <p className={start !== '' || end !== '' ? 'wd-preview-bad' : 'ws-muted'}>{problem}</p>
          ) : fresh === null ? (
            <p className="ws-muted wd-preview-wait"><LoaderCircle size={13} className="spin" />正在看这个范围里有什么…</p>
          ) : fresh.problem !== null ? (
            <p className="wd-preview-bad">{fresh.problem}</p>
          ) : preview === null || sum === null ? (
            <p className="ws-muted">这个范围里没有记录，没有可以清理的。</p>
          ) : (
            <>
              <p>会移走 <strong>{sum}</strong>。</p>
              {ask.kind === 'range' && (
                <ul className="wd-parts">
                  {preview.parts.map(part => (
                    <li key={part.sessionId}>
                      <span>第 {part.sessionId} 次<small>{momentText(part.startedAt)} 开始</small></span>
                      <span>{partText(part)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>

        <p className="wd-hint">移进回收站的记录不再出现在统计里；在回收站可以恢复，彻底删除才腾出硬盘空间。</p>
        {blocked !== null && <p className="wd-preview-bad">{blocked}</p>}
        {error && <p className="mg-field-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" disabled={busy} onClick={onClose}
            {...(ask.kind === 'range' ? {} : { 'data-dialog-initial-focus': true })}>
            取消
          </button>
          <button type="button" className="mg-btn mg-primary" disabled={!ready || busy} onClick={() => void submit()}>
            {busy && <LoaderCircle size={14} className="spin" />}{busy ? '正在清理…' : '移进回收站'}
          </button>
        </div>
      </div>
    </Dialog>
  )
}
