import {
  TREND_AXES,
  type WhackKind, type WhackTrend, type WhackTrendAxis, type WhackTrendBucket, type WhackTrendCell,
  type WhackTrendSeries,
} from '../../entities/whack'

/** What a trend line shows, read off one cell (one series in one piece of time). */
export type TrendMetric = 'taps_per_min' | 'taps_per_mole' | 'kill_taps' | 'moles_per_min' | 'kill_rate'
/** Two lines (小怪 / 大怪) on one chart, or one small chart per type. */
export type TrendGroup = 'kind' | 'class'

export const TREND_METRICS: readonly TrendMetric[] = ['taps_per_min', 'taps_per_mole', 'kill_taps', 'moles_per_min', 'kill_rate']
export const TREND_GROUPS: readonly TrendGroup[] = ['kind', 'class']

export const METRIC_LABELS: Record<TrendMetric, string> = {
  taps_per_min: '每分钟点击',
  taps_per_mole: '每只点几下',
  kill_taps: '打掉要几下',
  moles_per_min: '每分钟出现',
  kill_rate: '打掉率',
}

/** What the metric is: the line under the panel's title. */
export const METRIC_NOTES: Record<TrendMetric, string> = {
  taps_per_min: '每段里平均每分钟点了几下，按点在哪类身上分开：点击花在大怪还是小怪上、什么时候多。',
  taps_per_mole: '每段里平均每只挨了几下：出现的都算（打掉、被抢、超时、不确定）。大怪很少被打掉，看它们挨了多少下用这个。',
  kill_taps: '每段里被打掉的（按上方的筛选）要几下：线是中位数，浅色带是中间一半（25%–75%）。不到 3 个样本的段不画。',
  moles_per_min: '每段里平均每分钟出现几只：什么时候出什么。',
  kill_rate: '打掉占已判定的比例：打掉 ÷（打掉 + 被抢 + 超时），不确定的不算。不到 3 只的段不画。',
}

export const METRIC_UNITS: Record<TrendMetric, string> = {
  taps_per_min: '下/分',
  taps_per_mole: '下',
  kill_taps: '下',
  moles_per_min: '只/分',
  kill_rate: '',
}

export const GROUP_LABELS: Record<TrendGroup, string> = {
  kind: '大怪 / 小怪',
  class: '按类型',
}

export const AXIS_LABELS: Record<WhackTrendAxis, string> = {
  timeline: '按时间先后',
  hour: '按一天中的时段',
}

/**
 * The two kinds' colours: categorical slots 1 and 2 of the dataviz palette, validated as a pair (CVD ΔE 26.6,
 * normal vision 35.2). The orange is under 3:1 on white, so every chart using it also names its series in
 * text (legend, tags, readouts) and has a table view.
 */
export const KIND_COLORS: Record<WhackKind, string> = {
  small: '#257de0',
  boss: '#f47230',
}

/** Fewer killed ones than this in a piece: no 打掉要几下 there; fewer judged ones: no 打掉率. */
export const MIN_SAMPLES = 3
/** A piece tapped for less than this gets no per-minute rate: a few seconds make a rate out of one mole. */
export const RATE_MIN_SECONDS = 60

/** Seconds per piece of the timeline; null lets the backend pick, 0 is one piece per session. */
export const BUCKET_CHOICES: readonly (number | null)[] = [null, 60, 120, 300, 600, 900, 1800, 3600, 0]

