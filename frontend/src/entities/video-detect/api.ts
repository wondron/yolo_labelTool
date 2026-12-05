import { checked, requestJson, uploadFile } from '../../shared/api'
import {
  toStartVideoDetectRequest, toVideoDetectJob, toVideoDetectSourceResponse, toVideoDetectState,
  withJob, type StartVideoDetectParams, type VideoDetectJob, type VideoDetectSource, type VideoDetectState,
} from './model'

/** Defaults, source, latest job, and (when sinceLine > 0) incremental log lines merged via previous. */
export async function getVideoDetect(
  sinceLine?: number,
  previous?: VideoDetectState | null,
  signal?: AbortSignal,
): Promise<VideoDetectState> {
  const action = '读取检测展示状态'
  const path = sinceLine !== undefined && sinceLine > 0
    ? `/api/video-detect?${new URLSearchParams({ since_line: String(sinceLine) })}`
    : '/api/video-detect'
  return checked(toVideoDetectState(await requestJson(path, { signal, action }), previous ?? null), action)
}

export async function uploadVideoDetectSource(
  file: File,
  onProgress: (fraction: number) => void,
  signal: AbortSignal,
): Promise<VideoDetectSource> {
  const action = '上传测试视频'
  const query = new URLSearchParams({ name: file.name })
  return checked(toVideoDetectSourceResponse(await uploadFile('/api/video-detect/source', file, {
    query, onProgress, signal, action,
  })), action)
}

export async function deleteVideoDetectSource(): Promise<string | null> {
  const action = '删除测试视频'
  const body = await requestJson('/api/video-detect/source', { method: 'DELETE', action }) as { deleted?: unknown }
  return typeof body.deleted === 'string' ? body.deleted : null
}

export async function startVideoDetect(params: StartVideoDetectParams): Promise<VideoDetectJob> {
  const action = '开始检测'
  return checked(toVideoDetectJob((await requestJson('/api/video-detect', {
    method: 'POST', json: toStartVideoDetectRequest(params), action,
  }) as { job?: unknown }).job), action)
}

export async function stopVideoDetect(): Promise<VideoDetectJob | null> {
  const action = '停止检测'
  const body = await requestJson('/api/video-detect', { method: 'DELETE', action }) as { job?: unknown }
  if (body.job === null || body.job === undefined) return null
  return checked(toVideoDetectJob(body.job), action)
}

/** Apply a start/stop answer onto the current page state (keeps accumulated logs). */
export function applyVideoDetectJob(
  state: VideoDetectState | null,
  job: VideoDetectJob | null,
): VideoDetectState | null {
  return withJob(state, job)
}
