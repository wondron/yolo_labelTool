import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Copy, LoaderCircle, Pencil, Play, Plus, Trash2, TriangleAlert, Zap } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  MAX_FLOWS, MAX_NAME, MAX_TRIGGERS, blankFlow, blankTrigger, buttonHome, flowFits, flowHasPoints, flowProblem,
  newFlowId, triggerProblem, triggersOf, withoutFlow,
  type WhackFlow, type WhackFlowBook, type WhackPoint, type WhackTrigger,
} from '../../entities/whack'
import { useWorkbench } from '../workbench'
import { ActionStage } from './ActionStage'
import { BannerLine, useBanner } from './banner'
import { FlowForm, FlowStageOverlay, FlowStageTools, useFlowEditing, type FlowUpdate } from './FlowEditor'
import { runBlocked, useFlowBook, useFlowRunner, useModelClasses } from './flowBook'
import { moveEntry } from './flowEdit'
import { FlowRunStrip, FlowRuns } from './FlowRuns'
import { QuickButtons } from './QuickButtons'
import { TableFacts, TriggerEditor, type TriggerUpdate } from './TriggerEditor'
import { TriggerRows } from './TriggerRows'
import './whack.css'

/** 右边正在改的东西：一个动作，或一个触发条件；改好保存之前只在页面里。 */
type Editing =
  | { kind: 'flow'; draft: WhackFlow; isNew: boolean }
  | { kind: 'trigger'; draft: WhackTrigger; isNew: boolean }

const NO_FLOWS: readonly WhackFlow[] = []

/** 别的动作的快捷按钮在哪里：新放的按钮不叠在它们上面。 */
function buttonsBut(flows: readonly WhackFlow[], id: string): WhackPoint[] {
  return flows.flatMap(flow => flow.button && flow.id !== id ? [flow.button] : [])
}

/**
 * 「打地鼠动作」页。左边是设备的实时画面，一直看得见；右边是动作和触发条件的列表，或正在改的那一个。
 * 动作是设备上的一串固定操作：可以摆一个快捷按钮到画面上（在这里拖到顺手的位置，回到「打地鼠」页点一下就
 * 执行），也可以绑定触发条件，条件满足时自动执行。
 */
