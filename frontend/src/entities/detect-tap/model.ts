import type {
  DetectTapDefaultsWire, DetectTapDetectionWire, DetectTapDeviceWire, DetectTapJobResponseWire, DetectTapJobStatusWire,
  DetectTapJobWire, DetectTapLastTapWire, DetectTapModeWire, DetectTapPreviewRequestWire, DetectTapPreviewResponseWire,
  DetectTapPreviewWire, DetectTapRunRequestWire, DetectTapStatusWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

export type DetectTapStatus = DetectTapJobStatusWire
export type DetectTapMode = DetectTapModeWire
export type DetectTapModelSource = 'default' | 'custom'

export interface DetectTapDefaults {
  modelSource: 'default'
  modelName: string
  /** Repo-relative default ONNX; never render as a drive letter in the UI. */
  modelPath: string
  confidence: number
  tapIntervalMs: number
  maxTaps: number
  mode: 'rescan'
  confidenceMin: number
  confidenceMax: number
  tapIntervalMsMin: number
  tapIntervalMsMax: number
  maxTapsMin: number
  maxTapsMax: number
}

export interface DetectTapDevice {
  adbAvailable: boolean
  connected: boolean
  serial: string | null
  transport: 'usb' | 'tcp' | 'none'
  state: string
  product: string | null
  model: string | null
  wmSizeWidth: number | null
  wmSizeHeight: number | null
  wmDensity: number | null
  captureWidth: number | null
  captureHeight: number | null
}

export interface DetectTapDetection {
  classId: number
  className: string
  confidence: number
  x1: number
  y1: number
  x2: number
  y2: number
  centerX: number
  centerY: number
  tapX: number
  tapY: number
  selected: boolean
}

export interface DetectTapPreview {
  id: string
  createdAt: string
  imageUrl: string
  mediaType: string
  captureWidth: number
  captureHeight: number
  wmSizeWidth: number
  wmSizeHeight: number
  scaleX: number
  scaleY: number
  modelSource: DetectTapModelSource
  modelName: string
  confidence: number
  detections: readonly DetectTapDetection[]
}

export interface DetectTapLastTap {
  classId: number
  className: string
  tapX: number
  tapY: number
  confidence: number
}

export interface DetectTapJob {
  id: string
  status: DetectTapStatus
  mode: DetectTapMode
  classIds: readonly number[]
  classNames: readonly string[]
  confidence: number
  tapIntervalMs: number
  maxTaps: number
  tapsDone: number
  currentStep: string
  lastTap: DetectTapLastTap | null
  modelSource: DetectTapModelSource
  modelName: string
  previewId: string | null
  deviceSerial: string | null
  error: string | null
  logTail: readonly string[]
  logLineCount: number
  logTruncated: boolean
  startedAt: string | null
  finishedAt: string | null
}

export interface DetectTapState {
  defaults: DetectTapDefaults
  device: DetectTapDevice
  preview: DetectTapPreview | null
  job: DetectTapJob | null
  logLines: readonly string[]
  logTruncated: boolean
}

export interface DetectTapPreviewParams {
  confidence?: number
  modelPath?: string | null
  classIds?: readonly number[]
}

export interface DetectTapRunParams {
  classIds: readonly number[]
  confidence?: number
  modelPath?: string | null
  tapIntervalMs?: number
  maxTaps?: number
  mode?: DetectTapMode
  previewId?: string | null
}

export const LOG_LIMIT = 1000

const STATUSES: readonly DetectTapStatus[] = [
  'starting', 'running', 'cancelling', 'finished', 'cancelled', 'failed',
]
const MODES: readonly DetectTapMode[] = ['rescan', 'same_frame']
const MODEL_SOURCES: readonly DetectTapModelSource[] = ['default', 'custom']
const TRANSPORTS = ['usb', 'tcp', 'none'] as const

function toLogTail(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.filter((entry): entry is string => typeof entry === 'string')
}

function toIntList(value: unknown): number[] | null {
  if (!Array.isArray(value)) return null
  const list: number[] = []
  for (const entry of value) {
    const n = asCount(entry)
    if (n === null) return null
    list.push(n)
  }
  return list
}

function toStringList(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.filter((entry): entry is string => typeof entry === 'string')
}

function toDefaults(value: unknown): DetectTapDefaults | null {
  const body = untrusted<DetectTapDefaultsWire>(value)
  const modelName = asText(body?.model_name)
  const modelPath = asText(body?.model_path)
  const confidence = asFiniteNumber(body?.confidence)
  const tapIntervalMs = asCount(body?.tap_interval_ms)
  const maxTaps = asCount(body?.max_taps)
  const confidenceMin = asFiniteNumber(body?.confidence_min)
  const confidenceMax = asFiniteNumber(body?.confidence_max)
  const tapIntervalMsMin = asCount(body?.tap_interval_ms_min)
  const tapIntervalMsMax = asCount(body?.tap_interval_ms_max)
  const maxTapsMin = asCount(body?.max_taps_min)
  const maxTapsMax = asCount(body?.max_taps_max)
  if (
    !body || body.model_source !== 'default' || body.mode !== 'rescan' || !modelName || !modelPath
    || confidence === null || tapIntervalMs === null || maxTaps === null
    || confidenceMin === null || confidenceMax === null
    || tapIntervalMsMin === null || tapIntervalMsMax === null
    || maxTapsMin === null || maxTapsMax === null
  ) {
    return null
  }
  return {
    modelSource: 'default', modelName, modelPath, confidence, tapIntervalMs, maxTaps, mode: 'rescan',
    confidenceMin, confidenceMax, tapIntervalMsMin, tapIntervalMsMax, maxTapsMin, maxTapsMax,
  }
}

export function toDetectTapDevice(value: unknown): DetectTapDevice | null {
  const body = untrusted<DetectTapDeviceWire>(value)
  const transport = asOneOf(body?.transport, TRANSPORTS)
  if (!body || typeof body.adb_available !== 'boolean' || typeof body.connected !== 'boolean' || !transport) return null
  const state = typeof body.state === 'string' ? body.state : 'none'
  return {
    adbAvailable: body.adb_available,
    connected: body.connected,
    serial: asText(body.serial),
    transport,
    state,
    product: asText(body.product),
    model: asText(body.model),
    wmSizeWidth: body.wm_size_width === null || body.wm_size_width === undefined ? null : asCount(body.wm_size_width),
    wmSizeHeight: body.wm_size_height === null || body.wm_size_height === undefined ? null : asCount(body.wm_size_height),
    wmDensity: body.wm_density === null || body.wm_density === undefined ? null : asCount(body.wm_density),
    captureWidth: body.capture_width === null || body.capture_width === undefined ? null : asCount(body.capture_width),
    captureHeight: body.capture_height === null || body.capture_height === undefined ? null : asCount(body.capture_height),
  }
}

function toDetection(value: unknown): DetectTapDetection | null {
  const body = untrusted<DetectTapDetectionWire>(value)
  const classId = asCount(body?.class_id)
  const className = asText(body?.class_name)
  const confidence = asFiniteNumber(body?.confidence)
  const x1 = asFiniteNumber(body?.x1)
  const y1 = asFiniteNumber(body?.y1)
  const x2 = asFiniteNumber(body?.x2)
  const y2 = asFiniteNumber(body?.y2)
  const centerX = asFiniteNumber(body?.center_x)
  const centerY = asFiniteNumber(body?.center_y)
  const tapX = asCount(body?.tap_x)
  const tapY = asCount(body?.tap_y)
  if (
    !body || classId === null || !className || confidence === null
    || x1 === null || y1 === null || x2 === null || y2 === null
    || centerX === null || centerY === null || tapX === null || tapY === null
    || typeof body.selected !== 'boolean'
  ) {
    return null
  }
  return {
    classId, className, confidence, x1, y1, x2, y2, centerX, centerY, tapX, tapY, selected: body.selected,
  }
}

export function toDetectTapPreview(value: unknown): DetectTapPreview | null {
  const body = untrusted<DetectTapPreviewWire>(value)
  const id = asText(body?.id)
  const createdAt = asText(body?.created_at)
  const imageUrl = asText(body?.image_url)
  const mediaType = asText(body?.media_type)
  const captureWidth = asCount(body?.capture_width)
  const captureHeight = asCount(body?.capture_height)
  const wmSizeWidth = asCount(body?.wm_size_width)
  const wmSizeHeight = asCount(body?.wm_size_height)
  const scaleX = asFiniteNumber(body?.scale_x)
  const scaleY = asFiniteNumber(body?.scale_y)
  const modelSource = asOneOf(body?.model_source, MODEL_SOURCES)
  const modelName = asText(body?.model_name)
  const confidence = asFiniteNumber(body?.confidence)
  if (
    !body || !id || !createdAt || !imageUrl || !mediaType
    || captureWidth === null || captureHeight === null || wmSizeWidth === null || wmSizeHeight === null
    || scaleX === null || scaleY === null || !modelSource || !modelName || confidence === null
    || !Array.isArray(body.detections)
  ) {
    return null
  }
  const detections: DetectTapDetection[] = []
  for (const entry of body.detections) {
    const mapped = toDetection(entry)
    if (!mapped) return null
    detections.push(mapped)
  }
  return {
    id, createdAt, imageUrl, mediaType, captureWidth, captureHeight, wmSizeWidth, wmSizeHeight,
    scaleX, scaleY, modelSource, modelName, confidence, detections,
  }
}

function toLastTap(value: unknown): DetectTapLastTap | null {
  if (value === null || value === undefined) return null
  const body = untrusted<DetectTapLastTapWire>(value)
  const classId = asCount(body?.class_id)
  const className = asText(body?.class_name)
  const tapX = asCount(body?.tap_x)
  const tapY = asCount(body?.tap_y)
  const confidence = asFiniteNumber(body?.confidence)
  if (!body || classId === null || !className || tapX === null || tapY === null || confidence === null) return null
  return { classId, className, tapX, tapY, confidence }
}

export function toDetectTapJob(value: unknown): DetectTapJob | null {
  const body = untrusted<DetectTapJobWire>(value)
  const id = asText(body?.id)
  const status = asOneOf(body?.status, STATUSES)
  const mode = asOneOf(body?.mode, MODES)
  const classIds = toIntList(body?.class_ids)
  const classNames = toStringList(body?.class_names)
  const confidence = asFiniteNumber(body?.confidence)
  const tapIntervalMs = asCount(body?.tap_interval_ms)
  const maxTaps = asCount(body?.max_taps)
  const tapsDone = asCount(body?.taps_done)
  const currentStep = typeof body?.current_step === 'string' ? body.current_step : null
  const modelSource = asOneOf(body?.model_source, MODEL_SOURCES)
  const modelName = asText(body?.model_name)
  const logTail = toLogTail(body?.log_tail)
  const logLineCount = asCount(body?.log_line_count)
  if (
    !body || !id || !status || !mode || !classIds || !classNames || confidence === null
    || tapIntervalMs === null || maxTaps === null || tapsDone === null || currentStep === null
    || !modelSource || !modelName || !logTail || logLineCount === null
    || typeof body.log_truncated !== 'boolean'
  ) {
    return null
  }
  if (body.last_tap !== null && body.last_tap !== undefined && toLastTap(body.last_tap) === null) return null
  return {
    id, status, mode, classIds, classNames, confidence, tapIntervalMs, maxTaps, tapsDone, currentStep,
    lastTap: toLastTap(body.last_tap),
    modelSource, modelName,
    previewId: asText(body.preview_id),
    deviceSerial: asText(body.device_serial),
    error: asText(body.error),
    logTail, logLineCount, logTruncated: body.log_truncated,
    startedAt: asText(body.started_at),
    finishedAt: asText(body.finished_at),
  }
}

export function withJob(
  state: DetectTapState | null,
  job: DetectTapJob | null,
  defaults?: DetectTapDefaults,
  device?: DetectTapDevice,
  preview?: DetectTapPreview | null,
): DetectTapState | null {
  const nextDefaults = defaults ?? state?.defaults
  const nextDevice = device ?? state?.device
  if (!nextDefaults || !nextDevice) return state
  const nextPreview = preview !== undefined ? preview : (state?.preview ?? null)
  if (!job) {
    return { defaults: nextDefaults, device: nextDevice, preview: nextPreview, job: null, logLines: [], logTruncated: false }
  }
  const same = state?.job?.id === job.id ? state : null
  const added = job.logLineCount - (same?.job?.logLineCount ?? 0)
  const gap = same !== null && added > job.logTail.length
  const fresh = same === null || gap ? [...job.logTail] : job.logTail.slice(job.logTail.length - Math.max(0, added))
  const lines = same ? [...same.logLines, ...fresh] : [...fresh]
  const dropped = Math.max(0, lines.length - LOG_LIMIT)
  return {
    defaults: nextDefaults,
    device: nextDevice,
    preview: nextPreview,
    job,
    logLines: dropped > 0 ? lines.slice(dropped) : lines,
    logTruncated: Boolean(same?.logTruncated || job.logTruncated || gap || dropped > 0),
  }
}

export function toDetectTapState(
  value: unknown,
  previous: DetectTapState | null = null,
): DetectTapState | null {
  const body = untrusted<DetectTapStatusWire>(value)
  const defaults = toDefaults(body?.defaults)
  const device = toDetectTapDevice(body?.device)
  if (!body || !defaults || !device) return null
  let preview: DetectTapPreview | null = null
  if (body.preview !== null && body.preview !== undefined) {
    preview = toDetectTapPreview(body.preview)
    if (!preview) return null
  }
  if (body.job === null || body.job === undefined) return withJob(previous, null, defaults, device, preview)
  const job = toDetectTapJob(body.job)
  if (!job) return null
  return withJob(previous, job, defaults, device, preview)
}

export function toDetectTapPreviewResponse(value: unknown): { preview: DetectTapPreview; device: DetectTapDevice } | null {
  const body = untrusted<DetectTapPreviewResponseWire>(value)
  if (!body) return null
  const preview = toDetectTapPreview(body.preview)
  const device = toDetectTapDevice(body.device)
  if (!preview || !device) return null
  return { preview, device }
}

export function toDetectTapJobOnly(value: unknown): DetectTapJob | null {
  const body = untrusted<DetectTapJobResponseWire>(value)
  if (!body) return null
  if (body.job === null || body.job === undefined) return null
  return toDetectTapJob(body.job)
}

export function toPreviewRequest(params: DetectTapPreviewParams): DetectTapPreviewRequestWire {
  const body: DetectTapPreviewRequestWire = {}
  if (params.confidence !== undefined) body.confidence = params.confidence
  if (params.modelPath !== undefined) body.model_path = params.modelPath
  if (params.classIds !== undefined) body.class_ids = [...params.classIds]
  return body
}

export function toRunRequest(params: DetectTapRunParams): DetectTapRunRequestWire {
  const body: DetectTapRunRequestWire = { class_ids: [...params.classIds] }
  if (params.confidence !== undefined) body.confidence = params.confidence
  if (params.modelPath !== undefined) body.model_path = params.modelPath
  if (params.tapIntervalMs !== undefined) body.tap_interval_ms = params.tapIntervalMs
  if (params.maxTaps !== undefined) body.max_taps = params.maxTaps
  if (params.mode !== undefined) body.mode = params.mode
  if (params.previewId !== undefined) body.preview_id = params.previewId
  return body
}

export function isDetectTapActive(job: DetectTapJob | null | undefined): boolean {
  return job?.status === 'starting' || job?.status === 'running' || job?.status === 'cancelling'
}

/** Device ready enough to attempt preview (single-device UX; multi-device may still 422). */
export function isDeviceReady(device: DetectTapDevice): boolean {
  return device.adbAvailable && device.connected && device.state === 'device'
}

export function jobTitle(job: DetectTapJob): string {
  if (job.status === 'starting') return '正在启动点击…'
  if (job.status === 'cancelling') return '正在停止…'
  if (job.status === 'finished') return '点击完成'
  if (job.status === 'cancelled') return '已停止'
  if (job.status === 'failed') return '点击出错'
  const step = job.currentStep
  if (step === 'capturing') return '正在截屏…'
  if (step === 'detecting') return '正在检测…'
  if (step === 'tapping') return '正在点击…'
  if (step === 'waiting') return '等待间隔…'
  if (step === 'connecting') return '正在连接设备…'
  return '正在点击…'
}

export function jobSummary(job: DetectTapJob): string {
  if (job.status === 'failed') return job.error ?? '请查看日志'
  if (job.status === 'cancelled') return '不承诺撤销已发出的点击。'
  const parts = [`已点 ${job.tapsDone} / ${job.maxTaps}`]
  if (job.lastTap) parts.push(`${job.lastTap.className} (${job.lastTap.tapX},${job.lastTap.tapY})`)
  if (job.mode === 'same_frame') parts.push('同帧')
  return parts.join(' · ')
}

export function tapProgress(job: DetectTapJob): number {
  return Math.min(1, job.tapsDone / Math.max(job.maxTaps, 1))
}
