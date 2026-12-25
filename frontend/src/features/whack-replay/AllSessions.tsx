import {
  memo, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type PointerEvent,
} from 'react'
import { Info, LoaderCircle } from 'lucide-react'
import {
  REPLAY_SERIES_LABELS, type ReplayAll, type ReplayAllRow, type ReplayPlan,
} from '../../entities/whack-replay'
import {
  Fact, GAIN_COLORS, count, durationText, gainTick, gainUnit, textWidth, useWidth, type GainScale,
} from '../whack-stats'
import {
  EDGE_LABEL, STOP_NOTES, STOP_SHORT, allFacts, allReading, allSummary, edgeBarPath, edgeBarX, edgeFrame, edgeMark,
  edgeScale, edgeTicks, edgeY, hasLiveRules, moneyOrDash, newestFirst, oldestFirst, revealRow, runBlocked, scrollInto,
  skippedText, skippedTitle, slotAt, startedShort, stepIndex, tookText, type EdgeFrame,
} from './table'
import '../../components/management.css'
import './table.css'

/** 刻度文字的字号。 */
const TICK_SIZE = 11
/** 画柱的那一块上面、下面留的空：下面写着场次。 */
const TOP = 14
const BOTTOM = 26
/** 最右边留的空：最新那一场的柱不贴着面板的边。 */
const RIGHT = 4
/** 横轴上的数是什么：写在纵轴的字下面，不跟着柱横向滚。 */
const AXIS_CAPTION = '场次'

/** 规则带来的那个数：和柱同色的小方块在前，数字带正负号、不上色。 */
function EdgeValue({ edge, text }: { edge: number | null; text: string }) {
  if (edge === null) return <>—</>
  return (
    <span className="ws-gain-value">
      {edge !== 0 && <i className="ws-swatch" style={{ background: edge > 0 ? GAIN_COLORS.up : GAIN_COLORS.down }} />}
      {text}
    </span>
  )
}

/** 全部的柱。指针在图上移动时它不用重画。 */
const EdgeBars = memo(function EdgeBars({ rows, frame, scale, plotHeight }: {
  rows: readonly ReplayAllRow[]
  frame: EdgeFrame
  scale: GainScale
  plotHeight: number
}) {
  return (
    <g>
      {rows.map((row, index) => {
        const mark = edgeMark(row.edge, scale, TOP, plotHeight)
        // 没读到余额、算不出差的那一场：空着
        if (mark.kind === 'none') return null
        const x = edgeBarX(index, frame)
        if (mark.kind === 'flat') {
          return <rect key={row.id} className="ws-gain-flat" x={x} y={mark.y - 1} width={frame.bar} height={2} />
        }
        return (
          <path key={row.id} fill={mark.up ? GAIN_COLORS.up : GAIN_COLORS.down}
            d={edgeBarPath(x, frame.bar, mark.from, mark.to)} />
        )
      })}
    </g>
  )
})

/**
 * 每一场一根柱：规则比只用起始档多赚的。从早到晚排，从 0 那条线往上是多赚（蓝），往下是少赚（红），纵轴总带着 0。
 * 场次多了柱变窄，最窄 2 像素；再多，画柱的那一块横向滚（先停在最新的那一头），纵轴的字留在原处。
 * 指针移到一根柱上（或聚焦后按 ←/→、Home、End）读那一场的数，点一下（或回车）去看那一场，Esc 收起。
 */
