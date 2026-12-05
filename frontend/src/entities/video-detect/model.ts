import type {
  VideoDetectDefaultsWire, VideoDetectJobResponseWire, VideoDetectJobStatusWire, VideoDetectJobWire,
  VideoDetectSourceResponseWire, VideoDetectSourceWire, VideoDetectStartRequestWire, VideoDetectStatusWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

export type VideoDetectStatus = VideoDetectJobStatusWire
export type VideoDetectModelSource = 'default' | 'custom'

export interface VideoDetectDefaults {
  modelSource: 'default'
  modelName: string
  confidence: number
  maxVideoBytes: number
  extensions: readonly string[]
}

export interface VideoDetectSource {
  id: string
  name: string
  sizeBytes: number
  width: number
  height: number
  fps: number
  durationSeconds: number
}

export interface VideoDetectJob {
  id: string
  status: VideoDetectStatus
  currentFrame: number | null
  totalFrames: number | null
  boxesTotal: number
  error: string | null
  sourceId: string
  sourceName: string
  modelSource: VideoDetectModelSource
  modelName: string
  confidence: number
  device: string | null
  resultReady: boolean
  resultName: string | null
  resultMediaType: string | null
  resultUrl: string | null
  downloadUrl: string | null
  logTail: readonly string[]
  logLineCount: number
  logTruncated: boolean
}

/** Latest GET /api/video-detect payload, with logs accumulated on the client. */
export interface VideoDetectState {
  defaults: VideoDetectDefaults
  source: VideoDetectSource | null
  job: VideoDetectJob | null
  logLines: readonly string[]
  logTruncated: boolean
}

export interface StartVideoDetectParams {
  sourceId: string
  confidence?: number
  /** Absolute ONNX path on the annotation host; omit/null → default model. */
  modelPath?: string | null
}

/** Lines kept on the page; long runs print far more, and only the end matters. */
export const LOG_LIMIT = 1000

const STATUSES: readonly VideoDetectStatus[] = [
  'starting', 'running', 'cancelling', 'finished', 'cancelled', 'failed',
]
const MODEL_SOURCES: readonly VideoDetectModelSource[] = ['default', 'custom']

function toLogTail(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.filter((entry): entry is string => typeof entry === 'string')
}

function toExtensions(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  const list = value.filter((entry): entry is string => typeof entry === 'string' && entry.trim() !== '')
    .map(entry => entry.trim().replace(/^\./, '').toLowerCase())
  return list.length > 0 ? list : null
}

function toDefaults(value: unknown): VideoDetectDefaults | null {
  const body = untrusted<VideoDetectDefaultsWire>(value)
  const modelName = asText(body?.model_name)
  const confidence = asFiniteNumber(body?.confidence)
  const maxVideoBytes = asCount(body?.max_video_bytes)
  const extensions = toExtensions(body?.extensions)
  if (!body || body.model_source !== 'default' || !modelName || confidence === null || maxVideoBytes === null || !extensions) {
    return null
  }
  return { modelSource: 'default', modelName, confidence, maxVideoBytes, extensions }
}

export function toVideoDetectSource(value: unknown): VideoDetectSource | null {
  const body = untrusted<VideoDetectSourceWire>(value)
  const id = asText(body?.id)
  const name = asText(body?.name)
  const sizeBytes = asCount(body?.size_bytes)
  const width = asCount(body?.width)
  const height = asCount(body?.height)
  const fps = asFiniteNumber(body?.fps)
  const durationSeconds = asFiniteNumber(body?.duration_seconds)
  if (!body || !id || !name || sizeBytes === null || width === null || height === null || fps === null || durationSeconds === null) {
    return null
  }
  return { id, name, sizeBytes, width, height, fps, durationSeconds }
}

export function toVideoDetectJob(value: unknown): VideoDetectJob | null {
  const body = untrusted<VideoDetectJobWire>(value)
  const id = asText(body?.id)
  const status = asOneOf(body?.status, STATUSES)
  const boxesTotal = asCount(body?.boxes_total)
  const sourceId = asText(body?.source_id)
  const sourceName = asText(body?.source_name)
  const modelSource = asOneOf(body?.model_source, MODEL_SOURCES)
  const modelName = asText(body?.model_name)
  const confidence = asFiniteNumber(body?.confidence)
  const logTail = toLogTail(body?.log_tail)
  const logLineCount = asCount(body?.log_line_count)
  if (
    !body || !id || !status || boxesTotal === null || !sourceId || !sourceName || !modelSource || !modelName
    || confidence === null || !logTail || logLineCount === null || typeof body.result_ready !== 'boolean'
    || typeof body.log_truncated !== 'boolean'
  ) {
    return null
  }
  // current_frame / total_frames may be null early in starting
  const currentFrame = body.current_frame === null || body.current_frame === undefined
    ? null : asCount(body.current_frame)
  const totalFrames = body.total_frames === null || body.total_frames === undefined
    ? null : asCount(body.total_frames)
  if (body.current_frame != null && currentFrame === null) return null
  if (body.total_frames != null && totalFrames === null) return null
  return {
    id,
    status,
    currentFrame,
    totalFrames,
    boxesTotal,
    error: asText(body.error),
    sourceId,
    sourceName,
    modelSource,
    modelName,
    confidence,
    device: asText(body.device),
    resultReady: body.result_ready,
    resultName: asText(body.result_name),
    resultMediaType: asText(body.result_media_type),
    resultUrl: asText(body.result_url),
    downloadUrl: asText(body.download_url),
    logTail,
    logLineCount,
    logTruncated: body.log_truncated,
  }
}

/**
 * The state after a newer answer about `job`: the same job keeps its earlier log lines,
 * another job starts afresh. Works for a full answer and for one that only has the lines after
 * `since_line`: `job.logTail` always ends at line `job.logLineCount`.
 */
export function withJob(
  state: VideoDetectState | null,
  job: VideoDetectJob | null,
  defaults?: VideoDetectDefaults,
  source?: VideoDetectSource | null,
): VideoDetectState | null {
  const nextDefaults = defaults ?? state?.defaults
  if (!nextDefaults) return state
  const nextSource = source !== undefined ? source : (state?.source ?? null)
  if (!job) {
    return { defaults: nextDefaults, source: nextSource, job: null, logLines: [], logTruncated: false }
  }
  const same = state?.job?.id === job.id ? state : null
  const added = job.logLineCount - (same?.job?.logLineCount ?? 0)
  const gap = same !== null && added > job.logTail.length
  const fresh = same === null || gap ? [...job.logTail] : job.logTail.slice(job.logTail.length - Math.max(0, added))
  const lines = same ? [...same.logLines, ...fresh] : [...fresh]
  const dropped = Math.max(0, lines.length - LOG_LIMIT)
  return {
    defaults: nextDefaults,
    source: nextSource,
    job,
    logLines: dropped > 0 ? lines.slice(dropped) : lines,
    logTruncated: Boolean(same?.logTruncated || job.logTruncated || gap || dropped > 0),
  }
}

export function toVideoDetectState(
  value: unknown,
  previous: VideoDetectState | null = null,
): VideoDetectState | null {
  const body = untrusted<VideoDetectStatusWire>(value)
  const defaults = toDefaults(body?.defaults)
  if (!body || !defaults) return null
  let source: VideoDetectSource | null = null
  if (body.source !== null && body.source !== undefined) {
    source = toVideoDetectSource(body.source)
    if (!source) return null
  }
  if (body.job === null || body.job === undefined) return withJob(previous, null, defaults, source)
  const job = toVideoDetectJob(body.job)
  if (!job) return null
  return withJob(previous, job, defaults, source)
}

export function toVideoDetectSourceResponse(value: unknown): VideoDetectSource | null {
  const body = untrusted<VideoDetectSourceResponseWire>(value)
  if (!body) return null
  return toVideoDetectSource(body.source)
}

export function toVideoDetectJobOnly(value: unknown): VideoDetectJob | null {
  const body = untrusted<VideoDetectJobResponseWire>(value)
  if (!body) return null
  if (body.job === null || body.job === undefined) return null
  return toVideoDetectJob(body.job)
}

export function toStartVideoDetectRequest(params: StartVideoDetectParams): VideoDetectStartRequestWire {
  const body: VideoDetectStartRequestWire = { source_id: params.sourceId }
  if (params.confidence !== undefined) body.confidence = params.confidence
  if (params.modelPath !== undefined) body.model_path = params.modelPath
  return body
}

/** starting | running | cancelling */
export function isVideoDetectActive(job: VideoDetectJob | null | undefined): boolean {
  return job?.status === 'starting' || job?.status === 'running' || job?.status === 'cancelling'
}

/** Frames done but still encoding the result video. */
export function isPackaging(job: VideoDetectJob): boolean {
  return job.status === 'running'
    && job.currentFrame !== null
    && job.totalFrames !== null
    && job.currentFrame >= job.totalFrames
}

/** 0..1 frame progress, or null when totals are unknown. */
export function detectProgress(job: VideoDetectJob): number | null {
  if (job.currentFrame === null || job.totalFrames === null || job.totalFrames <= 0) return null
  return Math.min(1, job.currentFrame / job.totalFrames)
}

export function jobTitle(job: VideoDetectJob): string {
  if (job.status === 'starting') return '正在启动检测…'
  if (job.status === 'cancelling') return '正在停止检测…'
  if (job.status === 'finished') return '检测完成'
  if (job.status === 'cancelled') return '检测已停止'
  if (job.status === 'failed') return '检测出错'
  if (isPackaging(job)) return '正在生成结果视频…'
  return '正在检测'
}

export function jobSummary(job: VideoDetectJob): string {
  if (job.status === 'failed') return job.error ?? '请查看日志'
  if (job.status === 'cancelled') return '不保证有可播放的半成品。'
  if (job.status === 'finished') {
    const parts = [`源视频 ${job.sourceName}`, `置信度 ${job.confidence.toFixed(2)}`]
    if (job.device) parts.push(job.device)
    parts.push(`检出 ${job.boxesTotal} 框`)
    return parts.join(' · ')
  }
  if (isPackaging(job)) return '画面检测已完成，正在封装成片…'
  if (job.currentFrame === null || job.totalFrames === null) return '正在准备…'
  const parts = [`已处理 ${job.currentFrame} / ${job.totalFrames} 帧`]
  if (job.boxesTotal > 0) parts.push(`检出 ${job.boxesTotal} 框`)
  if (job.device) parts.push(job.device)
  return parts.join(' · ')
}
