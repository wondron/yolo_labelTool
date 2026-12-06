import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { getAutoLabel, isLabelling, type AutoLabel } from '../../entities/auto-label'
import { getTrainExport, isTrainExportActive, type TrainExportState } from '../../entities/train-export'
import { getVideoDetect, isVideoDetectActive, type VideoDetectState } from '../../entities/video-detect'
import { getDetectTap, isDetectTapActive, type DetectTapState } from '../../entities/detect-tap'
import type { FrameStatus } from '../../entities/frame'
import { listClasses, type LabelClass } from '../../entities/label-class'
import { isExtracting, listVideos, withFrameMoved, type Video } from '../../entities/video'
import { getWorkspace, type Workspace } from '../../entities/workspace'
import { ApiError, errorMessage, isAbort } from '../../shared/api'

export type Connection = 'checking' | 'online' | 'offline'

/** What every page works with: the save directory and what is in it. */
export interface Workbench {
  connection: Connection
  /** Null until the backend answered once. */
  workspace: Workspace | null
  /** Newest import first. Kept up to date while frames are being extracted or labelled. */
  videos: readonly Video[]
  classes: readonly LabelClass[]
  /** Last choices and the run in progress, kept up to date. Null until it was read. */
  autoLabel: AutoLabel | null
  /** Train/export defaults, latest job, and accumulated logs. Null until first read. */
  trainExport: TrainExportState | null
  /** Video detect demo status (process-global; not tied to the save directory). Null until first read. */
  videoDetect: VideoDetectState | null
  /** Detect-and-tap status (process-global; not tied to the save directory). Null until first read. */
  detectTap: DetectTapState | null
  /** True once all of the above was read for the current save directory. */
  loaded: boolean
  /** Why something could not be read. */
  problem: string | null
  reconnect: () => void
  refreshVideos: () => Promise<void>
  /** A frame was saved: keeps the counts of its video right without reading every video again. */
  countFrame: (videoKey: string, from: FrameStatus, to: FrameStatus) => void
  refreshAutoLabel: () => Promise<void>
  /** The list a class endpoint answered with. */
  setClasses: (classes: readonly LabelClass[]) => void
  /** What starting or stopping a run answered with. */
  setAutoLabel: (autoLabel: AutoLabel) => void
  refreshTrainExport: () => Promise<void>
  setTrainExport: (trainExport: TrainExportState | null | ((current: TrainExportState | null) => TrainExportState | null)) => void
  refreshVideoDetect: () => Promise<void>
  setVideoDetect: (videoDetect: VideoDetectState | null | ((current: VideoDetectState | null) => VideoDetectState | null)) => void
  refreshDetectTap: () => Promise<void>
  setDetectTap: (detectTap: DetectTapState | null | ((current: DetectTapState | null) => DetectTapState | null)) => void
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
  const [autoLabel, setAutoLabel] = useState<AutoLabel | null>(null)
  const [trainExport, setTrainExport] = useState<TrainExportState | null>(null)
  const trainExportRef = useRef<TrainExportState | null>(null)
  useEffect(() => { trainExportRef.current = trainExport }, [trainExport])
  const [videoDetect, setVideoDetect] = useState<VideoDetectState | null>(null)
  const videoDetectRef = useRef<VideoDetectState | null>(null)
  useEffect(() => { videoDetectRef.current = videoDetect }, [videoDetect])
  const [detectTap, setDetectTap] = useState<DetectTapState | null>(null)
  const detectTapRef = useRef<DetectTapState | null>(null)
  useEffect(() => { detectTapRef.current = detectTap }, [detectTap])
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

  const refresh = useCallback(async <T,>(read: () => Promise<T>, show: (value: T) => void) => {
    const current = generation.current
    try {
      const value = await read()
      if (current === generation.current) show(value)
    } catch (error) {
      if (current === generation.current) fail(error)
    }
  }, [fail])
  const refreshVideos = useCallback(() => refresh(() => listVideos(), setVideos), [refresh])
  const refreshAutoLabel = useCallback(() => refresh(() => getAutoLabel(), setAutoLabel), [refresh])
  const refreshTrainExport = useCallback(() => refresh(async () => {
    const previous = trainExportRef.current
    const since = previous?.job ? previous.job.logLineCount : 0
    return getTrainExport(since, previous)
  }, setTrainExport), [refresh])
  const refreshVideoDetect = useCallback(() => refresh(async () => {
    const previous = videoDetectRef.current
    const since = previous?.job ? previous.job.logLineCount : 0
    return getVideoDetect(since, previous)
  }, setVideoDetect), [refresh])
  const refreshDetectTap = useCallback(() => refresh(async () => {
    const previous = detectTapRef.current
    const since = previous?.job ? previous.job.logLineCount : 0
    return getDetectTap(since, previous)
  }, setDetectTap), [refresh])
  const countFrame = useCallback((videoKey: string, from: FrameStatus, to: FrameStatus) => {
    if (from !== to) setVideos(current => current.map(video => video.key === videoKey ? withFrameMoved(video, from, to) : video))
  }, [])

