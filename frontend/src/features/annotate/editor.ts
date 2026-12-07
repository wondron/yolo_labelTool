import type { Box, FrameStatus } from '../../entities/frame'

/** A box on the canvas. The id exists only in the browser; label files have none. */
export interface EditorBox extends Box {
  readonly id: string
}

/** What a frame's annotation looks like at one moment. */
export interface Snapshot {
  readonly status: FrameStatus
  readonly boxes: readonly EditorBox[]
}

let lastBoxId = 0
export function editorBox(box: Box): EditorBox {
  return { ...box, id: `box-${++lastBoxId}` }
}

/** The state after the boxes were edited by hand: with boxes it is annotated, without any it is not. */
export function withBoxes(boxes: readonly EditorBox[]): Snapshot {
  return { status: boxes.length > 0 ? 'done' : 'pending', boxes }
}

/** Accept the boxes a model suggests as they are; the same snapshot when there is nothing to confirm. */
export function confirmSuggestion(current: Snapshot): Snapshot {
  return current.status === 'suggested' ? withBoxes(current.boxes) : current
}

/**
 * Skip a frame, or take it back. Boxes drawn by hand are kept either way; suggested ones are dropped,
 * or taking it back would confirm them.
 */
export function toggleSkipped({ status, boxes }: Snapshot): Snapshot {
  if (status === 'skipped') return withBoxes(boxes)
  return { status: 'skipped', boxes: status === 'suggested' ? [] : boxes }
}

/**
 * Put what a model found in place of the frame's annotation, whatever that was: found boxes wait to be
 * confirmed, nothing found leaves the frame unannotated. The same snapshot when that changes nothing.
 */
export function replaceWithDetection(current: Snapshot, boxes: readonly Box[]): Snapshot {
  if (boxes.length > 0) return { status: 'suggested', boxes: boxes.map(editorBox) }
  return current.status === 'pending' ? current : withBoxes([])
}

/** Add the boxes of another frame, leaving out those already there; the same snapshot when nothing is new. */
export function addBoxes(current: Snapshot, boxes: readonly Box[]): Snapshot {
  const same = (a: Box, b: Box) => a.classId === b.classId
    && a.x1 === b.x1 && a.y1 === b.y1 && a.x2 === b.x2 && a.y2 === b.y2
  const added = boxes.filter(box => !current.boxes.some(existing => same(existing, box)))
  return added.length > 0 ? withBoxes([...current.boxes, ...added.map(editorBox)]) : current
}

// -- undo / redo ------------------------------------------------------------------------------

export interface History {
  readonly past: readonly Snapshot[]
  readonly present: Snapshot
  readonly future: readonly Snapshot[]
}

const MAX_UNDO = 100

export function startHistory(present: Snapshot): History {
  return { past: [], present, future: [] }
}

export function record(history: History, next: Snapshot): History {
  if (next === history.present) return history
  return { past: [...history.past, history.present].slice(-MAX_UNDO), present: next, future: [] }
}

export function undo(history: History): History {
  const previous = history.past.at(-1)
  if (!previous) return history
  return { past: history.past.slice(0, -1), present: previous, future: [history.present, ...history.future] }
}

export function redo(history: History): History {
  const [next, ...future] = history.future
  if (!next) return history
  return { past: [...history.past, history.present], present: next, future }
}
