import { describe, expect, it } from 'vitest'
import { around, boardGeometry } from './board'

// The default holes (3-4-3), as the backend has them
const DEFAULT_POINTS = [
  { x: 0.3203, y: 0.3699 }, { x: 0.5023, y: 0.3666 }, { x: 0.6859, y: 0.3666 },
  { x: 0.2445, y: 0.5574 }, { x: 0.4141, y: 0.5557 }, { x: 0.5914, y: 0.5557 }, { x: 0.7617, y: 0.5557 },
  { x: 0.2891, y: 0.7466 }, { x: 0.5023, y: 0.7416 }, { x: 0.7133, y: 0.7449 },
]

describe('whack board', () => {
  it('lays the default holes out as the game does, 3-4-3', () => {
    const board = boardGeometry(DEFAULT_POINTS)!
    expect(board.rows).toBe(3)
    expect(board.cells.map(cell => cell.row)).toEqual([0, 0, 0, 1, 1, 1, 1, 2, 2, 2])
    const xs = board.cells.map(cell => cell.x)
    // the top row sits between the holes of the row of four: 1 between 4 and 5, 2 between 5 and 6, 3 between 6 and 7
    expect(xs[3] < xs[0] && xs[0] < xs[4] && xs[4] < xs[1] && xs[1] < xs[5] && xs[5] < xs[2] && xs[2] < xs[6]).toBe(true)
    // the cells of a row do not overlap and stay on the board
    for (let hole = 3; hole < 6; hole += 1) expect(xs[hole + 1] - xs[hole]).toBeGreaterThan(board.width)
    for (const x of xs) {
      expect(x - board.width / 2).toBeGreaterThanOrEqual(-1e-9)
      expect(x + board.width / 2).toBeLessThanOrEqual(1 + 1e-9)
    }
  })

  it('copes with a single hole or none', () => {
    expect(boardGeometry([])).toBeNull()
    const board = boardGeometry([{ x: 0.4, y: 0.5 }])!
    expect(board.rows).toBe(1)
    expect(board.cells[0].x).toBeCloseTo(0.5)
  })

  it('goes around the corners of a place in turn', () => {
    const crossing = [{ x: 0, y: 0 }, { x: 1, y: 1 }, { x: 1, y: 0 }, { x: 0, y: 1 }]
    const ordered = around(crossing)
    // neighbours in the order share a side of the square
    for (let i = 0; i < ordered.length; i += 1) {
      const a = ordered[i]
      const b = ordered[(i + 1) % ordered.length]
      expect(Math.abs(a.x - b.x) + Math.abs(a.y - b.y)).toBe(1)
    }
  })
})
