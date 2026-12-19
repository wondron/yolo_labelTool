import { apiUrl, checked, requestJson } from '../../shared/api'
import { toWhackBalance, type WhackBalanceCurve } from './balance'
import {
  toSelectionBody, toWhackData, toWhackDataChange, toWhackDataPreview, toWhackKeyframesChange, toWhackUncertainImport,
  type WhackData, type WhackDataChange, type WhackDataPreview, type WhackDataSelection, type WhackKeyframesChange,
  type WhackUncertainImport,
} from './data'
import { toFlowsBody, toOperateBody, toWhackFlows, type WhackFlowBook, type WhackFlowStep } from './flows'
import { toWhackGains, type WhackGainRow } from './gains'
import { toNotifyPatch, toWhackNotifyState, type WhackNotify, type WhackNotifyState } from './notify'
import {
  toRemotePatch, toWhackRemoteState, toWhackRemoteTry, type WhackRemote, type WhackRemoteState, type WhackRemoteTry,
} from './remote'
import { toStakeBody, type WhackStakeMethod } from './stake'
import type {
  WhackConnectRequestWire, WhackKeyframesDeleteRequestWire, WhackRemoteTryRequestWire,
} from '../../shared/api'
import {
  toConfigPatch, toHolesBody, toWhackConfigState, toWhackDevices, toWhackEventDetail, toWhackEventsPage,
  toWhackHolesState, toWhackKeptClip, toWhackSessions, toWhackStats, toWhackStatus, toWhackTrend,
  type WhackConfig, type WhackConfigState, type WhackDevices, type WhackEffectFilter, type WhackEventDetail,
  type WhackEventsPage, type WhackHoles, type WhackHolesState, type WhackKeptClip, type WhackKind, type WhackResult,
  type WhackSessionRow,
  type WhackStats, type WhackStatus, type WhackTrend, type WhackTrendAxis,
} from './model'

async function status(path: string, action: string, method: 'GET' | 'POST' = 'POST', json?: unknown,
  signal?: AbortSignal): Promise<WhackStatus> {
  return checked(toWhackStatus(await requestJson(path, { method, json, signal, action })), action)
}

export function getWhackStatus(signal?: AbortSignal): Promise<WhackStatus> {
  return status('/api/whack/status', '读取打地鼠状态', 'GET', undefined, signal)
}

export async function getWhackDevices(signal?: AbortSignal): Promise<WhackDevices> {
  const action = '读取设备列表'
  return checked(toWhackDevices(await requestJson('/api/whack/devices', { signal, action })), action)
}

/** Starts scrcpy and loads the model; takes a few seconds. `serial` null: the only device attached. */
export function connectWhack(serial: string | null, modelPath?: string | null): Promise<WhackStatus> {
  const body: WhackConnectRequestWire = { serial }
  if (modelPath) body.model_path = modelPath
  return status('/api/whack/connect', '连接设备', 'POST', body)
}

export function disconnectWhack(): Promise<WhackStatus> {
  return status('/api/whack/disconnect', '断开设备')
}

export function startWhack(): Promise<WhackStatus> {
  return status('/api/whack/start', '开始点击')
}

export function stopWhack(): Promise<WhackStatus> {
  return status('/api/whack/stop', '停止点击')
}

/** Lifts the finger at once, ends the session and lets go of the device. */
export function estopWhack(): Promise<WhackStatus> {
  return status('/api/whack/estop', '急停')
}

export async function getWhackConfig(signal?: AbortSignal): Promise<WhackConfigState> {
  const action = '读取打地鼠参数'
  return checked(toWhackConfigState(await requestJson('/api/whack/config', { signal, action })), action)
}

export async function putWhackConfig(patch: Partial<WhackConfig>): Promise<WhackConfigState> {
  const action = '保存打地鼠参数'
  return checked(toWhackConfigState(await requestJson('/api/whack/config', {
    method: 'PUT', json: toConfigPatch(patch), action,
  })), action)
}

export async function resetWhackConfig(): Promise<WhackConfigState> {
  const action = '恢复默认参数'
  return checked(toWhackConfigState(await requestJson('/api/whack/config', { method: 'DELETE', action })), action)
}

export async function getWhackNotify(signal?: AbortSignal): Promise<WhackNotifyState> {
  const action = '读取通知设置'
  return checked(toWhackNotifyState(await requestJson('/api/whack/notify', { signal, action })), action)
}

