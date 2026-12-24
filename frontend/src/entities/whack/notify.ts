import type { WhackNotifyChatWire, WhackNotifyKindWire, WhackNotifySentWire, WhackNotifyWire } from '../../shared/api'
import { asCount, asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * 把来财的事发到手机上（后端 app/services/whack/notify.py）：大怪盈亏达标、自动停止、点击中出错或设备断开时，收指令的
 * 那个飞书机器人往和它对话的会话里发一条消息。发到哪个会话、哪几种要发，都是在飞书里对机器人说的（「通知 开」
 * 「盈亏提醒 300」…），页面上只看不改；它们随机器人的状态一起读（GET /api/whack/remote）。
 */

/** 通知发到的那个会话：只知道它是单聊还是群、是谁定在那里的。 */
export interface WhackNotifyChat {
  /** 是群；false：和机器人的单聊。 */
  group: boolean
  /** 是谁定在那里的（名字，没问到名字时是一串 ID）；空的：不知道。 */
  by: string
}

export interface WhackNotify {
  /** 通知开着；关了什么都不发。 */
  enabled: boolean
  /** 发到哪个会话；还没定（名单上还没有人给机器人发过指令）为 null。 */
  chat: WhackNotifyChat | null
  /** 自动停止点击时发一条。 */
  onStop: boolean
  /** 点击中出错、设备断开时发一条。 */
  onError: boolean
  /** 本次大怪盈亏每多赚或多亏这么多就提醒一次，0 关闭。 */
  bossNetThreshold: number
}

export type WhackNotifyKind = WhackNotifyKindWire

const KINDS: readonly WhackNotifyKind[] = ['boss_net', 'stop', 'error', 'test']

export const NOTIFY_KIND_LABELS: Readonly<Record<WhackNotifyKind, string>> = {
  boss_net: '大怪盈亏提醒', stop: '自动停止的消息', error: '出错的消息', test: '测试消息',
}

/** 一次发通知的结果。 */
export interface WhackNotifySent {
  /** 发的时刻（本地时间，ISO 8601）。 */
  at: string
  kind: WhackNotifyKind
  ok: boolean
  /** 没发出去的原因；发出去了为 null。 */
  error: string | null
}

export const MAX_BOSS_NET_THRESHOLD = 1_000_000

/** 一次发通知的结果；读不懂为 null。 */
export function toWhackNotifySent(value: unknown): WhackNotifySent | null {
  const body = untrusted<WhackNotifySentWire>(value)
  const at = asText(body?.at)
  const kind = asOneOf(body?.kind, KINDS)
  if (!body || !at || !kind || typeof body.ok !== 'boolean') return null
  return { at, kind, ok: body.ok, error: body.ok ? null : asText(body.error) ?? '没有说明原因' }
}

function toChat(value: unknown): WhackNotifyChat | null {
  const body = untrusted<WhackNotifyChatWire>(value)
  if (!body || typeof body.group !== 'boolean') return null
  return { group: body.group, by: typeof body.by === 'string' ? body.by : '' }
}

/** 通知的设置；读不懂（或者后端还是通知另外配置的那一版，没有这一块）为 null。 */
export function toWhackNotify(value: unknown): WhackNotify | null {
  const body = untrusted<WhackNotifyWire>(value)
  const threshold = asCount(body?.boss_net_threshold)
  if (
    !body || typeof body.enabled !== 'boolean' || typeof body.on_stop !== 'boolean' || typeof body.on_error !== 'boolean'
    || threshold === null || threshold > MAX_BOSS_NET_THRESHOLD
  ) {
    return null
  }
  // 会话写了却读不懂：整份不认，免得页面上说「还没定」而其实在往别处发
  const chat = body.chat === undefined || body.chat === null ? null : toChat(body.chat)
  if (body.chat !== undefined && body.chat !== null && chat === null) return null
  return { enabled: body.enabled, chat, onStop: body.on_stop, onError: body.on_error, bossNetThreshold: threshold }
}

/** 通知的会话，给人看的说法：「和「老板」的单聊」「「老板」定的一个群」。和机器人在飞书里回的说法一样。 */
export function notifyChatText(chat: WhackNotifyChat): string {
  const who = chat.by ? `「${chat.by}」` : ''
  if (chat.group) return who ? `${who}定的一个群` : '一个群'
  return who ? `和${who}的单聊` : '和机器人的单聊'
}

/** 设置里要不要发哪一种都不发：两种都关着，盈亏提醒也没开。 */
export function notifyWantsNothing(notify: WhackNotify): boolean {
  return !notify.onStop && !notify.onError && notify.bossNetThreshold === 0
}

/** 后端给的时刻（ISO 8601）写成「12-18 21:30」；读不懂的原样给出。 */
export function clockText(at: string): string {
  const date = new Date(at)
  if (Number.isNaN(date.getTime())) return at
  return [
    `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`,
    `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`,
  ].join(' ')
}

/** 「12-18 21:30 测试消息已发出」「12-18 21:30 自动停止的消息没发出去：…」。 */
export function sentText(sent: WhackNotifySent): string {
  const when = clockText(sent.at)
  const what = NOTIFY_KIND_LABELS[sent.kind]
  return sent.ok ? `${when} ${what}已发出` : `${when} ${what}没发出去：${sent.error ?? '没有说明原因'}`
}
