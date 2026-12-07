import { useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode, type RefObject } from 'react'
import {
  niceScale, runsOf, shareScale, textWidth, tickIndices, type Band, type Scale, type TrendColumn, type TrendSpan,
} from './trend'

/** One line of a chart: a value (or a gap) per column, optionally with a band around it. */
export interface ChartLine {
  key: string
  label: string
  color: string
  values: readonly (number | null)[]
  bands?: readonly (Band | null)[] | null
}

function useWidth(ref: RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    setWidth(Math.floor(element.clientWidth))
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(entries => {
      const next = Math.floor(entries[0]?.contentRect.width ?? 0)
      setWidth(current => (current === next ? current : next))
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return width
}

const TICK_SIZE = 11
/** Up to this many columns every value gets a dot: a few values read as points, not as the bends of a line. */
const FEW_COLUMNS = 12

/**
 * A line chart over pieces of time: one baseline at 0, hairline grid, 2px lines, a dot where a value has no
 * neighbour to join. The pointer (or ←/→ when focused) moves a crosshair from column to column; a click
 * (or Enter) picks the column. Separators mark where one stretch (a session, a run of hours) ends.
 */
export function TrendChart({
  columns, spans = [], lines, share = false, integer = false, format, height, compact = false, hover, onHover,
  picked = null, onPick, tooltip, describe, label, endLabels = false,
}: {
  columns: readonly TrendColumn[]
  /** Sessions named under the time ticks. */
  spans?: readonly TrendSpan[]
  lines: readonly ChartLine[]
  /** A share: the scale is always 0–100%. */
  share?: boolean
  /** Whole-number ticks. */
  integer?: boolean
  format: (value: number) => string
  /** Of the whole chart, axis labels included. */
  height: number
  /** A small multiple: fewer ticks, no floating readout. */
  compact?: boolean
  hover: number | null
  onHover: (index: number | null) => void
  picked?: number | null
  onPick?: (index: number) => void
  /** The floating readout at the hovered column. */
  tooltip?: (index: number) => ReactNode
  /** What a screen reader hears at the hovered column. */
  describe: (index: number) => string
  label: string
  /** Name each line at its last point. */
  endLabels?: boolean
}) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  const count = columns.length

  const highest = Math.max(0, ...lines.flatMap(line => [
    ...line.values.filter((value): value is number => value !== null),
    ...(line.bands ?? []).flatMap(band => (band ? [band.high] : [])),
  ]))
  const scale: Scale = share ? shareScale(compact) : niceScale(highest, compact ? 2 : 4, integer)
  const tickLabels = scale.ticks.map(format)

  const top = compact ? 8 : 12
  const bottom = compact ? 20 : spans.length > 0 ? 44 : 26
  const left = Math.ceil(Math.max(...tickLabels.map(text => textWidth(text, TICK_SIZE)))) + 10
  const ends = endLabels ? lastPoints(lines) : []
  const right = ends.length > 0 ? Math.ceil(Math.max(...ends.map(end => textWidth(end.label, 12)))) + 16 : 10
  const plotWidth = Math.max(1, width - left - right)
  const plotHeight = Math.max(1, height - top - bottom)
  const step = plotWidth / Math.max(count, 1)
  const x = (index: number) => left + (index + 0.5) * step
  const y = (value: number) => top + plotHeight * (1 - Math.min(value, scale.top) / scale.top)
  const baseline = top + plotHeight

  const ticks = width > 0 ? tickIndices(columns, plotWidth, compact ? 28 : 10) : []
  // A label wider than its room near an edge slides inwards instead of being cut off
  const tickX = (index: number) => {
    const half = textWidth(columns[index].tick, TICK_SIZE) / 2
    return Math.min(Math.max(x(index), half + 1), width - half - 1)
  }

  // End labels only when they stay apart: nudging them off their lines would detach them
  const endsApart = ends.every((end, index) => ends.slice(index + 1).every(other => Math.abs(y(end.value) - y(other.value)) >= 14))

  // Pointer and click events alike (a PointerEvent is a MouseEvent)
  const indexAt = (event: MouseEvent<SVGRectElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    return Math.min(count - 1, Math.max(0, Math.floor((event.clientX - box.left) / step)))
  }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (count === 0) return
    let next: number | null = hover
    if (event.key === 'ArrowRight') next = hover === null ? 0 : Math.min(count - 1, hover + 1)
    else if (event.key === 'ArrowLeft') next = hover === null ? count - 1 : Math.max(0, hover - 1)
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = count - 1
    else if (event.key === 'Escape') next = null
    else if ((event.key === 'Enter' || event.key === ' ') && hover !== null && onPick) {
      event.preventDefault()
      onPick(hover)
      return
    } else return
    event.preventDefault()
    onHover(next)
  }

  const flipped = hover !== null && x(hover) > width * 0.55
  return (
    <div ref={ref} className={`ws-chart${compact ? ' ws-chart-compact' : ''}`} style={{ height }} tabIndex={0}
      role="group" aria-label={label} onKeyDown={onKeyDown} onBlur={() => onHover(null)}>
      {width > 0 && count > 0 && (
        <svg width={width} height={height} aria-hidden="true">
          {picked !== null && picked < count && (
            <rect className="ws-chart-picked" x={left + picked * step} y={top} width={step} height={plotHeight} />
          )}
          {scale.ticks.map((tick, index) => (
            <g key={tick}>
              <line className={tick === 0 ? 'ws-chart-base' : 'ws-chart-grid'} x1={left} x2={left + plotWidth} y1={y(tick)} y2={y(tick)} />
              <text className="ws-chart-tick" x={left - 6} y={y(tick) + 4} textAnchor="end">{tickLabels[index]}</text>
            </g>
          ))}
          {columns.map((column, index) => (index > 0 && column.group !== columns[index - 1].group ? (
            <line key={index} className="ws-chart-sep" x1={left + index * step} x2={left + index * step} y1={top} y2={baseline} />
          ) : null))}
          {ticks.map(index => (
            <text key={index} className="ws-chart-tick" x={tickX(index)} y={baseline + 15} textAnchor="middle">{columns[index].tick}</text>
          ))}
          {spans.map(span => {
            const from = left + span.from * step + 3
            const to = left + (span.to + 1) * step - 3
            const fits = textWidth(span.label, TICK_SIZE) + 6 <= to - from
            return (
              <g key={span.from}>
                <line className="ws-chart-span" x1={from} x2={to} y1={baseline + 24} y2={baseline + 24} />
                {fits && <text className="ws-chart-span-label" x={(from + to) / 2} y={baseline + 38} textAnchor="middle">{span.label}</text>}
              </g>
            )
          })}
          {lines.map(line => line.bands && runsOf(line.bands.map(band => band !== null), columns)
            .map(run => {
              const bands = line.bands as readonly (Band | null)[]
              if (run.length === 1) {
                // A band with no neighbour: a short bar behind its dot
                const band = bands[run[0]] as Band
                const high = y(band.high)
                return <rect key={`${line.key}-band-${run[0]}`} className="ws-chart-band" fill={line.color} rx={2}
                  x={x(run[0]) - 4} y={high} width={8} height={Math.max(1, y(band.low) - high)} />
              }
              const upper = run.map(index => `${x(index).toFixed(1)},${y((bands[index] as Band).high).toFixed(1)}`)
              const lower = [...run].reverse().map(index => `${x(index).toFixed(1)},${y((bands[index] as Band).low).toFixed(1)}`)
              return <path key={`${line.key}-band-${run[0]}`} className="ws-chart-band" fill={line.color} d={`M${upper.join('L')}L${lower.join('L')}Z`} />
            }))}
          {lines.map(line => {
            const runs = runsOf(line.values.map(value => value !== null), columns)
            const point = (index: number) => `${x(index).toFixed(1)},${y(line.values[index] as number).toFixed(1)}`
            const dots = count <= FEW_COLUMNS ? runs.flat() : runs.filter(run => run.length === 1).map(([index]) => index)
            return (
              <g key={line.key}>
                <path className="ws-chart-line" stroke={line.color}
                  d={runs.filter(run => run.length > 1).map(run => `M${run.map(point).join('L')}`).join('')} />
                {dots.map(index => (
                  <circle key={index} className="ws-chart-dot" cx={x(index)} cy={y(line.values[index] as number)} r={4} fill={line.color} />
                ))}
              </g>
            )
          })}
          {endsApart && ends.map(end => (
            <text key={end.key} className="ws-chart-end" x={x(end.index) + 8} y={y(end.value) + 4}>{end.label}</text>
          ))}
          {hover !== null && hover < count && (
            <g>
              <line className="ws-chart-cross" x1={x(hover)} x2={x(hover)} y1={top} y2={baseline} />
              {lines.map(line => {
                const value = line.values[hover]
                return value === null ? null : <circle key={line.key} className="ws-chart-dot" cx={x(hover)} cy={y(value)} r={4} fill={line.color} />
              })}
            </g>
          )}
          <rect className="ws-chart-hit" x={left} y={0} width={plotWidth} height={height} fill="transparent"
            style={{ cursor: onPick ? 'pointer' : 'crosshair' }}
            onPointerMove={event => { const index = indexAt(event); if (index !== hover) onHover(index) }}
            onPointerLeave={() => onHover(null)}
            onClick={event => onPick?.(indexAt(event))} />
        </svg>
      )}
      {!compact && tooltip && hover !== null && hover < count && width > 0 && (
        <div className={`ws-chart-tip${flipped ? ' ws-chart-tip-left' : ''}`} style={{ left: x(hover), top }}>
          {tooltip(hover)}
        </div>
      )}
      <span className="sr-only" aria-live="polite">{hover !== null && hover < count ? describe(hover) : ''}</span>
    </div>
  )
}

function lastPoints(lines: readonly ChartLine[]): { key: string; label: string; index: number; value: number }[] {
  return lines.flatMap(line => {
    for (let index = line.values.length - 1; index >= 0; index -= 1) {
      const value = line.values[index]
      if (value !== null) return [{ key: line.key, label: line.label, index, value }]
    }
    return []
  })
}
