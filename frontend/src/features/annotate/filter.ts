import { frameFileName, type Frame, type FrameStatus } from '../../entities/frame'
import type { Video } from '../../entities/video'

/** 按标注状态筛选；all：不限。 */
export type StatusFilter = 'all' | FrameStatus

/**
 * 列表里的帧来自哪些视频。current：正在看的那个视频；some：用户指定的几个。正在看的帧所在的视频总在列表里，
 * 哪怕它不在指定的范围内（从别的页面打开、或者在上面的视频下拉框里选的）。
 */
export type VideoRange =
  | { kind: 'current' }
  | { kind: 'all' }
  | { kind: 'some'; keys: readonly string[] }

export interface FrameFilter {
  status: StatusFilter
  /** 图片名称或它所在视频的名称里要有的词，不分大小写；空格隔开的几个词都要有。 */
  text: string
  /** 有这些类别之一的框的帧（待确认的帧看模型的建议）；空：不限类别。 */
  classIds: readonly number[]
  range: VideoRange
}

export const NO_FILTER: FrameFilter = { status: 'all', text: '', classIds: [], range: { kind: 'current' } }

/** 某个视频的某一帧。 */
export interface FrameRef {
  videoKey: string
  index: number
}

/** 一帧在所有视频里唯一的标识。视频的 key 只有字母、数字、_ 和 -，不会有 /。 */
export function frameId({ videoKey, index }: FrameRef): string {
  return `${videoKey}/${index}`
}

export function sameFrame(a: FrameRef | null, b: FrameRef | null): boolean {
  return a !== null && b !== null && a.videoKey === b.videoKey && a.index === b.index
}

function normal(text: string): string {
  return text.normalize('NFKC').toLowerCase()
}

/** 粘贴的文件名常带着扩展名；标注文件（.txt 等）的名字也能找到它的图片。 */
const EXTENSION = /\.(jpe?g|png|bmp|webp|txt|auto|skip)$/

/**
 * 搜索框里的文字要找的词。粘贴的是路径时只看最后一段（文件名），去掉扩展名：从保存位置或数据集里复制来的
 * 文件名、路径都能直接搜。
 */
export function searchTerms(text: string): string[] {
  const last = text.split(/[\\/]/).at(-1) ?? ''
  return normal(last).split(/\s+/).map(word => word.replace(EXTENSION, '')).filter(Boolean)
}

/** 筛选条件，整理成逐帧比对时要用的样子。 */
export interface FrameQuery {
  terms: readonly string[]
  /** null：不限类别。 */
  classIds: ReadonlySet<number> | null
  status: StatusFilter
}

/** 已经不存在的类别（删掉了最后一个类别）不算：它的选项也不在界面上了。 */
export function toQuery(filter: FrameFilter, classes: readonly { id: number }[]): FrameQuery {
  const classIds = filter.classIds.filter(id => classes.some(entry => entry.id === id))
  return { terms: searchTerms(filter.text), classIds: classIds.length > 0 ? new Set(classIds) : null, status: filter.status }
}

/** 除了状态，还有别的条件把帧筛掉了。 */
export function narrowsFrames(query: FrameQuery): boolean {
  return query.terms.length > 0 || query.classIds !== null
}

/** 视频范围之外，名称、类型或状态也在筛选。 */
export function isNarrowed(query: FrameQuery): boolean {
  return narrowsFrames(query) || query.status !== 'all'
}

/** 和一个视频的名称比对时要用到的文字，每个视频算一次。 */
interface VideoNames {
  key: string
  /** 小写、NFKC 之后的 key：文件名的前半部分。 */
  keyText: string
  nameText: string
}

function videoNames(video: Pick<Video, 'key' | 'name'>): VideoNames {
  return { key: video.key, keyText: normal(video.key), nameText: normal(video.name) }
}

/** 「指定视频」里按名称找视频：空格隔开的几个词都要出现在视频名称或 key 里。 */
export function videoMatches(video: Pick<Video, 'key' | 'name'>, text: string): boolean {
  const { keyText, nameText } = videoNames(video)
  return normal(text).split(/\s+/).filter(Boolean).every(word => nameText.includes(word) || keyText.includes(word))
}

/** 名称和类别都符合（不看状态）。类别还没读到的帧（classIds 为 null）不算符合。 */
function meetsWordsAndClasses(names: VideoNames, frame: Frame, query: FrameQuery): boolean {
  if (query.classIds !== null && !frame.classIds?.some(id => query.classIds!.has(id))) return false
  if (query.terms.length === 0) return true
  // frameFileName 的写法，只是 key 已经转成小写
  const file = `${names.keyText}_${String(frame.index).padStart(6, '0')}`
  return query.terms.every(term => file.includes(term) || names.nameText.includes(term))
}

