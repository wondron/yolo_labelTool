import type {
  ApplyDefaultOnnxResponseWire, StartExportRequestWire, StartTrainRequestWire, TrainExportDefaultsWire,
  TrainExportJobResponseWire, TrainExportJobWire, TrainExportKindWire, TrainExportStatusResponseWire,
  TrainExportStatusWire,
} from '../../shared/api'
import { asCount, asOneOf, asText, untrusted } from '../../shared/lib'

export type TrainExportKind = TrainExportKindWire
export type TrainExportStatus = TrainExportStatusWire

export interface TrainExportDefaults {
  defaultDataPath: string
  defaultProject: string
  defaultPretrainedWeights: string | null
  defaultModelPath: string
}

export interface TrainExportJob {
  id: string
  kind: TrainExportKind
  status: TrainExportStatus
  currentEpoch: number | null
  totalEpochs: number | null
  metricsNote: string | null
  error: string | null
  dataPath: string | null
  runDir: string | null
  bestPtPath: string | null
  lastPtPath: string | null
  onnxPath: string | null
  usedWeightsPath: string | null
  logTail: readonly string[]
  logLineCount: number
  logTruncated: boolean
}

/** When an epoch was first seen running; `at` in ms. */
export interface EpochSample {
  epoch: number
  at: number
}

/** Latest GET /api/train-export payload, with logs accumulated on the client. */
export interface TrainExportState {
  defaults: TrainExportDefaults
  job: TrainExportJob | null
  logLines: readonly string[]
  logTruncated: boolean
  /** Epoch changes seen while polling this job, oldest first; for the time left. */
  epochSamples: readonly EpochSample[]
}

export interface TrainParams {
  data: string
  epochs: number
  device: string
  model: string
  imgsz: number
  /** Empty string = omit batch. */
  batch: string
  name: string
  project: string
  existOk: boolean
}

export interface ExportParams {
  /** Empty = let the server resolve (locked best.pt / find_default_weights). */
  model: string
  imgsz: number
  simplify: boolean
}

export interface ApplyDefaultOnnxResult {
  defaultModelPath: string
  backupPath: string | null
  workspaceModelPath: string | null
}

const STATUSES: readonly TrainExportStatus[] = [
  'starting', 'running', 'cancelling', 'finished', 'cancelled', 'failed',
]
const KINDS: readonly TrainExportKind[] = ['train', 'export']

/** Lines kept on the page; a long training prints far more, and only the end matters. */
export const LOG_LIMIT = 1000
const EPOCH_SAMPLE_LIMIT = 50

