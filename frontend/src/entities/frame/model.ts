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
  /**
   * 框用到的类别，升序；待确认的帧是模型建议里的，未标注的为空。null：读帧列表时没要类别，不知道。
   */
  classIds: readonly number[] | null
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

/**
 * 帧的图片文件名，不含 .jpg：images/<key>/<key>_000123.jpg。后端就是这样命名的（frame_name），保存位置和
 * 生成的数据集里看到的也是这个名字。
 */
export function frameFileName(key: string, index: number): string {
  return `${key}_${String(index).padStart(6, '0')}`
}

/** 这些框用到的类别，升序、不重复，和帧列表里的 classIds 一样。 */
export function classesOf(boxes: readonly Pick<Box, 'classId'>[]): number[] {
  return [...new Set(boxes.map(box => box.classId))].sort((a, b) => a - b)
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
    const classIds = Array.isArray(item.class_ids) ? item.class_ids.flatMap(id => asCount(id) ?? []) : null
    frames.push({ index, seconds: asFiniteNumber(item.seconds) ?? 0, status, hasBoxes: item.has_boxes === true, classIds })
  }
  return frames
}

/** 一个框；不是后端给的那种内容时为 null。 */
export function toBox(value: unknown): Box | null {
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
