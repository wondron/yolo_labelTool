import {
  reasonLabel,
  type WhackConfig, type WhackDataBusy, type WhackDataPart, type WhackDataPreview, type WhackDataSession,
  type WhackKeyframes, type WhackTrashEntry, type WhackUncertainImport,
} from '../../entities/whack'
import { formatBytes } from '../../shared/lib'
import { count, durationText, type OutcomeCounts } from '../whack-stats'

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

function dateOf(text: string | null): Date | null {
  if (!text) return null
  const date = new Date(text)
  return Number.isNaN(date.getTime()) ? null : date
}

function dayOf(date: Date): string {
  return `${date.getMonth() + 1}/${date.getDate()}`
}

function clockOf(date: Date, seconds: boolean): string {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}${seconds ? `:${pad(date.getSeconds())}` : ''}`
}

/** A moment as a datetime-local input takes it, to the second: 2026-12-08T11:52:03, local time. */
function inputOf(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
    + `T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/** 12/8 11:52, local time (11:52:03 with seconds); the text as given when it is not a date, — when there is none. */
export function momentText(iso: string | null, seconds = false): string {
  const date = dateOf(iso)
  if (!date) return iso ?? '—'
  return `${dayOf(date)} ${clockOf(date, seconds)}`
}

/** 12/8 11:52 – 12:05: the day once when both are on the same day. A side nobody knows reads —. */
export function spanText(from: string | null, to: string | null, seconds = false): string {
  const start = dateOf(from)
  const end = dateOf(to)
  const last = start && end && dayOf(start) === dayOf(end) ? clockOf(end, seconds) : momentText(to, seconds)
  return `${momentText(from, seconds)} – ${last}`
}

/** The value of a datetime-local input for a moment, to the second; '' when it is not a date. */
export function toInputValue(iso: string | null): string {
  const date = dateOf(iso)
  return date ? inputOf(date) : ''
}

/**
 * The end of a stretch that is to hold everything up to `iso`: the stretch stops short of its end, and the
 * records keep fractions of a second the page does not show, so the last second is taken whole.
 */
export function toInputEnd(iso: string | null): string {
  const date = dateOf(iso)
  return date ? inputOf(new Date(Math.floor(date.getTime() / 1000) * 1000 + 1000)) : ''
}

/**
 * The value of a datetime-local input as a moment that reads the same anywhere (ISO 8601, UTC): the backend
 * need not be in the browser's time zone. null when the input is empty or not filled in to the end.
 */
export function toInstant(value: string): string | null {
  const date = dateOf(value || null)
  return date ? date.toISOString() : null
}

/** Why a stretch cannot be asked for (yet); null when it can. Both are values of datetime-local inputs. */
export function rangeProblem(start: string, end: string): string | null {
  if (!start && !end) return '请填开始或结束时间，至少一边'
  const from = dateOf(start || null)
  const to = dateOf(end || null)
  if ((start && !from) || (end && !to)) return '时间没有填完整'
  if (from && to && to.getTime() <= from.getTime()) return '结束时间要晚于开始时间'
  return null
}

/**
 * A piece of a session's timeline as the two inputs take it. Seconds count from the session's start; null
 * is from its very start (fromS) or to the end of its records (toS), as the pieces of the trend have it.
 */
export function windowRange(
  session: Pick<WhackDataSession, 'startedAt' | 'until'>, fromS: number | null, toS: number | null,
): { start: string; end: string } {
  const began = dateOf(session.startedAt)
  const at = (seconds: number) => (began ? inputOf(new Date(began.getTime() + seconds * 1000)) : '')
  return {
    start: fromS === null ? toInputValue(session.startedAt) : at(Math.floor(fromS)),
    end: toS === null ? toInputEnd(session.until) : at(Math.ceil(toS)),
  }
}

/** 第 3、4、7 次; a long list is cut: 第 3、4、5、6、7、8 … 次（共 12 次）. */
export function sessionsText(ids: readonly number[], limit = 6): string {
  if (ids.length === 0) return '—'
  if (ids.length <= limit) return `第 ${ids.join('、')} 次`
  return `第 ${ids.slice(0, limit).join('、')} … 次（共 ${ids.length} 次）`
}