  // Process-global detect demo / detect-tap: readable without a save directory
  useEffect(() => {
    if (connection !== 'online') return
    const controller = new AbortController()
    getVideoDetect(0, null, controller.signal)
      .then(setVideoDetect)
      .catch(error => { if (!isAbort(error)) fail(error) })
    getDetectTap(0, null, controller.signal)
      .then(setDetectTap)
      .catch(error => { if (!isAbort(error)) fail(error) })
    return () => controller.abort()
  }, [connection, attempt, fail])

  // Everything in the save directory: at the start, after a switch, and when the backend is back
  const readyPath = connection === 'online' && workspace?.available ? workspace.path : null
  useEffect(() => {
    if (readyPath === null) return
    const controller = new AbortController()
    setProblem(null)
    Promise.all([listVideos(controller.signal), listClasses(controller.signal), getAutoLabel(controller.signal)])
      .then(([nextVideos, nextClasses, nextAutoLabel]) => {
        setVideos(nextVideos)
        setClasses(nextClasses)
        setAutoLabel(nextAutoLabel)
        setLoaded(true)
      })
      .catch(error => { if (!isAbort(error)) fail(error) })
    // On its own: annotating must not depend on training being readable
    getTrainExport(0, null, controller.signal)
      .then(setTrainExport)
      .catch(error => { if (!isAbort(error)) fail(error) })
    return () => controller.abort()
  }, [readyPath, fail])

  const extracting = videos.some(isExtracting)
  const labelling = isLabelling(autoLabel?.job)
  const training = isTrainExportActive(trainExport?.job)
  const detecting = isVideoDetectActive(videoDetect?.job)
  const tapping = isDetectTapActive(detectTap?.job)
  useEffect(() => {
    if (!(extracting || labelling || training || detecting || tapping) || connection !== 'online') return
    let timer = 0
    let stopped = false
    const poll = async () => {
      // The run first: once it has ended, the videos read after it have everything it found
      if (labelling) await refreshAutoLabel()
      if (training) await refreshTrainExport()
      if (detecting) await refreshVideoDetect()
      if (tapping) await refreshDetectTap()
      // Training changes no frame: reading every video each second would only cost disk reads
      if (extracting || labelling) await refreshVideos()
      if (!stopped) timer = window.setTimeout(poll, POLL_MS)
    }
    timer = window.setTimeout(poll, POLL_MS)
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [extracting, labelling, training, detecting, tapping, connection, refreshVideos, refreshAutoLabel, refreshTrainExport, refreshVideoDetect, refreshDetectTap])

  const adoptWorkspace = useCallback((next: Workspace) => {
    generation.current++
    setVideos([])
    setClasses([])
    setAutoLabel(null)
    setTrainExport(null)
    setLoaded(false)
    setProblem(null)
    setWorkspace(next)
  }, [])

  const value = useMemo<Workbench>(() => ({
    connection, workspace, videos, classes, autoLabel, trainExport, videoDetect, detectTap, loaded, problem,
    reconnect, refreshVideos, countFrame, refreshAutoLabel, refreshTrainExport, setClasses, setAutoLabel, setTrainExport,
    refreshVideoDetect, setVideoDetect, refreshDetectTap, setDetectTap, adoptWorkspace,
  }), [connection, workspace, videos, classes, autoLabel, trainExport, videoDetect, detectTap, loaded, problem, reconnect, refreshVideos, countFrame, refreshAutoLabel, refreshTrainExport, refreshVideoDetect, refreshDetectTap, adoptWorkspace])
  return <WorkbenchContext value={value}>{children}</WorkbenchContext>
}
