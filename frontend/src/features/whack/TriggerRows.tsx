import { useState } from 'react'
import { ArrowDown, ArrowRight, ArrowUp, Pencil, Trash2 } from 'lucide-react'
import {
  secondsText, triggerStateText, triggerSummary, type WhackFlow, type WhackTrigger, type WhackTriggerState,
} from '../../entities/whack'

/**
 * 触发条件的列表，一行一个：开关、什么时候执行哪个动作、现在满不满足。两个页面共用：「打地鼠」页只有开关
 * （盯着画面时顺手开关），「打地鼠动作」页还能改、排顺序、删除（给了对应的回调才有那些按钮）。
 */
export function TriggerRows({ triggers, flows, states, connected, saving, firing, onToggle, onEdit, onMove, onRemove }: {
  triggers: readonly WhackTrigger[]
  flows: readonly WhackFlow[]
  /** 状态里的 triggers：每个触发条件现在的情况 */
  states: readonly WhackTriggerState[]
  connected: boolean
  saving: boolean
  /** 正在执行的动作是哪个触发条件启动的 */
  firing: string | null
  onToggle: (trigger: WhackTrigger) => void
  onEdit?: (trigger: WhackTrigger) => void
  onMove?: (index: number, delta: number) => void
  onRemove?: (trigger: WhackTrigger) => void
}) {
  const [confirming, setConfirming] = useState<string | null>(null)
  return (
    <ol className="wk-flow-list">
      {triggers.map((trigger, index) => {
        const flow = flows.find(entry => entry.id === trigger.flowId)
        const name = flow?.name ?? '（动作不在了）'
        const state = triggerStateText(states.find(entry => entry.id === trigger.id), connected)
        const summary = triggerSummary(trigger)
        return (
          <li key={trigger.id}
            className={`wk-flow-item wk-trigger-item${trigger.enabled ? '' : ' wk-flow-off'}${firing === trigger.id ? ' wk-flow-running' : ''}`}>
            <label className="wk-flow-toggle" title={trigger.enabled ? '开着：点击进行中，条件满足就执行动作' : '关着：不会执行动作'}>
              <input type="checkbox" checked={trigger.enabled} disabled={saving}
                aria-label={`${summary}时执行「${name}」：启用`} onChange={() => onToggle(trigger)} />
            </label>
            <div className="wk-flow-body">
              <strong className="wk-trigger-line">
                <span>{summary}</span>
                <ArrowRight size={14} aria-label="就执行" />
                <span className="wk-trigger-flow">{name}</span>
              </strong>
              <p>
                {state && <span className={`wk-trigger-state wk-trigger-${state.tone}`}>{state.text}</span>}
                {state && ' · '}
                {trigger.cooldownMs > 0 ? `执行后 ${secondsText(trigger.cooldownMs)} 秒内不再触发` : '执行后没有冷却'}
                {trigger.once ? ' · 只执行一次（条件变了才再执行）' : ''}
                {trigger.enabled ? '' : ' · 已关闭'}
              </p>
            </div>
            {(onEdit || onMove || onRemove) && (
              <div className="wk-flow-actions">
                {confirming === trigger.id && onRemove ? (
                  <span className="wk-confirm">
                    删除这个触发条件？
                    <button type="button" className="mg-text-button" disabled={saving}
                      onClick={() => { setConfirming(null); onRemove(trigger) }}>删除</button>
                    <button type="button" className="mg-text-button" onClick={() => setConfirming(null)}>取消</button>
                  </span>
                ) : (
                  <>
                    {onEdit && (
                      <button type="button" className="mg-btn mg-small mg-secondary" disabled={saving} onClick={() => onEdit(trigger)}>
                        <Pencil size={14} />编辑
                      </button>
                    )}
                    {onMove && (
                      <>
                        <button type="button" className="wk-icon-button" title="上移：几个触发条件同时到期时，靠前的先执行"
                          aria-label={`第 ${index + 1} 个触发条件上移`} disabled={saving || index === 0}
                          onClick={() => onMove(index, -1)}>
                          <ArrowUp size={14} />
                        </button>
                        <button type="button" className="wk-icon-button" title="下移"
                          aria-label={`第 ${index + 1} 个触发条件下移`} disabled={saving || index === triggers.length - 1}
                          onClick={() => onMove(index, 1)}>
                          <ArrowDown size={14} />
                        </button>
                      </>
                    )}
                    {onRemove && (
                      <button type="button" className="wk-icon-button wk-icon-danger" title="删除"
                        aria-label={`删除第 ${index + 1} 个触发条件`} disabled={saving} onClick={() => setConfirming(trigger.id)}>
                        <Trash2 size={14} />
                      </button>
                    )}
                  </>
                )}
              </div>
            )}
          </li>
        )
      })}
    </ol>
  )
}
