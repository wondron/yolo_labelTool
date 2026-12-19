import type {
  WhackNotifyKindWire, WhackNotifyPatchWire, WhackNotifyResponseWire, WhackNotifySentWire, WhackNotifyWire,
} from '../../shared/api'
import { asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * 把打地鼠的事发到手机上（后端 app/services/whack/notify.py）：自动停止点击、点击中出错或设备断开时，往钉钉群的
 * 自定义机器人发一条消息。设置和可调参数分开存，恢复默认参数不动它。
 */

export interface WhackNotify {
  /** 钉钉群自定义机器人的 Webhook 地址；空的：不发。 */
  dingtalkWebhook: string
  /** 机器人的安全设置选了「加签」时的密钥（SEC 开头）；没选就空着。 */
  dingtalkSecret: string
  /** 自动停止点击时发一条。 */
  onStop: boolean
  /** 点击中出错、设备断开时发一条。 */
  onError: boolean
}

export type WhackNotifyKind = WhackNotifyKindWire

const KINDS: readonly WhackNotifyKind[] = ['stop', 'error', 'test']

export const NOTIFY_KIND_LABELS: Readonly<Record<WhackNotifyKind, string>> = {
  stop: '自动停止的消息', error: '出错的消息', test: '测试消息',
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

/** 钉钉自定义机器人的地址都以它开头；后端只往这样的地址发。 */
export const DINGTALK_WEBHOOK_PREFIX = 'https://oapi.dingtalk.com/robot/send?access_token='

const WEBHOOK = /^https:\/\/oapi\.dingtalk\.com\/robot\/send\?access_token=[0-9A-Za-z_-]{8,200}$/
const MAX_SECRET = 200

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
  if (
    !body || !notify || typeof notify.dingtalk_webhook !== 'string' || typeof notify.dingtalk_secret !== 'string'
    || typeof notify.on_stop !== 'boolean' || typeof notify.on_error !== 'boolean'
  ) {
    return null
  }
  // 最近一次的结果只是说明：读不懂就当没有，设置照样能用
  const last = body.last === undefined || body.last === null ? null : toSent(body.last)
  return {
    notify: {
      dingtalkWebhook: notify.dingtalk_webhook, dingtalkSecret: notify.dingtalk_secret,
      onStop: notify.on_stop, onError: notify.on_error,
    },
    last,
  }
}

export function toNotifyPatch(patch: Partial<WhackNotify>): WhackNotifyPatchWire {
  const body: WhackNotifyPatchWire = {}
  if (patch.dingtalkWebhook !== undefined) body.dingtalk_webhook = patch.dingtalkWebhook.trim()
  if (patch.dingtalkSecret !== undefined) body.dingtalk_secret = patch.dingtalkSecret.trim()
  if (patch.onStop !== undefined) body.on_stop = patch.onStop
  if (patch.onError !== undefined) body.on_error = patch.onError
  return body
}

/** 填的地址为什么不是钉钉机器人的 Webhook；空着（不发）和填对了为 null。和后端查的一样。 */
export function webhookProblem(text: string): string | null {
  const webhook = text.trim()
  if (webhook === '' || WEBHOOK.test(webhook)) return null
  if (!webhook.startsWith(DINGTALK_WEBHOOK_PREFIX)) {
    return `地址要以 ${DINGTALK_WEBHOOK_PREFIX} 开头：在群的机器人设置里复制整条 Webhook 地址`
  }
  return '地址不对：access_token= 后面是一长串字母和数字，要整条复制，后面不带别的东西'
}

/** 填的加签密钥为什么不对；空着（没开加签）和填对了为 null。 */
export function secretProblem(text: string): string | null {
  const secret = text.trim()
  if (secret.length > MAX_SECRET || /\s/.test(secret)) return '加签密钥是 SEC 开头的一串字母和数字，中间没有空格'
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
