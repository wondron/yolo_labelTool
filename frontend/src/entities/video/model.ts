import type {
  DeleteFramesResponseWire, FrameStatusWire, VideoItemWire, VideoListResponseWire, VideoResponseWire, VideoStatusWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

export type VideoStatus = VideoStatusWire

export interface Video {
  /** Also the folder name under images/ and labels/. */
  key: string
  name: string
  sizeBytes: number
  width: number
  height: number
  /** 0: the file does not say. */
  fps: number
  /** 0: the file does not say. */
  durationSeconds: number
  intervalSeconds: number
  importedAt: string
  status: VideoStatus
  /** 0..1 of the extraction. */
  progress: number
  /** Frames the latest import added; null after the backend was restarted. */
  added: number | null
  error: string | null
  warning: string | null
  frameCount: number
  doneCount: number
  /** Labelled by a model, waiting for a person to confirm. */
  suggestedCount: number
  skippedCount: number
  coverIndex: number | null
  /**
   * whack_lowconf：打地鼠的低置信度截图；whack_uncertain：打地鼠记成不确定的动物的画面。都是每次点击一个，
   * 不是视频文件。null：导入的视频。
   */
  source: VideoSource | null
}

export type VideoSource = 'whack_lowconf' | 'whack_uncertain'
// 后端还有 whack_clip（打地鼠「保留数据」存下的片段）：这里不列，读成 null，页面上片段照旧和导入的视频一样显示
const SOURCES: readonly VideoSource[] = ['whack_lowconf', 'whack_uncertain']

const STATUSES: readonly VideoStatus[] = ['queued', 'extracting', 'ready', 'failed', 'interrupted']

export const VIDEO_STATUS_TEXT: Record<VideoStatus, string> = {
  queued: '等待抽帧',
  extracting: '正在抽帧',
  ready: '抽帧完成',
  failed: '抽帧失败',
  interrupted: '抽帧中断',
}

export function toVideo(value: unknown): Video | null {
  const body = untrusted<VideoItemWire>(value)
  const key = asText(body?.key)
  const status = asOneOf(body?.status, STATUSES)
  if (!body || !key || !status) return null
  return {
    key,
    name: asText(body.name) ?? key,
    sizeBytes: asCount(body.size_bytes) ?? 0,
    width: asCount(body.width) ?? 0,
    height: asCount(body.height) ?? 0,
    fps: asFiniteNumber(body.fps) ?? 0,
    durationSeconds: asFiniteNumber(body.duration_seconds) ?? 0,
    intervalSeconds: asFiniteNumber(body.interval_seconds) ?? 0,
    importedAt: asText(body.imported_at) ?? '',
    status,
    progress: asFiniteNumber(body.progress) ?? 0,
    added: asCount(body.added),
    error: asText(body.error),
    warning: asText(body.warning),
    frameCount: asCount(body.frame_count) ?? 0,
    doneCount: asCount(body.done_count) ?? 0,
    suggestedCount: asCount(body.suggested_count) ?? 0,
    skippedCount: asCount(body.skipped_count) ?? 0,
    coverIndex: asCount(body.cover_index),
    source: asOneOf(body.source, SOURCES),
  }
}

/** 打地鼠's 低置信度截图 of one session: pictures, not frames of a video file. */
export function isLowconfVideo(video: Video): boolean {
  return video.source === 'whack_lowconf'
}

/** 打地鼠一次点击里记成不确定的动物的画面：也不是视频文件里的帧。 */
export function isUncertainVideo(video: Video): boolean {
  return video.source === 'whack_uncertain'
}

/** 打地鼠存下的画面（不是视频文件里的帧）是哪一种，写在名字下面；导入的视频为 null。 */
export function pictureSourceText(video: Video): string | null {
  if (isLowconfVideo(video)) return '打地鼠低置信度截图'
  if (isUncertainVideo(video)) return '打地鼠不确定的画面'
  return null
}

export function toVideoList(value: unknown): Video[] | null {
  const body = untrusted<VideoListResponseWire>(value)
  if (!Array.isArray(body?.videos)) return null
  return body.videos.flatMap(entry => toVideo(entry) ?? [])
}

export function toVideoDetail(value: unknown): Video | null {
  return toVideo(untrusted<VideoResponseWire>(value)?.video)
}

export interface DeletedFrames {
  /** How many of the frames were still there. */
  deleted: number
  /** The video with its counts after deleting. */
  video: Video
}

export function toDeletedFrames(value: unknown): DeletedFrames | null {
  const body = untrusted<DeleteFramesResponseWire>(value)
  const deleted = asCount(body?.deleted)
  const video = toVideo(body?.video)
  if (deleted === null || !video) return null
  return { deleted, video }
}

/** Frames are still being added. */
export function isExtracting(video: Pick<Video, 'status'>): boolean {
  return video.status === 'queued' || video.status === 'extracting'
}

/** Frames without any annotation, not even a suggested one. */
export function pendingCount({ frameCount, doneCount, suggestedCount, skippedCount }: Video): number {
  return Math.max(0, frameCount - doneCount - suggestedCount - skippedCount)
}

/** The same video after one of its frames went from one status to another. */
export function withFrameMoved(video: Video, from: FrameStatusWire, to: FrameStatusWire): Video {
  const change = (status: FrameStatusWire) => Number(status === to) - Number(status === from)
  return {
    ...video,
    doneCount: video.doneCount + change('done'),
    suggestedCount: video.suggestedCount + change('suggested'),
    skippedCount: video.skippedCount + change('skipped'),
  }
}

/** How many frames a video of this length gives; the backend counts the same way. */
export function expectedFrames(durationSeconds: number, intervalSeconds: number): number {
  return Math.ceil(durationSeconds / intervalSeconds - 1e-6)
}