/** 这一帧符合全部筛选条件。 */
export function meetsQuery(video: Pick<Video, 'key' | 'name'>, frame: Frame, query: FrameQuery): boolean {
  return (query.status === 'all' || frame.status === query.status) && meetsWordsAndClasses(videoNames(video), frame, query)
}

/** 这个范围里有没有这个视频；current 指正在看的视频，总是有。 */
export function rangeHas(range: VideoRange, key: string): boolean {
  return range.kind !== 'some' || range.keys.includes(key)
}

/** 列表要显示的视频，按视频列表的顺序：范围里的，加上正在看的那个。 */
export function videosInRange(usable: readonly Video[], range: VideoRange, openKey: string | null): Video[] {
  if (range.kind === 'all') return [...usable]
  const keys = new Set(range.kind === 'some' ? range.keys : [])
  return usable.filter(video => video.key === openKey || keys.has(video.key))
}

/** 列表里一个视频的那一段。 */
export interface FrameGroup {
  video: Video
  /** 按时间顺序：符合筛选的帧，加上正在看的帧（不管它还符不符合：改着改着从筛选里出去的帧不会突然消失）。 */
  frames: readonly Frame[]
  /** 其中符合筛选的帧数。 */
  matches: number
}

export interface FoundFrames {
  /** 有帧要显示的视频。 */
  groups: readonly FrameGroup[]
  /** 列表里的帧，按显示的顺序：上一帧、下一帧和删除后去哪里都按它走。 */
  order: readonly FrameRef[]
  /** 符合全部条件的帧，按显示的顺序。 */
  found: readonly FrameRef[]
  /** 名称和类别都符合的帧，按状态分的个数：状态按钮上显示的数。 */
  counts: Readonly<Record<StatusFilter, number>>
}

/**
 * 在这些视频（按顺序）已经读到的帧里找符合筛选的。还没读到帧的视频先略过，读到了再算进来。
 * open：正在看的帧，总在列表里。
 */
export function findFrames(
  videos: readonly Video[], lists: ReadonlyMap<string, readonly Frame[]>, query: FrameQuery, open: FrameRef | null,
): FoundFrames {
  const counts: Record<StatusFilter, number> = { all: 0, pending: 0, suggested: 0, done: 0, skipped: 0 }
  const groups: FrameGroup[] = []
  const order: FrameRef[] = []
  const found: FrameRef[] = []
  for (const video of videos) {
    const frames = lists.get(video.key)
    if (!frames) continue
    const names = videoNames(video)
    const shown: Frame[] = []
    let matches = 0
    for (const frame of frames) {
      const fits = meetsWordsAndClasses(names, frame, query)
      if (fits) {
        counts.all++
        counts[frame.status]++
      }
      const meets = fits && (query.status === 'all' || frame.status === query.status)
      const ref = { videoKey: video.key, index: frame.index }
      if (meets) {
        matches++
        found.push(ref)
      }
      if (meets || sameFrame(ref, open)) {
        shown.push(frame)
        order.push(ref)
      }
    }
    if (shown.length > 0) groups.push({ video, frames: shown, matches })
  }
  return { groups, order, found, counts }
}

/** 列表里正在看的帧的上一帧和下一帧；它不在列表里时（帧还没读到）都为 null。 */
export function neighbours(order: readonly FrameRef[], open: FrameRef | null): { before: FrameRef | null; after: FrameRef | null } {
  const at = order.findIndex(ref => sameFrame(ref, open))
  if (at < 0) return { before: null, after: null }
  return { before: order[at - 1] ?? null, after: order[at + 1] ?? null }
}

/**
 * 正在看的帧被删掉之后去哪里：列表里它后面第一张没被删的，没有就是前面最近的一张；都没有（或它不在列表里）
 * 时为 null。gone：要删的帧的 frameId。
 */
export function placeAfterDelete(order: readonly FrameRef[], gone: ReadonlySet<string>, open: FrameRef): FrameRef | null {
  const at = order.findIndex(ref => sameFrame(ref, open))
  if (at < 0) return null
  const left = (ref: FrameRef) => !gone.has(frameId(ref))
  return order.slice(at + 1).find(left) ?? order.slice(0, at).findLast(left) ?? null
}

/** 按视频分开，视频和帧都保持原来的顺序：删除要一个视频一个视频地发。 */
export function byVideo(refs: readonly FrameRef[]): Map<string, number[]> {
  const groups = new Map<string, number[]>()
  for (const { videoKey, index } of refs) {
    const indexes = groups.get(videoKey)
    if (indexes) indexes.push(index)
    else groups.set(videoKey, [index])
  }
  return groups
}

/** 图片的文件名，带 .jpg：鼠标停在列表的一帧或画面上方的时间上时显示，搜索时就是搜它。 */
export function imageName(ref: FrameRef): string {
  return `${frameFileName(ref.videoKey, ref.index)}.jpg`
}