function EdgeChart({ rows, summary, onPick, height = 220 }: {
  /** 从早到晚，至少一场。 */
  rows: readonly ReplayAllRow[]
  /** 读屏读的一句：多少场，多赚少赚各几场。 */
  summary: string
  onPick: (sessionId: number) => void
  /** 整张图的高，轴上的字也在里面。 */
  height?: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  /** 指针（或方向键）停在哪一场上：记它的 id，重新算过以后还是那一场。 */
  const [pointed, setPointed] = useState<number | null>(null)
  /** 画柱的那一块横向滚到了哪儿：读数框跟着柱走。 */
  const [scrolled, setScrolled] = useState(0)

  const scale = useMemo(() => edgeScale(rows), [rows])
  const labels = useMemo(() => rows.map(row => String(row.id)), [rows])
  const unit = gainUnit(scale)
  const tickLabels = scale.ticks.map(tick => gainTick(tick, unit))
  const left = Math.ceil(Math.max(
    textWidth(AXIS_CAPTION, TICK_SIZE), ...tickLabels.map(text => textWidth(text, TICK_SIZE)),
  )) + 10
  const room = Math.max(1, width - left - RIGHT)
  const frame = useMemo(() => edgeFrame(rows.length, room), [rows.length, room])
  const plotHeight = Math.max(1, height - TOP - BOTTOM)
  const baseline = TOP + plotHeight
  const y = (value: number) => edgeY(value, scale, TOP, plotHeight)
  const shown = edgeTicks(labels, frame.slot, TICK_SIZE)
  // 靠边的场次号往里让，不被切掉
  const tickX = (at: number) => {
    const half = textWidth(labels[at], TICK_SIZE) / 2
    return Math.min(Math.max(frame.slot * (at + 0.5), half + 1), frame.width - half - 1)
  }

  // 排不下、要横向滚时先停在最右边：最新的那些场
  useLayoutEffect(() => {
    const scroller = scrollRef.current
    if (scroller) scroller.scrollLeft = scroller.scrollWidth
  }, [frame.width, room])

  const index = pointed === null ? -1 : rows.findIndex(row => row.id === pointed)
  const row = index >= 0 ? rows[index] : null
  const reading = row ? allReading(row) : null
  const lit = row ? edgeMark(row.edge, scale, TOP, plotHeight) : null

  /** 指针在第几格上。那块透明的矩形和画柱的那一块一样宽，跟着它一起滚。 */
  const slotUnder = (event: { clientX: number; currentTarget: Element }) => {
    const box = event.currentTarget.getBoundingClientRect()
    return slotAt(((event.clientX - box.left) / Math.max(box.width, 1)) * frame.width, frame.slot, rows.length)
  }

  const onPointerMove = (event: PointerEvent<SVGRectElement>) => {
    const next = rows[slotUnder(event)].id
    if (next !== pointed) setPointed(next)
  }

  const onClick = (event: MouseEvent<SVGRectElement>) => onPick(rows[slotUnder(event)].id)

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Enter') {
      if (!row) return
      event.preventDefault()
      onPick(row.id)
      return
    }
    if (event.key === 'Escape') {
      if (pointed === null) return
      event.preventDefault()
      setPointed(null)
      return
    }
    const next = stepIndex(event.key, index, rows.length, 'bars')
    if (next === null) return
    event.preventDefault()
    setPointed(rows[next].id)
    // 走到了滚出去的那一截：把那一格带进来
    const scroller = scrollRef.current
    if (!scroller) return
    const target = scrollInto(frame.slot * next, frame.slot * (next + 1), scroller.scrollLeft, scroller.clientWidth)
    if (target !== null) scroller.scrollLeft = target
  }

  // 读数框指着那根柱；柱滚到了看得见的那一截外面时贴着边
  const center = index >= 0 ? Math.min(Math.max(left + frame.slot * (index + 0.5) - scrolled, left), left + room) : 0
  const flipped = center > width * 0.55
  return (
    <div ref={ref} className="ws-chart wr-edge" tabIndex={0} role="group" onKeyDown={onKeyDown}
      onBlur={() => setPointed(null)}
      aria-label={`每一场规则比只用起始档多赚的，从早到晚。${summary}。用左右方向键逐场查看，回车去看那一场`}>
      {width > 0 && (
        <>
          <svg className="wr-edge-axis" width={left} height={height} aria-hidden="true">
            {scale.ticks.map((tick, at) => (
              <text key={tick} className="ws-chart-tick" x={left - 6} y={y(tick) + 4} textAnchor="end">{tickLabels[at]}</text>
            ))}
            <text className="ws-chart-caption" x={left - 6} y={baseline + 17} textAnchor="end">{AXIS_CAPTION}</text>
          </svg>
          <div ref={scrollRef} className="wr-edge-scroll" style={{ width: room }}
            onScroll={event => setScrolled(event.currentTarget.scrollLeft)}>
            <svg width={frame.width} height={height} aria-hidden="true">
              {index >= 0 && (
                <rect className="ws-gain-band" x={frame.slot * index} y={TOP} width={frame.slot} height={plotHeight} />
              )}
              {scale.ticks.map(tick => (
                <line key={tick} className={tick === 0 ? 'ws-chart-base' : 'ws-chart-grid'} x1={0} x2={frame.width}
                  y1={y(tick)} y2={y(tick)} />
              ))}
              {rows.map((entry, at) => shown.has(at) && (
                <text key={entry.id} className="ws-chart-tick" x={tickX(at)} y={baseline + 17} textAnchor="middle">
                  {labels[at]}
                </text>
              ))}
              <EdgeBars rows={rows} frame={frame} scale={scale} plotHeight={plotHeight} />
              {row && lit?.kind === 'bar' && (
                <path className="ws-gain-bar-hover" fill={lit.up ? GAIN_COLORS.up : GAIN_COLORS.down}
                  d={edgeBarPath(edgeBarX(index, frame), frame.bar, lit.from, lit.to)} />
              )}
              <rect className="ws-chart-hit wr-edge-hit" x={0} y={0} width={frame.width} height={height} fill="transparent"
                onPointerMove={onPointerMove} onPointerLeave={() => setPointed(null)} onClick={onClick} />
            </svg>
          </div>
        </>
      )}
      {row && reading && width > 0 && (
        <div className={`ws-chart-tip ws-balance-tip${flipped ? ' ws-chart-tip-left' : ''}`} style={{ left: center, top: TOP }}>
          <div className="ws-tip-head">{reading.title}</div>
          {reading.lines.map(line => (
            <div key={line.label} className="ws-balance-tip-row"><span>{line.label}</span><strong>{line.value}</strong></div>
          ))}
          <div className="ws-balance-tip-row">
            <span>{EDGE_LABEL}</span>
            <strong><EdgeValue edge={row.edge} text={reading.edge} /></strong>
          </div>
          <div className="wr-edge-tip-note">{reading.note}</div>
        </div>
      )}
      <span className="sr-only" aria-live="polite">{reading ? reading.spoken : ''}</span>
    </div>
  )
}

