import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../shared/api'
import { withBoxes, editorBox, type Snapshot } from './editor'
import { AnnotationSaver, type SaveState } from './saver'

const snapshot = (classId: number): Snapshot => withBoxes([editorBox({ classId, x1: 0, y1: 0, x2: 1, y2: 1 })])
const initial = snapshot(0)

/** A backend that answers when told to, and checks the version like the real one. */
function setup() {
  const pending: { version: string; snapshot: Snapshot; resolve: (version: string) => void; reject: (error: unknown) => void }[] = []
  const states: SaveState[] = []
  const saved: Snapshot[] = []
  const saver = new AnnotationSaver({
    version: 'v0', saved: initial, delayMs: 400,
    save: (version, value) => new Promise((resolve, reject) => pending.push({ version, snapshot: value, resolve, reject })),
    onState: state => states.push(state),
    onSaved: value => saved.push(value),
  })
  return { pending, states, saved, saver, kinds: () => states.map(state => state.kind) }
}

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

describe('AnnotationSaver', () => {
  it('waits for a pause, then writes the latest change only', async () => {
    const { pending, saver, saved, kinds } = setup()
    saver.update(snapshot(1))
    await vi.advanceTimersByTimeAsync(300)
    const latest = snapshot(2)
    saver.update(latest)
    await vi.advanceTimersByTimeAsync(399)
    expect(pending).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(1)
    expect(pending.map(entry => [entry.version, entry.snapshot])).toEqual([['v0', latest]])
    pending[0].resolve('v1')
    await vi.runAllTimersAsync()
    expect(saver.isSaved).toBe(true)
    expect(saved).toEqual([latest])
    expect(kinds()).toEqual(['unsaved', 'unsaved', 'saving', 'saved'])
  })

  it('never overlaps writes, and each builds on the version before', async () => {
    const { pending, saver } = setup()
    saver.update(snapshot(1))
    const first = saver.flush()
    const latest = snapshot(2)
    saver.update(latest) // while the first write is on its way
    const second = saver.flush()
    await vi.advanceTimersByTimeAsync(1000)
    expect(pending).toHaveLength(1)
    pending[0].resolve('v1')
    await vi.advanceTimersByTimeAsync(0)
    expect(pending.map(entry => entry.version)).toEqual(['v0', 'v1'])
    expect(pending[1].snapshot).toBe(latest)
    pending[1].resolve('v2')
    expect(await first).toBe(true)
    expect(await second).toBe(true)
    expect(saver.isSaved).toBe(true)
  })

  it('undoing back to the saved state needs no write', async () => {
    const { pending, saver, kinds } = setup()
    saver.update(snapshot(1))
    saver.update(initial)
    await vi.runAllTimersAsync()
    expect(pending).toHaveLength(0)
    expect(kinds()).toEqual(['unsaved', 'saved'])
  })

  it('an undo while a write is on its way is written too', async () => {
    const { pending, saver } = setup()
    saver.update(snapshot(1))
    const done = saver.flush()
    saver.update(initial) // back to what was on disk before, but not any more
    pending[0].resolve('v1')
    await vi.advanceTimersByTimeAsync(0)
    expect(pending.map(entry => entry.version)).toEqual(['v0', 'v1'])
    expect(pending[1].snapshot).toBe(initial)
    pending[1].resolve('v2')
    expect(await done).toBe(true)
  })

  it('keeps the change after a failure and saves it on the next try', async () => {
    const { pending, states, saver } = setup()
    saver.update(snapshot(1))
    const failed = saver.flush()
    pending[0].reject(new ApiError('无法连接标注服务'))
    expect(await failed).toBe(false)
    expect(states.at(-1)).toEqual({ kind: 'failed', message: '无法连接标注服务', conflict: false })
    expect(saver.isSaved).toBe(false)
    const again = saver.flush()
    pending[1].resolve('v1')
    expect(await again).toBe(true)
    expect(pending[1].version).toBe('v0')
  })

  it('reports a conflict, and discarding the change ends it', async () => {
    const { pending, states, saver } = setup()
    saver.update(snapshot(1))
    const failed = saver.flush()
    pending[0].reject(new ApiError('已被修改', 409, 'FRAME_CONFLICT'))
    await failed
    expect(states.at(-1)).toMatchObject({ kind: 'failed', conflict: true })
    saver.discard()
    expect(await saver.flush()).toBe(true)
    expect(pending).toHaveLength(1)
  })

  it('stops writing a frame being deleted, once the write under way has ended', async () => {
    const { pending, saver, saved } = setup()
    saver.update(snapshot(1))
    void saver.flush()
    saver.update(snapshot(2)) // would be written next
    let ended = false
    const abandoned = saver.abandon().then(() => { ended = true })
    await vi.advanceTimersByTimeAsync(0)
    expect(ended).toBe(false) // the first write is still on its way
    pending[0].resolve('v1')
    await abandoned
    saver.update(snapshot(3))
    await vi.runAllTimersAsync()
    expect(pending).toHaveLength(1)
    expect(saved).toEqual([pending[0].snapshot]) // the change after it was dropped with the frame
    expect(await saver.flush()).toBe(true)
    expect(pending).toHaveLength(1)
  })

  it('stops a change that waits for its pause when the frame is deleted', async () => {
    const { pending, saver } = setup()
    saver.update(snapshot(1))
    await saver.abandon()
    await vi.runAllTimersAsync()
    expect(pending).toHaveLength(0)
  })
})
