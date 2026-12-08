import { useState, type FocusEvent, type PointerEvent } from 'react'
import type { WhackHistogramBin } from '../../entities/whack'

/** One column: taps `from`..`to` (equal unless the range had to be grouped), and how many moles took that. */
export interface Column {
  from: number
  to: number
  count: number
  /** Holds the mode. */
  mode: boolean
}

/**
 * Columns from min to max taps, empty ones included so the shape is honest; a wide range is grouped
 * into ranges of equal width so no column gets thinner than the gap between them.
 */
export function columnsOf(bins: readonly WhackHistogramBin[], mode: number | null, maxColumns: number): Column[] {
  if (bins.length === 0) return []
  const low = Math.min(...bins.map(bin => bin.clicks))
  const high = Math.max(...bins.map(bin => bin.clicks))
  const width = Math.max(1, Math.ceil((high - low + 1) / maxColumns))
  const columns: Column[] = []
  for (let from = low; from <= high; from += width) {
    const to = Math.min(high, from + width - 1)
    const count = bins.filter(bin => bin.clicks >= from && bin.clicks <= to).reduce((sum, bin) => sum + bin.count, 0)
    columns.push({ from, to, count, mode: mode !== null && mode >= from && mode <= to })
  }
  return columns
}

export function columnLabel(column: Column): string {
  return column.from === column.to ? `${column.from} 下` : `${column.from}–${column.to} 下`
}

interface Tip {
  column: Column
  x: number
  y: number
}

function TipBox({ tip, total }: { tip: Tip; total: number }) {
  const share = total > 0 ? Math.round((tip.column.count / total) * 100) : 0
  return (
    <div className="ws-tip" role="tooltip" style={{ left: tip.x, top: tip.y }}>
      <strong>{tip.column.count} 只 · {share}%</strong>
      <span>{columnLabel(tip.column)}{tip.column.mode ? ' · 众数' : ''}</span>
    </div>
  )
}

/**
 * How many taps the moles of one type took. One series, so no legend: the mode's column is in the accent,
 * the rest in grey. Values are in the hover tip and, without hovering, in the table next to the chart.
 */
export function Histogram({ bins, mode, size }: {
  bins: readonly WhackHistogramBin[]
  mode: number | null
  size: 'mini' | 'full'
}) {
  const [tip, setTip] = useState<Tip | null>(null)
  const columns = columnsOf(bins, mode, size === 'mini' ? 24 : 60)
  if (columns.length === 0) return <span className="ws-muted">—</span>
  const highest = Math.max(...columns.map(column => column.count))
  const total = columns.reduce((sum, column) => sum + column.count, 0)
  const every = Math.max(1, Math.ceil(columns.length / 12))

  // The tip sits over the column itself (over the band's foot when it is empty)
  const show = (column: Column) => (event: PointerEvent<HTMLElement> | FocusEvent<HTMLElement>) => {
    const band = event.currentTarget.getBoundingClientRect()
    const bar = event.currentTarget.querySelector('.ws-hist-bar')?.getBoundingClientRect()
    setTip({ column, x: band.left + band.width / 2, y: bar ? bar.top : band.bottom })
  }

  const summary = `${columnLabel(columns[0])}到${columnLabel(columns[columns.length - 1])}${mode !== null ? `，众数 ${mode} 下` : ''}`
  return (
    <div className={`ws-hist ws-hist-${size}`} role="img" aria-label={`下数分布：${summary}`}
      style={size === 'full' ? { maxWidth: Math.max(240, columns.length * 56) } : undefined}
      onPointerLeave={() => setTip(null)}>
      <div className="ws-hist-plot">
        {columns.map(column => (
          <span
            key={column.from}
            className={`ws-hist-slot${tip?.column.from === column.from ? ' ws-hist-hover' : ''}`}
            tabIndex={size === 'full' ? 0 : undefined}
            aria-label={size === 'full' ? `${columnLabel(column)}：${column.count} 只` : undefined}
            onPointerEnter={show(column)}
            onFocus={size === 'full' ? show(column) : undefined}
            onBlur={size === 'full' ? () => setTip(null) : undefined}
          >
            {size === 'full' && column.mode && column.count > 0 && <em className="ws-hist-cap">{column.count}</em>}
            {column.count > 0 && (
              <span className={`ws-hist-bar${column.mode ? ' ws-hist-mode' : ''}`}
                style={{ height: `${Math.max(4, (column.count / highest) * 100)}%` }} />
            )}
          </span>
        ))}
      </div>
      {size === 'full' ? (
        <div className="ws-hist-axis" aria-hidden="true">
          {columns.map((column, index) => (
            <span key={column.from}>{index % every === 0 ? (column.from === column.to ? column.from : `${column.from}–${column.to}`) : ''}</span>
          ))}
        </div>
      ) : (
        // The range at the two ends: fewest and most taps
        <div className="ws-hist-ends" aria-hidden="true">
          {columns.length > 1 ? (
            <><span>{columns[0].from}</span><span>{columns[columns.length - 1].to} 下</span></>
          ) : <span>{columns[0].from} 下</span>}
        </div>
      )}
      {tip && <TipBox tip={tip} total={total} />}
    </div>
  )
}
