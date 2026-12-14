import { checked, requestJson } from '../../shared/api'
import {
  framesQuery, toChangeRequest, toLabelCheck, toLabelCheckFrameChange, toLabelCheckFrames, toStartRequest,
  type LabelCheck, type LabelCheckChoices, type LabelCheckFilter, type LabelCheckFrameChange, type LabelCheckFrames,
  type LabelFixAction,
} from './model'

/** 先填上的设置，和最近一次检查的进度、汇总。 */
export async function getLabelCheck(signal?: AbortSignal): Promise<LabelCheck> {
  const action = '读取标注质检状态'
  return checked(toLabelCheck(await requestJson('/api/label-check', { signal, action })), action)
}

/** 一开始就返回；检查本身不写任何标注文件。自动标注、检测展示在进行或打地鼠连着设备时后端会拒绝。 */
export async function startLabelCheck(choices: LabelCheckChoices, videoKeys: readonly string[]): Promise<LabelCheck> {
  const action = '开始标注质检'
  return checked(toLabelCheck(await requestJson('/api/label-check', { method: 'POST', json: toStartRequest(choices, videoKeys), action })), action)
}

/** 比完手上这一帧就停，已比出的结果保留。 */
export async function stopLabelCheck(): Promise<LabelCheck> {
  const action = '停止标注质检'
  return checked(toLabelCheck(await requestJson('/api/label-check', { method: 'DELETE', action })), action)
}

const CHANGE_ACTIONS: Record<LabelFixAction, string> = { apply: '按模型改标注', keep: '标明不改', undo: '撤销' }

/**
 * 处理一帧的几处差异（ids 不给：这一帧里能做这个动作的每一处）。apply 和撤销 apply 会改这一帧的标注文件；keep 只
 * 记在这次检查的结果里。指的那一处已经处理过，或标注在别处改了、那一处不在了：后端拒绝（409），什么都不改。
 */
export async function changeLabelCheckFrame(
  videoKey: string, index: number, action: LabelFixAction, ids?: readonly number[],
): Promise<LabelCheckFrameChange> {
  const text = CHANGE_ACTIONS[action]
  const path = `/api/label-check/frames/${encodeURIComponent(videoKey)}/${index}`
  return checked(toLabelCheckFrameChange(await requestJson(path, { method: 'POST', json: toChangeRequest(action, ids), action: text })), text)
}

/** 最近一次检查里和模型对不上的帧，差得多的在前；检查进行中读到的是已比出的。 */
export async function listLabelCheckFrames(
  filter: LabelCheckFilter, offset: number, limit: number, signal?: AbortSignal,
): Promise<LabelCheckFrames> {
  const action = '读取有差异的帧'
  const path = `/api/label-check/frames?${framesQuery(filter, offset, limit)}`
  return checked(toLabelCheckFrames(await requestJson(path, { signal, action })), action)
}
