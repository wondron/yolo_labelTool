import { expectedFrames } from '../../entities/video'
import type { VideoLimits } from '../../entities/workspace'
import { formatBytes } from '../../shared/lib'

/** pending: waiting for 开始上传; cancelled: stopped halfway, starts over when continued. */
export type UploadStatus = 'pending' | 'running' | 'success' | 'error' | 'cancelled'

export interface UploadJob {
  id: string
  file: File
  /** Object URL for the preview. */
  url: string
  /** Seconds; null while unknown, or when the browser cannot read the format (the backend often can). */
  duration: number | null
  status: UploadStatus
  /** 0..1 of the file sent. */
  progress: number
  error: string | null
  /** The video it became. */
  videoKey: string | null
}

/** Files that can be queued, and why the others cannot. Catches what the backend would refuse after a long upload. */
export function selectVideos(
  incoming: readonly File[],
  queued: readonly File[],
  limits: VideoLimits,
): { files: File[]; issues: string[] } {
  const identity = (file: File) => `${file.name}\n${file.size}\n${file.lastModified}`
  const known = new Set(queued.map(identity))
  const files: File[] = []
  const issues: string[] = []
  for (const file of incoming) {
    const extension = file.name.includes('.') ? file.name.split('.').at(-1)!.toLowerCase() : ''
    if (!limits.extensions.includes(extension)) issues.push(`${file.name}：不是支持的视频格式`)
    else if (file.size === 0) issues.push(`${file.name}：文件是空的`)
    else if (file.size > limits.maxVideoBytes) issues.push(`${file.name}：超过 ${formatBytes(limits.maxVideoBytes)} 的上限`)
    else if (known.has(identity(file))) issues.push(`${file.name}：已在列表中`)
    else {
      known.add(identity(file))
      files.push(file)
    }
  }
  return { files, issues }
}

export function canStart(job: UploadJob): boolean {
  return job.status === 'pending' || job.status === 'cancelled' || job.status === 'error'
}

/** Why this interval cannot be used, or null. */
export function intervalProblem(interval: number, limits: VideoLimits, jobs: readonly UploadJob[]): string | null {
  const { minIntervalSeconds: min, maxIntervalSeconds: max, maxFramesPerVideo: limit } = limits
  if (!Number.isFinite(interval) || interval < min || interval > max) return `请填写 ${min} 到 ${max} 之间的秒数`
  const longest = jobs.filter(canStart).reduce<UploadJob | null>(
    (found, job) => (job.duration ?? 0) > (found?.duration ?? 0) ? job : found, null,
  )
  if (!longest?.duration) return null
  const frames = expectedFrames(longest.duration, interval)
  if (frames <= limit) return null
  const smallest = Math.ceil(longest.duration / limit * 100) / 100
  return `「${longest.file.name}」会抽出约 ${frames} 帧，超过单个视频 ${limit} 帧的上限；请把间隔调到 ${smallest} 秒以上`
}
