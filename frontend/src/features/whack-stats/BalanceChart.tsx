import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { moneyText, type WhackBalanceCurve } from '../../entities/whack'
import { formatDuration } from '../../shared/lib'
import {
  BALANCE_COLOR, axisMoney, curveLength, gainPercent, moneyUnit, nearestReading, rangeScale, readingClock, stepPath,
  timeAxis, timeTick,
} from './balance'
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

/** 指针（或方向键）停在哪一笔上：第几个点，和它在第几秒：曲线重新读过后凭秒数找回同一笔。 */
interface Reading {
  index: number
  t: number
}

/**
 * 一次点击的余额曲线：一条阶梯线（每一笔余额保持到下一笔），纵轴贴着余额的范围、不从 0 起，本金是一条虚线。
 * 指针移到图上（或聚焦后按 ←/→、Home、End）逐笔读数，Esc 收起。没有读到余额的曲线不画。
 */
export function BalanceChart({ curve, height = 300 }: {
  curve: WhackBalanceCurve
  /** 整张图的高，轴上的字也在里面。 */
  height?: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  const [reading, setReading] = useState<Reading | null>(null)

  const { points, start, end, low, high } = curve
  if (points.length === 0 || start === null || end === null || low === null || high === null) return null

  const length = curveLength(curve)
  const scale = rangeScale(low, high)
  const unit = moneyUnit(scale.top, scale.step)
  const tickLabels = scale.ticks.map(tick => axisMoney(tick, unit))
  const principal = `本金 ${moneyText(start)}`
  const ending = moneyText(end)

  const top = 14
  const bottom = 42
  const left = Math.ceil(Math.max(...tickLabels.map(text => textWidth(text, TICK_SIZE)))) + 10
  const right = Math.ceil(Math.max(textWidth(principal, LABEL_SIZE), textWidth(ending, LABEL_SIZE))) + 16
  const plotWidth = Math.max(1, width - left - right)
  const plotHeight = Math.max(1, height - top - bottom)
  const baseline = top + plotHeight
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
  const flipped = point !== null && x(point.t) > width * 0.55
  return (
    <div ref={ref} className="ws-chart" style={{ height }} tabIndex={0} role="group" onKeyDown={onKeyDown}
      onBlur={() => setReading(null)}
      aria-label={`第 ${curve.sessionId} 次点击的余额曲线：本金 ${moneyText(start)}，最后 ${ending}，最低 ${moneyText(low)}，`
        + `最高 ${moneyText(high)}。用左右方向键逐笔查看`}>
      {width > 0 && (
        <svg width={width} height={height} aria-hidden="true">
          {scale.ticks.map((tick, index) => (
            <g key={tick}>
              <line className={tick === 0 ? 'ws-chart-base' : 'ws-chart-grid'} x1={left} x2={left + plotWidth} y1={y(tick)} y2={y(tick)} />
              <text className="ws-chart-tick" x={left - 6} y={y(tick) + 4} textAnchor="end">{tickLabels[index]}</text>
            </g>
          ))}
          {axis.ticks.map(t => (
            <g key={t}>
              <line className="ws-chart-base" x1={x(t)} x2={x(t)} y1={baseline} y2={baseline + 4} />
              <text className="ws-chart-tick" x={tickX(t)} y={baseline + 17} textAnchor="middle">{timeTick(t, axis)}</text>
            </g>
          ))}
          <text className="ws-chart-caption" x={left + plotWidth / 2} y={baseline + 34} textAnchor="middle">{axis.caption}</text>
          <line className="ws-chart-ref" x1={left} x2={left + plotWidth} y1={y(start)} y2={y(start)} />
          <text className="ws-chart-ref-label" x={left + plotWidth + 8} y={y(start) + 4}>{principal}</text>
          <path className="ws-chart-line" stroke={BALANCE_COLOR} d={stepPath(points, x, y, length)} />
          <circle className="ws-chart-dot" cx={x(length)} cy={y(end)} r={4} fill={BALANCE_COLOR} />
          {labelsApart && <text className="ws-chart-end" x={x(length) + 8} y={y(end) + 4}>{ending}</text>}
          {point && (
            <g>
              <line className="ws-chart-cross" x1={x(point.t)} x2={x(point.t)} y1={top} y2={baseline} />
              <circle className="ws-chart-dot" cx={x(point.t)} cy={y(point.balance)} r={4} fill={BALANCE_COLOR} />
            </g>
          )}
          <rect className="ws-chart-hit" x={left} y={0} width={plotWidth} height={height} fill="transparent"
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
        </div>
      )}
      <span className="sr-only" aria-live="polite">
        {point ? `${when}：余额 ${moneyText(point.balance)}，比本金 ${gain}${share && point.balance !== start ? `（${share}）` : ''}` : ''}
      </span>
    </div>
  )
}
