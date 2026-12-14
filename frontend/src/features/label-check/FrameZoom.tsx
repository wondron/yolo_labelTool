import { useEffect, useRef } from 'react'
import { ArrowRight, ChevronLeft, ChevronRight } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { frameFileName, frameImageUrl } from '../../entities/frame'
import { openDifferences, type LabelCheckFrame, type LabelFixAction } from '../../entities/label-check'
import type { LabelClass } from '../../entities/label-class'
import { DifferenceList, FrameNote, SCORE_NOTE } from './FrameCard'
import { FrameShot } from './FrameShot'
import { ratio } from './format'

/**
 * 放大看一帧，并在这里把它处理掉，不用关了再点：每一处可以单独按模型改或不改；A 把这一帧没处理的都按模型改，
 * S 都不改，这两个做完就到下一帧（没有要处理的时候它们只是到下一帧）；← → 换帧，到这一页的头、尾会接着翻页；
 * E 去标注工作台改这一帧。
 */
export function FrameZoom({
  frame, videoName, shape, classes, busy, place, before, after, upcoming, onAct, onStep, onAnnotate, onClose,
}: {
  frame: LabelCheckFrame
  videoName: string
  /** 图片的宽 ÷ 高（来自视频的尺寸）；不知道时为 null。 */
  shape: number | null
  classes: readonly LabelClass[]
  /** 这一帧正在处理：按钮和快捷键先不管用。 */
  busy: boolean
  /** 「第 3 / 57 帧」；不知道它在列表的第几帧时为空串。 */
  place: string
  /** 前面、后面还有没有帧（别的页上的也算）。 */
  before: boolean
  after: boolean
  /** 这一页上的下一帧：先把它的图片读进来，换过去时不用等。 */
  upcoming: LabelCheckFrame | null
  /** 处理这一帧的几处差异（ids 不给：每一处能做这个动作的）；then：做成了以后到下一帧。 */
  onAct: (action: LabelFixAction, ids: readonly number[] | undefined, then: boolean) => void
  onStep: (by: -1 | 1) => void
  onAnnotate: () => void
  onClose: () => void
}) {
  const open = openDifferences(frame).length

  // 这一帧所有没处理的；没有要处理的时候只是到下一帧，一路按同一个键就能往下走
  const all = (action: LabelFixAction) => {
    if (busy) return
    if (open > 0) onAct(action, undefined, true)
    else if (after) onStep(1)
  }
  const keys = useRef<(event: KeyboardEvent) => void>(() => {})
  useEffect(() => {
    keys.current = event => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return
      const key = event.key.toLowerCase()
      if (key === 'arrowleft') { if (before) onStep(-1) }
      else if (key === 'arrowright') { if (after) onStep(1) }
      else if (key === 'a') all('apply')
      else if (key === 's') all('keep')
      else if (key === 'e') { if (!frame.gone) onAnnotate() }
      else return
      event.preventDefault()
    }
  })
  useEffect(() => {
    const listen = (event: KeyboardEvent) => keys.current(event)
    window.addEventListener('keydown', listen)
    return () => window.removeEventListener('keydown', listen)
  }, [])

  const ahead = upcoming ? frameImageUrl(upcoming.videoKey, upcoming.index) : null
  useEffect(() => {
    if (ahead) new Image().src = ahead
  }, [ahead])

  return (
    <Dialog wide title={frameFileName(frame.videoKey, frame.index)} onClose={onClose}>
      <div className="dialog-content lc-zoom">
        <div className="lc-zoom-picture">
          <FrameShot key={`${frame.videoKey}/${frame.index}`} frame={frame} ratio={shape}
            maxHeight={Math.max(240, Math.round(window.innerHeight * 0.56))} />
        </div>
        <div className="lc-zoom-head">
          <strong>{videoName}</strong>
          <span className="lc-card-marks">
            {place && <span className="lc-place">{place}</span>}
            <span className="lc-score" title={SCORE_NOTE}>差 {ratio(frame.score)}</span>
          </span>
        </div>
        <FrameNote frame={frame} />
        {!frame.gone && (
          <DifferenceList frame={frame} classes={classes} busy={busy} onAct={(action, ids) => onAct(action, ids, false)} />
        )}
        <div className="dialog-actions lc-zoom-actions">
          <button type="button" className="mg-btn mg-secondary" disabled={!before} title="上一帧（←）" onClick={() => onStep(-1)}>
            <ChevronLeft size={15} />上一帧
          </button>
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={!after} title="下一帧（→）"
            onClick={() => onStep(1)}>
            下一帧<ChevronRight size={15} />
          </button>
          <span className="lc-spacer" />
          {open > 0 && (
            <>
              <button type="button" className="mg-btn mg-secondary" disabled={busy}
                title="标注没错：这一帧没处理的都不改，然后看下一帧（S）" onClick={() => all('keep')}>
                {open > 1 ? '都不改' : '不改'}<kbd>S</kbd>
              </button>
              <button type="button" className="mg-btn mg-primary" disabled={busy}
                title="这一帧没处理的都按模型的改，然后看下一帧（A）" onClick={() => all('apply')}>
                {open > 1 ? '全部按模型改' : '按模型改'}<kbd>A</kbd>
              </button>
            </>
          )}
          {!frame.gone && (
            <button type="button" className="mg-btn mg-secondary" title="到标注工作台改这一帧（E）" onClick={onAnnotate}>
              去标注工作台改这一帧<ArrowRight size={15} />
            </button>
          )}
        </div>
        <p className="lc-keys">
          键盘：<kbd>A</kbd> 按模型改，看下一帧 · <kbd>S</kbd> 不改，看下一帧 · <kbd>←</kbd><kbd>→</kbd> 换帧 ·
          <kbd>E</kbd> 去标注工作台 · <kbd>Esc</kbd> 关闭
        </p>
      </div>
    </Dialog>
  )
}
