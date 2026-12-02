import type { VideoLimitsWire, WorkspaceResponseWire } from '../../shared/api'
import { asCount, asFiniteNumber, asText, untrusted } from '../../shared/lib'

/** What the backend accepts as an upload. */
export interface VideoLimits {
  /** Lower case, without the dot. */
  extensions: string[]
  maxVideoBytes: number
  maxFramesPerVideo: number
  defaultIntervalSeconds: number
  minIntervalSeconds: number
  maxIntervalSeconds: number
}

/** The save directory: frames, labels and the dataset files are written there. */
export interface Workspace {
  path: string
  /** False: no other endpoint works until another directory is chosen. */
  available: boolean
  problem: string | null
  freeBytes: number | null
  limits: VideoLimits
}

function toLimits(value: unknown): VideoLimits | null {
  const body = untrusted<VideoLimitsWire>(value)
  const maxVideoBytes = asCount(body?.max_video_bytes)
  const maxFramesPerVideo = asCount(body?.max_frames_per_video)
  const defaultIntervalSeconds = asFiniteNumber(body?.default_interval_seconds)
  const minIntervalSeconds = asFiniteNumber(body?.min_interval_seconds)
  const maxIntervalSeconds = asFiniteNumber(body?.max_interval_seconds)
  if (!body || !Array.isArray(body.extensions) || maxVideoBytes === null || maxFramesPerVideo === null
    || defaultIntervalSeconds === null || minIntervalSeconds === null || maxIntervalSeconds === null) return null
  return {
    extensions: body.extensions.filter((entry): entry is string => typeof entry === 'string'),
    maxVideoBytes, maxFramesPerVideo, defaultIntervalSeconds, minIntervalSeconds, maxIntervalSeconds,
  }
}

export function toWorkspace(value: unknown): Workspace | null {
  const body = untrusted<WorkspaceResponseWire>(value)
  const path = asText(body?.path)
  const limits = toLimits(body?.limits)
  if (!body || !path || !limits) return null
  return {
    path,
    available: body.available === true,
    problem: asText(body.problem),
    freeBytes: asCount(body.free_bytes),
    limits,
  }
}
