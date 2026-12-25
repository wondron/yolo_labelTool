import { RESULT_LABELS, moneyText, payoutText, signedWhole, stakeText, type WhackResult } from '../../entities/whack'
import {
  REPLAY_COLORS, REPLAY_SERIES_LABELS, findRule, ledgerGain, ruleNumber, ruleSentence,
  type ReplayBonus, type ReplayBoss, type ReplayBossLedger, type ReplayCurvePoint, type ReplayLane, type ReplayLanes,
  type ReplayPlan, type ReplayRun,
} from '../../entities/whack-replay'
import { formatDuration } from '../../shared/lib'
import {
  OUTCOME_COLORS, count, gainScale, gainTick, gainUnit, readingClock, textWidth, timeAxis, timeTick,
} from '../whack-stats'

/**
 * 「来财复盘」的时间线图怎么画。横轴是这一场开始后的时间，上下叠着三块，各有各的刻度：盈亏（实际、规则下两条
 * 阶梯线）、每只大怪（向上是赚、向下是亏，颜色是结果）、大怪上用的倍率（一档一行）。这里是布局、几何、指针指着
 * 什么、读数怎么写，都是纯函数；画图的组件在 Timeline.tsx。
 *
 * 时刻都是开始后的秒，金额都是金币，像素都从绘图区的左沿（0 秒）和整张图的上沿量起。
 *
 * 这个文件不能叫 timeline.ts：Windows 的文件名不分大小写，同一个目录里有 timeline.ts 时，`./Timeline` 先找到的是它
 * 而不是 Timeline.tsx（tsc 和 Vite 都是先试 .ts），组件就引不进来了。
 */

// --- 尺寸和颜色 ---

/** 刻度的字、线末端的字的字号：量字宽用，和样式里写的一样。 */
const TICK_SIZE = 11
const LABEL_SIZE = 12
/** 横轴上相邻两个刻度至少隔这么多像素。 */
const TICK_ROOM = 64
/** 左边的轴至少这么宽；右边没有线末端的字时留这么宽。 */
const LEFT_MIN = 36
const RIGHT_MIN = 16
/** 图最多放大到容器的这么多倍：页面上只有 1、2、4、8，再大是存着的数坏了。 */
const ZOOM_MAX = 32

/**
 * 盈亏那一块的高；没读到余额时那一块只写一句话。整张图要给下面的表格留地方（两样在同一栏里，一起看得见），
 * 所以每一块都不高。
 */
export const GAIN_HEIGHT = 176
const GAIN_EMPTY_HEIGHT = 26
/** 每只大怪那一块的高，基线在中间；一只都没有时只剩基线（钥匙还画在上面）。 */
export const BOSS_HEIGHT = 56
const BOSS_EMPTY_HEIGHT = 16
/** 大怪的矩形离那一块的上下沿至少这么远。 */
const BOSS_PAD = 2
/** 倍率：一档一行，一行这么高，行里画的那一截这么高。 */
export const LANE = 14
export const LANE_BAR = 10
/** 有方案时一行分上下两半（上半实际，下半规则下）：每一半这么高，中间空着的就是剩下的。 */
export const LANE_HALF = 4
/** 图最上面留的空：规则提前停了时写「规则在这里停」。 */
const HEAD = 20
/** 两块之间留的空：里面写下面那一块的标题。 */
const BLOCK_GAP = 26
/** 最下面一块到横轴的线。 */
const AXIS_GAP = 4
/** 横轴下面：刻度的字、轴的说明。 */
const FOOT = 42

/** 一只大怪的矩形至少这么宽、这么高：再小就看不见、点不着。 */
export const BOSS_MIN_WIDTH = 3
export const BOSS_MIN_HEIGHT = 2
/** 相邻两只之间留的缝：留得出就留 2 像素，挤的时候留 1 像素。 */
const BOSS_GAP = 2
const BOSS_GAP_TIGHT = 1
/** 触发了规则的那个小圆点：半径，和圆心离基线多远（画在基线的另一侧，不压着矩形）。 */
export const FIRED_RADIUS = 2.25
const FIRED_OFFSET = 4.5
/** 圆点平均每个至少要有这么宽的地方才画：再挤就连成一条花边，盖住矩形，也分不出是哪几只。 */
export const FIRED_ROOM = 9
/** 钥匙的菱形：中心到尖的距离。 */
export const KEY_RADIUS = 4.5
/** 指针离矩形（钥匙）不到这么多像素也算指着它：矩形最窄才 3 像素。 */
export const BOSS_REACH = 3
export const KEY_REACH = 6

/** 线末端的字：前面那个小圆点的圆心、字的左沿离绘图区右沿多远；两行字上下至少隔多远。 */
export const END_KEY_X = 13
export const END_TEXT_X = 21
const LABELS_APART = 15

/**
 * 钥匙那个菱形的颜色：dataviz 色板的第 7 档（紫）。和四种结果的颜色逐对校验过：色觉障碍下最差 ΔE 21.8（对超时的
 * 灰），正常视觉最差 23.4，对白底 5.6:1。它和「实际」的蓝在色觉障碍下分不太开（ΔE 4.9）：两个不在同一块里，
 * 一个是线、一个是菱形，图例里也各是各的形状。
 */
export const KEY_COLOR = '#6a4ce2'
/** 触发了规则的那个小圆点的颜色：和文字一样的深色。它只是一个记号，不表示哪一类，所以不用数据色。 */
export const FIRED_COLOR = '#161a1d'

/** 盈亏的纵轴上 0 那一格写的字：盈亏是相对本金算的。 */
export const ZERO_LABEL = '本金'
/** 规则提前停了时，那条竖线旁边写的字。 */
export const STOP_TEXT = '规则在这里停'
/** 没读到余额时，盈亏那一块里只写这一句。 */
export const GAIN_EMPTY_TEXT = '这一场没读到余额，画不出盈亏'
/** 每只大怪那一块的标题；一只都没有时那里写的一句（和下面表格里说的一样）。 */
export const BOSS_TITLE = '每只大怪的盈亏（次）：向上是赚，向下是亏'
export const BOSS_EMPTY_TEXT = '这一场没有点过大怪'
/** 倍率那几行的标题。 */
export const STAKE_TITLE = '大怪上用的倍率'
/** 图例里钥匙、触发了规则各叫什么。 */
export const KEY_LABEL = '钥匙'
export const FIRED_LABEL = '触发了规则'
/** 圆点太密没画的时候图例里这样写：说清楚没画，也说怎么看得到。 */
export const FIRED_CROWDED_LABEL = '触发了规则（太密了没画，放大能看到）'
/** 聚焦在图上时读屏念的操作说明。 */
export const KEYS_HINT = '用左右方向键逐只查看大怪，Home、End 到第一只、最后一只，回车看这只的每一下，Esc 取消选中'

// --- 横轴 ---

/** 画这张图要用的那几样（重放结果里的）。 */
export type TimelineSource = Pick<ReplayRun, 'session' | 'curve' | 'bosses' | 'bonuses' | 'lanes' | 'stopped'>

/**
 * 横轴画到第几秒：这一场的时长，而且盖得住曲线、每只大怪、钥匙、倍率段和规则停的时刻（还在打的那一场，时长
 * 可能比最后一条记录短）；至少 1 秒。
 */
