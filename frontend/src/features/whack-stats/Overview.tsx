import { useState } from 'react'
import {
  ArrowRight, CircleCheck, CircleHelp, Hourglass, Lightbulb, Swords, Target, TrendingDown, TrendingUp, type LucideIcon,
} from 'lucide-react'
import type { WhackStats } from '../../entities/whack'
import { count, decimal, delayParts, durationText, sharePercent } from './format'
import { RATE_MIN, insightsOf, type InsightAction, type InsightKind } from './insights'
import { OutcomeBar, OutcomeLegend } from './OutcomeBar'
import { overviewOf, type Overview as Totals } from './outcome'

/** How many insights show before 「再看」. */
const SHOWN = 4

const INSIGHT_ICONS: Record<InsightKind, LucideIcon> = {
  harder: TrendingUp,
  easier: TrendingDown,
  steady: CircleCheck,
  wasted: Hourglass,
  rarely: Target,
  stolen: Swords,
  uncertain: CircleHelp,
}

/** One figure of the range: what it is, the number, and a line that says what it is made of. */
function Figure({ label, value, unit, detail, title }: {
  label: string
  value: string
  unit?: string
  detail: string
  /** How the number is worked out. */
  title?: string
}) {
  return (
    <div className="ws-figure" title={title}>
      <dt>{label}</dt>
      <dd>
        <span className="ws-figure-value"><strong>{value}</strong>{unit}</span>
        <small>{detail}</small>
      </dd>
    </div>
  )
}

function Figures({ totals, note }: { totals: Totals | null; note: string | null }) {
  const none = '—'
  const split = totals?.tapSplit ?? null
  const taps = totals?.taps ?? 0
  const sessions = totals?.sessions ?? null
  const delay = totals && totals.firstTapMs !== null ? delayParts(totals.firstTapMs) : null
  return (
    <dl className="ws-figures">
      <Figure label="出现" value={totals ? count(totals.moles) : none} unit="只"
        detail={note ?? (sessions !== null && sessions > 0 ? `${count(sessions)} 次记录` : '全部记录')} />
      <Figure label="打掉率" value={totals && totals.killRate !== null ? sharePercent(totals.killRate) : none}
        title="打掉 ÷（打掉 + 被抢 + 超时）；不确定的不算"
        detail={totals && totals.decided > 0
          ? `判定 ${count(totals.decided)} 只里打掉 ${count(totals.outcomes.killed)}` : '还没有判定的'} />
      <Figure label="每分钟打掉" value={totals && totals.killsPerMinute !== null ? decimal(totals.killsPerMinute) : none}
        unit="只" title="打掉的只数 ÷ 点击的时长"
        detail={totals && totals.seconds !== null && totals.seconds > 0 ? `点了 ${durationText(totals.seconds)}` : '不知道点了多久'} />
      <Figure label="点击" value={totals ? count(taps) : none} unit="下"
        title={`每打掉一只花的点击：全部点击 ÷ 打掉的只数，白点的也算在里面${
          totals && taps > 0 && totals.bossTaps > 0 ? `。点在大怪上的占 ${sharePercent(totals.bossTaps / taps)}` : ''}`}
        detail={totals && totals.tapsPerKill !== null ? `每打掉一只花 ${decimal(totals.tapsPerKill)} 下` : '还没有打掉的'} />
      <Figure label="有效点击" value={split && taps > 0 ? sharePercent(split.killed / taps) : none}
        title="落在最后被自己打掉的动物上的点击 ÷ 全部点击；其余的点在了超时、不确定和被抢的身上"
        detail={split && taps > 0
          ? `超时的 ${sharePercent(split.escaped / taps)} · 不确定的 ${sharePercent(split.uncertain / taps)}`
          : '不知道点在了哪些上'} />
      <Figure label="首下反应" value={delay?.value ?? none} unit={delay?.unit}
        title="从认出一只到点它第一下，取中位数；不确定的、开始点击时已经在场的不算"
        detail="从看到到第一下（中位数）" />
    </dl>
  )
}

/** What stands out in the range, the most pressing first; each leads to where it can be looked at. */
function Insights({ stats, moles, onAct }: {
  stats: WhackStats
  /** How many showed up in the range. */
  moles: number
  onAct: (action: InsightAction) => void
}) {
  const [all, setAll] = useState(false)
  const insights = insightsOf(stats)
  const shown = all ? insights : insights.slice(0, SHOWN)
  return (
    <div className="mg-panel ws-insights">
      <div className="ws-insights-head">
        <h2><Lightbulb size={16} aria-hidden="true" />发现</h2>
        <span className="ws-subtitle">从这个范围的记录里看出来的，要紧的在前</span>
      </div>
      {insights.length === 0 ? (
        <p className="ws-muted">
          {moles < RATE_MIN ? '记录还少，暂时看不出什么。' : '没有要特别留意的：白点的点击、被抢和不确定的都不多。'}
        </p>
      ) : (
        <ul>
          {shown.map(insight => {
            const Icon = INSIGHT_ICONS[insight.kind]
            return (
              <li key={insight.key} className="ws-insight">
                <span className={`ws-insight-icon ws-tone-${insight.tone}`} aria-hidden="true"><Icon size={16} /></span>
                <div className="ws-insight-text">
                  <strong>{insight.title}</strong>
                  <p>{insight.detail}</p>
                </div>
                <button type="button" className="mg-text-button" aria-label={`${insight.title}：${insight.action.label}`}
                  onClick={() => onAct(insight.action)}>
                  {insight.action.label}<ArrowRight size={13} aria-hidden="true" />
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {insights.length > SHOWN && (
        <button type="button" className="mg-text-button ws-insights-more" aria-expanded={all}
          onClick={() => setAll(value => !value)}>
          {all ? '收起' : `再看 ${insights.length - SHOWN} 条`}
        </button>
      )}
    </div>
  )
}

/**
 * The range picked: six figures (how many showed up, how many of them were knocked out and how fast, the
 * taps and how many of them counted, how soon the first one fell), what became of the animals as one bar,
 * and what stands out in the records. Every tab below works on the same range.
 */
export function Overview({ stats, note, onAct }: {
  stats: WhackStats | null
  /** Which session this is, while one is picked. */
  note: string | null
  /** Follows an insight to its tab. */
  onAct: (action: InsightAction) => void
}) {
  const totals = stats ? overviewOf(stats) : null
  return (
    <section className="ws-overview" aria-label="概览">
      <div className="mg-panel ws-ov">
        <Figures totals={totals} note={note} />
        {totals && totals.moles > 0 ? (
          <>
            <OutcomeBar counts={totals.outcomes} size="tall" label={`出现的 ${count(totals.moles)} 只`} />
            <OutcomeLegend counts={totals.outcomes} notes={{ uncertain: '不计入统计' }} />
          </>
        ) : (
          <p className="ws-muted">{totals ? '这个范围里还没有记录。' : '正在读取…'}</p>
        )}
      </div>
      {stats && totals && totals.moles > 0 && <Insights stats={stats} moles={totals.moles} onAct={onAct} />}
    </section>
  )
}
