import { describe, expect, it } from 'vitest'
import {
  addBoxes, confirmSuggestion, editorBox, record, redo, replaceWithDetection, startHistory, toggleSkipped, undo, withBoxes,
  type Snapshot,
} from './editor'

const box = { classId: 1, x1: 0.1, y1: 0.1, x2: 0.2, y2: 0.2 }

describe('frame state', () => {
  it('follows the boxes', () => {
    expect(withBoxes([editorBox(box)]).status).toBe('done')
    expect(withBoxes([]).status).toBe('pending')
  })

  it('skipping keeps the boxes, and un-skipping brings the state back', () => {
    const done = withBoxes([editorBox(box)])
    const skipped = toggleSkipped(done)
    expect(skipped).toEqual({ status: 'skipped', boxes: done.boxes })
    expect(toggleSkipped(skipped)).toEqual(done)
    expect(toggleSkipped({ status: 'skipped', boxes: [] }).status).toBe('pending')
  })

  it('a suggestion becomes an annotation when it is confirmed or changed, and is dropped when skipped', () => {
    const suggested: Snapshot = { status: 'suggested', boxes: [editorBox({ ...box, confidence: 0.9 })] }
    expect(confirmSuggestion(suggested)).toEqual({ status: 'done', boxes: suggested.boxes })
    expect(addBoxes(suggested, [{ ...box, classId: 2 }]).status).toBe('done')
    expect(addBoxes(suggested, [box])).toBe(suggested)
    expect(toggleSkipped(suggested)).toEqual({ status: 'skipped', boxes: [] })
    const done = withBoxes(suggested.boxes)
    expect(confirmSuggestion(done)).toBe(done)
  })

  it('what a model found replaces the annotation and waits to be confirmed', () => {
    const found = [{ ...box, classId: 2, confidence: 0.8 }]
    const states: Snapshot[] = [
      { status: 'pending', boxes: [] },
      withBoxes([editorBox(box)]),
      { status: 'done', boxes: [] },
      { status: 'skipped', boxes: [editorBox(box)] },
      { status: 'suggested', boxes: [editorBox({ ...box, confidence: 0.5 })] },
    ]
    for (const current of states) {
      const next = replaceWithDetection(current, found)
      expect(next.status).toBe('suggested')
      expect(next.boxes.map(({ classId, confidence }) => [classId, confidence])).toEqual([[2, 0.8]])
    }
    // Nothing found: the frame is left unannotated
    for (const current of states.slice(1)) expect(replaceWithDetection(current, [])).toEqual({ status: 'pending', boxes: [] })
    expect(replaceWithDetection(states[0], [])).toBe(states[0])
  })

  it('copies boxes from another frame once', () => {
    const empty: Snapshot = { status: 'pending', boxes: [] }
    const copied = addBoxes(empty, [box, { ...box, classId: 2 }])
    expect(copied.status).toBe('done')
    expect(copied.boxes.map(entry => entry.classId)).toEqual([1, 2])
    expect(new Set(copied.boxes.map(entry => entry.id)).size).toBe(2)
    expect(addBoxes(copied, [box])).toBe(copied)
  })
})

describe('history', () => {
  const [a, b, c] = [1, 2, 3].map(classId => withBoxes([editorBox({ ...box, classId })]))

  it('undoes and redoes', () => {
    let history = record(record(startHistory(a), b), c)
    history = undo(history)
    expect(history.present).toBe(b)
    history = undo(undo(history))
    expect(history.present).toBe(a)
    history = redo(redo(redo(history)))
    expect(history.present).toBe(c)
  })

  it('a new change drops what was undone', () => {
    const history = record(undo(record(startHistory(a), b)), c)
    expect(redo(history)).toBe(history)
    expect(undo(history).present).toBe(a)
  })

  it('an unchanged snapshot is not a step', () => {
    const history = startHistory(a)
    expect(record(history, a)).toBe(history)
  })
})