export async function putWhackNotify(patch: Partial<WhackNotify>): Promise<WhackNotifyState> {
  const action = '保存通知设置'
  return checked(toWhackNotifyState(await requestJson('/api/whack/notify', {
    method: 'PUT', json: toNotifyPatch(patch), action,
  })), action)
}

/** 现在就发一条测试消息，发完才返回；用给的地址和密钥，不改存着的设置。 */
export async function testWhackNotify(webhook: string, secret: string): Promise<WhackNotifyState> {
  const action = '发测试消息'
  return checked(toWhackNotifyState(await requestJson('/api/whack/notify/test', {
    method: 'POST', json: toNotifyPatch({ dingtalkWebhook: webhook, dingtalkSecret: secret }), action,
  })), action)
}

export async function getWhackRemote(signal?: AbortSignal): Promise<WhackRemoteState> {
  const action = '读取钉钉遥控的设置'
  return checked(toWhackRemoteState(await requestJson('/api/whack/remote', { signal, action })), action)
}

/** 只传要改的；users 整个替换。开关或凭据变了后端会换一条和钉钉的连接，可能要等几秒。 */
export async function putWhackRemote(patch: Partial<WhackRemote>): Promise<WhackRemoteState> {
  const action = '保存钉钉遥控的设置'
  return checked(toWhackRemoteState(await requestJson('/api/whack/remote', {
    method: 'PUT', json: toRemotePatch(patch), action,
  })), action)
}

/** 重新连一次钉钉：凭据不对之类的拒绝之后后端不会自己再试，在钉钉那边改好了用它。 */
export async function reconnectWhackRemote(): Promise<WhackRemoteState> {
  const action = '重新连接钉钉'
  return checked(toWhackRemoteState(await requestJson('/api/whack/remote/reconnect', { method: 'POST', action })), action)
}

/** 这一句发给机器人会被认成什么：只认，不真的去做。 */
export async function tryWhackRemote(text: string, signal?: AbortSignal): Promise<WhackRemoteTry> {
  const action = '试一句指令'
  return checked(toWhackRemoteTry(await requestJson('/api/whack/remote/try', {
    method: 'POST', json: { text } satisfies WhackRemoteTryRequestWire, signal, action,
  })), action)
}

export async function getWhackHoles(signal?: AbortSignal): Promise<WhackHolesState> {
  const action = '读取洞位'
  return checked(toWhackHolesState(await requestJson('/api/whack/holes', { signal, action })), action)
}

export async function putWhackHoles(holes: WhackHoles): Promise<WhackHolesState> {
  const action = '保存洞位'
  return checked(toWhackHolesState(await requestJson('/api/whack/holes', {
    method: 'PUT', json: toHolesBody(holes), action,
  })), action)
}

export async function resetWhackHoles(): Promise<WhackHolesState> {
  const action = '恢复默认洞位'
  return checked(toWhackHolesState(await requestJson('/api/whack/holes', { method: 'DELETE', action })), action)
}

/**
 * 保留数据: the last seconds of the screen in memory become a video of the save directory, to annotate. They
 * leave the memory, so the next call keeps what came after. Still works after disconnecting.
 */
export async function saveWhackClip(): Promise<WhackKeptClip> {
  const action = '保留数据'
  return checked(toWhackKeptClip(await requestJson('/api/whack/clip', { method: 'POST', action })), action)
}

/** Collects where moles show up for `seconds`, then clusters them into holes; progress is in the status. */
export function calibrateWhackHoles(seconds: number): Promise<WhackStatus> {
  return status('/api/whack/holes/auto', '自动标定洞位', 'POST', { seconds })
}

export async function getWhackStats(
  { sessionId, effect }: { sessionId: number | null; effect: WhackEffectFilter },
  signal?: AbortSignal,
): Promise<WhackStats> {
  const action = '读取统计'
  const query = new URLSearchParams({ effect })
  if (sessionId !== null) query.set('session_id', String(sessionId))
  return checked(toWhackStats(await requestJson(`/api/whack/stats?${query}`, { signal, action })), action)
}

export interface WhackTrendQuery {
  sessionId: number | null
  effect: WhackEffectFilter
  axis: WhackTrendAxis
  /** Seconds per piece of the timeline; 0 one piece per session; null: the backend picks. */
  bucketS: number | null
}

