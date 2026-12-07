import { ChartColumn } from 'lucide-react'
import {
  BOSS_SLOT, HOLE_STATE_LABELS, OUTCOME_LABELS, reasonLabel, slotLabel, type WhackHoleState, type WhackRecent,
  type WhackSlot, type WhackStatus,
} from '../../entities/whack'

/** The colours the preview draws the hole circles in. */
export const STATE_COLORS: Record<WhackHoleState, string> = {
  empty: '#aaaaaa',
  confirmed: '#ffd700',
  hitting: '#ff5a00',
  ended: '#00aaff',
  cooldown: '#6e6e6e',
}

export function clockTime(at: string): string {
  const date = new Date(at)
  return Number.isNaN(date.getTime()) ? at : date.toLocaleTimeString('zh-CN', { hour12: false })
}

function SlotCard({ slot }: { slot: WhackSlot }) {
  const present = slot.state === 'confirmed' || slot.state === 'hitting'
  return (
    <li className={`wk-slot wk-slot-${slot.state}`}>
      <div className="wk-slot-head">
        <strong>{slotLabel(slot.slot)}</strong>
        <span className="wk-slot-state">
          <span className="wk-slot-dot" style={{ background: STATE_COLORS[slot.state] }} aria-hidden="true" />
          {HOLE_STATE_LABELS[slot.state]}
        </span>
      </div>
      {present ? (
        <p>{slot.className ?? '未知'}{slot.clicks > 0 ? ` · 已点 ${slot.clicks}` : ''}</p>
      ) : slot.state === 'ended' ? (
        <p>{slot.className ?? '未知'}{slot.clicks > 0 ? ` · 点了 ${slot.clicks}` : ''} · 等击杀特效</p>
      ) : slot.lastOutcome ? (
        <p className="wk-muted">上一只：{slot.lastClassName ?? '未知'} {OUTCOME_LABELS[slot.lastOutcome]}
          {slot.lastClicks !== null ? ` · ${slot.lastClicks} 下` : ''}</p>
      ) : (
        <p className="wk-muted">—</p>
      )}
    </li>
  )
}

function outcomeNote(entry: WhackRecent): string {
  if (entry.outcome === 'uncertain') return reasonLabel(entry.reason)
  if (entry.outcome === 'killed') return entry.effectClass ? `特效：${entry.effectClass}` : ''
  return ''
}

/** Each hole's state machine, and the moles decided last. */
export function SlotsSection({ whack, onStats }: { whack: WhackStatus | null; onStats: () => void }) {
  const slots = whack?.slots ?? []
  const holes = slots.filter(slot => slot.slot !== BOSS_SLOT)
  const boss = slots.find(slot => slot.slot === BOSS_SLOT) ?? null
  const recent = whack?.recent ?? []
  return (
    <section className="mg-panel">
      <div className="mg-panel-heading">
        <div><h2>各洞状态</h2></div>
        <button type="button" className="mg-text-button" onClick={onStats}><ChartColumn size={14} />看统计</button>
      </div>
      <div className="wk-panel-body">
        {slots.length === 0 ? (
          <p className="wk-muted">连接设备后显示每个洞的状态：空、确认出现、打击中、结束（等击杀特效）、冷却。</p>
        ) : (
          <ol className="wk-slots">
            {holes.map(slot => <SlotCard key={slot.slot} slot={slot} />)}
            {boss && <SlotCard slot={boss} />}
          </ol>
        )}

        <h3 className="wk-subhead">最近判定的地鼠</h3>
        {recent.length === 0 ? (
          <p className="wk-muted">每只地鼠判定后出现在这里：打掉、缩回去，或判断不了（不确定，不计入统计）。</p>
        ) : (
          <div className="mg-table-scroll wk-recent">
            <table className="mg-table">
              <thead>
                <tr><th>时间</th><th>位置</th><th>类型</th><th>结果</th><th className="mg-number">点了</th><th>说明</th></tr>
              </thead>
              <tbody>
                {recent.map((entry, index) => (
                  <tr key={entry.id ?? `recent-${index}`}>
                    <td className="wk-nowrap">{clockTime(entry.at)}</td>
                    <td className="wk-nowrap">{slotLabel(entry.slot)}</td>
                    <td>{entry.className ?? '未知'}</td>
                    <td className={`wk-nowrap wk-outcome-${entry.outcome}`}>{OUTCOME_LABELS[entry.outcome]}</td>
                    <td className="mg-number">{entry.clicks}</td>
                    <td className="wk-muted">{outcomeNote(entry)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}
