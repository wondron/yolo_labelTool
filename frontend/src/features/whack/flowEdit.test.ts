import { describe, expect, it } from 'vitest'
import { blankStep } from '../../entities/whack'
import {
  DRAG_PX, LONG_PRESS_MS, arrowHead, fraction, gestureStep, indexAfterRemoval, moveEntry, moveHandle, placeStep,
} from './flowEdit'

const A = { x: 0.2, y: 0.8 }
const B = { x: 0.2, y: 0.3 }

describe('gestures on the picture while recording', () => {
  it('a click is a tap where the button went down', () => {
    expect(gestureStep(A, { x: 0.201, y: 0.8 }, 120, DRAG_PX - 1)).toEqual({ ...blankStep('tap', A), ms: 0 })
  })

  it('a long press keeps how long it was held', () => {
    expect(gestureStep(A, A, LONG_PRESS_MS + 234, 0).ms).toBe(730)
    expect(gestureStep(A, A, 60_000, 0).ms).toBe(10_000)
  })

  it('a drag is a swipe as fast as the drag', () => {
    expect(gestureStep(A, B, 412, 90)).toMatchObject({ kind: 'swipe', x: 0.2, y: 0.8, x2: 0.2, y2: 0.3, ms: 410 })
    expect(gestureStep(A, B, 10, 90).ms).toBe(50)  // as quick as the device takes it
  })
})

describe('editing on the picture', () => {
  it('a tap moves as a whole', () => {
    expect(moveHandle(blankStep('tap', A), 'from', B)).toMatchObject({ x: 0.2, y: 0.3, x2: 0.2, y2: 0.3 })
  })

  it('a swipe moves one end at a time', () => {
    const swipe = { ...blankStep('swipe', A), x2: 0.5, y2: 0.5 }
    expect(moveHandle(swipe, 'to', B)).toMatchObject({ x: 0.2, y: 0.8, x2: 0.2, y2: 0.3 })
    expect(moveHandle(swipe, 'from', B)).toMatchObject({ x: 0.2, y: 0.3, x2: 0.5, y2: 0.5 })
  })

  it('a tap is put where the button came up', () => {
    expect(placeStep(blankStep('tap'), A, B, 50)).toMatchObject({ x: 0.2, y: 0.3 })
  })

  it('a swipe is drawn, or moved the way it went', () => {
    const swipe = { ...blankStep('swipe', { x: 0.5, y: 0.5 }), x2: 0.6, y2: 0.2 }
    expect(placeStep(swipe, A, B, 90)).toMatchObject({ x: 0.2, y: 0.8, x2: 0.2, y2: 0.3 })
    const moved = placeStep(swipe, A, A, 0)
    expect([moved.x, moved.y, moved.x2]).toEqual([0.2, 0.8, 0.3])
    expect(moved.y2).toBeCloseTo(0.5)
    expect(placeStep(swipe, { x: 0.95, y: 0.1 }, { x: 0.95, y: 0.1 }, 0)).toMatchObject({ x2: 1, y2: 0 })  // inside
  })

  it('keeps fractions inside the frame and short', () => {
    expect([fraction(-0.2), fraction(1.7), fraction(0.123456)]).toEqual([0, 1, 0.1235])
  })
})

describe('lists', () => {
  it('moves an entry', () => {
    expect(moveEntry(['a', 'b', 'c'], 2, -1)).toEqual(['a', 'c', 'b'])
    expect(moveEntry(['a', 'b', 'c'], 0, 1)).toEqual(['b', 'a', 'c'])
    expect(moveEntry(['a', 'b', 'c'], 0, -1)).toEqual(['a', 'b', 'c'])
    expect(moveEntry(['a', 'b', 'c'], 2, 1)).toEqual(['a', 'b', 'c'])
  })

  it('follows the selection when a step is taken out', () => {
    expect(indexAfterRemoval(3, 1)).toBe(2)
    expect(indexAfterRemoval(1, 3)).toBe(1)
    expect(indexAfterRemoval(2, 2)).toBeNull()
    expect(indexAfterRemoval(null, 0)).toBeNull()
  })

  it('draws an arrowhead pointing where the swipe goes', () => {
    expect(arrowHead(0, 0, 100, 0, 10)).toBe('100.0,0.0 90.0,6.0 90.0,-6.0')
    expect(arrowHead(5, 5, 5, 5, 10)).toBe('')
  })
})