/** 70 只 · 480 下 */
export function recordsText(moles: number, clicks: number): string {
  return `${count(moles)} 只 · ${count(clicks)} 下`
}

/** 70 只动物、480 下点击: the same two numbers inside a sentence. */
export function recordsPhrase(moles: number, clicks: number): string {
  return `${count(moles)} 只动物、${count(clicks)} 下点击`
}

/** 210 张 · 33.8 MB; 没有图片 when there are none. */
export function picturesText(files: number, bytes: number): string {
  return files > 0 ? `${count(files)} 张 · ${formatBytes(bytes)}` : '没有图片'
}

/** A session's animals by what became of them, for the bar. */
export function outcomesOfSession(session: WhackDataSession): OutcomeCounts {
  return { killed: session.killed, stolen: session.stolen, escaped: session.escaped, uncertain: session.uncertain }
}

/** How long tapping counts in a session: what was taken out of it is not in it. */
export function countedSeconds(session: Pick<WhackDataSession, 'lastedS' | 'purgedS'>): number {
  return Math.max(0, session.lastedS - session.purgedS)
}

/** Why nothing can be taken out or brought back right now. */
export function busyText(busy: WhackDataBusy): string {
  return busy === 'tapping'
    ? '正在点击，记录还在往里写：清理和恢复要等这一次结束。回收站里的仍然可以彻底删除。'
    : '正在整理记录（清理、恢复或彻底删除），做完之前不能再动。'
}

/** How a trash entry was picked, in a few words. */
export function entryTitle(entry: WhackTrashEntry): string {
  switch (entry.scope) {
    case 'all':
      return '全部记录'
    case 'sessions':
      return `按场次：${sessionsText(entry.sessionIds)}`
    case 'range':
      if (entry.start && entry.end) return `按时间段：${spanText(entry.start, entry.end, true)}`
      if (entry.start) return `按时间段：${momentText(entry.start, true)} 之后`
      return `按时间段：${momentText(entry.end, true)} 之前`
    default:
      return '不是在这个页面清理的'
  }
}

/** What an entry holds of which sessions: 第 14 次（一段）、第 15 次（整场）. */
export function entrySessions(entry: WhackTrashEntry, limit = 4): string {
  if (entry.sessionIds.length === 0) return '—'
  const whole = new Set(entry.wholeSessionIds)
  // All of them whole: said once
  if (entry.sessionIds.every(id => whole.has(id))) {
    return `${sessionsText(entry.sessionIds, limit)}${entry.sessionIds.length > 1 ? '，都是整场' : '（整场）'}`
  }
  const named = entry.sessionIds.slice(0, limit).map(id => `第 ${id} 次（${whole.has(id) ? '整场' : '一段'}）`)
  return named.join('、') + (entry.sessionIds.length > limit ? ` 等 ${entry.sessionIds.length} 次` : '')
}

/** What an entry takes on the disk: 210 张图 · 33.8 MB. Its rows are in the size too. */
export function entrySizeText(entry: Pick<WhackTrashEntry, 'keyframes' | 'bytes'>): string {
  return entry.keyframes > 0 ? `${count(entry.keyframes)} 张图 · ${formatBytes(entry.bytes)}` : formatBytes(entry.bytes)
}

/** One session of a preview: what goes, and what that leaves of it. */
export function partText(part: WhackDataPart): string {
  const taken = part.moles > 0 ? recordsText(part.moles, part.clicks) : '没有动物的空场次'
  const left = part.whole ? '整场移走' : `这一次留下，点击时长少 ${durationText(part.seconds)}`
  return `${taken}，${left}`
}

/** What a preview adds up to, in a sentence; null when the selection holds nothing. */
export function previewText(preview: WhackDataPreview): string | null {
  if (preview.sessions === 0) return null
  const pictures = preview.keyframes > 0 ? `、${count(preview.keyframes)} 张关键帧` : ''
  const whole = preview.wholeSessions === 0 ? ''
    : preview.wholeSessions === preview.sessions ? '，整场移走' : `，其中 ${preview.wholeSessions} 次整场移走`
  return `${recordsPhrase(preview.moles, preview.clicks)}${pictures}，涉及 ${preview.sessions} 次${whole}`
}

