/** Frames picked in the list to be deleted together, by frame number. */
export interface Selection {
  picked: ReadonlySet<number>
  /** The frame clicked last: where a Shift+click range starts. */
  anchor: number | null
}

export const EMPTY_SELECTION: Selection = { picked: new Set(), anchor: null }

function put(picked: Set<number>, index: number, on: boolean): void {
  if (on) picked.add(index)
  else picked.delete(index)
}

/**
 * A click on a frame of the list picks it, or puts it back. With Shift, every shown frame from the one clicked
 * before up to this one gets the same, so a run of frames takes two clicks. `shown`: the list as it is shown.
 */
export function toggle(selection: Selection, index: number, shown: readonly number[], range: boolean): Selection {
  const on = !selection.picked.has(index)
  const picked = new Set(selection.picked)
  const from = range && selection.anchor !== null ? shown.indexOf(selection.anchor) : -1
  const to = shown.indexOf(index)
  if (from >= 0 && to >= 0) {
    for (let position = Math.min(from, to); position <= Math.max(from, to); position++) put(picked, shown[position], on)
  } else {
    put(picked, index, on)
  }
  return { picked, anchor: index }
}

/** 全选: picks every shown frame; when they are all picked already, puts them all back. */
export function toggleAll(selection: Selection, shown: readonly number[]): Selection {
  const all = shown.length > 0 && shown.every(index => selection.picked.has(index))
  const picked = new Set(selection.picked)
  for (const index of shown) put(picked, index, !all)
  return { picked, anchor: null }
}

/** The picked frames among the shown ones, in list order: only those are deleted, never one hidden by the filter. */
export function pickedShown(selection: Selection, shown: readonly number[]): number[] {
  return shown.filter(index => selection.picked.has(index))
}

/** Where to go when the open frame was deleted: the next frame left, else the one before; null when none is. */
export function nextAfterDelete(remaining: readonly number[], deleted: number): number | null {
  return remaining.find(index => index > deleted) ?? remaining.findLast(index => index < deleted) ?? null
}
