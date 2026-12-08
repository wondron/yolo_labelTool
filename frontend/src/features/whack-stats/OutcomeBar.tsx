import { useRef, useState, type PointerEvent } from 'react'
import { RESULTS, RESULT_LABELS, type WhackResult } from '../../entities/whack'
import { count, sharePercent } from './format'
import { OUTCOME_COLORS, OUTCOME_INK, outcomeSummary, segmentsOf, type OutcomeCounts, type Segment } from './outcome'
import { textWidth } from './trend'
import { useWidth } from './useWidth'

/** The surface gap between two parts. */
const GAP = 2
const LABEL_SIZE = 12
/** Room a printed share needs on each side inside its block. */
const LABEL_PADDING = 7

interface Tip {
  segment: Segment
  x: number
  y: number
}

/**
 * The moles that showed up, split by result. thin (8px, no text) sits beside its figures, in a table row;
 * tall (28px) stands alone, each block printing its share where it fits. Hovering a part shows its number;
 * the same numbers are always in text nearby (a legend or a list), never only here.
 */
export function OutcomeBar({ counts, size, label }: {
  counts: OutcomeCounts
  size: 'thin' | 'tall'
  /** What the moles are, for screen readers: 「老鼠出现的 1,066 只」. */
  label: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  const [tip, setTip] = useState<Tip | null>(null)
  const segments = segmentsOf(counts)
  const gaps = GAP * Math.max(0, segments.length - 1)
  const room = Math.max(0, width - gaps)

  // The tip sits over the part itself
  const show = (segment: Segment) => (event: PointerEvent<HTMLSpanElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    setTip({ segment, x: box.left + box.width / 2, y: box.top })
  }

  return (
    // Only the tall bar prints shares, so only it is measured
    <div ref={size === 'tall' ? ref : undefined} className={`ws-obar ws-obar-${size}`} role="img"
      aria-label={`${label}：${outcomeSummary(counts)}`}
      onPointerLeave={() => setTip(null)}>
      {segments.map(segment => {
        const text = sharePercent(segment.share)
        const fits = size === 'tall' && width > 0 && textWidth(text, LABEL_SIZE) + LABEL_PADDING * 2 <= room * segment.share
        return (
          <span key={segment.result}
            className={`ws-obar-part${tip?.segment.result === segment.result ? ' ws-obar-hover' : ''}`}
            style={{
              width: `calc((100% - ${gaps}px) * ${segment.share})`,
              background: OUTCOME_COLORS[segment.result],
              color: OUTCOME_INK[segment.result],
            }}
            onPointerEnter={show(segment)}>
            {fits && <span className="ws-obar-text">{text}</span>}
          </span>
        )
      })}
      {tip && (
        <div className="ws-tip" role="tooltip" style={{ left: tip.x, top: tip.y }}>
          <strong>{count(tip.segment.count)} 只 · {sharePercent(tip.segment.share)}</strong>
          <span>{RESULT_LABELS[tip.segment.result]}</span>
        </div>
      )}
    </div>
  )
}

/** A key per result, in the order the bars draw them; with counts, each name carries its number. */
export function OutcomeLegend({ counts, notes }: {
  counts?: OutcomeCounts
  /** A word after a result's name, such as 不计入统计. */
  notes?: Partial<Record<WhackResult, string>>
}) {
  return (
    <ul className="ws-olegend" aria-label="结果图例">
      {RESULTS.map(result => (
        <li key={result}>
          <i className="ws-swatch" style={{ background: OUTCOME_COLORS[result] }} />
          <span>{RESULT_LABELS[result]}</span>
          {counts && <strong>{count(counts[result])}</strong>}
          {notes?.[result] && <small>{notes[result]}</small>}
        </li>
      ))}
    </ul>
  )
}
