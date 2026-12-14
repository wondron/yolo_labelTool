import { startTransition, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { classesOf, listFrames, type Frame } from '../../entities/frame'
import type { Video } from '../../entities/video'
import { errorMessage, isAbort } from '../../shared/api'
import type { Snapshot } from './editor'

interface Loaded {
  frames: readonly Frame[]
  /** 读的时候要了类别。 */
  classes: boolean
}

interface Reading {
  controller: AbortController
  /** 照着哪一组数读的：数变了，这次读到的就已经旧了。 */
  want: string
}

/** 读到的帧和视频列表上的数对得上；对不上说明这个视频正在抽帧或自动标注，要重读。 */
function fits(loaded: Loaded, video: Pick<Video, 'frameCount' | 'suggestedCount'>, classes: boolean): boolean {
  return loaded.frames.length === video.frameCount
    && loaded.frames.filter(frame => frame.status === 'suggested').length === video.suggestedCount
    && (loaded.classes || !classes)
}

/** 去掉不在 keys 里的视频；什么都没去掉时原样返回，免得多渲染一次。 */
function only<T>(current: ReadonlyMap<string, T>, keys: ReadonlySet<string>): ReadonlyMap<string, T> {
  return [...current.keys()].every(key => keys.has(key)) ? current : new Map([...current].filter(([key]) => keys.has(key)))
}

/**
 * 列表里这些视频的帧，每个视频各读各的。视频列表上的数（帧数、待确认数）变了、而这里读到的对不上时，说明
 * 那个视频正在抽帧或自动标注，只重读那一个。classes：同时要每一帧的类别（按类别筛选时）；之前没要类别的会重读。
 * 离开列表的视频不留，再回来时重读，和以前切换视频一样。
 */
export function useFrameLists(videos: readonly Video[], classes: boolean) {
  const [loaded, setLoaded] = useState<ReadonlyMap<string, Loaded>>(() => new Map())
  const [errors, setErrors] = useState<ReadonlyMap<string, string>>(() => new Map())
  const [attempt, setAttempt] = useState(0)
  /** 每个视频在这个页面上改过几次帧：读的过程中改过的话，读到的可能还是改之前的，要再读一次。 */
  const changes = useRef(new Map<string, number>())
  const reading = useRef(new Map<string, Reading>())
  /** reread 发出去、还没读完的。 */
  const rereading = useRef(new Set<AbortController>())
  const latest = useRef(loaded)
  useEffect(() => { latest.current = loaded })

  const wanted = videos.map(({ key, frameCount, suggestedCount }) => ({ key, frameCount, suggestedCount }))
  // 只在数变了时才看要不要读：读完仍对不上的不能接着一遍遍地读
  const signature = JSON.stringify([wanted, classes, attempt])
  useEffect(() => {
    const keys = new Set(wanted.map(({ key }) => key))
    setLoaded(current => only(current, keys))
    setErrors(current => only(current, keys))
    for (const [key, { controller }] of reading.current) {
      if (keys.has(key)) continue
      controller.abort()
      reading.current.delete(key)
    }

    const read = (key: string, want: string) => {
      const controller = new AbortController()
      reading.current.set(key, { controller, want })
      const load = async () => {
        let frames: Frame[]
        let before: number | undefined
        do {
          before = changes.current.get(key)
          frames = await listFrames(key, controller.signal, classes)
        } while (before !== changes.current.get(key))
        return frames
      }
      load().then(frames => {
        if (reading.current.get(key)?.controller !== controller) return // 已经有更新的一次在读
        reading.current.delete(key)
        // 几十个视频陆续读到时，每到一个列表都要重画：放进 transition，分几次画完，不卡住页面
        startTransition(() => setLoaded(current => new Map(current).set(key, { frames, classes })))
        setErrors(current => {
          if (!current.has(key)) return current
          const next = new Map(current)
          next.delete(key)
          return next
        })
      }, cause => {
        if (reading.current.get(key)?.controller === controller) reading.current.delete(key)
        if (!isAbort(cause)) setErrors(current => new Map(current).set(key, errorMessage(cause)))
      })
    }

    for (const video of wanted) {
      const want = `${video.frameCount}/${video.suggestedCount}/${classes}/${attempt}`
      const current = latest.current.get(video.key)
      const running = reading.current.get(video.key)
      if ((current && fits(current, video, classes)) || running?.want === want) continue
      running?.controller.abort()
      read(video.key, want)
    }
  }, [signature]) // wanted、classes、attempt 都在 signature 里

  useEffect(() => () => {
    for (const { controller } of reading.current.values()) controller.abort()
    reading.current.clear() // StrictMode 下会紧接着再挂载一次：要从头读
    for (const controller of rereading.current) controller.abort()
    rereading.current.clear()
  }, [])

  /** 本页保存了一帧：直接改这里的状态，不用整个列表重读。 */
  const update = useCallback((savedKey: string, index: number, { status, boxes }: Snapshot) => {
    changes.current.set(savedKey, (changes.current.get(savedKey) ?? 0) + 1)
    setLoaded(current => {
      const entry = current.get(savedKey)
      if (!entry) return current
      const frames = entry.frames.map(frame => frame.index === index
        ? { ...frame, status, hasBoxes: boxes.length > 0, classIds: classesOf(boxes) } : frame)
      return new Map(current).set(savedKey, { ...entry, frames })
    })
  }, [])

  /** 删掉了一些帧：直接从这里去掉，不用整个列表重读。 */
  const remove = useCallback((deletedKey: string, indexes: ReadonlySet<number>) => {
    changes.current.set(deletedKey, (changes.current.get(deletedKey) ?? 0) + 1)
    setLoaded(current => {
      const entry = current.get(deletedKey)
      if (!entry) return current
      return new Map(current).set(deletedKey, { ...entry, frames: entry.frames.filter(frame => !indexes.has(frame.index)) })
    })
  }, [])

  /**
   * 别的页面改了这个视频里的帧（标注质检页上按模型改了标注）：帧数、待确认数都没变，上面的不会重读，这里单独读
   * 一次。读到之前列表先照旧；读不到就留着旧的。还没读过的视频不用管：用到时读到的就是新的。
   */
  const reread = useCallback((changedKey: string) => {
    const entry = latest.current.get(changedKey)
    if (!entry) return
    const withClasses = entry.classes
    const controller = new AbortController()
    rereading.current.add(controller)
    const load = async () => {
      let frames: Frame[]
      let before: number | undefined
      do {
        before = changes.current.get(changedKey)
        frames = await listFrames(changedKey, controller.signal, withClasses)
      } while (before !== changes.current.get(changedKey))
      return frames
    }
    load().then(frames => {
      setLoaded(current => {
        const now = current.get(changedKey)
        // 这期间已经连类别一起读过了的，不能换回没有类别的
        return now && (withClasses || !now.classes) ? new Map(current).set(changedKey, { frames, classes: withClasses }) : current
      })
    }, () => {}).finally(() => { rereading.current.delete(controller) })
  }, [])

  const lists = useMemo(() => new Map([...loaded].map(([key, entry]) => [key, entry.frames])), [loaded])
  const missing = (video: Video) => {
    const entry = loaded.get(video.key)
    return !errors.has(video.key) && (!entry || (classes && !entry.classes))
  }
  return {
    /** 视频 key -> 读到的帧（数对不上、正在重读时先给上一次读到的）。 */
    lists: lists as ReadonlyMap<string, readonly Frame[]>,
    /** 还没读到（要类别时：还没读到类别）的视频数。 */
    waiting: videos.filter(missing).length,
    /** 有视频读失败时，第一个的原因。 */
    error: videos.map(video => errors.get(video.key)).find(Boolean) ?? null,
    retry: useCallback(() => setAttempt(value => value + 1), []),
    update,
    remove,
    reread,
  }
}
