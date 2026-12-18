import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { moneyText } from '../../entities/whack'
import { durationText } from './format'
import { GAIN_COLORS, gainScale, gainTick, gainUnit, type GainBucket, type GainGroup } from './gain'
import { textWidth } from './trend'
import { useWidth } from './useWidth'

/** 刻度文字的字号。 */
const TICK_SIZE = 11
/** 最后一格旁边「累计」那行字的字号。 */
const LABEL_SIZE = 12
/** 柱子最宽这么多像素；格子更宽时两边留空。 */
const BAR_MAX = 24
/** 相邻两根柱子之间留的空。 */
const BAR_GAP = 2
/** 一格至少这么宽（柱子 4 像素加上空）：放不下的只画最近的那些格。 */
const SLOT_MIN = 6
/** 再小的盈亏也画这么高：不然看不见。 */
const BAR_MIN = 2
/** 横轴上相邻两个刻度的字之间至少隔这么多像素。 */
const TICK_GAP = 10

/**
 * 一根柱子：从 yFrom（前一格的累计）画到 yTo（这一格的累计），到的那一头是圆角，起的那一头是方的。
 */
function barPath(x: number, width: number, yFrom: number, yTo: number): string {
  const radius = Math.min(4, width / 2, Math.abs(yTo - yFrom))
  // 往上画（赚）时圆角在上面，往下画（亏）时在下面
  const inward = yTo < yFrom ? radius : -radius
  const right = x + width
  const at = (value: number) => value.toFixed(1)
  return `M${at(x)},${at(yFrom)}V${at(yTo + inward)}Q${at(x)},${at(yTo)} ${at(x + radius)},${at(yTo)}`
    + `H${at(right - radius)}Q${at(right)},${at(yTo)} ${at(right)},${at(yTo + inward)}V${at(yFrom)}Z`
}

/** 横轴上哪几格写字：均匀地隔着写，最近的一格一定写，字之间不挤。 */
function labelled(ticks: readonly string[], slot: number): Set<number> {
  const widest = Math.max(...ticks.map(tick => textWidth(tick, TICK_SIZE)))
  const every = Math.max(1, Math.ceil((widest + TICK_GAP) / slot))
  const last = ticks.length - 1
  return new Set(ticks.map((_, index) => index).filter(index => (last - index) % every === 0))
}

/**
 * 盈亏的瀑布图：一格是一天（或一次点击），柱子从前一格的累计画到这一格的累计：往上是赚（蓝），往下是亏（红），
 * 最后一根柱子到的地方就是这个范围的盈亏合计。纵轴总带着 0。格子太多放不下时只画最近的那些，从更早那些的累计接着画，
 * 图下面说明。指针移到一格上（或聚焦后按 ←/→、Home、End）读数，Esc 收起。
 */
