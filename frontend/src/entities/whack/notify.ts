import type {
  WhackNotifyKindWire, WhackNotifyPatchWire, WhackNotifyResponseWire, WhackNotifySentWire, WhackNotifyWire,
} from '../../shared/api'
import { asCount, asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * 把来财的事发到手机上（后端 app/services/whack/notify.py）：大怪盈亏达标、自动停止、点击中出错或设备断开时，往飞书群的
 * 自定义机器人发一条消息；遥控收到指令后的回话也可以由它发到群里。设置和可调参数分开存，恢复默认参数不动它。
 */

export interface WhackNotify {
  /** 飞书群自定义机器人的 Webhook 地址；空的：不发。 */
  feishuWebhook: string
  /** 机器人的安全设置开了「签名校验」时的密钥；没开就空着。 */
  feishuSecret: string
  /** 自动停止点击时发一条。 */
  onStop: boolean
  /** 点击中出错、设备断开时发一条。 */
  onError: boolean
  /** 本次大怪盈亏每多赚或多亏一个阈值就提醒一次，0 关闭。旧后端没有这一项。 */
  bossNetThreshold?: number
  /** 遥控收到指令后，回话发到这个群里（这时不在飞书的对话里回）。旧后端没有这一项。 */
  onReply?: boolean
}

export type WhackNotifyKind = WhackNotifyKindWire

const KINDS: readonly WhackNotifyKind[] = ['boss_net', 'stop', 'error', 'reply', 'test']

export const NOTIFY_KIND_LABELS: Readonly<Record<WhackNotifyKind, string>> = {
  boss_net: '大怪盈亏提醒', stop: '自动停止的消息', error: '出错的消息', reply: '遥控的回话', test: '测试消息',
}

/** 一次发送的结果。 */
export interface WhackNotifySent {
  /** 发的时刻（本地时间，ISO 8601）。 */
  at: string
  kind: WhackNotifyKind
  ok: boolean
  /** 没发出去的原因；发出去了为 null。 */
  error: string | null
}

export interface WhackNotifyState {
  notify: WhackNotify
  /** 后端启动以来最近一次发送的结果；还没发过为 null。 */
  last: WhackNotifySent | null
}

/** 飞书自定义机器人的地址都以它开头；后端只往这样的地址发。 */
export const FEISHU_WEBHOOK_PREFIX = 'https://open.feishu.cn/open-apis/bot/v2/hook/'

const WEBHOOK = /^https:\/\/open\.feishu\.cn\/open-apis\/bot\/v2\/hook\/[0-9A-Za-z_-]{8,200}$/
const MAX_SECRET = 200
export const MAX_BOSS_NET_THRESHOLD = 1_000_000

function toSent(value: unknown): WhackNotifySent | null {
  const body = untrusted<WhackNotifySentWire>(value)
  const at = asText(body?.at)
  const kind = asOneOf(body?.kind, KINDS)
  if (!body || !at || !kind || typeof body.ok !== 'boolean') return null
  return { at, kind, ok: body.ok, error: body.ok ? null : asText(body.error) ?? '没有说明原因' }
}

export function toWhackNotifyState(value: unknown): WhackNotifyState | null {
  const body = untrusted<WhackNotifyResponseWire>(value)
  const notify = untrusted<WhackNotifyWire>(body?.notify)
  const threshold = notify?.boss_net_threshold === undefined ? undefined : asCount(notify.boss_net_threshold)
  if (
    !body || !notify || typeof notify.feishu_webhook !== 'string' || typeof notify.feishu_secret !== 'string'
    || typeof notify.on_stop !== 'boolean' || typeof notify.on_error !== 'boolean'
    || threshold === null || (threshold !== undefined && threshold > MAX_BOSS_NET_THRESHOLD)
    || (notify.on_reply !== undefined && typeof notify.on_reply !== 'boolean')
  ) {
    return null
  }
  // 最近一次的结果只是说明：读不懂就当没有，设置照样能用
  const last = body.last === undefined || body.last === null ? null : toSent(body.last)
  return {
    notify: {
      feishuWebhook: notify.feishu_webhook, feishuSecret: notify.feishu_secret,
      onStop: notify.on_stop, onError: notify.on_error, bossNetThreshold: threshold, onReply: notify.on_reply,
    },
    last,
  }
}

export function toNotifyPatch(patch: Partial<WhackNotify>): WhackNotifyPatchWire {
  const body: WhackNotifyPatchWire = {}
  if (patch.feishuWebhook !== undefined) body.feishu_webhook = patch.feishuWebhook.trim()
  if (patch.feishuSecret !== undefined) body.feishu_secret = patch.feishuSecret.trim()
  if (patch.onStop !== undefined) body.on_stop = patch.onStop
  if (patch.onError !== undefined) body.on_error = patch.onError
  if (patch.bossNetThreshold !== undefined) body.boss_net_threshold = patch.bossNetThreshold
  if (patch.onReply !== undefined) body.on_reply = patch.onReply
  return body
}

/** 遥控的回话是不是由群机器人发到群里：填了地址、「遥控的回话」开着。旧后端没有这一项，回话都回在消息下面。 */
export function repliesInGroup(notify: WhackNotify): boolean {
  return notify.feishuWebhook !== '' && notify.onReply === true
}

/** 填的地址为什么不是飞书机器人的 Webhook；空着（不发）和填对了为 null。和后端查的一样。 */
export function webhookProblem(text: string): string | null {
  const webhook = text.trim()
  if (webhook === '' || WEBHOOK.test(webhook)) return null
  if (!webhook.startsWith(FEISHU_WEBHOOK_PREFIX)) {
    return `地址要以 ${FEISHU_WEBHOOK_PREFIX} 开头：在群的机器人设置里复制整条 Webhook 地址`
  }
  return '地址不对：hook/ 后面是一串字母、数字和短横线，要整条复制，后面不带别的东西'
}

/** 填的签名密钥为什么不对；空着（没开签名校验）和填对了为 null。 */
export function secretProblem(text: string): string | null {
  const secret = text.trim()
  if (secret.length > MAX_SECRET || /\s/.test(secret)) return '签名密钥是一串字母和数字，中间没有空格'
  return null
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
