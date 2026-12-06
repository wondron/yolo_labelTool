import { checked, requestJson } from '../../shared/api'
import {
  toDetectTapJob, toDetectTapPreviewResponse, toDetectTapState, toPreviewRequest, toRunRequest, withJob,
  type DetectTapJob, type DetectTapPreviewParams, type DetectTapRunParams, type DetectTapState,
} from './model'

/** Defaults, device, preview, latest job; incremental logs when sinceLine > 0. */
export async function getDetectTap(
  sinceLine?: number,
  previous?: DetectTapState | null,
  signal?: AbortSignal,
): Promise<DetectTapState> {
  const action = '读取检测并点击状态'
  const path = sinceLine !== undefined && sinceLine > 0
    ? `/api/detect-tap?${new URLSearchParams({ since_line: String(sinceLine) })}`
    : '/api/detect-tap'
  return checked(toDetectTapState(await requestJson(path, { signal, action }), previous ?? null), action)
}

export async function postDetectTapPreview(params: DetectTapPreviewParams = {}): Promise<{
  preview: NonNullable<DetectTapState['preview']>
  device: DetectTapState['device']
}> {
  const action = '截屏并检测'
  return checked(toDetectTapPreviewResponse(await requestJson('/api/detect-tap/preview', {
    method: 'POST', json: toPreviewRequest(params), action,
  })), action)
}

export async function startDetectTap(params: DetectTapRunParams): Promise<DetectTapJob> {
  const action = '开始点击'
  return checked(toDetectTapJob((await requestJson('/api/detect-tap/run', {
    method: 'POST', json: toRunRequest(params), action,
  }) as { job?: unknown }).job), action)
}

export async function stopDetectTap(): Promise<DetectTapJob | null> {
  const action = '取消点击'
  const body = await requestJson('/api/detect-tap', { method: 'DELETE', action }) as { job?: unknown }
  if (body.job === null || body.job === undefined) return null
  return checked(toDetectTapJob(body.job), action)
}

export function applyDetectTapJob(
  state: DetectTapState | null,
  job: DetectTapJob | null,
): DetectTapState | null {
  return withJob(state, job)
}
