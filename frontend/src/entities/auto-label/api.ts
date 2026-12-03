import { checked, requestJson } from '../../shared/api'
import {
  toAutoLabel, toFrameCount, toModelInfo, toStartRequest, type AutoLabel, type AutoLabelChoices, type ModelInfo,
} from './model'

/** Last choices and the progress of the run. */
export async function getAutoLabel(signal?: AbortSignal): Promise<AutoLabel> {
  const action = '读取自动标注状态'
  return checked(toAutoLabel(await requestJson('/api/auto-label', { signal, action })), action)
}

/** The classes of an ONNX model on the backend's machine; fails with the reason when it cannot be used. */
export async function readModel(path: string, signal?: AbortSignal): Promise<ModelInfo> {
  const action = '读取模型'
  return checked(toModelInfo(await requestJson('/api/auto-label/model', { method: 'POST', json: { model_path: path }, signal, action })), action)
}

/** Resolves as soon as the run has started; frames a person annotated or skipped are not touched. */
export async function startAutoLabel(choices: AutoLabelChoices, videoKeys: string[]): Promise<AutoLabel> {
  const action = '自动标注'
  return checked(toAutoLabel(await requestJson('/api/auto-label', { method: 'POST', json: toStartRequest(choices, videoKeys), action })), action)
}

/** The run ends after the frame it is at; what it found stays. */
export async function stopAutoLabel(): Promise<AutoLabel> {
  const action = '停止自动标注'
  return checked(toAutoLabel(await requestJson('/api/auto-label', { method: 'DELETE', action })), action)
}

/** Accept every suggestion of a video as it is; resolves to the number of frames. */
export async function confirmSuggestions(key: string): Promise<number> {
  const action = '确认自动标注'
  return checked(toFrameCount(await requestJson(`/api/videos/${encodeURIComponent(key)}/suggestions/confirm`, { method: 'POST', action })), action)
}

/** Throw away every suggestion of a video; resolves to the number of frames. */
export async function clearSuggestions(key: string): Promise<number> {
  const action = '清除自动标注'
  return checked(toFrameCount(await requestJson(`/api/videos/${encodeURIComponent(key)}/suggestions`, { method: 'DELETE', action })), action)
}
