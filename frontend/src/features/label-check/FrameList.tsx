import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, LoaderCircle } from 'lucide-react'
import { className as nameOfClass, type LabelClass } from '../../entities/label-class'
import {
  DIFFERENCE_KINDS, DIFFERENCE_LABELS, NO_CHECK_FILTER, changeLabelCheckFrame, classDifferences, isCheckingLabels,
  listLabelCheckFrames, stillOpen,
  type LabelCheckFilter, type LabelCheckFrame, type LabelCheckFrames, type LabelCheckJob, type LabelFixAction,
} from '../../entities/label-check'
import type { Video } from '../../entities/video'
import { errorMessage, isAbort } from '../../shared/api'
import { FrameCard } from './FrameCard'
import { FrameZoom } from './FrameZoom'
import { KIND_COLORS, KIND_NOTES, openText, pageText } from './format'

/** 一页列多少帧。 */
export const PAGE_SIZE = 24
/** 检查进行中，列表隔这么久重读一次：新比出来的会排进去。 */
const LIVE_REFRESH_MS = 3000

/** 去标注工作台之前在看的那一帧：回来时翻到它那里；zoomed：当时正放大看着，回来接着放大看。 */
export interface CheckFocus {
  videoKey: string
  index: number
  zoomed: boolean
}

/** 视频的宽 ÷ 高：图片读出来之前先按它占位。 */
function shapeOf(video: Video | undefined): number | null {
  return video && video.width > 0 && video.height > 0 ? video.width / video.height : null
}

function idOf(frame: Pick<LabelCheckFrame, 'videoKey' | 'index'>): string {
  return `${frame.videoKey}/${frame.index}`
}

/**
 * 和模型对不上的帧，差得多的在前：可以只看一种差异、一个类别、一个视频，或只看还没处理的。每一处差异可以直接
 * 按模型的改、标明不改（都能撤销），处理过的帧留在原来的位置；点图放大看，在那里可以用键盘一帧一帧处理；要自己
 * 动手画的，「去标注工作台改这一帧」，回来时还在这一帧。检查进行中也列：列的是已经比出来的。
 */
