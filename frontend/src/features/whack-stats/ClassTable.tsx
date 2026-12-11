import { Fragment, useRef, type KeyboardEvent } from 'react'
import { ChartLine, ChevronRight, List, Minus, TrendingDown, TrendingUp } from 'lucide-react'
import {
  EFFECT_FILTER_LABELS, KIND_LABELS, PLAIN_BOSSES, RESULTS, RESULT_LABELS, forecastComparison, forecastSpread,
  forecastText, forecastTitle, payoutText, percent, signed, tapsRange, trendChange, type WhackClassStats,
  type WhackEffectFilter, type WhackForecast, type WhackPayoutStats, type WhackStats,
} from '../../entities/whack'
import { count, decimal, sharePercent } from './format'
import { Histogram, columnLabel, columnsOf } from './Histogram'
import { OutcomeBar, OutcomeLegend } from './OutcomeBar'
import { OUTCOME_COLORS, groupsOf, molesOf, outcomesOf, type OutcomeCounts } from './outcome'
import { useWidth } from './useWidth'

/** Fewer samples than this: the numbers are shown faded, with a note that they are not settled yet. */
export const FEW_SAMPLES = 10

/** Which columns the table has room for; the ones left out are still in a type's detail. */
interface Layout {
  /** 中位数 and 平均. */
  extra: boolean
  /** The small histogram. */
  dist: boolean
  /** 众数占比. */
  share: boolean
  /** 变化. */
  shift: boolean
  /** Smaller histograms and bars, less room around the cells. */
  tight: boolean
  /** The detail's parts one under the other. */
  stacked: boolean
  /** The detail's histogram over its table. */
  narrow: boolean
}

/**
 * By the panel's width; 0 (not laid out yet) shows everything. As it narrows the columns go one after the
 * other, the ones a type's detail repeats first: 中位数 and 平均, the histogram, 众数占比, 变化. What the next one
 * will take, the mode, the samples, how many showed up and the taps stay.
 */
function layoutFor(width: number): Layout {
  const has = (room: number) => width === 0 || width >= room
  return {
    extra: has(1180), dist: has(980), share: has(800), shift: has(700), tight: !has(1040), stacked: !has(1000),
    narrow: !has(640),
  }
}

/** The columns before 出现 · 结果. */
function leadingColumns(layout: Layout): number {
  return 4 + (layout.shift ? 1 : 0) + (layout.share ? 1 : 0) + (layout.extra ? 2 : 0) + (layout.dist ? 1 : 0)
}

function onActivate(action: () => void) {
  return (event: KeyboardEvent) => {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    action()
  }
}

/** What the next one will take, over where about half of the latest ones fell. */
function NextCell({ entry }: { entry: WhackClassStats }) {
  const forecast = entry.forecast
  if (!forecast) return <span className="ws-muted" title="被打掉的样本不到 5 个，还估不出来">—</span>
  return (
    <div className="ws-next" title={forecastTitle(entry.className, forecast)}>
      <strong>{forecastText(forecast)}</strong>
      <small>常见 {tapsRange(forecast.low, forecast.high)}</small>
    </div>
  )
}

/**
 * Whether the latest ones took more taps than those before them (变难), fewer (变好打) or neither (平稳). An
 * icon and a word, never the colour alone; the change in taps follows when there is an honest one.
 */
function TrendTag({ forecast }: { forecast: WhackForecast | null }) {
  if (!forecast || forecast.trend === null) {
    return <span className="ws-muted" title="最近的和之前的各要有 10 个样本才能比">—</span>
  }
  if (forecast.trend === 'flat') {
    return (
      <span className="ws-shift ws-shift-flat" title={forecastComparison(forecast)}>
        <Minus size={14} aria-hidden="true" />平稳
      </span>
    )
  }
  const harder = forecast.trend === 'up'
  const change = trendChange(forecast)
  const Icon = harder ? TrendingUp : TrendingDown
  return (
    <span className={`ws-shift ${harder ? 'ws-shift-up' : 'ws-shift-down'}`} title={forecastComparison(forecast)}>
      <Icon size={14} aria-hidden="true" />{harder ? '变难' : '变好打'}
      {change !== null && <small>{signed(change)}</small>}
    </span>
  )
}

/** How many showed up, with the thin bar of what became of them. */
function MolesCell({ counts, label }: { counts: OutcomeCounts; label: string }) {
  const moles = molesOf(counts)
  return (
    <div className="ws-moles-cell">
      <span className="ws-moles-n">{count(moles)}</span>
      <OutcomeBar counts={counts} size="thin" label={`${label}出现的 ${count(moles)} 只`} />
    </div>
  )
}

