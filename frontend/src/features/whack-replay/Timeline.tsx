import {
  memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent,
  type PointerEvent, type UIEvent,
} from 'react'
import { REPLAY_COLORS, type ReplayPlan, type ReplayRun } from '../../entities/whack-replay'
import { OUTCOME_COLORS, useWidth } from '../whack-stats'
import {
  BOSS_EMPTY_TEXT, BOSS_TITLE, END_KEY_X, END_TEXT_X, FIRED_COLOR, GAIN_EMPTY_TEXT, KEYS_HINT, KEY_COLOR, LANE_BAR,
  STOP_TEXT, keepInView, keyAction, placeText, readingOf, readingSentence, revealScroll, spotAt, stakeTitle,
  timelineFocus, timelineLabel, timelineLegend, timelineModel, tipPlace, tipStyle, wrapAtDots,
  type LegendEntry, type TimelineModel, type TimelineReading,
} from './timelineModel'
import './timeline.css'

/** 时间线图的参数。 */
export interface ReplayTimelineProps {
  run: ReplayRun
  /** 现在选着的方案：触发的规则是第几条、怎么说，从它来。有没有「规则下」看的是 `run`，不是它。 */
  plan: ReplayPlan | null
  /** 选中的大怪 id。 */
  selected: number | null
  /** 1 / 2 / 4 / 8：图的宽是容器的几倍；放大以后画图的那一块横向滚。 */
  zoom: number
  onSelect(id: number | null): void
  /** 看这只的每一下（上层打开 EventDialog）。 */
  onOpen(id: number): void
}

/** 菱形（钥匙）、圆点（触发了规则）：图例和读数框里用的小记号，和图上画的是一个形状。 */
function Glyph({ shape, color }: { shape: 'diamond' | 'dot'; color: string }) {
  return (
    <svg className="wr-tl-glyph" width={12} height={12} viewBox="0 0 12 12" aria-hidden="true">
      {shape === 'diamond'
        ? <path d="M6,1l5,5l-5,5l-5,-5Z" fill={color} />
        : <circle cx={6} cy={6} r={2.5} fill={color} />}
    </svg>
  )
}

/** 图例里的一个记号。 */
function LegendKey({ entry }: { entry: LegendEntry }) {
  if (entry.shape === 'line') return <i className="ws-key" style={{ background: entry.color }} />
  if (entry.shape === 'block') return <i className="ws-swatch" style={{ background: entry.color }} />
  return <Glyph shape={entry.shape} color={entry.color} />
}

/** 图上面的一行图例。crowded：触发了规则的圆点太密、这一次没画。 */
const TimelineLegend = memo(function TimelineLegend({ ruled, crowded }: { ruled: boolean; crowded: boolean }) {
  return (
    <ul className="ws-legend wr-tl-legend" aria-label="时间线图例">
      {timelineLegend(ruled, crowded).map(entry => (
        <li key={entry.key}><LegendKey entry={entry} />{entry.label}</li>
      ))}
    </ul>
  )
})

/**
 * 留在原处不跟着图横向滚的那些字：三块各自的刻度、每一行是哪一档、每一块的标题、横轴的说明。标题比这一条
 * 宽，画到右边画图的那一块上面去（那里是两块之间的空）。指针在图上移动、选中变了，它都不用重画。
 */
