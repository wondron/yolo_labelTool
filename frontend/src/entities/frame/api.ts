import { apiUrl, checked, requestJson } from '../../shared/api'
import { toAnnotation, toFrames, toSaveRequest, type Annotation, type Box, type Frame, type FrameStatus } from './model'

function framePath(key: string, index: number, resource: string): string {
  return `/api/videos/${encodeURIComponent(key)}/frames/${index}/${resource}`
}

export function frameImageUrl(key: string, index: number): string {
  return apiUrl(framePath(key, index, 'image'))
}

export function frameThumbUrl(key: string, index: number): string {
  return apiUrl(framePath(key, index, 'thumb'))
}

/** Every frame of a video, in time order. */
export async function listFrames(key: string, signal?: AbortSignal): Promise<Frame[]> {
  const action = '读取帧列表'
  return checked(toFrames(await requestJson(`/api/videos/${encodeURIComponent(key)}/frames`, { signal, action })), action)
}

export async function getAnnotation(key: string, index: number, signal?: AbortSignal): Promise<Annotation> {
  const action = '读取标注'
  return checked(toAnnotation(await requestJson(framePath(key, index, 'annotation'), { signal, action })), action)
}

/** Replaces the annotation; FRAME_CONFLICT when the files changed since `version` was read. */
export async function saveAnnotation(
  key: string, index: number, version: string, status: FrameStatus, boxes: readonly Box[],
): Promise<Annotation> {
  const action = '保存标注'
  const json = toSaveRequest(version, status, boxes)
  return checked(toAnnotation(await requestJson(framePath(key, index, 'annotation'), { method: 'PUT', json, action })), action)
}
