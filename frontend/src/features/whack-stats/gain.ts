import { gainOf, gainSeconds, type WhackGainRow } from '../../entities/whack'
import { axisMoney, type MoneyUnit } from './balance'
import { RATE_MIN_SECONDS } from './trend'
import { toZone, zonedMidnight, zonedTime, type Zone, type ZonedTime } from './zone'

/**
 * 盈亏怎么算、怎么画：范围（全部 / 今天 / 昨天 / 近 7 天 / 近 30 天 / 自选的日期）、合计的几个数、按天或按次分成的格、
 * 纵轴的刻度。都是纯函数，页签在 GainPanel.tsx，图在 GainChart.tsx。
 *
 * 一次点击的盈亏 = 它的最后一笔余额 − 本金；一次点击算在它开始的那一天，跨过零点的不拆开。「哪一天」按页签上选的
 * 时区分（zone.ts）：跟着这台电脑，或者西七区、西六区这样固定的一个；时刻也按它写。
 */

/**
 * 赚、亏的颜色：dataviz 色板里正负两极的蓝和红，成对校验过（色觉障碍 ΔE 23.1，正常视觉 34.2，对白底都够 3:1）。
 * 数字本身不上色：靠正负号，和旁边同色的小方块。
 */
export const GAIN_COLORS = { up: '#257de0', down: '#ec4647' } as const

// --- 范围 ---

export type GainPreset = 'all' | 'today' | 'yesterday' | 'week' | 'month' | 'custom'
/** 一格是一天，还是一次点击。 */
export type GainGroup = 'day' | 'session'

export const GAIN_PRESETS: readonly GainPreset[] = ['all', 'today', 'yesterday', 'week', 'month', 'custom']
export const GAIN_GROUPS: readonly GainGroup[] = ['day', 'session']

export const PRESET_LABELS: Record<GainPreset, string> = {
  all: '全部', today: '今天', yesterday: '昨天', week: '近 7 天', month: '近 30 天', custom: '自选',
}

export const GROUP_LABELS: Record<GainGroup, string> = { day: '按天', session: '按次' }

export interface GainView {
  preset: GainPreset
  /** 自选的第一天和最后一天（YYYY-MM-DD，`zone` 那个时区的日期，两头都算在内）；空串：那一头不限。 */
  from: string
  to: string
  group: GainGroup
  /** 日子按哪个时区分、时刻按哪个时区写：跟着这台电脑，或者固定的一个。 */
  zone: Zone
}

export const DEFAULT_GAIN_VIEW: GainView = { preset: 'all', from: '', to: '', group: 'day', zone: 'local' }

/** 一段时间 [from, to)：两头都是某个时区里一天的零点；null：那一头不限。 */
export interface GainSpan {
  from: Date | null
  to: Date | null
}

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

/** 这个时刻在这个时区是哪一天：「2026-12-17」。 */
export function dayKey(date: Date, zone: Zone): string {
  const at = zonedTime(date, zone)
  return `${at.year}-${pad(at.month)}-${pad(at.day)}`
}

/** 「2026-12-17」那一天在这个时区的零点；不是一个日期时为 null。 */
export function dayStart(key: string, zone: Zone): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key)
  if (!match) return null
  const date = zonedMidnight(Number(match[1]), Number(match[2]), Number(match[3]), zone)
  // 2 月 31 日这样的会被挪到别的日子：不认
  return dayKey(date, zone) === key ? date : null
}

/** 往后（负数：往前）挪几天的零点：按这个时区的日历算，不受夏令时那一天长短的影响。 */
function shifted(day: Date, days: number, zone: Zone): Date {
  const at = zonedTime(day, zone)
  return zonedMidnight(at.year, at.month, at.day + days, zone)
}

/**
 * 这个范围是哪一段时间；「今天」是 `view.zone` 那个时区的今天，「近 7 天」是连今天在内的 7 天。
 * 自选的两头写反了也认。
 */
export function spanOf(view: Pick<GainView, 'preset' | 'from' | 'to' | 'zone'>, now: Date): GainSpan {
  const { zone } = view
  const today = shifted(now, 0, zone)
  switch (view.preset) {
    case 'all':
      return { from: null, to: null }
    case 'today':
      return { from: today, to: shifted(today, 1, zone) }
    case 'yesterday':
      return { from: shifted(today, -1, zone), to: today }
    case 'week':
      return { from: shifted(today, -6, zone), to: shifted(today, 1, zone) }
    case 'month':
      return { from: shifted(today, -29, zone), to: shifted(today, 1, zone) }
    case 'custom': {
      let first = dayStart(view.from, zone)
      let last = dayStart(view.to, zone)
      if (first && last && first > last) [first, last] = [last, first]
      return { from: first, to: last ? shifted(last, 1, zone) : null }
    }
  }
}

