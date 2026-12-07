import type {
  AnnotationResponseWire, BoxWire, DetectFrameRequestWire, DetectFrameResponseWire, FrameItemWire, FrameListResponseWire,
  FrameStatusWire, SaveAnnotationRequestWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * pending: not annotated. suggested: a model found boxes, a person has to confirm them. done: annotated, without
 * boxes it means "nothing to find here". skipped: left out.
 */
export type FrameStatus = FrameStatusWire

export interface Frame {
  /** Number of the frame in the video, from 0. */
  index: number
  /** Position in the video, for display. */
  seconds: number
  status: FrameStatus
  hasBoxes: boolean
}

/** Corners as fractions of the image size: (x1, y1) top left, (x2, y2) bottom right. */
export interface Box {
  classId: number
  x1: number
  y1: number
  x2: number
  y2: number
  /** 0..1, how sure the model was; only the boxes of a suggested frame have one. */
  confidence?: number
}

export interface Annotation {
  status: FrameStatus
  /** Sent back when saving: the backend refuses to overwrite a newer version. */
  version: string
  boxes: Box[]
}

/** The model a frame is labelled with on request, as auto-labelling last used it. */
export interface DetectModel {
  modelPath: string
  confidence: number
  /** The model's class name → class id; classes without an entry get the model's class of the same name. */
  classMap: ReadonlyMap<string, number>
}

/** What a model found in one frame; not saved. */
export interface FrameDetection {
  modelPath: string
  /** GPU or CPU. */
  device: string
  /** Each with the model's confidence. */
  boxes: Box[]
}

const STATUSES: readonly FrameStatus[] = ['pending', 'suggested', 'done', 'skipped']

/** Something is left to do for a person. */
export function isOpen({ status }: Pick<Frame, 'status'>): boolean {
  return status === 'pending' || status === 'suggested'
}

export function toFrames(value: unknown): Frame[] | null {
  const body = untrusted<FrameListResponseWire>(value)
  if (!Array.isArray(body?.frames)) return null
  const frames: Frame[] = []
  for (const entry of body.frames) {
    const item = untrusted<FrameItemWire>(entry)
    const index = asCount(item?.index)
    const status = asOneOf(item?.status, STATUSES)
    if (!item || index === null || !status) return null
    frames.push({ index, seconds: asFiniteNumber(item.seconds) ?? 0, status, hasBoxes: item.has_boxes === true })
  }
  return frames
}

function toBox(value: unknown): Box | null {
  const body = untrusted<BoxWire>(value)
  const classId = asCount(body?.class_id)
  const x1 = asFiniteNumber(body?.x1)
  const y1 = asFiniteNumber(body?.y1)
  const x2 = asFiniteNumber(body?.x2)
  const y2 = asFiniteNumber(body?.y2)
  if (classId === null || x1 === null || y1 === null || x2 === null || y2 === null) return null
  const confidence = asFiniteNumber(body?.confidence)
  return { classId, x1, y1, x2, y2, ...(confidence === null ? {} : { confidence }) }
}

export function toAnnotation(value: unknown): Annotation | null {
  const body = untrusted<AnnotationResponseWire>(value)
  const status = asOneOf(body?.status, STATUSES)
  const version = asText(body?.version)
  if (!body || !status || !version || !Array.isArray(body.boxes)) return null
  const boxes = body.boxes.map(toBox)
  // Saving replaces every box, so one that cannot be read must not be dropped silently
  if (boxes.some(box => box === null)) return null
  return { status, version, boxes: boxes as Box[] }
}

export function toDetectRequest({ modelPath, confidence, classMap }: DetectModel): DetectFrameRequestWire {
  return { model_path: modelPath, confidence, class_map: Object.fromEntries(classMap) }
}

export function toFrameDetection(value: unknown): FrameDetection | null {
  const body = untrusted<DetectFrameResponseWire>(value)
  const modelPath = asText(body?.model_path)
  if (!body || !modelPath || !Array.isArray(body.boxes)) return null
  const boxes = body.boxes.map(toBox)
  if (boxes.some(box => box === null)) return null
  return { modelPath, device: asText(body.device) ?? '', boxes: boxes as Box[] }
}

export function toSaveRequest(version: string, status: FrameStatus, boxes: readonly Box[]): SaveAnnotationRequestWire {
  return {
    version,
    status,
    boxes: boxes.map(box => ({
      class_id: box.classId, x1: box.x1, y1: box.y1, x2: box.x2, y2: box.y2,
      // Going back to the suggestion (undo) has to restore all of it; a confirmed box has no confidence
      ...(status === 'suggested' && box.confidence !== undefined ? { confidence: box.confidence } : {}),
    })),
  }
}
