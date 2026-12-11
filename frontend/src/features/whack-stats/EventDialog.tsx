import { useEffect, useState } from 'react'
import { LoaderCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import {
  RESULT_LABELS, STOLEN_UNSEEN, getWhackEvent, payoutCell, payoutSource, reasonLabel, slotLabel, stakeText,
  whackKeyframeUrl,
  type WhackEventDetail,
  type WhackRegion,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { payoutTone } from './format'

function ms(value: number | null): string {
  return value === null ? '—' : `${Math.round(value)} ms`
}

const TIMELINE: readonly { key: keyof WhackEventDetail; label: string }[] = [
  { key: 'confirmMs', label: '确认出现' },
  { key: 'firstClickMs', label: '第一次点' },
  { key: 'lastClickMs', label: '最后一次点' },
  { key: 'lastSeenMs', label: '最后看到' },
  { key: 'vanishMs', label: '判定消失' },
  { key: 'effectMs', label: '特效出现' },
  { key: 'decidedMs', label: '判定结果' },
]

const KEYFRAMES: readonly { key: 'appear' | 'last' | 'effect'; label: string }[] = [
  { key: 'appear', label: '确认出现' },
  { key: 'last', label: '最后看到' },
  { key: 'effect', label: '特效' },
]

/** One mole: how its type was voted, when what happened, every tap, and its keyframes. */
export function EventDialog({ id, regions, onClose }: {
  id: number
  /** To name the boss places. */
  regions?: readonly WhackRegion[]
  onClose: () => void
}) {
  const [event, setEvent] = useState<WhackEventDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    getWhackEvent(id, controller.signal)
      .then(setEvent)
      .catch(caught => { if (!isAbort(caught)) setError(errorMessage(caught)) })
    return () => controller.abort()
  }, [id])

  const title = event ? `${slotLabel(event.slot, regions)} · ${event.className ?? '类型未知'} · ${RESULT_LABELS[event.result]}` : '地鼠记录'
  // The game's stake and the balance were read off the frame of each tap: not in the records from before that
  const staked = event?.taps.some(tap => tap.stake !== null || tap.balance !== null) ?? false
  // 倍数从哪来：小怪固定；大怪是结算页上赢的金币 ÷ 倍率，或按默认倍数记
  const source = event ? payoutSource(event) : ''
  return (
    <Dialog title={title} wide onClose={onClose}>
      <div className="dialog-content ws-event">
        {error && <p className="mg-field-error">{error}</p>}
        {!event && !error && <p className="ws-muted"><LoaderCircle size={14} className="ws-spin" /> 正在读取…</p>}
        {event && (
          <>
            <dl className="ws-facts">
              <div><dt>结果</dt><dd>{RESULT_LABELS[event.result]}{event.reason ? `：${reasonLabel(event.reason)}` : ''}</dd></div>
              <div><dt>点了</dt><dd>{event.clicks} 下</dd></div>
              {(event.result === 'killed' || event.payout !== null || event.reward !== null) && (
                <div><dt>倍数</dt><dd>
                  <span className={payoutTone(event)}>{payoutCell(event) || '—'}</span>
                  {source && <small>（{source}）</small>}
                </dd></div>
              )}
              <div><dt>特效</dt><dd>
                {event.effectClass ?? (event.result === 'stolen' ? `没有（${STOLEN_UNSEEN}）` : '—')}
              </dd></div>
              <div><dt>类型投票</dt><dd>
                {event.votes.map(vote => `${vote.name} ${vote.frames} 帧`).join(' · ') || '—'}
                <small>（{event.className ?? '未知'} 占 {Math.round(event.voteShare * 100)}%，共 {event.frames} 帧）</small>
              </dd></div>
              <div><dt>记录</dt><dd>第 {event.sessionId} 次 · #{event.id} · {new Date(event.createdAt).toLocaleString('zh-CN', { hour12: false })}</dd></div>
            </dl>

            <h3 className="ws-subhead">时间线（从第一次看到算起）</h3>
            <ol className="ws-timeline">
              {TIMELINE.map(step => (
                <li key={step.key}><span>{step.label}</span><strong>{ms(event[step.key] as number | null)}</strong></li>
              ))}
            </ol>

            {(event.keyframes.appear || event.keyframes.last || event.keyframes.effect) && (
              <>
                <h3 className="ws-subhead">关键帧</h3>
                <div className="ws-keyframes">
                  {KEYFRAMES.map(frame => {
                    const url = event.keyframes[frame.key]
                    return url ? (
                      <a key={frame.key} href={whackKeyframeUrl(url)} target="_blank" rel="noreferrer">
                        <img src={whackKeyframeUrl(url)} alt={`${frame.label}时的画面`} loading="lazy" />
                        <span>{frame.label}</span>
                      </a>
                    ) : null
                  })}
                </div>
              </>
            )}

            <h3 className="ws-subhead">每一下</h3>
            {event.taps.length === 0 ? <p className="ws-muted">没有点过。</p> : (
              <div className="mg-table-scroll ws-taps">
                <table className="mg-table">
                  <thead>
                    <tr>
                      <th className="mg-number">第几下</th><th>位置（像素）</th><th className="mg-number">画面帧</th>
                      {staked && (
                        <>
                          <th className="mg-number" title="点这一下时游戏里的倍率，从画面上读的">倍率</th>
                          <th className="mg-number" title="点这一下时的余额，从画面上读的；被挡住时读不出">余额</th>
                        </>
                      )}
                      <th className="mg-number">画面到发出</th><th className="mg-number">发出到按下</th>
                      <th className="mg-number">按住</th><th>结果</th>
                    </tr>
                  </thead>
                  <tbody>
                    {event.taps.map(tap => (
                      <tr key={tap.n}>
                        <td className="mg-number">{tap.n}</td>
                        <td>{Math.round(tap.x)}, {Math.round(tap.y)} <small className="ws-muted">/ {tap.frameWidth}×{tap.frameHeight}</small></td>
                        <td className="mg-number">{tap.frameSeq}</td>
                        {staked && (
                          <>
                            <td className="mg-number">{tap.stake !== null ? stakeText(tap.stake) : '—'}</td>
                            <td className="mg-number">{tap.balance !== null ? stakeText(tap.balance) : '—'}</td>
                          </>
                        )}
                        <td className="mg-number">{ms((tap.tSent - tap.tFrame) * 1000)}</td>
                        <td className="mg-number">{tap.tDown !== null ? ms((tap.tDown - tap.tSent) * 1000) : '—'}</td>
                        <td className="mg-number">{tap.tDown !== null && tap.tUp !== null ? ms((tap.tUp - tap.tDown) * 1000) : '—'}</td>
                        <td className={tap.ok ? 'ws-ok' : 'ws-bad'}>{tap.ok ? '已发出' : tap.error ?? '失败'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </Dialog>
  )
}