export function timelineLength(run: TimelineSource): number {
  let end = Math.max(run.session.durationS, 1)
  const last = run.curve.length > 0 ? run.curve[run.curve.length - 1] : null
  if (last) end = Math.max(end, last[0])
  for (const boss of run.bosses) end = Math.max(end, boss.tLast, boss.tDecided)
  for (const bonus of run.bonuses) end = Math.max(end, bonus.t)
  for (const lane of run.lanes.actual) end = Math.max(end, lane[1])
  for (const lane of run.lanes.rule ?? []) end = Math.max(end, lane[1])
  if (run.stopped) end = Math.max(end, run.stopped.t)
  return end
}

/**
 * 把开始后的秒数换成绘图区里横向的像素：0 秒在最左，第 length 秒在 plotWidth。早于开始的（开局就在场的大怪，
 * 出现的时刻是负的）和晚于结束的都夹在两头。
 */
export function timeScale(length: number, plotWidth: number): (t: number) => number {
  const span = length > 0 ? length : 1
  return t => (plotWidth * Math.min(Math.max(t, 0), span)) / span
}

// --- 布局 ---

interface Span {
  top: number
  bottom: number
}

/** 各块在哪儿：横向的宽、纵向的范围。 */
export interface TimelineLayout {
  /** 整张图的宽：容器的宽 × 放大的倍数，左边的轴和右边的字都在里面。 */
  total: number
  /** 左边的轴占的宽：它贴着不动，图在它右边横向滚。 */
  left: number
  /** 绘图区右边留给线末端的字的宽。 */
  right: number
  /** 绘图区的宽：横轴的 0 秒到最后一秒。 */
  plotWidth: number
  /** 整张图的高。 */
  height: number
  /** 盈亏那一块的上沿、下沿。 */
  gain: Span
  /** 每只大怪那一块：上沿、下沿、中间的基线、从基线往上（往下）最多画多高。 */
  boss: Span & { base: number; half: number }
  /** 倍率那几行的上沿、下沿；一档都没有时为 null。 */
  stake: Span | null
  /** 横轴的线在哪儿：最下面一块的下面。 */
  axisY: number
}

/**
 * 排版：图的宽是容器的 zoom 倍（1、2、4、8；不是数、小于 1 的当 1），左边的轴和右边的字各占 left、right，剩下的
 * 是绘图区。从上到下：盈亏、每只大怪、倍率（rows 行）、横轴。没读到余额（curve 为假）、一只大怪都没有
 * （bosses 为假）时那一块缩成窄窄的一条。
 */
export function timelineLayout(input: {
  width: number
  zoom: number
  left: number
  right: number
  curve: boolean
  bosses: boolean
  rows: number
}): TimelineLayout {
  const zoom = Number.isFinite(input.zoom) ? Math.min(ZOOM_MAX, Math.max(1, input.zoom)) : 1
  const total = Math.max(0, Math.floor(input.width * zoom))
  const gainTop = HEAD
  const gainBottom = gainTop + (input.curve ? GAIN_HEIGHT : GAIN_EMPTY_HEIGHT)
  const bossTop = gainBottom + BLOCK_GAP
  const bossHeight = input.bosses ? BOSS_HEIGHT : BOSS_EMPTY_HEIGHT
  const bossBottom = bossTop + bossHeight
  const stake = input.rows > 0
    ? { top: bossBottom + BLOCK_GAP, bottom: bossBottom + BLOCK_GAP + input.rows * LANE }
    : null
  const axisY = (stake ? stake.bottom : bossBottom) + AXIS_GAP
  return {
    total,
    left: input.left,
    right: input.right,
    plotWidth: Math.max(1, total - input.left - input.right),
    height: axisY + FOOT,
    gain: { top: gainTop, bottom: gainBottom },
    boss: { top: bossTop, bottom: bossBottom, base: bossTop + bossHeight / 2, half: bossHeight / 2 - BOSS_PAD },
    stake,
    axisY,
  }
}

/** 写进属性里的像素：一位小数就够，也不要 −0。 */
function round1(value: number): number {
  return Math.round(value * 10) / 10 + 0
}

// --- 盈亏的两条线 ---

/** 曲线里实际和规则下合起来的最低、最高（相对本金的金币）；曲线是空的（没读到余额）为 null。 */
export function curveExtent(curve: readonly ReplayCurvePoint[]): { low: number; high: number } | null {
  if (curve.length === 0) return null
  let low = Infinity
  let high = -Infinity
  for (const [, actual, rule] of curve) {
    low = Math.min(low, actual, rule ?? actual)
    high = Math.max(high, actual, rule ?? actual)
  }
  return { low, high }
}

/** 一条线停在哪儿：第几秒，盈亏是多少。 */
export interface CurveEnd {
  t: number
  value: number
}

/**
 * 两条线各自画到哪儿。实际的那条：最后一个点的数，保持到 endT（这一场结束）。规则下的那条：最后一个有数的点；
 * 它后面还有点而那些点没有数（规则提前停了）时就停在那个时刻，否则也保持到 endT。没有点（或者规则下一个数都
 * 没有：没有方案）的为 null。
 */
export function curveEnds(
  curve: readonly ReplayCurvePoint[], endT: number,
): { actual: CurveEnd | null; rule: CurveEnd | null } {
  if (curve.length === 0) return { actual: null, rule: null }
  const last = curve[curve.length - 1]
  const actual = { t: Math.max(last[0], endT), value: last[1] }
  for (let index = curve.length - 1; index >= 0; index -= 1) {
    const value = curve[index][2]
    if (value === null) continue
    const open = index === curve.length - 1
    return { actual, rule: { t: open ? Math.max(curve[index][0], endT) : curve[index][0], value } }
  }
  return { actual, rule: null }
}

/**
 * 一条阶梯线的路径：每个点的数保持到下一个点。pick 是曲线每一项里的第几个数（1 实际，2 规则下）。遇到没有数的
 * 点就断：前面那一段停在它最后一个有数的点上，不往后延；一直到最后都有数的，最后一个点保持到 endT。
 * 数没变的点不单写一笔（余额几秒没动是常事）。
 */
function stepsPath(
  curve: readonly ReplayCurvePoint[], pick: 1 | 2, x: (t: number) => number, y: (value: number) => number,
  endT: number,
): string {
  let path = ''
  let open = false
  // 笔现在停在哪儿（写进路径的那几位小数），和这一段最后一个点的时刻
  let penX = ''
  let penY = ''
  let lastT = 0
  const close = (t: number) => {
    const px = x(t).toFixed(1)
    if (px !== penX) path += `H${px}`
    open = false
  }
  for (const point of curve) {
    const value = point[pick]
    if (value === null) {
      if (open) close(lastT)
      continue
    }
    const px = x(point[0]).toFixed(1)
    const py = y(value).toFixed(1)
    if (!open) {
      path += `M${px},${py}`
      open = true
      penX = px
      penY = py
    } else if (py !== penY) {
      path += `${px === penX ? '' : `H${px}`}V${py}`
      penX = px
      penY = py
    }
    lastT = point[0]
  }
  if (open) close(Math.max(lastT, endT))
  return path
}

