import { Fragment, useRef, type KeyboardEvent } from 'react'
import { ChartLine, ChevronRight, List } from 'lucide-react'
import {
  EFFECT_FILTER_LABELS, KIND_LABELS, RESULTS, RESULT_LABELS, percent, type WhackClassStats, type WhackEffectFilter,
  type WhackStats,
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
  /** Smaller histograms and bars. */
  tight: boolean
  /** The detail's parts one under the other. */
  stacked: boolean
  /** The detail's histogram over its table. */
  narrow: boolean
}

/** By the panel's width; 0 (not laid out yet) shows everything. */
function layoutFor(width: number): Layout {
  const has = (room: number) => width === 0 || width >= room
  return { extra: has(1000), dist: has(640), tight: !has(860), stacked: !has(1000), narrow: !has(640) }
}

/** The columns before 出现 · 结果. */
function leadingColumns(layout: Layout): number {
  return 4 + (layout.extra ? 2 : 0) + (layout.dist ? 1 : 0)
}

function onActivate(action: () => void) {
  return (event: KeyboardEvent) => {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    action()
  }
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

function ClassRow({ entry, layout, open, onToggle }: {
  entry: WhackClassStats
  layout: Layout
  open: boolean
  onToggle: () => void
}) {
  const few = entry.samples < FEW_SAMPLES
  return (
    <tr className={`ws-row${open ? ' ws-row-open' : ''}${few ? ' ws-row-few' : ''}`} tabIndex={0} aria-expanded={open}
      onClick={onToggle} onKeyDown={onActivate(onToggle)}>
      <th scope="row">
        <span className="ws-name"><ChevronRight size={14} className="ws-caret" aria-hidden="true" />{entry.className}</span>
      </th>
      <td className="mg-number ws-mode ws-fade">{entry.mode !== null ? `${entry.mode} 下` : '—'}</td>
      <td className="mg-number ws-fade">{percent(entry.modeShare)}</td>
      <td className="mg-number">
        {entry.samples > 0 && few && <small className="ws-few" title="样本还少，众数可能会变">样本少</small>}
        {count(entry.samples)}
      </td>
      {layout.extra && <td className="mg-number ws-fade">{decimal(entry.median)}</td>}
      {layout.extra && <td className="mg-number ws-fade">{decimal(entry.mean)}</td>}
      {layout.dist && <td className="ws-fade"><Histogram bins={entry.histogram} mode={entry.mode} size="mini" /></td>}
      <td><MolesCell counts={outcomesOf(entry)} label={entry.className} /></td>
      <td className="mg-number">{count(entry.taps)}</td>
    </tr>
  )
}

/** One type opened: the whole distribution, what became of it and the taps it took. */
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
        <ul className="ws-outcome-list">
          {RESULTS.map(result => (
            <li key={result}>
              <i className="ws-swatch" style={{ background: OUTCOME_COLORS[result] }} />
              <span>{RESULT_LABELS[result]}</span>
              <strong>{count(outcomes[result])}</strong>
              <small>{moles > 0 ? sharePercent(outcomes[result] / moles) : '—'}</small>
            </li>
          ))}
        </ul>
        <h3>点击 {count(entry.taps)} 下</h3>
        <p className="ws-subtitle">
          每只平均 {moles > 0 ? decimal(entry.taps / moles) : '—'} 下
          {totalTaps > 0 ? ` · 占全部点击 ${sharePercent(entry.taps / totalTaps)}` : ''}
        </p>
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
 * The page's main question: how many taps each type takes (the mode, its share, the sample size), 小怪 and
 * 大怪 apart. Each row also shows how many showed up and what became of them; a row opens in place.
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
  return (
    <section ref={ref} className="mg-panel">
      <div className="mg-panel-heading">
        <div>
          <h2>每类地鼠要打几下</h2>
          <p className="ws-subtitle">
            样本是被打掉的那些（{EFFECT_FILTER_LABELS[effect]}）{stats ? `，共 ${count(stats.totalSamples)} 个` : ''}；
            超时和不确定的不算样本。点一行看分布和结果。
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
                <th scope="col" className="mg-number">众数</th>
                <th scope="col" className="mg-number">众数占比</th>
                <th scope="col" className="mg-number">样本</th>
                {layout.extra && <th scope="col" className="mg-number">中位数</th>}
                {layout.extra && <th scope="col" className="mg-number">平均</th>}
                {layout.dist && <th scope="col">分布（范围）</th>}
                <th scope="col" title="出现了几只，条是打掉、被抢、超时、不确定各占多少">出现 · 结果</th>
                <th scope="col" className="mg-number" title="点在这一类上的总下数：打掉、被抢、超时、不确定都算">点击</th>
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
                </tr>
                {group.classes.map(entry => {
                  const open = entry.className === selected
                  return (
                    <Fragment key={entry.className}>
                      <ClassRow entry={entry} layout={layout} open={open}
                        onToggle={() => onSelect(open ? null : entry.className)} />
                      {open && (
                        <tr className="ws-detail-row">
                          <td colSpan={leading + 2}>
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