const AxisMarks = memo(function AxisMarks({ model, captionX }: {
  model: TimelineModel
  /** 横轴的说明写在哪儿（中心）。 */
  captionX: number
}) {
  const { layout, gain } = model
  const { left } = layout
  return (
    <svg className="wr-tl-axis" width={left} height={layout.height} aria-hidden="true">
      {gain
        ? gain.ticks.map((tick, at) => (
            <text key={at} className="ws-chart-tick" x={left - 6} y={tick.y + 4} textAnchor="end">{tick.label}</text>
          ))
        : <text className="wr-tl-note" x={left} y={layout.gain.top + 17}>{GAIN_EMPTY_TEXT}</text>}
      {model.bosses.length > 0
        ? <text className="wr-tl-title" x={left} y={layout.boss.top - 9}>{BOSS_TITLE}</text>
        : <text className="wr-tl-note" x={left} y={layout.boss.top - 9}>{BOSS_EMPTY_TEXT}</text>}
      {model.bossTicks.map((tick, at) => (
        <text key={at} className="ws-chart-tick" x={left - 6} y={tick.y + 4} textAnchor="end">{tick.label}</text>
      ))}
      {layout.stake && <text className="wr-tl-title" x={left} y={layout.stake.top - 9}>{stakeTitle(model.ruled)}</text>}
      {model.rows.map(row => (
        <text key={row.stake} className="ws-chart-tick" x={left - 6} y={row.y + LANE_BAR - 2} textAnchor="end">{row.label}</text>
      ))}
      <text className="ws-chart-caption" x={captionX} y={layout.axisY + 34} textAnchor="middle">{model.caption}</text>
    </svg>
  )
})

/**
 * 图上不随指针变的全部：盈亏的网格和两条线、每只大怪的矩形、钥匙、触发了规则的圆点、倍率的行和段、横轴、
 * 规则停的那条线。一场最多三百多只大怪、一千多个曲线点，指针移动、选中变了都不用重画它。
 */
const PlotMarks = memo(function PlotMarks({ model }: { model: TimelineModel }) {
  const { layout, gain, stop } = model
  const { plotWidth, boss, stake, axisY } = layout
  return (
    <g>
      {gain && gain.ticks.map((tick, at) => (
        <line key={at} className={tick.base ? 'ws-chart-base' : 'ws-chart-grid'} x1={0} x2={plotWidth}
          y1={tick.y} y2={tick.y} />
      ))}
      {gain && <path className="ws-chart-line" stroke={REPLAY_COLORS.actual} d={gain.actual} />}
      {gain && gain.rule && <path className="ws-chart-line" stroke={REPLAY_COLORS.rule} d={gain.rule} />}

      {/* 基线：大怪的矩形从它往上、往下画，钥匙画在它上面；两样都没有就不画这条线 */}
      {(model.marks.length > 0 || model.keyXs.length > 0) && (
        <line className="ws-chart-base" x1={0} x2={plotWidth} y1={boss.base} y2={boss.base} />
      )}
      {model.bossTicks.map((tick, at) => !tick.base && (
        <line key={at} className="ws-chart-grid" x1={0} x2={plotWidth} y1={tick.y} y2={tick.y} />
      ))}
      {/* 触发了规则的圆点画在矩形下面：缩得很小、挤在一起时它不盖住旁边那几只的矩形；放大以后它旁边是空的，照样看得清 */}
      {model.firedPath && <path className="wr-tl-mark" fill={FIRED_COLOR} d={model.firedPath} />}
      {/* 一只一个矩形，按开打的先后画：缩得很小、压着的时候后一只在上面，指针也是这么找的 */}
      <g className="wr-tl-bosses">
        {model.marks.map(mark => (
          <rect key={mark.id} x={mark.x} y={mark.y} width={mark.width} height={mark.height}
            fill={OUTCOME_COLORS[mark.result]} />
        ))}
      </g>

      <g className="wr-tl-lanes">
        {model.rows.map(row => (
          <rect key={row.stake} className="ws-stake-track" x={0} y={row.y} width={plotWidth} height={LANE_BAR} rx={3} />
        ))}
        {model.laneActual && <path fill={REPLAY_COLORS.actual} d={model.laneActual} />}
        {model.laneRule && <path fill={REPLAY_COLORS.rule} d={model.laneRule} />}
      </g>

      {/* 规则停的那一刻：三块里各一截虚线，不穿过两块之间的标题 */}
      {stop && (
        <g>
          <line className="ws-chart-ref" x1={stop.x} x2={stop.x} y1={4} y2={layout.gain.bottom} />
          <line className="ws-chart-ref" x1={stop.x} x2={stop.x} y1={boss.top} y2={boss.bottom} />
          {stake && <line className="ws-chart-ref" x1={stop.x} x2={stop.x} y1={stake.top} y2={stake.bottom} />}
          <text className="ws-chart-ref-label" x={stop.x + (stop.left ? -6 : 6)} y={layout.gain.top - 7}
            textAnchor={stop.left ? 'end' : 'start'}>
            {STOP_TEXT}
          </text>
        </g>
      )}

      {model.keysPath && <path className="wr-tl-mark" fill={KEY_COLOR} d={model.keysPath} />}

      {/* 线的末端：名字和数写在绘图区右边，前面一个同色的小圆点；线没画到右沿（规则提前停了）时它停的地方也点一个 */}
      {gain && gain.ends.map(end => (
        <g key={end.key}>
          {end.x < plotWidth - 0.5 && <circle className="ws-chart-dot" cx={end.x} cy={end.y} r={4} fill={end.color} />}
          <circle cx={plotWidth + END_KEY_X} cy={end.labelY} r={3.5} fill={end.color} />
          <text className="ws-chart-end" x={plotWidth + END_TEXT_X} y={end.labelY + 4}>{end.text}</text>
        </g>
      ))}

      <line className="ws-chart-base" x1={0} x2={plotWidth} y1={axisY} y2={axisY} />
      {model.ticks.map((tick, at) => (
        <g key={at}>
          <line className="ws-chart-base" x1={tick.x} x2={tick.x} y1={axisY} y2={axisY + 4} />
          <text className="ws-chart-tick" x={tick.labelX} y={axisY + 17} textAnchor="middle">{tick.label}</text>
        </g>
      ))}
    </g>
  )
})

