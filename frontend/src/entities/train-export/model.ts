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
  defaultPretrainedWeights: string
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

/** Latest GET /api/train-export payload, with logs accumulated on the client. */
export interface TrainExportState {
  defaults: TrainExportDefaults
  job: TrainExportJob | null
  logLines: readonly string[]
  logTruncated: boolean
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

function toDefaults(value: unknown): TrainExportDefaults | null {
  const body = untrusted<TrainExportDefaultsWire>(value)
  const defaultDataPath = asText(body?.default_data_path)
  const defaultProject = asText(body?.default_project)
  const defaultPretrainedWeights = asText(body?.default_pretrained_weights)
  const defaultModelPath = asText(body?.default_model_path)
  if (!body || !defaultDataPath || !defaultProject || !defaultPretrainedWeights || !defaultModelPath) return null
  return { defaultDataPath, defaultProject, defaultPretrainedWeights, defaultModelPath }
}

function toLogTail(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.filter((entry): entry is string => typeof entry === 'string')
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
    metricsNote: asText(body.metrics_note),
    error: asText(body.error),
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

export function toTrainExportState(value: unknown, previous: TrainExportState | null = null): TrainExportState | null {
  const body = untrusted<TrainExportStatusResponseWire>(value)
  const defaults = toDefaults(body?.defaults)
  if (!body || !defaults) return null
  if (body.job === null || body.job === undefined) {
    return { defaults, job: null, logLines: [], logTruncated: false }
  }
  const job = toTrainExportJob(body.job)
  if (!job) return null
  if (!previous || previous.job?.id !== job.id) {
    return { defaults, job, logLines: [...job.logTail], logTruncated: job.logTruncated }
  }
  return {
    defaults,
    job,
    logLines: [...previous.logLines, ...job.logTail],
    logTruncated: previous.logTruncated || job.logTruncated,
  }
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
  return {
    data: params.data.trim(),
    epochs: params.epochs,
    device: params.device.trim() || '0',
    model: params.model.trim() || null,
    imgsz: params.imgsz,
    batch: batch !== null && Number.isInteger(batch) ? batch : null,
    name: params.name.trim() || 'train',
    project: params.project.trim() || null,
    exist_ok: params.existOk,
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

export function withJob(state: TrainExportState | null, job: TrainExportJob | null, defaults?: TrainExportDefaults): TrainExportState | null {
  const nextDefaults = defaults ?? state?.defaults
  if (!nextDefaults) return state
  if (!job) return { defaults: nextDefaults, job: null, logLines: [], logTruncated: false }
  if (state?.job?.id === job.id) {
    return {
      defaults: nextDefaults,
      job,
      logLines: [...state.logLines, ...job.logTail],
      logTruncated: state.logTruncated || job.logTruncated,
    }
  }
  return { defaults: nextDefaults, job, logLines: [...job.logTail], logTruncated: job.logTruncated }
}
