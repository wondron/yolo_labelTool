import type { WhackHolePoint } from '../../entities/whack'

/** Holes further apart in height than this (fractions of the frame) are in different rows. */
const ROW_GAP = 0.05
/** A cell takes this share of the room to the nearest hole in its row. */
const CELL_FILL = 0.9
const MIN_WIDTH = 0.1
const MAX_WIDTH = 0.3

export interface BoardCell {
  /** The middle of the cell across the board, 0..1. */
  x: number
  /** From the top, 0 … rows - 1. */
  row: number
}

export interface BoardGeometry {
  /** By hole number. */
  cells: readonly BoardCell[]
  rows: number
  /** Of every cell, as a fraction of the board width. */
  width: number
}

/**
 * The holes laid out as in the game: rows by height (3-4-3 for the default holes) and each hole across the board
 * where it is on the screen, so the holes of a row of three sit between those of the row of four.
 */
export function boardGeometry(points: readonly WhackHolePoint[]): BoardGeometry | null {
  if (points.length === 0) return null
  const rows: number[] = new Array<number>(points.length).fill(0)
  const byHeight = points.map((point, hole) => ({ hole, y: point.y })).sort((a, b) => a.y - b.y)
  let row = 0
  byHeight.forEach((entry, index) => {
    if (index > 0 && entry.y - byHeight[index - 1].y > ROW_GAP) row += 1
    rows[entry.hole] = row
  })

  const xs = points.map(point => point.x)
  const left = Math.min(...xs)
  const spread = Math.max(...xs) - left
  const across = xs.map(x => (spread > 1e-6 ? (x - left) / spread : 0.5))
  let closest = Infinity
  for (let r = 0; r <= row; r += 1) {
    const inRow = across.filter((_, hole) => rows[hole] === r).sort((a, b) => a - b)
    for (let i = 1; i < inRow.length; i += 1) {
      const gap = inRow[i] - inRow[i - 1]
      if (gap > 1e-3) closest = Math.min(closest, gap)
    }
  }
  // The cells stay inside the board: width = CELL_FILL × closest × (1 - width)
  const width = Number.isFinite(closest)
    ? Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, (CELL_FILL * closest) / (1 + CELL_FILL * closest)))
    : MAX_WIDTH
  return {
    cells: across.map((x, hole) => ({ x: width / 2 + x * (1 - width), row: rows[hole] })),
    rows: row + 1,
    width,
  }
}

/** The points in turn around their middle, so a polygon through them does not cross itself. */
export function around<T extends { x: number; y: number }>(points: readonly T[]): T[] {
  if (points.length < 3) return [...points]
  const cx = points.reduce((sum, point) => sum + point.x, 0) / points.length
  const cy = points.reduce((sum, point) => sum + point.y, 0) / points.length
  return [...points].sort((a, b) => Math.atan2(a.y - cy, a.x - cx) - Math.atan2(b.y - cy, b.x - cx))
}
