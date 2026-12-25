import { useId, useRef } from 'react'
import { LoaderCircle, Shuffle } from 'lucide-react'
import type { ReplayPlan, ReplayShuffle } from '../../entities/whack-replay'
import { useWidth } from '../whack-stats'
import {
  SHUFFLE_BUSY, SHUFFLE_CHART_HEIGHT, SHUFFLE_FOOTNOTE, SHUFFLE_INTRO, SHUFFLE_REAL_LABEL, SHUFFLE_TITLE, SHUFFLE_WAIT,
  shuffleBlocked, shuffleButton, shuffleChart, shuffleDrift, shuffleNote, shuffleOutdated, shufflePlotted, shuffleScope,
  shuffleSeed, shuffleSentence, shuffleSpread, shuffleVerdict,
} from './result'
import './result.css'

/**
 * 打乱结果的小图：灰色的柱子是打乱 N 次的结果落在每一格里的次数，深色的竖线是真实顺序，虚线是 0（规则和
 * 只用起始档一样）。横轴是「规则比只用起始档多赚的」。几何在 result.ts 的 shuffleChart。
 *
 * 单独一个组件：量宽度的那个 div 要在挂载时就在（useWidth 只在挂载时接上）。
 */
function ShufflePlot({ shuffle }: { shuffle: ReplayShuffle }) {
  const ref = useRef<HTMLDivElement>(null)
  const width = useWidth(ref)
  const chart = shuffleChart(shuffle, width)
  return (
    <figure className="wr-shuffle-figure">
      <div ref={ref} className="wr-shuffle-chart" style={{ height: SHUFFLE_CHART_HEIGHT }}>
        {chart && (
          <svg width={chart.width} height={chart.height} role="img" aria-label={chart.label}>
            <line className="ws-chart-ref" x1={chart.zeroX} x2={chart.zeroX} y1={chart.top} y2={chart.baseline} />
            {chart.bars.map((bar, index) => (
              <rect key={index} className="wr-shuffle-bar" x={bar.x} y={bar.y} width={bar.width} height={bar.height} rx={1.5}>
                <title>{bar.title}</title>
              </rect>
            ))}
            <line className="ws-chart-base" x1={chart.left} x2={chart.right} y1={chart.baseline} y2={chart.baseline} />
            {chart.ticks.map((tick, index) => (
              <g key={index}>
                <line className="ws-chart-base" x1={tick.x} x2={tick.x} y1={chart.baseline} y2={chart.baseline + 4} />
                <text className="ws-chart-tick" x={tick.x} y={chart.baseline + 16} textAnchor="middle">{tick.label}</text>
              </g>
            ))}
            <line className="wr-shuffle-real" x1={chart.real.x} x2={chart.real.x} y1={3} y2={chart.baseline} />
            <text className="ws-chart-end" x={chart.real.labelX} y={12} textAnchor={chart.real.anchor}>
              {SHUFFLE_REAL_LABEL}
            </text>
          </svg>
        )}
      </div>
      <figcaption>{shuffleSpread(shuffle)}</figcaption>
    </figure>
  )
}

/**
 * 是规则，还是运气：把大怪的先后顺序随机打乱很多次，每次用同一套规则算「规则比只用起始档多赚的」，看真实顺序排在
 * 这些结果里的哪儿。只在点了按钮时算。结果是一句数字、一张小图、一句结论；结论只说排在哪儿，不说规则好不好。
 *
 * 没有方案、方案不合格、方案里没有开着的规则时按钮禁用，旁边写为什么。手上的结果是改之前的、或者是另一个范围的
 * 时，在结果上面说一声，按钮回到「打乱 N 次对照」。
 */
export function ShuffleCard({ plan, problem, scope, shuffle, stale, loading, onRun }: {
  /** 正在用的方案（可能还没保存）；null：不套规则。 */
  plan: ReplayPlan | null
  /** 方案不合格的那句话；合格为 null。 */
  problem: string | null
  /** 打乱这一场，还是全部场次（每一场在自己里面打乱）。 */
  scope: 'one' | 'all'
  /** 上一次打乱的结果；还没打乱过为 null。 */
  shuffle: ReplayShuffle | null
  /** 结果是方案或对局改之前的。 */
  stale: boolean
  /** 正在打乱：旧结果留着、变淡。 */
  loading: boolean
  /** 打乱一次：第一次 seed 是 1，「再打乱一次」是上一次的加 1。 */
  onRun(seed: number): void
}) {
  const whyId = useId()
  const blocked = shuffleBlocked(plan, problem)
  /** 手上的结果就是现在这个方案、这个范围的：按钮是「再打乱一次」。 */
  const again = shuffle !== null && !shuffleOutdated(shuffle, scope, stale)
  const note = shuffle ? shuffleNote(shuffle, scope, stale) : null
  const drift = shuffle ? shuffleDrift(shuffle) : null
  const why = blocked ?? (scope === 'all' ? SHUFFLE_WAIT : null)
  return (
    <section className="mg-panel wr-shuffle" aria-label={SHUFFLE_TITLE} aria-busy={loading}>
      <div className="mg-panel-heading"><h2>{SHUFFLE_TITLE}</h2></div>
      <div className="wr-shuffle-body">
        <p className="wr-shuffle-intro">{SHUFFLE_INTRO}</p>
        <div className="wr-shuffle-run">
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={blocked !== null || loading}
            aria-describedby={why ? whyId : undefined} onClick={() => onRun(shuffleSeed(shuffle, again))}>
            {loading ? <LoaderCircle size={14} className="ws-spin" /> : <Shuffle size={14} />}
            {loading ? SHUFFLE_BUSY : shuffleButton(scope, again)}
          </button>
          {why && <span id={whyId} className="wr-shuffle-why">{why}</span>}
        </div>
        <div className="wr-shuffle-live" aria-live="polite">
          {shuffle && (
            <div className={`wr-shuffle-result ws-fade-wrap${loading ? ' ws-refreshing' : ''}`}>
              {note && <p className="wr-shuffle-stale">{note}</p>}
              <p className="wr-shuffle-scope">{shuffleScope(shuffle)}</p>
              <p className="wr-shuffle-numbers">{shuffleSentence(shuffle)}</p>
              {shufflePlotted(shuffle) && <ShufflePlot shuffle={shuffle} />}
              <p className="wr-shuffle-verdict">{shuffleVerdict(shuffle)}</p>
              {drift && <p className="wr-shuffle-drift">{drift}</p>}
              <p className="wr-shuffle-note">{SHUFFLE_FOOTNOTE}</p>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
