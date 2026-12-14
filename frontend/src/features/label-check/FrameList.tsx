import { useEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronLeft, ChevronRight, LoaderCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { frameFileName } from '../../entities/frame'
import { className as nameOfClass, type LabelClass } from '../../entities/label-class'
import {
  DIFFERENCE_KINDS, DIFFERENCE_LABELS, NO_CHECK_FILTER, classDifferences, isCheckingLabels, listLabelCheckFrames,
  type LabelCheckFilter, type LabelCheckFrame, type LabelCheckFrames, type LabelCheckJob,
} from '../../entities/label-check'
import type { Video } from '../../entities/video'
import { errorMessage, isAbort } from '../../shared/api'
import { ChangedNote, DifferenceList, FrameCard, SCORE_NOTE } from './FrameCard'
import { FrameShot } from './FrameShot'
import { KIND_COLORS, KIND_NOTES, pageText, ratio } from './format'

/** 一页列多少帧。 */
export const PAGE_SIZE = 24
/** 检查进行中，列表隔这么久重读一次：新比出来的会排进去。 */
const LIVE_REFRESH_MS = 3000

/** 视频的宽 ÷ 高：图片读出来之前先按它占位。 */
function shapeOf(video: Video | undefined): number | null {
  return video && video.width > 0 && video.height > 0 ? video.width / video.height : null
}

/**
 * 和模型对不上的帧，差得多的在前：可以只看一种差异、一个类别、一个视频。点图放大，「去标注」到标注工作台改。
 * 检查进行中也列：列的是已经比出来的。
 */
export function FrameList({ job, videos, classes, filter, offset, onFilter, onOffset, onAnnotate, onError }: {
  job: LabelCheckJob
  videos: readonly Video[]
  classes: readonly LabelClass[]
  filter: LabelCheckFilter
  /** 列表从第几帧开始（翻页）。 */
  offset: number
  onFilter: (filter: LabelCheckFilter) => void
  onOffset: (offset: number) => void
  onAnnotate: (videoKey: string, index: number) => void
  onError: (message: string) => void
}) {
  const [page, setPage] = useState<LabelCheckFrames | null>(null)
  const [loading, setLoading] = useState(false)
  const [tick, setTick] = useState(0)
  /** 放大看的那一帧：记的是帧本身，列表重读（检查进行中）后它挪了位置也还是它。 */
  const [zoomed, setZoomed] = useState<LabelCheckFrame | null>(null)
  const top = useRef<HTMLElement>(null)
  const active = isCheckingLabels(job)

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setTick(value => value + 1), LIVE_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [active])

  // active 也在里面：检查结束时再读一次，最后比出来的几帧才不会漏
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    listLabelCheckFrames(filter, offset, PAGE_SIZE, controller.signal)
      .then(next => { setPage(next); setLoading(false) })
      .catch(error => {
        if (isAbort(error)) return
        onError(errorMessage(error))
        setLoading(false)
      })
    return () => controller.abort()
  }, [filter, offset, tick, active, onError])

  // 翻过了头（列表变短了）：回到最后一页
  const total = page?.total ?? null
  const shown = page?.frames.length ?? 0
  useEffect(() => {
    if (total !== null && shown === 0 && total > 0 && offset > 0) onOffset(Math.floor((total - 1) / PAGE_SIZE) * PAGE_SIZE)
  }, [total, shown, offset, onOffset])

  const videoName = (key: string) => videos.find(video => video.key === key)?.name ?? key
  const filtered = filter.kind !== null || filter.classId !== null || filter.videoKey !== null
  // 只列有差异的类别；筛选里选着的那个即使没有也留着，不然下拉框对不上
  const classChoices = job.classes.filter(entry => classDifferences(entry) > 0 || entry.classId === filter.classId)
  const frames = page?.frames ?? []
  // 它现在在这一页的第几个（不在这一页时为 -1：上一帧、下一帧就不能用）；在的话用新读到的那份
  const at = zoomed ? frames.findIndex(frame => frame.videoKey === zoomed.videoKey && frame.index === zoomed.index) : -1
  const opened = at >= 0 ? frames[at] : zoomed

  const turn = (next: number) => {
    onOffset(next)
    top.current?.scrollIntoView({ block: 'start', behavior: 'auto' })
  }

  return (
    <section ref={top} className="mg-panel lc-list" aria-label="和模型对不上的帧" aria-busy={loading}>
      <div className="mg-panel-heading">
        <div>
          <h2>和模型对不上的帧</h2>
          <p className="lc-subtitle">
            差得多的在前。图上只画对不上的框：<span className="lc-key lc-key-label" aria-hidden="true" />实线是标注的框，
            <span className="lc-key lc-key-found" aria-hidden="true" />虚线是模型的框；编号和图下面的清单一样。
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
        {filtered && <button type="button" className="mg-text-button" onClick={() => onFilter(NO_CHECK_FILTER)}>清除筛选</button>}
      </div>

      {!page ? <p className="lc-empty">正在读取…</p>
        : frames.length === 0 ? (
          <p className="lc-empty">
            {filtered ? '没有符合筛选的帧。'
              : active ? '还没有比出对不上的帧。'
                : job.done === 0 ? '一帧都还没比。'
                  : '比过的帧，标注和模型全都对得上。'}
          </p>
        ) : (
          <ul className={`lc-grid${loading ? ' lc-refreshing' : ''}`}>
            {frames.map(frame => (
              <FrameCard key={`${frame.videoKey}/${frame.index}`} frame={frame} videoName={videoName(frame.videoKey)}
                shape={shapeOf(videos.find(video => video.key === frame.videoKey))} classes={classes}
                onZoom={() => setZoomed(frame)} onAnnotate={() => onAnnotate(frame.videoKey, frame.index)} />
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
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={offset + PAGE_SIZE >= page.total || loading}
            onClick={() => turn(offset + PAGE_SIZE)}>
            下一页<ChevronRight size={14} />
          </button>
        </div>
      )}

      {opened && (
        <Dialog wide title={frameFileName(opened.videoKey, opened.index)} onClose={() => setZoomed(null)}>
          <div className="dialog-content lc-zoom">
            <div className="lc-zoom-picture">
              <FrameShot key={`${opened.videoKey}/${opened.index}`} frame={opened}
                ratio={shapeOf(videos.find(video => video.key === opened.videoKey))}
                maxHeight={Math.max(240, Math.round(window.innerHeight * 0.58))} />
            </div>
            <div className="lc-zoom-head">
              <strong>{videoName(opened.videoKey)}</strong>
              <span className="lc-score" title={SCORE_NOTE}>差 {ratio(opened.score)}</span>
            </div>
            {opened.changed && <ChangedNote />}
            <DifferenceList frame={opened} classes={classes} />
            <div className="dialog-actions lc-zoom-actions">
              <button type="button" className="mg-btn mg-secondary" disabled={at <= 0} onClick={() => setZoomed(frames[at - 1])}>
                <ChevronLeft size={15} />上一帧
              </button>
              <button type="button" className="mg-btn mg-secondary" disabled={at < 0 || at >= frames.length - 1}
                onClick={() => setZoomed(frames[at + 1])}>
                下一帧<ChevronRight size={15} />
              </button>
              <span className="lc-spacer" />
              <button type="button" className="mg-btn mg-primary" data-dialog-initial-focus
                onClick={() => onAnnotate(opened.videoKey, opened.index)}>
                去标注工作台改这一帧<ArrowRight size={15} />
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </section>
  )
}
