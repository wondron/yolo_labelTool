import { useCallback, useEffect, useRef, useState } from 'react'
import { uploadVideo } from '../../entities/video'
import type { VideoLimits } from '../../entities/workspace'
import { ApiError, errorMessage, isAbort } from '../../shared/api'
import { canStart, selectVideos, type UploadJob } from './queue'

export interface UploadQueue {
  jobs: readonly UploadJob[]
  running: boolean
  issues: readonly string[]
  dismissIssues: () => void
  add: (files: readonly File[], limits: VideoLimits) => void
  setDuration: (id: string, seconds: number) => void
  remove: (id: string) => void
  /** Drop everything that is not being uploaded right now. */
  clear: () => void
  /** Upload what is waiting, one after the other, including files added meanwhile. */
  start: (intervalSeconds: number) => Promise<void>
  stop: () => void
}

/** Lives above the pages, so uploads go on while the user annotates. */
export function useUploadQueue(onUploaded: () => void): UploadQueue {
  const [jobs, setJobs] = useState<readonly UploadJob[]>([])
  const [running, setRunning] = useState(false)
  const [issues, setIssues] = useState<readonly string[]>([])
  const jobsRef = useRef(jobs)
  const run = useRef<AbortController | null>(null)
  const nextId = useRef(0)
  const uploaded = useRef(onUploaded)
  uploaded.current = onUploaded

  const commit = useCallback((next: readonly UploadJob[]) => { jobsRef.current = next; setJobs(next) }, [])
  const patch = useCallback((id: string, changes: Partial<UploadJob>) => {
    commit(jobsRef.current.map(job => job.id === id ? { ...job, ...changes } : job))
  }, [commit])
  const drop = useCallback((unwanted: (job: UploadJob) => boolean) => {
    jobsRef.current.filter(unwanted).forEach(job => URL.revokeObjectURL(job.url))
    commit(jobsRef.current.filter(job => !unwanted(job)))
  }, [commit])

  // Closing the tab would cut the upload off
  useEffect(() => {
    if (!running) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [running])

  async function start(intervalSeconds: number) {
    if (run.current) return
    const controller = new AbortController()
    run.current = controller
    setRunning(true)
    commit(jobsRef.current.map(job => canStart(job) ? { ...job, status: 'pending', progress: 0, error: null } : job))
    try {
      for (;;) {
        const job = jobsRef.current.find(entry => entry.status === 'pending')
        if (!job || controller.signal.aborted) return
        patch(job.id, { status: 'running' })
        try {
          const video = await uploadVideo(job.file, {
            intervalSeconds,
            signal: controller.signal,
            onProgress: progress => patch(job.id, { progress }),
          })
          patch(job.id, { status: 'success', progress: 1, videoKey: video.key })
          uploaded.current()
        } catch (error) {
          if (isAbort(error)) { patch(job.id, { status: 'cancelled', progress: 0 }); return }
          patch(job.id, { status: 'error', progress: 0, error: errorMessage(error) })
          if (error instanceof ApiError && error.code === null) return // no backend: the others would fail too
        }
      }
    } finally {
      run.current = null
      setRunning(false)
    }
  }

  return {
    jobs,
    running,
    issues,
    dismissIssues: () => setIssues([]),
    add: (incoming, limits) => {
      const selected = selectVideos(incoming, jobsRef.current.map(job => job.file), limits)
      setIssues(selected.issues)
      commit([...jobsRef.current, ...selected.files.map((file): UploadJob => ({
        id: `upload-${++nextId.current}`, file, url: URL.createObjectURL(file),
        duration: null, status: 'pending', progress: 0, error: null, videoKey: null,
      }))])
    },
    setDuration: (id, seconds) => patch(id, { duration: seconds }),
    remove: id => drop(job => job.id === id && job.status !== 'running'),
    clear: () => drop(job => job.status !== 'running'),
    start,
    stop: () => run.current?.abort(),
  }
}