/** The moles cut into pieces of time, per kind (小怪 / 大怪) and per type. */
export async function getWhackTrend(params: WhackTrendQuery, signal?: AbortSignal): Promise<WhackTrend> {
  const action = '读取随时间的变化'
  const query = new URLSearchParams({ effect: params.effect, axis: params.axis })
  if (params.sessionId !== null) query.set('session_id', String(params.sessionId))
  if (params.axis === 'timeline' && params.bucketS !== null) query.set('bucket_s', String(params.bucketS))
  return checked(toWhackTrend(await requestJson(`/api/whack/trend?${query}`, { signal, action })), action)
}

export async function getWhackSessions(signal?: AbortSignal, limit = 200): Promise<WhackSessionRow[]> {
  const action = '读取点击记录'
  const query = new URLSearchParams({ limit: String(limit) })
  return checked(toWhackSessions(await requestJson(`/api/whack/sessions?${query}`, { signal, action })), action)
}

/** 一次点击的余额曲线：余额随时间怎么变；还在进行的那一次给到现在为止。 */
export async function getWhackBalance(sessionId: number, signal?: AbortSignal): Promise<WhackBalanceCurve> {
  const action = '读取余额曲线'
  return checked(toWhackBalance(await requestJson(`/api/whack/sessions/${sessionId}/balance`, { signal, action })), action)
}

/** 每一次点击的本金和最后一笔余额，最早的在前，全部都给：盈亏按范围加起来用它。 */
export async function getWhackGains(signal?: AbortSignal): Promise<WhackGainRow[]> {
  const action = '读取盈亏'
  return checked(toWhackGains(await requestJson('/api/whack/gains', { signal, action })), action)
}

export interface WhackEventsQuery {
  sessionId: number | null
  className?: string | null
  /** 大怪 or 小怪 all together, told by where each was recorded, as the statistics tell them. */
  kind?: WhackKind | null
  /** 打掉 / 被抢 / 超时 / 不确定 */
  result?: WhackResult | null
  beforeId?: number | null
  limit?: number
  /** Only those first seen this many seconds after the session started or later (needs sessionId). */
  fromS?: number | null
  /** Only those first seen before this many seconds after the session started (needs sessionId). */
  toS?: number | null
  /** Only those with a keyframe kept (自动截图). */
  keyframes?: boolean
}

export async function getWhackEvents(params: WhackEventsQuery, signal?: AbortSignal): Promise<WhackEventsPage> {
  const action = '读取地鼠记录'
  const query = new URLSearchParams({ limit: String(params.limit ?? 50) })
  if (params.sessionId !== null) query.set('session_id', String(params.sessionId))
  if (params.className) query.set('class_name', params.className)
  if (params.kind) query.set('kind', params.kind)
  if (params.result) query.set('outcome', params.result)
  if (params.beforeId) query.set('before_id', String(params.beforeId))
  if (params.sessionId !== null && params.fromS != null) query.set('from_s', String(params.fromS))
  if (params.sessionId !== null && params.toS != null) query.set('to_s', String(params.toS))
  if (params.keyframes) query.set('keyframes', 'true')
  return checked(toWhackEventsPage(await requestJson(`/api/whack/events?${query}`, { signal, action })), action)
}

export async function getWhackEvent(id: number, signal?: AbortSignal): Promise<WhackEventDetail> {
  const action = '读取这只地鼠的记录'
  const body = await requestJson(`/api/whack/events/${id}`, { signal, action }) as { event?: unknown } | null
  return checked(toWhackEventDetail(body?.event), action)
}

/** 数据管理: every session with what it takes on the disk, and the trash. */
export async function getWhackData(signal?: AbortSignal): Promise<WhackData> {
  const action = '读取记录'
  return checked(toWhackData(await requestJson('/api/whack/data', { signal, action })), action)
}

/** What a selection would take out; nothing is changed. */
export async function previewWhackPurge(selection: WhackDataSelection, signal?: AbortSignal): Promise<WhackDataPreview> {
  const action = '查看要清理的记录'
  return checked(toWhackDataPreview(await requestJson('/api/whack/data/preview', {
    method: 'POST', json: toSelectionBody(selection), signal, action,
  })), action)
}

/** Takes the selection out of the records, into the trash: it can be brought back from there. Not while tapping. */
export async function purgeWhackData(selection: WhackDataSelection): Promise<WhackDataChange> {
  const action = '清理记录'
  return checked(toWhackDataChange(await requestJson('/api/whack/data/purge', {
    method: 'POST', json: toSelectionBody(selection), action,
  })), action)
}

