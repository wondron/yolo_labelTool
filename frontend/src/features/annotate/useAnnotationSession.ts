import { useCallback, useEffect, useRef, useState } from 'react'
import { getAnnotation, saveAnnotation } from '../../entities/frame'
import { errorMessage, isAbort } from '../../shared/api'
import { editorBox, record, redo, startHistory, undo, type History, type Snapshot } from './editor'
import { AnnotationSaver, type SaveState } from './saver'

interface Session {
  key: string
  index: number
  history: History
  saver: AnnotationSaver
}

/**
 * The annotation of one frame: loaded from its label file, edited with undo, saved shortly after each
 * change. Call flush() and wait for it before moving to another frame.
 */
export function useAnnotationSession(
  key: string | null,
  index: number | null,
  onSaved: (key: string, index: number, snapshot: Snapshot, before: Snapshot) => void,
) {
  const [session, setSession] = useState<Session | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saveState, setSaveState] = useState<SaveState>({ kind: 'saved' })
  const [attempt, setAttempt] = useState(0)
  const current = useRef<Session | null>(null)
  const saved = useRef(onSaved)
  saved.current = onSaved

  const commit = useCallback((next: Session | null) => { current.current = next; setSession(next) }, [])

  useEffect(() => {
    commit(null)
    setLoadError(null)
    setSaveState({ kind: 'saved' })
    if (key === null || index === null) return
    const controller = new AbortController()
    getAnnotation(key, index, controller.signal).then(annotation => {
      if (controller.signal.aborted) return
      const snapshot: Snapshot = { status: annotation.status, boxes: annotation.boxes.map(editorBox) }
      const saver: AnnotationSaver = new AnnotationSaver({
        version: annotation.version,
        saved: snapshot,
        save: async (version, value) => (await saveAnnotation(key, index, version, value.status, value.boxes)).version,
        onState: state => { if (current.current?.saver === saver) setSaveState(state) },
        onSaved: (value, before) => saved.current(key, index, value, before),
      })
      commit({ key, index, history: startHistory(snapshot), saver })
    }).catch(error => { if (!isAbort(error)) setLoadError(errorMessage(error)) })
    return () => controller.abort()
  }, [key, index, attempt, commit])

  // Closing the tab within the moment before a save would lose the last change
  const unsaved = saveState.kind !== 'saved'
  useEffect(() => {
    if (!unsaved) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [unsaved])

  const change = useCallback((next: (history: History) => History) => {
    const now = current.current
    if (!now) return
    const history = next(now.history)
    if (history === now.history) return
    commit({ ...now, history })
    now.saver.update(history.present)
  }, [commit])

  // Between two frames the old session is still in the state for one render: it is not this frame's
  const own = session !== null && session.key === key && session.index === index ? session : null
  return {
    /** Null while loading, or when the label file could not be read. */
    snapshot: own?.history.present ?? null,
    canUndo: own !== null && own.history.past.length > 0,
    canRedo: own !== null && own.history.future.length > 0,
    loadError,
    saveState,
    apply: useCallback((snapshot: Snapshot) => change(history => record(history, snapshot)), [change]),
    /** Change what is there now, for an answer that arrives later; false while nothing is loaded. */
    update: useCallback((next: (snapshot: Snapshot) => Snapshot) => {
      if (!current.current) return false
      change(history => record(history, next(history.present)))
      return true
    }, [change]),
    undo: useCallback(() => change(undo), [change]),
    redo: useCallback(() => change(redo), [change]),
    /** True when everything is on disk. */
    flush: useCallback(async () => await current.current?.saver.flush() ?? true, []),
    /** The open frame is being deleted: stop saving it. Resolves once no write of it is under way. */
    abandon: useCallback(async () => { await current.current?.saver.abandon() }, []),
    /** Drop unsaved changes and read the label file again. */
    reload: useCallback(() => {
      current.current?.saver.discard()
      setAttempt(value => value + 1)
    }, []),
  }
}
