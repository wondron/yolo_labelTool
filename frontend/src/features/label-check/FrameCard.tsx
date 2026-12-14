import { ArrowRight, History } from 'lucide-react'
import { frameFileName } from '../../entities/frame'
import { DIFFERENCE_LABELS, type LabelCheckFrame } from '../../entities/label-check'
import type { LabelClass } from '../../entities/label-class'
import { FrameShot } from './FrameShot'
import { KIND_COLORS, KIND_INK, differenceText, ratio } from './format'

/** 分数怎么来的，鼠标停在上面时说。 */
export const SCORE_NOTE = '这一帧差多少：各处差异加起来。漏标、类别不同按模型的置信度算，多标算 1，没对齐按 1 − 重叠。越大越值得先看'

/** 一帧里每一处差异，编号和图上的一样。 */
export function DifferenceList({ frame, classes }: { frame: LabelCheckFrame; classes: readonly LabelClass[] }) {
  return (
    <ol className="lc-diffs">
      {frame.differences.map((difference, position) => (
        <li key={position}>
          <i className="lc-num" style={{ background: KIND_COLORS[difference.kind], color: KIND_INK[difference.kind] }}>
            {position + 1}
          </i>
          <span><b>{DIFFERENCE_LABELS[difference.kind]}</b>{differenceText(difference, classes)}</span>
        </li>
      ))}
    </ol>
  )
}

/** 检查之后改过的帧上的提醒。 */
export function ChangedNote() {
  return (
    <p className="lc-changed"><History size={13} aria-hidden="true" />检查之后这一帧的标注改过了，下面是改之前比出来的；重新检查才知道还差不差。</p>
  )
}

/**
 * 和模型对不上的一帧：图上画出对不上的框，下面逐处写明。点图放大看，「去标注」到标注工作台改这一帧。
 */
export function FrameCard({ frame, videoName, shape, classes, onZoom, onAnnotate }: {
  frame: LabelCheckFrame
  videoName: string
  /** 图片的宽 ÷ 高（来自视频的尺寸）；不知道时为 null。 */
  shape: number | null
  classes: readonly LabelClass[]
  onZoom: () => void
  onAnnotate: () => void
}) {
  const file = frameFileName(frame.videoKey, frame.index)
  return (
    <li className={`lc-card${frame.changed ? ' lc-card-changed' : ''}`}>
      <button type="button" className="lc-card-picture" onClick={onZoom} title="放大看" aria-label={`放大看 ${file}`}>
        <FrameShot frame={frame} ratio={shape} maxHeight={300} />
      </button>
      <div className="lc-card-body">
        <div className="lc-card-head">
          <span className="lc-card-name">
            <strong title={videoName}>{videoName}</strong>
            <code title="图片的文件名：在标注工作台里可以按它搜索">{file}</code>
          </span>
          <span className="lc-score" title={SCORE_NOTE}>差 {ratio(frame.score)}</span>
        </div>
        {frame.changed && <ChangedNote />}
        <DifferenceList frame={frame} classes={classes} />
        <div className="lc-card-actions">
          <button type="button" className="mg-text-button" onClick={onAnnotate}>
            去标注工作台改这一帧<ArrowRight size={13} aria-hidden="true" />
          </button>
        </div>
      </div>
    </li>
  )
}