/**
 * 盈亏的两条阶梯线。x、y 把秒数、金币换成像素；实际的那条画到 endT，规则下的那条在没有数的地方断开
 * （规则提前停了：停在那个时刻）。没有点时是空串。
 */
export function curvePaths(
  curve: readonly ReplayCurvePoint[], x: (t: number) => number, y: (value: number) => number, endT: number,
): { actual: string; rule: string } {
  return { actual: stepsPath(curve, 1, x, y, endT), rule: stepsPath(curve, 2, x, y, endT) }
}

/** 第 t 秒时的盈亏：t 时刻或之前最近的那个点；t 比第一个点还早（那时还没读到余额）、或者没有点时为 null。 */
export function curveAt(curve: readonly ReplayCurvePoint[], t: number): ReplayCurvePoint | null {
  let low = 0
  let high = curve.length
  while (low < high) {
    const middle = (low + high) >> 1
    if (curve[middle][0] <= t) low = middle + 1
    else high = middle
  }
  // low：第一个晚于 t 的点；它前面那个就是 t 所在的
  return low > 0 ? curve[low - 1] : null
}

/**
 * 把几行字上下错开。每行想待在 wanted 里它那个高度上；相邻两行至少隔 gap，都不出 top–bottom。挤在一起的几行
 * 各让一半；一样高的，前面的在上。放不下（top–bottom 之间排不开）时从 top 排起。
 */
export function spreadLabels(wanted: readonly number[], gap: number, top: number, bottom: number): number[] {
  const order = wanted.map((_, index) => index).sort((a, b) => wanted[a] - wanted[b] || a - b)
  const size = order.length
  // 从上往下推一遍，从下往上推一遍，取中间：两遍各自都隔够了，取中间也隔够
  const down: number[] = []
  const up: number[] = []
  for (let rank = 0; rank < size; rank += 1) {
    const own = wanted[order[rank]]
    down.push(rank === 0 ? own : Math.max(own, down[rank - 1] + gap))
  }
  for (let rank = size - 1; rank >= 0; rank -= 1) {
    const own = wanted[order[rank]]
    up[rank] = rank === size - 1 ? own : Math.min(own, up[rank + 1] - gap)
  }
  const placed = down.map((value, rank) => (value + up[rank]) / 2)
  for (let rank = size - 1; rank >= 0; rank -= 1) {
    placed[rank] = Math.min(placed[rank], bottom - (size - 1 - rank) * gap)
  }
  for (let rank = 0; rank < size; rank += 1) placed[rank] = Math.max(placed[rank], top + rank * gap)
  const result: number[] = []
  order.forEach((index, rank) => { result[index] = placed[rank] })
  return result
}

// --- 每只大怪 ---

/** 按第一下点击的先后（一样早的按 id）。后端给的本来就是这个顺序；这里不指望它，已经排好的原样给回去。 */
export function orderBosses(bosses: readonly ReplayBoss[]): readonly ReplayBoss[] {
  const before = (a: ReplayBoss, b: ReplayBoss) => a.tFirst - b.tFirst || a.id - b.id
  for (let index = 1; index < bosses.length; index += 1) {
    if (before(bosses[index - 1], bosses[index]) > 0) return [...bosses].sort(before)
  }
  return bosses
}

/** 这一场里一只大怪盈亏（次）的绝对值最大是多少；没有大怪是 0。 */
export function netPeak(bosses: readonly ReplayBoss[]): number {
  let peak = 0
  for (const boss of bosses) peak = Math.max(peak, Math.abs(boss.net))
  return peak
}

/** 图上的一只大怪。 */
export interface BossMark {
  id: number
  result: WhackResult
  /** 矩形：横向是它被点的那段时间，纵向从基线往上（赚）或往下（亏）。 */
  x: number
  y: number
  width: number
  height: number
  /** 它判定时触发了规则：小圆点的圆心，在基线的另一侧；没触发为 null。 */
  dot: { cx: number; cy: number } | null
}

/**
 * 每只大怪的矩形。bosses 要按第一下点击的先后排好（orderBosses）。
 *
 * 横向从第一下点击到最后一下，至少 3 像素宽。相邻两只之间留缝：前一只的右沿让到后一只开始之前 2 像素，留不出
 * 就让 1 像素。两只开打的时刻挨得比这还近（两只同时在场、轮着点：库里相邻两只最近只隔 0.08 秒，放大多少倍都
 * 分不开）时，前一只保住 3 像素，后一只接在它后面 1 像素处开始：只要后一只在自己被点的那段时间里还剩得下
 * 3 像素。所以两只大怪同时在场时，先开打的那只画成最窄的一条，后一只的左沿比它实际开打晚几个像素。
 * 剩不下（图缩得很小，后一只自己也只有最窄的那点宽）时后一只才压在前一只上面：不然后面的都得跟着往右挪，
 * 位置就不对了。
 *
 * 纵向按盈亏（次）的绝对值线性：这一场里最大的占满 band.half，至少 2 像素；赚的从基线往上，亏的往下，
 * 不赚不亏的是压在基线上的一道。
 */
export function bossMarks(
  bosses: readonly ReplayBoss[], x: (t: number) => number, band: { base: number; half: number },
): BossMark[] {
  const peak = netPeak(bosses)
  // 前一只的矩形定下来以后的左沿、右沿
  let beforeLeft = -Infinity
  let beforeRight = -Infinity
  return bosses.map((boss, index) => {
    const end = x(boss.tLast)
    // 不排到前一只的左边：指针是按从左到右的顺序找的
    let left = Math.max(x(boss.tFirst), beforeLeft)
    const after = beforeRight + BOSS_GAP_TIGHT
    if (after > left && end - after >= BOSS_MIN_WIDTH) left = after
    const least = left + BOSS_MIN_WIDTH
    let right = Math.max(end, least)
    if (index + 1 < bosses.length) {
      const next = x(bosses[index + 1].tFirst)
      if (next - BOSS_GAP >= least) right = Math.min(right, next - BOSS_GAP)
      else if (next - BOSS_GAP_TIGHT >= least) right = Math.min(right, next - BOSS_GAP_TIGHT)
      else right = least
    }
    beforeLeft = left
    beforeRight = right
    const size = peak > 0 ? Math.max(BOSS_MIN_HEIGHT, (Math.abs(boss.net) / peak) * band.half) : BOSS_MIN_HEIGHT
    const top = boss.net > 0 ? band.base - size : boss.net < 0 ? band.base : band.base - size / 2
    const width = right - left
    return {
      id: boss.id,
      result: boss.result,
      x: round1(left),
      y: round1(top),
      width: round1(width),
      height: round1(size),
      dot: boss.fired.length > 0
        ? { cx: round1(left + width / 2), cy: round1(boss.net > 0 ? band.base + FIRED_OFFSET : band.base - FIRED_OFFSET) }
        : null,
    }
  })
}

/**
 * 指针在绘图区的第 px 个像素上时指着第几个矩形：盖着这个像素的最后一个（画在最上面的那个）；没有哪个盖着它、
 * 但离某个不到 pad 像素的，取最近的。都没有为 −1。marks 是 bossMarks 给的（从左到右）。
 */
