import { useEffect, useRef, useState } from 'react'
import {
  ArrowDown, ArrowUp, Circle, Crosshair, Info, LoaderCircle, Plus, Save, Square, Trash2, Undo2, X,
} from 'lucide-react'
import {
  CONFIDENCE_RANGE, COOLDOWN_RANGE_MS, HOLD_RANGE_MS, MAX_NAME, MAX_NOTE, MAX_STEPS, STEP_KINDS, STEP_KIND_LABELS,
  STEP_MS, TRIGGER_KINDS, TRIGGER_KIND_LABELS, blankStep, changeStepKind, flowFits, flowHasPoints, flowProblem,
  isWhackTapping, operateWhack, parseSeconds, recordedSteps, secondsText, stepSummary, whackPreviewUrl,
  type WhackClass, type WhackFlow, type WhackFlowStep, type WhackFlowStepKind, type WhackFlowTriggerKind,
  type WhackPoint, type WhackStatus,
} from '../../entities/whack'
import { classColor } from '../../entities/label-class'
import { errorMessage } from '../../shared/api'
import { FlowCanvas, type CanvasMode } from './FlowCanvas'
import { fraction, gestureStep, indexAfterRemoval, moveEntry, moveHandle, placeStep, type Handle } from './flowEdit'
import type { ShowBanner } from './WhackPanel'

/** A preview that failed to load is asked for again this much later. */
const PREVIEW_RETRY_MS = 2000

export type FlowUpdate = (change: (flow: WhackFlow) => WhackFlow) => void

/** A number as typed: what is typed stays until the field is left, the value changes only while it is valid. */
function NumberField({ value, format, parse, onChange, label, min, max, step, className }: {
  value: number
  format: (value: number) => string
  parse: (text: string) => number | null
  onChange: (value: number) => void
  label: string
  min?: number
  max?: number
  step?: number
  className?: string
}) {
  const [text, setText] = useState<string | null>(null)
  return (
    <input
      type="number"
      inputMode="decimal"
      className={className}
      aria-label={label}
      title={label}
      min={min}
      max={max}
      step={step}
      value={text ?? format(value)}
      aria-invalid={text !== null && parse(text) === null}
      onChange={event => {
        setText(event.target.value)
        const parsed = parse(event.target.value)
        if (parsed !== null) onChange(parsed)
      }}
      onBlur={() => setText(null)}
    />
  )
}

function SecondsField({ ms, range, onChange, label }: {
  ms: number
  range: readonly [number, number]
  onChange: (ms: number) => void
  label: string
}) {
  return (
    <NumberField value={ms} format={secondsText} parse={text => parseSeconds(text, range)} onChange={onChange}
      label={`${label}（${secondsText(range[0])}–${secondsText(range[1])} 秒）`} min={range[0] / 1000}
      max={range[1] / 1000} step={0.1} className="wk-fnum" />
  )
}

function percentText(value: number): string {
  return String(Math.round(value * 1000) / 10)
}

function parsePercent(text: string): number | null {
  const number = Number(text.trim())
  return text.trim() !== '' && Number.isFinite(number) && number >= 0 && number <= 100 ? fraction(number / 100) : null
}

function PercentField({ value, onChange, label }: { value: number; onChange: (value: number) => void; label: string }) {
  return (
    <NumberField value={value} format={percentText} parse={parsePercent} onChange={onChange} label={`${label}（%）`}
      min={0} max={100} step={0.5} className="wk-fnum wk-fnum-short" />
  )
}

function parseConfidence(text: string): number | null {
  const number = Number(text.trim())
  return text.trim() !== '' && Number.isFinite(number) && number >= CONFIDENCE_RANGE[0] && number <= CONFIDENCE_RANGE[1]
    ? Math.round(number * 100) / 100 : null
}