/** 每一场一行，最新的在上。点一行去看那一场；↑ ↓、Home、End 换一行，回车（或空格）去看。整张表只占 Tab 键的一站。 */
function SessionTable({ rows, running, onPick }: {
  /** 最新的在前。 */
  rows: readonly ReplayAllRow[]
  /** 正在打的那一场。 */
  running: number | null
  onPick: (sessionId: number) => void
}) {
  const scrollRef = useRef<HTMLDivElement>(null)
  /** Tab 键进表格时落在哪一行；方向键在行之间走。 */
  const [cursor, setCursor] = useState(0)
  const stop = Math.min(cursor, rows.length - 1)

  const onKeyDown = (event: KeyboardEvent<HTMLTableRowElement>, index: number) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      onPick(rows[index].id)
      return
    }
    const next = stepIndex(event.key, index, rows.length, 'rows')
    if (next === null) return
    event.preventDefault()
    setCursor(next)
    const row = event.currentTarget.parentElement?.children[next]
    if (!(row instanceof HTMLElement)) return
    row.focus({ preventScroll: true })
    if (scrollRef.current) revealRow(scrollRef.current, row)
  }

  return (
    <div ref={scrollRef} className="wr-table-scroll wr-all-table">
      <table className="mg-table">
        <caption className="sr-only">每一场重放出来的数，最新的在上。点一行（或者按回车）去看那一场。</caption>
        <thead>
          <tr>
            <th scope="col">场次</th>
            <th scope="col">开始</th>
            <th scope="col" className="mg-number">时长</th>
            <th scope="col" className="mg-number" title="六类大怪里点过的只数">大怪</th>
            <th scope="col" className="mg-number" title="这一场实际的盈亏：最后一笔余额 − 本金">
              {REPLAY_SERIES_LABELS.actual}
            </th>
            <th scope="col" className="mg-number" title="同一个方案去掉规则（大怪上用起始档，方案开了追分的照加），重放出来的盈亏">
              {REPLAY_SERIES_LABELS.base}
            </th>
            <th scope="col" className="mg-number" title="按这个方案重放出来的盈亏">{REPLAY_SERIES_LABELS.rule}</th>
            <th scope="col" className="mg-number" title="规则下 − 只用起始档">{EDGE_LABEL}</th>
            <th scope="col" className="mg-number" title="这一场里规则一共触发了几次">触发</th>
            <th scope="col" title="规则提前停的原因；空着是打到了最后">停</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={row.id} className="wr-row" tabIndex={index === stop ? 0 : -1} onFocus={() => setCursor(index)}
              onClick={() => onPick(row.id)} onKeyDown={event => onKeyDown(event, index)}>
              <th scope="row">
                {`第 ${row.id} 场`}{row.id === running && <small className="ws-kind">还在打</small>}
              </th>
              <td>{startedShort(row.startedAt)}</td>
              <td className="mg-number">{durationText(row.lastedS)}</td>
              <td className="mg-number">{count(row.bosses)}</td>
              <td className="mg-number">{moneyOrDash(row.actual)}</td>
              <td className="mg-number">{moneyOrDash(row.base)}</td>
              <td className="mg-number">{moneyOrDash(row.rule)}</td>
              <td className="mg-number"><EdgeValue edge={row.edge} text={moneyOrDash(row.edge)} /></td>
              <td className="mg-number">{count(row.fired)}</td>
              <td title={row.stopped ? STOP_NOTES[row.stopped] : undefined}>{row.stopped ? STOP_SHORT[row.stopped] : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/**
 * 「全部场次」时的左栏：同一个方案把保存的每一场都重放一遍。只在点「重放全部场次」时算（要几秒）；方案改过以后
 * 旧结果留着，标成改之前的。上面是合计的一排数字（和实际比、止盈止损各停了几场也在里面），中间是每一场一根柱的图
 * （规则比只用起始档多赚的；方案没有开着的规则时每一场都一样，不画，写一句为什么），下面是同样内容的表格；点图上的
 * 一根柱或者表里的一行，去看那一场。
 */
export function AllSessions({ plan, problem, all, ran, stale, loading, running, onRun, onPick }: {
  /** 现在选着的方案；null：不套规则，这时没有可重放的。 */
  plan: ReplayPlan | null
  /** 方案不合格的那句话；合格（或没有方案）为 null。 */
  problem: string | null
  /** 上一次算出来的；还没算过为 null。 */
  all: ReplayAll | null
  /** 算 all 时用的方案：方案改过以后和 plan 不一样，一排数字里的止盈止损、有没有规则按它说。不知道为 null。 */
  ran: ReplayPlan | null
  /** 结果是方案改之前的。 */
  stale: boolean
  /** 正在算：旧结果留着、变淡。 */
  loading: boolean
  /** 正在打的那一场：它不算在里面。 */
  running: number | null
  onRun: () => void
  /** 点了某一场：上层切到「这一场」。 */
  onPick: (sessionId: number) => void
}) {
  const blocked = runBlocked(plan, problem)
  const charted = useMemo(() => (all ? oldestFirst(all.sessions) : []), [all])
  const listed = useMemo(() => (all ? newestFirst(all.sessions) : []), [all])
  const note = loading ? '正在重放，要等几秒…' : blocked ?? (all ? tookText(all.tookMs) : '要等几秒')
  const skipped = all ? skippedText(all.skipped) : ''
  const live = running === null ? '' : `正在打的第 ${running} 场不算在里面。`
  return (
    <section className="mg-panel wr-all" aria-labelledby="wr-all-title" aria-busy={loading}>
      <div className="mg-panel-heading">
        <div>
          <h2 id="wr-all-title">全部场次</h2>
          <p className="ws-subtitle">用同一个方案把保存的每一场都重放一遍，和实际、和只用起始档比多赚还是少赚。</p>
        </div>
        <div className="wr-all-run">
          <span id="wr-all-note" className="wr-all-note">{note}</span>
          <button type="button" className="mg-btn mg-small mg-primary" disabled={blocked !== null || loading}
            aria-describedby="wr-all-note" onClick={onRun}>
            {loading && <LoaderCircle size={14} className="ws-spin" />}重放全部场次
          </button>
        </div>
      </div>

      {all !== null && stale && <p className="wr-all-stale" role="status">方案改过了，下面是改之前的结果</p>}

      {all === null ? (
        <p className="ws-muted wr-all-empty">
          {loading ? '正在把保存的每一场都重放一遍，要等几秒…'
            : plan === null ? `先在右边选一个方案（或者新建一个），再点「重放全部场次」。${live}`
              : `点「重放全部场次」，用右边的方案把保存的每一场都重放一遍。${live}`}
        </p>
      ) : (
        <div className={loading ? 'wr-all-body ws-refreshing' : 'wr-all-body'}>
          <dl className="ws-figures wr-facts" aria-label="全部场次的合计">
            {allFacts(all, ran).map(fact => <Fact key={fact.label} {...fact} />)}
          </dl>
          {charted.length === 0 ? (
            <p className="ws-muted">没有能重放的场次。</p>
          ) : (
            <>
              <div className="wr-edge-plot">
                <h3>每一场：规则比只用起始档多赚的</h3>
                {!hasLiveRules(ran) ? (
                  <p className="ws-muted">
                    方案里没有开着的规则：每一场规则下都和只用起始档一样，没有柱可画。和实际比，看上面的「比实际好的 / 差的」。
                  </p>
                ) : charted.some(row => row.edge !== null) ? (
                  <>
                    <ul className="ws-legend" aria-label="图例">
                      <li><i className="ws-swatch" style={{ background: GAIN_COLORS.up }} />多赚</li>
                      <li><i className="ws-swatch" style={{ background: GAIN_COLORS.down }} />少赚</li>
                      <li className="wr-edge-legend-note">一根柱是一场，从早到晚；点一根去看那一场</li>
                    </ul>
                    <EdgeChart rows={charted} summary={allSummary(all)} onPick={onPick} />
                  </>
                ) : (
                  <p className="ws-muted">这些场次都没读到余额，算不出差多少。</p>
                )}
              </div>
              <SessionTable rows={listed} running={running} onPick={onPick} />
            </>
          )}
          {skipped && (
            <p className="ws-muted wr-all-skipped" title={skippedTitle(all.skipped) || undefined}>{skipped}</p>
          )}
        </div>
      )}

      <div className="mg-info wr-all-info">
        <Info size={14} />
        <p>合计的差同样可能只是运气，右边的「打乱对照」可以分出来。</p>
      </div>
    </section>
  )
}