export function bucketLabel(seconds: number | null): string {
  if (seconds === null) return '自动'
  if (seconds === 0) return '每次一段'
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`
  return `${Math.round(seconds / 60)} 分钟`
}

// --- values ---

export interface Band {
  low: number
  high: number
}

/** The metric of one cell; null where there is nothing honest to draw. */
export function metricValue(metric: TrendMetric, cell: WhackTrendCell, bucket: WhackTrendBucket): number | null {
  switch (metric) {
    case 'taps_per_min':
      return bucket.seconds >= RATE_MIN_SECONDS ? cell.taps / (bucket.seconds / 60) : null
    case 'moles_per_min':
      return bucket.seconds >= RATE_MIN_SECONDS ? cell.moles / (bucket.seconds / 60) : null
    case 'taps_per_mole':
      return cell.moles > 0 ? cell.taps / cell.moles : null
    case 'kill_taps':
      return cell.samples >= MIN_SAMPLES ? cell.median : null
    case 'kill_rate': {
      const judged = cell.killed + cell.stolen + cell.escaped
      return judged >= MIN_SAMPLES ? cell.killed / judged : null
    }
  }
}

/** The middle half of the samples (打掉要几下 only). */
export function metricBand(metric: TrendMetric, cell: WhackTrendCell): Band | null {
  if (metric !== 'kill_taps' || cell.samples < MIN_SAMPLES || cell.p25 === null || cell.p75 === null) return null
  return { low: cell.p25, high: cell.p75 }
}

export function formatValue(metric: TrendMetric, value: number): string {
  if (metric === 'kill_rate') return `${Math.round(value * 100)}%`
  if (Number.isInteger(value)) return String(value)
  if (Math.abs(value) >= 100) return String(Math.round(value))
  return value.toFixed(1)
}

export function withUnit(metric: TrendMetric, value: number): string {
  const unit = METRIC_UNITS[metric]
  return unit ? `${formatValue(metric, value)} ${unit}` : formatValue(metric, value)
}

/** 45 秒, 5 分钟, 5.5 分钟. */
export function minutesText(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} 秒`
  const minutes = Math.round((seconds / 60) * 10) / 10
  return `${minutes} 分钟`
}

/** What the value is made of: the second line of a readout. */
export function cellDetail(metric: TrendMetric, cell: WhackTrendCell, bucket: WhackTrendBucket): string {
  switch (metric) {
    case 'taps_per_min':
      return bucket.seconds >= RATE_MIN_SECONDS ? `共 ${cell.taps} 下 · ${minutesText(bucket.seconds)}`
        : `只点了 ${minutesText(bucket.seconds)}，不算每分钟`
    case 'moles_per_min':
      return bucket.seconds >= RATE_MIN_SECONDS ? `共 ${cell.moles} 只 · ${minutesText(bucket.seconds)}`
        : `只点了 ${minutesText(bucket.seconds)}，不算每分钟`
    case 'taps_per_mole':
      return cell.moles > 0 ? `${cell.taps} 下 / ${cell.moles} 只` : '没有出现'
    case 'kill_taps':
      if (cell.samples === 0) return '没有被打掉的'
      if (cell.samples < MIN_SAMPLES || cell.p25 === null || cell.p75 === null) return `${cell.samples} 个样本，太少不画`
      return `${cell.samples} 个样本 · 中间一半 ${formatValue(metric, cell.p25)}–${formatValue(metric, cell.p75)} 下`
    case 'kill_rate':
      return `打掉 ${cell.killed} · 被抢 ${cell.stolen} · 超时 ${cell.escaped}`
  }
}

/** One series over the whole range, for a small chart's heading while nothing is pointed at. */
export function seriesSummary(metric: TrendMetric, series: WhackTrendSeries, buckets: readonly WhackTrendBucket[]): string {
  const sum = (read: (cell: WhackTrendCell) => number) => series.cells.reduce((total, cell) => total + read(cell), 0)
  const seconds = buckets.reduce((total, bucket) => total + bucket.seconds, 0)
  const moles = sum(cell => cell.moles)
  switch (metric) {
    case 'taps_per_min':
      return seconds >= RATE_MIN_SECONDS ? `平均 ${withUnit(metric, sum(cell => cell.taps) / (seconds / 60))}` : '—'
    case 'moles_per_min':
      return seconds >= RATE_MIN_SECONDS ? `平均 ${withUnit(metric, moles / (seconds / 60))}` : '—'
    case 'taps_per_mole':
      return moles > 0 ? `平均 ${withUnit(metric, sum(cell => cell.taps) / moles)}` : '—'
    case 'kill_taps':
      return `共 ${sum(cell => cell.samples)} 个样本`
    case 'kill_rate': {
      const judged = sum(cell => cell.killed + cell.stolen + cell.escaped)
      return judged > 0 ? `合计 ${formatValue(metric, sum(cell => cell.killed) / judged)}` : '—'
    }
  }
}

// --- the x axis ---

/** The moles of one piece of the timeline, for the list below the chart. */
export interface TrendWindow {
  sessionId: number
  /** Seconds after the session started; null from its very start (the first piece also holds those seen before it). */
  fromS: number | null
  /** null: till its end (the last piece also holds a short tail). */
  toS: number | null
  /** Where the piece starts, to find it again after reading the trend anew. */
  offsetS: number
  label: string
}