/** Classes to choose from, as chips; chosen names the model does not have stay until taken off. */
function ClassPicker({ classes, chosen, onChange, label }: {
  classes: readonly WhackClass[]
  chosen: readonly string[]
  onChange: (names: string[]) => void
  label: string
}) {
  const known = new Set(classes.map(entry => entry.name))
  const missing = chosen.filter(name => !known.has(name))
  return (
    <div className="wk-chips" role="group" aria-label={label}>
      {classes.map(entry => {
        const on = chosen.includes(entry.name)
        return (
          <button key={entry.id} type="button" className={`wk-chip${on ? ' wk-chip-on' : ''}`} aria-pressed={on}
            onClick={() => onChange(on ? chosen.filter(name => name !== entry.name) : [...chosen, entry.name])}>
            <span className="mg-swatch" style={{ background: classColor(entry.id) }} aria-hidden="true" />
            {entry.name}
          </button>
        )
      })}
      {missing.map(name => (
        <button key={name} type="button" className="wk-chip wk-chip-on wk-chip-missing" aria-pressed="true"
          title="现在的模型里没有这个类别，点一下去掉" onClick={() => onChange(chosen.filter(entry => entry !== name))}>
          {name}<X size={12} />
        </button>
      ))}
      {classes.length === 0 && missing.length === 0 && (
        <span className="wk-muted">读不到模型的类别：确认默认模型存在，或先连接设备。</span>
      )}
    </div>
  )
}

