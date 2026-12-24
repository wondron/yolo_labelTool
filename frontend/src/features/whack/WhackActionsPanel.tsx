import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Move, Pin } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  MAX_NAME, blankFlow, blankTrigger, buttonHome, flowHasPoints, flowProblem, newFlowId, triggerProblem, triggersOf,
  withoutFlow,
  type WhackFlow, type WhackFlowBook, type WhackPoint, type WhackTrigger,
} from '../../entities/whack'
import { useWorkbench } from '../workbench'
import { ActionBook } from './ActionBook'
import { ActionStage } from './ActionStage'
import type { BookTab } from './actionView'
import { BannerLine, useBanner } from './banner'
import { FlowForm, FlowStageOverlay, FlowStageTools, useFlowEditing, type FlowUpdate } from './FlowEditor'
import { useFlowBook, useFlowRunner, useModelClasses } from './flowBook'
import { moveEntry } from './flowEdit'
import { FlowRunStrip, FlowRunTable } from './FlowRuns'
import { QuickButtons } from './QuickButtons'
import { TableFacts, TriggerEditor, type TriggerUpdate } from './TriggerEditor'
import './whack.css'
import './actions.css'

/** 右边正在改的东西：一个动作，或一个触发条件；改好保存之前只在页面里。 */
type Editing =
  | { kind: 'flow'; draft: WhackFlow; isNew: boolean }
  | { kind: 'trigger'; draft: WhackTrigger; isNew: boolean }

const NO_FLOWS: readonly WhackFlow[] = []

/** 清单里闪一下的那一行，过这么久不再闪。 */
const FLASH_MS = 1800

/** 别的动作的快捷按钮在哪里：新放的按钮不叠在它们上面。 */
function buttonsBut(flows: readonly WhackFlow[], id: string): WhackPoint[] {
  return flows.flatMap(flow => flow.button && flow.id !== id ? [flow.button] : [])
}

/**
 * 「来财动作」页。左边是设备：实时画面（一直看得见），画面下面是现在能在画面上做什么、正在执行的动作，再下面
 * 是最近执行的记录。右边是清单：每个动作和它的触发条件，或正在改的那一个。两边和页面露出来的一样高，各自在
 * 里面滚动。
 * 动作是设备上的一串固定操作：可以摆一个快捷按钮到画面上（在这里拖到顺手的位置，回到「来财」页点一下就
 * 执行），也可以绑定触发条件，条件满足时自动执行。
 */
