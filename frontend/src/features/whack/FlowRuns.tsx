import { useState } from 'react'
import { CircleStop, LoaderCircle, Workflow } from 'lucide-react'
import {
  FLOW_STATUS_LABELS, cancelWhackFlow, flowRunText, triggerSummary, type WhackFlowLog, type WhackFlowRun,
  type WhackStatus, type WhackTrigger,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { clockTime } from './SlotsSection'
import type { ShowBanner } from './WhackPanel'

/** 已下令或正在执行的动作，以及停下它的按钮；放在一直看得见的地方。 */
export function FlowRunStrip({ run, onStatus, onBanner }: {
  run: WhackFlowRun
  onStatus: (status: WhackStatus) => void
  onBanner: ShowBanner
}) {
  const [stopping, setStopping] = useState(false)
  async function stop() {
    setStopping(true)
    try {
      onStatus(await cancelWhackFlow())
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setStopping(false)
    }
  }
  return (
    <div className="wk-flow-strip" role="status">
      <Workflow size={15} aria-hidden="true" />
      <span>{flowRunText(run)}</span>
      <button type="button" className="mg-btn mg-small mg-secondary" disabled={stopping || run.cancelling}
        title="手指抬起，后面的步骤不做了" onClick={() => void stop()}>
        {stopping || run.cancelling ? <LoaderCircle size={14} className="wk-spin" /> : <CircleStop size={14} />}停止动作
      </button>
    </div>
  )
}

/** 最近执行过的动作的表格，新的在前；自动执行的写上是哪个触发条件（它还在的话）。 */
export function FlowRunTable({ runs, triggers }: { runs: readonly WhackFlowLog[]; triggers: readonly WhackTrigger[] }) {
  return (
    <table className="mg-table">
      <thead>
        <tr><th>时间</th><th>动作</th><th>怎么开始的</th><th>结果</th><th className="mg-number">做了几步</th><th className="mg-number">用时</th></tr>
      </thead>
      <tbody>
        {runs.map((run, index) => {
          const trigger = run.triggerId ? triggers.find(entry => entry.id === run.triggerId) : undefined
          return (
            <tr key={`${run.startedAt}-${index}`}>
              <td className="wk-nowrap">{clockTime(run.startedAt)}</td>
              <td>{run.name}</td>
              <td>
                {run.trigger === 'auto' ? '自动' : '手动'}
                {trigger && <small className="wk-run-why">{triggerSummary(trigger)}</small>}
              </td>
              <td>
                <span className={`wk-flow-status-${run.status}`}>{FLOW_STATUS_LABELS[run.status]}</span>
                {run.error && <span className="wk-flow-error">：{run.error}</span>}
              </td>
              <td className="mg-number">{run.stepsDone}/{run.steps}</td>
              <td className="mg-number wk-nowrap">{run.elapsedS.toFixed(1)} 秒</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

/** 「来财」页「自动执行」下面的最近执行：一个小标题和表格；还没有执行过就什么都不显示。 */
export function FlowRuns({ runs, triggers }: { runs: readonly WhackFlowLog[]; triggers: readonly WhackTrigger[] }) {
  if (runs.length === 0) return null
  return (
    <>
      <h3 className="wk-subhead">最近执行</h3>
      <div className="wk-recent">
        <FlowRunTable runs={runs} triggers={triggers} />
      </div>
    </>
  )
}
