import { STEP_MS, blankStep, type WhackFlowStep, type WhackPoint } from '../../entities/whack'

/** Further than this (screen pixels) from where the button went down: a swipe, not a tap. */
export const DRAG_PX = 8
/** Held at least this long without moving: a long press, kept as how long the tap is held. */
export const LONG_PRESS_MS = 500

/** Which end of a step is dragged: from (a tap's only point), or to (where a swipe ends). */
export type Handle = 'from' | 'to'

function clamp(value: number, low: number, high: number): number {
  return Math.min(high, Math.max(low, value))
}

/** A fraction of the frame, inside it, to 4 decimals (finer than a pixel). */
export function fraction(value: number): number {
  return Math.round(clamp(value, 0, 1) * 10_000) / 10_000
}

/** A gesture made on the picture while recording, as the step that does it on the device. */
export function gestureStep(from: WhackPoint, to: WhackPoint, heldMs: number, movedPx: number): WhackFlowStep {
  const ms = Math.round(heldMs / 10) * 10
  if (movedPx >= DRAG_PX) {
    const [low, high] = STEP_MS.swipe
    return { ...blankStep('swipe', from), x2: to.x, y2: to.y, ms: clamp(ms, low, high) }
  }
  return { ...blankStep('tap', from), ms: ms >= LONG_PRESS_MS ? Math.min(ms, STEP_MS.tap[1]) : 0 }
}

/** A tap or swipe with one of its ends dragged to point. */
export function moveHandle(step: WhackFlowStep, handle: Handle, point: WhackPoint): WhackFlowStep {
  if (step.kind === 'swipe') {
    return handle === 'to' ? { ...step, x2: point.x, y2: point.y } : { ...step, x: point.x, y: point.y }
  }
  return { ...step, x: point.x, y: point.y, x2: point.x, y2: point.y }
}

/**
 * The selected step put where it was shown on the picture: a tap where the button came up; a swipe from where it went
 * down to where it came up, or, clicked without dragging, moved to start there the way it went before.
 */
export function placeStep(step: WhackFlowStep, from: WhackPoint, to: WhackPoint, movedPx: number): WhackFlowStep {
  if (step.kind !== 'swipe') return moveHandle(step, 'from', to)
  if (movedPx >= DRAG_PX) return { ...step, x: from.x, y: from.y, x2: to.x, y2: to.y }
  return {
    ...step, x: from.x, y: from.y, x2: fraction(from.x + step.x2 - step.x), y2: fraction(from.y + step.y2 - step.y),
  }
}

/** The list with the entry at index moved by delta places; the same list when it cannot move. */
export function moveEntry<T>(list: readonly T[], index: number, delta: number): T[] {
  const target = index + delta
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) return [...list]
  const next = [...list]
  const [entry] = next.splice(index, 1)
  next.splice(target, 0, entry)
  return next
}

/** The step's index after a step was taken out at removed, or null when it was that one. */
export function indexAfterRemoval(index: number | null, removed: number): number | null {
  if (index === null || index === removed) return null
  return index > removed ? index - 1 : index
}

/** Arrowhead at the end of a swipe drawn from (x1, y1) to (x2, y2): the points of the triangle. */
export function arrowHead(x1: number, y1: number, x2: number, y2: number, size: number): string {
  const length = Math.hypot(x2 - x1, y2 - y1)
  if (length < 1e-6) return ''
  const ux = (x2 - x1) / length
  const uy = (y2 - y1) / length
  const baseX = x2 - ux * size
  const baseY = y2 - uy * size
  const half = size * 0.6
  const points = [[x2, y2], [baseX - uy * half, baseY + ux * half], [baseX + uy * half, baseY - ux * half]]
  return points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
}
