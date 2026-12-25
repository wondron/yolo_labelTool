import { checked, requestJson } from '../../shared/api'
import { toPlanWire, toPlansBody, toReplayPlanBook, type ReplayPlan, type ReplayPlanBook } from './plan'
import {
  toReplayAll, toReplayRun, toReplaySessions, toReplayShuffle, type ReplayAll, type ReplayRun, type ReplaySessionList,
  type ReplayShuffle,
} from './run'
import type { ReplayRunAllRequestWire, ReplayRunRequestWire, ReplayShuffleRequestWire } from './wire'

/** 打乱对照默认打乱几次，和最多几次（后端的范围是 1–2000）。 */
export const SHUFFLE_TIMES = 200
export const SHUFFLE_TIMES_MAX = 2000
/** 打乱对照的种子的范围：0 到 2³¹−1；不给是 1。 */
export const SHUFFLE_SEED_MAX = 2_147_483_647

/** 库里保存的对局，最新的在前，和正在打的那一场是哪一场。旧后端没有这个接口：抛出的 ApiError 的 status 是 404。 */
export async function getReplaySessions(signal?: AbortSignal): Promise<ReplaySessionList> {
  const action = '读取对局'
  return checked(toReplaySessions(await requestJson('/api/whack/replay/sessions', { signal, action })), action)
}

/** 已保存的倍率方案，和后端给的示例。 */
export async function getReplayPlans(signal?: AbortSignal): Promise<ReplayPlanBook> {
  const action = '读取方案'
  return checked(toReplayPlanBook(await requestJson('/api/whack/replay/plans', { signal, action })), action)
}

/** 整份替换已保存的方案；有不合格的后端不存（422），说的是 plansProblem 的那一句。回来的是存好以后的那一份。 */
export async function putReplayPlans(plans: readonly ReplayPlan[], signal?: AbortSignal): Promise<ReplayPlanBook> {
  const action = '保存方案'
  return checked(toReplayPlanBook(await requestJson('/api/whack/replay/plans', {
    method: 'PUT', json: toPlansBody(plans), signal, action,
  })), action)
}

/**
 * 改已保存的方案（加一个、换一个、去掉一个）：先读后端现在存着的那一份，在它上面改，再整份存回去。不拿页面手上的
 * 那一份去改：它可能没读出来，也可能别的标签页刚存过，整份存回去就把那些方案冲掉了。读不出来就不存。
 */
export async function changeReplayPlans(
  change: (plans: readonly ReplayPlan[]) => readonly ReplayPlan[], signal?: AbortSignal,
): Promise<ReplayPlanBook> {
  const action = '保存方案'
  const book = checked(toReplayPlanBook(await requestJson('/api/whack/replay/plans', { signal, action })), action)
  return putReplayPlans(change(book.plans), signal)
}

/** 把一场对局重放一遍；plan 为 null：不套规则，只看实际。没有这一场是 404。 */
export async function runReplay(sessionId: number, plan: ReplayPlan | null, signal?: AbortSignal): Promise<ReplayRun> {
  const action = '重放'
  const json: ReplayRunRequestWire = { session_id: sessionId, plan: plan ? toPlanWire(plan) : null }
  return checked(toReplayRun(await requestJson('/api/whack/replay/run', { method: 'POST', json, signal, action })), action)
}

/** 用这个方案把全部场次重放一遍；后端在另一个进程里算，要几秒。 */
export async function runReplayAll(plan: ReplayPlan, signal?: AbortSignal): Promise<ReplayAll> {
  const action = '重放全部场次'
  const json: ReplayRunAllRequestWire = { plan: toPlanWire(plan) }
  return checked(toReplayAll(await requestJson('/api/whack/replay/run-all', { method: 'POST', json, signal, action })), action)
}

export interface ReplayShuffleQuery {
  plan: ReplayPlan
  /** 打乱哪一场；null：全部场次（各场在场内打乱，要等几秒）。 */
  sessionId: number | null
  /** 打乱几次，1–2000；不给是 200。 */
  times?: number
  /** 随机数的种子，0 到 2³¹−1；不给是 1。同一个种子结果相同。 */
  seed?: number
}

/** 打乱顺序对照：把大怪的先后顺序随机打乱，再用同一套规则算，看真实顺序排在哪儿。 */
export async function runReplayShuffle(
  { plan, sessionId, times = SHUFFLE_TIMES, seed = 1 }: ReplayShuffleQuery, signal?: AbortSignal,
): Promise<ReplayShuffle> {
  const action = '打乱对照'
  const json: ReplayShuffleRequestWire = { plan: toPlanWire(plan), session_id: sessionId, times, seed }
  return checked(toReplayShuffle(await requestJson('/api/whack/replay/shuffle', { method: 'POST', json, signal, action })), action)
}