/** One position on the x axis. */
export interface TrendColumn {
  /** Under the axis. */
  tick: string
  /** In readouts and the table view. */
  title: string
  /** Columns of one stretch: a new value draws a separator, and lines do not cross it. */
  group: number
  /** The line runs on from the previous column. */
  joinsPrevious: boolean
  /** Its moles; null for an hour of the day (many sessions). */
  window: TrendWindow | null
}

/** The columns of one session, labelled under the time ticks. */
export interface TrendSpan {
  from: number
  to: number
  label: string
}

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

/** 06:05, local time. */
export function clock(date: Date): string {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function dayOf(date: Date): string {
  return `${date.getMonth() + 1}/${date.getDate()}`
}

function minuteMark(seconds: number): string {
  return String(Math.round((seconds / 60) * 10) / 10)
}

function dateOf(text: string | null): Date | null {
  if (!text) return null
  const date = new Date(text)
  return Number.isNaN(date.getTime()) ? null : date
}

/** The x axis of a trend: one column per piece of time. */
export function columnsOf(trend: WhackTrend): TrendColumn[] {
  const { buckets } = trend
  if (trend.axis === 'hour') {
    let group = 0
    return buckets.map((bucket, index) => {
      const hour = bucket.hour ?? 0
      const joinsPrevious = index > 0 && buckets[index - 1].hour === hour - 1
      if (index > 0 && !joinsPrevious) group += 1
      return {
        tick: `${hour} 时`, title: `${hour}:00–${hour + 1}:00 · 共点了 ${minutesText(bucket.seconds)}`, group,
        joinsPrevious, window: null,
      }
    })
  }
  const starts = buckets.map(bucket => dateOf(bucket.start))
  const known = starts.filter((date): date is Date => date !== null)
  const manyDays = known.length > 1 && dayOf(known[0]) !== dayOf(known[known.length - 1])
  const perSession = trend.bucketS === 0
  return buckets.map((bucket, index) => {
    const sessionId = bucket.sessionId ?? 0
    const offset = bucket.offsetS ?? 0
    const first = index === 0 || buckets[index - 1].sessionId !== bucket.sessionId
    const last = index === buckets.length - 1 || buckets[index + 1].sessionId !== bucket.sessionId
    const start = starts[index]
    // How long the piece is; tapping counted for bucket.seconds of it, less when records were taken out
    const span = bucket.spanS ?? bucket.seconds
    const end = start && new Date(start.getTime() + span * 1000)
    const purged = span - bucket.seconds >= 1 ? ` · 已清理 ${minutesText(span - bucket.seconds)}` : ''
    let tick: string
    let title: string
    if (perSession) {
      // Each column a whole session: the sessions in a row, joined
      tick = `第 ${sessionId} 次`
      title = `第 ${sessionId} 次${start && end ? ` · ${dayOf(start)} ${clock(start)}–${clock(end)}` : ''} · 共 ${minutesText(bucket.seconds)}${purged}`
    } else {
      tick = start ? (manyDays && first ? `${dayOf(start)} ${clock(start)}` : clock(start)) : `${minuteMark(offset)} 分`
      title = `第 ${sessionId} 次 · ${start && end ? `${clock(start)}–${clock(end)} · ` : ''}`
        + `第 ${minuteMark(offset)}–${minuteMark(offset + span)} 分钟${purged}`
    }
    return {
      tick, title,
      group: perSession ? 0 : sessionId,
      joinsPrevious: perSession ? index > 0 : !first,
      window: {
        sessionId, offsetS: offset, label: title,
        fromS: first ? null : offset,
        toS: last ? null : offset + span,
      },
    }
  })
}

/** Under the ticks, which session each stretch is: only when the timeline holds more than one session in pieces. */
export function spansOf(trend: WhackTrend, columns: readonly TrendColumn[]): TrendSpan[] {
  if (trend.axis !== 'timeline' || trend.bucketS === 0) return []
  const spans: TrendSpan[] = []
  columns.forEach((column, index) => {
    if (index === 0 || column.group !== columns[index - 1].group) {
      spans.push({ from: index, to: index, label: `第 ${column.group} 次` })
    } else {
      spans[spans.length - 1].to = index
    }
  })
  return spans.length > 1 ? spans : []
}

/** Rough width of a label in px: CJK characters a full em, the rest about 0.6 em. */
export function textWidth(text: string, size = 11): number {
  let width = 0
  for (const char of text) width += (char.codePointAt(0) ?? 0) >= 0x2e80 ? size : size * 0.6
  return width
}

/**
 * The columns that get a tick label: evenly spaced, starting again at each stretch, and none closer to the
 * previous than `gap` px. A stretch's first column (a session's start) wins over an ordinary label crowding it.
 */
export function tickIndices(columns: readonly TrendColumn[], plotWidth: number, gap = 10): number[] {
  if (columns.length === 0 || plotWidth <= 0) return []
  const step = plotWidth / columns.length
  const widest = Math.max(...columns.map(column => textWidth(column.tick)))
  const every = Math.max(1, Math.ceil((widest + gap) / step))
  const kept: { index: number; right: number; opens: boolean }[] = []
  let stretch = 0
  columns.forEach((column, index) => {
    const opens = index === 0 || column.group !== columns[index - 1].group
    if (opens) stretch = index
    if ((index - stretch) % every !== 0) return
    const center = (index + 0.5) * step
    const half = textWidth(column.tick) / 2
    const clear = () => center - half >= (kept.length > 0 ? kept[kept.length - 1].right : -Infinity) + gap
    if (!clear() && opens && kept.length > 0 && !kept[kept.length - 1].opens) kept.pop()
    if (!clear()) return
    kept.push({ index, right: center + half, opens })
  })
  return kept.map(tick => tick.index)
}

/** Runs of columns a line is drawn through: values present, each column joined to the one before. */
export function runsOf(present: readonly boolean[], columns: readonly TrendColumn[]): number[][] {
  const runs: number[][] = []
  present.forEach((here, index) => {
    if (!here) return
    const previous = runs[runs.length - 1]
    if (previous && previous[previous.length - 1] === index - 1 && columns[index].joinsPrevious) previous.push(index)
    else runs.push([index])
  })
  return runs
}

// --- the y axis ---

export interface Scale {
  top: number
  ticks: number[]
}

/** 0 to a round number at or above `max`, in about `count` steps of 1, 2 or 5 × 10ⁿ (whole steps when `integer`). */
export function niceScale(max: number, count: number, integer = false): Scale {
  if (!(max > 0)) return { top: 1, ticks: [0, 1] }
  const rough = max / count
  const power = 10 ** Math.floor(Math.log10(rough))
  let step = [1, 2, 5, 10].map(factor => factor * power).find(candidate => candidate >= rough - 1e-12) ?? 10 * power
  if (integer) step = Math.max(1, Math.round(step))
  const top = Math.ceil(max / step - 1e-9) * step
  const ticks: number[] = []
  for (let index = 0; index * step <= top + step / 2; index += 1) ticks.push(Number((index * step).toFixed(10)))
  return { top: Number(top.toFixed(10)), ticks }
}

/** A share: always 0–100%. */
export function shareScale(compact: boolean): Scale {
  return { top: 1, ticks: compact ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1] }
}

