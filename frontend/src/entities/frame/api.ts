import { apiUrl, checked, requestJson } from '../../shared/api'
import {
  toAnnotation, toDetectRequest, toFrameDetection, toFrames, toSaveRequest,
  type Annotation, type Box, type DetectModel, type Frame, type FrameDetection, type FrameStatus,
} from './model'

function framePath(key: string, index: number, resource: string): string {
  return `/api/videos/${encodeURIComponent(key)}/frames/${index}/${resource}`
}

export function frameImageUrl(key: string, index: number): string {
  return apiUrl(framePath(key, index, 'image'))
}

export function frameThumbUrl(key: string, index: number): string {
  return apiUrl(framePath(key, index, 'thumb'))
}

/**
 * 一个视频的全部帧，按时间顺序。classes：同时要每一帧的框用到的类别（按类别筛选时用）；后端要逐个读标注文件，
 * 比不要慢得多。
 */
export async function listFrames(key: string, signal?: AbortSignal, classes = false): Promise<Frame[]> {
  const action = classes ? '读取帧的类别' : '读取帧列表'
  const path = `/api/videos/${encodeURIComponent(key)}/frames${classes ? '?classes=true' : ''}`
  return checked(toFrames(await requestJson(path, { signal, action })), action)
}

export async function getAnnotation(key: string, index: number, signal?: AbortSignal): Promise<Annotation> {
  const action = '读取标注'
  return checked(toAnnotation(await requestJson(framePath(key, index, 'annotation'), { signal, action })), action)
}

/** What the model finds in the frame. Nothing is saved: the page decides what becomes of it. */
export async function detectFrame(key: string, index: number, model: DetectModel, signal?: AbortSignal): Promise<FrameDetection> {
  const action = '用模型标注这一帧'
  const json = toDetectRequest(model)
  return checked(toFrameDetection(await requestJson(framePath(key, index, 'detect'), { method: 'POST', json, signal, action })), action)
}

/** Replaces the annotation; FRAME_CONFLICT when the files changed since `version` was read. */
export async function saveAnnotation(
  key: string, index: number, version: string, status: FrameStatus, boxes: readonly Box[],
): Promise<Annotation> {
  const action = '保存标注'
  const json = toSaveRequest(version, status, boxes)
  return checked(toAnnotation(await requestJson(framePath(key, index, 'annotation'), { method: 'PUT', json, action })), action)
}
