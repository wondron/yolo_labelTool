import { useCallback, useEffect, useState } from 'react'
import {
  ArrowDown, ArrowUp, CircleStop, Copy, LoaderCircle, Pencil, Play, Plus, Trash2, TriangleAlert, Workflow,
} from 'lucide-react'
import {
  FLOW_STATUS_LABELS, MAX_FLOWS, MAX_NAME, blankFlow, cancelWhackFlow, flowFits, flowHasPoints, flowProblem,
  flowRunText, getWhackConfig, getWhackFlows, newFlowId, putWhackFlows, runWhackFlow, secondsText, triggerSummary,
  type WhackClass, type WhackFlow, type WhackFlowLog, type WhackFlowRun, type WhackStatus,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { FlowEditor, type FlowUpdate } from './FlowEditor'
import { moveEntry } from './flowEdit'
import { clockTime } from './SlotsSection'
import type { ShowBanner } from './WhackPanel'

/** The flow ordered or running, and a way to stop it. */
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
        {stopping || run.cancelling ? <LoaderCircle size={14} className="wk-spin" /> : <CircleStop size={14} />}停止流程
      </button>
    </div>
  )
}

/** Why the flow cannot be run by hand now; undefined when it can. */
function runBlocked(flow: WhackFlow, whack: WhackStatus | null): string | undefined {
  if (whack?.state !== 'connected') return '先连接设备'
  if (!whack.frame) return '还没有收到画面'
  if (whack.flow) return `流程「${whack.flow.name}」正在执行，等它结束`
  const calibration = whack.calibration?.status
  if (calibration === 'running' || calibration === 'computing') return '正在标定洞位，等它结束'
  if (!flowFits(flow, whack.frame)) {
    return `流程的点是在 ${flow.frameWidth}×${flow.frameHeight} 的画面上选的，和现在的画面比例不同：请编辑流程重新选点`
  }
  return undefined
}