/**
 * 读数框：指针（或方向键选中的那只）所在那一刻的盈亏、那里的大怪和钥匙。颜色只在前面的小记号上，字都是文字色。
 * 它不是读数的唯一途径：同样的数在下面的表格里都有。
 */
export function ReadingTip({ reading, place, at, top, flipped, span }: {
  reading: TimelineReading
  /** 「第 3 只，共 174 只」；那里没有大怪时是空的。 */
  place: string
  /** 指着的那一处在容器里横向的位置，和框的上沿。 */
  at: number
  top: number
  /** 翻到那一处的左边。 */
  flipped: boolean
  /** 容器的宽。 */
  span: number
}) {
  const { boss } = reading
  return (
    <div className={`ws-chart-tip ws-balance-tip wr-tl-tip${flipped ? ' wr-tl-tip-left' : ''}`}
      style={{ ...tipStyle(at, flipped, span), top }}>
      <div className="ws-tip-head">{reading.when}</div>
      {reading.gains.map(line => (
        <div key={line.key} className="ws-balance-tip-row">
          <span className="ws-gain-value"><i className="ws-key" style={{ background: line.color }} />{line.label}</span>
          <span><strong>{line.value}</strong>{line.note && <small>{line.note}</small>}</span>
        </div>
      ))}
      {reading.gainNote && <div className="wr-tl-tip-note">{reading.gainNote}</div>}
      {boss && (
        <div className="wr-tl-tip-part">
          {place && <div className="wr-tl-tip-note">{place}</div>}
          <div className="wr-tl-tip-line">
            <i className="ws-swatch" style={{ background: OUTCOME_COLORS[boss.result] }} />
            <span>{wrapAtDots(boss.line)}</span>
          </div>
          {boss.sides.map(side => (
            <div key={side.key} className="ws-balance-tip-row">
              <span>{side.stake === null ? side.label : `${side.label}倍率 ${side.stake}`}</span>
              {side.stake === null ? <strong>{side.gain}</strong> : <span>这只 <strong>{side.gain}</strong></span>}
            </div>
          ))}
          {boss.fired.map((text, at) => <div key={at} className="wr-tl-tip-fired">触发了{text}</div>)}
          {boss.after !== null && <div className="wr-tl-tip-note">这只之后用 {boss.after}</div>}
        </div>
      )}
      {reading.bonus && (
        <div className="wr-tl-tip-part wr-tl-tip-line">
          <Glyph shape="diamond" color={KEY_COLOR} />
          <span>{wrapAtDots(reading.bonus)}</span>
        </div>
      )}
    </div>
  )
}