/** A colour or cursor code: ESC [ parameters final-byte. */
const ANSI = /\u001b\[[0-?]*[ -/]*[@-~]/g

/** Ultralytics colours its console output; the page shows plain text. */
export function stripAnsi(text: string): string {
  return text.replace(ANSI, '')
}

function asPlainText(value: unknown): string | null {
  const text = asText(value)
  return text === null ? null : asText(stripAnsi(text))
}

function toDefaults(value: unknown): TrainExportDefaults | null {
  const body = untrusted<TrainExportDefaultsWire>(value)
  const defaultDataPath = asText(body?.default_data_path)
  const defaultProject = asText(body?.default_project)
  const defaultModelPath = asText(body?.default_model_path)
  // null = server-only pretrained default; must not surface as an absolute path in the UI
  const defaultPretrainedWeights = body?.default_pretrained_weights === null || body?.default_pretrained_weights === undefined
    ? null
    : asText(body?.default_pretrained_weights)
  if (!body || !defaultDataPath || !defaultProject || !defaultModelPath) return null
  if (body.default_pretrained_weights != null && defaultPretrainedWeights === null) return null
  return { defaultDataPath, defaultProject, defaultPretrainedWeights, defaultModelPath }
}

function toLogTail(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.filter((entry): entry is string => typeof entry === 'string').map(stripAnsi)
}

export function toTrainExportJob(value: unknown): TrainExportJob | null {
  const body = untrusted<TrainExportJobWire>(value)
  const id = asText(body?.id)
  const kind = asOneOf(body?.kind, KINDS)
  const status = asOneOf(body?.status, STATUSES)
  const logTail = toLogTail(body?.log_tail)
  const logLineCount = asCount(body?.log_line_count)
  if (!body || !id || !kind || !status || logTail === null || logLineCount === null || typeof body.log_truncated !== 'boolean') {
    return null
  }
  return {
    id,
    kind,
    status,
    currentEpoch: asCount(body.current_epoch),
    totalEpochs: asCount(body.total_epochs),
    metricsNote: asPlainText(body.metrics_note),
    error: asPlainText(body.error),
    dataPath: asText(body.data_path),
    runDir: asText(body.run_dir),
    bestPtPath: asText(body.best_pt_path),
    lastPtPath: asText(body.last_pt_path),
    onnxPath: asText(body.onnx_path),
    usedWeightsPath: asText(body.used_weights_path),
    logTail,
    logLineCount,
    logTruncated: body.log_truncated,
  }
}

export function toTrainExportState(
  value: unknown,
  previous: TrainExportState | null = null,
  now = Date.now(),
): TrainExportState | null {
  const body = untrusted<TrainExportStatusResponseWire>(value)
  const defaults = toDefaults(body?.defaults)
  if (!body || !defaults) return null
  if (body.job === null || body.job === undefined) return withJob(previous, null, defaults, now)
  const job = toTrainExportJob(body.job)
  if (!job) return null
  return withJob(previous, job, defaults, now)
}

export function toTrainExportJobOnly(value: unknown): TrainExportJob | null {
  const body = untrusted<TrainExportJobResponseWire>(value)
  if (!body) return null
  if (body.job === null || body.job === undefined) return null
  return toTrainExportJob(body.job)
}

export function toApplyDefaultOnnxResult(value: unknown): ApplyDefaultOnnxResult | null {
  const body = untrusted<ApplyDefaultOnnxResponseWire>(value)
  const defaultModelPath = asText(body?.default_model_path)
  if (!body || !defaultModelPath) return null
  return {
    defaultModelPath,
    backupPath: asText(body.backup_path),
    workspaceModelPath: asText(body.workspace_model_path),
  }
}

export function toStartTrainRequest(params: TrainParams): StartTrainRequestWire {
  const batchRaw = params.batch.trim()
  const batch = batchRaw === '' ? null : Number(batchRaw)
  // project / name / exist_ok are fixed server-side to runs/train + overwrite; do not send escape hatches
  return {
    data: params.data.trim(),
    epochs: params.epochs,
    device: params.device.trim() || '0',
    model: params.model.trim() || null,
    imgsz: params.imgsz,
    batch: batch !== null && Number.isInteger(batch) ? batch : null,
  }
}

export function toStartExportRequest(params: ExportParams): StartExportRequestWire {
  return {
    model: params.model.trim() || null,
    imgsz: params.imgsz,
    simplify: params.simplify,
  }
}

/** starting | running | cancelling */
export function isTrainExportActive(job: TrainExportJob | null | undefined): boolean {
  return job?.status === 'starting' || job?.status === 'running' || job?.status === 'cancelling'
}

/**
 * The state after a newer answer about `job`: the same job keeps its earlier log lines and epoch samples,
 * another job starts afresh. Works for a full answer and for one that only has the lines after `since_line`:
 * `job.logTail` always ends at line `job.logLineCount`, so the lines already kept are not added again.
 */
export function withJob(
  state: TrainExportState | null,
  job: TrainExportJob | null,
  defaults?: TrainExportDefaults,
  now = Date.now(),
): TrainExportState | null {
  const nextDefaults = defaults ?? state?.defaults
  if (!nextDefaults) return state
  if (!job) return { defaults: nextDefaults, job: null, logLines: [], logTruncated: false, epochSamples: [] }
  const same = state?.job?.id === job.id ? state : null
  const added = job.logLineCount - (same?.job?.logLineCount ?? 0)
  // More new lines than the answer carries: the backend dropped some before they were read
  const gap = same !== null && added > job.logTail.length
  const fresh = same === null || gap ? job.logTail : job.logTail.slice(job.logTail.length - Math.max(0, added))
  const lines = same ? [...same.logLines, ...fresh] : [...fresh]
  const dropped = Math.max(0, lines.length - LOG_LIMIT)
  return {
    defaults: nextDefaults,
    job,
    logLines: dropped > 0 ? lines.slice(dropped) : lines,
    logTruncated: (same?.logTruncated ?? false) || job.logTruncated || gap || dropped > 0,
    epochSamples: nextSamples(same, job, now),
  }
}

/** A sample only when the epoch changed while being watched: the first sight of a job may be mid-epoch. */
function nextSamples(same: TrainExportState | null, job: TrainExportJob, now: number): readonly EpochSample[] {
  if (!same?.job || job.kind !== 'train') return []
  const epoch = job.currentEpoch
  if (epoch === null || epoch === same.job.currentEpoch) return same.epochSamples
  return [...same.epochSamples, { epoch, at: now }].slice(-EPOCH_SAMPLE_LIMIT)
}

/**
 * Seconds until the last epoch ends, from how long the epochs watched so far took; null until two
 * epoch changes were seen. The epoch in a sample is the one that just started.
 */
export function secondsLeft(samples: readonly EpochSample[], totalEpochs: number | null, now: number): number | null {
  if (totalEpochs === null || samples.length < 2) return null
  const first = samples[0]
  const last = samples[samples.length - 1]
  const epochs = last.epoch - first.epoch
  if (epochs <= 0 || last.at <= first.at) return null
  const perEpoch = (last.at - first.at) / epochs
  const left = (totalEpochs - last.epoch + 1) * perEpoch - (now - last.at)
  return Math.max(0, left / 1000)
}

/** 0..1 of the epochs done (the current one is still running); null before the first epoch. */
export function trainProgress(job: TrainExportJob): number | null {
  if (job.kind !== 'train' || job.currentEpoch === null || !job.totalEpochs) return null
  return Math.min(1, Math.max(0, (job.currentEpoch - 1) / job.totalEpochs))
}
