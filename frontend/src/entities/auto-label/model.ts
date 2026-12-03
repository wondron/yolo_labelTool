import type {
  AutoLabelChoicesWire, AutoLabelJobWire, AutoLabelResponseWire, AutoLabelStatusWire, ReadModelResponseWire,
  StartAutoLabelRequestWire, SuggestionsResponseWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

export type AutoLabelStatus = AutoLabelStatusWire

/** The model's class name → id of the class its boxes get here. What the model finds beyond these is ignored. */
export type ClassMap = ReadonlyMap<string, number>

/** What was chosen for the latest run in this save directory, to offer it again. */
export interface AutoLabelChoices {
  modelPath: string
  /** Boxes the model is less sure of are dropped. */
  confidence: number
  classMap: ClassMap
}

/** One run of a model over the frames nobody has decided. */
export interface AutoLabelJob {
  status: AutoLabelStatus
  /** GPU or CPU, once the model is loaded. */
  device: string | null
  videoKeys: string[]
  /** Frames to go through. */
  total: number
  done: number
  /** Frames that got boxes. */
  labelled: number
  boxes: number
  error: string | null
}

export interface AutoLabel {
  choices: AutoLabelChoices
  /** The latest run; null when there was none since the backend started. */
  job: AutoLabelJob | null
}

export interface ModelInfo {
  path: string
  /** Each name once. */
  classes: string[]
}

/** Run it where ultralytics is installed; the model page needs the .onnx file it writes. */
export const EXPORT_COMMAND = 'yolo export model=best.pt format=onnx'

const STATUSES: readonly AutoLabelStatus[] = ['loading', 'running', 'finished', 'cancelled', 'failed']

function toChoices(value: unknown): AutoLabelChoices | null {
  const body = untrusted<AutoLabelChoicesWire>(value)
  const map = untrusted<Record<string, unknown>>(body?.class_map)
  const confidence = asFiniteNumber(body?.confidence)
  if (!body || !map || confidence === null) return null
  return {
    modelPath: asText(body.model_path) ?? '',
    confidence,
    classMap: new Map(Object.entries(map).flatMap(([name, id]) => {
      const classId = asCount(id)
      return classId === null ? [] : [[name, classId] as const]
    })),
  }
}

function toJob(value: unknown): AutoLabelJob | null {
  const body = untrusted<AutoLabelJobWire>(value)
  const status = asOneOf(body?.status, STATUSES)
  if (!body || !status || !Array.isArray(body.video_keys)) return null
  return {
    status,
    device: asText(body.device),
    videoKeys: body.video_keys.filter((entry): entry is string => typeof entry === 'string'),
    total: asCount(body.total) ?? 0,
    done: asCount(body.done) ?? 0,
    labelled: asCount(body.labelled) ?? 0,
    boxes: asCount(body.boxes) ?? 0,
    error: asText(body.error),
  }
}

export function toAutoLabel(value: unknown): AutoLabel | null {
  const body = untrusted<AutoLabelResponseWire>(value)
  const choices = toChoices(body?.choices)
  if (!body || !choices) return null
  const job = toJob(body.job)
  return body.job !== null && job === null ? null : { choices, job }
}

export function toModelInfo(value: unknown): ModelInfo | null {
  const body = untrusted<ReadModelResponseWire>(value)
  const path = asText(body?.model_path)
  if (!body || !path || !Array.isArray(body.classes)) return null
  return { path, classes: [...new Set(body.classes.filter((entry): entry is string => typeof entry === 'string'))] }
}

export function toFrameCount(value: unknown): number | null {
  return asCount(untrusted<SuggestionsResponseWire>(value)?.frames)
}

export function toStartRequest({ modelPath, confidence, classMap }: AutoLabelChoices, videoKeys: string[]): StartAutoLabelRequestWire {
  return { model_path: modelPath, confidence, video_keys: videoKeys, class_map: Object.fromEntries(classMap) }
}

/** The model is loading or going through frames. */
export function isLabelling(job: AutoLabelJob | null | undefined): boolean {
  return job?.status === 'loading' || job?.status === 'running'
}