/** Brings an entry of the trash back into the records. Not while tapping. */
export async function restoreWhackTrash(name: string): Promise<WhackDataChange> {
  const action = '恢复记录'
  return checked(toWhackDataChange(await requestJson(`/api/whack/data/trash/${encodeURIComponent(name)}/restore`, {
    method: 'POST', action,
  })), action)
}

/** Throws an entry of the trash away for good; null: all of them. Only this frees the disk. */
export async function discardWhackTrash(name: string | null): Promise<WhackDataChange> {
  const action = name === null ? '清空回收站' : '彻底删除'
  const path = name === null ? '/api/whack/data/trash' : `/api/whack/data/trash/${encodeURIComponent(name)}`
  return checked(toWhackDataChange(await requestJson(path, { method: 'DELETE', action })), action)
}

/** 彻底删除这几次的关键帧，记录留着，不进回收站；点击中也可以，正在进行的那一次除外。 */
export async function deleteWhackKeyframes(sessionIds: readonly number[]): Promise<WhackKeyframesChange> {
  const action = '删除关键帧'
  const json: WhackKeyframesDeleteRequestWire = { session_ids: [...sessionIds] }
  return checked(toWhackKeyframesChange(await requestJson('/api/whack/data/keyframes/delete', {
    method: 'POST', json, action,
  })), action)
}

/** 把记录里记成不确定的动物「确认出现时」的画面放进当前保存位置，每次点击一个视频；放过的不会再放。 */
export async function putWhackUncertainFrames(): Promise<WhackUncertainImport> {
  const action = '放进不确定的画面'
  return checked(toWhackUncertainImport(await requestJson('/api/whack/data/uncertain-frames', {
    method: 'POST', action,
  })), action)
}

/** 全部动作和触发条件。 */
export async function getWhackFlows(signal?: AbortSignal): Promise<WhackFlowBook> {
  const action = '读取动作和触发条件'
  return checked(toWhackFlows(await requestJson('/api/whack/flows', { signal, action })), action)
}

/** 整份替换；立即生效，点击进行中也可以。 */
export async function putWhackFlows(book: WhackFlowBook): Promise<WhackFlowBook> {
  const action = '保存动作和触发条件'
  return checked(toWhackFlows(await requestJson('/api/whack/flows', {
    method: 'PUT', json: toFlowsBody(book), action,
  })), action)
}

/** 现在执行一次动作，不看触发条件，点击进行中也可以；它在正在进行的那次点击做完后开始。 */
export function runWhackFlow(id: string): Promise<WhackStatus> {
  return status(`/api/whack/flows/${encodeURIComponent(id)}/run`, '执行动作')
}

export function cancelWhackFlow(): Promise<WhackStatus> {
  return status('/api/whack/flows/cancel', '停止动作')
}

/** One tap, swipe or back key on the device now (recording a flow); returns once it is done. */
export function operateWhack(step: WhackFlowStep): Promise<WhackStatus> {
  return status('/api/whack/operate', '操作设备', 'POST', toOperateBody(step))
}

/**
 * The game's stake set by hand, by taps on its own controls: to see that they are where the layout says. Not
 * while tapping. It returns at once; how it goes is in the status (stake.changing, then the first of stake.log).
 * `method` null: the one the settings name.
 */
export function setWhackStake(stake: number, method: WhackStakeMethod | null = null): Promise<WhackStatus> {
  return status('/api/whack/stake', '切换倍率', 'POST', toStakeBody(stake, method))
}

/** The live MJPEG preview; `token` changes per connection so the browser never shows a stale stream. */
export function whackPreviewUrl(token: string | number): string {
  return apiUrl('/api/whack/preview.mjpg', new URLSearchParams({ t: String(token) }))
}

/** Keyframe links come from the API as paths. */
export function whackKeyframeUrl(path: string): string {
  return apiUrl(path)
}

/** The same keyframe small (its long side 320 px), for a grid of them. */
export function whackKeyframeThumbUrl(path: string): string {
  return apiUrl(`${path}?thumb=true`)
}

/** ws:// or wss:// for the status socket, relative to the page when the API is same-origin. */
export function whackSocketUrl(): string {
  const url = new URL(apiUrl('/api/whack/ws'), window.location.href)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.toString()
}