export function WhackActionsPanel({ onLive }: {
  /** 去「来财」页 */
  onLive: () => void
}) {
  const { whack, refreshWhack, setWhack } = useWorkbench()
  const [banner, setBanner] = useBanner()
  const { book, saving, store } = useFlowBook(setBanner)
  const classes = useModelClasses(whack?.model?.name ?? '')
  const runner = useFlowRunner(setWhack, setBanner)
  const [tab, setTab] = useState<BookTab>('actions')
  const [editing, setEditing] = useState<Editing | null>(null)
  /** 正在拖的那个快捷按钮现在在哪里：松手才存 */
  const [dragged, setDragged] = useState<{ id: string; point: WhackPoint } | null>(null)
  /** 指针在清单里的哪个动作上：画面上它的快捷按钮突出 */
  const [hovered, setHovered] = useState<string | null>(null)
  /** 指针在画面上哪个动作的快捷按钮上：清单里那一行突出 */
  const [pointed, setPointed] = useState<string | null>(null)
  /** 刚保存的、在画面上点到的那一行（动作或触发条件的 id）：清单滚到它那里，闪一下 */
  const [flash, setFlash] = useState<string | null>(null)

  // 每连接一次换一个画面流的地址：浏览器不会一直显示一个已经结束的流
  const [stream, setStream] = useState(0)
  const connected = whack?.state === 'connected'
  useEffect(() => { if (connected) setStream(Date.now()) }, [connected])

  // 别的标签页可能已经连接或开始了
  useEffect(() => { void refreshWhack() }, [refreshWhack])

  useEffect(() => {
    if (flash === null) return
    const timer = window.setTimeout(() => setFlash(null), FLASH_MS)
    return () => window.clearTimeout(timer)
  }, [flash])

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
    setBanner(null)
    setHovered(null)
    setPointed(null)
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
    setTab('actions')
    setFlash(flow.id)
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
    if (!(await store({ ...book, triggers: next }, '触发条件已保存。'))) return
    setEditing(null)
    setFlash(trigger.id)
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
      // 没拖动，只是点了一下：在清单里找到它
      setDragged(null)
      setTab('actions')
      setFlash(flow.id)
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

  function removeFlow(flow: WhackFlow) {
    if (!book) return
    const bound = triggersOf(book.triggers, flow.id).length
    void store(withoutFlow(book, flow.id), bound > 0
      ? `已删除动作「${flow.name}」和绑定它的 ${bound} 个触发条件。`
      : `已删除动作「${flow.name}」。`)
  }

  function changeTriggers(change: (triggers: readonly WhackTrigger[]) => readonly WhackTrigger[], success: string) {
    if (book) void store({ ...book, triggers: change(book.triggers) }, success)
  }

  const running = whack?.flow ?? null
  const runs = whack?.flowRuns ?? []
  const placedCount = flows.filter(flow => flow.button !== null).length
  const trouble = whack?.state === 'error' ? whack.error : null

  // 画面上叠什么、画面下面写什么，看右边现在在做什么
  let overlay: ReactNode = null
  let below: ReactNode = null
  if (flowEditing) {
    overlay = <FlowStageOverlay editing={flowEditing} />
    below = <FlowStageTools editing={flowEditing} />
  } else if (editing?.kind === 'trigger') {
    below = <TableFacts whack={whack} />
  } else {
    overlay = (
      <QuickButtons flows={shown} mode="place" selected={dragged?.id ?? hovered} onPlace={place}
        onPoint={flow => setPointed(flow?.id ?? null)} />
    )
    below = connected && (
      placedCount > 0 ? (
        <p className="wka-tip">
          <Move size={13} aria-hidden="true" />
          <span>
            {'带名字的小块是动作的快捷按钮：拖到顺手的位置（比如游戏里对应控件的旁边），松手就保存。'
              + '在这里拖不会执行动作，回到「来财」页点一下才执行。'}
          </span>
        </p>
      ) : flows.length > 0 && (
        // 一个动作都没有的时候不说图钉：右边的空清单已经写着先做什么
        <p className="wka-tip">
          <Pin size={13} aria-hidden="true" />
          <span>点右边某个动作行尾的图钉，它的快捷按钮就出现在画面上，可以拖到顺手的位置；回到「来财」页点一下就执行。</span>
        </p>
      )
    )
  }

  return (
    <div className="mg-page wk-page">
      <div className="wka-split">
        <div className="wka-device">
          <ActionStage whack={whack} stream={stream} overlay={overlay} onLive={onLive}>
            {/* 画面不动：正在执行的动作（和停下它的按钮）、设备出的错写在画面下面 */}
            {running && <FlowRunStrip run={running} onStatus={setWhack} onBanner={setBanner} />}
            {trouble && <MessageBanner kind="error">{trouble}</MessageBanner>}
            {below}
          </ActionStage>
          <section className="mg-panel wka-log" aria-label="最近执行的动作">
            <div className="wka-log-head">
              <h2>最近执行</h2>
              <span>新的在前，留最近 20 次</span>
            </div>
            <div className="wka-log-body">
              {runs.length === 0 ? (
                <p className="wk-muted wka-pad">
                  还没有执行过动作。手动执行一次，或者开始点击后等触发条件满足，这里会记下每一次的结果。
                </p>
              ) : (
                <FlowRunTable runs={runs} triggers={book?.triggers ?? []} />
              )}
            </div>
          </section>
        </div>

        <div className="wka-book">
          {editing?.kind === 'flow' && flowEditing ? (
            <FlowForm editing={flowEditing} update={updateFlow} isNew={editing.isNew} classes={classes}
              taken={buttonsBut(flows, editing.draft.id)} saving={saving} onSave={() => void saveFlow()}
              onCancel={() => setEditing(null)} />
          ) : editing?.kind === 'trigger' ? (
            <TriggerEditor trigger={editing.draft} update={updateTrigger} isNew={editing.isNew} flows={flows}
              classes={classes} saving={saving} onSave={() => void saveTrigger()} onCancel={() => setEditing(null)} />
          ) : (
            <ActionBook book={book} whack={whack} saving={saving} tab={tab} ordering={runner.ordering}
              lit={dragged?.id ?? pointed} flash={flash} onTab={setTab} onPoint={setHovered} onRun={runner.run}
              onNewFlow={() => open({ kind: 'flow', draft: blankFlow(), isNew: true })}
              onEditFlow={flow => open({ kind: 'flow', draft: flow, isNew: false })}
              onCopyFlow={flow => open({
                kind: 'flow', isNew: true,
                draft: { ...flow, id: newFlowId(), name: `${flow.name} 副本`.slice(0, MAX_NAME), button: null },
              })}
              onRemoveFlow={removeFlow} onTogglePin={togglePin} onNewTrigger={addTrigger}
              onEditTrigger={trigger => open({ kind: 'trigger', draft: trigger, isNew: false })}
              onToggleTrigger={trigger => changeTriggers(
                triggers => triggers.map(entry => entry.id === trigger.id ? { ...entry, enabled: !entry.enabled } : entry),
                `触发条件已${trigger.enabled ? '关闭' : '启用'}。`,
              )}
              onMoveTrigger={(index, delta) => changeTriggers(triggers => moveEntry(triggers, index, delta), '触发条件的先后已保存。')}
              onRemoveTrigger={trigger => changeTriggers(triggers => triggers.filter(entry => entry.id !== trigger.id), '已删除触发条件。')} />
          )}
          {/* 在清单下面，不在上面：冒出来、消失时清单里的行不跟着挪位置 */}
          {banner && <BannerLine banner={banner} onClose={() => setBanner(null)} />}
        </div>
      </div>
    </div>
  )
}
