import { useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowLeft, ArrowRight, Ban, Check, CheckCheck, Copy, Film, LoaderCircle, Redo2, SquareDashed, Trash2, TriangleAlert, Undo2,
  WandSparkles,
} from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { MessageBanner } from '../../components/MessageBanner'
import { isLabelling } from '../../entities/auto-label'
import { classColor, className, type LabelClass } from '../../entities/label-class'
import { detectFrame, frameImageUrl, getAnnotation, isOpen, type DetectModel, type FrameStatus } from '../../entities/frame'
import { deleteFrames, isExtracting } from '../../entities/video'
import { errorMessage } from '../../shared/api'
import { fileName, formatDuration } from '../../shared/lib'
import { EmptyState } from '../../shared/ui'
import { useWorkbench, type LabelEdit } from '../workbench'
import { BoxCanvas, type BoxCanvasHandle } from './BoxCanvas'
import { ClassPicker } from './ClassPicker'
import { DELETE_BUSY, FrameList } from './FrameList'
import { FrameSearch } from './FrameSearch'
import { addBoxes, confirmSuggestion, replaceWithDetection, toggleSkipped, withBoxes, type Snapshot } from './editor'
import {
  byVideo, findFrames, frameId, imageName, isNarrowed, meetsQuery, neighbours, placeAfterDelete, rangeHas, sameFrame, toQuery,
  videosInRange, type FrameFilter, type FrameRef, type VideoRange,
} from './filter'
import type { SaveState } from './saver'
import { nextAfterDelete } from './selection'
import { useAnnotationSession } from './useAnnotationSession'
import { useFrameLists } from './useFrameLists'
import '../../components/management.css'
import './annotate.css'

/** The frame that is open; part of the page address, so a reload comes back to it. */
export interface FramePlace {
  videoKey: string | null
  index: number | null
}

const STATUS_HINT: Partial<Record<FrameStatus, string>> = {
  suggested: '模型标的，等你确认：都对就按 S；有错直接改，改完就算已标注',
  skipped: '这一帧已跳过，不会进入数据集',
}

const SAVE_TEXT: Record<SaveState['kind'], string> = {
  saved: '已保存', unsaved: '待保存…', saving: '正在保存…', failed: '保存失败',
}

/** 确认, 无目标 and 跳过 move on to the next frame, so a double press would also decide that one, unseen. */
const MIN_LOOK_MS = 250

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement
}