/** 指针在绘图区的第几个像素上：那块透明的矩形和绘图区一样宽，跟着图一起滚。 */
function pixelUnder(clientX: number, hit: Element, plotWidth: number): number {
  const box = hit.getBoundingClientRect()
  const px = ((clientX - box.left) / Math.max(box.width, 1)) * plotWidth
  return Math.round(Math.min(Math.max(px, 0), plotWidth))
}

/**
 * 量好了宽度的时间线图（`ReplayTimeline` 量了容器的宽再交给它；宽度是 0 时先不画）。
 *
 * 从左到右是这一场开始后的时间，上下叠着三块、各有各的刻度：盈亏（实际、规则下两条阶梯线，相对本金）、
 * 每只大怪（向上是赚、向下是亏，颜色是结果）、大怪上用的倍率（一档一行）。左边的刻度和每一块的标题留在原处，
 * 放大以后只有画图的那一块横向滚。
 *
 * 指针在图上移动：一条贯穿三块的竖线，读数框写那一刻的盈亏、那里的大怪和钥匙。点一下选中指针下的那只（空的
 * 地方是取消选中）。聚焦后 ←、→ 选上一只、下一只，Home、End 第一只、最后一只，回车看每一下，Esc 取消选中；
 * 选中的那只不在看得见的那一截里时把它横向滚进来。
 */
