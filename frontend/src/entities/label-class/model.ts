import type { ClassItemWire, ClassListResponseWire, ClassUsageResponseWire } from '../../shared/api'
import { asCount, asText, untrusted } from '../../shared/lib'

/** One line of classes.txt; its position is the YOLO class id. */
export interface LabelClass {
  id: number
  name: string
}

export function toLabelClasses(value: unknown): LabelClass[] | null {
  const body = untrusted<ClassListResponseWire>(value)
  if (!Array.isArray(body?.classes)) return null
  const classes: LabelClass[] = []
  for (const entry of body.classes) {
    const item = untrusted<ClassItemWire>(entry)
    const id = asCount(item?.id)
    const name = asText(item?.name)
    if (id === null || !name) return null // a gap would show boxes under the wrong name
    classes.push({ id, name })
  }
  return classes
}

/** Class id → number of boxes; classes without boxes are missing. */
export function toClassUsage(value: unknown): ReadonlyMap<number, number> | null {
  const boxes = untrusted<Record<string, unknown>>(untrusted<ClassUsageResponseWire>(value)?.boxes)
  if (!boxes) return null
  return new Map(Object.entries(boxes).map(([id, count]) => [Number(id), asCount(count) ?? 0]))
}

/** Bright enough to stand out on photos, and far apart from their neighbours. */
const PALETTE = [
  '#ff3b30', '#0a84ff', '#34c759', '#ff9f0a', '#bf5af2', '#00c7be',
  '#ffd60a', '#ff2d92', '#5e5ce6', '#a2845e', '#64d2ff', '#9be000',
  '#ff4fd8', '#ff6d00', '#12a178', '#afb42b', '#ff375f', '#1de9b6',
  '#ff8a65', '#00a0d2',
] as const

/** Ids never change, so neither does the colour of a class. */
export function classColor(id: number): string {
  return PALETTE[id % PALETTE.length]
}

/** Black or white, whichever reads better on classColor(id). */
export function classTextColor(id: number): string {
  const value = Number.parseInt(classColor(id).slice(1), 16)
  const luminance = 0.299 * (value >> 16) + 0.587 * ((value >> 8) & 255) + 0.114 * (value & 255)
  return luminance > 150 ? '#111' : '#fff'
}

export function className(classes: readonly LabelClass[], id: number): string {
  return classes.find(entry => entry.id === id)?.name ?? `类别 ${id}（未定义）`
}