export function markIndexAt(marks: readonly BossMark[], px: number, pad = 0): number {
  let covering = -1
  let near = -1
  let gap = Infinity
  for (let index = 0; index < marks.length; index += 1) {
    const mark = marks[index]
    if (mark.x - pad > px) break
    const right = mark.x + mark.width
    if (px >= mark.x && px <= right) {
      covering = index
    } else {
      const distance = px < mark.x ? mark.x - px : px - right
      if (distance <= pad && distance < gap) {
        near = index
        gap = distance
      }
    }
  }
  return covering >= 0 ? covering : near
}

/**
 * 第 t 秒时在打的是哪只大怪：从它的第一下点击到最后一下点击或判定（取晚的那个），两头各放宽 reach 秒；有不止
 * 一只时取这段时间的中点离 t 近的。没有为 null。bosses 要按第一下点击的先后排好。
 */
export function bossAt(bosses: readonly ReplayBoss[], t: number, reach = 0): ReplayBoss | null {
  let best: ReplayBoss | null = null
  let nearest = Infinity
  for (const boss of bosses) {
    if (boss.tFirst - reach > t) break
    const end = Math.max(boss.tLast, boss.tDecided)
    if (t > end + reach) continue
    const distance = Math.abs(t - (boss.tFirst + end) / 2)
    if (distance < nearest) {
      best = boss
      nearest = distance
    }
  }
  return best
}

/**
 * 方向键：选上一只（dir −1）或下一只（dir 1）的 id，到头就停在头上。现在没选中（或者选中的不在这一场里）时，
 * 往后是第一只，往前是最后一只。一只大怪都没有为 null。bosses 要按第一下点击的先后排好。
 */
export function stepBoss(bosses: readonly ReplayBoss[], selected: number | null, dir: -1 | 1): number | null {
  if (bosses.length === 0) return null
  const index = selected === null ? -1 : bosses.findIndex(boss => boss.id === selected)
  if (index < 0) return bosses[dir > 0 ? 0 : bosses.length - 1].id
  return bosses[Math.min(bosses.length - 1, Math.max(0, index + dir))].id
}

// --- 钥匙 ---

/** 按出现的先后（一样早的按 id）；已经排好的原样给回去。 */
export function orderBonuses(bonuses: readonly ReplayBonus[]): readonly ReplayBonus[] {
  const before = (a: ReplayBonus, b: ReplayBonus) => a.t - b.t || a.id - b.id
  for (let index = 1; index < bonuses.length; index += 1) {
    if (before(bonuses[index - 1], bonuses[index]) > 0) return [...bonuses].sort(before)
  }
  return bonuses
}

/** 离第 px 个像素最近、而且不到 pad 像素的那一个是第几个（xs 从左到右）；没有为 −1。 */
export function nearestIndex(xs: readonly number[], px: number, pad: number): number {
  let best = -1
  let gap = Infinity
  for (let index = 0; index < xs.length; index += 1) {
    if (xs[index] - pad > px) break
    const distance = Math.abs(xs[index] - px)
    if (distance <= pad && distance < gap) {
      best = index
      gap = distance
    }
  }
  return best
}

// --- 小图形的路径 ---

interface Center {
  cx: number
  cy: number
}

/**
 * 触发了规则的圆点是不是挤得画不开：count 个圆点排在 plotWidth 像素里，平均每个不到 FIRED_ROOM 像素。一场一两百只
 * 大怪、差不多每只都触发规则时，不放大就是这样：这时一个都不画（读数框、下面的表格里照样写着触发了哪几条）。
 */
export function firedCrowded(count: number, plotWidth: number): boolean {
  return count * FIRED_ROOM > plotWidth
}

/** 一串小圆点拼成一条路径：一个元素画完，指针移动、选中变了都不用动它。 */
export function dotsPath(centers: readonly Center[], radius: number): string {
  const r = round1(radius)
  return centers.map(({ cx, cy }) => `M${round1(cx - r)},${round1(cy)}a${r},${r} 0 1,0 ${round1(r * 2)},0a${r},${r} 0 1,0 ${round1(-r * 2)},0Z`)
    .join('')
}

/** 一串菱形拼成一条路径：每个从上面的尖起，顺时针。 */
export function diamondsPath(centers: readonly Center[], radius: number): string {
  const r = round1(radius)
  return centers.map(({ cx, cy }) => `M${round1(cx)},${round1(cy - r)}l${r},${r}l${-r},${r}l${-r},${-r}Z`).join('')
}

/** 一个矩形。 */
export interface Box {
  x: number
  y: number
  width: number
  height: number
}

/** 一串矩形拼成一条路径。 */
export function boxesPath(boxes: readonly Box[]): string {
  return boxes.map(box => `M${round1(box.x)},${round1(box.y)}h${round1(box.width)}v${round1(box.height)}h${round1(-box.width)}Z`)
    .join('')
}

// --- 倍率 ---

/** 倍率的行：实际和规则下用过的档合起来，从低到高（画的时候高的在上）。 */
export function stakeRows(lanes: ReplayLanes): number[] {
  const stakes = new Set<number>()
  for (const lane of lanes.actual) stakes.add(lane[2])
  for (const lane of lanes.rule ?? []) stakes.add(lane[2])
  return [...stakes].sort((low, high) => low - high)
}

/** 第 row 行（0 是最低的一档）画的那一截的上沿：一共 rows 行，最高的一档在最上面，top 是最上面一行的上沿。 */
export function laneTop(row: number, rows: number, top: number): number {
  return top + (rows - 1 - row) * LANE + (LANE - LANE_BAR) / 2
}

/**
 * 一份倍率段（实际的，或者规则下的）画成的矩形。每段在它那一档的那一行里，从第一下画到最后一下，至少 1 像素
 * 宽。part：whole 占整行（没有方案时的实际），upper 上半（实际），lower 下半（规则下）。同一行里像素上连着的
 * 几段并成一个矩形。stakes 是 stakeRows 给的；段的档不在里面的不画。
 */
export function laneBoxes(
  lanes: readonly ReplayLane[], stakes: readonly number[], x: (t: number) => number, top: number,
  part: 'whole' | 'upper' | 'lower',
): Box[] {
  const rows = new Map(stakes.map((stake, row) => [stake, row]))
  const height = part === 'whole' ? LANE_BAR : LANE_HALF
  const offset = part === 'lower' ? LANE_BAR - LANE_HALF : 0
  // 每一行正在接着画的那个矩形
  const open = new Map<number, Box>()
  const boxes: Box[] = []
  const ordered = lanes.every((lane, index) => index === 0 || lanes[index - 1][0] <= lane[0])
    ? lanes : [...lanes].sort((a, b) => a[0] - b[0])
  for (const [t0, t1, stake] of ordered) {
    const row = rows.get(stake)
    if (row === undefined) continue
    const from = x(t0)
    const to = Math.max(x(t1), from + 1)
    const current = open.get(row)
    if (current && from <= current.x + current.width + 0.05) {
      current.width = Math.max(current.width, to - current.x)
      continue
    }
    const box = { x: from, y: laneTop(row, stakes.length, top) + offset, width: to - from, height }
    open.set(row, box)
    boxes.push(box)
  }
  return boxes
}