export function TimelineFigure({ run, plan, selected, zoom, onSelect, onOpen, width }: ReplayTimelineProps & {
  /** 容器的宽；还没量到时是 0。 */
  width: number
}) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const hitRef = useRef<SVGRectElement>(null)
  const hintId = useId()
  /** 指针在绘图区的第几个像素上；不在图上为 null。 */
  const [hover, setHover] = useState<number | null>(null)
  /** 最近一次是用键盘在图上操作的：这时读数跟着选中的那只走。 */
  const [typing, setTyping] = useState(false)
  /** 画图的那一块横向滚到了哪儿：读数框跟着它指的那一处走。 */
  const [scrolled, setScrolled] = useState(0)
  // 排一遍图只看重放的结果、容器的宽和放大的倍数：指针移动、选中变了都不重排
  const model = useMemo(() => timelineModel(run, width, zoom), [run, width, zoom])

  /** 指针最后在屏幕的哪儿（clientX）；不在图上、或者读数让给了键盘时为 null。 */
  const pointer = useRef<number | null>(null)
  /** 图滚到了哪儿，按最近一次滚动记的：图刚变窄时浏览器已经把它夹回去了，要的是变窄之前的那个数。 */
  const scrollWas = useRef(0)
  /** 刚在图上点出来的那只（或者点空了：null 以外用 0 记不了，所以单记一个标志）。 */
  const clicked = useRef<{ id: number | null } | null>(null)
  /** 上一次画的是哪一场、绘图区多宽、画在哪一块上。 */
  const drawn = useRef<{ session: number; plotWidth: number; scroller: HTMLDivElement } | null>(null)

  const sessionId = run.session.id
  const ready = model !== null

  /**
   * 记下图滚到了哪儿。滚动事件要到下一帧才来：刚用代码滚过、指针刚动的时候直接问一下，读数框就不会晚一帧才跟上。
   */
  function noteScroll(next: number) {
    scrollWas.current = next
    setScrolled(current => (current === next ? current : next))
  }

  // 换了一场：回到开头。图变宽、变窄了（放大、缩小，或者容器变了）：选中的那只原来看得见就让它留在原处，
  // 不然看得见的那一截中间还是原来那个时刻
  useLayoutEffect(() => {
    const scroller = scrollRef.current
    if (!scroller || !model) return
    const { plotWidth, left } = model.layout
    const was = drawn.current
    drawn.current = { session: sessionId, plotWidth, scroller }
    if (was && was.session !== sessionId) {
      scroller.scrollLeft = 0
    } else if (was && was.plotWidth !== plotWidth) {
      const chosen = selected !== null ? model.index.get(selected) : undefined
      const anchor = chosen !== undefined ? model.marks[chosen].x / plotWidth : null
      scroller.scrollLeft = keepInView(scrollWas.current, width, left, was.plotWidth, plotWidth, anchor)
    } else if (was && was.scroller !== scroller) {
      // 能滚的那一块是重新画出来的（容器的宽一度是 0：这一页被收起来过）：回到原来滚到的地方
      scroller.scrollLeft = scrollWas.current
    }
    // 动没动都照实记一遍：读数框是照这个数摆的
    noteScroll(scroller.scrollLeft)
    // 依赖里没有选中的那只：选中变了不归这里管（见下面），这里只管图换了、变宽变窄了
  }, [model, sessionId, width])

  // 选中的那只换了（在表格里点的、用方向键选的）而它不在看得见的那一截里：把它横向滚进来。在图上点出来的
  // 不滚：它就在指针下面。放大、重放的结果回来也不滚：只在选中的那只换了的时候
  useEffect(() => {
    const byPointer = clicked.current !== null && clicked.current.id === selected
    clicked.current = null
    const scroller = scrollRef.current
    if (!scroller || !model || selected === null || byPointer) return
    const at = model.index.get(selected)
    if (at === undefined) return
    const mark = model.marks[at]
    const target = revealScroll(mark.x, mark.x + mark.width, scroller.scrollLeft, width, model.layout.left, model.layout.total)
    if (target === null) return
    scroller.scrollLeft = target
    noteScroll(scroller.scrollLeft)
    // 依赖里只有选中的那只（和图画出来了没有）：这是有意的，见上面
  }, [selected, ready])

  const onPointerMove = (event: PointerEvent<SVGRectElement>) => {
    if (!model) return
    pointer.current = event.clientX
    if (scrollRef.current) noteScroll(scrollRef.current.scrollLeft)
    const px = pixelUnder(event.clientX, event.currentTarget, model.layout.plotWidth)
    if (px !== hover) setHover(px)
    if (typing) setTyping(false)
  }

  const onPointerLeave = () => {
    pointer.current = null
    setHover(null)
  }

  const onClick = (event: MouseEvent<SVGRectElement>) => {
    if (!model) return
    const boss = spotAt(model, pixelUnder(event.clientX, event.currentTarget, model.layout.plotWidth)).boss
    const next = boss ? boss.id : null
    if (next === selected) return
    clicked.current = { id: next }
    onSelect(next)
  }

  const onScroll = (event: UIEvent<HTMLDivElement>) => {
    noteScroll(event.currentTarget.scrollLeft)
    // 图在指针下面滚走了：指针还在原处，指着的换了
    if (model && pointer.current !== null && hitRef.current) {
      setHover(pixelUnder(pointer.current, hitRef.current, model.layout.plotWidth))
    }
  }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!model || event.altKey || event.ctrlKey || event.metaKey) return
    const action = keyAction(event.key, model.bosses, selected)
    if (action === null) {
      // 没有选中的，但指针的读数开着：Esc 把它收起
      if (event.key === 'Escape' && hover !== null) {
        event.preventDefault()
        pointer.current = null
        setHover(null)
      }
      return
    }
    event.preventDefault()
    // 读数让给键盘：指针再动的时候才回到指针那儿
    pointer.current = null
    setHover(null)
    setTyping(true)
    if (action.kind === 'open') onOpen(action.id)
    else if (action.kind === 'clear') onSelect(null)
    else if (action.id !== selected) onSelect(action.id)
  }

  const chosenAt = model && selected !== null ? model.index.get(selected) : undefined
  const chosen = model && chosenAt !== undefined ? model.marks[chosenAt] : null
  // 读数读的是哪儿：指针指着的；指针不在图上时，方向键选中的那只
  const focus = model ? timelineFocus(model, run.curve, { hover, typing, selected }) : null
  const reading = model && focus ? readingOf(run, plan, model.settled, focus.spot) : null
  const place = model && focus && focus.at >= 0 ? placeText(focus.at, model.bosses.length) : ''
  // 指针指着的那只（选中的那只已经有一圈描边，不再画）
  const pointed = model && focus && focus.at >= 0 && focus.at !== chosenAt ? model.marks[focus.at] : null
  const tip = model && focus ? tipPlace(focus.px, scrolled, model.layout.left, width) : null

  return (
    <>
      <TimelineLegend ruled={run.rule !== null} crowded={model?.firedHidden ?? false} />
      <div className="ws-chart wr-tl" tabIndex={0} role="img" aria-label={timelineLabel(sessionId)}
        aria-describedby={hintId} onKeyDown={onKeyDown} onBlur={() => setTyping(false)}>
        {model && (
          <>
            <AxisMarks model={model}
              captionX={model.layout.left + Math.max(0, width - model.layout.left - model.layout.right) / 2} />
            {/* tabIndex −1：能横向滚的块浏览器会自己加进 Tab 的顺序里；这张图只要一个停靠点，方向键是选大怪 */}
            <div ref={scrollRef} className="wr-tl-scroll" tabIndex={-1} onScroll={onScroll}>
              <svg width={model.layout.plotWidth + model.layout.right} height={model.layout.height} aria-hidden="true">
                {chosen && (
                  <rect className="wr-tl-picked-band" x={chosen.x - 4} y={model.layout.boss.top} width={chosen.width + 8}
                    height={model.layout.boss.bottom - model.layout.boss.top} rx={3} />
                )}
                <PlotMarks model={model} />
                {chosen && (
                  <rect className="wr-tl-picked" x={chosen.x - 2} y={chosen.y - 2} width={chosen.width + 4}
                    height={chosen.height + 4} rx={2} />
                )}
                {pointed && (
                  <rect className="wr-tl-pointed" x={pointed.x - 1} y={pointed.y - 1} width={pointed.width + 2}
                    height={pointed.height + 2} rx={1} />
                )}
                {focus && (
                  <g>
                    <line className="ws-chart-cross" x1={focus.px} x2={focus.px} y1={model.layout.gain.top}
                      y2={model.layout.axisY} />
                    {focus.actualY !== null && (
                      <circle className="ws-chart-dot" cx={focus.px} cy={focus.actualY} r={4} fill={REPLAY_COLORS.actual} />
                    )}
                    {focus.ruleY !== null && (
                      <circle className="ws-chart-dot" cx={focus.px} cy={focus.ruleY} r={4} fill={REPLAY_COLORS.rule} />
                    )}
                  </g>
                )}
                <rect ref={hitRef} className="wr-tl-hit" x={0} y={0} width={model.layout.plotWidth}
                  height={model.layout.height} fill="transparent"
                  style={{ cursor: hover !== null && focus && focus.spot.boss ? 'pointer' : 'crosshair' }}
                  onPointerMove={onPointerMove} onPointerLeave={onPointerLeave} onClick={onClick} />
              </svg>
            </div>
          </>
        )}
        {model && reading && tip && (
          <ReadingTip reading={reading} place={place} at={tip.at} top={model.layout.gain.top} flipped={tip.flipped}
            span={width} />
        )}
      </div>
      <p id={hintId} className="sr-only">{KEYS_HINT}</p>
      <span className="sr-only" aria-live="polite">{reading ? readingSentence(reading, place) : ''}</span>
    </>
  )
}

/**
 * 「来财复盘」的时间线图：一场对局里盈亏怎么走、每只大怪的结果、大怪上用的倍率，带着方案重放时实际和规则下
 * 画在一起。图例和图都在 `TimelineFigure` 里（图怎么读、怎么操作也见那里）；这里只量容器的宽。
 */
export function ReplayTimeline(props: ReplayTimelineProps) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  return (
    <div ref={ref} className="wr-timeline">
      <TimelineFigure {...props} width={width} />
    </div>
  )
}
