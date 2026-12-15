import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import {
  CalendarClock, Database, HardDrive, ImageOff, Info, LoaderCircle, RefreshCw, Trash2, TriangleAlert, Undo2,
} from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { MessageBanner } from '../../components/MessageBanner'
import {
  deleteWhackKeyframes, discardWhackTrash, getWhackData, isWhackTapping, restoreWhackTrash, type WhackData,
  type WhackDataBusy, type WhackDataChange, type WhackDataSession, type WhackTrashEntry,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { formatBytes } from '../../shared/lib'
import { EmptyState, Metric } from '../../shared/ui'
import { OutcomeBar, OutcomeLegend, count, durationText } from '../whack-stats'
import { useWorkbench } from '../workbench'
import {
  busyText, countedSeconds, entrySessions, entrySizeText, entryTitle, momentText, outcomesOfSession, picturesText,
  recordsPhrase, recordsText, sessionsText, spanText, toInputEnd, toInputValue, windowRange,
} from './format'
import { KeyframeGallery } from './KeyframeGallery'
import { LowconfPanel } from './LowconfPanel'
import { PurgeDialog, type PurgeAsk } from './PurgeDialog'
import { UncertainPanel } from './UncertainPanel'
import '../../components/management.css'
import './whack-data.css'

/** While the records cannot be changed (tapping, or tidied from elsewhere), the page reads again this often. */
const LIVE_REFRESH_MS = 5000

/**
 * The records with the trash; the pictures the loop kept of each mole; the frames the model was unsure of;
 * 不确定的画面：记成不确定的动物的画面，放进保存位置去标注。
 */
type DataTab = 'records' | 'keyframes' | 'lowconf' | 'uncertain'

const TABS: readonly { key: DataTab; label: string }[] = [
  { key: 'records', label: '记录' },
  { key: 'keyframes', label: '自动截图' },
  { key: 'lowconf', label: '低置信度截图' },
  { key: 'uncertain', label: '不确定的画面' },
]

const TAB_KEY = 'yolo26-annotation.whack-data-tab'

function loadTab(): DataTab {
  try {
    const saved = window.localStorage.getItem(TAB_KEY)
    return TABS.find(entry => entry.key === saved)?.key ?? 'records'
  } catch {
    return 'records'
  }
}

function saveTab(tab: DataTab): void {
  try {
    window.localStorage.setItem(TAB_KEY, tab)
  } catch {
    // Private mode or full storage: the tab is simply not remembered
  }
}

/** A piece of a session's timeline, picked on the statistics page, to take out. Seconds from its start. */
export interface WhackDataRequest {
  sessionId: number
  /** null: from its very start. */
  fromS: number | null
  /** null: to the end of its records. */
  toS: number | null
}

/** What was just done, with the entry that undoes it while it is still in the trash. */
interface Notice {
  text: string
  undo: string | null
}

function SessionRow({ session, checked, frozen, why, onCheck, onRange, onWhole }: {
  session: WhackDataSession
  checked: boolean
  /** Nothing can be taken out now. */
  frozen: boolean
  why: string | undefined
  onCheck: (checked: boolean) => void
  onRange: () => void
  onWhole: () => void
}) {
  const locked = frozen || session.running
  const title = session.running ? '这一次还在进行' : why
  return (
    <tr className={checked ? 'wd-row-picked' : undefined}>
      <td className="wd-check">
        <input type="checkbox" aria-label={`选中第 ${session.id} 次`} checked={checked} disabled={session.running}
          onChange={event => onCheck(event.target.checked)} />
      </td>
      <th scope="row">
        第 {session.id} 次{session.running && <span className="wd-tag">进行中</span>}
      </th>
      <td className="ws-nowrap">{spanText(session.startedAt, session.until)}</td>
      <td className="ws-nowrap">
        {durationText(countedSeconds(session))}
        {session.purgedS >= 1 && <small className="wd-sub">已清理 {durationText(session.purgedS)}</small>}
      </td>
      <td>
        <div className="ws-moles-cell">
          <span className="ws-moles-n">{count(session.moles)}</span>
          {session.moles > 0
            ? <OutcomeBar counts={outcomesOfSession(session)} size="thin" label={`第 ${session.id} 次出现的 ${count(session.moles)} 只`} />
            : <span className="ws-muted">—</span>}
        </div>
      </td>
      <td className="mg-number">{count(session.clicks)}</td>
      <td className="ws-nowrap">{picturesText(session.keyframes, session.keyframeBytes)}</td>
      <td className="wd-actions">
        <button type="button" className="mg-text-button" disabled={locked || toInputValue(session.startedAt) === ''}
          title={title} onClick={onRange}>
          清理一段…
        </button>
        <button type="button" className="mg-text-button" disabled={locked} title={title} onClick={onWhole}>清理整场…</button>
      </td>
    </tr>
  )
}

/**
 * 打地鼠数据, on three tabs. 记录: every session with what it holds and takes on the disk, and the trash.
 * Records leave by whole sessions or by a stretch of time, always into the trash first: from there they come
 * back as they were, or go for good, which alone frees the disk. Nothing is taken out or brought back while a
 * session is being played. 也可以只删几次的关键帧：记录留着，图片直接删掉、不进回收站，点击中也行（正在进行的
 * 那一次除外）。 自动截图: the keyframes of every mole. 低置信度截图: the frames the model was unsure
 * of, in the save directory, to be annotated and trained on.
 */
export function WhackDataPanel({ onLive, onSettings, onAnnotate, onReview, request = null, onRequestTaken }: {
  onLive: () => void
  /** To the parameters of 低置信度截图 on the whack page. */
  onSettings: () => void
  /** Opens a video in the annotation workbench, at this frame when one is given. */
  onAnnotate: (videoKey: string, index: number | null) => void
  /** Opens a video in the annotation workbench with only the frames waiting to be confirmed. */
  onReview: (videoKey: string) => void
  /** Opens the stretch dialog on this piece once the records are read. */
  request?: WhackDataRequest | null
  onRequestTaken?: () => void
}) {
  const { whack } = useWorkbench()
  const tapping = isWhackTapping(whack)
  const [tab, setTab] = useState<DataTab>(loadTab)
  const tabRefs = useRef<Partial<Record<DataTab, HTMLButtonElement | null>>>({})
  /** Counts the changes made to the records here: what the other tabs show of them is read again. */
  const [changed, setChanged] = useState(0)
  const [data, setData] = useState<WhackData | null>(null)
  const [loading, setLoading] = useState(true)
  const [banner, setBanner] = useState<string | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [tick, setTick] = useState(0)
  const [selected, setSelected] = useState<ReadonlySet<number>>(() => new Set())
  const [purging, setPurging] = useState<PurgeAsk | null>(null)
  const [discarding, setDiscarding] = useState<WhackTrashEntry | 'all' | null>(null)
  const [discardBusy, setDiscardBusy] = useState(false)
  const [discardError, setDiscardError] = useState<string | null>(null)
  /** The entry being brought back. */
  const [restoring, setRestoring] = useState<string | null>(null)
  /** 要只删关键帧的那几次（确认框开着时）。 */
  const [dropping, setDropping] = useState<readonly WhackDataSession[] | null>(null)
  const [dropBusy, setDropBusy] = useState(false)
  const [dropError, setDropError] = useState<string | null>(null)
  const allRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    getWhackData(controller.signal)
      .then(next => { setData(next); setLoading(false) })
      .catch(error => {
        if (isAbort(error)) return
        setBanner(errorMessage(error))
        setLoading(false)
      })
    return () => controller.abort()
  }, [tick, tapping])

  // Also when only the backend says so: a session started elsewhere ends without this page being told
  const waiting = tapping || (data !== null && data.busy !== null)
  useEffect(() => {
    if (!waiting) return
    const timer = window.setInterval(() => setTick(value => value + 1), LIVE_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [waiting])

  const sessions = data?.sessions ?? []
  const trash = data?.trash ?? []
  const selectable = sessions.filter(session => !session.running)
  // Only what is still there counts as picked; the oldest first, as people count them
  const chosen = selectable.filter(session => selected.has(session.id)).map(session => session.id).sort((a, b) => a - b)
  const allChosen = selectable.length > 0 && chosen.length === selectable.length
  // 选中的里面带着关键帧的：只删关键帧时删它们的；最早的在前
  const withPictures = selectable.filter(session => selected.has(session.id) && session.keyframes > 0)
    .sort((a, b) => a.id - b.id)

  useEffect(() => {
    if (allRef.current) allRef.current.indeterminate = chosen.length > 0 && !allChosen
  }, [chosen.length, allChosen])

  const open = useCallback((next: DataTab) => {
    setTab(next)
    saveTab(next)
  }, [])

  // Arrow keys move between the tabs, as in any tab list
  function onTabKey(event: KeyboardEvent<HTMLDivElement>) {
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

  // A piece picked on the statistics page: its stretch, ready to look at
  useEffect(() => {
    if (!request || !data) return
    onRequestTaken?.()
    open('records')
    const session = data.sessions.find(entry => entry.id === request.sessionId)
    if (!session) {
      setBanner(`第 ${request.sessionId} 次已经不在记录里了。`)
      return
    }
    setPurging({ kind: 'range', ...windowRange(session, request.fromS, request.toS) })
  }, [request, data, onRequestTaken, open])

  /** What the backend answered with is how things are; anything read before it is stale. */
  const adopt = useCallback((next: WhackData) => {
    setData(next)
    setTick(value => value + 1)
    setChanged(value => value + 1)
  }, [])

  const busy: WhackDataBusy | null = tapping ? 'tapping' : data?.busy ?? null
  const frozen = busy !== null || restoring !== null
  const why = busy !== null ? busyText(busy) : restoring !== null ? '正在恢复，请稍候' : undefined
  // Throwing away does not touch the records: only another tidying holds it up
  const discardLocked = busy === 'tidying' || restoring !== null
  // 只删关键帧也不改记录：点击中也可以（正在进行的那一次本来就选不了），只有别的整理会拦住它
  const dropLocked = discardLocked
  const chosenPictures = withPictures.reduce((sum, session) => sum + session.keyframes, 0)
  const dropTitle = dropLocked ? why
    : chosen.length === 0 ? '先勾选要删关键帧的那几次' : chosenPictures === 0 ? '选中的几次没有关键帧' : undefined
  const dropFiles = (dropping ?? []).reduce((sum, session) => sum + session.keyframes, 0)
  const dropBytes = (dropping ?? []).reduce((sum, session) => sum + session.keyframeBytes, 0)

  function purged(change: WhackDataChange) {
    adopt(change)
    setPurging(null)
    setSelected(new Set())
    setBanner(null)
    const entry = change.entry
    if (!entry) {
      setNotice({ text: '已移进回收站。', undo: null })
      return
    }
    const left = entry.leftBehind > 0 ? `有 ${count(entry.leftBehind)} 张关键帧正被占用，留在了原处。` : ''
    setNotice({ text: `已把 ${recordsPhrase(entry.moles, entry.clicks)}移进回收站。${left}`, undo: entry.name })
  }

  async function restore(name: string) {
    setRestoring(name)
    setBanner(null)
    setNotice(null)
    try {
      const change = await restoreWhackTrash(name)
      adopt(change)
      setNotice({
        text: change.entry ? `已恢复 ${recordsPhrase(change.entry.moles, change.entry.clicks)}。` : '已恢复。',
        undo: null,
      })
    } catch (cause) {
      setBanner(errorMessage(cause))
      setTick(value => value + 1) // part of it may have come back
    } finally {
      setRestoring(null)
    }
  }

  async function discard(target: WhackTrashEntry | 'all') {
    setDiscardBusy(true)
    setDiscardError(null)
    try {
      const freed = target === 'all' ? data?.trashBytes ?? 0 : target.bytes
      const change = await discardWhackTrash(target === 'all' ? null : target.name)
      adopt(change)
      setDiscarding(null)
      setBanner(null)
      setNotice({ text: `已彻底删除${change.discarded > 1 ? ` ${change.discarded} 条` : ''}，腾出 ${formatBytes(freed)}。`, undo: null })
    } catch (cause) {
      setDiscardError(errorMessage(cause))
      setTick(value => value + 1) // part of it may be gone
    } finally {
      setDiscardBusy(false)
    }
  }

  async function dropKeyframes(targets: readonly WhackDataSession[]) {
    setDropBusy(true)
    setDropError(null)
    try {
      const change = await deleteWhackKeyframes(targets.map(session => session.id))
      adopt(change)
      setDropping(null)
      setSelected(new Set())
      setBanner(null)
      const { keyframes, bytes, leftBehind } = change.deleted
      const left = leftBehind > 0 ? `有 ${count(leftBehind)} 张正被占用，没删掉，过一会儿再删一次就行。` : ''
      setNotice({ text: `已删除 ${count(keyframes)} 张关键帧，腾出 ${formatBytes(bytes)}；记录都还在。${left}`, undo: null })
    } catch (cause) {
      setDropError(errorMessage(cause))
      setTick(value => value + 1) // 可能删掉了一部分
    } finally {
      setDropBusy(false)
    }
  }

  function check(id: number, checked: boolean) {
    setSelected(current => {
      const next = new Set(current)
      if (checked) next.add(id)
      else next.delete(id)
      return next
    })
  }

  const totals = data?.totals ?? null
  const regions = whack?.layout?.regions ?? []
  const undoable = notice?.undo != null && trash.some(entry => entry.name === notice.undo)
  const partial = discarding !== null && (discarding === 'all' ? trash : [discarding])
    .some(entry => entry.sessionIds.length > entry.wholeSessionIds.length)
  const discardMoles = discarding === 'all' ? trash.reduce((sum, entry) => sum + entry.moles, 0) : discarding?.moles ?? 0
  const discardClicks = discarding === 'all' ? trash.reduce((sum, entry) => sum + entry.clicks, 0) : discarding?.clicks ?? 0
  const discardPictures = discarding === 'all' ? trash.reduce((sum, entry) => sum + entry.keyframes, 0) : discarding?.keyframes ?? 0
  const discardBytes = discarding === 'all' ? data?.trashBytes ?? 0 : discarding?.bytes ?? 0

  return (
    <div className="mg-page wd-page">
      {banner && <MessageBanner kind="error" onClose={() => setBanner(null)}>{banner}</MessageBanner>}
      {notice && (
        <MessageBanner kind="success" onClose={() => setNotice(null)}>
          {notice.text}
          {undoable && (
            <>
              {' '}
              <button type="button" className="mg-text-button" disabled={frozen} title={why}
                onClick={() => void restore(notice.undo!)}>
                撤销
              </button>
            </>
          )}
        </MessageBanner>
      )}

      <div className="ws-tabs" role="tablist" aria-label="数据内容" onKeyDown={onTabKey}>
        {TABS.map(entry => {
          const current = entry.key === tab
          return (
            <button key={entry.key} ref={element => { tabRefs.current[entry.key] = element }} type="button"
              role="tab" id={`wd-tab-${entry.key}`} aria-selected={current}
              aria-controls={current ? 'wd-tabpanel' : undefined} tabIndex={current ? 0 : -1}
              className="ws-tab" onClick={() => open(entry.key)}>
              {entry.label}
            </button>
          )
        })}
      </div>

      <div className="wd-tabpanel" role="tabpanel" id="wd-tabpanel" aria-labelledby={`wd-tab-${tab}`}>
        {tab === 'keyframes' && (
          <KeyframeGallery sessions={sessions} pictures={data?.totals.keyframes ?? null} regions={regions}
            changed={changed} onError={setBanner} onLive={onLive} />
        )}
        {tab === 'lowconf' && (
          <LowconfPanel onLive={onLive} onSettings={onSettings} onAnnotate={onAnnotate} onReview={onReview} />
        )}
        {tab === 'uncertain' && <UncertainPanel onSettings={onSettings} onAnnotate={onAnnotate} onReview={onReview} />}
        {tab === 'records' && (
          <>
          <div className="mg-page-toolbar wd-toolbar">
            <button type="button" className="mg-btn mg-small mg-primary" disabled={frozen || sessions.length === 0}
              title={why} onClick={() => setPurging({ kind: 'range', start: '', end: '' })}>
              <CalendarClock size={14} />按时间段清理…
            </button>
            <button type="button" className="mg-btn mg-small mg-secondary" disabled={loading}
              onClick={() => setTick(value => value + 1)}>
              {loading ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}刷新
            </button>
            <span className="mg-toolbar-summary">
              {totals?.firstAt ? `现在的记录从 ${momentText(totals.firstAt)} 到 ${momentText(totals.lastAt)}` : ''}
              {tapping && `${totals?.firstAt ? ' · ' : ''}正在点击，每 ${LIVE_REFRESH_MS / 1000} 秒自动刷新`}
            </span>
          </div>

          {data === null ? (
            <section className="mg-panel">
              {loading
                ? <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取记录…</h3></div>
                : <p className="ws-muted wd-none">没有读到记录，点「刷新」再试一次。</p>}
            </section>
          ) : sessions.length === 0 && trash.length === 0 ? (
            <section className="mg-panel">
              <EmptyState icon={Database} title="还没有记录"
                description="在「打地鼠」页连接设备并开始点击；每一次的记录会列在这里，可以整场清理，也可以只清理不可靠的那一段时间。">
                <button type="button" className="mg-btn mg-primary" onClick={onLive}>去打地鼠</button>
              </EmptyState>
            </section>
          ) : (
            <>
              <div className="mg-metrics">
                <Metric label="记录" value={`${count(data.totals.sessions)} 次`} icon={Database}
                  detail={`${count(data.totals.moles)} 只动物 · ${count(data.totals.clicks)} 下点击`} />
                <Metric label="占用空间" value={formatBytes(data.totals.keyframeBytes + data.totals.dbBytes)} icon={HardDrive}
                  detail={`关键帧 ${count(data.totals.keyframes)} 张 · 数据库 ${formatBytes(data.totals.dbBytes)}`} />
                <Metric label="回收站" value={`${count(trash.length)} 条`} icon={Trash2}
                  detail={trash.length > 0 ? `占 ${formatBytes(data.trashBytes)}，彻底删除才腾出来` : '空的'} />
              </div>

              <section className="mg-panel" aria-label="每一次的记录">
                <div className="mg-panel-heading">
                  <div>
                    <h2>每一次的记录</h2>
                    <p className="ws-subtitle">
                      勾选几次整场清理，或只清理某一次里的一段时间；清理的都先进回收站。也可以只删勾选的那几次的关键帧，记录留着
                    </p>
                  </div>
                  <div className="wd-heading-actions">
                    <button type="button" className="mg-btn mg-small mg-primary" disabled={frozen || chosen.length === 0}
                      title={why} onClick={() => setPurging({ kind: 'sessions', ids: chosen })}>
                      清理选中的{chosen.length > 0 ? ` ${chosen.length} 次` : ''}…
                    </button>
                    <button type="button" className="mg-btn mg-small mg-secondary" disabled={frozen || sessions.length === 0}
                      title={why} onClick={() => setPurging({ kind: 'all' })}>
                      清空全部…
                    </button>
                    <button type="button" className="mg-btn mg-small mg-secondary" disabled={dropLocked || chosenPictures === 0}
                      title={dropTitle} onClick={() => { setDropError(null); setDropping(withPictures) }}>
                      <ImageOff size={14} />只删关键帧{chosenPictures > 0 ? `（${count(chosenPictures)} 张）` : ''}…
                    </button>
                  </div>
                </div>
                {busy !== null && (
                  <div className="mg-warning" role="status"><TriangleAlert size={14} /><span>{busyText(busy)}</span></div>
                )}
                {sessions.length === 0 ? (
                  <p className="ws-muted wd-none">现在没有记录。回收站里的可以恢复回来。</p>
                ) : (
                  <>
                    <div className="wd-legend"><OutcomeLegend /></div>
                    <div className="mg-table-scroll">
                      <table className="mg-table wd-table">
                        <thead>
                          <tr>
                            <th scope="col" className="wd-check">
                              <input ref={allRef} type="checkbox" aria-label="全选" checked={allChosen}
                                disabled={selectable.length === 0}
                                onChange={event => setSelected(new Set(event.target.checked ? selectable.map(session => session.id) : []))} />
                            </th>
                            <th scope="col">场次</th>
                            <th scope="col">时间</th>
                            <th scope="col">点击时长</th>
                            <th scope="col">出现的动物</th>
                            <th scope="col" className="mg-number">点击</th>
                            <th scope="col">关键帧</th>
                            <th scope="col"><span className="sr-only">操作</span></th>
                          </tr>
                        </thead>
                        <tbody>
                          {sessions.map(session => (
                            <SessionRow key={session.id} session={session} checked={selected.has(session.id) && !session.running}
                              frozen={frozen} why={why} onCheck={checked => check(session.id, checked)}
                              onRange={() => setPurging({
                                kind: 'range', start: toInputValue(session.startedAt), end: toInputEnd(session.until),
                              })}
                              onWhole={() => setPurging({ kind: 'sessions', ids: [session.id] })} />
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </section>

              <section className="mg-panel" aria-label="回收站">
                <div className="mg-panel-heading">
                  <div>
                    <h2>回收站</h2>
                    <p className="ws-subtitle">清理掉的记录都在这里：可以原样恢复；彻底删除才真正腾出硬盘空间</p>
                  </div>
                  <button type="button" className="mg-btn mg-small mg-secondary" disabled={trash.length === 0 || discardLocked}
                    onClick={() => { setDiscardError(null); setDiscarding('all') }}>
                    <Trash2 size={14} />清空回收站…
                  </button>
                </div>
                {trash.length === 0 ? (
                  <p className="ws-muted wd-none">回收站是空的。</p>
                ) : (
                  <div className="mg-table-scroll">
                    <table className="mg-table wd-table">
                      <thead>
                        <tr>
                          <th scope="col">清理于</th>
                          <th scope="col">清理的是</th>
                          <th scope="col">记录</th>
                          <th scope="col">占用</th>
                          <th scope="col"><span className="sr-only">操作</span></th>
                        </tr>
                      </thead>
                      <tbody>
                        {trash.map(entry => (
                          <tr key={entry.name}>
                            <td className="ws-nowrap">{momentText(entry.createdAt)}</td>
                            <td className="wd-entry">
                              <strong className="wd-entry-title">{entryTitle(entry)}</strong>
                              <small className="wd-sub">
                                {entrySessions(entry)}
                                {entry.firstAt && ` · 记录的时间 ${spanText(entry.firstAt, entry.lastAt)}`}
                              </small>
                              {entry.problem && <small className="wd-sub wd-problem">{entry.problem}</small>}
                              {entry.leftBehind > 0 && (
                                <small className="wd-sub wd-problem">有 {count(entry.leftBehind)} 张关键帧当时正被占用，留在了原处</small>
                              )}
                            </td>
                            <td className="ws-nowrap">{recordsText(entry.moles, entry.clicks)}</td>
                            <td className="ws-nowrap">{entrySizeText(entry)}</td>
                            <td className="wd-actions">
                              <button type="button" className="mg-btn mg-small mg-secondary"
                                disabled={frozen || entry.problem !== null} title={entry.problem ?? why}
                                onClick={() => void restore(entry.name)}>
                                {restoring === entry.name ? <LoaderCircle size={14} className="spin" /> : <Undo2 size={14} />}
                                {restoring === entry.name ? '正在恢复…' : '恢复'}
                              </button>
                              <button type="button" className="mg-text-button wd-danger" disabled={discardLocked}
                                onClick={() => { setDiscardError(null); setDiscarding(entry) }}>
                                彻底删除…
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              <div className="mg-info">
                <Info size={14} />
                <p>
                  {'按时间段清理的是那段时间里第一次出现的动物和打在它们身上的点击，那段时间也不再计入点击时长。'}
                  {'恢复以后和清理前一样；正在点击时不能清理或恢复，先停下再来。'}
                  {'只删关键帧时记录都留着、统计不变，图片删了不能恢复；点击中也能删，正在进行的那一次除外。'}
                </p>
              </div>
            </>
          )}
          </>
        )}
      </div>

      {purging && (
        <PurgeDialog ask={purging} sessions={sessions} blocked={why ?? null} onDone={purged}
          onClose={() => setPurging(null)} />
      )}
      {discarding && (
        <Dialog title={discarding === 'all' ? '清空回收站' : '彻底删除'} dismissDisabled={discardBusy}
          onClose={() => setDiscarding(null)}>
          <div className="dialog-content wd-dialog">
            <p>
              {discarding === 'all'
                ? `确定清空回收站吗？里面 ${count(trash.length)} 条、共 `
                : `确定彻底删除「${entryTitle(discarding)}」这一条吗？里面的 `}
              <strong>{recordsPhrase(discardMoles, discardClicks)}</strong>
              {discardPictures > 0 && `和 ${count(discardPictures)} 张关键帧`}
              {`会从硬盘上删掉，腾出 ${formatBytes(discardBytes)}，`}
              <strong>不能恢复</strong>。
            </p>
            {partial && <p className="wd-hint">其中只清理了一段的场次，那一段以后也一直不计入点击时长。</p>}
            {discardError && <p className="mg-field-error" role="alert">{discardError}</p>}
            <div className="dialog-actions">
              <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={discardBusy}
                onClick={() => setDiscarding(null)}>
                取消
              </button>
              <button type="button" className="mg-btn mg-danger" disabled={discardBusy}
                onClick={() => void discard(discarding)}>
                {discardBusy && <LoaderCircle size={14} className="spin" />}{discardBusy ? '正在删除…' : '彻底删除'}
              </button>
            </div>
          </div>
        </Dialog>
      )}
      {dropping && (
        <Dialog title="只删关键帧" dismissDisabled={dropBusy} onClose={() => setDropping(null)}>
          <div className="dialog-content wd-dialog">
            <p>
              {`确定删除${sessionsText(dropping.map(session => session.id))}的 `}
              <strong>{count(dropFiles)} 张关键帧</strong>
              {`吗？会从硬盘上删掉，腾出 ${formatBytes(dropBytes)}，不进回收站，`}
              <strong>不能恢复</strong>。
            </p>
            <p className="wd-hint">
              {'记录都留着：每一只的类型、结果、每一下点击、倍数和余额曲线照常在，统计不变。'}
              {'只是以后看这些动物时没有画面，「自动截图」里也不再有它们，也不能再从记录里把它们放进「不确定的画面」。'}
            </p>
            {dropError && <p className="mg-field-error" role="alert">{dropError}</p>}
            <div className="dialog-actions">
              <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={dropBusy}
                onClick={() => setDropping(null)}>
                取消
              </button>
              <button type="button" className="mg-btn mg-danger" disabled={dropBusy || dropLocked}
                onClick={() => void dropKeyframes(dropping)}>
                {dropBusy && <LoaderCircle size={14} className="spin" />}{dropBusy ? '正在删除…' : '删除关键帧'}
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  )
}