/** 这一次是什么时候开始的；读不出来时为 null。 */
export function startedOf(row: WhackGainRow): Date | null {
  const date = new Date(row.startedAt)
  return Number.isNaN(date.getTime()) ? null : date
}

/** 开始时间落在这一段里的那些次，顺序不变。开始时间读不出来的只在两头都不限时算。 */
export function gainsIn(rows: readonly WhackGainRow[], span: GainSpan): WhackGainRow[] {
  if (span.from === null && span.to === null) return [...rows]
  return rows.filter(row => {
    const started = startedOf(row)
    if (started === null) return false
    return (span.from === null || started >= span.from) && (span.to === null || started < span.to)
  })
}

/** 「12/17」；带年份时「2026/12/17」。 */
function dateText(at: ZonedTime, withYear: boolean): string {
  return `${withYear ? `${at.year}/` : ''}${at.month}/${at.day}`
}

/**
 * 这个范围是哪几天，写给人看：「12/11 至 12/17」，只有一天时「12/17」；不在今年的带上年份。「全部」（两头都不限）
 * 写的是有记录的第一天到最后一天；一头不限时写「12/11 起」「到 12/17 为止」。没有可写的时为空串。
 * `zone` 是算出这个范围用的那个时区：日期按它写。
 */
export function spanText(span: GainSpan, rows: readonly WhackGainRow[], now: Date, zone: Zone): string {
  let first = span.from
  // to 是最后一天的后一天零点
  let last = span.to ? shifted(span.to, -1, zone) : null
  const open = { from: first === null, to: last === null }
  if (open.from && open.to) {
    const starts = rows.map(startedOf).filter((date): date is Date => date !== null)
    if (starts.length === 0) return ''
    first = new Date(Math.min(...starts.map(date => date.getTime())))
    last = new Date(Math.max(...starts.map(date => date.getTime())))
  }
  const year = zonedTime(now, zone).year
  const withYear = [first, last].some(date => date !== null && zonedTime(date, zone).year !== year)
  const text = (date: Date) => dateText(zonedTime(date, zone), withYear)
  if (first && last) return dayKey(first, zone) === dayKey(last, zone) ? text(first) : `${text(first)} 至 ${text(last)}`
  if (first) return `${text(first)} 起`
  return last ? `到 ${text(last)} 为止` : ''
}

/**
 * 这一段的第一天和最后一天（YYYY-MM-DD，`zone` 那个时区的日期）：第一次用「自选」时先把两个日期填成现在看着的范围。
 * 不限的那一头，第一天取有记录的第一天（没有记录时取今天），最后一天取今天。
 */
export function spanDays(
  span: GainSpan, rows: readonly WhackGainRow[], now: Date, zone: Zone,
): { from: string; to: string } {
  const starts = rows.map(startedOf).filter((date): date is Date => date !== null)
  const earliest = starts.length > 0 ? new Date(Math.min(...starts.map(date => date.getTime()))) : now
  return {
    from: dayKey(span.from ?? earliest, zone),
    to: dayKey(span.to ? shifted(span.to, -1, zone) : now, zone),
  }
}

// --- 合计 ---

export interface GainSide {
  /** 几次。 */
  count: number
  /** 它们的盈亏之和（亏的是负数）。 */
  sum: number
}

export interface GainSummary {
  /** 范围里一共几次点击。 */
  sessions: number
  /** 其中读到余额、算得出盈亏的几次；其余的不计入下面的数。 */
  read: number
  /** 盈亏合计。 */
  total: number
  won: GainSide
  lost: GainSide
  /** 最后一笔和本金一样的几次。 */
  even: number
  /** 赚得最多的一次；没有赚的时为 null。 */
  best: WhackGainRow | null
  /** 亏得最多的一次；没有亏的时为 null。 */
  worst: WhackGainRow | null
  /** 一共点了多少秒：所有次，清理掉的那些段不算。 */
  seconds: number
  /** 平均每小时的盈亏：只算读到余额的那些次；它们一共点了不到一分钟时为 null。 */
  perHour: number | null
}

/**
 * 加起来的时长，一个数加单位：不到一分钟「45 秒」，不到一小时「48 分钟」，再长按小时写一位小数「10.8 小时」。
 * 很多次加起来能有上百小时，写成「128 小时 48 分钟」一格里放不下。
 */
