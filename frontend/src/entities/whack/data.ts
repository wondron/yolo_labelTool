import type {
  WhackDataBusyWire, WhackDataChangeResponseWire, WhackDataPartWire, WhackDataPreviewResponseWire,
  WhackDataResponseWire, WhackDataScopeWire, WhackDataSelectionWire, WhackDataSessionRowWire, WhackDataTotalsWire,
  WhackTrashEntryWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'
import { listOf, toWhackSessionRow, type WhackSessionRow } from './model'

/**
 * 数据管理: records taken out of the database into the trash, brought back, or thrown away for good
 * (backend app/services/whack/cleanup.py).
 */
export type WhackDataScope = WhackDataScopeWire
/** tapping: a session is under way; tidying: records are being taken out or brought back right now. */
export type WhackDataBusy = WhackDataBusyWire
/** How a trash entry was picked; unknown: nobody wrote it down (it was not taken out on the page). */
export type WhackTrashScope = WhackDataScope | 'unknown'

const BUSY: readonly WhackDataBusy[] = ['tapping', 'tidying']
const TRASH_SCOPES: readonly WhackTrashScope[] = ['sessions', 'range', 'all', 'unknown']

/**
 * What to take out: whole sessions, the animals first seen in a stretch of time (with the taps on them), or
 * all there is. The stretch is local time as a datetime-local input gives it (2026-12-08T11:52:03); a side
 * left open (null) has no bound.
 */
export type WhackDataSelection =
  | { scope: 'sessions'; sessionIds: readonly number[] }
  | { scope: 'range'; start: string | null; end: string | null }
  | { scope: 'all' }

export function toSelectionBody(selection: WhackDataSelection): WhackDataSelectionWire {
  if (selection.scope === 'sessions') return { scope: 'sessions', session_ids: [...selection.sessionIds] }
  if (selection.scope === 'all') return { scope: 'all' }
  const body: WhackDataSelectionWire = { scope: 'range' }
  if (selection.start) body.start = selection.start
  if (selection.end) body.end = selection.end
  return body
}

/** A session as 数据管理 lists it: with what it takes on the disk. */
export interface WhackDataSession extends WhackSessionRow {
  /** Local time its records end (ISO 8601); null when nobody knows when it began. */
  until: string | null
  /** Its pictures on the disk. */
  keyframes: number
  keyframeBytes: number
  /** The one being played now: it cannot be touched. */
  running: boolean
}

/** One time records were taken out: what the trash holds of it. */
export interface WhackTrashEntry {
  /** Names it for bringing back and throwing away. */
  name: string
  createdAt: string
  scope: WhackTrashScope
  /** scope range: the stretch that was asked for. */
  start: string | null
  end: string | null
  /** The sessions its records belong to. */
  sessionIds: readonly number[]
  /** Those that left whole; the others are still in the records, a stretch short. */
  wholeSessionIds: readonly number[]
  moles: number
  clicks: number
  keyframes: number
  /** What it takes on the disk: freed only when it is thrown away for good. */
  bytes: number
  /** When its first and last record are from. */
  firstAt: string | null
  lastAt: string | null
  /** Pictures that were in use and stayed where they were when it was taken out. */
  leftBehind: number
  /** Why it cannot be read: it can only be thrown away. */
  problem: string | null
}

export interface WhackDataTotals {
  sessions: number
  moles: number
  clicks: number
  keyframes: number
  keyframeBytes: number
  dbBytes: number
  firstAt: string | null
  lastAt: string | null
}

export interface WhackData {
  /** Why nothing can be taken out or brought back now; null: it can. */
  busy: WhackDataBusy | null
  totals: WhackDataTotals
  /** Newest first. */
  sessions: readonly WhackDataSession[]
  /** Newest first. */
  trash: readonly WhackTrashEntry[]
  trashBytes: number
}

/** The records after they were changed. */
export interface WhackDataChange extends WhackData {
  /** Taken out: the new entry of the trash; brought back: the entry that was; thrown away: null. */
  entry: WhackTrashEntry | null
  /** How many entries were thrown away for good. */
  discarded: number
}

/** What a selection takes of one session. */
export interface WhackDataPart {
  sessionId: number
  startedAt: string
  /** All its records are in the selection: the session goes with them. */
  whole: boolean
  moles: number
  clicks: number
  keyframes: number
  /** Time spent tapping that goes with them. */
  seconds: number
}

/** What a selection would take out, before anything is. */
export interface WhackDataPreview {
  sessions: number
  wholeSessions: number
  moles: number
  clicks: number
  keyframes: number
  seconds: number
  parts: readonly WhackDataPart[]
}

function toDataSession(value: unknown): WhackDataSession | null {
  const row = toWhackSessionRow(value)
  const body = untrusted<WhackDataSessionRowWire>(value)
  const keyframes = asCount(body?.keyframes)
  const keyframeBytes = asCount(body?.keyframe_bytes)
  if (!row || !body || keyframes === null || keyframeBytes === null || typeof body.running !== 'boolean') return null
  return { ...row, keyframes, keyframeBytes, until: asText(body.until), running: body.running }
}

export function toWhackTrashEntry(value: unknown): WhackTrashEntry | null {
  const body = untrusted<WhackTrashEntryWire>(value)
  const name = asText(body?.name)
  const createdAt = asText(body?.created_at)
  const scope = asOneOf(body?.scope, TRASH_SCOPES)
  const sessionIds = listOf(body?.session_ids, asCount)
  const wholeSessionIds = listOf(body?.whole_session_ids, asCount)
  const moles = asCount(body?.moles)
  const clicks = asCount(body?.clicks)
  const keyframes = asCount(body?.keyframes)
  const bytes = asCount(body?.bytes)
  if (
    !body || !name || !createdAt || !scope || !sessionIds || !wholeSessionIds || moles === null || clicks === null
    || keyframes === null || bytes === null
  ) {
    return null
  }
  return {
    name, createdAt, scope, sessionIds, wholeSessionIds, moles, clicks, keyframes, bytes,
    start: asText(body.start),
    end: asText(body.end),
    firstAt: asText(body.first_at),
    lastAt: asText(body.last_at),
    leftBehind: asCount(body.left_behind) ?? 0,
    problem: asText(body.problem),
  }
}

function toTotals(value: unknown): WhackDataTotals | null {
  const body = untrusted<WhackDataTotalsWire>(value)
  const sessions = asCount(body?.sessions)
  const moles = asCount(body?.moles)
  const clicks = asCount(body?.clicks)
  const keyframes = asCount(body?.keyframes)
  const keyframeBytes = asCount(body?.keyframe_bytes)
  const dbBytes = asCount(body?.db_bytes)
  if (
    !body || sessions === null || moles === null || clicks === null || keyframes === null || keyframeBytes === null
    || dbBytes === null
  ) {
    return null
  }
  return { sessions, moles, clicks, keyframes, keyframeBytes, dbBytes, firstAt: asText(body.first_at), lastAt: asText(body.last_at) }
}

export function toWhackData(value: unknown): WhackData | null {
  const body = untrusted<WhackDataResponseWire>(value)
  const totals = toTotals(body?.totals)
  const sessions = listOf(body?.sessions, toDataSession)
  const trash = listOf(body?.trash, toWhackTrashEntry)
  const trashBytes = asCount(body?.trash_bytes)
  const busy = body?.busy === null || body?.busy === undefined ? null : asOneOf(body.busy, BUSY)
  if (!body || !totals || !sessions || !trash || trashBytes === null) return null
  if (body.busy !== null && body.busy !== undefined && busy === null) return null
  return { busy, totals, sessions, trash, trashBytes }
}

export function toWhackDataChange(value: unknown): WhackDataChange | null {
  const data = toWhackData(value)
  const body = untrusted<WhackDataChangeResponseWire>(value)
  if (!data || !body) return null
  const entry = body.entry === null || body.entry === undefined ? null : toWhackTrashEntry(body.entry)
  if (body.entry !== null && body.entry !== undefined && entry === null) return null
  return { ...data, entry, discarded: asCount(body.discarded) ?? 0 }
}

function toPart(value: unknown): WhackDataPart | null {
  const body = untrusted<WhackDataPartWire>(value)
  const sessionId = asCount(body?.session_id)
  const startedAt = asText(body?.started_at)
  const moles = asCount(body?.moles)
  const clicks = asCount(body?.clicks)
  const keyframes = asCount(body?.keyframes)
  const seconds = asFiniteNumber(body?.seconds)
  if (
    !body || sessionId === null || !startedAt || typeof body.whole !== 'boolean' || moles === null || clicks === null
    || keyframes === null || seconds === null
  ) {
    return null
  }
  return { sessionId, startedAt, whole: body.whole, moles, clicks, keyframes, seconds }
}

export function toWhackDataPreview(value: unknown): WhackDataPreview | null {
  const body = untrusted<WhackDataPreviewResponseWire>(value)
  const sessions = asCount(body?.sessions)
  const wholeSessions = asCount(body?.whole_sessions)
  const moles = asCount(body?.moles)
  const clicks = asCount(body?.clicks)
  const keyframes = asCount(body?.keyframes)
  const seconds = asFiniteNumber(body?.seconds)
  const parts = listOf(body?.parts, toPart)
  if (
    !body || sessions === null || wholeSessions === null || moles === null || clicks === null || keyframes === null
    || seconds === null || !parts
  ) {
    return null
  }
  return { sessions, wholeSessions, moles, clicks, keyframes, seconds, parts }
}
