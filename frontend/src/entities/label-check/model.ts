import type {
  LabelCheckChoicesWire, LabelCheckClassWire, LabelCheckDifferenceWire, LabelCheckFrameWire, LabelCheckFramesResponseWire,
  LabelCheckJobWire, LabelCheckResponseWire, LabelCheckStatusWire, LabelDifferenceWire, StartLabelCheckRequestWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'
import { toBox, type Box } from '../frame'

/**
 * 标注质检（后端 app/services/label_check.py）：用训练好的模型把已标注的帧再推理一遍，和标注对比，列出对不上的
 * 帧供人去改。后端什么都不写，结果只在它的内存里：重启后要重新检查。
 */

export type LabelCheckStatus = LabelCheckStatusWire

/**
 * 一处差异的种类。missing：模型找到了、标注里没有（可能漏标）；extra：标注里有、模型没找到（可能多标，也可能模型
 * 还认不出）；class：位置对得上、类别不同；shifted：同一类、有重叠但没对齐。
 */
export type LabelDifferenceKind = LabelDifferenceWire

/** 页面上列出来的顺序。 */
export const DIFFERENCE_KINDS: readonly LabelDifferenceKind[] = ['missing', 'extra', 'class', 'shifted']

export const DIFFERENCE_LABELS: Record<LabelDifferenceKind, string> = {
  missing: '漏标',
  extra: '多标',
  class: '类别不同',
  shifted: '没对齐',
}

/** 重叠阈值（IoU）能设的范围和默认值，和后端的 IOU_MIN / IOU_MAX / DEFAULT_IOU 一样。 */
export const IOU_RANGE = { min: 0.1, max: 0.9, fallback: 0.5 } as const

/** 页面先填上的设置。 */
export interface LabelCheckChoices {
  modelPath: string
  /** 模型低于这个置信度的框不算。 */
  confidence: number
  /** 标注的框和模型的框重叠到这个程度才算对上了。 */
  iou: number
}

/** 一个类别：比过多少个它的标注框，各种差异各多少处。 */
export interface LabelCheckClass {
  classId: number
  labels: number
  /** 模型找到了这一类、标注里没有 */
  missing: number
  /** 标注了这一类、模型没找到 */
  extra: number
  /** 标注是这一类、模型说是别的类 */
  wrong: number
  /** 标注和模型都是这一类、但框没对齐 */
  shifted: number
}

/** 对所选视频里已标注的帧做的一次检查。 */
export interface LabelCheckJob {
  status: LabelCheckStatus
  /** GPU 或 CPU；模型加载完才有。 */
  device: string | null
  modelPath: string
  confidence: number
  iou: number
  videoKeys: string[]
  /** 要比的帧数：所选视频里已标注的帧。 */
  total: number
  done: number
  /** 其中和模型对不上的帧数。 */
  differing: number
  /** 其中图片或标注文件读不出来、没有比的帧数。 */
  unreadable: number
  /** 比过的标注框数。 */
  boxes: number
  /** 模型里没有对应的类别：它们的标注框没有比。 */
  skippedClassIds: number[]
  skippedBoxes: number
  counts: Record<LabelDifferenceKind, number>
  /** 只有出现过的类别，按类别 id 排。 */
  classes: LabelCheckClass[]
  error: string | null
  startedAt: string
  finishedAt: string | null
}

export interface LabelCheck {
  choices: LabelCheckChoices
  /** 最近一次检查；后端启动后还没检查过时为 null。 */
  job: LabelCheckJob | null
}

/** 一帧里标注和模型对不上的一处。 */
export interface LabelDifference {
  kind: LabelDifferenceKind
  /** 标注的框；漏标的没有。 */
  label: Box | null
  /** 模型的框，带置信度；多标的没有。 */
  found: Box | null
  /** 两个框的重叠；只有一个框时为 null。 */
  iou: number | null
}

export interface LabelCheckFrame {
  videoKey: string
  index: number
  /** 这一帧差多少：各处差异的分量之和（漏标、类别不同按模型的置信度，多标算 1，没对齐按 1 − 重叠）。 */
  score: number
  /** 检查之后这一帧的标注改过了（或跳过、删掉了）：要重新检查才知道还差不差。 */
  changed: boolean
  differences: LabelDifference[]
}

/** 有差异的帧的一页，差得多的在前。 */
export interface LabelCheckFrames {
  /** 符合筛选的帧数。 */
  total: number
  offset: number
  frames: LabelCheckFrame[]
}

/** 只看哪些帧；null：不限。kind 和 classId 都给时，要同一处差异两样都符合。 */
export interface LabelCheckFilter {
  kind: LabelDifferenceKind | null
  classId: number | null
  videoKey: string | null
}

export const NO_CHECK_FILTER: LabelCheckFilter = { kind: null, classId: null, videoKey: null }

const STATUSES: readonly LabelCheckStatus[] = ['loading', 'running', 'finished', 'cancelled', 'failed']

function toChoices(value: unknown): LabelCheckChoices | null {
  const body = untrusted<LabelCheckChoicesWire>(value)
  const confidence = asFiniteNumber(body?.confidence)
  const iou = asFiniteNumber(body?.iou)
  if (!body || confidence === null || iou === null) return null
  return { modelPath: asText(body.model_path) ?? '', confidence, iou }
}

function toClass(value: unknown): LabelCheckClass | null {
  const body = untrusted<LabelCheckClassWire>(value)
  const classId = asCount(body?.class_id)
  if (!body || classId === null) return null
  return {
    classId,
    labels: asCount(body.labels) ?? 0,
    missing: asCount(body.missing) ?? 0,
    extra: asCount(body.extra) ?? 0,
    wrong: asCount(body.wrong) ?? 0,
    shifted: asCount(body.shifted) ?? 0,
  }
}

function toJob(value: unknown): LabelCheckJob | null {
  const body = untrusted<LabelCheckJobWire>(value)
  const status = asOneOf(body?.status, STATUSES)
  const startedAt = asText(body?.started_at)
  if (!body || !status || !startedAt || !Array.isArray(body.video_keys) || !Array.isArray(body.classes)) return null
  const classes = (body.classes as unknown[]).map(toClass)
  // 少了一类，汇总就对不上各类的数了
  if (classes.some(entry => entry === null)) return null
  const counts = untrusted<Record<LabelDifferenceKind, number>>(body.counts)
  return {
    status,
    startedAt,
    device: asText(body.device),
    modelPath: asText(body.model_path) ?? '',
    confidence: asFiniteNumber(body.confidence) ?? 0,
    iou: asFiniteNumber(body.iou) ?? IOU_RANGE.fallback,
    videoKeys: body.video_keys.filter((entry): entry is string => typeof entry === 'string'),
    total: asCount(body.total) ?? 0,
    done: asCount(body.done) ?? 0,
    differing: asCount(body.differing) ?? 0,
    unreadable: asCount(body.unreadable) ?? 0,
    boxes: asCount(body.boxes) ?? 0,
    skippedClassIds: Array.isArray(body.skipped_class_ids) ? body.skipped_class_ids.flatMap(id => asCount(id) ?? []) : [],
    skippedBoxes: asCount(body.skipped_boxes) ?? 0,
    counts: {
      missing: asCount(counts?.missing) ?? 0,
      extra: asCount(counts?.extra) ?? 0,
      class: asCount(counts?.class) ?? 0,
      shifted: asCount(counts?.shifted) ?? 0,
    },
    classes: classes as LabelCheckClass[],
    error: asText(body.error),
    finishedAt: asText(body.finished_at),
  }
}

export function toLabelCheck(value: unknown): LabelCheck | null {
  const body = untrusted<LabelCheckResponseWire>(value)
  const choices = toChoices(body?.choices)
  if (!body || !choices) return null
  const job = toJob(body.job)
  return body.job !== null && body.job !== undefined && job === null ? null : { choices, job }
}

/** 一处差异；该有的框没有（或读不出来）时为 null：漏标要有模型的框，多标要有标注的框，另外两种两个都要。 */
function toDifference(value: unknown): LabelDifference | null {
  const body = untrusted<LabelCheckDifferenceWire>(value)
  const kind = asOneOf(body?.kind, DIFFERENCE_KINDS)
  if (!body || !kind) return null
  const label = body.label === null || body.label === undefined ? null : toBox(body.label)
  const found = body.found === null || body.found === undefined ? null : toBox(body.found)
  if (kind !== 'missing' && label === null) return null
  if (kind !== 'extra' && found === null) return null
  return { kind, label: kind === 'missing' ? null : label, found: kind === 'extra' ? null : found, iou: asFiniteNumber(body.iou) }
}

function toFrame(value: unknown): LabelCheckFrame | null {
  const body = untrusted<LabelCheckFrameWire>(value)
  const videoKey = asText(body?.video_key)
  const index = asCount(body?.index)
  if (!body || !videoKey || index === null || !Array.isArray(body.differences)) return null
  const differences = (body.differences as unknown[]).map(toDifference)
  // 一处读不出来就整个不要：少画一处，人会以为这一帧只差那么多
  if (differences.some(entry => entry === null)) return null
  return {
    videoKey, index, differences: differences as LabelDifference[],
    score: asFiniteNumber(body.score) ?? 0,
    changed: body.changed === true,
  }
}

export function toLabelCheckFrames(value: unknown): LabelCheckFrames | null {
  const body = untrusted<LabelCheckFramesResponseWire>(value)
  const total = asCount(body?.total)
  if (!body || total === null || !Array.isArray(body.frames)) return null
  const frames = (body.frames as unknown[]).map(toFrame)
  if (frames.some(entry => entry === null)) return null
  return { total, offset: asCount(body.offset) ?? 0, frames: frames as LabelCheckFrame[] }
}

export function toStartRequest({ modelPath, confidence, iou }: LabelCheckChoices, videoKeys: readonly string[]): StartLabelCheckRequestWire {
  return { model_path: modelPath, confidence, iou, video_keys: [...videoKeys] }
}

/** 读有差异的帧时地址里的参数。 */
export function framesQuery(filter: LabelCheckFilter, offset: number, limit: number): string {
  const params = new URLSearchParams()
  if (filter.kind !== null) params.set('kind', filter.kind)
  if (filter.classId !== null) params.set('class_id', String(filter.classId))
  if (filter.videoKey !== null) params.set('video_key', filter.videoKey)
  params.set('offset', String(offset))
  params.set('limit', String(limit))
  return params.toString()
}

/** 模型在加载，或者正在一帧一帧地比。 */
export function isCheckingLabels(job: LabelCheckJob | null | undefined): boolean {
  return job?.status === 'loading' || job?.status === 'running'
}

/** 一个类别一共有多少处差异。 */
export function classDifferences(entry: LabelCheckClass): number {
  return entry.missing + entry.extra + entry.wrong + entry.shifted
}

/** 一共有多少处差异。 */
export function totalDifferences(job: LabelCheckJob): number {
  return DIFFERENCE_KINDS.reduce((sum, kind) => sum + job.counts[kind], 0)
}