/** 倍率那几行的标题：有方案时一行分上下两半，说清楚哪一半是哪个。 */
export function stakeTitle(ruled: boolean): string {
  return ruled
    ? `${STAKE_TITLE}：每行上半是${REPLAY_SERIES_LABELS.actual}，下半是${REPLAY_SERIES_LABELS.rule}`
    : STAKE_TITLE
}

// --- 图例 ---

/** 图例里的一项：记号的形状和图上画的一样（线、方块、菱形、圆点），颜色只画在记号上。 */
export interface LegendEntry {
  key: string
  shape: 'line' | 'block' | 'diamond' | 'dot'
  color: string
  label: string
}

/** 图例里四种结果的先后。 */
const LEGEND_RESULTS: readonly WhackResult[] = ['killed', 'escaped', 'stolen', 'uncertain']

/**
 * 图上面那一行图例：实际、规则下（线，倍率的段也是这两个颜色）；打掉、超时、被抢、不确定（方块）；钥匙（菱形）；
 * 触发了规则（圆点）。它讲的是这张图怎么画，不跟着这一场有什么变；只有「规则下」「触发了规则」是带着方案
 * 重放时才有的。crowded：圆点太密、这一次没画（见 firedCrowded），那一项照实写。
 */
export function timelineLegend(ruled: boolean, crowded = false): LegendEntry[] {
  const series = (key: 'actual' | 'rule'): LegendEntry => (
    { key, shape: 'line', color: REPLAY_COLORS[key], label: REPLAY_SERIES_LABELS[key] }
  )
  return [
    series('actual'),
    ...(ruled ? [series('rule')] : []),
    ...LEGEND_RESULTS.map((result): LegendEntry => (
      { key: result, shape: 'block', color: OUTCOME_COLORS[result], label: RESULT_LABELS[result] }
    )),
    { key: 'key', shape: 'diamond', color: KEY_COLOR, label: KEY_LABEL },
    ...(ruled
      ? [{ key: 'fired', shape: 'dot' as const, color: FIRED_COLOR, label: crowded ? FIRED_CROWDED_LABEL : FIRED_LABEL }]
      : []),
  ]
}

// --- 整张图 ---

/** 纵轴上的一格：在哪儿、写什么；base：这一格是基线（盈亏的本金、大怪的 0）。 */
export interface AxisTick {
  y: number
  label: string
  base: boolean
}

/** 一条线的末端：圆点在哪儿，右边那行字写什么、错开以后在哪儿。 */
export interface EndMark {
  key: 'actual' | 'rule'
  color: string
  x: number
  y: number
  /** 「实际 −2.0449亿」 */
  text: string
  labelY: number
}

/** 倍率的一行：哪一档、左边写的字、行里那一截的上沿。 */
export interface StakeRow {
  stake: number
  label: string
  y: number
}

/** 横轴上的一个刻度：线在哪儿，字的中心在哪儿（靠边的往里让）、写什么。 */
export interface TimeTick {
  x: number
  labelX: number
  label: string
}

/** 画一张图要的全部几何：只跟重放结果、容器的宽和放大倍数有关，指针移动、选中变了都不用重算。 */
export interface TimelineModel {
  layout: TimelineLayout
  /** 横轴画到第几秒。 */
  length: number
  /** 这次重放带着方案：有规则下的线，倍率的每一行分上下两半。 */
  ruled: boolean
  /** 秒数 → 绘图区里的像素。 */
  x: (t: number) => number
  /** 盈亏那一块；没读到余额为 null。 */
  gain: {
    ticks: readonly AxisTick[]
    /** 两条阶梯线的路径；没有方案时 rule 是空串。 */
    actual: string
    rule: string
    ends: readonly EndMark[]
    /** 金币 → 纵向的像素。 */
    y: (value: number) => number
  } | null
  /** 规则下的线最后停在多少金币上（规则提前停了以后的时刻，盈亏就是这个数）；没有规则下的线为 null。 */
  settled: number | null
  /** 按第一下点击的先后排好的大怪，和它们的矩形（一一对应）；id → 第几只。 */
  bosses: readonly ReplayBoss[]
  marks: readonly BossMark[]
  index: ReadonlyMap<number, number>
  bossTicks: readonly AxisTick[]
  /** 触发了规则的小圆点、钥匙的菱形：各一条路径。圆点太密时一个都不画：firedHidden 为真，那条路径是空的。 */
  firedPath: string
  firedHidden: boolean
  keysPath: string
  /** 按出现的先后排好的钥匙，和它们横向的像素（一一对应）。 */
  bonuses: readonly ReplayBonus[]
  keyXs: readonly number[]
  /** 倍率的行（最高的一档在前，就是从上到下），和实际、规则下两份段的路径。 */
  rows: readonly StakeRow[]
  laneActual: string
  laneRule: string
  /** 横轴。 */
  ticks: readonly TimeTick[]
  caption: string
  /** 规则提前停了：竖线在哪儿，「规则在这里停」写在线的右边还是左边（绘图区里右边放不下时）。 */
  stop: { x: number; left: boolean } | null
}

/**
 * 把一场重放的结果排成一张图。width 是容器的宽（还没量到、是 0 时为 null：先不画），zoom 是放大的倍数。
 */
