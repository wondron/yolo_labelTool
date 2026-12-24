import { ArrowRight } from 'lucide-react'
import {
  secondsText, triggerStateText, triggerSummary, type WhackFlow, type WhackTrigger, type WhackTriggerState,
} from '../../entities/whack'

/**
 * 「来财」页上触发条件的列表，一行一个：开关、什么时候执行哪个动作、现在满不满足。盯着画面时顺手开关；
 * 要改、排先后、删除，去「来财动作」页（那一页的列表在 ActionBook 里）。
 */
export function TriggerRows({ triggers, flows, states, connected, saving, firing, onToggle }: {
  triggers: readonly WhackTrigger[]
  flows: readonly WhackFlow[]
  /** 状态里的 triggers：每个触发条件现在的情况 */
  states: readonly WhackTriggerState[]
  connected: boolean
  saving: boolean
  /** 正在执行的动作是哪个触发条件启动的 */
  firing: string | null
  onToggle: (trigger: WhackTrigger) => void
}) {
  return (
    <ol className="wk-flow-list">
      {triggers.map(trigger => {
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
          </li>
        )
      })}
    </ol>
  )
}