/** One step: a line saying what it does; the selected one opens to edit. */
function StepItem({ step, index, count, open, classes, canPick, onToggle, onChange, onMove, onRemove, onPick }: {
  step: WhackFlowStep
  index: number
  count: number
  open: boolean
  classes: readonly WhackClass[]
  /** A frame to show where it goes is there. */
  canPick: boolean
  onToggle: () => void
  /** points: where it is done on the screen changed. */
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
                  <option value="stop">停止流程（记为失败）</option>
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

function recordBlocked(whack: WhackStatus | null): string | undefined {
  if (whack?.state !== 'connected') return '先连接设备'
  if (!whack.frame) return '还没有收到画面'
  if (isWhackTapping(whack)) return '点击进行中不能录制，请先停止'
  if (whack.flow) return `流程「${whack.flow.name}」正在执行，等它结束`
  return undefined
}

/** Editing one flow: what starts it and its steps, which are shown on (and can be picked or recorded from) the preview. */
export function FlowEditor({ flow, update, isNew, classes, whack, stream, saving, onSave, onCancel, onStatus, onBanner }: {
  flow: WhackFlow
  update: FlowUpdate
  isNew: boolean
  classes: readonly WhackClass[]
  whack: WhackStatus | null
  /** Changes with each new connection. */
  stream: number
  saving: boolean
  onSave: () => void
  onCancel: () => void
  onStatus: (status: WhackStatus) => void
  onBanner: ShowBanner
}) {
  const [selected, setSelected] = useState<number | null>(null)
  const [mode, setMode] = useState<CanvasMode>('edit')
  const [operating, setOperating] = useState(false)
  const [broken, setBroken] = useState(false)
  const [attempt, setAttempt] = useState(0)
  /** When the device had done the last operation recorded: the pause until the next one is a wait. */
  const lastDone = useRef<number | null>(null)

  const connected = whack?.state === 'connected'
  const frame = connected ? whack?.frame ?? null : null
  // A landscape picture gets the whole width, the steps under it; a portrait one has them beside it
  const wide = frame !== null && frame.width > frame.height * 1.3
  const blocked = recordBlocked(whack)
  const recording = mode === 'record'
  const selectedStep = selected !== null ? flow.steps[selected] ?? null : null
  const placing = mode === 'place' && selectedStep !== null && (selectedStep.kind === 'tap' || selectedStep.kind === 'swipe')

  // Recording stops when tapping starts, a flow runs or the device goes; placing when the picture goes
  useEffect(() => {
    if ((mode === 'record' && blocked !== undefined) || (mode === 'place' && !frame)) setMode('edit')
  }, [mode, blocked, frame])

  useEffect(() => { setBroken(false) }, [stream])
  useEffect(() => {
    if (!broken || !connected) return
    const timer = window.setTimeout(() => { setBroken(false); setAttempt(value => value + 1) }, PREVIEW_RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [broken, connected])

  /** Points set on this frame: the flow is checked against its aspect from now on. */
  function stamped(next: WhackFlow): WhackFlow {
    return frame && flowHasPoints(next) ? { ...next, frameWidth: frame.width, frameHeight: frame.height } : next
  }

  function changeStep(index: number, change: (step: WhackFlowStep) => WhackFlowStep, points = false) {
    update(current => {
      const next = { ...current, steps: current.steps.map((step, position) => position === index ? change(step) : step) }
      return points ? stamped(next) : next
    })
  }

  function addStep(kind: WhackFlowStepKind) {
    const at = selected !== null && selected < flow.steps.length ? selected + 1 : flow.steps.length
    update(current => ({ ...current, steps: [...current.steps.slice(0, at), blankStep(kind), ...current.steps.slice(at)] }))
    setSelected(at)
    setMode(frame && (kind === 'tap' || kind === 'swipe') ? 'place' : 'edit')
  }

  function removeStep(index: number) {
    update(current => ({ ...current, steps: current.steps.filter((_, position) => position !== index) }))
    setSelected(value => indexAfterRemoval(value, index))
    if (mode === 'place') setMode('edit')
  }

  function moveStep(index: number, delta: number) {
    update(current => ({ ...current, steps: moveEntry(current.steps, index, delta) }))
    if (selected === index) setSelected(index + delta)
    else if (selected === index + delta) setSelected(index)
  }

  function select(index: number | null) {
    setSelected(index)
    if (mode === 'place') setMode('edit')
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

  function toggleRecording() {
    if (recording) { setMode('edit'); return }
    lastDone.current = null  // nothing to wait for before the first operation recorded
    setSelected(null)
    setMode('record')
  }

  const problem = flowProblem(flow)
  /** The frame now, when the flow's points were picked on one of another aspect. */
  const misfit = frame !== null && flowHasPoints(flow) && !flowFits(flow, frame) ? frame : null
  const trigger = flow.trigger
  const setTrigger = (change: Partial<WhackFlow['trigger']>) =>
    update(current => ({ ...current, trigger: { ...current.trigger, ...change } }))
  const full = flow.steps.length >= MAX_STEPS

  let hint: string
  if (recording) {
    hint = operating ? '正在设备上执行…' : '在画面上点击或拖动，会真的在设备上点击或滑动，并按顺序记成步骤；两次操作之间的停顿记成「等待」（之后可以改短）。'
  } else if (placing) {
    hint = selectedStep?.kind === 'swipe'
      ? `在画面上从起点拖到终点，设置第 ${(selected ?? 0) + 1} 步的滑动（不会操作设备）。只点一下就把整条滑动移过去。`
      : `在画面上点一下，设置第 ${(selected ?? 0) + 1} 步要点的位置（不会操作设备）。`
  } else {
    hint = '圆点是点击、箭头是滑动，数字是第几步；拖动圆点调整位置。'
  }

  return (
    <div className="wk-flow-editor">
      <div className="wk-flow-head">
        <label className="wk-ffield wk-ffield-name">
          <span>名字</span>
          <input type="text" maxLength={MAX_NAME} value={flow.name} placeholder="如：出现龙换房间"
            onChange={event => update(current => ({ ...current, name: event.target.value }))} />
        </label>
        <label className="wk-fcheck" title="关掉后不会自动执行，还可以手动「运行一次」">
          <input type="checkbox" checked={flow.enabled}
            onChange={event => update(current => ({ ...current, enabled: event.target.checked }))} />
          启用自动执行
        </label>
      </div>

      <fieldset className="wk-fset">
        <legend>什么时候执行</legend>
        <div className="wk-frow">
          <select aria-label="触发条件" value={trigger.kind}
            onChange={event => setTrigger({ kind: event.target.value as WhackFlowTriggerKind })}>
            {TRIGGER_KINDS.map(kind => <option key={kind} value={kind}>{TRIGGER_KIND_LABELS[kind]}</option>)}
          </select>
          {trigger.kind !== 'manual' && (
            <>
              <span>置信度至少</span>
              <NumberField label={`置信度下限（${CONFIDENCE_RANGE[0]}–${CONFIDENCE_RANGE[1]}）`} value={trigger.confidence}
                format={value => value.toFixed(2)} parse={parseConfidence} onChange={confidence => setTrigger({ confidence })}
                min={CONFIDENCE_RANGE[0]} max={CONFIDENCE_RANGE[1]} step={0.05} className="wk-fnum wk-fnum-short" />
              <span>持续</span>
              <SecondsField label="持续多久才执行" ms={trigger.holdMs} range={HOLD_RANGE_MS}
                onChange={holdMs => setTrigger({ holdMs })} />
              <small>秒</small>
            </>
          )}
        </div>
        {trigger.kind !== 'manual' && (
          <ClassPicker label="哪些类别" classes={classes} chosen={trigger.classes}
            onChange={names => setTrigger({ classes: names })} />
        )}
        <p className="wk-hint">
          {trigger.kind === 'seen' && '点击进行中，看到所选类别中的任何一个（置信度够、持续够久）就执行。'}
          {trigger.kind === 'absent' && '点击进行中，所选类别一个都看不到（不选类别：看不到任何动物）持续够久就执行，比如卡在别的界面时。'}
          {trigger.kind === 'manual' && '不会自动执行，只在列表里点「运行一次」时执行。'}
        </p>
        <div className="wk-frow">
          <span>执行完后至少隔</span>
          <SecondsField label="冷却时间" ms={flow.cooldownMs} range={COOLDOWN_RANGE_MS}
            onChange={cooldownMs => update(current => ({ ...current, cooldownMs }))} />
          <small>秒才会再自动执行</small>
        </div>
        <label className="wk-fcheck">
          <input type="checkbox" checked={flow.leavesBoard}
            onChange={event => update(current => ({ ...current, leavesBoard: event.target.checked }))} />
          会离开当前场景（如换房间）
        </label>
        <p className="wk-hint">
          {flow.leavesBoard
            ? '开始执行时，场上还在的动物记为「流程离开了场景」（不确定，不计入统计）；回来后重新跟踪，那时已经在场的记为中途开始。'
            : '执行期间看不到的动物不当作消失：执行完还在就是同一只，不在了按出场时长判断。'}
        </p>
      </fieldset>

      <div className={`wk-flow-work${wide ? ' wk-flow-work-wide' : ''}`}>
        <div className="wk-flow-picture">
          <div className="wk-preview">
            {frame ? (
              <div className="wk-preview-frame">
                {broken ? (
                  <div className="wk-preview-placeholder">预览暂时连不上，马上重试…</div>
                ) : (
                  <>
                    <img
                      key={`${stream}-${attempt}`}
                      className="wk-preview-img wk-flow-img"
                      src={whackPreviewUrl(`flow-${stream}-${attempt}`)}
                      alt="设备实时画面，上面画着流程的点击和滑动位置"
                      draggable={false}
                      onError={() => setBroken(true)}
                    />
                    <FlowCanvas width={frame.width} height={frame.height} steps={flow.steps} selected={selected}
                      mode={recording ? 'record' : placing ? 'place' : 'edit'} busy={operating}
                      onSelect={index => select(index)}
                      onMove={(index, handle, point) => changeStep(index, step => moveHandle(step, handle, point), true)}
                      onPlace={(from, to, movedPx) => {
                        if (selected !== null) changeStep(selected, step => placeStep(step, from, to, movedPx), true)
                        setMode('edit')
                      }}
                      onGesture={(from, to, heldMs, movedPx) => {
                        if (full) return
                        void record(gestureStep(from, to, heldMs, movedPx), performance.now() - heldMs)
                      }} />
                  </>
                )}
              </div>
            ) : (
              <div className="wk-preview-empty">
                <p>{connected ? '还没有收到画面…' : '连接设备后，可以在画面上选点和录制；也可以直接在步骤里填位置（百分比）。'}</p>
              </div>
            )}
          </div>
          <div className="wk-flow-tools">
            <button type="button" className={`mg-btn mg-small ${recording ? 'mg-danger' : 'mg-secondary'}`}
              disabled={!recording && (blocked !== undefined || full)} title={recording ? undefined : blocked}
              onClick={toggleRecording}>
              {recording ? <Square size={13} /> : <Circle size={13} />}{recording ? '停止录制' : '录制'}
            </button>
            {recording && (
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={operating || full}
                title="在设备上按返回键，并记成一步" onClick={() => void record(blankStep('back'), performance.now())}>
                <Undo2 size={13} />按返回键
              </button>
            )}
            {operating && <LoaderCircle size={15} className="wk-spin" />}
            {placing && (
              <button type="button" className="mg-text-button" onClick={() => setMode('edit')}>取消选点</button>
            )}
          </div>
          <p className="wk-hint">{hint}</p>
          {misfit && (
            <p className="wk-note wk-note-bad">
              {`这个流程的点是在 ${flow.frameWidth}×${flow.frameHeight} 的画面上选的，`
                + `和现在的画面（${misfit.width}×${misfit.height}）比例不同；改了位置后按现在的画面保存，请把每一步的位置都检查一遍。`}
            </p>
          )}
        </div>

        <div className="wk-flow-steps">
          <div className="wk-flow-steps-head">
            <strong>步骤</strong>
            <small>{flow.steps.length > 0 ? `共 ${flow.steps.length} 步，从上到下依次执行` : '还没有步骤'}</small>
          </div>
          {flow.steps.length > 0 && (
            <ol className="wk-fsteps">
              {flow.steps.map((step, index) => (
                <StepItem key={index} step={step} index={index} count={flow.steps.length} open={selected === index}
                  classes={classes} canPick={frame !== null && !recording}
                  onToggle={() => select(selected === index ? null : index)}
                  onChange={(change, points) => changeStep(index, change, points)}
                  onMove={delta => moveStep(index, delta)}
                  onRemove={() => removeStep(index)}
                  onPick={() => { setSelected(index); setMode('place') }} />
              ))}
            </ol>
          )}
          <div className="wk-add-steps">
            <span><Plus size={13} />加一步{selected !== null ? `（在第 ${selected + 1} 步后）` : ''}</span>
            {STEP_KINDS.map(kind => (
              <button key={kind} type="button" className="mg-btn mg-small mg-secondary" disabled={full || recording}
                onClick={() => addStep(kind)}>
                {STEP_KIND_LABELS[kind]}
              </button>
            ))}
          </div>
          {full && <p className="wk-hint">最多 {MAX_STEPS} 步。</p>}
        </div>
      </div>

      <div className="mg-info">
        <Info size={14} />
        <p>
          {'执行期间不点地鼠；每一步做完才做下一步。「等类别」按参数里的置信度下限判断（特效类用特效的下限），'
            + '要连续看到（或看不到）0.2 秒才算。'}
        </p>
      </div>

      <div className="wk-buttons">
        {problem && <p className="mg-field-error wk-flow-problem">{problem}</p>}
        <button type="button" className="mg-btn mg-secondary" disabled={saving} onClick={onCancel}>
          <X size={15} />{isNew ? '不建了' : '放弃修改'}
        </button>
        <button type="button" className="mg-btn mg-primary" disabled={saving || problem !== null || recording}
          title={recording ? '先停止录制' : undefined} onClick={onSave}>
          {saving ? <LoaderCircle size={15} className="wk-spin" /> : <Save size={15} />}保存流程
        </button>
      </div>
    </div>
  )
}
