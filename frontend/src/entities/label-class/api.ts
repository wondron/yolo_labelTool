import { checked, requestJson, type RequestOptions } from '../../shared/api'
import { toClassUsage, toLabelClasses, type LabelClass } from './model'

async function classesFrom(path: string, options: RequestOptions): Promise<LabelClass[]> {
  return checked(toLabelClasses(await requestJson(path, options)), options.action)
}

export function listClasses(signal?: AbortSignal): Promise<LabelClass[]> {
  return classesFrom('/api/classes', { signal, action: '读取类别' })
}

// Each write answers with the whole list, so the page never has to guess the new ids

export function addClass(name: string): Promise<LabelClass[]> {
  return classesFrom('/api/classes', { method: 'POST', json: { name }, action: '添加类别' })
}

export function renameClass(id: number, name: string): Promise<LabelClass[]> {
  return classesFrom(`/api/classes/${id}`, { method: 'PATCH', json: { name }, action: '修改类别' })
}

export function deleteClass(id: number): Promise<LabelClass[]> {
  return classesFrom(`/api/classes/${id}`, { method: 'DELETE', action: '删除类别' })
}

/** Reads every label file; takes a few seconds when there are many. */
export async function getClassUsage(signal?: AbortSignal): Promise<ReadonlyMap<number, number>> {
  const action = '统计标注框'
  return checked(toClassUsage(await requestJson('/api/classes/usage', { signal, action })), action)
}
