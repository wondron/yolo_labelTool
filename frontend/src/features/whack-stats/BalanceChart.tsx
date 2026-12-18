import { memo, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { moneyText, stakeText, type WhackBalanceCurve } from '../../entities/whack'
import { formatDuration } from '../../shared/lib'
import {
  BALANCE_COLOR, STAKE_COLOR, axisMoney, curveLength, gainPercent, moneyUnit, nearestReading, rangeScale, readingClock,
  stakeAt, stakeLanes, stepPath, timeAxis, timeTick, type StakeLanes,
} from './balance'
import { count } from './format'
import { textWidth } from './trend'
import { useWidth } from './useWidth'

/** 刻度文字的字号。 */
const TICK_SIZE = 11
/** 线末端和本金旁边的文字的字号。 */
const LABEL_SIZE = 12
/** 横轴上相邻两个刻度至少隔这么多像素。 */
const TICK_ROOM = 64
/** 线末端的余额和「本金」两行字上下至少隔这么多像素才都写：不然叠在一起。 */
const LABELS_APART = 14
/** 倍率：一档一行，一行这么高。 */
const LANE = 16
/** 行里画的那一截这么高。 */
const LANE_BAR = 12
/** 余额图和倍率那几行之间留的空：里面写着「点击时的倍率」。 */
const LANES_GAP = 28

/** 指针（或方向键）停在哪一笔上：第几个点，和它在第几秒：曲线重新读过后凭秒数找回同一笔。 */
interface Reading {
  index: number
  t: number
}

/**
 * 倍率的那几行：每一档一条浅色的底，用这一档的那些时间画上颜色；左边写着是哪一档，右边是这一档一共点了几下。
 * 指针在图上移动时它不用重画（一次点击里倍率能换上千段）。
 */
const StakeMarks = memo(function StakeMarks({ lanes, left, plotWidth, length, top }: {
  lanes: StakeLanes
  left: number
  plotWidth: number
  /** 横轴画到第几秒。 */
  length: number
  /** 最上面一行（最高的一档）的上沿。 */
  top: number
}) {
  const x = (t: number) => left + (plotWidth * Math.min(Math.max(t, 0), length)) / length
  // 最高的一档在最上面
  const barY = (row: number) => top + (lanes.levels.length - 1 - row) * LANE + (LANE - LANE_BAR) / 2
  return (
    <g>
      <text className="ws-chart-caption" x={left} y={top - 8}>点击时的倍率</text>
      {lanes.levels.map((level, row) => (
        <g key={level.stake}>
          <rect className="ws-stake-track" x={left} y={barY(row)} width={plotWidth} height={LANE_BAR} rx={3} />
          <text className="ws-chart-tick" x={left - 6} y={barY(row) + LANE_BAR - 2} textAnchor="end">{stakeText(level.stake)}</text>
          <text className="ws-chart-tick" x={left + plotWidth + 8} y={barY(row) + LANE_BAR - 2}>{count(level.taps)} 下</text>
        </g>
      ))}
      {lanes.segments.map((segment, index) => (
        <rect key={index} fill={STAKE_COLOR} x={x(segment.from).toFixed(1)} y={barY(segment.row)}
          width={Math.max(1, x(segment.to) - x(segment.from)).toFixed(1)} height={LANE_BAR} />
      ))}
    </g>
  )
})

/**
 * 一次点击的余额曲线：一条阶梯线（每一笔余额保持到下一笔），纵轴贴着余额的范围、不从 0 起，本金是一条虚线。
 * 线下面是点击时的倍率，和它共用横轴：用过的每一档一行，哪段时间用哪一档就画在那一行（没读到倍率的时候空着）。
 * 指针移到图上（或聚焦后按 ←/→、Home、End）逐笔读数，Esc 收起。没有读到余额的曲线不画。
 */
export function BalanceChart({ curve, height = 300 }: {
  curve: WhackBalanceCurve
  /** 余额那一部分的高，轴上的字也在里面；有倍率时下面再加上它那几行。 */
  height?: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  const [reading, setReading] = useState<Reading | null>(null)
  const length = curveLength(curve)
  const lanes = useMemo(() => stakeLanes(curve, length), [curve, length])

  const { points, start, end, low, high } = curve
  if (points.length === 0 || start === null || end === null || low === null || high === null) return null

  const scale = rangeScale(low, high)
  const unit = moneyUnit(scale.top, scale.step)
  const tickLabels = scale.ticks.map(tick => axisMoney(tick, unit))
  const principal = `本金 ${moneyText(start)}`
  const ending = moneyText(end)
  const laneNames = lanes ? lanes.levels.map(level => stakeText(level.stake)) : []
  const laneTotals = lanes ? lanes.levels.map(level => `${count(level.taps)} 下`) : []

  const top = 14
  const bottom = 42
  const left = Math.ceil(Math.max(...[...tickLabels, ...laneNames].map(text => textWidth(text, TICK_SIZE)))) + 10
  const right = Math.ceil(Math.max(
    textWidth(principal, LABEL_SIZE), textWidth(ending, LABEL_SIZE), ...laneTotals.map(text => textWidth(text, TICK_SIZE)),
  )) + 16
  const plotWidth = Math.max(1, width - left - right)
  const plotHeight = Math.max(1, height - top - bottom)
  const baseline = top + plotHeight
  // 倍率那几行在余额图和横轴的刻度之间
  const lanesTop = baseline + LANES_GAP
  const axisY = lanes ? lanesTop + lanes.levels.length * LANE + 2 : baseline
  const fullHeight = axisY + bottom
  const x = (t: number) => left + (plotWidth * Math.min(Math.max(t, 0), length)) / length
  const y = (balance: number) => top + plotHeight * (1 - (balance - scale.bottom) / (scale.top - scale.bottom))

  const axis = timeAxis(length, plotWidth / TICK_ROOM)
  // 靠边的刻度往里让，不被切掉
  const tickX = (t: number) => {
    const half = textWidth(timeTick(t, axis), TICK_SIZE) / 2
    return Math.min(Math.max(x(t), half + 1), width - half - 1)
  }
  const labelsApart = Math.abs(y(end) - y(start)) >= LABELS_APART

  // 曲线重新读过（点击中每几秒一次）后点可能挪了位置：那一笔不在原处就按它的秒数再找
  const shown = reading === null ? null
    : points[reading.index]?.t === reading.t ? reading.index : nearestReading(points, reading.t)
  const point = shown === null ? null : points[shown]
  const move = (index: number | null) => setReading(index === null ? null : { index, t: points[index].t })

  const onPointerMove = (event: PointerEvent<SVGRectElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const index = nearestReading(points, ((event.clientX - box.left) / Math.max(box.width, 1)) * length)
    if (index !== shown) move(index)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const last = points.length - 1
    let next: number | null
    if (event.key === 'ArrowRight') next = shown === null ? 0 : Math.min(last, shown + 1)
    else if (event.key === 'ArrowLeft') next = shown === null ? last : Math.max(0, shown - 1)
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = last
    else if (event.key === 'Escape') next = null
    else return
    event.preventDefault()
    move(next)
  }

  const clock = point ? readingClock(curve.startedAt, point.t) : ''
  const when = point ? `${clock ? `${clock} · ` : ''}开始后 ${formatDuration(point.t)}` : ''
  const gain = point ? moneyText(point.balance - start, true) : ''
  const share = point ? gainPercent(point.balance, start) : ''
  // 那一笔余额读到的时候用的是哪一档：这一次读到过倍率才说
  const run = point && lanes ? stakeAt(curve.stakes, point.t) : null
  const staked = !point || !lanes ? '' : run === null ? '还没开始点' : run.stake === null ? '没读到' : stakeText(run.stake)
  const flipped = point !== null && x(point.t) > width * 0.55
  return (
    <div ref={ref} className="ws-chart" style={{ height: fullHeight }} tabIndex={0} role="group" onKeyDown={onKeyDown}
      onBlur={() => setReading(null)}
      aria-label={`第 ${curve.sessionId} 次点击的余额曲线：本金 ${moneyText(start)}，最后 ${ending}，最低 ${moneyText(low)}，`
        + `最高 ${moneyText(high)}。${lanes ? `下面是点击时的倍率，用过 ${laneNames.join('、')}。` : ''}用左右方向键逐笔查看`}>
      {width > 0 && (
        <svg width={width} height={fullHeight} aria-hidden="true">
          {scale.ticks.map((tick, index) => (
            <g key={tick}>
              <line className={tick === 0 ? 'ws-chart-base' : 'ws-chart-grid'} x1={left} x2={left + plotWidth} y1={y(tick)} y2={y(tick)} />
              <text className="ws-chart-tick" x={left - 6} y={y(tick) + 4} textAnchor="end">{tickLabels[index]}</text>
            </g>
          ))}
          {lanes && <StakeMarks lanes={lanes} left={left} plotWidth={plotWidth} length={length} top={lanesTop} />}
          {axis.ticks.map(t => (
            <g key={t}>
              <line className="ws-chart-base" x1={x(t)} x2={x(t)} y1={axisY} y2={axisY + 4} />
              <text className="ws-chart-tick" x={tickX(t)} y={axisY + 17} textAnchor="middle">{timeTick(t, axis)}</text>
            </g>
          ))}
          <text className="ws-chart-caption" x={left + plotWidth / 2} y={axisY + 34} textAnchor="middle">{axis.caption}</text>
          <line className="ws-chart-ref" x1={left} x2={left + plotWidth} y1={y(start)} y2={y(start)} />
          <text className="ws-chart-ref-label" x={left + plotWidth + 8} y={y(start) + 4}>{principal}</text>
          <path className="ws-chart-line" stroke={BALANCE_COLOR} d={stepPath(points, x, y, length)} />
          <circle className="ws-chart-dot" cx={x(length)} cy={y(end)} r={4} fill={BALANCE_COLOR} />
          {labelsApart && <text className="ws-chart-end" x={x(length) + 8} y={y(end) + 4}>{ending}</text>}
          {point && (
            <g>
              <line className="ws-chart-cross" x1={x(point.t)} x2={x(point.t)} y1={top} y2={axisY} />
              <circle className="ws-chart-dot" cx={x(point.t)} cy={y(point.balance)} r={4} fill={BALANCE_COLOR} />
            </g>
          )}
          <rect className="ws-chart-hit" x={left} y={0} width={plotWidth} height={fullHeight} fill="transparent"
            style={{ cursor: 'crosshair' }} onPointerMove={onPointerMove} onPointerLeave={() => setReading(null)} />
        </svg>
      )}
      {point && width > 0 && (
        <div className={`ws-chart-tip ws-balance-tip${flipped ? ' ws-chart-tip-left' : ''}`} style={{ left: x(point.t), top }}>
          <div className="ws-tip-head">{when}</div>
          <div className="ws-balance-tip-row"><span>余额</span><strong>{moneyText(point.balance)}</strong></div>
          <div className="ws-balance-tip-row">
            <span>比本金</span>
            <span><strong>{gain}</strong>{share && point.balance !== start && <small>{share}</small>}</span>
          </div>
          {staked && (
            <div className="ws-balance-tip-row">
              <span className="ws-gain-value"><i className="ws-swatch" style={{ background: STAKE_COLOR }} />倍率</span>
              <strong>{staked}</strong>
            </div>
          )}
        </div>
      )}
      <span className="sr-only" aria-live="polite">
        {point ? `${when}：余额 ${moneyText(point.balance)}，比本金 ${gain}${share && point.balance !== start ? `（${share}）` : ''}`
          + `${staked ? `，倍率 ${staked}` : ''}` : ''}
      </span>
    </div>
  )
}
