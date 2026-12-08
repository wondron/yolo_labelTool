import type { WhackStats } from '../../entities/whack'
import { count, decimal, sharePercent } from './format'
import { OutcomeBar, OutcomeLegend } from './OutcomeBar'
import { overviewOf } from './outcome'

/**
 * The range picked, in two figures: how many moles showed up and what became of them, and how many taps
 * went out. Every tab below works on the same range.
 */
export function Overview({ stats, note }: {
  stats: WhackStats | null
  /** Which session this is, while one is picked. */
  note: string | null
}) {
  const overview = stats ? overviewOf(stats) : null
  const perMole = overview && overview.moles > 0 ? overview.taps / overview.moles : null
  return (
    <section className="ws-overview" aria-label="概览">
      <div className="mg-panel ws-ov">
        <div className="ws-ov-head">
          <span className="ws-ov-label">出现</span>
          <span className="ws-ov-figure"><strong>{overview ? count(overview.moles) : '—'}</strong>只</span>
          {note && <span className="ws-ov-note">{note}</span>}
        </div>
        {overview && overview.moles > 0 ? (
          <>
            <OutcomeBar counts={overview.outcomes} size="tall" label={`出现的 ${count(overview.moles)} 只`} />
            <OutcomeLegend counts={overview.outcomes} notes={{ uncertain: '不计入统计' }} />
          </>
        ) : (
          <p className="ws-muted">{overview ? '这个范围里还没有记录。' : '正在读取…'}</p>
        )}
      </div>
      <div className="mg-panel ws-ov">
        <div className="ws-ov-head">
          <span className="ws-ov-label">点击</span>
          <span className="ws-ov-figure"><strong>{overview ? count(overview.taps) : '—'}</strong>下</span>
        </div>
        <dl className="ws-ov-facts">
          <div><dt>平均每只</dt><dd>{perMole === null ? '—' : `${decimal(perMole)} 下`}</dd></div>
          <div>
            <dt>点在大怪上</dt>
            <dd>{overview && overview.taps > 0 ? sharePercent(overview.bossTaps / overview.taps) : '—'}</dd>
          </div>
        </dl>
      </div>
    </section>
  )
}
