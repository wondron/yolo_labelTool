import { checked, requestJson } from '../../shared/api'
import { toWorkspace, type Workspace } from './model'

export async function getWorkspace(signal?: AbortSignal): Promise<Workspace> {
  const action = '读取保存位置'
  return checked(toWorkspace(await requestJson('/api/workspace', { signal, action })), action)
}

/** Switch to another save directory on the backend's machine; it is created if missing. */
export async function chooseWorkspace(path: string): Promise<Workspace> {
  const action = '切换保存位置'
  return checked(toWorkspace(await requestJson('/api/workspace', { method: 'PUT', json: { path }, action })), action)
}
