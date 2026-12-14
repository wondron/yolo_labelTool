import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { getAutoLabel, isLabelling, type AutoLabel } from '../../entities/auto-label'
import { getLabelCheck, isCheckingLabels, type LabelCheck } from '../../entities/label-check'
import { getTrainExport, isTrainExportActive, type TrainExportState } from '../../entities/train-export'
import { getVideoDetect, isVideoDetectActive, type VideoDetectState } from '../../entities/video-detect'
import { getWhackStatus, isWhackActive, toWhackStatus, whackSocketUrl, type WhackStatus } from '../../entities/whack'
import type { FrameStatus } from '../../entities/frame'
import { listClasses, type LabelClass } from '../../entities/label-class'
import { isExtracting, listVideos, withFrameMoved, type Video } from '../../entities/video'
import { getWorkspace, type Workspace } from '../../entities/workspace'
import { ApiError, errorMessage, isAbort } from '../../shared/api'

export type Connection = 'checking' | 'online' | 'offline'

/** 标注工作台之外的页面改了一帧的标注文件。每改一次是一个新的对象：同一帧连着改两次也看得出来。 */
export interface LabelEdit {
  videoKey: string
  index: number
}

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
  /** 标注质检：先填上的设置和最近一次检查，检查进行中会一直更新。读到之前（或读不到时）为 null。 */
  labelCheck: LabelCheck | null
  /** Train/export defaults, latest job, and accumulated logs. Null until first read. */
  trainExport: TrainExportState | null
  /** Video detect demo status (process-global; not tied to the save directory). Null until first read. */
  videoDetect: VideoDetectState | null
  /** Whack-a-mole loop on a device (process-global; not tied to the save directory). Null until first read. */
  whack: WhackStatus | null
  /** True once all of the above was read for the current save directory. */
  loaded: boolean
  /** Why something could not be read. */
  problem: string | null
  reconnect: () => void
  refreshVideos: () => Promise<void>
  /** What an endpoint answered with after changing one video, e.g. deleting some of its frames. */
  setVideo: (video: Video) => void
  /** A frame was saved: keeps the counts of its video right without reading every video again. */
  countFrame: (videoKey: string, from: FrameStatus, to: FrameStatus) => void
  refreshAutoLabel: () => Promise<void>
  /** The list a class endpoint answered with. */
  setClasses: (classes: readonly LabelClass[]) => void
  /** What starting or stopping a run answered with. */
  setAutoLabel: (autoLabel: AutoLabel) => void
  refreshLabelCheck: () => Promise<void>
  /** 开始、停止检查或页面自己读到的内容。 */
  setLabelCheck: (labelCheck: LabelCheck) => void
  /** 最近一次在标注工作台之外改的标注（标注质检页上按模型改的）；标注工作台开着这一帧的话要重读。 */
  labelEdit: LabelEdit | null
  noteLabelEdit: (videoKey: string, index: number) => void
  /**
   * 等标注工作台把手上的改动存完（它换到后台以后还会接着存，改完到存下去隔零点几秒）。别的页面要按现在的标注文件
   * 算东西时先等它；没有要存的马上就好，存不上也算等完。
   */
  flushLabels: () => Promise<void>
  /** 标注工作台登记它的「存完」；不在了登记 null。 */
  setLabelFlusher: (flush: (() => Promise<unknown>) | null) => void
  refreshTrainExport: () => Promise<void>
  setTrainExport: (trainExport: TrainExportState | null | ((current: TrainExportState | null) => TrainExportState | null)) => void
  refreshVideoDetect: () => Promise<void>
  setVideoDetect: (videoDetect: VideoDetectState | null | ((current: VideoDetectState | null) => VideoDetectState | null)) => void
  refreshWhack: () => Promise<void>
  /** What a whack command answered with. */
  setWhack: (whack: WhackStatus) => void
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
/** Longest wait before the whack status socket is opened again. */
const SOCKET_RETRY_MAX_MS = 10_000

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
  const [labelCheck, setLabelCheck] = useState<LabelCheck | null>(null)
  const [labelEdit, setLabelEdit] = useState<LabelEdit | null>(null)
  const noteLabelEdit = useCallback((videoKey: string, index: number) => setLabelEdit({ videoKey, index }), [])
  const labelFlusher = useRef<(() => Promise<unknown>) | null>(null)
  const setLabelFlusher = useCallback((flush: (() => Promise<unknown>) | null) => { labelFlusher.current = flush }, [])
  const flushLabels = useCallback(async () => {
    try {
      await labelFlusher.current?.()
    } catch { /* 存不上的原因标注工作台自己会说 */ }
  }, [])
  const [trainExport, setTrainExport] = useState<TrainExportState | null>(null)
  const trainExportRef = useRef<TrainExportState | null>(null)
  useEffect(() => { trainExportRef.current = trainExport }, [trainExport])
  const [videoDetect, setVideoDetect] = useState<VideoDetectState | null>(null)
  const videoDetectRef = useRef<VideoDetectState | null>(null)
  useEffect(() => { videoDetectRef.current = videoDetect }, [videoDetect])
  const [whack, setWhack] = useState<WhackStatus | null>(null)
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
  const refreshLabelCheck = useCallback(() => refresh(() => getLabelCheck(), setLabelCheck), [refresh])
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
  const refreshWhack = useCallback(() => refresh(() => getWhackStatus(), setWhack), [refresh])
  const setVideo = useCallback((video: Video) => {
    setVideos(current => current.map(entry => entry.key === video.key ? video : entry))
  }, [])
  const countFrame = useCallback((videoKey: string, from: FrameStatus, to: FrameStatus) => {
    if (from !== to) setVideos(current => current.map(video => video.key === videoKey ? withFrameMoved(video, from, to) : video))
  }, [])

  // Process-global detect demo / whack-a-mole: readable without a save directory
  useEffect(() => {
    if (connection !== 'online') return
    const controller = new AbortController()
    getVideoDetect(0, null, controller.signal)
      .then(setVideoDetect)
      .catch(error => { if (!isAbort(error)) fail(error) })
    getWhackStatus(controller.signal)
      .then(setWhack)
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
    // 标注质检也单独读：读不到不妨碍别的页面，它自己的页面会再读一次并说明原因
    getLabelCheck(controller.signal)
      .then(setLabelCheck)
      .catch(error => { if (!isAbort(error) && isUnreachable(error)) setConnection('offline') })
    return () => controller.abort()
  }, [readyPath, fail])

  const extracting = videos.some(isExtracting)
  const labelling = isLabelling(autoLabel?.job)
  const training = isTrainExportActive(trainExport?.job)
  const detecting = isVideoDetectActive(videoDetect?.job)
  const checking = isCheckingLabels(labelCheck?.job)
  useEffect(() => {
    if (!(extracting || labelling || training || detecting || checking) || connection !== 'online') return
    let timer = 0
    let stopped = false
    const poll = async () => {
      // The run first: once it has ended, the videos read after it have everything it found
      if (labelling) await refreshAutoLabel()
      if (training) await refreshTrainExport()
      if (detecting) await refreshVideoDetect()
      if (checking) await refreshLabelCheck()
      // Training changes no frame: reading every video each second would only cost disk reads
      if (extracting || labelling) await refreshVideos()
      if (!stopped) timer = window.setTimeout(poll, POLL_MS)
    }
    timer = window.setTimeout(poll, POLL_MS)
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [extracting, labelling, training, detecting, checking, connection, refreshVideos, refreshAutoLabel, refreshTrainExport, refreshVideoDetect, refreshLabelCheck])

  // While a device is connected the backend pushes its status a few times a second. Without the socket
  // (a proxy that does not pass WebSockets on, the backend restarting) it is read once a second instead.
  const whackActive = isWhackActive(whack)
  useEffect(() => {
    if (!whackActive || connection !== 'online') return
    let stopped = false
    let socket: WebSocket | null = null
    let pollTimer = 0
    let reopenTimer = 0
    let failures = 0
    const poll = () => {
      void refreshWhack().finally(() => {
        if (!stopped && socket === null) pollTimer = window.setTimeout(poll, POLL_MS)
      })
    }
    const open = () => {
      if (stopped) return
      window.clearTimeout(pollTimer)
      const current = new WebSocket(whackSocketUrl())
      socket = current
      current.onopen = () => { failures = 0 }
      current.onmessage = event => {
        let body: unknown = null
        try { body = JSON.parse(String(event.data)) } catch { return }
        const next = toWhackStatus(body)
        if (next && !stopped) setWhack(next)
      }
      current.onclose = () => {
        if (socket !== current) return
        socket = null
        if (stopped) return
        failures += 1
        poll()
        reopenTimer = window.setTimeout(open, Math.min(POLL_MS * 2 ** failures, SOCKET_RETRY_MAX_MS))
      }
    }
    open()
    return () => {
      stopped = true
      window.clearTimeout(pollTimer)
      window.clearTimeout(reopenTimer)
      const current = socket
      socket = null
      current?.close()
    }
  }, [whackActive, connection, refreshWhack])

  const adoptWorkspace = useCallback((next: Workspace) => {
    generation.current++
    setVideos([])
    setClasses([])
    setAutoLabel(null)
    setLabelCheck(null)
    setLabelEdit(null)
    setTrainExport(null)
    setLoaded(false)
    setProblem(null)
    setWorkspace(next)
  }, [])

  const value = useMemo<Workbench>(() => ({
    connection, workspace, videos, classes, autoLabel, labelCheck, trainExport, videoDetect, whack, loaded, problem,
    reconnect, refreshVideos, setVideo, countFrame, refreshAutoLabel, refreshTrainExport, setClasses, setAutoLabel, setTrainExport,
    refreshLabelCheck, setLabelCheck, labelEdit, noteLabelEdit, flushLabels, setLabelFlusher, refreshVideoDetect, setVideoDetect,
    refreshWhack, setWhack, adoptWorkspace,
  }), [connection, workspace, videos, classes, autoLabel, labelCheck, labelEdit, trainExport, videoDetect, whack, loaded, problem, reconnect, refreshVideos, setVideo, countFrame, refreshAutoLabel, refreshLabelCheck, noteLabelEdit, flushLabels, setLabelFlusher, refreshTrainExport, refreshVideoDetect, refreshWhack, adoptWorkspace])
  return <WorkbenchContext value={value}>{children}</WorkbenchContext>
}