export function hoursParts(seconds: number): { value: string; unit: string } {
  if (seconds < 60) return { value: String(Math.max(0, Math.round(seconds))), unit: '秒' }
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return { value: String(minutes), unit: '分钟' }
  return { value: (seconds / 3600).toFixed(1), unit: '小时' }
}

export function summarize(rows: readonly WhackGainRow[]): GainSummary {
  const summary: GainSummary = {
    sessions: rows.length, read: 0, total: 0, won: { count: 0, sum: 0 }, lost: { count: 0, sum: 0 }, even: 0,
    best: null, worst: null, seconds: 0, perHour: null,
  }
  let readSeconds = 0
  let highest = 0
  let lowest = 0
  for (const row of rows) {
    const seconds = gainSeconds(row)
    summary.seconds += seconds
    const gain = gainOf(row)
    if (gain === null) continue
    summary.read += 1
    summary.total += gain
    readSeconds += seconds
    if (gain > 0) {
      summary.won.count += 1
      summary.won.sum += gain
      if (gain > highest) [highest, summary.best] = [gain, row]
    } else if (gain < 0) {
      summary.lost.count += 1
      summary.lost.sum += gain
      if (gain < lowest) [lowest, summary.worst] = [gain, row]
    } else {
      summary.even += 1
    }
  }
  if (readSeconds >= RATE_MIN_SECONDS) summary.perHour = summary.total / (readSeconds / 3600)
  return summary
}

// --- 一格一格 ---