/** The keyframes of a mole: when it was first sure, the last frame it was seen in, and its effect. */
export type Shot = keyof WhackKeyframes

export const SHOT_LABELS: Readonly<Record<Shot, string>> = { appear: '出现', last: '最后', effect: '特效' }

/** The keyframe of a mole to show: the kind asked for, else the one it has (the last one first). */
export function shotOf(keyframes: WhackKeyframes, wanted: Shot): { kind: Shot; url: string } | null {
  for (const kind of [wanted, 'last', 'appear', 'effect'] as const) {
    const url = keyframes[kind]
    if (url) return { kind, url }
  }
  return null
}

/** A session in a list to pick from: 第 3 次 · 12/8 11:52. */
export function sessionText(session: WhackDataSession): string {
  return `第 ${session.id} 次 · ${momentText(session.startedAt)}`
}

/** Seconds after a session started, as a clock to the tenth: 1:02.3. */
export function afterStartText(seconds: number): string {
  const tenths = Math.max(0, Math.round(seconds * 10))
  return `${Math.floor(tenths / 600)}:${((tenths % 600) / 10).toFixed(1).padStart(4, '0')}`
}

type LowconfRule = Pick<
  WhackConfig, 'lowconf' | 'lowconfMin' | 'lowconfMax' | 'lowconfGapS' | 'lowconfMaxFrames' | 'lowconfSkipClasses'
>

/** Which frames 低置信度截图 keeps, in words. */
export function lowconfRuleText(config: LowconfRule): string {
  if (!config.lowconf) return '现在是关闭的：点击时不存。'
  const skip = config.lowconfSkipClasses
  return `点击时自动存：画面里有框的置信度不低于 ${config.lowconfMin.toFixed(2)}、低于 ${config.lowconfMax.toFixed(2)}；`
    + `两张至少隔 ${config.lowconfGapS} 秒，每次点击最多 ${count(config.lowconfMaxFrames)} 张，同一位置同一类 10 秒内只存一张。`
    + (skip.length > 0 ? `${skip.map(name => `「${name}」`).join('')}拿不准不算。` : '')
}

type UncertainRule = Pick<WhackConfig, 'uncertainFrames' | 'uncertainMaxFrames' | 'uncertainReasons'>

/** 「不确定的画面」点击时放不放、放哪几张、最多几张，用一句话说。 */
export function uncertainRuleText(config: UncertainRule): string {
  if (!config.uncertainFrames) return '现在是关闭的：点击时不放。'
  if (config.uncertainReasons.length === 0) return '点击时自动放开着，但一种原因都没勾，所以不会放。'
  return '点击时自动放：记成不确定、原因勾了的动物，第一帧没看到它时（模型漏认或认成别的那一帧，最值得标）'
    + '和确认出现时的原始画面（不带框），带特效的再加特效那一张；'
    + `每次点击最多 ${count(config.uncertainMaxFrames)} 张。`
}

/** 「不确定的画面」只放哪些原因的：点击时和「把记录里的放进来」都按它。 */
export function uncertainReasonsText(reasons: readonly string[]): string {
  if (reasons.length === 0) return '一种原因都没勾：「把记录里的放进来」也放不进来。'
  return `只放勾了的 ${count(reasons.length)} 种原因：${reasons.map(reasonLabel).join('；')}。`
}

/** 从记录里放完之后的一句话：放了几张、进了几个视频，没放的各是为什么。 */
export function uncertainImportText(result: WhackUncertainImport): string {
  const head = result.added > 0
    ? `放进了 ${count(result.added)} 张（${count(result.videos)} 次点击）`
    : '没有新的可放'
  const skipped = [
    result.otherReason > 0 && `原因没勾的 ${count(result.otherReason)} 张`,
    result.existing > 0 && `同一帧已经有了的 ${count(result.existing)} 张`,
    result.beforeStart > 0 && `开始点击之前的 ${count(result.beforeStart)} 张`,
    result.missing > 0 && `关键帧文件不在了的 ${count(result.missing)} 张`,
    result.otherSize > 0 && `画面尺寸不一样的 ${count(result.otherSize)} 张`,
  ].filter((part): part is string => typeof part === 'string')
  return skipped.length > 0 ? `${head}；${skipped.join('、')}没放。` : `${head}。`
}