export function timelineModel(run: ReplayRun, width: number, zoom: number): TimelineModel | null {
  if (!(width > 0)) return null
  const bosses = orderBosses(run.bosses)
  const bonuses = orderBonuses(run.bonuses)
  const length = timelineLength(run)
  const ruled = run.rule !== null

  const extent = curveExtent(run.curve)
  const scale = extent ? gainScale(extent.low, extent.high) : null
  const unit = scale ? gainUnit(scale) : null
  const gainLabels = scale && unit ? scale.ticks.map(tick => (tick === 0 ? ZERO_LABEL : gainTick(tick, unit))) : []
  const ends = curveEnds(run.curve, length)
  const endLines = [
    ends.actual ? { key: 'actual' as const, end: ends.actual } : null,
    ruled && ends.rule ? { key: 'rule' as const, end: ends.rule } : null,
  ].flatMap(entry => (entry ? [{ ...entry, text: `${REPLAY_SERIES_LABELS[entry.key]} ${moneyText(entry.end.value, true)}` }] : []))

  const peak = netPeak(bosses)
  const stakes = stakeRows(run.lanes)
  const peakLabels = Math.round(peak) > 0 ? [signedWhole(peak), signedWhole(-peak)] : []
  const leftLabels = [...gainLabels, ...peakLabels, ...stakes.map(stakeText)]
  const left = Math.max(LEFT_MIN, Math.ceil(Math.max(0, ...leftLabels.map(text => textWidth(text, TICK_SIZE)))) + 10)
  const right = endLines.length > 0
    ? Math.ceil(Math.max(...endLines.map(line => textWidth(line.text, LABEL_SIZE)))) + END_TEXT_X + 6
    : RIGHT_MIN
  const layout = timelineLayout({
    width, zoom, left, right, curve: scale !== null, bosses: bosses.length > 0, rows: stakes.length,
  })
  const x = timeScale(length, layout.plotWidth)

  let gain: TimelineModel['gain'] = null
  if (scale) {
    const { top, bottom } = layout.gain
    const y = (value: number) => top + (bottom - top) * (1 - (value - scale.bottom) / (scale.top - scale.bottom))
    const paths = curvePaths(run.curve, x, y, length)
    const labelYs = spreadLabels(endLines.map(line => y(line.end.value)), LABELS_APART, top + 4, bottom - 2)
    gain = {
      ticks: scale.ticks.map((tick, index) => ({ y: round1(y(tick)), label: gainLabels[index], base: tick === 0 })),
      actual: paths.actual,
      rule: ruled ? paths.rule : '',
      ends: endLines.map((line, index) => ({
        key: line.key, color: REPLAY_COLORS[line.key], x: round1(x(line.end.t)), y: round1(y(line.end.value)),
        text: line.text, labelY: round1(labelYs[index]),
      })),
      y,
    }
  }

  const marks = bossMarks(bosses, x, layout.boss)
  const { base, half } = layout.boss
  const bossTicks: AxisTick[] = bosses.length === 0 ? [] : peakLabels.length === 0
    ? [{ y: base, label: '0', base: true }]
    : [
        { y: base - half, label: peakLabels[0], base: false },
        { y: base, label: '0', base: true },
        { y: base + half, label: peakLabels[1], base: false },
      ]
  const keyXs = bonuses.map(bonus => round1(x(bonus.t)))
  const dots = marks.flatMap(mark => (mark.dot ? [mark.dot] : []))
  const firedHidden = firedCrowded(dots.length, layout.plotWidth)

  const stakeTop = layout.stake ? layout.stake.top : 0
  const rows = stakes.map((stake, row) => ({ stake, label: stakeText(stake), y: laneTop(row, stakes.length, stakeTop) }))
    .reverse()
  const ruleLanes = ruled ? run.lanes.rule ?? [] : null

  const axis = timeAxis(length, layout.plotWidth / TICK_ROOM)
  const ticks = axis.ticks.map(t => {
    const label = timeTick(t, axis)
    const half = textWidth(label, TICK_SIZE) / 2
    const at = x(t)
    return { x: round1(at), labelX: round1(Math.min(Math.max(at, half + 1), layout.plotWidth + right - half - 1)), label }
  })

  let stop: TimelineModel['stop'] = null
  if (ruled && run.stopped) {
    const at = x(run.stopped.t)
    const room = textWidth(STOP_TEXT, LABEL_SIZE) + 10
    // 以绘图区的右沿为界：再往右是留给线末端那两行字的，最上面一行离这行字只有一两个像素
    stop = { x: round1(at), left: at + room > layout.plotWidth && at >= room }
  }

  return {
    layout,
    length,
    ruled,
    x,
    gain,
    settled: ruled && ends.rule ? ends.rule.value : null,
    bosses,
    marks,
    index: new Map(bosses.map((boss, index) => [boss.id, index])),
    bossTicks,
    firedPath: firedHidden ? '' : dotsPath(dots, FIRED_RADIUS),
    firedHidden,
    keysPath: diamondsPath(keyXs.map(cx => ({ cx, cy: base })), KEY_RADIUS),
    bonuses,
    keyXs,
    rows,
    laneActual: boxesPath(laneBoxes(run.lanes.actual, stakes, x, stakeTop, ruleLanes ? 'upper' : 'whole')),
    laneRule: ruleLanes ? boxesPath(laneBoxes(ruleLanes, stakes, x, stakeTop, 'lower')) : '',
    ticks,
    caption: axis.caption,
    stop,
  }
}

// --- 指针指着什么 ---

/** 图上的一个位置：第几秒，那里的大怪和钥匙（没有为 null）。 */
export interface TimelineSpot {
  t: number
  boss: ReplayBoss | null
  bonus: ReplayBonus | null
}

/**
 * 指针在绘图区的第 px 个像素上时指着什么。大怪先看指针在不在哪个矩形上（矩形可能让给后一只、画得比实际短，
 * 也可能因为太短而画得比实际宽），不在任何一个上再按时间找（bossAt）。钥匙取 KEY_REACH 像素以内最近的。
 */
export function spotAt(model: TimelineModel, px: number): TimelineSpot {
  const at = Math.min(Math.max(px, 0), model.layout.plotWidth)
  const t = (at / model.layout.plotWidth) * model.length
  const marked = markIndexAt(model.marks, at, BOSS_REACH)
  const key = nearestIndex(model.keyXs, at, KEY_REACH)
  return {
    t,
    boss: marked >= 0 ? model.bosses[marked] : bossAt(model.bosses, t),
    bonus: key >= 0 ? model.bonuses[key] : null,
  }
}

/**
 * 选中的那只不在看得见的范围里时该把图横向滚到哪儿：让它到看得见的那一截的中间。已经整只看得见（或者它比
 * 看得见的那一截还宽，而左沿看得见）时为 null：不用滚。
 *
 * from、to：它的矩形在绘图区里的左沿、右沿；scrollLeft：现在滚到了哪儿；viewWidth：容器的宽（左边贴着的轴
 * 也在里面）；left：那根轴的宽；total：整张图的宽。
 */
export function revealScroll(
  from: number, to: number, scrollLeft: number, viewWidth: number, left: number, total: number,
): number | null {
  const room = Math.max(1, viewWidth - left)
  // 绘图区里看得见的是 scrollLeft 到 scrollLeft + room（轴贴在左边，盖住了它下面的那一截）
  const visible = from >= scrollLeft && (to <= scrollLeft + room || to - from > room)
  if (visible) return null
  const most = Math.max(0, total - viewWidth)
  return Math.min(most, Math.max(0, Math.round((from + to) / 2 - room / 2)))
}

/**
 * 图放大（缩小）以后该滚到哪儿，让看得见的那一截中间还是原来那个时刻。before、after：绘图区原来的宽和现在
 * 的宽；别的同 revealScroll。
 */
export function keepCenter(scrollLeft: number, viewWidth: number, left: number, before: number, after: number): number {
  const room = Math.max(1, viewWidth - left)
  if (!(before > 0)) return 0
  const center = (scrollLeft + room / 2) / before
  return Math.max(0, Math.round(center * after - room / 2))
}

/**
 * 图放大（缩小）以后该滚到哪儿。选中的那只原来看得见时让它留在原处（它离看得见的那一截左沿还是那么远）：在 1 倍上
 * 点中一只再放大，它不会跑到外面去。没有选中的、或者它原来就不在看得见的那一截里时，同 keepCenter。
 *
 * anchor：选中的那只在绘图区横向的几分之几处（它的左沿 ÷ 绘图区的宽）；没有选中的为 null。别的同 keepCenter。
 */
export function keepInView(
  scrollLeft: number, viewWidth: number, left: number, before: number, after: number, anchor: number | null,
): number {
  const room = Math.max(1, viewWidth - left)
  if (anchor !== null && before > 0) {
    const seen = anchor * before - scrollLeft
    if (seen >= 0 && seen <= room) return Math.max(0, Math.round(anchor * after - seen))
  }
  return keepCenter(scrollLeft, viewWidth, left, before, after)
}

/** 读数框和它指的那条竖线之间隔多远。 */
export const TIP_GAP = 14