export function WhackActionsPanel({ onLive }: {
  /** 去「打地鼠」页 */
  onLive: () => void
}) {
  const { whack, refreshWhack, setWhack } = useWorkbench()
  const [banner, setBanner] = useBanner()
  const { book, saving, store } = useFlowBook(setBanner)
  const classes = useModelClasses(whack?.model?.name ?? '')
  const runner = useFlowRunner(setWhack, setBanner)
  const [editing, setEditing] = useState<Editing | null>(null)
  /** 正在拖的那个快捷按钮现在在哪里：松手才存 */
  const [dragged, setDragged] = useState<{ id: string; point: WhackPoint } | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)

  // 每连接一次换一个画面流的地址：浏览器不会一直显示一个已经结束的流
  const [stream, setStream] = useState(0)
  const connected = whack?.state === 'connected'
  useEffect(() => { if (connected) setStream(Date.now()) }, [connected])

  // 别的标签页可能已经连接或开始了
  useEffect(() => { void refreshWhack() }, [refreshWhack])

  const updateFlow: FlowUpdate = useCallback(change => {
    setEditing(current => current?.kind === 'flow' ? { ...current, draft: change(current.draft) } : current)
  }, [])
  const updateTrigger: TriggerUpdate = useCallback(change => {
    setEditing(current => current?.kind === 'trigger' ? { ...current, draft: change(current.draft) } : current)
  }, [])
  const flowEditing = useFlowEditing(editing?.kind === 'flow' ? editing.draft : null, updateFlow, whack, setWhack, setBanner)

  const flows = book?.flows ?? NO_FLOWS
  // 拖动中的按钮按拖到的位置画
  const shown = useMemo(
    () => dragged ? flows.map(flow => flow.id === dragged.id && flow.button ? { ...flow, button: dragged.point } : flow) : flows,
    [flows, dragged],
  )

  function open(next: Editing) {
    setEditing(next)
    setConfirmDelete(null)
    setBanner(null)
  }

  function addTrigger(flowId: string) {
    open({ kind: 'trigger', draft: blankTrigger(flowId), isNew: true })
  }

  async function saveFlow() {
    if (!book || editing?.kind !== 'flow' || flowProblem(editing.draft) !== null) return
    const { draft, isNew } = editing
    // 没有点击和滑动的动作和画面无关：在哪种画面上都能执行
    const flow = flowHasPoints(draft) ? draft : { ...draft, frameWidth: null, frameHeight: null }
    const known = book.flows.some(entry => entry.id === flow.id)
    const next = known ? book.flows.map(entry => entry.id === flow.id ? flow : entry) : [...book.flows, flow]
    if (!(await store({ ...book, flows: next }, null))) return
    setEditing(null)
    const name = flow.name.trim()
    setBanner(isNew
      ? {
        kind: 'success',
        text: `动作「${name}」已保存，现在可以手动执行。要它在某种情况下自动执行：`,
        action: { label: '给它加触发条件', run: () => addTrigger(flow.id) },
      }
      : { kind: 'success', text: `动作「${name}」已保存。` })
  }

  async function saveTrigger() {
    if (!book || editing?.kind !== 'trigger' || triggerProblem(editing.draft, book.flows) !== null) return
    const trigger = editing.draft
    const known = book.triggers.some(entry => entry.id === trigger.id)
    const next = known ? book.triggers.map(entry => entry.id === trigger.id ? trigger : entry) : [...book.triggers, trigger]
    if (await store({ ...book, triggers: next }, '触发条件已保存。')) setEditing(null)
  }

  function changeFlow(current: WhackFlowBook, flow: WhackFlow): WhackFlowBook {
    return { ...current, flows: current.flows.map(entry => entry.id === flow.id ? flow : entry) }
  }

  /** 快捷按钮在画面上被拖动：拖的时候只在页面上动，松手并且位置变了才存。 */
  function place(flow: WhackFlow, point: WhackPoint, done: boolean) {
    if (!book || saving) return  // 上一次还没存完：先不接新的，免得两次保存互相盖掉
    const saved = book.flows.find(entry => entry.id === flow.id)
    if (!saved?.button) return
    if (!done) {
      setDragged({ id: flow.id, point })
      return
    }
    if (saved.button.x === point.x && saved.button.y === point.y) {
      setDragged(null)
      return
    }
    // 存完之前按钮留在拖到的位置，不跳回去
    setDragged({ id: flow.id, point })
    void store(changeFlow(book, { ...saved, button: point }), null).then(() => setDragged(null))
  }

  function togglePin(flow: WhackFlow) {
    if (!book) return
    const button = flow.button ? null : buttonHome(flow, buttonsBut(book.flows, flow.id))
    void store(changeFlow(book, { ...flow, button }), button
      ? `「${flow.name}」的快捷按钮已放到画面上${connected ? '：拖到顺手的位置' : ''}。`
      : `「${flow.name}」的快捷按钮已从画面上拿掉。`)
  }

  const running = whack?.flow ?? null
  const placedCount = flows.filter(flow => flow.button !== null).length
  const flowsFull = flows.length >= MAX_FLOWS
  const triggersFull = (book?.triggers.length ?? 0) >= MAX_TRIGGERS
  const trouble = whack?.state === 'error' ? whack.error : null

  let stage: { subtitle: string; overlay?: ReactNode; below?: ReactNode }
  if (flowEditing) {
    stage = {
      subtitle: '动作的步骤画在画面上：可以拖、可以在画面上选点，也可以录制',
      overlay: <FlowStageOverlay editing={flowEditing} />,
      below: <FlowStageTools editing={flowEditing} />,
    }
  } else if (editing?.kind === 'trigger') {
    stage = { subtitle: '对着画面设置条件', below: <TableFacts whack={whack} /> }
  } else {
    stage = {
      subtitle: '把动作的快捷按钮摆到顺手的位置，回到「打地鼠」页点一下就执行',
      overlay: <QuickButtons flows={shown} mode="place" selected={dragged?.id ?? null} onPlace={place} />,
      below: connected && (
        <p className="wk-hint">
          {placedCount > 0
            ? '带名字的小块是动作的快捷按钮：拖到顺手的位置（比如游戏里对应控件的旁边），松手就保存。在这里拖不会执行动作。'
            : '勾上右边某个动作的「画面按钮」，它的快捷按钮就出现在画面上，可以拖到顺手的位置。'}
        </p>
      ),
    }
  }

  return (
    <div className="mg-page wk-page">
      <div className="mg-split wk-actions-split">
        <div className="wk-stage-column">
          <ActionStage whack={whack} stream={stream} title="实时画面" subtitle={stage.subtitle} overlay={stage.overlay}
            onLive={onLive}>
            {stage.below}
          </ActionStage>
        </div>

        <div className="wk-main">
          {/* 滚动时留在顶上：正在执行的动作（和停下它的按钮）、刚说的话一直看得见 */}
          {(running || banner || trouble) && (
            <div className="wk-dock">
              {running && <FlowRunStrip run={running} onStatus={setWhack} onBanner={setBanner} />}
              {banner && <BannerLine banner={banner} onClose={() => setBanner(null)} />}
              {trouble && <MessageBanner kind="error">{trouble}</MessageBanner>}
            </div>
          )}

          {editing?.kind === 'flow' && flowEditing ? (
            <FlowForm editing={flowEditing} update={updateFlow} isNew={editing.isNew} classes={classes}
              taken={buttonsBut(flows, editing.draft.id)} saving={saving} onSave={() => void saveFlow()}
              onCancel={() => setEditing(null)} />
          ) : editing?.kind === 'trigger' ? (
            <TriggerEditor trigger={editing.draft} update={updateTrigger} isNew={editing.isNew} flows={flows}
              classes={classes} saving={saving} onSave={() => void saveTrigger()} onCancel={() => setEditing(null)} />
          ) : (
            <>
              <section className="mg-panel wk-flows">
                <div className="mg-panel-heading">
                  <div>
                    <h2>动作</h2>
                    <p className="wk-subtitle">设备上的一串固定操作：点击、滑动、返回键、等待</p>
                  </div>
                  <button type="button" className="mg-btn mg-small mg-primary" disabled={book === null || flowsFull || saving}
                    title={flowsFull ? `最多 ${MAX_FLOWS} 个动作` : undefined}
                    onClick={() => open({ kind: 'flow', draft: blankFlow(), isNew: true })}>
                    <Plus size={14} />新建动作
                  </button>
                </div>
                <div className="wk-panel-body">
                  {book === null ? (
                    <p className="wk-muted">正在读取动作…</p>
                  ) : flows.length === 0 ? (
                    <p className="wk-muted">
                      {'还没有动作。点「新建动作」，把要做的操作一步一步加上：可以在画面上选点，也可以点「录制」直接在画面上操作一遍'
                        + '（比如点一下游戏里的「换房间」，或倍率旁边的箭头）。存好以后可以手动执行，也可以绑定触发条件自动执行。'}
                    </p>
                  ) : (
                    <ol className="wk-flow-list">
                      {flows.map(flow => {
                        const bound = triggersOf(book.triggers, flow.id)
                        const off = bound.filter(trigger => !trigger.enabled).length
                        const blocked = runBlocked(flow, whack)
                        const misfit = whack?.frame && flowHasPoints(flow) && !flowFits(flow, whack.frame)
                        return (
                          <li key={flow.id} className={`wk-flow-item wk-action-item${running?.flowId === flow.id ? ' wk-flow-running' : ''}`}>
                            <div className="wk-flow-body">
                              <strong>{flow.name}</strong>
                              <p>
                                {flow.steps.length} 步{flow.leavesBoard ? ' · 重新计数' : ''}
                                {' · '}
                                {bound.length === 0
                                  ? '没有触发条件，只手动执行'
                                  : `${bound.length} 个触发条件${off > 0 ? `（${off} 个关着）` : ''}`}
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
                                  删除「{flow.name}」{bound.length > 0 ? `和绑定它的 ${bound.length} 个触发条件` : ''}？
                                  <button type="button" className="mg-text-button" disabled={saving}
                                    onClick={() => {
                                      setConfirmDelete(null)
                                      void store(withoutFlow(book, flow.id), bound.length > 0
                                        ? `已删除动作「${flow.name}」和绑定它的 ${bound.length} 个触发条件。`
                                        : `已删除动作「${flow.name}」。`)
                                    }}>删除</button>
                                  <button type="button" className="mg-text-button" onClick={() => setConfirmDelete(null)}>取消</button>
                                </span>
                              ) : (
                                <>
                                  <button type="button" className="mg-btn mg-small mg-secondary"
                                    disabled={blocked !== undefined || runner.ordering !== null}
                                    title={blocked ?? '现在执行一次；点击进行中会等正在进行的那次点击做完'}
                                    onClick={() => runner.run(flow)}>
                                    {runner.ordering === flow.id ? <LoaderCircle size={14} className="wk-spin" /> : <Play size={14} />}执行
                                  </button>
                                  <button type="button" className="mg-btn mg-small mg-secondary" disabled={saving}
                                    onClick={() => open({ kind: 'flow', draft: flow, isNew: false })}>
                                    <Pencil size={14} />编辑
                                  </button>
                                  <button type="button" className="mg-btn mg-small mg-secondary" disabled={saving || triggersFull}
                                    title={triggersFull ? `最多 ${MAX_TRIGGERS} 个触发条件` : '设置什么情况下自动执行这个动作'}
                                    onClick={() => addTrigger(flow.id)}>
                                    <Zap size={14} />加触发条件
                                  </button>
                                  <label className="wk-fcheck wk-action-pin"
                                    title="在实时画面上放一个写着动作名字的按钮：在这一页拖到顺手的位置，在「打地鼠」页点一下就执行">
                                    <input type="checkbox" checked={flow.button !== null} disabled={saving}
                                      onChange={() => togglePin(flow)} />
                                    画面按钮
                                  </label>
                                  <span className="wk-spacer" />
                                  <button type="button" className="wk-icon-button" title="复制成新动作"
                                    aria-label={`复制动作「${flow.name}」`} disabled={saving || flowsFull}
                                    onClick={() => open({
                                      kind: 'flow', isNew: true,
                                      draft: { ...flow, id: newFlowId(), name: `${flow.name} 副本`.slice(0, MAX_NAME), button: null },
                                    })}>
                                    <Copy size={14} />
                                  </button>
                                  <button type="button" className="wk-icon-button wk-icon-danger" title="删除"
                                    aria-label={`删除动作「${flow.name}」`} disabled={saving}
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
                </div>
              </section>

              <section className="mg-panel wk-flows">
                <div className="mg-panel-heading">
                  <div>
                    <h2>触发条件</h2>
                    <p className="wk-subtitle">点击进行中，条件满足并持续够久，就自动执行绑定的动作</p>
                  </div>
                  <button type="button" className="mg-btn mg-small mg-primary"
                    disabled={book === null || flows.length === 0 || triggersFull || saving}
                    title={flows.length === 0 ? '先建一个动作' : triggersFull ? `最多 ${MAX_TRIGGERS} 个触发条件` : undefined}
                    onClick={() => addTrigger(flows[0].id)}>
                    <Plus size={14} />新建触发条件
                  </button>
                </div>
                <div className="wk-panel-body">
                  {book === null ? (
                    <p className="wk-muted">正在读取触发条件…</p>
                  ) : book.triggers.length === 0 ? (
                    <p className="wk-muted">
                      {flows.length === 0
                        ? '还没有触发条件。先建一个动作，再给它加触发条件。'
                        : '还没有触发条件：动作都只手动执行。条件可以是看到（或看不到）某些类别、桌上有没有别的玩家、'
                          + '别的玩家的倍率、自己的倍率、自己的余额，几个条件可以同时要求。'}
                    </p>
                  ) : (
                    <>
                      <TriggerRows triggers={book.triggers} flows={flows} states={whack?.triggers ?? []} connected={connected}
                        saving={saving} firing={running?.triggerId ?? null}
                        onToggle={trigger => void store(
                          { ...book, triggers: book.triggers.map(entry => entry.id === trigger.id ? { ...entry, enabled: !entry.enabled } : entry) },
                          `触发条件已${trigger.enabled ? '关闭' : '启用'}。`,
                        )}
                        onEdit={trigger => open({ kind: 'trigger', draft: trigger, isNew: false })}
                        onMove={(index, delta) => void store({ ...book, triggers: moveEntry(book.triggers, index, delta) }, '触发条件的顺序已保存。')}
                        onRemove={trigger => void store(
                          { ...book, triggers: book.triggers.filter(entry => entry.id !== trigger.id) }, '已删除触发条件。',
                        )} />
                      <p className="wk-hint">
                        {'只在「开始点击」之后才会触发，动作执行期间不点地鼠；几个触发条件同时到期时，列表里靠前的先执行。'
                          + '每一行写着它的条件现在满不满足（不管开没开）：没开的也能先看看对不对。'}
                      </p>
                    </>
                  )}
                  <FlowRuns runs={whack?.flowRuns ?? []} triggers={book?.triggers ?? []} />
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
