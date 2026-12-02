import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { listClasses, type LabelClass } from '../../entities/label-class'
import { isExtracting, listVideos, type Video } from '../../entities/video'
import { getWorkspace, type Workspace } from '../../entities/workspace'
import { ApiError, errorMessage, isAbort } from '../../shared/api'

export type Connection = 'checking' | 'online' | 'offline'

/** What every page works with: the save directory and what is in it. */
export interface Workbench {
  connection: Connection
  /** Null until the backend answered once. */
  workspace: Workspace | null
  /** Newest import first. Kept up to date while frames are being extracted. */
  videos: readonly Video[]
  classes: readonly LabelClass[]
  /** True once videos and classes of the current save directory were read. */
  loaded: boolean
  /** Why videos or classes could not be read. */
  problem: string | null
  reconnect: () => void
  refreshVideos: () => Promise<void>
  /** The list a class endpoint answered with. */
  setClasses: (classes: readonly LabelClass[]) => void
  /** After the save directory was changed. */
  adoptWorkspace: (workspace: Workspace) => void
}

const WorkbenchContext = createContext<Workbench | null>(null)

export function useWorkbench(): Workbench {
  const value = use(WorkbenchContext)
  if (!value) throw new Error('useWorkbench needs a WorkbenchProvider above it')
  return value
}

const RETRY_MS = 4000
const POLL_MS = 1000

/** No answer from the backend itself (it always sends an error code). */
function isUnreachable(error: unknown): boolean {
  return error instanceof ApiError && error.code === null
}

export function WorkbenchProvider({ children }: { children: ReactNode }) {
  const [connection, setConnection] = useState<Connection>('checking')
  const [workspace, setWorkspace] = useState<Workspace | null>(null)
  const [videos, setVideos] = useState<readonly Video[]>([])
  const [classes, setClasses] = useState<readonly LabelClass[]>([])
  const [loaded, setLoaded] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  // Answers that belong to a save directory the user has left are dropped
  const generation = useRef(0)

  const reconnect = useCallback(() => { setConnection('checking'); setAttempt(value => value + 1) }, [])

  useEffect(() => {
    const controller = new AbortController()
    getWorkspace(controller.signal)
      .then(next => { setWorkspace(next); setConnection('online') })
      .catch(error => { if (!isAbort(error)) setConnection('offline') })
    return () => controller.abort()
  }, [attempt])

  useEffect(() => {
    if (connection !== 'offline') return
    const timer = window.setTimeout(() => setAttempt(value => value + 1), RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [connection, attempt])

  const fail = useCallback((error: unknown) => {
    if (isUnreachable(error)) setConnection('offline')
    else setProblem(errorMessage(error))
  }, [])

  const refreshVideos = useCallback(async () => {
    const current = generation.current
    try {
      const list = await listVideos()
      if (current === generation.current) setVideos(list)
    } catch (error) {
      if (current === generation.current) fail(error)
    }
  }, [fail])

  // Everything in the save directory: at the start, after a switch, and when the backend is back
  const readyPath = connection === 'online' && workspace?.available ? workspace.path : null
  useEffect(() => {
    if (readyPath === null) return
    const controller = new AbortController()
    setProblem(null)
    Promise.all([listVideos(controller.signal), listClasses(controller.signal)])
      .then(([nextVideos, nextClasses]) => { setVideos(nextVideos); setClasses(nextClasses); setLoaded(true) })
      .catch(error => { if (!isAbort(error)) fail(error) })
    return () => controller.abort()
  }, [readyPath, fail])

  const extracting = videos.some(isExtracting)
  useEffect(() => {
    if (!extracting || connection !== 'online') return
    let timer = 0
    let stopped = false
    const poll = async () => {
      await refreshVideos()
      if (!stopped) timer = window.setTimeout(poll, POLL_MS)
    }
    timer = window.setTimeout(poll, POLL_MS)
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [extracting, connection, refreshVideos])

  const adoptWorkspace = useCallback((next: Workspace) => {
    generation.current++
    setVideos([])
    setClasses([])
    setLoaded(false)
    setProblem(null)
    setWorkspace(next)
  }, [])

  const value = useMemo<Workbench>(() => ({
    connection, workspace, videos, classes, loaded, problem, reconnect, refreshVideos, setClasses, adoptWorkspace,
  }), [connection, workspace, videos, classes, loaded, problem, reconnect, refreshVideos, adoptWorkspace])
  return <WorkbenchContext value={value}>{children}</WorkbenchContext>
}