// --- what the panel remembers ---

export interface TrendView {
  metric: TrendMetric
  group: TrendGroup
  axis: WhackTrendAxis
  bucket: number | null
}

export const DEFAULT_TREND_VIEW: TrendView = { metric: 'taps_per_min', group: 'kind', axis: 'timeline', bucket: null }

const VIEW_KEY = 'yolo26-annotation.whack-trend'

/** A view read back from storage: anything missing or unknown falls back to the default. */
export function toTrendView(value: unknown): TrendView {
  const body = value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
  const one = <T extends string>(entry: unknown, allowed: readonly T[], fallback: T): T =>
    allowed.find(option => option === entry) ?? fallback
  const bucket = BUCKET_CHOICES.find(choice => choice === body.bucket)
  return {
    metric: one(body.metric, TREND_METRICS, DEFAULT_TREND_VIEW.metric),
    group: one(body.group, TREND_GROUPS, DEFAULT_TREND_VIEW.group),
    axis: one(body.axis, TREND_AXES, DEFAULT_TREND_VIEW.axis),
    bucket: bucket === undefined ? DEFAULT_TREND_VIEW.bucket : bucket,
  }
}

export function loadTrendView(): TrendView {
  try {
    const raw = window.localStorage.getItem(VIEW_KEY)
    return raw === null ? DEFAULT_TREND_VIEW : toTrendView(JSON.parse(raw))
  } catch {
    return DEFAULT_TREND_VIEW
  }
}

export function saveTrendView(view: TrendView): void {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // Private mode or full storage: the view is simply not remembered
  }
}