/**
 * 一类的倍数怎么来的：小怪是固定的；大怪是我们打掉的那些的平均，几只、中位数、范围。有从牌子上读出来的就只算读出来的，
 * 按默认倍数记的（以前没读白熊、龙龟头像旁的牌子）另外说一句；一只都没读出来的，说都是按默认倍数记的。
 */
function payoutBasis(entry: WhackClassStats, payout: WhackPayoutStats): string {
  if (entry.kind === 'small') return `小怪的倍数是固定的 · 我们打掉的 ${count(payout.samples)} 只`
  const assumed = payout.samples - payout.read
  return [
    `我们打掉的 ${count(payout.samples)} 只的平均`,
    `中位数 ${payoutText(payout.median)}`,
    `范围 ${payoutText(payout.min)}–${payoutText(payout.max)}`,
    assumed > 0 ? `其中 ${count(assumed)} 只没读牌子，按默认倍数记` : null,
    payout.leftOut > 0 ? `另有 ${count(payout.leftOut)} 只按默认倍数记的没算进来` : null,
  ].filter(Boolean).join(' · ')
}

function ClassRow({ entry, layout, open, paid, onToggle }: {
  entry: WhackClassStats
  layout: Layout
  open: boolean
  /** 表里有「倍数」一列（范围里有我们打掉的、带着倍数的）。 */
  paid: boolean
  onToggle: () => void
}) {
  const few = entry.samples < FEW_SAMPLES
  return (
    <tr className={`ws-row${open ? ' ws-row-open' : ''}${few ? ' ws-row-few' : ''}`} tabIndex={0} aria-expanded={open}
      onClick={onToggle} onKeyDown={onActivate(onToggle)}>
      <th scope="row">
        <span className="ws-name"><ChevronRight size={14} className="ws-caret" aria-hidden="true" />{entry.className}</span>
      </th>
      <td className="ws-fade"><NextCell entry={entry} /></td>
      {layout.shift && <td><TrendTag forecast={entry.forecast} /></td>}
      <td className="mg-number ws-fade">{entry.mode !== null ? `${entry.mode} 下` : '—'}</td>
      {layout.share && <td className="mg-number ws-fade">{percent(entry.modeShare)}</td>}
      <td className="mg-number">
        {entry.samples > 0 && few && <small className="ws-few" title="样本还少，众数可能会变">样本少</small>}
        {count(entry.samples)}
      </td>
      {layout.extra && <td className="mg-number ws-fade">{decimal(entry.median)}</td>}
      {layout.extra && <td className="mg-number ws-fade">{decimal(entry.mean)}</td>}
      {layout.dist && <td className="ws-fade"><Histogram bins={entry.histogram} mode={entry.mode} size="mini" /></td>}
      <td><MolesCell counts={outcomesOf(entry)} label={entry.className} /></td>
      <td className="mg-number">{count(entry.taps)}</td>
      {paid && (
        <td className="mg-number" title={entry.payout ? payoutBasis(entry, entry.payout) : undefined}>
          {entry.payout ? payoutText(entry.payout.mean) : '—'}
        </td>
      )}
    </tr>
  )
}

/** What the next one of the type will take, what that rests on, and whether it has changed. */
function ForecastNote({ entry }: { entry: WhackClassStats }) {
  const forecast = entry.forecast
  if (!forecast) {
    return (
      <div className="ws-forecast">
        <span className="ws-forecast-label">下一只预计</span>
        <p className="ws-muted">被打掉的样本不到 5 个，还估不出来。</p>
      </div>
    )
  }
  return (
    <div className="ws-forecast">
      <span className="ws-forecast-label">下一只预计</span>
      <div className="ws-forecast-body">
        <p className="ws-forecast-main">
          <strong>{forecastText(forecast)}</strong>
          <span>{forecastSpread(forecast)}</span>
        </p>
        <p className="ws-forecast-basis">
          <TrendTag forecast={forecast} />
          <span>照最近被打掉的 {forecast.recent} 只估的；{forecastComparison(forecast)}。</span>
        </p>
      </div>
    </div>
  )
}

