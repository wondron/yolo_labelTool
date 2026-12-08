import { useCallback, useEffect, useRef, useState } from 'react'
import { listFrames, type Frame } from '../../entities/frame'
import { errorMessage, isAbort } from '../../shared/api'
import type { Snapshot } from './editor'

interface Loaded {
  key: string
  frames: readonly Frame[]
}

/**
 * The frames of one video. The counts are what the video list says: when they change and the frames here do not
 * fit them, the video is being extracted or labelled by a model, and the frames are read again.
 */
export function useFrames(key: string | null, frameCount: number, suggestedCount: number) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const updates = useRef(0)
  const frames = loaded !== null && loaded.key === key ? loaded.frames : null
  const fit = frames?.length === frameCount && frames.filter(frame => frame.status === 'suggested').length === suggestedCount

  useEffect(() => {
    if (key === null || fit) return
    const controller = new AbortController()
    const load = async () => {
      let frames: Frame[]
      let before: number
      do { // again when a frame was saved meanwhile: the answer may still have its old state
        before = updates.current
        frames = await listFrames(key, controller.signal)
      } while (before !== updates.current)
      setLoaded({ key, frames })
      setError(null)
    }
    load().catch(cause => { if (!isAbort(cause)) setError(errorMessage(cause)) })
    return () => controller.abort()
  }, [key, frameCount, suggestedCount, attempt]) // not fit: frames that still do not fit must not be read in a loop

  /** A frame was saved: show its new state without reading the whole list again. */
  const update = useCallback((savedKey: string, index: number, { status, boxes }: Snapshot) => {
    updates.current++
    setLoaded(current => current?.key !== savedKey ? current : {
      ...current,
      frames: current.frames.map(frame => frame.index === index ? { ...frame, status, hasBoxes: boxes.length > 0 } : frame),
    })
  }, [])

  /** Frames were deleted: leave them out without reading the whole list again. */
  const remove = useCallback((deletedKey: string, indexes: ReadonlySet<number>) => {
    updates.current++
    setLoaded(current => current?.key !== deletedKey ? current : {
      ...current,
      frames: current.frames.filter(frame => !indexes.has(frame.index)),
    })
  }, [])

  return {
    /** Null until the frames of this video were read. */
    frames,
    error,
    retry: useCallback(() => setAttempt(value => value + 1), []),
    update,
    remove,
  }
}