export function AnnotatePanel({ visible, place, filter, modelPath, onPlace, onFilter, onImport }: {
  /** The panel stays mounted on the other pages, but must not react to their keys. */
  visible: boolean
  place: FramePlace
  /** Which frames the list shows and 上一帧 / 下一帧 stop at：名称、类型、状态和视频范围。 */
  filter: FrameFilter
  /** The model the 自动标注 page has open; null: the one auto-labelling used last. */
  modelPath: string | null
  onPlace: (place: FramePlace) => void
  onFilter: (filter: FrameFilter) => void
  onImport: () => void
}) {
  const {
    videos, classes, autoLabel, loaded, labelEdit, countFrame, setClasses, setVideo, refreshVideos, setLabelFlusher,
  } = useWorkbench()
  const usable = useMemo(() => videos.filter(video => video.frameCount > 0), [videos])
  const video = usable.find(entry => entry.key === place.videoKey) ?? usable[0] ?? null
  const key = video?.key ?? null
  // 列表照着晚一拍的筛选条件画：几千行时重画要一会儿，这样能分几次画完，按钮和输入框不卡
  const shownFilter = useDeferredValue(filter)
  const query = useMemo(() => toQuery(shownFilter, classes), [shownFilter, classes])
  /** 列表里的视频：范围里的，加上正在看的那个。 */
  const ranged = useMemo(() => videosInRange(usable, shownFilter.range, key), [usable, shownFilter.range, key])
  const {
    lists, waiting, error: framesError, retry: retryFrames, update: updateFrame, remove: removeFrames, reread: rereadFrames,
  } = useFrameLists(ranged, query.classIds !== null)
  const frames = key === null ? null : lists.get(key) ?? null
  const busyKeys = useMemo(() => new Set(usable.filter(isExtracting).map(entry => entry.key)), [usable])
  /** Why no frame of this video can be deleted now; null when they can. */
  const deleteBlocked = key !== null && busyKeys.has(key) ? DELETE_BUSY : null
  const searchInput = useRef<HTMLInputElement>(null)
  const [chosenClass, setChosenClass] = useState<number | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const canvas = useRef<BoxCanvasHandle>(null)
  /** Saving before going there: until then the old frame is still on the screen, but no longer meant. */
  const movingTo = useRef<FramePlace | null>(null)
  /** Which frame's picture is on the screen, and since when. */
  const shown = useRef({ videoKey: '', index: -1, since: 0 })
  /** C pressed right after moving on, before the annotation of this frame arrived. */
  const copyWhenLoaded = useRef<FramePlace | null>(null)
  /** The model is looking at a frame; its answer replaces that frame's annotation. */
  const [detecting, setDetecting] = useState(false)
  /** The same at once: a second key press may come before the page shows the first. */
  const detectingNow = useRef(false)
  const [detectError, setDetectError] = useState<string | null>(null)
  /** Frames to delete once the user agrees, in list order; the dialog is open while set. */
  const [doomed, setDoomed] = useState<readonly FrameRef[] | null>(null)
  const [deleting, setDeleting] = useState(false)
  /** 同上，立即生效：Shift+Delete 不弹框，第二下可能在页面显示出第一下之前就来了。 */
  const deletingNow = useRef(false)
  /** 删除失败的原因：对话框开着时写在框里，Shift+Delete 删的写在画面上方。 */
  const [deleteError, setDeleteError] = useState<string | null>(null)

  // Where to start when no frame is given, or it does not exist: the first one still to annotate or confirm
  const wanted = place.videoKey === key ? place.index : null
  const frame = frames?.find(entry => entry.index === wanted)
    ?? (video && frames?.find(entry => isOpen(entry) && meetsQuery(video, entry, query)))
    ?? frames?.find(isOpen) ?? frames?.[0] ?? null
  const index = frame?.index ?? null
  /** 正在看的帧。 */
  const openAt = useMemo<FrameRef | null>(() => key !== null && index !== null ? { videoKey: key, index } : null, [key, index])
  const results = useMemo(() => findFrames(ranged, lists, query, openAt), [ranged, lists, query, openAt])
  const { before: preceding, after: following } = useMemo(() => neighbours(results.order, openAt), [results, openAt])

  const session = useAnnotationSession(key, index, (savedKey, savedIndex, now, before) => {
    updateFrame(savedKey, savedIndex, now)
    countFrame(savedKey, before.status, now.status)
  })
  const { snapshot, saveState } = session
  const boxes = snapshot?.boxes ?? []
  const selected = boxes.find(box => box.id === selectedId) ?? null
  const activeClassId = classes.some(entry => entry.id === chosenClass) ? chosenClass : classes[0]?.id ?? null
  /** The frame that is open, for answers that arrive after the user may have moved on. */
  const here = useRef<{ key: string | null; index: number | null }>({ key, index })
  useEffect(() => { here.current = { key, index } }, [key, index])

  // Pin the starting frame: the "first one to annotate" changes as soon as it is annotated
  useEffect(() => {
    if (key !== null && index !== null && (place.videoKey !== key || place.index !== index)) onPlace({ videoKey: key, index })
  }, [key, index, place.videoKey, place.index, onPlace])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), 3500)
    return () => window.clearTimeout(timer)
  }, [notice])

  // A model labelled the open frame, or its suggestion was cleared: show that, unless the user is working on it
  const { flush, reload, canUndo, canRedo } = session
  const listedStatus = frame?.status
  const showListed = useRef(() => {})
  useEffect(() => {
    showListed.current = () => {
      const untouched = snapshot !== null && !canUndo && !canRedo && saveState.kind === 'saved' && !canvas.current?.isDragging()
      if (untouched && listedStatus !== snapshot.status) reload()
    }
  })
  useEffect(() => showListed.current(), [listedStatus])

  // 别的页面要按现在的标注文件算东西时（标注质检回到列表），先等这里手上的改动存完
  useEffect(() => {
    setLabelFlusher(flush)
    return () => setLabelFlusher(null)
  }, [flush, setLabelFlusher])

  // 别的页面改了一帧的标注文件（标注质检页上按模型改的）：列表里它有没有框、有哪些类别要重读。这里开着的正是这
  // 一帧的话，手里的标注和它的版本都旧了，再改会存不上：等手上的存完就重读。开着的不是它就不用管，打开时读到的
  // 就是新的
  const staleEdit = useRef<LabelEdit | null>(null)
  useEffect(() => {
    if (!labelEdit) return
    staleEdit.current = labelEdit
    rereadFrames(labelEdit.videoKey)
  }, [labelEdit, rereadFrames])
  const saving = saveState.kind === 'unsaved' || saveState.kind === 'saving'
  useEffect(() => {
    const edit = staleEdit.current
    if (!edit) return
    if (edit.videoKey !== key || edit.index !== index) staleEdit.current = null
    else if (!saving) {
      staleEdit.current = null
      reload()
    }
  }, [labelEdit, key, index, saving, reload])

  // -- moving between frames ------------------------------------------------------------------

  /** Saves first; when that fails the page stays on the frame and shows why. */
  const open = useCallback(async (next: FramePlace) => {
    if (movingTo.current) return
    movingTo.current = next
    let leaving = false
    try {
      if (await flush()) {
        setSelectedId(null)
        setNotice(null)
        setDetectError(null)
        setDeleteError(null)
        onPlace(next)
        leaving = true
      }
    } finally {
      if (!leaving) movingTo.current = null // 去成了的话等页面真的换过去再放开，见下面
    }
  }, [flush, onPlace])

  // 页面换到了新的位置才不算「正在去」：同一批 effect 里 keyHandler 也换成了新这一帧的，中间插不进按键。
  // 在 onPlace 之后马上放开的话，页面重画之前按下的键（比如 W 之后紧跟着的 X）会落在刚离开的那一帧上
  useEffect(() => { movingTo.current = null }, [place])
  const openFrame = useCallback((videoKey: string, next: number) => { void open({ videoKey, index: next }) }, [open])

  /** 上一帧、下一帧按列表走：筛选过的只在符合的帧之间走，范围里有几个视频时也跨到下一个视频。 */
  function step(target: FrameRef | null, end: string) {
    if (target) void open(target)
    else setNotice(isNarrowed(query) ? `${end}（当前筛选下）` : end)
  }
  const goNext = () => step(following, '已经是最后一帧')
  const goBack = () => step(preceding, '已经是第一帧')

  // The next image is usually in the browser's cache by the time it is needed
  useEffect(() => {
    if (snapshot && following) new Image().src = frameImageUrl(following.videoKey, following.index)
  }, [snapshot, following])

  // -- searching ---------------------------------------------------------------------------------

  /** 换了范围、而正在看的视频不在新范围里：读到那些视频的帧以后，跳到找到的第一张。 */
  const jumpInto = useRef<VideoRange | null>(null)

  function chooseRange(range: VideoRange) {
    jumpInto.current = key !== null && !rangeHas(range, key) ? range : null
    onFilter({ ...filter, range })
  }

  useEffect(() => {
    const range = jumpInto.current
    if (range === null) return
    if (range !== filter.range) { jumpInto.current = null; return } // 范围又换了（比如从别的页面过来）
    if (range !== shownFilter.range || waiting > 0) return // 列表还没按新范围画出来，或者帧还没读到
    jumpInto.current = null
    const first = results.found.find(ref => ref.videoKey !== key)
    if (first) void open(first)
  })

  /** 搜索框里按回车：打开找到的第一张。按框里现在的字找，不等列表跟上。 */
  function openFirstFound() {
    const first = findFrames(ranged, lists, toQuery(filter, classes), openAt).found[0]
    if (!first) { setNotice(waiting > 0 ? '还在读取帧，稍等再按回车' : '没有找到符合条件的图片'); return }
    searchInput.current?.blur() // 接着就能用快捷键
    if (!sameFrame(first, openAt)) void open(first)
  }

  // -- editing ----------------------------------------------------------------------------------

  function pickClass(id: number) {
    setChosenClass(id)
    if (selected && selected.classId !== id) {
      session.apply(withBoxes(boxes.map(box => box === selected ? { ...box, classId: id } : box)))
    }
  }

  function acceptClasses(next: readonly LabelClass[]) {
    setNotice(null) // it may have asked for this
    setClasses(next)
    const added = next.at(-1)
    if (added) setChosenClass(added.id)
  }

  function remove(id: string | null) {
    if (!boxes.some(box => box.id === id)) return
    session.apply(withBoxes(boxes.filter(box => box.id !== id)))
    setSelectedId(null)
  }

  function finish(next: Snapshot) {
    session.apply(next)
    goNext()
  }

  /** The user has had the chance to see this frame, and is not on the way to another one. */
  function wasSeen(): boolean {
    const { videoKey, index: shownIndex, since } = shown.current
    return !movingTo.current && videoKey === key && shownIndex === index && performance.now() - since >= MIN_LOOK_MS
  }

  function confirm() {
    if (snapshot?.status === 'suggested' && wasSeen()) finish(confirmSuggestion(snapshot))
  }

  function markEmpty() {
    if (!snapshot || !wasSeen()) return
    // Suggested boxes are not the user's work: they may go without asking
    if (boxes.length > 0 && snapshot.status !== 'suggested') setNotice('这一帧有标注框。确实没有目标的话，先删除框再标记')
    else finish({ status: 'done', boxes: [] })
  }

  function skip() {
    if (!snapshot || !wasSeen()) return
    if (snapshot.status === 'skipped') session.apply(toggleSkipped(snapshot))
    else finish(toggleSkipped(snapshot))
  }

  async function copyPrevious() {
    const previous = frames?.findLast(entry => entry.index < (index ?? -1))
    if (key === null) return
    if (movingTo.current || !snapshot) { copyWhenLoaded.current = movingTo.current ?? { videoKey: key, index }; return }
    if (!previous) { setNotice('这是第一帧，没有可以复制的上一帧'); return }
    try {
      const { boxes: copied } = await getAnnotation(key, previous.index)
      const next = addBoxes(snapshot, copied)
      if (copied.length === 0) setNotice('上一帧没有标注框')
      else if (next === snapshot) setNotice('上一帧的框已经都在这里了')
      else session.apply(next)
    } catch (error) {
      setNotice(errorMessage(error))
    }
  }

  // -- deleting frames ----------------------------------------------------------------------------

  /** 列表上的按钮：先弹框确认。 */
  function askDelete(refs: readonly FrameRef[]) {
    if (refs.length === 0 || movingTo.current || deletingNow.current) return
    setDeleteError(null)
    setDoomed(refs)
  }

  function closeDeleteDialog() {
    setDoomed(null)
    setDeleteError(null)
  }

  /**
   * Shift+Delete：不弹框，直接删掉正在看的这张，删完到下一张。和 S / N / X 一样，刚换过来、还没让人看清的
   * 不删，免得连按两下把下一张也删了。
   */
  function deleteShown() {
    if (openAt === null || movingTo.current || deletingNow.current) return
    if (deleteBlocked) { setNotice(deleteBlocked); return }
    const { videoKey, index: shownIndex } = shown.current
    if (videoKey !== key || shownIndex !== index) {
      setNotice('图片显示出来以后才能按 Shift+Delete 删除；显示不出来的请点左侧「删除当前图片」')
      return
    }
    if (wasSeen()) void deleteNow([openAt])
  }

  /** 对话框里点了「删除」。 */
  async function deleteDoomed() {
    if (doomed && await deleteNow(doomed)) setDoomed(null)
  }

  /**
   * 删掉这些帧，返回是否都删成。它们可以来自几个视频，一个视频发一次。正在看的那张在其中时，它没保存的框也
   * 一起不要，删完到列表里的下一张：删的过程中算作正在去下一张（movingTo），按键和点别的帧都先不理。
   */
  async function deleteNow(refs: readonly FrameRef[]): Promise<boolean> {
    if (deletingNow.current) return false
    const gone = new Set(refs.map(frameId))
    const openGone = openAt !== null && gone.has(frameId(openAt))
    let target: FramePlace | null = null
    if (openAt !== null && openGone) {
      // 列表里的下一张；列表里没有了，就是这个视频里剩下的下一帧
      const remaining = (frames ?? []).filter(entry => !gone.has(frameId({ videoKey: openAt.videoKey, index: entry.index })))
      target = placeAfterDelete(results.order, gone, openAt)
        ?? { videoKey: openAt.videoKey, index: nextAfterDelete(remaining.map(entry => entry.index), openAt.index) }
    }
    let left = false
    const leave = () => {
      if (!target) return
      setSelectedId(null)
      setDetectError(null)
      onPlace(target)
      left = true
    }
    deletingNow.current = true
    if (openGone) movingTo.current = target
    setDeleting(true)
    setDeleteError(null)
    let deleted = 0
    let missing = 0
    let openDeleted = false
    try {
      if (openGone) await session.abandon() // nothing of it may be written after it is gone
      for (const [videoKey, indexes] of byVideo(refs)) {
        const { deleted: count, video: changed } = await deleteFrames(videoKey, indexes)
        const asked = new Set(indexes)
        setVideo(changed)
        removeFrames(videoKey, asked)
        deleted += count
        missing += asked.size - count
        if (openGone && videoKey === openAt?.videoKey) openDeleted = true
      }
      leave()
      setNotice(`已删除 ${deleted} 张图片${missing > 0 ? `；另外 ${missing} 张之前已经不在了` : ''}`)
      return true
    } catch (error) {
      setDeleteError(errorMessage(error))
      if (copyWhenLoaded.current === target) copyWhenLoaded.current = null // 期间按的 C：没有去那一帧
      if (openDeleted) leave() // 正在看的那张已经删掉了，照样去下一张
      else if (openGone) session.reload() // show what is on disk: some frames may be gone, the open one too
      if (deleted > 0) setNotice(`已删除 ${deleted} 张图片，其余的没有删成`)
      void refreshVideos()
      return false
    } finally {
      if (openGone && !left) movingTo.current = null // 去了下一张的话，和 open 一样等页面换过去再放开
      deletingNow.current = false
      setDeleting(false)
    }
  }

  // The model the 自动标注 page has open, with the settings auto-labelling used last
  const choices = autoLabel?.choices ?? null
  const chosenModel = modelPath ?? choices?.modelPath ?? ''
  const model: DetectModel | null = choices && chosenModel
    ? { modelPath: chosenModel, confidence: choices.confidence, classMap: choices.classMap } : null

  /** Replace the frame's annotation with what the model finds; Ctrl+Z brings the old one back. */
  async function labelWithModel() {
    if (key === null || index === null || !snapshot || detectingNow.current || movingTo.current) return
    if (!model) { setNotice('先在「自动标注」页选择模型'); return }
    detectingNow.current = true
    setDetecting(true)
    setDetectError(null)
    setNotice(null)
    const stillHere = () => here.current.key === key && here.current.index === index && !movingTo.current
    try {
      const { boxes: found } = await detectFrame(key, index, model)
      if (!stillHere()) return
      let had = false
      const replaced = session.update(current => {
        had = current.status !== 'pending'
        return replaceWithDetection(current, found)
      })
      if (!replaced) return
      setSelectedId(null)
      const undoHint = had ? '，替换了原来的标注（Ctrl+Z 可恢复）' : ''
      setNotice(found.length > 0
        ? `模型标出 ${found.length} 个框${undoHint}；都对就按 S 确认`
        : had ? '模型没有找到目标，已清空这一帧的标注（Ctrl+Z 可恢复）' : '模型没有找到目标')
    } catch (error) {
      if (stillHere()) setDetectError(errorMessage(error))
    } finally {
      detectingNow.current = false
      setDetecting(false)
    }
  }

  const copyHandler = useRef(copyPrevious)
  useEffect(() => { copyHandler.current = copyPrevious })
  useEffect(() => {
    const early = copyWhenLoaded.current
    if (!snapshot || !early) return
    copyWhenLoaded.current = null
    if (early.videoKey === key && early.index === index) void copyHandler.current()
  }, [snapshot, key, index])

  // -- keyboard -----------------------------------------------------------------------------------

  function onKey(event: KeyboardEvent) {
    if (!visible || event.defaultPrevented || isTyping(event.target) || document.querySelector('dialog[open]')) return
    const name = event.key.toLowerCase()
    const command = event.ctrlKey || event.metaKey
    const run = (action: () => void) => { event.preventDefault(); action() }
    if (movingTo.current && !(name === 'c' && !command)) return // it would change the frame being left
    if (command) {
      if (name === 'z') run(event.shiftKey ? session.redo : session.undo)
      else if (name === 'y') run(session.redo)
      else if (name === 's') run(() => void session.flush())
      return
    }
    if (event.altKey) return
    if (name === 'arrowright' || name === 'w') run(goNext)
    else if (name === 'arrowleft' || name === 'q') run(goBack)
    else if (name === 'delete' && event.shiftKey) run(() => { if (!event.repeat) deleteShown() }) // 按住不放不连着删
    else if (name === 'delete' || name === 'backspace') run(() => remove(selectedId))
    else if (name === 'escape') setSelectedId(null)
    else if (event.repeat) return // held down, the keys below would run through the video
    else if (name === 'c') run(() => void copyPrevious())
    else if (name === 'a') run(() => void labelWithModel())
    else if (name === 's') run(confirm)
    else if (name === 'n') run(markEmpty)
    else if (name === 'x') run(skip)
    else if (name === 'f') run(() => canvas.current?.fit())
    else if (name === '/') run(() => searchInput.current?.focus())
    else if (/^[1-9]$/.test(name) && classes[Number(name) - 1]) run(() => pickClass(Number(name) - 1))
  }
  const keyHandler = useRef(onKey)
  useEffect(() => { keyHandler.current = onKey })
  useEffect(() => {
    const listener = (event: KeyboardEvent) => keyHandler.current(event)
    window.addEventListener('keydown', listener)
    return () => window.removeEventListener('keydown', listener)
  }, [])

  // -- view -----------------------------------------------------------------------------------------

  if (!loaded) return <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取保存位置…</h3></div>
  if (!video) {
    const busy = videos.some(isExtracting)
    return <section className="mg-panel">
      <EmptyState icon={Film} title={busy ? '正在抽帧，马上就能标注' : '还没有可以标注的帧'} description={busy
        ? '抽出第一批帧后会自动显示在这里。'
        : '导入视频后会自动抽出图片，然后在这里逐张画框。'}>
        {!busy && <button type="button" className="mg-btn mg-primary" onClick={onImport}>导入视频<ArrowRight size={16} /></button>}
      </EmptyState>
    </section>
  }
  const done = frames?.filter(entry => entry.status === 'done').length ?? video.doneCount
  const suggested = frames?.filter(entry => entry.status === 'suggested').length ?? video.suggestedCount
  const skipped = frames?.filter(entry => entry.status === 'skipped').length ?? video.skippedCount
  const total = frames?.length ?? video.frameCount
  const atWork = isExtracting(video) ? '，还在抽帧' : isLabelling(autoLabel?.job) && autoLabel!.job!.videoKeys.includes(video.key) ? '，正在自动标注' : ''
  const nameOf = (videoKey: string) => usable.find(entry => entry.key === videoKey)?.name ?? videoKey
  // 什么都没找到时代替列表；还有视频的帧没读到时先不下结论
  const empty = results.found.length > 0 || waiting > 0 ? null : <div className="an-note an-empty">
    没有符合筛选条件的图片。
    {filter.range.kind === 'current' && usable.length > 1 && <button type="button" className="mg-text-button"
      onClick={() => chooseRange({ kind: 'all' })}>在全部视频里找</button>}
  </div>

  return <div className="an-layout">
    <section className="mg-panel an-side" aria-label="视频与帧">
      <div className="an-video">
        <select aria-label="选择视频" value={video.key} onChange={event => void open({ videoKey: event.target.value, index: null })}>
          {usable.map(entry => <option key={entry.key} value={entry.key}>{entry.name}</option>)}
        </select>
        <progress className="mg-progress" aria-label="标注进度" value={done + skipped} max={Math.max(total, 1)} />
        <small>已标注 {done}{suggested > 0 && ` · 待确认 ${suggested}`}{skipped > 0 && ` · 跳过 ${skipped}`} · 共 {total} 帧{atWork}</small>
      </div>
      <FrameSearch filter={filter} classes={classes} videos={usable} openKey={video.key} inputRef={searchInput}
        onFilter={onFilter} onRange={chooseRange} onSubmit={openFirstFound} />
      {framesError && <div className="an-note" role="alert">{framesError}<button type="button" className="mg-text-button" onClick={retryFrames}>重试</button></div>}
      {waiting > 0 && !framesError && (ranged.length > 1 || query.classIds !== null) && <p className="an-note an-reading" role="status">
        <LoaderCircle size={13} className="spin" />{query.classIds !== null ? '正在读取各帧的类别' : '正在读取帧列表'}，还有 {waiting} 个视频…
      </p>}
      {frames && <FrameList key={filter.range.kind === 'current' ? video.key : 'range'} groups={results.groups} grouped={ranged.length > 1}
        current={openAt} status={filter.status} counts={results.counts} onStatus={status => onFilter({ ...filter, status })}
        onOpen={openFrame} busyKeys={busyKeys} onDelete={askDelete} empty={empty} />}
    </section>

    <section className="mg-panel an-main" aria-label="标注">
      <div className="an-toolbar">
        <button type="button" className="icon-button" aria-label="上一帧" title="上一帧（Q / ←）" onClick={goBack}><ArrowLeft size={16} /></button>
        <span className="an-place" title={openAt ? imageName(openAt) : undefined}>
          {frame ? <><b>{formatDuration(frame.seconds, true)}</b> / {formatDuration(video.durationSeconds)}</> : '—'}
        </span>
        <button type="button" className="icon-button" aria-label="下一帧" title="下一帧（W / →）" onClick={goNext}><ArrowRight size={16} /></button>
        <span className="an-divider" />
        <button type="button" className="icon-button" aria-label="撤销" title="撤销（Ctrl+Z）" disabled={!session.canUndo} onClick={session.undo}><Undo2 size={16} /></button>
        <button type="button" className="icon-button" aria-label="重做" title="重做（Ctrl+Y）" disabled={!session.canRedo} onClick={session.redo}><Redo2 size={16} /></button>
        <span className="an-divider" />
        <button type="button" className="mg-btn mg-secondary mg-small" title="把上一帧的框复制过来（C）" disabled={!snapshot} onClick={() => void copyPrevious()}><Copy size={14} />复制上一帧</button>
        <button type="button" className="mg-btn mg-secondary mg-small" title="画面里没有要标的目标，作为负样本（N）" disabled={!snapshot} onClick={markEmpty}><SquareDashed size={14} />无目标</button>
        <button type="button" className="mg-btn mg-secondary mg-small" title="不放进数据集，如模糊的画面（X）" disabled={!snapshot} onClick={skip}><Ban size={14} />{snapshot?.status === 'skipped' ? '取消跳过' : '跳过'}</button>
        <button type="button" className="mg-btn mg-secondary mg-small" disabled={!snapshot || !model || detecting} onClick={() => void labelWithModel()}
          title={model ? `用模型 ${fileName(model.modelPath)} 标注这一帧，替换已有的标注（A）；模型在「自动标注」页选择` : '先在「自动标注」页选择模型'}>
          {detecting ? <LoaderCircle size={14} className="spin" /> : <WandSparkles size={14} />}模型标注
        </button>
        {snapshot?.status === 'suggested' && <button type="button" className="mg-btn mg-primary mg-small" title="模型标的框都对，确认并到下一帧（S）" onClick={confirm}><CheckCheck size={14} />确认</button>}
        <span className={`an-save is-${saveState.kind}`} role="status">
          {saveState.kind === 'saved' ? <Check size={13} /> : saveState.kind === 'failed' ? <TriangleAlert size={13} /> : <LoaderCircle size={13} className="spin" />}
          {SAVE_TEXT[saveState.kind]}
        </span>
      </div>
      {saveState.kind === 'failed' && <MessageBanner kind="error">{saveState.message}{' '}
        {!saveState.conflict && <button type="button" className="mg-text-button" onClick={() => void session.flush()}>重试</button>}{' '}
        <button type="button" className="mg-text-button" onClick={session.reload}>放弃我的修改并重新加载</button>
      </MessageBanner>}
      {session.loadError && <MessageBanner kind="error">{session.loadError} <button type="button" className="mg-text-button" onClick={session.reload}>重试</button></MessageBanner>}
      {detectError && <MessageBanner kind="error" onClose={() => setDetectError(null)}>{detectError}</MessageBanner>}
      {deleteError && !doomed && <MessageBanner kind="error" onClose={() => setDeleteError(null)}>删除失败：{deleteError}</MessageBanner>}
      {index !== null && <BoxCanvas
        ref={canvas} imageUrl={frameImageUrl(video.key, index)} boxes={boxes} suggested={snapshot?.status === 'suggested'}
        classes={classes} selectedId={selectedId}
        activeClassId={activeClassId} disabled={!snapshot} onSelect={setSelectedId}
        onChange={(next, id) => { session.apply(withBoxes(next)); setSelectedId(id) }}
        onClassMissing={() => setNotice('先在右侧添加类别，再画框')}
        onShown={() => { shown.current = { videoKey: video.key, index, since: performance.now() } }}
      />}
      <p className="an-notice" role="status">{notice ?? (snapshot ? STATUS_HINT[snapshot.status] : null)}</p>
    </section>

    {doomed && <Dialog title={doomed.length === 1 ? '删除这张图片？' : `删除 ${doomed.length} 张图片？`} dismissDisabled={deleting}
      onClose={closeDeleteDialog}>
      <div className="dialog-content">
        <p>
          {doomed.length === 1
            ? <>「{nameOf(doomed[0].videoKey)}」的第 {doomed[0].index} 帧</>
            : byVideo(doomed).size === 1
              ? <>「{nameOf(doomed[0].videoKey)}」里选中的 <strong>{doomed.length} 张</strong>图片</>
              : <>{byVideo(doomed).size} 个视频里选中的 <strong>{doomed.length} 张</strong>图片</>}
          连同标注（包括跳过标记和待确认的框）会从保存位置删除，<strong>不能恢复</strong>。以后再导入同一个视频也不会再抽出这些帧。
        </p>
        {deleteError && <p className="mg-field-error" role="alert">{deleteError}</p>}
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={deleting} onClick={closeDeleteDialog}>取消</button>
          <button type="button" className="mg-btn mg-danger" disabled={deleting} onClick={() => void deleteDoomed()}>
            {deleting ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={15} />}删除
          </button>
        </div>
      </div>
    </Dialog>}

    <section className="mg-panel an-side" aria-label="类别与标注框">
      <ClassPicker classes={classes} activeId={selected?.classId ?? activeClassId} boxes={boxes} onPick={pickClass} onClasses={acceptClasses} />
      <section className="an-section an-boxes-section" aria-label="本帧标注">
        <h2>本帧标注<small>{boxes.length}</small></h2>
        {boxes.length === 0
          ? <p className="an-note">{snapshot?.status === 'done' ? '已标记为无目标（负样本）。' : '在画面上按住拖动来画框。'}</p>
          : <ul className="an-boxes">{boxes.map((box, position) => <li key={box.id} className={box.id === selectedId ? 'is-selected' : ''}>
            <button type="button" className="an-box" aria-pressed={box.id === selectedId} onClick={() => setSelectedId(box.id)}>
              <span className="mg-swatch" style={{ background: classColor(box.classId) }} />
              <span className="an-class-name">{className(classes, box.classId)}</span>
              <small>{Math.round((box.x2 - box.x1) * video.width)}×{Math.round((box.y2 - box.y1) * video.height)}</small>
            </button>
            <button type="button" className="icon-button" aria-label={`删除第 ${position + 1} 个框`} title="删除（Delete）" onClick={() => remove(box.id)}><Trash2 size={14} /></button>
          </li>)}</ul>}
      </section>
    </section>
  </div>
}
