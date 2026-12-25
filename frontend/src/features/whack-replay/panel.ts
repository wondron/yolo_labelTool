import {
  ID_PATTERN, toPlanWire, type ReplayPlan, type ReplaySessionRow, type ReplayShuffle,
} from '../../entities/whack-replay'
import { count, durationText } from '../whack-stats'
import { startedShort } from './table'

/**
 * 「来财复盘」整页（WhackReplayPanel.tsx）用的纯函数：先看哪一场、对局下拉里怎么写、记在浏览器里的那两样、
 * 一个算出来的结果还认不认现在的方案。
 */

/** 左栏看什么：选着的这一场，还是同一个方案把全部场次重放一遍。 */
export type ReplayScope = 'one' | 'all'
export const SCOPES: readonly ReplayScope[] = ['one', 'all']
export const SCOPE_LABELS: Readonly<Record<ReplayScope, string>> = { one: '这一场', all: '全部场次' }

/** 时间线图放大几倍：图的宽是容器的几倍，放大以后横向滚。 */
export const ZOOMS: readonly number[] = [1, 2, 4, 8]
export type ZoomKey = '1' | '2' | '4' | '8'
export const ZOOM_KEYS: readonly ZoomKey[] = ['1', '2', '4', '8']
export const ZOOM_LABELS: Readonly<Record<ZoomKey, string>> = { 1: '1×', 2: '2×', 4: '4×', 8: '8×' }

/** 改了方案以后等这么久再重放：手停下来才算。换一场、点刷新不等。 */
export const RUN_DEBOUNCE_MS = 350

/** 只是说一声「成了」的提示过这么久自己消失（和来财动作页一样）。 */
export const BANNER_MS = 6000

// --- 记在浏览器里的 ---

export const VIEW_KEY = 'yolo26-annotation.whack-replay'

/** 下次打开这一页还用的两样：上次用的是哪个已保存的方案（null：不套规则），时间线放大了几倍。 */
export interface ReplayView {
  planId: string | null
  zoom: number
}

export const FIRST_VIEW: ReplayView = { planId: null, zoom: 1 }

/** 读回记下的那两样；读不懂的（别的版本写的、被改坏的）各自回到缺省。 */
export function parseView(text: string | null): ReplayView {
  if (!text) return FIRST_VIEW
  let stored: unknown
  try {
    stored = JSON.parse(text)
  } catch {
    return FIRST_VIEW
  }
  if (typeof stored !== 'object' || stored === null) return FIRST_VIEW
  const { planId, zoom } = stored as { planId?: unknown; zoom?: unknown }
  return {
    planId: typeof planId === 'string' && ID_PATTERN.test(planId) ? planId : null,
    zoom: typeof zoom === 'number' && ZOOMS.includes(zoom) ? zoom : FIRST_VIEW.zoom,
  }
}

export function loadView(): ReplayView {
  try {
    return parseView(window.localStorage.getItem(VIEW_KEY))
  } catch {
    return FIRST_VIEW
  }
}

export function saveView(view: ReplayView): void {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // 无痕模式、存满了：这两样就不记了
  }
}

// --- 对局 ---

/** 打开这一页先看哪一场：最新的、点过大怪的那一场；都没点过就最新的；一场都没有为 null。sessions：最新的在前。 */
export function firstSession(sessions: readonly ReplaySessionRow[]): number | null {
  return (sessions.find(row => row.bosses > 0) ?? sessions[0])?.id ?? null
}

/** 重读了对局列表以后看哪一场：原来那一场还在就还是它，不在了（被清理掉了）回到 firstSession。 */
export function keptSession(sessions: readonly ReplaySessionRow[], current: number | null): number | null {
  return current !== null && sessions.some(row => row.id === current) ? current : firstSession(sessions)
}

/**
 * 「上一场」（step −1，更早的那一场）、「下一场」（step 1，更晚的）是哪一场；到头了、或者现在这一场不在列表里
 * 为 null。sessions：最新的在前。
 */
export function neighbourSession(
  sessions: readonly ReplaySessionRow[], current: number | null, step: -1 | 1,
): number | null {
  const at = sessions.findIndex(row => row.id === current)
  if (at < 0) return null
  // 列表里最新的在前：更早的在它后面
  return sessions[at - step]?.id ?? null
}

/** 对局下拉里的一项：「第 231 场 · 12/24 07:15 · 1 小时 54 分钟 · 大怪 174 只」；正在打的那一场后面注明。 */
export function sessionOption(row: ReplaySessionRow, running: number | null): string {
  const live = row.id === running ? '（还在打）' : ''
  return `第 ${row.id} 场 · ${startedShort(row.startedAt)} · ${durationText(row.lastedS)} · 大怪 ${count(row.bosses)} 只${live}`
}

/** 工具条上的一句：选着的是正在打的那一场时，说明它只有一部分。 */
export function liveNote(sessionId: number | null, running: number | null, scope: ReplayScope): string | null {
  if (scope === 'all') return running === null ? null : `正在打的第 ${running} 场不算在全部场次里`
  return sessionId !== null && sessionId === running ? '这一场还在打，只有已经判定的大怪' : null
}

// --- 方案 ---

/**
 * 一个方案算出来的东西认的是它的哪些内容：名字不算（改名不用重算），别的都算。两个方案的这个串一样，重放出来的
 * 就一样。null（不套规则）是空串。
 */
export function planKey(plan: ReplayPlan | null): string {
  return plan === null ? '' : JSON.stringify({ ...toPlanWire(plan), name: '' })
}

/** 保存：把正在用的这一个并进已保存的方案里。已经有它（按 id）就换掉，没有就加在最后。不动原来的数组。 */
export function withSaved(plans: readonly ReplayPlan[], draft: ReplayPlan): ReplayPlan[] {
  return plans.some(plan => plan.id === draft.id)
    ? plans.map(plan => (plan.id === draft.id ? draft : plan))
    : [...plans, draft]
}

/** 删除：已保存的方案里去掉这一个。不动原来的数组。 */
export function withoutPlan(plans: readonly ReplayPlan[], planId: string): ReplayPlan[] {
  return plans.filter(plan => plan.id !== planId)
}

/**
 * 手上的打乱结果是不是改之前的：算它时用的方案（按 planKey）和现在的不一样，或者它打乱的是另一场。打乱全部场次
 * 的结果和现在选着哪一场无关。
 */
export function shuffleStale(
  held: { result: Pick<ReplayShuffle, 'sessionId'>; key: string }, key: string, sessionId: number | null,
): boolean {
  return held.key !== key || (held.result.sessionId !== null && held.result.sessionId !== sessionId)
}