/** 图上的一格、表里的一行：一天，或者一次点击。 */
export interface GainBucket {
  /** 一天：「2026-12-17」；一次：「s93」。 */
  key: string
  /** 横轴上写的。 */
  tick: string
  /** 读数里写的：「12/16 周三」「第 93 次 · 12/17 01:39」。 */
  title: string
  /** 什么时候：一天是「12/16 周三」，一次是它开始的时刻「12/17 01:39」。 */
  when: string
  /** 这一格里的那些次（按次时就一次），最早的在前。 */
  rows: readonly WhackGainRow[]
  /** 这一格的盈亏；里面没有一次读到余额时为 null。 */
  gain: number | null
  /** 到这一格为止的累计：从范围里的第一格加起；这一格没读到余额时和前一格一样。 */
  cumulative: number
  /** 点了多少秒（清理掉的不算）。 */
  seconds: number
  /** 没读到余额的有几次。 */
  unread: number
  /** 按天时：这一天（YYYY-MM-DD）；按次时为 null。 */
  day: string | null
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

/** 一次点击是什么时候开始的，按这个时区写：「12/17 01:39」；读不出来时照原样给。 */
export function startedText(row: WhackGainRow, zone: Zone, withYear = false): string {
  const started = startedOf(row)
  if (started === null) return row.startedAt
  const at = zonedTime(started, zone)
  return `${dateText(at, withYear)} ${pad(at.hours)}:${pad(at.minutes)}`
}

/** 一格里各次的盈亏之和，和没读到余额的次数。 */
function tally(rows: readonly WhackGainRow[]): { gain: number | null; seconds: number; unread: number } {
  let gain: number | null = null
  let seconds = 0
  let unread = 0
  for (const row of rows) {
    seconds += gainSeconds(row)
    const own = gainOf(row)
    if (own === null) unread += 1
    else gain = (gain ?? 0) + own
  }
  return { gain, seconds, unread }
}

/**
 * 把这些次（最早的在前）分成格：一天一格（只有点过的那些天），或者一次一格；每一格带上到它为止的累计。
 * 一次点击算在它开始时 `zone` 那个时区的那一天，日期和时刻也按那个时区写。这些次跨了年时日期带上年份。
 */
export function bucketsOf(rows: readonly WhackGainRow[], group: GainGroup, zone: Zone): GainBucket[] {
  const years = new Set<number>()
  for (const row of rows) {
    const started = startedOf(row)
    if (started) years.add(zonedTime(started, zone).year)
  }
  const withYear = years.size > 1
  const pieces: Omit<GainBucket, 'cumulative'>[] = []
  if (group === 'session') {
    for (const row of rows) {
      const when = startedText(row, zone, withYear)
      pieces.push({
        key: `s${row.sessionId}`, tick: `第 ${row.sessionId} 次`, title: `第 ${row.sessionId} 次 · ${when}`, when,
        rows: [row], day: null, ...tally([row]),
      })
    }
  } else {
    const days = new Map<string, WhackGainRow[]>()
    for (const row of rows) {
      const started = startedOf(row)
      const key = started ? dayKey(started, zone) : ''
      const list = days.get(key)
      if (list) list.push(row)
      else days.set(key, [row])
    }
    // 开始时间读不出来的那些（不该有）排在最前，自成一格
    for (const key of [...days.keys()].sort()) {
      const date = dayStart(key, zone)
      const at = date ? zonedTime(date, zone) : null
      const own = days.get(key) ?? []
      const when = at ? `${dateText(at, withYear)} ${WEEKDAYS[at.weekday]}` : '开始时间不明'
      pieces.push({
        key: key || 'unknown', tick: at ? dateText(at, withYear) : '不明', title: when, when,
        rows: own, day: at ? key : null, ...tally(own),
      })
    }
  }
  let cumulative = 0
  return pieces.map(piece => {
    cumulative += piece.gain ?? 0
    return { ...piece, cumulative }
  })
}

// --- 纵轴 ---

/** 纵轴的范围和刻度：总是带着 0，往下可以是负的。 */
export interface GainScale {
  bottom: number
  top: number
  step: number
  ticks: number[]
}

/**
 * 盖住 low–high 和 0 的整齐刻度，大约 `count` 段，每段是 1、2、5 × 10ⁿ 个金币（不小于 1）。全是 0 时上面留一段。
 */
export function gainScale(low: number, high: number, count = 5): GainScale {
  const floor = Math.min(0, low)
  const ceiling = Math.max(0, high)
  const span = ceiling - floor
  const rough = (span > 0 ? span : 1) / count
  const power = 10 ** Math.floor(Math.log10(rough))
  const nice = [1, 2, 5, 10].map(factor => factor * power).find(candidate => candidate >= rough - 1e-9) ?? 10 * power
  const step = Math.max(1, Math.round(nice))
  // + 0：不要 −0
  const bottom = Math.floor(floor / step + 1e-9) * step + 0
  let top = Math.ceil(ceiling / step - 1e-9) * step + 0
  if (top === bottom) top += step
  const ticks: number[] = []
  for (let value = bottom; value <= top + step / 2; value += step) ticks.push(value)
  return { bottom, top, step, ticks }
}

/** 按纵轴上离 0 最远的刻度和每段多大选单位：一根轴上只用一种写法（和余额曲线的纵轴一样）。 */
export function gainUnit(scale: GainScale): MoneyUnit {
  const far = Math.max(Math.abs(scale.bottom), Math.abs(scale.top))
  const [divisor, suffix] = far >= 100_000_000 ? [100_000_000, '亿'] : far >= 10_000 ? [10_000, '万'] : [1, '']
  const digits = Math.min(4, Math.max(0, Math.ceil(-Math.log10(scale.step / divisor) - 1e-9)))
  return { divisor, suffix, digits }
}

/** 纵轴上的一个刻度，带正负号（真正的减号）：「+1.0亿」「−5000万」，0 就写 0。 */
export function gainTick(value: number, unit: MoneyUnit): string {
  if (value === 0) return '0'
  return `${value < 0 ? '−' : '+'}${axisMoney(Math.abs(value), unit)}`
}

// --- 页签记着的 ---

const VIEW_KEY = 'yolo26-annotation.whack-gain'

/**
 * 从存着的内容读回来：缺的、不认识的都用默认的；自选的日期不是日期时当作不限。加时区之前存下的没有 `zone`：
 * 跟着这台电脑，和那时一样。
 */
export function toGainView(value: unknown): GainView {
  const body = value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
  const one = <T extends string>(entry: unknown, allowed: readonly T[], fallback: T): T =>
    allowed.find(option => option === entry) ?? fallback
  const zone = toZone(body.zone)
  const day = (entry: unknown) => (typeof entry === 'string' && dayStart(entry, zone) !== null ? entry : '')
  return {
    preset: one(body.preset, GAIN_PRESETS, DEFAULT_GAIN_VIEW.preset),
    from: day(body.from),
    to: day(body.to),
    group: one(body.group, GAIN_GROUPS, DEFAULT_GAIN_VIEW.group),
    zone,
  }
}

export function loadGainView(): GainView {
  try {
    const raw = window.localStorage.getItem(VIEW_KEY)
    return raw === null ? DEFAULT_GAIN_VIEW : toGainView(JSON.parse(raw))
  } catch {
    return DEFAULT_GAIN_VIEW
  }
}

export function saveGainView(view: GainView): void {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // 无痕模式或存满了：这次选的就不记了
  }
}