/**
 * 读数框指着哪儿：绘图区的第 px 个像素在容器里横向的位置（图滚到了 scrollLeft，左边的轴宽 left），滚出了看得见
 * 的那一截时贴着边；过了容器宽度的 55% 就翻到指针的左边，不伸出去。
 */
export function tipPlace(px: number, scrollLeft: number, left: number, viewWidth: number): { at: number; flipped: boolean } {
  const at = Math.min(Math.max(left + px - scrollLeft, left), Math.max(left, viewWidth))
  return { at, flipped: at > viewWidth * 0.55 }
}

/**
 * 读数框放在哪儿（CSS 的 left 或 right，都从容器的那一边量起）：在竖线右边时定左沿，翻到左边时定右沿。翻过去
 * 以后不能还定左沿再往回挪：框的宽是照「左沿到容器右边还剩多少」算的，那样会被挤成最窄的一条。
 */
export function tipStyle(at: number, flipped: boolean, viewWidth: number): { left: number } | { right: number } {
  return flipped ? { right: Math.max(0, viewWidth - at) + TIP_GAP } : { left: at + TIP_GAP }
}

// --- 键盘 ---

/** 在图上按了一个键要做的事：选中一只、看一只的每一下、取消选中。 */
export type TimelineKeyAction =
  | { kind: 'select'; id: number }
  | { kind: 'open'; id: number }
  | { kind: 'clear' }

/**
 * 聚焦在图上时按了一个键该做什么：←、→ 选上一只、下一只（按第一下点击的先后，到头停住），Home、End 选第一只、
 * 最后一只，回车看选中那只的每一下，Esc 取消选中。别的键、没什么可做的（一只大怪都没有、没有选中的）为 null：
 * 这个键不归图管，不拦它。bosses 要按第一下点击的先后排好。
 */
export function keyAction(key: string, bosses: readonly ReplayBoss[], selected: number | null): TimelineKeyAction | null {
  const select = (id: number | null): TimelineKeyAction | null => (id === null ? null : { kind: 'select', id })
  switch (key) {
    case 'ArrowRight':
      return select(stepBoss(bosses, selected, 1))
    case 'ArrowLeft':
      return select(stepBoss(bosses, selected, -1))
    case 'Home':
      return select(bosses.length > 0 ? bosses[0].id : null)
    case 'End':
      return select(bosses.length > 0 ? bosses[bosses.length - 1].id : null)
    case 'Enter':
      return selected !== null && bosses.some(boss => boss.id === selected) ? { kind: 'open', id: selected } : null
    case 'Escape':
      return selected !== null ? { kind: 'clear' } : null
    default:
      return null
  }
}

/** 方向键选中的那只在图上的位置：它开打的那一刻（表格里「开始后」写的也是这一刻），不带钥匙。 */
export function bossSpot(boss: ReplayBoss): TimelineSpot {
  return { t: Math.max(0, boss.tFirst), boss, bonus: null }
}

/** 「第 3 只，共 174 只」：这只按开打的先后是第几只（index 从 0 起），和表格的序号一样。 */
export function placeText(index: number, total: number): string {
  return `第 ${count(index + 1)} 只，共 ${count(total)} 只`
}

// --- 读数读的是哪儿 ---

/** 图上现在读着的那一处：竖线画在哪儿，那里有什么，两条线在那一刻各在多高。 */
export interface TimelineFocus {
  /** 竖线在绘图区的第几个像素上。 */
  px: number
  spot: TimelineSpot
  /** 那里的大怪是第几只（按开打的先后，从 0 起）；那里没有大怪为 −1。 */
  at: number
  /**
   * 两条线在那一刻纵向的像素：竖线上各点一个圆点。那时没有数（这一场没读到余额、还没读到第一笔、规则已经停了、
   * 没有方案）的为 null。
   */
  actualY: number | null
  ruleY: number | null
}

/**
 * 读数读的是图上的哪儿。指针在图上（hover：它在绘图区的第几个像素上）时读指针指着的；指针不在图上、而最近一次是
 * 用键盘在图上操作的（typing）时，读选中的那只开打的那一刻。都不是为 null：不画竖线，也没有读数框。
 */
export function timelineFocus(
  model: TimelineModel, curve: readonly ReplayCurvePoint[],
  state: { hover: number | null; typing: boolean; selected: number | null },
): TimelineFocus | null {
  let px: number
  let spot: TimelineSpot
  if (state.hover !== null) {
    px = Math.min(Math.max(state.hover, 0), model.layout.plotWidth)
    spot = spotAt(model, px)
  } else {
    const chosen = state.typing && state.selected !== null ? model.index.get(state.selected) : undefined
    if (chosen === undefined) return null
    spot = bossSpot(model.bosses[chosen])
    // 竖线画在它开打的那一刻上：它的矩形让给了前一只、画得晚了几个像素时，线在矩形左边一点，圆点还在线上
    px = round1(model.x(spot.t))
  }
  const point = model.gain ? curveAt(curve, spot.t) : null
  return {
    px,
    spot,
    at: spot.boss ? model.index.get(spot.boss.id) ?? -1 : -1,
    actualY: model.gain && point ? round1(model.gain.y(point[1])) : null,
    ruleY: model.gain && point && model.ruled && point[2] !== null ? round1(model.gain.y(point[2])) : null,
  }
}

// --- 读数怎么写 ---

/** 「第 231 场的时间线：盈亏、每只大怪的结果、用过的倍率」：整张图的名字。 */
export function timelineLabel(sessionId: number): string {
  return `第 ${sessionId} 场的时间线：盈亏、每只大怪的结果、用过的倍率`
}

/** 「开始后 12:34（20:15:42）」；开始的时刻读不出来时没有括号里的那一段。 */
export function whenText(startedAt: string, t: number): string {
  const at = Math.max(0, t)
  const clock = readingClock(startedAt, at)
  return `开始后 ${formatDuration(at)}${clock ? `（${clock}）` : ''}`
}

/** 结果怎么叫：打掉 / 超时 / 被抢 / 不确定；不确定但奖励算我们的，写「不确定（算我们打掉）」。 */
export function resultText(boss: Pick<ReplayBoss, 'result' | 'ours'>): string {
  return boss.result === 'uncertain' && boss.ours ? '不确定（算我们打掉）' : RESULT_LABELS[boss.result]
}

/** 「300 倍」；按同类平均补的写「约 85 倍」，不是整数、记录可能有错的写「123.5? 倍」；没有倍数（不是我们打掉的）为 null。 */
export function payoutLabel(boss: Pick<ReplayBoss, 'payout' | 'payoutNote'>): string | null {
  if (boss.payout === null) return null
  return `${boss.payoutNote === 'estimated' ? '约 ' : ''}${payoutText(boss.payout)}${boss.payoutNote === 'odd' ? '?' : ''} 倍`
}

/** 「白熊 · 超时 · 实扣 141 下 · −141 次」；我们打掉的在结果后面带倍数。 */
export function bossLine(boss: ReplayBoss): string {
  const payout = payoutLabel(boss)
  return [
    boss.className || '大怪', resultText(boss), ...(payout ? [payout] : []), `实扣 ${count(boss.paid)} 下`,
    `${signedWhole(boss.net)} 次`,
  ].join(' · ')
}

