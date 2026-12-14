import { ArrowRight, Check, History, Undo2 } from 'lucide-react'
import { frameFileName } from '../../entities/frame'
import { DIFFERENCE_LABELS, openDifferences, type LabelCheckFrame, type LabelFixAction } from '../../entities/label-check'
import type { LabelClass } from '../../entities/label-class'
import { FrameShot } from './FrameShot'
import { KIND_COLORS, KIND_INK, applyNote, applyText, differenceText, handledText, ratio } from './format'

/** 分数怎么来的，鼠标停在上面时说。 */
export const SCORE_NOTE = '检查时这一帧差多少：各处差异加起来。漏标、类别不同按模型的置信度算，多标算 1，没对齐按 1 − 重叠。'
  + '越大越值得先看；之后处理了也不变，列表的顺序不会跳'

/** 处理一帧的几处差异；ids 不给：这一帧里能做这个动作的每一处。 */
export type OnAct = (action: LabelFixAction, ids?: readonly number[]) => void

/**
 * 一帧里每一处差异，编号和图上的一样。没处理的后面是两个按钮：按模型的改（按钮上写着会怎么改）、不改；处理过的
 * 写着怎么处理的，可以撤销。
 */
export function DifferenceList({ frame, classes, busy, onAct }: {
  frame: LabelCheckFrame
  classes: readonly LabelClass[]
  /** 这一帧正在处理：按钮先不能点。 */
  busy: boolean
  onAct: OnAct
}) {
  return (
    <ol className="lc-diffs">
      {frame.differences.map((difference, position) => {
        const open = difference.state === 'open'
        return (
          <li key={difference.id} className={open ? undefined : 'lc-diff-done'}>
            <i className="lc-num" style={{ background: KIND_COLORS[difference.kind], color: KIND_INK[difference.kind] }}>
              {position + 1}
            </i>
            <span className="lc-diff-text"><b>{DIFFERENCE_LABELS[difference.kind]}</b>{differenceText(difference, classes)}</span>
            <span className="lc-diff-actions">
              {open ? (
                <>
                  <button type="button" className="lc-act lc-act-apply" disabled={busy} title={applyNote(difference, classes)}
                    onClick={() => onAct('apply', [difference.id])}>
                    {applyText(difference, classes)}
                  </button>
                  <button type="button" className="lc-act" disabled={busy} title="标注没错：这一处不改"
                    onClick={() => onAct('keep', [difference.id])}>
                    不改
                  </button>
                </>
              ) : (
                <>
                  <em className={`lc-handled lc-handled-${difference.state}`}>{handledText(difference, classes)}</em>
                  <button type="button" className="lc-act lc-act-undo" disabled={busy}
                    title={difference.state === 'applied' ? '把标注改回去' : '重新算没处理'}
                    aria-label={`撤销第 ${position + 1} 处`} onClick={() => onAct('undo', [difference.id])}>
                    <Undo2 size={12} aria-hidden="true" />撤销
                  </button>
                </>
              )}
            </span>
          </li>
        )
      })}
    </ol>
  )
}

/** 这一帧没有差异可列时说明为什么；还列着差异时不显示。 */
export function FrameNote({ frame }: { frame: LabelCheckFrame }) {
  if (frame.gone) {
    return (
      <p className="lc-changed"><History size={13} aria-hidden="true" />这一帧已经删掉、跳过，或标注读不出来了：这里没有可处理的。</p>
    )
  }
  if (frame.differences.length === 0) {
    return <p className="lc-settled"><Check size={13} aria-hidden="true" />这一帧的标注改过了，现在和模型对得上。</p>
  }
  return null
}

/**
 * 和模型对不上的一帧：图上画出对不上的框，下面逐处写明，每一处可以直接按模型的改或标明不改。点图放大看；要自己
 * 动手画的，「去标注工作台改这一帧」。
 */
export function FrameCard({ frame, videoName, shape, classes, busy, marked, onZoom, onAnnotate, onAct }: {
  frame: LabelCheckFrame
  videoName: string
  /** 图片的宽 ÷ 高（来自视频的尺寸）；不知道时为 null。 */
  shape: number | null
  classes: readonly LabelClass[]
  /** 这一帧正在处理：按钮先不能点。 */
  busy: boolean
  /** 刚从标注工作台回来，去之前看的就是这一帧：闪一下，好找。 */
  marked: boolean
  onZoom: () => void
  onAnnotate: () => void
  onAct: OnAct
}) {
  const file = frameFileName(frame.videoKey, frame.index)
  const open = openDifferences(frame).length
  return (
    <li className={`lc-card${open === 0 ? ' lc-card-done' : ''}${marked ? ' lc-card-marked' : ''}`}
      data-frame={`${frame.videoKey}/${frame.index}`}>
      <button type="button" className="lc-card-picture" onClick={onZoom} title="放大看" aria-label={`放大看 ${file}`}>
        <FrameShot frame={frame} ratio={shape} maxHeight={300} />
      </button>
      <div className="lc-card-body">
        <div className="lc-card-head">
          <span className="lc-card-name">
            <strong title={videoName}>{videoName}</strong>
            <code title="图片的文件名：在标注工作台里可以按它搜索">{file}</code>
          </span>
          <span className="lc-card-marks">
            {open === 0 && frame.differences.length > 0 && !frame.gone && (
              <span className="lc-done-chip"><Check size={12} aria-hidden="true" />处理过了</span>
            )}
            <span className="lc-score" title={SCORE_NOTE}>差 {ratio(frame.score)}</span>
          </span>
        </div>
        <FrameNote frame={frame} />
        {!frame.gone && <DifferenceList frame={frame} classes={classes} busy={busy} onAct={onAct} />}
        <div className="lc-card-actions">
          {open > 1 && (
            <>
              <button type="button" className="mg-btn mg-small mg-primary" disabled={busy}
                title="这一帧没处理的每一处都按模型的改" onClick={() => onAct('apply')}>
                全部按模型改
              </button>
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy}
                title="标注没错：这一帧没处理的每一处都不改" onClick={() => onAct('keep')}>
                都不改
              </button>
            </>
          )}
          <span className="lc-spacer" />
          {!frame.gone && (
            <button type="button" className="mg-text-button" onClick={onAnnotate}>
              去标注工作台改这一帧<ArrowRight size={13} aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </li>
  )
}