export function FrameList({
  job, videos, classes, filter, offset, focus, onFilter, onOffset, onFocusTaken, onAnnotate, onJob, onOpen, onLabelsChanged,
  beforeRead, onError,
}: {
  job: LabelCheckJob
  videos: readonly Video[]
  classes: readonly LabelClass[]
  filter: LabelCheckFilter
  /** 列表从第几帧开始（翻页）。 */
  offset: number
  /** 刚从标注工作台回来：去之前看的那一帧。 */
  focus: CheckFocus | null
  onFilter: (filter: LabelCheckFilter) => void
  onOffset: (offset: number) => void
  /** focus 用过了（翻到了那一帧，或它已经不在这一页上）。 */
  onFocusTaken: () => void
  /** 去标注工作台改这一帧；zoomed：正放大看着。 */
  onAnnotate: (videoKey: string, index: number, zoomed: boolean) => void
  /** 处理了一帧之后，这次检查现在的汇总。 */
  onJob: (job: LabelCheckJob) => void
  /** 列表读到的「现在还有几帧没处理」：在标注工作台改好了一帧回来，汇总里的数靠它跟上。 */
  onOpen: (open: number) => void
  /** 按模型改了（或改回了）这一帧的标注文件。 */
  onLabelsChanged: (videoKey: string, index: number) => void
  /** 读列表之前先等它：标注工作台最后一次改动可能还在保存的路上，存完再读，读到的才是改过之后的。 */
  beforeRead: () => Promise<void>
  onError: (message: string) => void
}) {
  const [page, setPage] = useState<LabelCheckFrames | null>(null)
  /** 读到过几页：放大看着翻页时，用它认出「翻页之后读到的那一页」。 */
  const [fetched, setFetched] = useState(0)
  const [loading, setLoading] = useState(false)
  /** 再读一遍：quiet 的不显示「正在读取」（定时重读、处理之后补读的），页面不闪。 */
  const [reading, setReading] = useState({ n: 0, quiet: false })
  /** 放大看的那一帧：记的是帧本身，列表重读后它挪了位置也还是它。 */
  const [zoomed, setZoomed] = useState<LabelCheckFrame | null>(null)
  /** 正在处理的帧。 */
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set())
  /** 放大看着翻过了这一页的头、尾：翻到的那一页读到以后，开它的第一帧（最后一帧）。 */
  const [arriving, setArriving] = useState<{ which: 'first' | 'last'; offset: number; since: number } | null>(null)
  /** 从标注工作台回来时翻到的那一帧：闪一下。 */
  const [marked, setMarked] = useState<string | null>(null)
  /** 放大看的那一帧最近一次在这一页的第几个：它不在这一页上了（处理完、重读后不列了）时，从这里接着换帧。 */
  const [seat, setSeat] = useState(0)
  /** 处理完一帧要接着看下一帧：加一。等处理的结果画到页面上再换，换到哪一帧要按处理之后的列表算。 */
  const [advance, setAdvance] = useState(0)
  const top = useRef<HTMLElement>(null)
  const working = useRef(new Set<string>())
  /** 处理成了几次：读列表的请求发出去以后又处理过的话，它读到的可能是处理之前的样子，不能用。 */
  const acted = useRef(0)
  const shown = useRef({ filter, offset })
  const active = isCheckingLabels(job)

  const reread = useCallback((quiet: boolean) => setReading(current => ({ n: current.n + 1, quiet })), [])

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => reread(true), LIVE_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [active, reread])

  // active 也在里面：检查结束时再读一次，最后比出来的几帧才不会漏
  useEffect(() => {
    const controller = new AbortController()
    const before = acted.current
    const moved = shown.current.filter !== filter || shown.current.offset !== offset
    shown.current = { filter, offset }
    if (moved || !reading.quiet) setLoading(true)
    beforeRead()
      .then(() => (controller.signal.aborted ? null : listLabelCheckFrames(filter, offset, PAGE_SIZE, controller.signal)))
      .then(next => {
        if (next === null) return
        if (before !== acted.current) { // 读的时候又处理过一帧：这一份可能是之前的样子，再读
          reread(true)
          return
        }
        setPage(next)
        setFetched(value => value + 1)
        setLoading(false)
        if (next.open !== null) onOpen(next.open)
      })
      .catch(error => {
        if (isAbort(error)) return
        onError(errorMessage(error))
        setLoading(false)
      })
    return () => controller.abort()
  }, [filter, offset, reading, active, beforeRead, onOpen, onError, reread])

  // 翻过了头（列表变短了）：回到最后一页
  const total = page?.total ?? null
  const count = page?.frames.length ?? 0
  useEffect(() => {
    if (total !== null && count === 0 && total > 0 && offset > 0) onOffset(Math.floor((total - 1) / PAGE_SIZE) * PAGE_SIZE)
  }, [total, count, offset, onOffset])

  const frames = page?.frames ?? []
  // 放大看的那一帧现在在这一页的第几个；在的话用新读到的那份。不在这一页上（-1）：只看没处理的时，处理完的帧
  // 重读以后就不列了，这时它原来的位置上是它后面的那一帧，上一帧、下一帧从那里接着走
  const at = zoomed ? frames.findIndex(frame => idOf(frame) === idOf(zoomed)) : -1
  const opened = at >= 0 ? frames[at] : zoomed
  useEffect(() => { if (at >= 0) setSeat(at) }, [at])
  const nextAt = at >= 0 ? at + 1 : seat
  const prevAt = at >= 0 ? at - 1 : Math.min(seat, frames.length) - 1
  /** 后面还有页。 */
  const more = page !== null && offset + frames.length < page.total
  // 「只看没处理的」开着时，这一页处理掉的几帧已经不在后端那张列表里了：下一页从少这么多的地方开始
  const settled = filter.openOnly ? frames.filter(frame => !stillOpen(frame, filter)).length : 0
  const forward = offset + PAGE_SIZE - settled

  /** 处理一帧的几处差异；做成了为 true。 */
  const act = useCallback(async (frame: LabelCheckFrame, action: LabelFixAction, ids?: readonly number[]) => {
    const id = idOf(frame)
    if (working.current.has(id)) return false
    working.current.add(id)
    setBusy(new Set(working.current))
    try {
      const change = await changeLabelCheckFrame(frame.videoKey, frame.index, action, ids)
      acted.current += 1
      const put = (entry: LabelCheckFrame) => (idOf(entry) === id ? change.frame : entry)
      setPage(current => current && { ...current, frames: current.frames.map(put) })
      setZoomed(current => current && put(current))
      onJob(change.job)
      if (action !== 'keep') onLabelsChanged(frame.videoKey, frame.index)
      return true
    } catch (error) {
      onError(errorMessage(error))
      reread(true) // 多半是这一帧在别处变了：读一遍，看它现在的样子
      return false
    } finally {
      working.current.delete(id)
      setBusy(new Set(working.current))
    }
  }, [onJob, onLabelsChanged, onError, reread])

  const turn = (next: number) => {
    if (next === offset) reread(false) // 这一页的都处理完了（只看没处理的）：原地再读，读到的就是后面的那些
    else onOffset(next)
    top.current?.scrollIntoView({ block: 'start', behavior: 'auto' })
  }

  // 放大看着换帧：到了这一页的头、尾就接着翻页
  const view = useRef({ frames, nextAt, prevAt, more, forward, offset, fetched })
  useEffect(() => { view.current = { frames, nextAt, prevAt, more, forward, offset, fetched } })
  const step = useCallback((by: -1 | 1) => {
    const now = view.current
    const target = now.frames[by === 1 ? now.nextAt : now.prevAt]
    if (target) {
      setZoomed(target)
      return
    }
    const next = by === 1 ? (now.more ? now.forward : null) : now.offset > 0 ? Math.max(0, now.offset - PAGE_SIZE) : null
    if (next === null) return
    setArriving({ which: by === 1 ? 'first' : 'last', offset: next, since: now.fetched })
    if (next === now.offset) reread(false)
    else onOffset(next)
  }, [onOffset, reread])
  useEffect(() => {
    if (!arriving || !page || fetched <= arriving.since || page.offset !== arriving.offset) return
    const target = arriving.which === 'first' ? page.frames[0] : page.frames[page.frames.length - 1]
    setArriving(null)
    if (target) setZoomed(target)
  }, [arriving, page, fetched])
  // 处理完接着看下一帧。在这里（处理的结果已经画上、上面的 view 也是新的）而不是处理一返回就换：只看没处理的
  // 时，这一页最后一帧处理完，下一页从哪儿开始要把它也算进去，早一步换就会漏掉一帧
  const stepNow = useRef(step)
  useEffect(() => { stepNow.current = step })
  useEffect(() => { if (advance > 0) stepNow.current(1) }, [advance])

  // 从标注工作台回来：翻到去之前看的那一帧，当时放大看着的接着放大看
  useEffect(() => {
    if (!focus || !page || loading) return
    onFocusTaken()
    const target = page.frames.find(frame => frame.videoKey === focus.videoKey && frame.index === focus.index)
    if (!target) return
    setMarked(idOf(target))
    if (focus.zoomed) setZoomed(target)
    top.current?.querySelector(`[data-frame="${CSS.escape(idOf(target))}"]`)?.scrollIntoView({ block: 'center' })
  }, [focus, page, loading, onFocusTaken])

  const videoName = (key: string) => videos.find(video => video.key === key)?.name ?? key
  const narrowed = filter.kind !== null || filter.classId !== null || filter.videoKey !== null
  const filtered = narrowed || filter.openOnly
  // 只列有差异的类别；筛选里选着的那个即使没有也留着，不然下拉框对不上
  const classChoices = job.classes.filter(entry => classDifferences(entry) > 0 || entry.classId === filter.classId)
  const left = openText(job)

  return (
    <section ref={top} className="mg-panel lc-list" aria-label="和模型对不上的帧" aria-busy={loading}>
      <div className="mg-panel-heading">
        <div>
          <h2>和模型对不上的帧{left && <small className="lc-left" role="status">{left}</small>}</h2>
          <p className="lc-subtitle">
            差得多的在前。图上只画对不上的框：<span className="lc-key lc-key-label" aria-hidden="true" />实线是标注的框，
            <span className="lc-key lc-key-found" aria-hidden="true" />虚线是模型的框；编号和图下面的清单一样。
            每一处可以直接按模型的改，或标明不改，都能撤销。
          </p>
        </div>
        {loading && <LoaderCircle size={14} className="spin" aria-label="正在读取" />}
      </div>

      <div className="lc-filters">
        <div className="lc-control">
          <span className="lc-control-label" id="lc-kind-label">差异</span>
          <div className="segmented lc-seg" role="group" aria-labelledby="lc-kind-label">
            <button type="button" className={filter.kind === null ? 'selected' : undefined} aria-pressed={filter.kind === null}
              onClick={() => onFilter({ ...filter, kind: null })}>全部</button>
            {DIFFERENCE_KINDS.map(kind => (
              <button key={kind} type="button" className={filter.kind === kind ? 'selected' : undefined}
                aria-pressed={filter.kind === kind} title={KIND_NOTES[kind]} onClick={() => onFilter({ ...filter, kind })}>
                <i className="lc-swatch" style={{ background: KIND_COLORS[kind] }} aria-hidden="true" />{DIFFERENCE_LABELS[kind]}
              </button>
            ))}
          </div>
        </div>
        <label className="lc-select">类别
          <select value={filter.classId ?? ''}
            onChange={event => onFilter({ ...filter, classId: event.target.value === '' ? null : Number(event.target.value) })}>
            <option value="">全部类别</option>
            {classChoices.map(entry => (
              <option key={entry.classId} value={entry.classId}>
                {nameOfClass(classes, entry.classId)}（{classDifferences(entry)} 处）
              </option>
            ))}
          </select>
        </label>
        {job.videoKeys.length > 1 && (
          <label className="lc-select">视频
            <select value={filter.videoKey ?? ''}
              onChange={event => onFilter({ ...filter, videoKey: event.target.value === '' ? null : event.target.value })}>
              <option value="">全部视频</option>
              {job.videoKeys.map(key => <option key={key} value={key}>{videoName(key)}</option>)}
            </select>
          </label>
        )}
        <label className="lc-toggle" title="处理过的（按模型改了、标明不改，或在标注工作台改好了）不列">
          <input type="checkbox" checked={filter.openOnly}
            onChange={event => onFilter({ ...filter, openOnly: event.target.checked })} />
          只看没处理的
        </label>
        {filtered && <button type="button" className="mg-text-button" onClick={() => onFilter(NO_CHECK_FILTER)}>清除筛选</button>}
      </div>

      {!page ? <p className="lc-empty">正在读取…</p>
        : frames.length === 0 ? (
          <p className="lc-empty">
            {filter.openOnly && !narrowed && job.differing > 0 ? '对不上的帧都处理过了。去掉「只看没处理的」可以再看它们。'
              : filtered ? '没有符合筛选的帧。'
                : active ? '还没有比出对不上的帧。'
                  : job.done === 0 ? '一帧都还没比。'
                    : '比过的帧，标注和模型全都对得上。'}
          </p>
        ) : (
          <ul className={`lc-grid${loading ? ' lc-refreshing' : ''}`}>
            {frames.map(frame => (
              <FrameCard key={idOf(frame)} frame={frame} videoName={videoName(frame.videoKey)}
                shape={shapeOf(videos.find(video => video.key === frame.videoKey))} classes={classes}
                busy={busy.has(idOf(frame))} marked={marked === idOf(frame)} onZoom={() => setZoomed(frame)}
                onAnnotate={() => onAnnotate(frame.videoKey, frame.index, false)}
                onAct={(action, ids) => void act(frame, action, ids)} />
            ))}
          </ul>
        )}

      {page && page.total > 0 && frames.length > 0 && (
        <div className="lc-pager">
          <span>{pageText(page.offset, frames.length, page.total)}</span>
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={offset === 0 || loading}
            onClick={() => turn(Math.max(0, offset - PAGE_SIZE))}>
            <ChevronLeft size={14} />上一页
          </button>
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={!more || loading} onClick={() => turn(forward)}>
            下一页<ChevronRight size={14} />
          </button>
        </div>
      )}

      {opened && (
        <FrameZoom frame={opened} videoName={videoName(opened.videoKey)}
          shape={shapeOf(videos.find(video => video.key === opened.videoKey))} classes={classes} busy={busy.has(idOf(opened))}
          place={at >= 0 && page ? `第 ${page.offset + at + 1} / ${page.total} 帧` : ''}
          before={prevAt >= 0 || offset > 0} after={nextAt < frames.length || more}
          upcoming={frames[nextAt] ?? null}
          onAct={(action, ids, then) => void act(opened, action, ids).then(done => {
            if (done && then) setAdvance(value => value + 1)
          })}
          onStep={step} onAnnotate={() => onAnnotate(opened.videoKey, opened.index, true)} onClose={() => setZoomed(null)} />
      )}
    </section>
  )
}
