/**
 * Frames picked in the list to be deleted together. 列表里的帧可以来自几个视频，所以按 frameId（视频/帧号）记；
 * 逻辑本身不管记的是什么。
 */
export interface Selection<T> {
  picked: ReadonlySet<T>
  /** The frame clicked last: where a Shift+click range starts. */
  anchor: T | null
}

export const EMPTY_SELECTION: Selection<never> = { picked: new Set(), anchor: null }

function put<T>(picked: Set<T>, item: T, on: boolean): void {
  if (on) picked.add(item)
  else picked.delete(item)
}

/**
 * A click on a frame of the list picks it, or puts it back. With Shift, every shown frame from the one clicked
 * before up to this one gets the same, so a run of frames takes two clicks. `shown`: the list as it is shown.
 */
export function toggle<T>(selection: Selection<T>, item: T, shown: readonly T[], range: boolean): Selection<T> {
  const on = !selection.picked.has(item)
  const picked = new Set(selection.picked)
  const from = range && selection.anchor !== null ? shown.indexOf(selection.anchor) : -1
  const to = shown.indexOf(item)
  if (from >= 0 && to >= 0) {
    for (let position = Math.min(from, to); position <= Math.max(from, to); position++) put(picked, shown[position], on)
  } else {
    put(picked, item, on)
  }
  return { picked, anchor: item }
}

/** 全选: picks every shown frame; when they are all picked already, puts them all back. */
export function toggleAll<T>(selection: Selection<T>, shown: readonly T[]): Selection<T> {
  const all = shown.length > 0 && shown.every(item => selection.picked.has(item))
  const picked = new Set(selection.picked)
  for (const item of shown) put(picked, item, !all)
  return { picked, anchor: null }
}

/** The picked frames among the shown ones, in list order: only those are deleted, never one hidden by the filter. */
export function pickedShown<T>(selection: Selection<T>, shown: readonly T[]): T[] {
  return shown.filter(item => selection.picked.has(item))
}

/** Where to go when the open frame was deleted: the next frame left, else the one before; null when none is. */
export function nextAfterDelete(remaining: readonly number[], deleted: number): number | null {
  return remaining.find(index => index > deleted) ?? remaining.findLast(index => index < deleted) ?? null
}
