import { Settings2 } from 'lucide-react'
import type { WhackStatus } from '../../entities/whack'
import type { FlowBookStore } from './flowBook'
import { FlowRuns } from './FlowRuns'
import { TriggerRows } from './TriggerRows'

/**
 * 「打地鼠」页上的自动执行：每个触发条件开没开、现在满不满足，最近执行过哪些动作。盯着画面的时候在这里顺手
 * 开关；动作和触发条件本身在「打地鼠动作」页设置。
 */
export function TriggersSection({ whack, book, saving, store, onActions }: FlowBookStore & {
  whack: WhackStatus | null
  /** 去「打地鼠动作」页 */
  onActions: () => void
}) {
  const flows = book?.flows ?? []
  const triggers = book?.triggers ?? []
  return (
    <section className="mg-panel wk-flows">
      <div className="mg-panel-heading">
        <div>
          <h2>自动执行</h2>
          <p className="wk-subtitle">点击进行中，触发条件满足时自动执行它绑定的动作，比如出现龙就换房间</p>
        </div>
        <button type="button" className="mg-btn mg-small mg-secondary" onClick={onActions}>
          <Settings2 size={14} />设置动作和触发条件
        </button>
      </div>
      <div className="wk-panel-body">
        {book === null ? (
          <p className="wk-muted">正在读取触发条件…</p>
        ) : triggers.length === 0 ? (
          <p className="wk-muted">
            {flows.length === 0
              ? '还没有动作。在「打地鼠动作」页把一串点击、滑动存成动作：可以摆到上面的画面上点一下就执行，'
                + '也可以绑定触发条件（看到某些类别、桌上来了别的玩家、倍率、余额）自动执行。'
              : `有 ${flows.length} 个动作，都还没有触发条件：只在上面的画面上手动执行。`}
          </p>
        ) : (
          <TriggerRows triggers={triggers} flows={flows} states={whack?.triggers ?? []}
            connected={whack?.state === 'connected'} saving={saving} firing={whack?.flow?.triggerId ?? null}
            onToggle={trigger => void store(
              { flows, triggers: triggers.map(entry => entry.id === trigger.id ? { ...entry, enabled: !entry.enabled } : entry) },
              `触发条件已${trigger.enabled ? '关闭' : '启用'}。`,
            )} />
        )}
        <FlowRuns runs={whack?.flowRuns ?? []} triggers={triggers} />
      </div>
    </section>
  )
}
