import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, Circle, Crosshair, Info, LoaderCircle, Plus, Save, Square, Trash2, Undo2, X } from 'lucide-react'
import {
  MAX_NAME, MAX_NOTE, MAX_STEPS, STEP_KINDS, STEP_KIND_LABELS, STEP_MS, blankStep, buttonHome, changeStepKind,
  flowFits, flowHasPoints, flowProblem, isWhackTapping, operateWhack, recordedSteps, stepSummary,
  type WhackClass, type WhackFlow, type WhackFlowStep, type WhackFlowStepKind, type WhackFrameSize, type WhackPoint,
  type WhackStatus,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { ClassPicker, PercentField, SecondsField } from './fields'
import { FlowCanvas, type CanvasMode } from './FlowCanvas'
import { gestureStep, indexAfterRemoval, moveEntry, moveHandle, placeStep, type Handle } from './flowEdit'
import { QuickButtons } from './QuickButtons'
import type { ShowBanner } from './WhackPanel'

export type FlowUpdate = (change: (flow: WhackFlow) => WhackFlow) => void

function recordBlocked(whack: WhackStatus | null): string | undefined {
  if (whack?.state !== 'connected') return '先连接设备'
  if (!whack.frame) return '还没有收到画面'
  if (isWhackTapping(whack)) return '点击进行中不能录制，请先停止'
  if (whack.flow) return `动作「${whack.flow.name}」正在执行，等它结束`
  return undefined
}

/** 正在编辑的一个动作：它的步骤在画面上怎么显示、怎么改，页面左边的画面和右边的表单共用。 */
export interface FlowEditing {
  flow: WhackFlow
  /** 设备的画面；null：没有连接，或还没有画面 */
  frame: WhackFrameSize | null
  /** 展开的那一步 */
  selected: number | null
  /** edit：拖动圆点；place：给选中的那一步在画面上选位置；record：在画面上操作设备并记成步骤 */
  mode: CanvasMode
  /** 正在设备上做一次操作 */
  operating: boolean
  /** 现在为什么不能录制 */
  blocked: string | undefined
  /** 步骤已经到了上限 */
  full: boolean
  /** 现在的画面，如果动作的点是在另一种比例的画面上选的 */
  misfit: WhackFrameSize | null
  hint: string
  select: (index: number | null) => void
  /** points：它在画面上的位置变了 */
  changeStep: (index: number, change: (step: WhackFlowStep) => WhackFlowStep, points?: boolean) => void
  addStep: (kind: WhackFlowStepKind) => void
  removeStep: (index: number) => void
  moveStep: (index: number, delta: number) => void
  /** 给这一步在画面上选位置 */
  pick: (index: number) => void
  cancelPlacing: () => void
  toggleRecording: () => void
  /** 录制：在设备上按返回键，并记成一步 */
  recordBack: () => void
  /** place：按钮按下和抬起的位置 */
  placed: (from: WhackPoint, to: WhackPoint, movedPx: number) => void
  /** record：一次点击或拖动，以及按住了多久 */
  gestured: (from: WhackPoint, to: WhackPoint, heldMs: number, movedPx: number) => void
  /** 动作的快捷按钮在画面上被拖到了这里 */
  moveButton: (point: WhackPoint) => void
}

/**
 * 编辑一个动作（flow 为 null：没有在编辑）：选中的步骤、在画面上选点、录制。画面和表单不在页面的同一处，
 * 所以这些放在页面里，两边都拿得到。
 */
export function useFlowEditing(flow: WhackFlow | null, update: FlowUpdate, whack: WhackStatus | null,
  onStatus: (status: WhackStatus) => void, onBanner: ShowBanner): FlowEditing | null {
  const [selected, setSelected] = useState<number | null>(null)
  const [mode, setMode] = useState<CanvasMode>('edit')
  const [operating, setOperating] = useState(false)
  /** 设备做完上一次录下来的操作的时间：到下一次操作之间的停顿记成等待 */
  const lastDone = useRef<number | null>(null)

  const connected = whack?.state === 'connected'
  const frame = connected ? whack?.frame ?? null : null
  const blocked = recordBlocked(whack)

  // 换了一个动作（或不编辑了）：从头开始
  const id = flow?.id ?? null
  useEffect(() => {
    setSelected(null)
    setMode('edit')
    lastDone.current = null
  }, [id])

  // 开始点击、有动作在执行或设备断开时录制停下；画面没了时选点停下
  useEffect(() => {
    if ((mode === 'record' && blocked !== undefined) || (mode === 'place' && !frame)) setMode('edit')
  }, [mode, blocked, frame])

  if (!flow) return null

  const recording = mode === 'record'
  const selectedStep = selected !== null ? flow.steps[selected] ?? null : null
  const placing = mode === 'place' && selectedStep !== null && (selectedStep.kind === 'tap' || selectedStep.kind === 'swipe')
  const full = flow.steps.length >= MAX_STEPS

  /** 点是在这个画面上定的：从此按它的比例检查这个动作。 */
  function stamped(next: WhackFlow): WhackFlow {
    return frame && flowHasPoints(next) ? { ...next, frameWidth: frame.width, frameHeight: frame.height } : next
  }

  function changeStep(index: number, change: (step: WhackFlowStep) => WhackFlowStep, points = false) {
    update(current => {
      const next = { ...current, steps: current.steps.map((step, position) => position === index ? change(step) : step) }
      return points ? stamped(next) : next
    })
  }

  async function record(step: WhackFlowStep, startedAt: number) {
    const since = lastDone.current === null ? null : startedAt - lastDone.current
    setOperating(true)
    try {
      onStatus(await operateWhack(step))
      lastDone.current = performance.now()
      update(current => {
        const next = { ...current, steps: recordedSteps(current.steps, step, since) }
        return step.kind === 'back' ? next : stamped(next)
      })
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setOperating(false)
    }
  }

  let hint: string
  if (!frame) {
    hint = '现在没有画面：点击和滑动的位置可以在右边按百分比填；连接设备后可以在画面上选点、拖动，或点「录制」直接操作一遍。'
  } else if (recording) {
    hint = operating
      ? '正在设备上执行…'
      : '在画面上点击或拖动，会真的在设备上点击或滑动，并按顺序记成步骤；两次操作之间的停顿记成「等待」（之后可以改短）。'
  } else if (placing) {
    hint = selectedStep?.kind === 'swipe'
      ? `在画面上从起点拖到终点，设置第 ${(selected ?? 0) + 1} 步的滑动（不会操作设备）。只点一下就把整条滑动移过去。`
      : `在画面上点一下，设置第 ${(selected ?? 0) + 1} 步要点的位置（不会操作设备）。`
  } else {
    hint = '圆点是点击、箭头是滑动，数字是第几步；拖动圆点调整位置。'
      + (flow.button ? '带名字的小块是这个动作的快捷按钮，拖到顺手的位置。' : '')
  }

  return {
    flow, frame, selected, operating, blocked, full, hint,
    mode: recording ? 'record' : placing ? 'place' : 'edit',
    misfit: frame !== null && flowHasPoints(flow) && !flowFits(flow, frame) ? frame : null,
    select(index) {
      setSelected(index)
      if (mode === 'place') setMode('edit')
    },
    changeStep,
    addStep(kind) {
      const at = selected !== null && selected < flow.steps.length ? selected + 1 : flow.steps.length
      update(current => ({ ...current, steps: [...current.steps.slice(0, at), blankStep(kind), ...current.steps.slice(at)] }))
      setSelected(at)
      setMode(frame && (kind === 'tap' || kind === 'swipe') ? 'place' : 'edit')
    },
    removeStep(index) {
      update(current => ({ ...current, steps: current.steps.filter((_, position) => position !== index) }))
      setSelected(value => indexAfterRemoval(value, index))
      if (mode === 'place') setMode('edit')
    },
    moveStep(index, delta) {
      update(current => ({ ...current, steps: moveEntry(current.steps, index, delta) }))
      if (selected === index) setSelected(index + delta)
      else if (selected === index + delta) setSelected(index)
    },
    pick(index) {
      setSelected(index)
      setMode('place')
    },
    cancelPlacing: () => setMode('edit'),
    toggleRecording() {
      if (recording) { setMode('edit'); return }
      lastDone.current = null  // 录下的第一个操作之前没有什么可等的
      setSelected(null)
      setMode('record')
    },
    recordBack: () => void record(blankStep('back'), performance.now()),
    placed(from, to, movedPx) {
      if (selected !== null) changeStep(selected, step => placeStep(step, from, to, movedPx), true)
      setMode('edit')
    },
    gestured(from, to, heldMs, movedPx) {
      if (!full) void record(gestureStep(from, to, heldMs, movedPx), performance.now() - heldMs)
    },
    moveButton: point => update(current => ({ ...current, button: point })),
  }
}

/**
 * 画在实时画面上的：动作的点击和滑动（可以拖、可以选点、可以录制），以及它的快捷按钮（可以拖）。选点和录制时
 * 画面顶上有一条字：这时点画面做的事和平时不一样，录制还会真的操作设备。
 */
export function FlowStageOverlay({ editing }: { editing: FlowEditing }) {
  const { flow, frame, mode } = editing
  if (!frame) return null
  return (
    <>
      <FlowCanvas width={frame.width} height={frame.height} steps={flow.steps} selected={editing.selected} mode={mode}
        busy={editing.operating} onSelect={index => editing.select(index)}
        onMove={(index, handle, point) => editing.changeStep(index, step => moveHandle(step, handle, point), true)}
        onPlace={editing.placed} onGesture={editing.gestured} />
      {/* 选点和录制时让开：那时画面上的每一下都是给步骤的 */}
      {mode === 'edit' && flow.button && (
        <QuickButtons flows={[flow]} mode="place" onPlace={(_, point) => editing.moveButton(point)} />
      )}
      {mode === 'record' && <span className="wka-mode wka-mode-record">录制中：在画面上的操作会真的在设备上执行</span>}
      {mode === 'place' && <span className="wka-mode">选点中：在画面上点一下，不会操作设备</span>}
    </>
  )
}

/** 画面下面的：录制、选点的按钮，以及现在画面上能做什么。 */
export function FlowStageTools({ editing }: { editing: FlowEditing }) {
  const { flow, frame, mode, operating, full, misfit } = editing
  const recording = mode === 'record'
  // 有画面却不能录制（比如正在点击）：原因写在按钮旁边。没有画面的，下面那句提示已经说了
  const why = recording || !frame ? undefined : editing.blocked ?? (full ? `最多 ${MAX_STEPS} 步` : undefined)
  return (
    <>
      <div className="wk-flow-tools">
        <button type="button" className={`mg-btn mg-small ${recording ? 'mg-danger' : 'mg-secondary'}`}
          disabled={!recording && (editing.blocked !== undefined || full)} title={recording ? undefined : editing.blocked}
          onClick={editing.toggleRecording}>
          {recording ? <Square size={13} /> : <Circle size={13} className="wka-rec-dot" />}{recording ? '停止录制' : '录制'}
        </button>
        {recording && (
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={operating || full}
            title="在设备上按返回键，并记成一步" onClick={editing.recordBack}>
            <Undo2 size={13} />按返回键
          </button>
        )}
        {operating && <LoaderCircle size={15} className="wk-spin" />}
        {mode === 'place' && (
          <button type="button" className="mg-text-button" onClick={editing.cancelPlacing}>取消选点</button>
        )}
        {why && <span className="wka-why">{why}</span>}
      </div>
      <p className="wka-tip">{editing.hint}</p>
      {misfit && (
        <p className="wk-note wk-note-bad">
          {`这个动作的点是在 ${flow.frameWidth}×${flow.frameHeight} 的画面上选的，`
            + `和现在的画面（${misfit.width}×${misfit.height}）比例不同；改了位置后按现在的画面保存，请把每一步的位置都检查一遍。`}
        </p>
      )}
    </>
  )
}

/** 一步：一行字说它做什么；选中的那一步展开来改。 */
function StepItem({ step, index, count, open, classes, canPick, onToggle, onChange, onMove, onRemove, onPick }: {
  step: WhackFlowStep
  index: number
  count: number
  open: boolean
  classes: readonly WhackClass[]
  /** 有画面可以指给它位置 */
  canPick: boolean
  onToggle: () => void
  /** points：它在画面上的位置变了 */
  onChange: (change: (step: WhackFlowStep) => WhackFlowStep, points?: boolean) => void
  onMove: (delta: number) => void
  onRemove: () => void
  onPick: () => void
}) {
  const pick = canPick && (step.kind === 'tap' || step.kind === 'swipe') && (
    <button type="button" className="mg-text-button" onClick={onPick}
      title={step.kind === 'swipe' ? '在画面上从起点拖到终点' : '在画面上点一下要点的位置'}>
      <Crosshair size={13} />在画面上选点
    </button>
  )
  const moveTo = (handle: Handle, point: WhackPoint) => onChange(current => moveHandle(current, handle, point), true)
  return (
    <li className={`wk-fstep${open ? ' wk-fstep-open' : ''}`}>
      <div className="wk-fstep-head">
        <span className="wk-fstep-no">{index + 1}</span>
        <button type="button" className="wk-fstep-summary" aria-expanded={open} onClick={onToggle}>
          <span>{stepSummary(step)}</span>
          {step.note && <small>{step.note}</small>}
        </button>
        <button type="button" className="wk-icon-button" title="上移" aria-label={`第 ${index + 1} 步上移`}
          disabled={index === 0} onClick={() => onMove(-1)}><ArrowUp size={14} /></button>
        <button type="button" className="wk-icon-button" title="下移" aria-label={`第 ${index + 1} 步下移`}
          disabled={index === count - 1} onClick={() => onMove(1)}><ArrowDown size={14} /></button>
        <button type="button" className="wk-icon-button wk-icon-danger" title="删除这一步"
          aria-label={`删除第 ${index + 1} 步`} onClick={onRemove}><Trash2 size={14} /></button>
      </div>
      {open && (
        <div className="wk-fstep-body">
          <label className="wk-frow">
            <span>做什么</span>
            <select value={step.kind}
              onChange={event => onChange(current => changeStepKind(current, event.target.value as WhackFlowStepKind), true)}>
              {STEP_KINDS.map(kind => <option key={kind} value={kind}>{STEP_KIND_LABELS[kind]}</option>)}
            </select>
          </label>
          {step.kind === 'tap' && (
            <>
              <div className="wk-frow">
                <span>位置<small>（左右、上下 %）</small></span>
                <PercentField label="横向位置" value={step.x} onChange={x => moveTo('from', { x, y: step.y })} />
                <PercentField label="纵向位置" value={step.y} onChange={y => moveTo('from', { x: step.x, y })} />
                {pick}
              </div>
              <div className="wk-frow">
                <span>按住</span>
                <SecondsField label="按住多久" ms={step.ms} range={STEP_MS.tap}
                  onChange={ms => onChange(current => ({ ...current, ms }))} />
                <small>秒；0 表示用参数里的「按下多久再抬起」</small>
              </div>
            </>
          )}
          {step.kind === 'swipe' && (
            <>
              <div className="wk-frow">
                <span>从<small>（左右、上下 %）</small></span>
                <PercentField label="起点横向位置" value={step.x} onChange={x => moveTo('from', { x, y: step.y })} />
                <PercentField label="起点纵向位置" value={step.y} onChange={y => moveTo('from', { x: step.x, y })} />
                <span>到</span>
                <PercentField label="终点横向位置" value={step.x2} onChange={x => moveTo('to', { x, y: step.y2 })} />
                <PercentField label="终点纵向位置" value={step.y2} onChange={y => moveTo('to', { x: step.x2, y })} />
              </div>
              <div className="wk-frow">
                <span>用时</span>
                <SecondsField label="滑动用时" ms={step.ms} range={STEP_MS.swipe}
                  onChange={ms => onChange(current => ({ ...current, ms }))} />
                <small>秒</small>
                {pick}
              </div>
            </>
          )}
          {step.kind === 'back' && <p className="wk-muted">按一下手机的返回键。</p>}
          {step.kind === 'wait' && (
            <div className="wk-frow">
              <span>等</span>
              <SecondsField label="等待" ms={step.ms} range={STEP_MS.wait}
                onChange={ms => onChange(current => ({ ...current, ms }))} />
              <small>秒</small>
            </div>
          )}
          {step.kind === 'wait_for' && (
            <>
              <div className="wk-frow wk-frow-top">
                <span>等这些类别</span>
                <ClassPicker label="等哪些类别" classes={classes} chosen={step.classes}
                  onChange={names => onChange(current => ({ ...current, classes: names }))} />
              </div>
              <div className="wk-frow">
                <span>等到</span>
                <select value={step.gone ? 'gone' : 'seen'}
                  onChange={event => onChange(current => ({ ...current, gone: event.target.value === 'gone' }))}>
                  <option value="seen">其中之一出现</option>
                  <option value="gone">全都消失</option>
                </select>
                <span>最多等</span>
                <SecondsField label="最多等多久" ms={step.ms} range={STEP_MS.wait_for}
                  onChange={ms => onChange(current => ({ ...current, ms }))} />
                <small>秒，等不到就</small>
                <select value={step.onTimeout}
                  onChange={event => onChange(current => ({ ...current, onTimeout: event.target.value === 'stop' ? 'stop' : 'next' }))}>
                  <option value="next">接着做下一步</option>
                  <option value="stop">停止动作（记为失败）</option>
                </select>
              </div>
            </>
          )}
          <label className="wk-frow">
            <span>备注</span>
            <input type="text" className="wk-fnote" maxLength={MAX_NOTE} value={step.note} placeholder="如：点「换房间」"
              onChange={event => onChange(current => ({ ...current, note: event.target.value }))} />
          </label>
        </div>
      )}
    </li>
  )
}

/**
 * 一个动作的表单：名字、它的步骤（在画面上显示，可以在画面上选点或录制）、要不要在画面上放快捷按钮。
 * 表单在面板里滚动，「保存」和「放弃」留在面板底下，步骤再多也不用滚到底去找。
 */
export function FlowForm({ editing, update, isNew, classes, taken, saving, onSave, onCancel }: {
  editing: FlowEditing
  update: FlowUpdate
  isNew: boolean
  classes: readonly WhackClass[]
  /** 别的动作的快捷按钮在哪里：新放的按钮不叠在它们上面 */
  taken: readonly WhackPoint[]
  saving: boolean
  onSave: () => void
  onCancel: () => void
}) {
  const { flow, selected, full } = editing
  const recording = editing.mode === 'record'
  const problem = flowProblem(flow)
  return (
    <section className="mg-panel wka-panel" aria-label={isNew ? '新建动作' : '编辑动作'}>
      <div className="wka-head">
        <div className="wka-title">
          <h2>{isNew ? '新建动作' : `编辑动作「${flow.name.trim() || '未命名'}」`}</h2>
          <p className="wk-subtitle">一串点击、滑动、等待；什么时候自动执行，保存后给它加触发条件</p>
        </div>
      </div>
      <div className="wka-scroll wka-form wk-flow-editor">
        <label className="wk-ffield wk-ffield-name">
          <span>名字</span>
          <input type="text" maxLength={MAX_NAME} value={flow.name} placeholder="如：换房间、升一档"
            onChange={event => update(current => ({ ...current, name: event.target.value }))} />
        </label>

        <div className="wk-flow-steps">
          <div className="wk-flow-steps-head">
            <strong>步骤</strong>
            <small>{flow.steps.length > 0 ? `共 ${flow.steps.length} 步，从上到下依次执行` : '还没有步骤：在下面加，或点画面下方的「录制」'}</small>
          </div>
          {flow.steps.length > 0 && (
            <ol className="wk-fsteps">
              {flow.steps.map((step, index) => (
                <StepItem key={index} step={step} index={index} count={flow.steps.length} open={selected === index}
                  classes={classes} canPick={editing.frame !== null && !recording}
                  onToggle={() => editing.select(selected === index ? null : index)}
                  onChange={(change, points) => editing.changeStep(index, change, points)}
                  onMove={delta => editing.moveStep(index, delta)}
                  onRemove={() => editing.removeStep(index)}
                  onPick={() => editing.pick(index)} />
              ))}
            </ol>
          )}
          <div className="wk-add-steps">
            <span><Plus size={13} />加一步{selected !== null ? `（在第 ${selected + 1} 步后）` : ''}</span>
            {STEP_KINDS.map(kind => (
              <button key={kind} type="button" className="mg-btn mg-small mg-secondary" disabled={full || recording}
                onClick={() => editing.addStep(kind)}>
                {STEP_KIND_LABELS[kind]}
              </button>
            ))}
          </div>
          {full && <p className="wk-hint">最多 {MAX_STEPS} 步。</p>}
        </div>

        <fieldset className="wk-fset">
          <legend>执行的时候</legend>
          <label className="wk-fcheck">
            <input type="checkbox" checked={flow.leavesBoard}
              onChange={event => update(current => ({ ...current, leavesBoard: event.target.checked }))} />
            重新计数（动作会换到另一个棋盘，比如换房间）
          </label>
          <p className="wk-hint">
            {flow.leavesBoard
              ? '开始执行时，场上的动物就此结束：还在场的和还在等结果的记为不确定（不计入统计），大怪点到一半的也一样；'
                + '回来后从头跟踪，击打数从 0 数起，那时已经在场的记为「开始时已经在场」。只有换到另一个棋盘的动作才勾。'
              : '接着计数：执行期间不点，看不到的动物不当作消失；执行完还在的就是同一只，击打数接着累加，大怪也一样。'
                + '不在了的按出场时长判断。点一下倍率的箭头、领奖的按钮这类动作都不勾。'}
          </p>
          <label className="wk-fcheck">
            <input type="checkbox" checked={flow.button !== null}
              onChange={event => update(current => ({ ...current, button: event.target.checked ? buttonHome(current, taken) : null }))} />
            在实时画面上放一个快捷按钮
          </label>
          <p className="wk-hint">
            {flow.button
              ? '「来财」页的实时画面上会有一个写着动作名字的按钮，点一下就执行。现在把左边画面上的那个小块拖到顺手的位置，比如游戏里对应的控件旁边。'
              : '不放的话，「来财」页的画面下面仍有一个执行它的按钮。'}
          </p>
        </fieldset>

        <div className="mg-info">
          <Info size={14} />
          <p>
            {'执行期间不点地鼠；每一步做完才做下一步。「等类别」按参数里的置信度下限判断（特效类用特效的下限），'
              + '要连续看到（或看不到）0.2 秒才算。'}
          </p>
        </div>
      </div>
      <div className="wka-foot">
        {problem && <p className="mg-field-error wk-flow-problem">{problem}</p>}
        <button type="button" className="mg-btn mg-secondary" disabled={saving} onClick={onCancel}>
          <X size={15} />{isNew ? '不建了' : '放弃修改'}
        </button>
        <button type="button" className="mg-btn mg-primary" disabled={saving || problem !== null || recording}
          title={recording ? '先停止录制' : undefined} onClick={onSave}>
          {saving ? <LoaderCircle size={15} className="wk-spin" /> : <Save size={15} />}保存动作
        </button>
      </div>
    </section>
  )
}