function FlowRuns({ runs }: { runs: readonly WhackFlowLog[] }) {
  return (
    <>
      <h3 className="wk-subhead">最近执行</h3>
      <div className="wk-recent">
        <table className="mg-table">
          <thead>
            <tr><th>时间</th><th>流程</th><th>怎么开始的</th><th>结果</th><th className="mg-number">做了几步</th><th className="mg-number">用时</th></tr>
          </thead>
          <tbody>
            {runs.map((run, index) => (
              <tr key={`${run.startedAt}-${index}`}>
                <td className="wk-nowrap">{clockTime(run.startedAt)}</td>
                <td>{run.name}</td>
                <td className="wk-nowrap">{run.trigger === 'auto' ? '自动' : '手动'}</td>
                <td>
                  <span className={`wk-flow-status-${run.status}`}>{FLOW_STATUS_LABELS[run.status]}</span>
                  {run.error && <span className="wk-flow-error">：{run.error}</span>}
                </td>
                <td className="mg-number">{run.stepsDone}/{run.steps}</td>
                <td className="mg-number">{run.elapsedS.toFixed(1)} 秒</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

/**
 * 自动流程: when a class shows (or none does) while tapping, a fixed series of taps, swipes, back keys and waits, such
 * as switching rooms when a dragon shows; each can also be run by hand.
 */
export function FlowsSection({ whack, stream, onStatus, onBanner }: {
  whack: WhackStatus | null
  /** Changes with each new connection. */
  stream: number
  onStatus: (status: WhackStatus) => void
  onBanner: ShowBanner
}) {
  const [flows, setFlows] = useState<WhackFlow[] | null>(null)
  const [classes, setClasses] = useState<readonly WhackClass[]>([])
  const [draft, setDraft] = useState<WhackFlow | null>(null)
  const [isNew, setIsNew] = useState(false)
  const [saving, setSaving] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const [ordering, setOrdering] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    getWhackFlows(controller.signal)
      .then(setFlows)
      .catch(error => { if (!isAbort(error)) onBanner({ kind: 'error', text: errorMessage(error) }) })
    return () => controller.abort()
  }, [onBanner])

  // The classes to choose from are the model's: again when another model is connected
  const model = whack?.model?.name ?? ''
  useEffect(() => {
    const controller = new AbortController()
    getWhackConfig(controller.signal)
      .then(state => setClasses(state.classes))
      .catch(() => {})  // the settings say when they cannot be read
    return () => controller.abort()
  }, [model])

  const update: FlowUpdate = useCallback(change => setDraft(current => current && change(current)), [])

  async function store(next: WhackFlow[], success: string): Promise<boolean> {
    setSaving(true)
    try {
      setFlows(await putWhackFlows(next))
      onBanner({ kind: 'success', text: success })
      return true
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
      return false
    } finally {
      setSaving(false)
    }
  }

  async function saveDraft() {
    if (!draft || !flows || flowProblem(draft) !== null) return
    // Without taps or swipes the frame does not matter: the flow runs on any
    const flow = flowHasPoints(draft) ? draft : { ...draft, frameWidth: null, frameHeight: null }
    const known = flows.some(entry => entry.id === flow.id)
    const next = known ? flows.map(entry => entry.id === flow.id ? flow : entry) : [...flows, flow]
    if (await store(next, `流程「${flow.name.trim()}」已保存。`)) setDraft(null)
  }

  async function run(flow: WhackFlow) {
    setOrdering(flow.id)
    try {
      onStatus(await runWhackFlow(flow.id))
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setOrdering(null)
    }
  }

  function edit(flow: WhackFlow, fresh: boolean) {
    setDraft(flow)
    setIsNew(fresh)
    setConfirmDelete(null)
  }

  const running = whack?.flow ?? null
  const runs = whack?.flowRuns ?? []
  const full = flows !== null && flows.length >= MAX_FLOWS

  return (
    <section className="mg-panel wk-flows">
      <div className="mg-panel-heading">
        <div>
          <h2>{draft ? (isNew ? '新建流程' : `编辑流程「${draft.name.trim() || '未命名'}」`) : '自动流程'}</h2>
          {!draft && (
            <p className="wk-subtitle">点击进行中看到（或看不到）某些类别时，按固定的步骤操作设备，比如出现龙就换房间</p>
          )}
        </div>
        {!draft && (
          <button type="button" className="mg-btn mg-small mg-primary" disabled={flows === null || full || saving}
            title={full ? `最多 ${MAX_FLOWS} 个流程` : undefined} onClick={() => edit(blankFlow(), true)}>
            <Plus size={14} />新建流程
          </button>
        )}
      </div>

      <div className="wk-panel-body">
        {running && <FlowRunStrip run={running} onStatus={onStatus} onBanner={onBanner} />}

        {draft ? (
          <FlowEditor flow={draft} update={update} isNew={isNew} classes={classes} whack={whack} stream={stream}
            saving={saving} onSave={() => void saveDraft()} onCancel={() => setDraft(null)} onStatus={onStatus}
            onBanner={onBanner} />
        ) : flows === null ? (
          <p className="wk-muted">正在读取流程…</p>
        ) : flows.length === 0 ? (
          <p className="wk-muted">
            {'还没有流程。点「新建流程」：选触发条件（如看到「龙」），再加上点击、等待等步骤，'
              + '可以在画面上选点，也可以点「录制」直接在画面上操作一遍。'}
          </p>
        ) : (
          <ol className="wk-flow-list">
            {flows.map((flow, index) => {
              const blocked = runBlocked(flow, whack)
              const misfit = whack?.frame && flowHasPoints(flow) && !flowFits(flow, whack.frame)
              return (
                <li key={flow.id} className={`wk-flow-item${flow.enabled ? '' : ' wk-flow-off'}${running?.flowId === flow.id ? ' wk-flow-running' : ''}`}>
                  <label className="wk-flow-toggle" title={flow.enabled ? '已启用：满足条件时自动执行' : '已关闭：不会自动执行'}>
                    <input type="checkbox" checked={flow.enabled} disabled={saving}
                      aria-label={`${flow.name}：启用自动执行`}
                      onChange={() => void store(
                        flows.map(entry => entry.id === flow.id ? { ...entry, enabled: !entry.enabled } : entry),
                        `流程「${flow.name}」已${flow.enabled ? '关闭' : '启用'}自动执行。`,
                      )} />
                  </label>
                  <div className="wk-flow-body">
                    <strong>{flow.name}</strong>
                    <p>
                      {triggerSummary(flow.trigger)} · {flow.steps.length} 步
                      {flow.trigger.kind !== 'manual' && ` · 冷却 ${secondsText(flow.cooldownMs)} 秒`}
                      {flow.leavesBoard ? ' · 离开场景' : ''}
                    </p>
                    {misfit && (
                      <p className="wk-flow-warn">
                        <TriangleAlert size={13} />点是在 {flow.frameWidth}×{flow.frameHeight} 的画面上选的，和现在的画面比例不同，不会执行
                      </p>
                    )}
                  </div>
                  <div className="wk-flow-actions">
                    {confirmDelete === flow.id ? (
                      <span className="wk-confirm">
                        删除「{flow.name}」？
                        <button type="button" className="mg-text-button" disabled={saving}
                          onClick={() => {
                            setConfirmDelete(null)
                            void store(flows.filter(entry => entry.id !== flow.id), `已删除流程「${flow.name}」。`)
                          }}>删除</button>
                        <button type="button" className="mg-text-button" onClick={() => setConfirmDelete(null)}>取消</button>
                      </span>
                    ) : (
                      <>
                        <button type="button" className="mg-btn mg-small mg-secondary"
                          disabled={blocked !== undefined || ordering !== null}
                          title={blocked ?? '现在执行一次（不管触发条件和是否启用）；点击进行中会等正在进行的那次点击做完'}
                          onClick={() => void run(flow)}>
                          {ordering === flow.id ? <LoaderCircle size={14} className="wk-spin" /> : <Play size={14} />}运行一次
                        </button>
                        <button type="button" className="mg-btn mg-small mg-secondary" disabled={saving}
                          onClick={() => edit(flow, false)}>
                          <Pencil size={14} />编辑
                        </button>
                        <button type="button" className="wk-icon-button" title="复制成新流程" aria-label={`复制流程「${flow.name}」`}
                          disabled={saving || full}
                          onClick={() => edit({ ...flow, id: newFlowId(), name: `${flow.name} 副本`.slice(0, MAX_NAME) }, true)}>
                          <Copy size={14} />
                        </button>
                        <button type="button" className="wk-icon-button" title="上移：同时满足条件时，靠前的先执行"
                          aria-label={`流程「${flow.name}」上移`} disabled={saving || index === 0}
                          onClick={() => void store(moveEntry(flows, index, -1), '流程顺序已保存。')}>
                          <ArrowUp size={14} />
                        </button>
                        <button type="button" className="wk-icon-button" title="下移" aria-label={`流程「${flow.name}」下移`}
                          disabled={saving || index === flows.length - 1}
                          onClick={() => void store(moveEntry(flows, index, 1), '流程顺序已保存。')}>
                          <ArrowDown size={14} />
                        </button>
                        <button type="button" className="wk-icon-button wk-icon-danger" title="删除"
                          aria-label={`删除流程「${flow.name}」`} disabled={saving}
                          onClick={() => setConfirmDelete(flow.id)}>
                          <Trash2 size={14} />
                        </button>
                      </>
                    )}
                  </div>
                </li>
              )
            })}
          </ol>
        )}

        {!draft && flows !== null && flows.length > 0 && (
          <p className="wk-hint">
            {'只在「开始点击」之后按条件自动执行，执行期间不点地鼠；几个流程同时满足条件时，列表里靠前的先执行。'
              + '「运行一次」不看条件，连接设备后随时可以用来试。'}
          </p>
        )}
        {!draft && runs.length > 0 && <FlowRuns runs={runs} />}
      </div>
    </section>
  )
}
