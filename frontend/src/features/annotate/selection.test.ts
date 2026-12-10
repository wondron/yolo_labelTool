import { describe, expect, it } from 'vitest'
import { EMPTY_SELECTION, nextAfterDelete, pickedShown, toggle, toggleAll, type Selection } from './selection'

const SHOWN = [0, 10, 20, 30, 40, 50]

function picked(selection: Selection<number>): number[] {
  return [...selection.picked].sort((a, b) => a - b)
}

describe('picking frames', () => {
  it('picks a frame and puts it back', () => {
    const one = toggle(EMPTY_SELECTION, 20, SHOWN, false)
    expect(picked(one)).toEqual([20])
    expect(picked(toggle(one, 20, SHOWN, false))).toEqual([])
  })

  it('picks a run with Shift, either way round', () => {
    const start = toggle(EMPTY_SELECTION, 10, SHOWN, false)
    expect(picked(toggle(start, 40, SHOWN, true))).toEqual([10, 20, 30, 40])
    const back = toggle(EMPTY_SELECTION, 40, SHOWN, false)
    expect(picked(toggle(back, 10, SHOWN, true))).toEqual([10, 20, 30, 40])
  })

  it('puts a run back with Shift when the clicked one was picked', () => {
    const all = toggleAll(EMPTY_SELECTION, SHOWN)
    const anchor = toggle(all, 10, SHOWN, false) // put back: the anchor is 10
    expect(picked(toggle(anchor, 30, SHOWN, true))).toEqual([0, 40, 50])
  })

  it('treats Shift as a plain click without a frame clicked before', () => {
    expect(picked(toggle(EMPTY_SELECTION, 30, SHOWN, true))).toEqual([30])
    // the frame clicked before is no longer shown (another filter): only this one
    const hidden = toggle(EMPTY_SELECTION, 5, [5, 10], false)
    expect(picked(toggle(hidden, 30, SHOWN, true))).toEqual([5, 30])
  })

  it('picks all shown frames, then none', () => {
    const all = toggleAll(toggle(EMPTY_SELECTION, 20, SHOWN, false), SHOWN)
    expect(picked(all)).toEqual(SHOWN)
    expect(picked(toggleAll(all, SHOWN))).toEqual([])
    expect(picked(toggleAll(EMPTY_SELECTION, []))).toEqual([])
  })

  it('deletes only what is shown', () => {
    const selection = toggleAll(EMPTY_SELECTION, SHOWN)
    expect(pickedShown(selection, [10, 30, 70])).toEqual([10, 30])
  })
})

describe('after deleting the open frame', () => {
  it('goes to the next frame left, else the one before', () => {
    expect(nextAfterDelete([0, 10, 40], 20)).toBe(40)
    expect(nextAfterDelete([0, 10], 20)).toBe(10)
    expect(nextAfterDelete([], 20)).toBeNull()
  })
})
