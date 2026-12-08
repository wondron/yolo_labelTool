import type {
  WhackFlowLogWire, WhackFlowOnTimeoutWire, WhackFlowRunWire, WhackFlowStepKindWire, WhackFlowStepWire,
  WhackFlowsBodyWire, WhackFlowsResponseWire, WhackFlowTriggerKindWire, WhackFlowTriggerWire, WhackFlowWire,
  WhackOperateRequestWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

/** 自动操作流程: a trigger, then a fixed series of operations on the device (backend app/services/whack/flows.py). */
export type WhackFlowTriggerKind = WhackFlowTriggerKindWire
export type WhackFlowStepKind = WhackFlowStepKindWire
export type WhackFlowOnTimeout = WhackFlowOnTimeoutWire
export type WhackFlowRunStatus = WhackFlowLogWire['status']

export const TRIGGER_KINDS: readonly WhackFlowTriggerKind[] = ['seen', 'absent', 'manual']
export const STEP_KINDS: readonly WhackFlowStepKind[] = ['tap', 'swipe', 'back', 'wait', 'wait_for']
const ON_TIMEOUT: readonly WhackFlowOnTimeout[] = ['next', 'stop']
const RUN_TRIGGERS = ['auto', 'manual'] as const
const RUN_STATES = ['waiting', 'running'] as const
const RUN_STATUSES: readonly WhackFlowRunStatus[] = ['done', 'cancelled', 'failed']

export const TRIGGER_KIND_LABELS: Record<WhackFlowTriggerKind, string> = {
  seen: '看到类别时',
  absent: '看不到类别时',
  manual: '只手动执行',
}

export const STEP_KIND_LABELS: Record<WhackFlowStepKind, string> = {
  tap: '点击',
  swipe: '滑动',
  back: '返回键',
  wait: '等待',
  wait_for: '等类别',
}

export const FLOW_STATUS_LABELS: Record<WhackFlowRunStatus, string> = {
  done: '完成',
  cancelled: '已停止',
  failed: '失败',
}

// What the backend accepts
export const MAX_FLOWS = 50
export const MAX_STEPS = 100
export const MAX_NAME = 40
export const MAX_NOTE = 60
export const CONFIDENCE_RANGE = [0.05, 0.99] as const
export const HOLD_RANGE_MS = [0, 600_000] as const
export const COOLDOWN_RANGE_MS = [0, 3_600_000] as const
/** What a step's ms means depends on its kind: tap held (0: the press_ms setting), swipe, wait, wait_for at most. */
export const STEP_MS: Record<WhackFlowStepKind, readonly [number, number]> = {
  tap: [0, 10_000],
  swipe: [50, 10_000],
  back: [0, 0],
  wait: [0, 600_000],
  wait_for: [100, 600_000],
}
const STEP_MS_DEFAULT: Record<WhackFlowStepKind, number> = { tap: 0, swipe: 300, back: 0, wait: 1000, wait_for: 5000 }
/** Recording: a pause at least this long between two operations becomes a wait step. */
const RECORDED_WAIT_MIN_MS = 200

export interface WhackPoint {
  x: number
  y: number
}

export interface WhackFlowTrigger {
  kind: WhackFlowTriggerKind
  classes: readonly string[]
  confidence: number
  holdMs: number
}

export interface WhackFlowStep {
  kind: WhackFlowStepKind
  /** tap, swipe: where (from), fractions of the frame */
  x: number
  y: number
  /** swipe: to */
  x2: number
  y2: number
  ms: number
  /** wait_for: which classes; gone: until none shows (else until one does) */
  classes: readonly string[]
  gone: boolean
  onTimeout: WhackFlowOnTimeout
  note: string
}

export interface WhackFlow {
  id: string
  name: string
  /** Off: never by its trigger, still by hand. */
  enabled: boolean
  trigger: WhackFlowTrigger
  steps: readonly WhackFlowStep[]
  cooldownMs: number
  /** It switches rooms or the like: the animals on the board are settled as left when it starts. */
  leavesBoard: boolean
  /** The frame its points were picked on; null: not checked. */
  frameWidth: number | null
  frameHeight: number | null
}

/** The flow ordered or running. */
export interface WhackFlowRun {
  flowId: string
  name: string
  trigger: 'auto' | 'manual'
  /** waiting: for the tap under way */
  status: 'waiting' | 'running'
  leavesBoard: boolean
  /** From 0. */
  step: number
  steps: number
  stepKind: WhackFlowStepKind
  stepNote: string | null
  elapsedS: number
  cancelling: boolean
}

/** A flow run lately. */
export interface WhackFlowLog {
  flowId: string
  name: string
  trigger: 'auto' | 'manual'
  status: WhackFlowRunStatus
  error: string | null
  startedAt: string
  elapsedS: number
  stepsDone: number
  steps: number
}

// --- reading ---

function asFraction(value: unknown): number | null {
  const number = asFiniteNumber(value)
  return number !== null && number >= 0 && number <= 1 ? number : null
}

function asNames(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  const names: string[] = []
  for (const entry of value) {
    const name = asText(entry)
    if (name === null) return null
    names.push(name)
  }
  return names
}

function toTrigger(value: unknown): WhackFlowTrigger | null {
  const body = untrusted<WhackFlowTriggerWire>(value)
  const kind = asOneOf(body?.kind, TRIGGER_KINDS)
  const classes = asNames(body?.classes)
  const confidence = asFiniteNumber(body?.confidence)
  const holdMs = asCount(body?.hold_ms)
  if (!kind || !classes || confidence === null || holdMs === null) return null
  return { kind, classes, confidence, holdMs }
}

function toStep(value: unknown): WhackFlowStep | null {
  const body = untrusted<WhackFlowStepWire>(value)
  const kind = asOneOf(body?.kind, STEP_KINDS)
  const x = asFraction(body?.x)
  const y = asFraction(body?.y)
  const x2 = asFraction(body?.x2)
  const y2 = asFraction(body?.y2)
  const ms = asCount(body?.ms)
  const classes = asNames(body?.classes)
  const onTimeout = asOneOf(body?.on_timeout, ON_TIMEOUT)
  if (!body || !kind || x === null || y === null || x2 === null || y2 === null || ms === null || !classes || !onTimeout) {
    return null
  }
  return {
    kind, x, y, x2, y2, ms, classes, onTimeout,
    gone: body.gone === true,
    note: typeof body.note === 'string' ? body.note : '',
  }
}

export function toWhackFlow(value: unknown): WhackFlow | null {
  const body = untrusted<WhackFlowWire>(value)
  const id = asText(body?.id)
  const name = asText(body?.name)
  const trigger = toTrigger(body?.trigger)
  const cooldownMs = asCount(body?.cooldown_ms)
  if (!body || !id || !name || !trigger || cooldownMs === null || !Array.isArray(body.steps)) return null
  const steps: WhackFlowStep[] = []
  for (const entry of body.steps) {
    const step = toStep(entry)
    if (!step) return null
    steps.push(step)
  }
  const frameWidth = asCount(body.frame_width)
  const frameHeight = asCount(body.frame_height)
  const framed = frameWidth !== null && frameHeight !== null && frameWidth > 0 && frameHeight > 0
  return {
    id, name, trigger, steps, cooldownMs,
    enabled: body.enabled !== false,
    leavesBoard: body.leaves_board !== false,
    frameWidth: framed ? frameWidth : null,
    frameHeight: framed ? frameHeight : null,
  }
}

/** GET and PUT /api/whack/flows */
export function toWhackFlows(value: unknown): WhackFlow[] | null {
  const body = untrusted<WhackFlowsResponseWire>(value)
  if (!body || !Array.isArray(body.flows)) return null
  const flows: WhackFlow[] = []
  for (const entry of body.flows) {
    const flow = toWhackFlow(entry)
    if (!flow) return null
    flows.push(flow)
  }
  return flows
}

export function toFlowRun(value: unknown): WhackFlowRun | null {
  const body = untrusted<WhackFlowRunWire>(value)
  const flowId = asText(body?.flow_id)
  const name = asText(body?.name)
  const trigger = asOneOf(body?.trigger, RUN_TRIGGERS)
  const status = asOneOf(body?.status, RUN_STATES)
  const step = asCount(body?.step)
  const steps = asCount(body?.steps)
  const stepKind = asOneOf(body?.step_kind, STEP_KINDS)
  const elapsedS = asFiniteNumber(body?.elapsed_s)
  if (!body || !flowId || !name || !trigger || !status || step === null || steps === null || !stepKind || elapsedS === null) {
    return null
  }
  return {
    flowId, name, trigger, status, step, steps, stepKind, elapsedS,
    leavesBoard: body.leaves_board === true,
    stepNote: asText(body.step_note),
    cancelling: body.cancelling === true,
  }
}

export function toFlowLog(value: unknown): WhackFlowLog | null {
  const body = untrusted<WhackFlowLogWire>(value)
  const flowId = asText(body?.flow_id)
  const name = asText(body?.name)
  const trigger = asOneOf(body?.trigger, RUN_TRIGGERS)
  const status = asOneOf(body?.status, RUN_STATUSES)
  const startedAt = asText(body?.started_at)
  const elapsedS = asFiniteNumber(body?.elapsed_s)
  const stepsDone = asCount(body?.steps_done)
  const steps = asCount(body?.steps)
  if (!body || !flowId || !name || !trigger || !status || !startedAt || elapsedS === null || stepsDone === null
    || steps === null) {
    return null
  }
  return { flowId, name, trigger, status, startedAt, elapsedS, stepsDone, steps, error: asText(body.error) }
}

// --- writing ---

function toStepWire(step: WhackFlowStep): WhackFlowStepWire {
  return {
    kind: step.kind, x: step.x, y: step.y, x2: step.x2, y2: step.y2, ms: step.ms, classes: [...step.classes],
    gone: step.gone, on_timeout: step.onTimeout, note: step.note.trim(),
  }
}

function toFlowWire(flow: WhackFlow): WhackFlowWire {
  return {
    id: flow.id,
    name: flow.name.trim(),
    enabled: flow.enabled,
    trigger: {
      kind: flow.trigger.kind, classes: [...flow.trigger.classes], confidence: flow.trigger.confidence,
      hold_ms: flow.trigger.holdMs,
    },
    steps: flow.steps.map(toStepWire),
    cooldown_ms: flow.cooldownMs,
    leaves_board: flow.leavesBoard,
    frame_width: flow.frameWidth,
    frame_height: flow.frameHeight,
  }
}

export function toFlowsBody(flows: readonly WhackFlow[]): WhackFlowsBodyWire {
  return { flows: flows.map(toFlowWire) }
}

/** One tap, swipe or back key, done on the device at once (recording). */
export function toOperateBody(step: WhackFlowStep): WhackOperateRequestWire {
  if (step.kind === 'back') return { kind: 'back' }
  if (step.kind === 'tap') return { kind: 'tap', x: step.x, y: step.y, ms: step.ms }
  if (step.kind === 'swipe') return { kind: 'swipe', x: step.x, y: step.y, x2: step.x2, y2: step.y2, ms: step.ms }
  throw new Error(`「${STEP_KIND_LABELS[step.kind]}」不能直接在设备上做`)
}

// --- building and checking ---

export function newFlowId(): string {
  const random = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID().replace(/-/g, '')
    : Math.random().toString(36).slice(2) + Date.now().toString(36)
  return `f${random.slice(0, 16)}`
}

export function blankStep(kind: WhackFlowStepKind, at: WhackPoint = { x: 0.5, y: 0.5 }): WhackFlowStep {
  const to = kind === 'swipe' ? { x2: at.x, y2: Math.max(0, at.y - 0.3) } : { x2: at.x, y2: at.y }
  return { kind, x: at.x, y: at.y, ...to, ms: STEP_MS_DEFAULT[kind], classes: [], gone: false, onTimeout: 'next', note: '' }
}

/** A step turned into another kind: where it was and its note stay, the rest starts over. */
export function changeStepKind(step: WhackFlowStep, kind: WhackFlowStepKind): WhackFlowStep {
  if (step.kind === kind) return step
  return { ...blankStep(kind, { x: step.x, y: step.y }), note: step.note }
}

export function blankFlow(): WhackFlow {
  return {
    id: newFlowId(), name: '新流程', enabled: true,
    trigger: { kind: 'seen', classes: [], confidence: 0.5, holdMs: 500 },
    steps: [], cooldownMs: 10_000, leavesBoard: true, frameWidth: null, frameHeight: null,
  }
}

/** Seconds as people type them: 1.5 for 1500 ms. */
export function secondsText(ms: number): string {
  return String(Math.round(ms / 10) / 100)
}

/** Typed seconds → ms within [low, high] ms; null when it is not a number in range. */
export function parseSeconds(text: string, [low, high]: readonly [number, number]): number | null {
  const trimmed = text.trim()
  if (trimmed === '') return null
  const seconds = Number(trimmed)
  if (!Number.isFinite(seconds)) return null
  const ms = Math.round(seconds * 1000)
  return ms >= low && ms <= high ? ms : null
}

function percentText(fraction: number): string {
  return `${Math.round(fraction * 100)}%`
}

function namesText(names: readonly string[]): string {
  return names.map(name => `「${name}」`).join('')
}

export function triggerSummary(trigger: WhackFlowTrigger): string {
  const hold = `持续 ${secondsText(trigger.holdMs)} 秒`
  if (trigger.kind === 'manual') return '只手动执行'
  if (trigger.kind === 'seen') return `看到${namesText(trigger.classes) || '（未选类别）'}之一${hold}`
  return trigger.classes.length > 0 ? `${namesText(trigger.classes)}都看不到${hold}` : `看不到任何动物${hold}`
}

export function stepSummary(step: WhackFlowStep): string {
  const seconds = secondsText(step.ms)
  switch (step.kind) {
    case 'tap':
      return `点击 (${percentText(step.x)}, ${percentText(step.y)})${step.ms > 0 ? `，按住 ${seconds} 秒` : ''}`
    case 'swipe':
      return `滑动 (${percentText(step.x)}, ${percentText(step.y)}) → (${percentText(step.x2)}, ${percentText(step.y2)})，${seconds} 秒`
    case 'back':
      return '按返回键'
    case 'wait':
      return `等待 ${seconds} 秒`
    case 'wait_for':
      return `等${namesText(step.classes) || '（未选类别）'}${step.gone ? '都消失' : '之一出现'}，最多 ${seconds} 秒`
        + (step.onTimeout === 'stop' ? '，等不到就停止流程' : '')
  }
}

/** What keeps the flow from being saved, as the backend would say it; null: nothing. */
export function flowProblem(flow: WhackFlow): string | null {
  const name = flow.name.trim()
  if (!name) return '流程要有名字'
  if (name.length > MAX_NAME) return `名字最多 ${MAX_NAME} 个字`
  if (flow.trigger.kind === 'seen' && flow.trigger.classes.length === 0) return '「看到类别时」要选至少一个类别'
  if (flow.steps.length === 0) return '至少要有一步'
  if (flow.steps.length > MAX_STEPS) return `最多 ${MAX_STEPS} 步`
  for (const [index, step] of flow.steps.entries()) {
    const [low, high] = STEP_MS[step.kind]
    if (step.kind !== 'back' && (step.ms < low || step.ms > high)) {
      return `第 ${index + 1} 步的时长要在 ${secondsText(low)}–${secondsText(high)} 秒之间`
    }
    if (step.kind === 'wait_for' && step.classes.length === 0) return `第 ${index + 1} 步要选等哪些类别`
    if (step.note.trim().length > MAX_NOTE) return `第 ${index + 1} 步的备注最多 ${MAX_NOTE} 个字`
  }
  return null
}

export function flowHasPoints(flow: Pick<WhackFlow, 'steps'>): boolean {
  return flow.steps.some(step => step.kind === 'tap' || step.kind === 'swipe')
}

/** The flow's points land where they were picked on a frame of this size (same aspect, 3% either way). */
export function flowFits(flow: Pick<WhackFlow, 'frameWidth' | 'frameHeight'>, frame: { width: number; height: number }): boolean {
  if (flow.frameWidth === null || flow.frameHeight === null) return true
  if (frame.width <= 0 || frame.height <= 0) return false
  const ours = flow.frameWidth / flow.frameHeight
  return Math.abs(frame.width / frame.height - ours) <= 0.03 * ours
}

/** Recording: the step done after a pause of sinceMs, with the pause before it as a wait (rounded to 0.1 s). */
export function recordedSteps(steps: readonly WhackFlowStep[], step: WhackFlowStep, sinceMs: number | null): WhackFlowStep[] {
  const next = [...steps]
  if (sinceMs !== null && sinceMs >= RECORDED_WAIT_MIN_MS && steps.length > 0) {
    next.push({ ...blankStep('wait'), ms: Math.min(STEP_MS.wait[1], Math.round(sinceMs / 100) * 100) })
  }
  next.push(step)
  return next
}

export function flowRunText(run: WhackFlowRun): string {
  if (run.cancelling) return `正在停止流程「${run.name}」…`
  if (run.status === 'waiting') return `流程「${run.name}」等正在进行的那次点击做完就开始`
  const note = run.stepNote ? `（${run.stepNote}）` : ''
  return `正在执行流程「${run.name}」：第 ${run.step + 1}/${run.steps} 步 ${STEP_KIND_LABELS[run.stepKind]}${note}，`
    + `已用 ${run.elapsedS.toFixed(1)} 秒`
}
