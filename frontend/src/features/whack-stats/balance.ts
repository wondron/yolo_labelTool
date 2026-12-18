import type { WhackBalanceCurve, WhackBalancePoint, WhackStakeRun } from '../../entities/whack'

/**
 * 余额曲线怎么画：纵轴的范围和刻度、横轴（开始后的时间）的刻度、阶梯线的路径、指针所在时刻的读数，
 * 还有线下面点击时的倍率（一档一行）。都是纯函数，画图的组件在 BalanceChart.tsx。
 */

/** 这条线的颜色：dataviz 色板的第 1 档（蓝），只有一条线，不用图例。 */
export const BALANCE_COLOR = '#257de0'

// --- 纵轴 ---

/** 纵轴的范围和刻度：不从 0 起，贴着余额的范围取整。 */
export interface RangeScale {
  bottom: number
  top: number
  step: number
  ticks: number[]
}

/**
 * 盖住 low–high 的整齐刻度，大约 `count` 段，每段是 1、2、5 × 10ⁿ 个金币（不小于 1）。余额没动过（low = high）时
 * 上下各留一段。余额不会是负的，范围的下端也不会。
 */
export function rangeScale(low: number, high: number, count = 4): RangeScale {
  const span = high - low
  const rough = (span > 0 ? span : Math.max(Math.abs(high) * 0.02, 1)) / count
  const power = 10 ** Math.floor(Math.log10(rough))
  const nice = [1, 2, 5, 10].map(factor => factor * power).find(candidate => candidate >= rough - 1e-9) ?? 10 * power
  const step = Math.max(1, Math.round(nice))
  let bottom = Math.floor(low / step + 1e-9) * step
  let top = Math.ceil(high / step - 1e-9) * step
  if (top === bottom) {
    top += step
    bottom = Math.max(0, bottom - step)
  }
  const ticks: number[] = []
  for (let value = bottom; value <= top + step / 2; value += step) ticks.push(value)
  return { bottom, top, step, ticks }
}

/** 一根纵轴上金币的写法：全用「亿」、全用「万」，或者直接写数。 */
export interface MoneyUnit {
  divisor: number
  suffix: string
  /** 小数位数：够把相邻两个刻度分开。 */
  digits: number
}

/** 按纵轴的最高刻度和每段多大选单位：一根轴上只用一种写法。 */
export function moneyUnit(top: number, step: number): MoneyUnit {
  const [divisor, suffix] = top >= 100_000_000 ? [100_000_000, '亿'] : top >= 10_000 ? [10_000, '万'] : [1, '']
  const digits = Math.min(4, Math.max(0, Math.ceil(-Math.log10(step / divisor) - 1e-9)))
  return { divisor, suffix, digits }
}

/** 纵轴上的一个刻度：「1.20亿」「850万」「6,000」；0 就写 0。 */
export function axisMoney(value: number, unit: MoneyUnit): string {
  if (value === 0) return '0'
  if (unit.divisor === 1) return value.toLocaleString('zh-CN')
  return `${(value / unit.divisor).toFixed(unit.digits)}${unit.suffix}`
}

// --- 横轴：开始后的时间 ---

/** 横轴的刻度：一根轴上要么全是秒，要么全是分钟，单位写在轴的说明里。 */
export interface TimeAxis {
  unit: 'seconds' | 'minutes'
  /** 刻度在开始后的第几秒。 */
  ticks: number[]
  /** 轴的说明。 */
  caption: string
}

/** 不到两分钟的按秒，其余按分钟；这些间隔里挑刻度不超过 `maxTicks` 个的最小的一个。 */
const SECOND_STEPS = [5, 10, 15, 30, 60]
const MINUTE_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200]
/** 短于这么久的场次横轴按秒。 */
const SECONDS_UNDER = 120

export function timeAxis(durationS: number, maxTicks: number): TimeAxis {
  const length = Math.max(0, durationS)
  const seconds = length < SECONDS_UNDER
  const steps = seconds ? SECOND_STEPS : MINUTE_STEPS
  const room = Math.max(2, Math.floor(maxTicks))
  const step = steps.find(candidate => Math.floor(length / candidate) + 1 <= room) ?? steps[steps.length - 1]
  const ticks: number[] = []
  for (let value = 0; value <= length + 1e-9; value += step) ticks.push(value)
  return { unit: seconds ? 'seconds' : 'minutes', ticks, caption: seconds ? '开始后（秒）' : '开始后（分钟）' }
}

/** 横轴上的一个刻度：秒数，或者分钟数。 */
export function timeTick(t: number, axis: TimeAxis): string {
  return String(axis.unit === 'seconds' ? Math.round(t) : Math.round(t / 60))
}

// --- 线和读数 ---

/** 横轴画到哪一秒：场次的时长，至少到最后一笔，至少 1 秒。 */
export function curveLength(curve: WhackBalanceCurve): number {
  const last = curve.points.length > 0 ? curve.points[curve.points.length - 1].t : 0
  return Math.max(curve.durationS, last, 1)
}

/**
 * 阶梯线：每一笔余额保持到下一笔，最后一笔保持到 `endT`（场次结束，或者现在）。x、y 把秒数、金币换成像素。
 * 没有点时为空串。
 */
export function stepPath(
  points: readonly WhackBalancePoint[], x: (t: number) => number, y: (balance: number) => number, endT: number,
): string {
  if (points.length === 0) return ''
  const px = (t: number) => x(t).toFixed(1)
  const py = (balance: number) => y(balance).toFixed(1)
  let path = `M${px(points[0].t)},${py(points[0].balance)}`
  for (let index = 1; index < points.length; index += 1) {
    path += `H${px(points[index].t)}V${py(points[index].balance)}`
  }
  const last = points[points.length - 1].t
  return endT > last ? `${path}H${px(endT)}` : path
}

