import { describe, expect, it } from 'vitest'
import { boxAt, boxBetween, fitViewport, isLargeEnough, moveBox, resizeBox, setScale, toFraction, toScreen, zoomAt } from './geometry'

const image = { width: 1000, height: 500 }
const box = { x1: 0.2, y1: 0.2, x2: 0.6, y2: 0.6 }

describe('viewport', () => {
  it('shows the whole image centred', () => {
    const viewport = fitViewport(image, { width: 520, height: 520 }, 10)
    expect(viewport).toEqual({ scale: 0.5, x: 10, y: 135 })
    expect(toScreen(viewport, image, { x1: 0, y1: 0, x2: 1, y2: 1 })).toEqual({ x: 10, y: 135, width: 500, height: 250 })
  })

  it('keeps the point under the pointer while zooming', () => {
    const before = { scale: 0.5, x: 10, y: 135 }
    const at = { x: 110, y: 200 }
    const after = zoomAt(before, at, 3, 0.1)
    expect(after.scale).toBe(1.5)
    const point = toFraction(after, image, at)
    expect(point.x).toBeCloseTo(toFraction(before, image, at).x, 12)
    expect(point.y).toBeCloseTo(toFraction(before, image, at).y, 12)
  })

  it('stops zooming at the limits', () => {
    expect(zoomAt({ scale: 0.5, x: 0, y: 0 }, { x: 0, y: 0 }, 0.01, 0.4).scale).toBe(0.4)
    expect(zoomAt({ scale: 20, x: 0, y: 0 }, { x: 0, y: 0 }, 100, 0.4).scale).toBe(24)
  })

  it('sets an absolute scale and keeps the point under the pointer', () => {
    const before = { scale: 0.5, x: 10, y: 135 }
    const at = { x: 110, y: 200 }
    const after = setScale(before, at, 1.5, 0.1)
    expect(after.scale).toBe(1.5)
    const point = toFraction(after, image, at)
    expect(point.x).toBeCloseTo(toFraction(before, image, at).x, 12)
    expect(point.y).toBeCloseTo(toFraction(before, image, at).y, 12)
  })

  it('clamps an absolute scale to the limits', () => {
    expect(setScale({ scale: 0.5, x: 0, y: 0 }, { x: 0, y: 0 }, 0.01, 0.4).scale).toBe(0.4)
    expect(setScale({ scale: 20, x: 0, y: 0 }, { x: 0, y: 0 }, 100, 0.4).scale).toBe(24)
  })

  it('converts there and back', () => {
    const viewport = { scale: 0.73, x: -31, y: 12 }
    const screen = toScreen(viewport, image, box)
    expect(toFraction(viewport, image, screen)).toEqual({ x: expect.closeTo(0.2, 12), y: expect.closeTo(0.2, 12) })
  })
})

describe('boxes', () => {
  it('can be drawn in any direction and end at the edge', () => {
    expect(boxBetween({ x: 0.6, y: 0.1 }, { x: 0.2, y: 1.4 })).toEqual({ x1: 0.2, y1: 0.1, x2: 0.6, y2: 1 })
  })

  it('a slip of the mouse is not a box', () => {
    expect(isLargeEnough({ x1: 0, y1: 0, x2: 0.002, y2: 0.5 }, image)).toBe(false)
    expect(isLargeEnough({ x1: 0, y1: 0, x2: 0.003, y2: 0.006 }, image)).toBe(true)
  })

  it('moves without changing size and stops at the edge', () => {
    expect(moveBox(box, 0.9, -0.9)).toEqual({ x1: expect.closeTo(0.6, 12), y1: 0, x2: 1, y2: expect.closeTo(0.4, 12) })
  })

  it('resizes only the edges of the handle', () => {
    expect(resizeBox(box, 'e', { x: 0.8, y: 0.9 }, image)).toEqual({ ...box, x2: 0.8 })
    expect(resizeBox(box, 'nw', { x: 0.1, y: -3 }, image)).toEqual({ ...box, x1: 0.1, y1: 0 })
  })

  it('turns over when an edge is pulled past the other', () => {
    expect(resizeBox(box, 'w', { x: 0.9, y: 0 }, image)).toEqual({ ...box, x1: 0.6, x2: 0.9 })
  })

  it('never becomes thinner than the minimum, also at the edge', () => {
    for (const edge of [box, { ...box, x2: 1 }, { ...box, x1: 0 }]) {
      for (const x of [edge.x1, edge.x2]) {
        const result = resizeBox(edge, x === edge.x1 ? 'e' : 'w', { x, y: 0 }, image)
        expect(isLargeEnough({ ...result, x2: result.x2 + 1e-9 }, image)).toBe(true)
        expect(result.x1).toBeGreaterThanOrEqual(0)
        expect(result.x2).toBeLessThanOrEqual(1)
      }
    }
  })

  it('picks the smallest box under the pointer', () => {
    const inner = { x1: 0.3, y1: 0.3, x2: 0.4, y2: 0.4 }
    expect(boxAt([box, inner], { x: 0.35, y: 0.35 })).toBe(inner)
    expect(boxAt([inner, box], { x: 0.5, y: 0.5 })).toBe(box)
    expect(boxAt([inner, box], { x: 0.9, y: 0.5 })).toBeNull()
  })
})