/** One type opened: what the next one will take, the whole distribution, what became of it and the taps it took. */
function ClassDetail({ entry, effect, totalTaps, layout, onShowEvents, onShowTrend }: {
  entry: WhackClassStats
  effect: WhackEffectFilter
  /** Of every type in the range. */
  totalTaps: number
  layout: Layout
  onShowEvents: () => void
  onShowTrend: () => void
}) {
  const outcomes = outcomesOf(entry)
  const moles = molesOf(outcomes)
  const split = entry.tapSplit
  const columns = columnsOf(entry.histogram, entry.mode, 60)
  const binned = columns.reduce((sum, column) => sum + column.count, 0)
  const facts = [
    `${count(entry.samples)} 个样本（${EFFECT_FILTER_LABELS[effect]}）`,
    entry.mode !== null ? `众数 ${entry.mode} 下，占 ${percent(entry.modeShare)}` : null,
    entry.median !== null ? `中位数 ${decimal(entry.median)} 下` : null,
    entry.mean !== null ? `平均 ${decimal(entry.mean)} 下` : null,
    entry.min !== null && entry.max !== null ? `范围 ${entry.min}–${entry.max} 下` : null,
  ].filter(Boolean).join(' · ')
  return (
    <div className={`ws-detail${layout.stacked ? ' ws-detail-stacked' : ''}`}>
      <div className="ws-detail-main">
        <h3>{entry.className}：打掉要几下</h3>
        <p className="ws-subtitle">{facts}</p>
        <ForecastNote entry={entry} />
        {columns.length === 0 ? <p className="ws-muted ws-detail-empty">还没有被打掉的样本。</p> : (
          <div className={`ws-distribution${layout.narrow ? ' ws-distribution-stacked' : ''}`}>
            <Histogram bins={entry.histogram} mode={entry.mode} size="full" />
            <div className="mg-table-scroll ws-bins">
              <table className="mg-table">
                <thead><tr><th>下数</th><th className="mg-number">只数</th><th className="mg-number">占比</th></tr></thead>
                <tbody>
                  {columns.filter(column => column.count > 0).map(column => (
                    <tr key={column.from} className={column.mode ? 'ws-bin-mode' : undefined}>
                      <td>{columnLabel(column)}{column.mode ? '（众数）' : ''}</td>
                      <td className="mg-number">{column.count}</td>
                      <td className="mg-number">{percent(binned > 0 ? column.count / binned : null)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      <div className="ws-detail-side">
        <h3>出现 {count(moles)} 只</h3>
        <OutcomeBar counts={outcomes} size="thin" label={`${entry.className}出现的 ${count(moles)} 只`} />
        <table className="ws-outcomes">
          <thead>
            <tr>
              <th scope="col">结果</th><th scope="col" className="ws-num">只</th>
              <th scope="col" className="ws-num">占比</th>
              {split && <th scope="col" className="ws-num" title="点在这种结果的那些身上的下数">点击</th>}
            </tr>
          </thead>
          <tbody>
            {RESULTS.map(result => (
              <tr key={result}>
                <th scope="row">
                  <i className="ws-swatch" style={{ background: OUTCOME_COLORS[result] }} />{RESULT_LABELS[result]}
                </th>
                <td className="ws-num"><strong>{count(outcomes[result])}</strong></td>
                <td className="ws-num">{moles > 0 ? sharePercent(outcomes[result] / moles) : '—'}</td>
                {split && <td className="ws-num">{count(split[result])}</td>}
              </tr>
            ))}
          </tbody>
        </table>
        <h3>点击 {count(entry.taps)} 下</h3>
        <p className="ws-subtitle">
          每只平均 {moles > 0 ? decimal(entry.taps / moles) : '—'} 下
          {totalTaps > 0 ? ` · 占全部点击 ${sharePercent(entry.taps / totalTaps)}` : ''}
          {split && entry.taps > 0 ? ` · 点在打掉的上 ${sharePercent(split.killed / entry.taps)}` : ''}
          {entry.killSeconds !== null ? ` · 被打掉的那些在场 ${decimal(entry.killSeconds)} 秒（中位数）` : ''}
        </p>
        {entry.payout && (
          <>
            <h3>倍数 {payoutText(entry.payout.mean)}</h3>
            <p className="ws-subtitle">
              {payoutBasis(entry, entry.payout)}。
              {entry.kind === 'small'
                ? `打掉一只赢倍率的 ${payoutText(entry.payout.mean)} 倍（游戏规则）。`
                : PLAIN_BOSSES.includes(entry.className)
                  ? '倍数 = 奖励之后头像旁的牌子（「白熊龙龟结算」）上赢得的金币 ÷ 打倒它时的倍率。'
                  : '倍数 = 结算页上赢得的金币 ÷ 打倒它时的倍率。'}
            </p>
          </>
        )}
        <div className="ws-detail-actions">
          <button type="button" className="mg-btn mg-small mg-secondary" onClick={onShowEvents}>
            <List size={14} />看它的每一只
          </button>
          <button type="button" className="mg-btn mg-small mg-secondary" onClick={onShowTrend}>
            <ChartLine size={14} />看它随时间的变化
          </button>
        </div>
      </div>
    </div>
  )
}

/**
 * The page's main question: how many taps each type takes. What the next one will take and whether that has
 * changed lately, then the mode, its share and the sample size, 小怪 and 大怪 apart. Each row also shows how
 * many showed up and what became of them; a row opens in place.
 */
export function ClassTable({ stats, effect, selected, onSelect, onShowEvents, onShowTrend }: {
  stats: WhackStats | null
  effect: WhackEffectFilter
  selected: string | null
  onSelect: (className: string | null) => void
  onShowEvents: () => void
  onShowTrend: () => void
}) {
  const ref = useRef<HTMLElement>(null)
  const layout = layoutFor(useWidth(ref))
  const leading = leadingColumns(layout)
  const groups = stats ? groupsOf(stats.classes) : []
  const totalTaps = groups.reduce((sum, group) => sum + group.taps, 0)
  // 有我们打掉的、带着倍数的才多出「倍数」一列（旧后端只给大怪的）
  const paid = stats?.classes.some(entry => entry.payout !== null) ?? false
  return (
    <section ref={ref} className="mg-panel">
      <div className="mg-panel-heading">
        <div>
          <h2>每类地鼠要打几下</h2>
          <p className="ws-subtitle">
            样本是被打掉的那些（{EFFECT_FILTER_LABELS[effect]}）{stats ? `，共 ${count(stats.totalSamples)} 个` : ''}；
            超时和不确定的不算样本。「下一只预计」照最近被打掉的 30 只估。点一行看分布和结果。
          </p>
        </div>
        <OutcomeLegend />
      </div>
      {stats && stats.classes.length > 0 ? (
        <div className="mg-table-scroll">
          <table className={`mg-table ws-table${layout.tight ? ' ws-table-tight' : ''}`}>
            <thead>
              <tr>
                <th scope="col">类型</th>
                <th scope="col" title="照最近被打掉的 30 只估：取中位数；「常见」是其中一半左右落在的范围">下一只预计</th>
                {layout.shift && (
                  <th scope="col" title="最近 30 只和它们之前的（最多 90 只）相比，要打的下数有没有明显变化">变化</th>
                )}
                <th scope="col" className="mg-number">众数</th>
                {layout.share && <th scope="col" className="mg-number">众数占比</th>}
                <th scope="col" className="mg-number">样本</th>
                {layout.extra && <th scope="col" className="mg-number">中位数</th>}
                {layout.extra && <th scope="col" className="mg-number">平均</th>}
                {layout.dist && <th scope="col">分布（范围）</th>}
                <th scope="col" title="出现了几只，条是打掉、被抢、超时、不确定各占多少">出现 · 结果</th>
                <th scope="col" className="mg-number" title="点在这一类上的总下数：打掉、被抢、超时、不确定都算">点击</th>
                {paid && (
                  <th scope="col" className="mg-number"
                    title={'我们打掉一只赢倍率的几倍。小怪是固定的；大怪取我们打掉的那些的平均：结算页上赢得的金币 ÷ 打倒它时的倍率，'
                      + '白熊、龙龟读奖励之后头像旁的牌子（模型不认识「白熊龙龟结算」时按默认倍数记）'}>
                    倍数
                  </th>
                )}
              </tr>
            </thead>
            {groups.map(group => (
              <tbody key={group.kind}>
                <tr className="ws-group">
                  <th scope="rowgroup" colSpan={leading}>
                    {KIND_LABELS[group.kind]}<small>{group.classes.length} 类</small>
                    {group.kind === 'boss' && group.classes.every(entry => entry.samples < FEW_SAMPLES) && (
                      <small className="ws-group-note">被打掉的很少，下数仅供参考</small>
                    )}
                  </th>
                  <td><MolesCell counts={group.outcomes} label={KIND_LABELS[group.kind]} /></td>
                  <td className="mg-number">{count(group.taps)}</td>
                  {paid && <td />}
                </tr>
                {group.classes.map(entry => {
                  const open = entry.className === selected
                  return (
                    <Fragment key={entry.className}>
                      <ClassRow entry={entry} layout={layout} open={open} paid={paid}
                        onToggle={() => onSelect(open ? null : entry.className)} />
                      {open && (
                        <tr className="ws-detail-row">
                          <td colSpan={leading + 2 + (paid ? 1 : 0)}>
                            <ClassDetail entry={entry} effect={effect} totalTaps={totalTaps} layout={layout}
                              onShowEvents={onShowEvents} onShowTrend={onShowTrend} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            ))}
          </table>
        </div>
      ) : (
        <p className="ws-panel-body ws-muted">{stats ? '这个范围里没有记录。' : '正在读取…'}</p>
      )}
      {effect !== 'kill_self' && stats && stats.classes.some(entry => entry.killOther > 0) && (
        <p className="ws-panel-body ws-note">「被抢」的那只里也有别人的点击，下数可能偏少；只想看自己打掉要几下，上方「样本」选「只算打掉」。</p>
      )}
    </section>
  )
}
