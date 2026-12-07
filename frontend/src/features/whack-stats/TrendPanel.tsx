import { useEffect, useMemo, useState } from 'react'
import { ChartLine as ChartIcon, LoaderCircle, Sheet, X } from 'lucide-react'
import {
  KIND_LABELS, KINDS, TREND_AXES, getWhackTrend, type WhackEffectFilter, type WhackTrend, type WhackTrendSeries,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { TrendChart, type ChartLine } from './TrendChart'
import {
  AXIS_LABELS, BUCKET_CHOICES, GROUP_LABELS, KIND_COLORS, METRIC_LABELS, METRIC_NOTES, TREND_GROUPS, TREND_METRICS,
  bucketLabel, cellDetail, columnsOf, formatValue, loadTrendView, metricBand, metricValue, saveTrendView,
  seriesSummary, spansOf, withUnit, type TrendColumn, type TrendMetric, type TrendSpan, type TrendView,
  type TrendWindow,
} from './trend'

/** A series drawn as a line, with the cells its readouts are made of. */
interface Drawn {
  series: WhackTrendSeries
  line: ChartLine
}

function drawnOf(trend: WhackTrend, series: WhackTrendSeries, metric: TrendMetric, label: string): Drawn {
  return {
    series,
    line: {
      key: series.key, label, color: KIND_COLORS[series.kind],
      values: series.cells.map((cell, index) => metricValue(metric, cell, trend.buckets[index])),
      bands: metric === 'kill_taps' ? series.cells.map(cell => metricBand(metric, cell)) : null,
    },
  }
}

function hasPoints(drawn: Drawn): boolean {
  return drawn.line.values.some(value => value !== null)
}

function samePiece(column: TrendColumn, window: TrendWindow | null): boolean {
  const own = column.window
  return own !== null && window !== null && own.sessionId === window.sessionId && own.offsetS === window.offsetS
    && own.fromS === window.fromS && own.toS === window.toS
}

/** Line keys mirror the 2px lines; the names carry identity, never the colour alone. */
function Legend({ kinds }: { kinds: readonly WhackTrendSeries['kind'][] }) {
  return (
    <ul className="ws-legend" aria-label="图例">
      {kinds.map(kind => (
        <li key={kind}><i className="ws-key" style={{ background: KIND_COLORS[kind] }} />{KIND_LABELS[kind]}</li>
      ))}
    </ul>
  )
}

function Readout({ trend, column, index, rows, metric }: {
  trend: WhackTrend
  column: TrendColumn
  index: number
  rows: readonly Drawn[]
  metric: TrendMetric
}) {
  return (
    <>
      <div className="ws-tip-head">{column.title}</div>
      {rows.map(({ series, line }) => {
        const value = line.values[index]
        return (
          <div key={line.key} className="ws-tip-row">
            <i className="ws-key" style={{ background: line.color }} />
            <strong>{value === null ? '—' : withUnit(metric, value)}</strong>
            <span>{line.label}</span>
            <small>{cellDetail(metric, series.cells[index], trend.buckets[index])}</small>
          </div>
        )
      })}
    </>
  )
}

function KindChart({ trend, columns, spans, metric, hover, onHover, picked, onPick }: {
  trend: WhackTrend
  columns: readonly TrendColumn[]
  spans: readonly TrendSpan[]
  metric: TrendMetric
  hover: number | null
  onHover: (index: number | null) => void
  picked: number | null
  onPick?: (index: number) => void
}) {
  const rows = trend.kinds.map(series => drawnOf(trend, series, metric, KIND_LABELS[series.kind]))
  const drawn = rows.filter(hasPoints)
  const blank = rows.filter(row => !hasPoints(row))
  return (
    <>
      <div className="ws-multiples-head">
        <Legend kinds={drawn.map(row => row.series.kind)} />
        {drawn.length > 0 && blank.length > 0 && (
          <span className="ws-muted ws-multiples-hint">
            {blank.map(row => row.line.label).join('、')}没有可画的点{metric === 'kill_taps' ? '：被打掉的太少（每段至少要 3 个样本）' : ''}
          </span>
        )}
      </div>
      {drawn.length > 0 ? (
        <TrendChart columns={columns} spans={spans} lines={rows.map(row => row.line)} share={metric === 'kill_rate'}
          integer={metric === 'kill_taps'} format={value => formatValue(metric, value)} height={270} hover={hover}
          onHover={onHover} picked={picked} onPick={onPick} endLabels
          label={`${METRIC_LABELS[metric]}：小怪和大怪随时间的变化。用左右方向键逐段查看${onPick ? '，回车列出这一段的每一只' : ''}`}
          tooltip={index => <Readout trend={trend} column={columns[index]} index={index} rows={rows} metric={metric} />}
          describe={index => `${columns[index].title}：${rows.map(({ line }) => {
            const value = line.values[index]
            return `${line.label} ${value === null ? '无' : withUnit(metric, value)}`
          }).join('，')}`} />
      ) : (
        <p className="ws-muted ws-trend-empty">
          这一项在这个范围里没有可画的点{metric === 'kill_taps' ? '：被打掉的太少（每段至少要 3 个样本）' : ''}。
        </p>
      )}
    </>
  )
}

function ClassGrid({ trend, columns, metric, hover, onHover, picked, onPick, selected, onSelect }: {
  trend: WhackTrend
  columns: readonly TrendColumn[]
  metric: TrendMetric
  hover: number | null
  onHover: (index: number | null) => void
  picked: number | null
  onPick?: (index: number, className: string) => void
  selected: string | null
  onSelect: (className: string | null) => void
}) {
  const all = trend.classes.map(series => drawnOf(trend, series, metric, series.className ?? series.key))
  const drawn = all.filter(hasPoints)
  const blank = all.filter(entry => !hasPoints(entry))
  // Only the kinds some chart below is drawn in
  const kinds = KINDS.filter(kind => drawn.some(entry => entry.series.kind === kind))
  return (
    <>
      <div className="ws-multiples-head">
        <Legend kinds={kinds} />
        <span className="ws-muted ws-multiples-hint">
          {hover !== null ? columns[hover].title : '每个类型一张图，纵轴各自从 0 起；移到图上各图一起显示同一段'}
        </span>
      </div>
      {drawn.length > 0 ? (
        <div className="ws-multiples">
          {drawn.map(({ series, line }) => {
            const name = line.label
            const value = hover !== null ? line.values[hover] : null
            const mine = selected === name
            return (
              <div key={series.key} className={`ws-multiple${mine ? ' ws-multiple-selected' : ''}`}>
                <button type="button" className="ws-multiple-head" aria-pressed={mine}
                  title={mine ? '取消选中' : '选中这一类：上面的表格、下面的分布和每一只都看它'}
                  onClick={() => onSelect(mine ? null : name)}>
                  <span className="ws-multiple-name">
                    <i className="ws-key" style={{ background: line.color }} />{name}
                    {series.kind === 'boss' && <small className="ws-kind">大怪</small>}
                  </span>
                  <span className="ws-multiple-value">
                    <strong>{hover === null ? seriesSummary(metric, series, trend.buckets) : value === null ? '—' : withUnit(metric, value)}</strong>
                    <small>{hover === null ? '整个范围' : cellDetail(metric, series.cells[hover], trend.buckets[hover])}</small>
                  </span>
                </button>
                <TrendChart compact columns={columns} lines={[line]} share={metric === 'kill_rate'}
                  integer={metric === 'kill_taps'} format={number => formatValue(metric, number)} height={118}
                  hover={hover} onHover={onHover} picked={picked}
                  onPick={onPick ? index => onPick(index, name) : undefined}
                  label={`${name}：${METRIC_LABELS[metric]}随时间的变化`}
                  describe={index => {
                    const point = line.values[index]
                    return `${name}，${columns[index].title}：${point === null ? '无' : withUnit(metric, point)}`
                  }} />
              </div>
            )
          })}
        </div>
      ) : (
        <p className="ws-muted ws-trend-empty">这一项在这个范围里没有可画的点。</p>
      )}
      {blank.length > 0 && drawn.length > 0 && (
        <p className="ws-muted ws-multiples-blank">
          没有可画的点：{blank.map(entry => entry.line.label).join('、')}
          {metric === 'kill_taps' ? '（被打掉的太少：每段至少要 3 个样本）' : ''}
        </p>
      )}
    </>
  )
}

/** The chart as a table: every value reachable without pointing at it. */
function TrendTable({ trend, columns, rows, metric }: {
  trend: WhackTrend
  columns: readonly TrendColumn[]
  rows: readonly Drawn[]
  metric: TrendMetric
}) {
  return (
    <div className="mg-table-scroll ws-trend-table">
      <table className="mg-table">
        <thead>
          <tr>
            <th scope="col">时段</th>
            {rows.map(({ line, series }) => (
              <th key={line.key} scope="col" className="mg-number">
                {line.label}{series.className && series.kind === 'boss' ? '（大怪）' : ''}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {columns.map((column, index) => (
            <tr key={index}>
              <th scope="row">{column.title}</th>
              {rows.map(({ line, series }) => {
                const value = line.values[index]
                return (
                  <td key={line.key} className="mg-number">
                    {value === null ? '—' : withUnit(metric, value)}
                    <small>{cellDetail(metric, series.cells[index], trend.buckets[index])}</small>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/**
 * How the numbers change over time, for the same range as the rest of the page: 小怪 against 大怪 on one
 * chart, or one small chart per type; along the sessions one after the other, or by the hour of the day.
 * Picking a piece of the timeline lists its moles below.
 */
export function TrendPanel({ sessionId, effect, tick, selected, onSelect, picked, onPick, onError }: {
  sessionId: number | null
  effect: WhackEffectFilter
  /** Changes whenever the page reads everything anew. */
  tick: number
  /** The type picked in the table. */
  selected: string | null
  onSelect: (className: string | null) => void
  /** The piece of time the list below shows. */
  picked: TrendWindow | null
  /** className: the type whose chart the piece was picked on. */
  onPick: (window: TrendWindow | null, className?: string) => void
  onError: (message: string) => void
}) {
  const [view, setView] = useState<TrendView>(loadTrendView)
  const [trend, setTrend] = useState<WhackTrend | null>(null)
  const [loading, setLoading] = useState(false)
  const [hover, setHover] = useState<number | null>(null)
  const [table, setTable] = useState(false)

  const change = (patch: Partial<TrendView>) => {
    setView(current => {
      const next = { ...current, ...patch }
      saveTrendView(next)
      return next
    })
  }

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    getWhackTrend({ sessionId, effect, axis: view.axis, bucketS: view.bucket }, controller.signal)
      .then(next => { setTrend(next); setLoading(false) })
      .catch(error => {
        if (isAbort(error)) return
        onError(errorMessage(error))
        setLoading(false)
      })
    return () => controller.abort()
  }, [sessionId, effect, view.axis, view.bucket, tick, onError])

  const columns = useMemo(() => (trend ? columnsOf(trend) : []), [trend])
  const spans = useMemo(() => (trend ? spansOf(trend, columns) : []), [trend, columns])
  const shown = hover !== null && hover < columns.length ? hover : null
  const pickedIndex = picked ? columns.findIndex(column => samePiece(column, picked)) : -1
  const timeline = trend?.axis === 'timeline'

  const pick = (index: number, className?: string) => {
    const window = columns[index]?.window ?? null
    if (!window) return
    // The same piece again (on the same chart): let it go
    if (pickedIndex === index && (className === undefined || className === selected)) onPick(null)
    else onPick(window, className)
  }

  const tableRows = trend
    ? (view.group === 'kind' ? trend.kinds.map(series => drawnOf(trend, series, view.metric, KIND_LABELS[series.kind]))
      : trend.classes.map(series => drawnOf(trend, series, view.metric, series.className ?? series.key)))
    : []

  return (
    <section className="mg-panel ws-trend" aria-busy={loading}>
      <div className="mg-panel-heading">
        <div>
          <h2>随时间变化</h2>
          <p className="ws-subtitle">{METRIC_NOTES[view.metric]}</p>
        </div>
        <button type="button" className="mg-btn mg-small mg-secondary" aria-pressed={table} onClick={() => setTable(value => !value)}>
          {table ? <ChartIcon size={14} /> : <Sheet size={14} />}{table ? '看图' : '看表格'}
        </button>
      </div>

      <div className="ws-trend-controls">
        <div className="segmented ws-seg" role="group" aria-label="看什么">
          {TREND_METRICS.map(metric => (
            <button key={metric} type="button" className={view.metric === metric ? 'selected' : undefined}
              aria-pressed={view.metric === metric} onClick={() => change({ metric })}>{METRIC_LABELS[metric]}</button>
          ))}
        </div>
        <div className="segmented ws-seg" role="group" aria-label="怎么分">
          {TREND_GROUPS.map(group => (
            <button key={group} type="button" className={view.group === group ? 'selected' : undefined}
              aria-pressed={view.group === group} onClick={() => change({ group })}>{GROUP_LABELS[group]}</button>
          ))}
        </div>
        <div className="segmented ws-seg" role="group" aria-label="时间怎么排">
          {TREND_AXES.map(axis => (
            <button key={axis} type="button" className={view.axis === axis ? 'selected' : undefined}
              aria-pressed={view.axis === axis} onClick={() => change({ axis })}>{AXIS_LABELS[axis]}</button>
          ))}
        </div>
        {view.axis === 'timeline' && (
          <label className="ws-select">每段
            <select value={view.bucket === null ? 'auto' : String(view.bucket)}
              onChange={event => change({ bucket: event.target.value === 'auto' ? null : Number(event.target.value) })}>
              {BUCKET_CHOICES.map(choice => (
                <option key={String(choice)} value={choice === null ? 'auto' : String(choice)}>
                  {choice === null && trend?.axis === 'timeline' && trend.bucketS !== null
                    ? `自动（${bucketLabel(trend.bucketS)}）` : bucketLabel(choice)}
                </option>
              ))}
            </select>
          </label>
        )}
        {loading && <LoaderCircle size={14} className="ws-spin" aria-label="正在读取" />}
      </div>

      <div className={`ws-trend-body${loading && trend ? ' ws-refreshing' : ''}`}>
        {!trend ? <p className="ws-muted ws-trend-empty">正在读取…</p>
          : trend.buckets.length === 0 ? <p className="ws-muted ws-trend-empty">这个范围里没有记录。</p>
            : table ? <TrendTable trend={trend} columns={columns} rows={tableRows} metric={view.metric} />
              : view.group === 'kind' ? (
                <KindChart trend={trend} columns={columns} spans={spans} metric={view.metric} hover={shown}
                  onHover={setHover} picked={pickedIndex >= 0 ? pickedIndex : null}
                  onPick={timeline ? index => pick(index) : undefined} />
              ) : (
                <ClassGrid trend={trend} columns={columns} metric={view.metric} hover={shown} onHover={setHover}
                  picked={pickedIndex >= 0 ? pickedIndex : null} selected={selected} onSelect={onSelect}
                  onPick={timeline ? (index, className) => pick(index, className) : undefined} />
              )}
      </div>

      {trend && trend.buckets.length > 0 && !table && (
        <p className="ws-trend-hint">
          {picked ? (
            <>
              <span>已选 {picked.label}：下面「每一只」只列这一段里出现的（列表的时间是判定的时刻，可能稍晚于这一段）。</span>
              <button type="button" className="mg-text-button" onClick={() => onPick(null)}><X size={13} />不选这一段</button>
            </>
          ) : timeline ? '点图上的一段，下面「每一只」只列这一段里出现的；在某个类型的图上点，同时选中这一类。'
            : '按一天中的时段把所有记录合在一起；要看某一段里的每一只，换成「按时间先后」。'}
        </p>
      )}
    </section>
  )
}