/** 离第 t 秒最近的那一笔是第几个点；没有点时为 null。 */
export function nearestReading(points: readonly WhackBalancePoint[], t: number): number | null {
  if (points.length === 0) return null
  let low = 0
  let high = points.length - 1
  while (low < high) {
    const middle = (low + high) >> 1
    if (points[middle].t < t) low = middle + 1
    else high = middle
  }
  // low：第一个不早于 t 的点（都比 t 早时是最后一个）；它前面那个可能更近
  if (low > 0 && t - points[low - 1].t <= points[low].t - t) return low - 1
  return low
}

/** 最低（或最高）的那一笔是第几个点：第一次到那个数的时候。 */
export function extremeIndex(points: readonly WhackBalancePoint[], balance: number | null): number | null {
  if (balance === null) return null
  const index = points.findIndex(point => point.balance === balance)
  return index >= 0 ? index : null
}

// --- 点击时的倍率 ---

/**
 * 倍率那几行的颜色：dataviz 色板的第 3 档（青绿），和余额线的蓝成对校验过（色觉障碍 ΔE 22.2，正常视觉 23.0）。
 * 它对白底不到 3:1，所以哪一行是哪一档写在左边，表格里也有每一笔的倍率。
 */
export const STAKE_COLOR = '#00b894'

/** 用过的一档倍率：一共点了几下，占读到倍率的那些点击的多少。 */
export interface StakeLevel {
  stake: number
  taps: number
  share: number
}

/** 图上的一截：从 from 秒到 to 秒用的是第 row 行的那一档（0 是最低的一档）。 */
export interface StakeSegment {
  from: number
  to: number
  row: number
  stake: number
  taps: number
}

/** 余额线下面的倍率：用过哪几档（从低到高，一档一行），和每一截。 */
export interface StakeLanes {
  levels: readonly StakeLevel[]
  segments: readonly StakeSegment[]
}

/**
 * 把倍率的段排成一档一行：每一段从它的第一下画到下一段开始，最后一段画到 `endT`（场次结束，或者现在）；没读到
 * 倍率的段空着。每一档一共点了几下用后端数好的（段被并过时也是准的），它没给的那一档才按段加。一段倍率都没读到时
 * 为 null。
 */
export function stakeLanes(curve: Pick<WhackBalanceCurve, 'stakes' | 'stakeLevels'>, endT: number): StakeLanes | null {
  const taps = new Map<number, number>(curve.stakeLevels.map(level => [level.stake, level.taps]))
  const counted = new Set(taps.keys())
  for (const run of curve.stakes) {
    if (run.stake !== null && !counted.has(run.stake)) taps.set(run.stake, (taps.get(run.stake) ?? 0) + run.taps)
  }
  if (taps.size === 0) return null
  const stakes = [...taps.keys()].sort((low, high) => low - high)
  const total = stakes.reduce((sum, stake) => sum + (taps.get(stake) ?? 0), 0)
  const levels = stakes.map(stake => {
    const own = taps.get(stake) ?? 0
    return { stake, taps: own, share: total > 0 ? own / total : 0 }
  })
  const rows = new Map(stakes.map((stake, row) => [stake, row]))
  const segments: StakeSegment[] = []
  curve.stakes.forEach((run, index) => {
    const row = run.stake === null ? undefined : rows.get(run.stake)
    if (run.stake === null || row === undefined) return
    const from = Math.min(Math.max(run.t, 0), endT)
    const next = index + 1 < curve.stakes.length ? curve.stakes[index + 1].t : endT
    segments.push({ from, to: Math.min(Math.max(next, from), endT), row, stake: run.stake, taps: run.taps })
  })
  return { levels, segments }
}

/** 第 t 秒时用的是哪一段：最后一段不晚于 t 开始的。t 在第一下点击之前、或者没有点击时为 null。 */
export function stakeAt(runs: readonly WhackStakeRun[], t: number): WhackStakeRun | null {
  let low = 0
  let high = runs.length
  while (low < high) {
    const middle = (low + high) >> 1
    if (runs[middle].t <= t) low = middle + 1
    else high = middle
  }
  // low：第一段晚于 t 开始的；它前面那一段就是 t 所在的
  return low > 0 ? runs[low - 1] : null
}

// --- 写法 ---

/**
 * 比本金多（少）了百分之几，带正负号（真正的减号）：「+12.3%」「−87.8%」，没变是「0%」；不到 0.1% 的写两位小数，
 * 再小的写「<0.01%」。本金是 0 或没有时为空串。
 */
export function gainPercent(balance: number, start: number | null): string {
  if (start === null || start <= 0) return ''
  const gain = balance - start
  if (gain === 0) return '0%'
  const sign = gain < 0 ? '−' : '+'
  const percent = (Math.abs(gain) / start) * 100
  if (percent < 0.005) return `${sign}<0.01%`
  return `${sign}${percent.toFixed(percent >= 0.095 ? 1 : 2)}%`
}

/** 那一笔是几点几分几秒读到的（本地时间）：「20:15:42」；开始时间读不出来时为空串。 */
export function readingClock(startedAt: string, t: number): string {
  const started = new Date(startedAt)
  if (Number.isNaN(started.getTime())) return ''
  const at = new Date(started.getTime() + t * 1000)
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}`
}