export function GainChart({ buckets, group, liveId = null, height = 280 }: {
  /** 最早的在前。 */
  buckets: readonly GainBucket[]
  group: GainGroup
  /** 正在点击的那一次；没在点击时为 null。 */
  liveId?: number | null
  /** 整张图的高，轴上的字也在里面。 */
  height?: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  /** 指针（或方向键）停在哪一格上：记它的 key，重新读过以后还是那一格。 */
  const [pointed, setPointed] = useState<string | null>(null)

  if (buckets.length === 0) return null
  const total = buckets[buckets.length - 1].cumulative
  const ending = `累计 ${moneyText(total, true)}`

  const top = 16
  const bottom = 28
  const right = Math.ceil(textWidth(ending, LABEL_SIZE)) + 18
  const levelsOf = (list: readonly GainBucket[]) => {
    // 这些格是从哪个数接着画的：它们前面那些格的累计
    const base = list[0].cumulative - (list[0].gain ?? 0)
    const values = [base, ...list.map(bucket => bucket.cumulative)]
    return { base, scale: gainScale(Math.min(...values), Math.max(...values)) }
  }
  const leftOf = (labels: readonly string[]) => Math.ceil(Math.max(...labels.map(text => textWidth(text, TICK_SIZE)))) + 10

  // 先按全部的格量左边要留多宽，看放得下几格；放不下时只画最近的那些，再按它们重新量一遍
  const whole = levelsOf(buckets)
  const wholeUnit = gainUnit(whole.scale)
  const wholeLeft = leftOf(whole.scale.ticks.map(tick => gainTick(tick, wholeUnit)))
  const room = Math.max(1, Math.floor((width - right - wholeLeft) / SLOT_MIN))
  const drawn = buckets.length > room ? buckets.slice(buckets.length - room) : buckets
  /** 图上没画的更早的格数。 */
  const earlier = buckets.length - drawn.length
  const { base, scale } = earlier > 0 ? levelsOf(drawn) : whole
  const unit = gainUnit(scale)
  const tickLabels = scale.ticks.map(tick => gainTick(tick, unit))
  const left = leftOf(tickLabels)
  const plotWidth = Math.max(1, width - left - right)
  const plotHeight = Math.max(1, height - top - bottom)
  const baseline = top + plotHeight
  const slot = plotWidth / drawn.length
  const barWidth = Math.max(1, Math.min(BAR_MAX, slot - BAR_GAP))
  const y = (value: number) => top + plotHeight * (1 - (value - scale.bottom) / (scale.top - scale.bottom))
  const barX = (index: number) => left + slot * index + (slot - barWidth) / 2
  const shownTicks = labelled(drawn.map(bucket => bucket.tick), slot)

  const index = pointed === null ? -1 : drawn.findIndex(bucket => bucket.key === pointed)
  const bucket = index >= 0 ? drawn[index] : null
  const before = (at: number) => (at === 0 ? base : drawn[at - 1].cumulative)
  const move = (next: number | null) => setPointed(next === null ? null : drawn[next].key)

  const onPointerMove = (event: PointerEvent<SVGRectElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const at = Math.floor(((event.clientX - box.left) / Math.max(box.width, 1)) * drawn.length)
    const next = Math.min(drawn.length - 1, Math.max(0, at))
    if (next !== index) move(next)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const last = drawn.length - 1
    let next: number | null
    if (event.key === 'ArrowRight') next = index < 0 ? 0 : Math.min(last, index + 1)
    else if (event.key === 'ArrowLeft') next = index < 0 ? last : Math.max(0, index - 1)
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = last
    else if (event.key === 'Escape') next = null
    else return
    event.preventDefault()
    move(next)
  }

  const running = bucket !== null && liveId !== null && bucket.rows.some(row => row.sessionId === liveId)
  const gainText = bucket === null ? '' : bucket.gain === null ? '没读到余额' : moneyText(bucket.gain, true)
  const detail = bucket === null ? ''
    : group === 'day' ? `${bucket.rows.length} 次点击 · 点了 ${durationText(bucket.seconds)}`
      : `点了 ${durationText(bucket.seconds)}`
  const only = bucket !== null && group === 'session' ? bucket.rows[0] : null
  const center = index >= 0 ? left + slot * (index + 0.5) : 0
  const flipped = center > width * 0.55
  const lastX = barX(drawn.length - 1) + barWidth
  return (
    <>
      <div ref={ref} className="ws-chart ws-gain-chart" style={{ height }} tabIndex={0} role="group"
        onKeyDown={onKeyDown} onBlur={() => setPointed(null)}
        aria-label={`${group === 'day' ? '每一天' : '每一次点击'}的盈亏，共 ${drawn.length} 格，${ending}。用左右方向键逐格查看`}>
        {width > 0 && (
          <svg width={width} height={height} aria-hidden="true">
            {bucket && <rect className="ws-gain-band" x={left + slot * index} y={top} width={slot} height={plotHeight} />}
            {scale.ticks.map((tick, at) => (
              <g key={tick}>
                <line className={tick === 0 ? 'ws-chart-base' : 'ws-chart-grid'} x1={left} x2={left + plotWidth}
                  y1={y(tick)} y2={y(tick)} />
                <text className="ws-chart-tick" x={left - 6} y={y(tick) + 4} textAnchor="end">{tickLabels[at]}</text>
              </g>
            ))}
            {drawn.map((entry, at) => shownTicks.has(at) && (
              <text key={entry.key} className="ws-chart-tick" x={left + slot * (at + 0.5)} y={baseline + 17}
                textAnchor="middle">{entry.tick}</text>
            ))}
            {drawn.map((entry, at) => {
              const from = y(before(at))
              const level = y(entry.cumulative)
              const x = barX(at)
              // 相邻两格之间一条细线：这一格的累计就是下一格的起点
              const link = at < drawn.length - 1 && (
                <line className="ws-gain-link" x1={x + barWidth} x2={barX(at + 1)} y1={level} y2={level} />
              )
              if (entry.gain === null || entry.gain === 0) {
                // 没赚没亏：一道短横；没读到余额：空着
                return (
                  <g key={entry.key}>
                    {link}
                    {entry.gain === 0 && <rect className="ws-gain-flat" x={x} y={from - 1} width={barWidth} height={2} />}
                  </g>
                )
              }
              const to = Math.abs(level - from) >= BAR_MIN ? level : from + (entry.gain > 0 ? -BAR_MIN : BAR_MIN)
              return (
                <g key={entry.key}>
                  {link}
                  <path className={at === index ? 'ws-gain-bar ws-gain-bar-hover' : 'ws-gain-bar'}
                    fill={entry.gain > 0 ? GAIN_COLORS.up : GAIN_COLORS.down} d={barPath(x, barWidth, from, to)} />
                </g>
              )
            })}
            <text className="ws-chart-end" x={lastX + 8} y={Math.min(Math.max(y(total) + 4, top + 10), baseline)}>
              {ending}
            </text>
            <rect className="ws-chart-hit" x={left} y={0} width={plotWidth} height={height} fill="transparent"
              onPointerMove={onPointerMove} onPointerLeave={() => setPointed(null)} />
          </svg>
        )}
        {bucket && width > 0 && (
          <div className={`ws-chart-tip ws-balance-tip${flipped ? ' ws-chart-tip-left' : ''}`} style={{ left: center, top }}>
            <div className="ws-tip-head">{bucket.title}{running ? ' · 还在进行' : ''}</div>
            <div className="ws-balance-tip-row">
              <span>盈亏</span>
              <span className="ws-gain-value">
                {bucket.gain !== null && bucket.gain !== 0 && (
                  <i className="ws-swatch" style={{ background: bucket.gain > 0 ? GAIN_COLORS.up : GAIN_COLORS.down }} />
                )}
                <strong>{gainText}</strong>
              </span>
            </div>
            <div className="ws-balance-tip-row"><span>累计</span><strong>{moneyText(bucket.cumulative, true)}</strong></div>
            {only && only.start !== null && only.end !== null && (
              <div className="ws-balance-tip-row">
                <span>本金 → 最后</span><span>{moneyText(only.start)} → {moneyText(only.end)}</span>
              </div>
            )}
            <div className="ws-gain-tip-note">
              {detail}{bucket.unread > 0 && bucket.gain !== null ? ` · ${bucket.unread} 次没读到余额` : ''}
            </div>
          </div>
        )}
        <span className="sr-only" aria-live="polite">
          {bucket ? `${bucket.title}：盈亏 ${gainText}，累计 ${moneyText(bucket.cumulative, true)}，${detail}` : ''}
        </span>
      </div>
      {width > 0 && earlier > 0 && (
        <p className="ws-gain-cut">
          格子太多，图上只画最近的 {drawn.length} 格：更早的 {earlier} 格合计 {moneyText(base, true)}，图从这个数接着画。下面的表格里是全部。
        </p>
      )}
    </>
  )
}
