import { useCallback, useEffect, useState } from 'react'
import { listFrames, type Frame } from '../../entities/frame'
import { errorMessage, isAbort } from '../../shared/api'
import type { Snapshot } from './editor'

interface Loaded {
  key: string
  frames: readonly Frame[]
}

/** The frames of one video. frameCount grows while the video is being extracted; the list then follows. */
export function useFrames(key: string | null, frameCount: number) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (key === null) return
    const controller = new AbortController()
    listFrames(key, controller.signal)
      .then(frames => { setLoaded({ key, frames }); setError(null) })
      .catch(cause => { if (!isAbort(cause)) setError(errorMessage(cause)) })
    return () => controller.abort()
  }, [key, frameCount, attempt])

  /** A frame was saved: show its new state without reading the whole list again. */
  const update = useCallback((savedKey: string, index: number, { status, boxes }: Snapshot) => {
    setLoaded(current => current?.key !== savedKey ? current : {
      ...current,
      frames: current.frames.map(frame => frame.index === index ? { ...frame, status, hasBoxes: boxes.length > 0 } : frame),
    })
  }, [])

  return {
    /** Null until the frames of this video were read. */
    frames: loaded !== null && loaded.key === key ? loaded.frames : null,
    error,
    retry: useCallback(() => setAttempt(value => value + 1), []),
    update,
  }
}
