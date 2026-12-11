import type {
  WhackFlowComparisonWire, WhackFlowConditionKindWire, WhackFlowConditionWire, WhackFlowLogWire,
  WhackFlowOnTimeoutWire, WhackFlowRunWire, WhackFlowStepKindWire, WhackFlowStepWire, WhackFlowsBodyWire,
  WhackFlowsResponseWire, WhackFlowTriggerWire, WhackFlowWire, WhackOperateRequestWire, WhackTriggerStateWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'
import { WHACK_STAKES, stakeText } from './stake'

/**
 * 动作和触发条件（后端 app/services/whack/flows.py；接口里动作叫 flow）。动作是设备上的一串固定操作，可以
 * 手动执行（页面上的按钮，或摆在实时画面上的快捷按钮）；触发条件绑定一个动作，它的条件全部满足并持续够久时
 * 自动执行那个动作。
 */
export type WhackConditionKind = WhackFlowConditionKindWire
export type WhackComparison = WhackFlowComparisonWire
export type WhackFlowStepKind = WhackFlowStepKindWire
export type WhackFlowOnTimeout = WhackFlowOnTimeoutWire
export type WhackFlowRunStatus = WhackFlowLogWire['status']

export const CONDITION_KINDS: readonly WhackConditionKind[] = [
  'seen', 'absent', 'players', 'alone', 'player_stake', 'stake', 'balance',
]
export const COMPARISONS: readonly WhackComparison[] = ['gte', 'lte', 'eq', 'ne']
export const STEP_KINDS: readonly WhackFlowStepKind[] = ['tap', 'swipe', 'back', 'wait', 'wait_for']
const ON_TIMEOUT: readonly WhackFlowOnTimeout[] = ['next', 'stop']
const RUN_TRIGGERS = ['auto', 'manual'] as const
const RUN_STATES = ['waiting', 'running'] as const
const RUN_STATUSES: readonly WhackFlowRunStatus[] = ['done', 'cancelled', 'failed']

export const CONDITION_KIND_LABELS: Record<WhackConditionKind, string> = {
  seen: '看到类别',
  absent: '看不到类别',
  players: '桌上有别的玩家',
  alone: '桌上只有自己',
  player_stake: '别的玩家的倍率',
  stake: '自己的倍率',
  balance: '自己的余额',
}

export const COMPARISON_LABELS: Record<WhackComparison, string> = { gte: '至少', lte: '至多', eq: '等于', ne: '不等于' }

/** 看模型找到的东西的条件。 */
export function isClassCondition(kind: WhackConditionKind): kind is 'seen' | 'absent' {
  return kind === 'seen' || kind === 'absent'
}

/** 拿一个数和 value 比较的条件。 */
export function isNumberCondition(kind: WhackConditionKind): kind is 'player_stake' | 'stake' | 'balance' {
  return kind === 'player_stake' || kind === 'stake' || kind === 'balance'
}

/** 读游戏自己的控件（倍率、余额、别的玩家）的条件：控件被奖励挡住时看不出来。 */
export function readsTable(kind: WhackConditionKind): boolean {
  return !isClassCondition(kind)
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
export const MAX_TRIGGERS = 100
export const MAX_CONDITIONS = 8
export const MAX_BALANCE = 1_000_000_000_000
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

/** 触发条件里的一个条件；某一种用不到的字段保持默认值。 */
export interface WhackCondition {
  kind: WhackConditionKind
  /** seen、absent：哪些类别（absent 不选：任何动物） */
  classes: readonly string[]
  confidence: number
  /** player_stake、stake、balance：怎么比 */
  op: WhackComparison
  /** player_stake、stake：游戏里的一档倍率；balance：金币 */
  value: number
}

/** 什么时候自动执行一个动作：条件全部满足并持续 holdMs。 */
export interface WhackTrigger {
  id: string
  /** 它执行的动作 */
  flowId: string
  /** 关掉：它不再启动动作 */
  enabled: boolean
  conditions: readonly WhackCondition[]
  holdMs: number
  /** 动作执行完之后（手动执行的也算），这么久内它不再启动那个动作 */
  cooldownMs: number
  /** 条件一直满足时只执行一次：执行过以后，要等条件不满足（持续 holdMs）之后再满足才再执行 */
  once: boolean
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

/** 一个动作。 */
export interface WhackFlow {
  id: string
  name: string
  steps: readonly WhackFlowStep[]
  /** It switches rooms or the like: the animals on the board are settled as left when it starts. */
  leavesBoard: boolean
  /** The frame its points were picked on; null: not checked. */
  frameWidth: number | null
  frameHeight: number | null
  /** 实时画面上它的快捷按钮摆在哪里（画面的比例）；null：不放 */
  button: WhackPoint | null
}

/** 全部动作和触发条件（GET / PUT /api/whack/flows）；触发条件的顺序就是同时到期时的先后。 */
export interface WhackFlowBook {
  flows: readonly WhackFlow[]
  triggers: readonly WhackTrigger[]
}

/** The flow ordered or running. */
export interface WhackFlowRun {
  flowId: string
  name: string
  trigger: 'auto' | 'manual'
  /** auto：启动它的触发条件 */
  triggerId: string | null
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
  /** auto：启动它的触发条件 */
  triggerId: string | null
  status: WhackFlowRunStatus
  error: string | null
  startedAt: string
  elapsedS: number
  stepsDone: number
  steps: number
}

/** 一个触发条件现在的情况（状态里的 triggers）。 */
export interface WhackTriggerState {
  id: string
  /** 最新一帧上条件满不满足（不看持续多久、启用没有）；null：看不出来，或没有连接 */
  holds: boolean | null
  /** 冷却还剩几秒；0：不在冷却 */
  restS: number
  /** 只执行一次的已经执行过，在等条件变化 */
  spent: boolean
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

function toCondition(value: unknown): WhackCondition | null {
  const body = untrusted<WhackFlowConditionWire>(value)
  const kind = asOneOf(body?.kind, CONDITION_KINDS)
  const classes = asNames(body?.classes)
  const confidence = asFiniteNumber(body?.confidence)
  const op = asOneOf(body?.op, COMPARISONS)
  const amount = asCount(body?.value)
  if (!kind || !classes || confidence === null || !op || amount === null) return null
  return { kind, classes, confidence, op, value: amount }
}

export function toWhackTrigger(value: unknown): WhackTrigger | null {
  const body = untrusted<WhackFlowTriggerWire>(value)
  const id = asText(body?.id)
  const flowId = asText(body?.flow_id)
  const holdMs = asCount(body?.hold_ms)
  const cooldownMs = asCount(body?.cooldown_ms)
  if (!body || !id || !flowId || holdMs === null || cooldownMs === null || !Array.isArray(body.conditions)) return null
  const conditions: WhackCondition[] = []
  for (const entry of body.conditions) {
    const condition = toCondition(entry)
    if (!condition) return null
    conditions.push(condition)
  }
  return { id, flowId, conditions, holdMs, cooldownMs, enabled: body.enabled !== false, once: body.once === true }
}

export function toTriggerState(value: unknown): WhackTriggerState | null {
  const body = untrusted<WhackTriggerStateWire>(value)
  const id = asText(body?.id)
  const restS = asFiniteNumber(body?.rest_s)
  if (!body || !id || restS === null) return null
  return {
    id, restS: Math.max(0, restS), holds: typeof body.holds === 'boolean' ? body.holds : null,
    spent: body.spent === true,
  }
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
  if (!body || !id || !name || !Array.isArray(body.steps)) return null
  const steps: WhackFlowStep[] = []
  for (const entry of body.steps) {
    const step = toStep(entry)
    if (!step) return null
    steps.push(step)
  }
  const frameWidth = asCount(body.frame_width)
  const frameHeight = asCount(body.frame_height)
  const framed = frameWidth !== null && frameHeight !== null && frameWidth > 0 && frameHeight > 0
  const place = untrusted<WhackPoint>(body.button)
  const x = asFraction(place?.x)
  const y = asFraction(place?.y)
  return {
    id, name, steps,
    leavesBoard: body.leaves_board !== false,
    frameWidth: framed ? frameWidth : null,
    frameHeight: framed ? frameHeight : null,
    button: x !== null && y !== null ? { x, y } : null,
  }
}

/** GET and PUT /api/whack/flows */
export function toWhackFlows(value: unknown): WhackFlowBook | null {
  const body = untrusted<WhackFlowsResponseWire>(value)
  if (!body || !Array.isArray(body.flows) || !Array.isArray(body.triggers)) return null
  const flows: WhackFlow[] = []
  for (const entry of body.flows) {
    const flow = toWhackFlow(entry)
    if (!flow) return null
    flows.push(flow)
  }
  const triggers: WhackTrigger[] = []
  for (const entry of body.triggers) {
    const trigger = toWhackTrigger(entry)
    if (!trigger) return null
    triggers.push(trigger)
  }
  return { flows, triggers }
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
    triggerId: asText(body.trigger_id),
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
  return {
    flowId, name, trigger, status, startedAt, elapsedS, stepsDone, steps, error: asText(body.error),
    triggerId: asText(body.trigger_id),
  }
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
    steps: flow.steps.map(toStepWire),
    leaves_board: flow.leavesBoard,
    frame_width: flow.frameWidth,
    frame_height: flow.frameHeight,
    button: flow.button ? { x: flow.button.x, y: flow.button.y } : null,
  }
}

function toTriggerWire(trigger: WhackTrigger): WhackFlowTriggerWire {
  return {
    id: trigger.id,
    flow_id: trigger.flowId,
    enabled: trigger.enabled,
    conditions: trigger.conditions.map(condition => ({
      kind: condition.kind, classes: [...condition.classes], confidence: condition.confidence, op: condition.op,
      value: condition.value,
    })),
    hold_ms: trigger.holdMs,
    cooldown_ms: trigger.cooldownMs,
    once: trigger.once,
  }
}

export function toFlowsBody(book: WhackFlowBook): WhackFlowsBodyWire {
  return { flows: book.flows.map(toFlowWire), triggers: book.triggers.map(toTriggerWire) }
}

/** One tap, swipe or back key, done on the device at once (recording). */
export function toOperateBody(step: WhackFlowStep): WhackOperateRequestWire {
  if (step.kind === 'back') return { kind: 'back' }
  if (step.kind === 'tap') return { kind: 'tap', x: step.x, y: step.y, ms: step.ms }
  if (step.kind === 'swipe') return { kind: 'swipe', x: step.x, y: step.y, x2: step.x2, y2: step.y2, ms: step.ms }
  throw new Error(`「${STEP_KIND_LABELS[step.kind]}」不能直接在设备上做`)
}

// --- building and checking ---

function randomId(prefix: string): string {
  const random = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID().replace(/-/g, '')
    : Math.random().toString(36).slice(2) + Date.now().toString(36)
  return `${prefix}${random.slice(0, 16)}`
}

export function newFlowId(): string {
  return randomId('f')
}

export function newTriggerId(): string {
  return randomId('t')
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

/** 新动作默认接着计数（不勾「重新计数」）：多数动作只是点一下游戏里的控件，比如倍率的箭头；换房间这类自己勾上。 */
export function blankFlow(): WhackFlow {
  return {
    id: newFlowId(), name: '新动作', steps: [], leavesBoard: false, frameWidth: null, frameHeight: null, button: null,
  }
}

/** 新加的余额条件先写这个数：0 的话「至少 0」总是成立，忘了改就会一直触发。 */
const BALANCE_START = 1_000_000

export function blankCondition(kind: WhackConditionKind): WhackCondition {
  const value = kind === 'balance' ? BALANCE_START : isNumberCondition(kind) ? WHACK_STAKES[0] : 0
  return { kind, classes: [], confidence: 0.5, op: 'gte', value }
}

/** 换成另一种条件：两种都用的字段（类别和置信度，或怎么比）留着，其余重新开始。 */
export function changeConditionKind(condition: WhackCondition, kind: WhackConditionKind): WhackCondition {
  if (condition.kind === kind) return condition
  const next = blankCondition(kind)
  if (isClassCondition(kind) && isClassCondition(condition.kind)) {
    return { ...next, classes: condition.classes, confidence: condition.confidence }
  }
  if (isNumberCondition(kind) && isNumberCondition(condition.kind)) {
    // 倍率换成倍率：档位也留着；和余额之间换：数不是一回事
    const same = kind !== 'balance' && condition.kind !== 'balance'
    return { ...next, op: condition.op, value: same ? condition.value : next.value }
  }
  return next
}

/** 一个新的触发条件，绑定这个动作。 */
export function blankTrigger(flowId: string): WhackTrigger {
  return {
    id: newTriggerId(), flowId, enabled: true, conditions: [blankCondition('seen')], holdMs: 500, cooldownMs: 10_000,
    once: false,
  }
}

/** 绑定这个动作的触发条件。 */
export function triggersOf(triggers: readonly WhackTrigger[], flowId: string): WhackTrigger[] {
  return triggers.filter(trigger => trigger.flowId === flowId)
}

/** 去掉一个动作，连同绑定它的触发条件（没有动作的触发条件存不了）。 */
export function withoutFlow(book: WhackFlowBook, flowId: string): WhackFlowBook {
  return {
    flows: book.flows.filter(flow => flow.id !== flowId),
    triggers: book.triggers.filter(trigger => trigger.flowId !== flowId),
  }
}

function clampFraction(value: number, low: number, high: number): number {
  return Math.round(Math.min(high, Math.max(low, value)) * 10_000) / 10_000
}

/** 两个快捷按钮的位置离得这么近（画面的比例）就算叠在一起了。 */
const BUTTON_CLOSE = 0.04
/** 快捷按钮离它要点的地方这么远（画面高的比例）：挨着，但不盖住。 */
const BUTTON_AWAY = 0.1

/**
 * 一个动作的快捷按钮刚放到画面上时的位置：挨着它第一下点的地方（在下面；太靠下就在上面），没有点击的动作放在
 * 画面下方中间；和已有的按钮（taken）叠在一起时往上挪。
 */
export function buttonHome(flow: Pick<WhackFlow, 'steps'>, taken: readonly WhackPoint[] = []): WhackPoint {
  const first = flow.steps.find(step => step.kind === 'tap' || step.kind === 'swipe')
  const place = first
    ? { x: clampFraction(first.x, 0.06, 0.94), y: clampFraction(first.y + (first.y < 0.82 ? BUTTON_AWAY : -BUTTON_AWAY), 0.05, 0.95) }
    : { x: 0.5, y: 0.9 }
  const crowded = (point: WhackPoint) => taken.some(other =>
    Math.abs(other.x - point.x) < BUTTON_CLOSE * 2 && Math.abs(other.y - point.y) < BUTTON_CLOSE)
  for (let tries = 0; tries < 12 && crowded(place); tries += 1) {
    const up = place.y - BUTTON_CLOSE * 2
    place.y = clampFraction(up < 0.05 ? 0.95 : up, 0.05, 0.95)  // 到顶了：从底下接着找
  }
  return place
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

export function conditionSummary(condition: WhackCondition): string {
  const names = namesText(condition.classes)
  const several = condition.classes.length > 1
  switch (condition.kind) {
    case 'seen':
      return `看到${names || '（未选类别）'}${several ? '之一' : ''}`
    case 'absent':
      return condition.classes.length === 0 ? '看不到任何动物' : several ? `${names}都看不到` : `看不到${names}`
    case 'players':
      return '桌上有别的玩家'
    case 'alone':
      return '桌上只有自己'
    case 'player_stake':
      return `有别的玩家的倍率${COMPARISON_LABELS[condition.op]} ${stakeText(condition.value)}`
    case 'stake':
      return `自己的倍率${COMPARISON_LABELS[condition.op]} ${stakeText(condition.value)}`
    case 'balance':
      return `余额${COMPARISON_LABELS[condition.op]} ${stakeText(condition.value)}`
  }
}

/** 什么时候执行，一句话：条件用「且」连起来，加上要持续多久。 */
export function triggerSummary(trigger: Pick<WhackTrigger, 'conditions' | 'holdMs'>): string {
  const conditions = trigger.conditions.map(conditionSummary).join(' 且 ') || '（没有条件）'
  return trigger.holdMs > 0 ? `${conditions}，持续 ${secondsText(trigger.holdMs)} 秒` : conditions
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
        + (step.onTimeout === 'stop' ? '，等不到就停止动作' : '')
  }
}

/** What keeps the flow from being saved, as the backend would say it; null: nothing. */
export function flowProblem(flow: WhackFlow): string | null {
  const name = flow.name.trim()
  if (!name) return '动作要有名字'
  if (name.length > MAX_NAME) return `名字最多 ${MAX_NAME} 个字`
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

/** 这个触发条件为什么存不了（和后端的说法一致）；null：可以存。flows：有哪些动作可以绑定。 */
export function triggerProblem(trigger: WhackTrigger, flows: readonly Pick<WhackFlow, 'id'>[]): string | null {
  if (!flows.some(flow => flow.id === trigger.flowId)) return '要选一个动作'
  if (trigger.conditions.length === 0) return '至少要有一个条件'
  if (trigger.conditions.length > MAX_CONDITIONS) return `最多 ${MAX_CONDITIONS} 个条件`
  for (const [index, condition] of trigger.conditions.entries()) {
    const which = trigger.conditions.length > 1 ? `第 ${index + 1} 个条件` : '条件'
    if (condition.kind === 'seen' && condition.classes.length === 0) return `${which}：「看到类别」要选至少一个类别`
    if (condition.kind === 'balance') {
      if (!Number.isInteger(condition.value) || condition.value < 0 || condition.value > MAX_BALANCE) {
        return `${which}的余额要是 0 以上的整数`
      }
    } else if (isNumberCondition(condition.kind) && !WHACK_STAKES.includes(condition.value)) {
      return `${which}要选一档倍率`
    }
  }
  return null
}

export type TriggerTone = 'holds' | 'not' | 'unsure' | 'rest'

/**
 * 一个触发条件现在怎么样，给列表里那一行看；null：没什么可说的（没有连接）。条件成不成立是最新一帧上的，
 * 不看它启用没有：还没打开的也能先看看对不对。
 */
export function triggerStateText(state: WhackTriggerState | null | undefined, connected: boolean): { tone: TriggerTone; text: string } | null {
  if (!connected || !state) return null
  const rest = state.restS > 0 ? `，冷却还剩 ${Math.ceil(state.restS)} 秒` : ''
  // 只执行一次的、已经执行过的：条件满足也不会执行，等条件变化
  const spent = state.spent ? '，已执行过一次' : ''
  if (state.holds === null) return { tone: 'unsure', text: `现在看不出来${spent}${rest}` }
  if (!state.holds) return { tone: 'not', text: `现在不满足${spent}${rest}` }
  return { tone: state.restS > 0 || state.spent ? 'rest' : 'holds', text: `现在满足${spent}${rest}` }
}

/** 只执行一次的：条件不满足至少要这么久才算变了（漏一两帧不算，同后端的 GAP_S）。 */
export const ONCE_MIN_CHANGE_MS = 300

/** 只执行一次的触发条件执行过以后，条件要不满足多久才算变了：和满足要持续的一样久，至少 ONCE_MIN_CHANGE_MS。 */
export function onceChangeMs(holdMs: number): number {
  return Math.max(holdMs, ONCE_MIN_CHANGE_MS)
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
  if (run.cancelling) return `正在停止动作「${run.name}」…`
  if (run.status === 'waiting') return `动作「${run.name}」等正在进行的那次点击做完就开始`
  const note = run.stepNote ? `（${run.stepNote}）` : ''
  return `正在执行动作「${run.name}」：第 ${run.step + 1}/${run.steps} 步 ${STEP_KIND_LABELS[run.stepKind]}${note}，`
    + `已用 ${run.elapsedS.toFixed(1)} 秒`
}