/**
 * 读数框里放不下要折行时，只让它折在「 · 」后面：每一小段里的空格换成不折行的空格（「实扣 141 下」不会被拆开）。
 * 读屏听的那一句用的是原来的字，不经过这里。
 */
export function wrapAtDots(line: string): string {
  return line.split(' · ').map(part => part.replace(/ /g, '\u00a0')).join('\u00a0· ')
}

/** 一只大怪用的档：「100,000」；用了不止一档的后面加「等」。 */
export function stakeLabel(ledger: Pick<ReplayBossLedger, 'stake' | 'mixed'>): string {
  return `${stakeText(ledger.stake)}${ledger.mixed ? ' 等' : ''}`
}

/** 触发的一条规则：「第 2 条：大怪超时 → 升 1 档」；方案改过、里面已经没有这条了，就照实说。 */
export function firedText(plan: Pick<ReplayPlan, 'rules'> | null, ruleId: string): string {
  const rule = findRule(plan, ruleId)
  const number = ruleNumber(plan, ruleId)
  if (!rule || number === null) return '方案里已经没有的一条规则'
  return `第 ${number} 条：${ruleSentence(rule)}`
}

/**
 * 一把钥匙：「钥匙 · 50 倍 · +1,000万」。有方案而且规则下的奖励不一样（它随规则的档缩放）时两个数都写；
 * 规则已经停了的写「规则下没有」。
 */
export function bonusLine(bonus: ReplayBonus, ruled: boolean): string {
  const head = `钥匙 · ${payoutText(bonus.payout)} 倍`
  const actual = moneyText(bonus.reward, true)
  if (!ruled || bonus.ruleReward === bonus.reward) return `${head} · ${actual}`
  const rule = bonus.ruleReward === null ? '没有（已经停了）' : ` ${moneyText(bonus.ruleReward, true)}`
  return `${head} · ${REPLAY_SERIES_LABELS.actual} ${actual} · ${REPLAY_SERIES_LABELS.rule}${rule}`
}

/** 读数里盈亏的一行：哪条线、多少；note 是数后面括号里的话。 */
export interface GainLine {
  key: 'actual' | 'rule'
  label: string
  color: string
  value: string
  note: string
}

/** 读数里一只大怪在一种打法下的一行：用的档（没有就不写）和这只的金币盈亏，或者「没打」「照实际」。 */
export interface BossSide {
  key: 'actual' | 'rule'
  label: string
  stake: string | null
  gain: string
}

/** 指针（或选中）所在位置的读数：提示框里一行一行写的就是这些，读屏听到的是它们连成的一句。 */
export interface TimelineReading {
  /** 「开始后 12:34（20:15:42）」 */
  when: string
  /** 那一刻的盈亏：实际一行，有方案时规则下一行；没读到余额、或者那时还没读到第一笔时是空的。 */
  gains: readonly GainLine[]
  /** 盈亏写不出来的原因；写得出来、或者这一场根本没读到余额（图上已经说了）时为 null。 */
  gainNote: string | null
  boss: {
    result: WhackResult
    /** 「白熊 · 超时 · 实扣 141 下 · −141 次」 */
    line: string
    sides: readonly BossSide[]
    /** 它判定时触发的规则，一条一句。 */
    fired: readonly string[]
    /** 触发以后规则要用的档；没触发、或者规则已经停了为 null。 */
    after: string | null
  } | null
  /** 「钥匙 · 50 倍 · +1,000万」 */
  bonus: string | null
}

/**
 * 一个位置的读数。settled：规则下的线最后停在多少（TimelineModel.settled），规则提前停了以后的时刻用它。
 * 规则的句子按现在的方案写：方案改过以后、新的结果回来之前，对不上的那条会说「方案里已经没有」。
 */
export function readingOf(
  run: Pick<ReplayRun, 'session' | 'curve' | 'rule' | 'stopped'>, plan: Pick<ReplayPlan, 'rules'> | null,
  settled: number | null, spot: TimelineSpot,
): TimelineReading {
  const ruled = run.rule !== null
  const point = curveAt(run.curve, spot.t)
  const gains: GainLine[] = []
  if (point) {
    gains.push({
      key: 'actual', label: REPLAY_SERIES_LABELS.actual, color: REPLAY_COLORS.actual, value: moneyText(point[1], true),
      note: '',
    })
    if (ruled) {
      const stopped = point[2] === null
      const value = stopped ? settled : point[2]
      gains.push({
        key: 'rule', label: REPLAY_SERIES_LABELS.rule, color: REPLAY_COLORS.rule,
        value: value === null ? '—' : moneyText(value, true), note: stopped && run.stopped ? '已经停了' : '',
      })
    }
  }
  const { boss, bonus } = spot
  let sides: BossSide[] = []
  if (boss) {
    sides = [{
      key: 'actual', label: REPLAY_SERIES_LABELS.actual, stake: stakeLabel(boss.actual),
      gain: moneyText(ledgerGain(boss.actual), true),
    }]
    if (ruled) {
      const label = REPLAY_SERIES_LABELS.rule
      if (boss.rule === null) sides.push({ key: 'rule', label, stake: null, gain: '没打' })
      else if (boss.controlled === 0) sides.push({ key: 'rule', label, stake: null, gain: '照实际' })
      else sides.push({ key: 'rule', label, stake: stakeLabel(boss.rule), gain: moneyText(ledgerGain(boss.rule), true) })
    }
  }
  return {
    when: whenText(run.session.startedAt, spot.t),
    gains,
    gainNote: run.curve.length > 0 && !point ? '这时候还没读到余额' : null,
    boss: boss ? {
      result: boss.result,
      line: bossLine(boss),
      sides,
      fired: boss.fired.map(ruleId => firedText(plan, ruleId)),
      after: boss.fired.length > 0 && boss.stakeAfter !== null ? stakeText(boss.stakeAfter) : null,
    } : null,
    bonus: bonus ? bonusLine(bonus, ruled) : null,
  }
}

/** 读数连成一句，给读屏的；place 写在最前面（方向键选中时的「第 3 只，共 174 只」）。 */
export function readingSentence(reading: TimelineReading, place = ''): string {
  const parts: string[] = []
  if (reading.gains.length > 0) {
    parts.push(reading.gains.map(line => `${line.label} ${line.value}${line.note ? `（${line.note}）` : ''}`).join('，'))
  } else if (reading.gainNote) {
    parts.push(reading.gainNote)
  }
  if (reading.boss) {
    const { boss } = reading
    parts.push(boss.line)
    parts.push(boss.sides.map(side => (
      side.stake === null ? `${side.label}${side.gain}` : `${side.label}倍率 ${side.stake}，这只 ${side.gain}`
    )).join('；'))
    if (boss.fired.length > 0) parts.push(`触发了${boss.fired.join('、')}`)
    if (boss.after !== null) parts.push(`这只之后用 ${boss.after}`)
  }
  if (reading.bonus) parts.push(reading.bonus)
  const head = `${place ? `${place}。` : ''}${reading.when}`
  return parts.length > 0 ? `${head}：${parts.join('。')}` : head
}
