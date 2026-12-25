import { Info, LoaderCircle } from 'lucide-react'
import { REPLAY_COLORS, REPLAY_SERIES_LABELS, type ReplayPlan, type ReplayRun } from '../../entities/whack-replay'
import {
  RESULT_CAVEAT, RESULT_FIRES_TITLE, RESULT_HOW_TITLE, RESULT_READING, RESULT_STALE, RESULT_TITLE, fireLines, fixHint,
  howLines, noRulesText, resultClaims, resultGuide, resultState, resultTable, seriesTitle, sessionTitle, stopText,
  type ReplaySeries,
} from './result'
import './result.css'

/**
 * 时间线图上有线的那两份数：列头前面画一小段同色的线，和图例是同一个记号。只用起始档在图上没有线。
 * 颜色只画在这一小段线上，字和数都用文字色。
 */
const SERIES_COLORS: Readonly<Partial<Record<ReplaySeries, string>>> = {
  actual: REPLAY_COLORS.actual,
  rule: REPLAY_COLORS.rule,
}

/** 这一场的数：不套规则时只有「实际」一列，套了方案时实际、只用起始档、规则下三列并排。 */
function Figures({ run, plan }: { run: ReplayRun; plan: ReplayPlan | null }) {
  const table = resultTable(run, plan)
  return (
    <div className="wr-result-table">
      <table className="mg-table">
        <thead>
          <tr>
            <th scope="col"><span className="sr-only">这一场的数</span></th>
            {table.series.map(series => {
              const color = SERIES_COLORS[series]
              return (
                <th key={series} scope="col" className="mg-number" title={seriesTitle(series, plan)}>
                  <span className="wr-result-series">
                    {color && <i className="ws-key" style={{ background: color }} aria-hidden="true" />}
                    {REPLAY_SERIES_LABELS[series]}
                  </span>
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {table.rows.map(row => (
            <tr key={row.key} className={row.key === 'gain' ? 'wr-result-lead' : undefined}>
              <th scope="row" title={row.title}>{row.label}</th>
              {row.cells.map((cell, index) => (
                <td key={table.series[index]} className="mg-number">
                  {cell}
                  {index === 0 && row.detail && <small>{row.detail}</small>}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/**
 * 重放结果：这一场实际是多少，换成正在用的方案又是多少。不套规则时只列实际的数；套了方案时三份数并排
 * （实际、只用起始档、规则下），下面是差多少、规则有没有提前停、每条规则触发了几次。卡上一直写着重放假定了什么；
 * 数是怎么算出来的收在「这是怎么算的」里。
 *
 * 正在重算时旧的结果留着、变淡；方案不合格时不重放，写出那句话，改之前的结果也留着、变淡；改了方案以后重放没成时
 * 也一样，说清楚这是改之前的。
 */
export function ResultCard({ run, plan, loading, problem, stale }: {
  /** 这一场重放的结果；还没读到为 null。 */
  run: ReplayRun | null
  /** 正在用的方案（可能还没保存）；null：不套规则。 */
  plan: ReplayPlan | null
  /** 正在重算：旧结果留着、变淡。 */
  loading: boolean
  /** 方案不合格的那句话（这时不重放）；合格为 null。 */
  problem: string | null
  /** 方案改过以后重放没成：手上的结果是改之前的。 */
  stale: boolean
}) {
  const state = resultState(run, plan)
  const claims = run ? resultClaims(run, plan) : []
  const guide = resultGuide(state, loading, problem)
  const stopped = run ? stopText(run, plan) : null
  const fires = run && state === 'ruled' ? fireLines(run, plan) : []
  // 方案不合格时不重放：没有结果也不是在等，卡上写的是那句话
  const busy = loading || (state === 'reading' && problem === null)
  return (
    <section className="mg-panel wr-result" aria-label={RESULT_TITLE} aria-busy={busy}>
      <div className="mg-panel-heading">
        <div>
          <h2>{RESULT_TITLE}</h2>
          {run && <p className="ws-subtitle">{sessionTitle(run.session.id)}</p>}
        </div>
        {loading && <LoaderCircle size={14} className="ws-spin" aria-label="正在重放" />}
      </div>

      {problem !== null && (
        <div className="wr-result-problem">
          <p className="mg-field-error">{problem}</p>
          <p>{fixHint(state)}</p>
        </div>
      )}
      {stale && <p className="wr-result-stale" role="status">{RESULT_STALE}</p>}

      {run === null ? (
        problem === null && <p className="ws-muted wr-result-reading">{RESULT_READING}</p>
      ) : (
        <div className={`ws-fade-wrap${loading || problem !== null || stale ? ' ws-refreshing' : ''}`}>
          <Figures run={run} plan={plan} />
          <div className="wr-result-body">
            {claims.length > 0 && (
              <div className="wr-result-claims">
                {claims.map(claim => (
                  <p key={claim.key}>
                    {claim.lead}<strong>{claim.value}</strong>
                    {claim.note && <small>{claim.note}</small>}
                  </p>
                ))}
              </div>
            )}
            {guide && <p className="ws-muted">{guide}</p>}
            {stopped && <p className="wr-result-stop">{stopped}</p>}
            {state === 'ruled' && (
              <div className="wr-result-fires">
                <h3>{RESULT_FIRES_TITLE}</h3>
                {fires.length === 0 ? <p className="ws-muted">{noRulesText(plan)}</p> : (
                  <ul>
                    {fires.map(line => (
                      <li key={line.key} className={line.off ? 'wr-result-off' : undefined}>{line.text}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            <div className="mg-info"><Info size={14} /><p>{RESULT_CAVEAT}</p></div>
            <details className="wr-result-how">
              <summary>{RESULT_HOW_TITLE}</summary>
              <ul>{howLines(run, plan).map(line => <li key={line}>{line}</li>)}</ul>
            </details>
          </div>
        </div>
      )}
    </section>
  )
}
