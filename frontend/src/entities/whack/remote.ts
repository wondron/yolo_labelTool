import type {
  WhackRemoteCommandWire, WhackRemoteHeardWire, WhackRemoteLinkStateWire, WhackRemoteLinkWire, WhackRemotePatchWire,
  WhackRemotePendingWire, WhackRemoteResponseWire, WhackRemoteTryResponseWire, WhackRemoteUnsentWire, WhackRemoteUserWire,
  WhackRemoteWire,
} from '../../shared/api'
import { asOneOf, asText, untrusted } from '../../shared/lib'
import { clockText, toWhackNotify, toWhackNotifySent, type WhackNotify, type WhackNotifySent } from './notify'

/**
 * 来财的飞书机器人（后端 app/services/whack/remote.py）：在飞书里给它发一句话（「开始」「停止」「换房间」
 * 「倍率 5万」…），后端照着做再回一句；来财的通知（./notify.ts）也由它发到和它对话的会话里。机器人是飞书
 * 「企业自建应用」的机器人。只有名单上的人发的才做。
 */

export interface WhackRemoteUser {
  /** 飞书给的 open_id（这个人在这个应用下的 ID）。 */
  id: string
  /** 当时问到的名字，只是给人看的；应用没有「获取用户基本信息」的权限时是空的。 */
  name: string
}

export interface WhackRemote {
  /** 开着：后端连着飞书收指令，通知也发；关了两样都不做。 */
  enabled: boolean
  appId: string
  appSecret: string
  /** 允许发指令的人。 */
  users: WhackRemoteUser[]
}

export type WhackRemoteLinkState = WhackRemoteLinkStateWire

const LINK_STATES: readonly WhackRemoteLinkState[] = ['off', 'connecting', 'connected', 'failed']

export interface WhackRemoteLink {
  state: WhackRemoteLinkState
  /** 没连上的原因。 */
  error: string | null
  /** 从什么时候起是这样（本地时间，ISO 8601）。 */
  since: string
}

/** 名单外的人里最近给机器人发过消息的一个：可以把他加进名单。 */
export interface WhackRemotePending extends WhackRemoteUser {
  at: string
}

/** 一条指令和回的话的第一行。 */
export interface WhackRemoteHeard {
  at: string
  name: string
  text: string
  reply: string
}

/** 最近一句没回出去的话：指令照做了，只是飞书里看不到回答（多半是应用没有发消息的权限）。 */
export interface WhackRemoteUnsent {
  at: string
  /** 没回出去的原因。 */
  error: string
}

/** 能发的一种指令。 */
export interface WhackRemoteCommand {
  /** 归在哪一类：查看、点击、设备、动作、倍率。 */
  group: string
  /** 怎么写（一个例子）。 */
  usage: string
  /** 做什么。 */
  what: string
}

export interface WhackRemoteState {
  remote: WhackRemote
  link: WhackRemoteLink
  pending: WhackRemotePending | null
  /** 后端启动以来最近的指令，最新的在前。 */
  recent: WhackRemoteHeard[]
  /** 最近一句回话没发出去时是它；之后回成了一句就又是 null。 */
  unsent: WhackRemoteUnsent | null
  /** 能发哪些指令：后端加一种，这里就多一条。 */
  commands: WhackRemoteCommand[]
  /** 通知的设置（在飞书里对机器人说的，这里只读）；后端还是通知另外配置的那一版、或者读不懂时为 null。 */
  notify: WhackNotify | null
  /** 后端启动以来最近一次发通知的结果；还没发过为 null。 */
  notified: WhackNotifySent | null
}

/** 「试一句」的结果：这一句会被认成什么。 */
export interface WhackRemoteTry {
  understood: boolean
  meaning: string
}

const MAX_APP = 200

function toUser(value: unknown): WhackRemoteUser | null {
  const body = untrusted<WhackRemoteUserWire>(value)
  const id = asText(body?.id)
  return id ? { id, name: typeof body?.name === 'string' ? body.name : '' } : null
}

function toPending(value: unknown): WhackRemotePending | null {
  const body = untrusted<WhackRemotePendingWire>(value)
  const user = toUser(value)
  const at = asText(body?.at)
  return user && at ? { ...user, at } : null
}

function toHeard(value: unknown): WhackRemoteHeard | null {
  const body = untrusted<WhackRemoteHeardWire>(value)
  const at = asText(body?.at)
  if (!body || !at || typeof body.text !== 'string') return null
  return {
    at, text: body.text, name: typeof body.name === 'string' ? body.name : '',
    reply: typeof body.reply === 'string' ? body.reply : '',
  }
}

function toUnsent(value: unknown): WhackRemoteUnsent | null {
  const body = untrusted<WhackRemoteUnsentWire>(value)
  const at = asText(body?.at)
  return at ? { at, error: asText(body?.error) ?? '没有说明原因' } : null
}

function toCommand(value: unknown): WhackRemoteCommand | null {
  const body = untrusted<WhackRemoteCommandWire>(value)
  const usage = asText(body?.usage)
  if (!body || !usage) return null
  return { usage, group: asText(body.group) ?? '其他', what: typeof body.what === 'string' ? body.what : '' }
}

/** 只是说明用的一列东西：读得懂的留下，读不懂的那几条不要。 */
function listOf<T>(value: unknown, read: (entry: unknown) => T | null): T[] {
  return Array.isArray(value) ? value.map(read).filter((entry): entry is T => entry !== null) : []
}

export function toWhackRemoteState(value: unknown): WhackRemoteState | null {
  const body = untrusted<WhackRemoteResponseWire>(value)
  const remote = untrusted<WhackRemoteWire>(body?.remote)
  const link = untrusted<WhackRemoteLinkWire>(body?.link)
  const state = asOneOf(link?.state, LINK_STATES)
  if (
    !body || !remote || typeof remote.enabled !== 'boolean' || typeof remote.app_id !== 'string'
    || typeof remote.app_secret !== 'string' || !Array.isArray(remote.users) || !link || !state
  ) {
    return null
  }
  const users: WhackRemoteUser[] = []
  for (const entry of remote.users) {
    // 名单决定谁能下指令：有一个读不懂就整份不认，免得页面上少显示了人
    const user = toUser(entry)
    if (!user) return null
    users.push(user)
  }
  return {
    remote: { enabled: remote.enabled, appId: remote.app_id, appSecret: remote.app_secret, users },
    link: { state, error: asText(link.error) ?? null, since: asText(link.since) ?? '' },
    // 下面几样只是说明：读不懂就当没有，设置照样能用
    pending: body.pending === undefined || body.pending === null ? null : toPending(body.pending),
    recent: listOf(body.recent, toHeard),
    unsent: body.unsent === undefined || body.unsent === null ? null : toUnsent(body.unsent),
    commands: listOf(body.commands, toCommand),
    notify: toWhackNotify(body.notify),
    notified: body.notified === undefined || body.notified === null ? null : toWhackNotifySent(body.notified),
  }
}

export function toWhackRemoteTry(value: unknown): WhackRemoteTry | null {
  const body = untrusted<WhackRemoteTryResponseWire>(value)
  if (!body || typeof body.understood !== 'boolean' || typeof body.meaning !== 'string') return null
  return { understood: body.understood, meaning: body.meaning }
}

export function toRemotePatch(patch: Partial<WhackRemote>): WhackRemotePatchWire {
  const body: WhackRemotePatchWire = {}
  if (patch.enabled !== undefined) body.enabled = patch.enabled
  if (patch.appId !== undefined) body.app_id = patch.appId.trim()
  if (patch.appSecret !== undefined) body.app_secret = patch.appSecret.trim()
  if (patch.users !== undefined) body.users = patch.users.map(user => ({ id: user.id, name: user.name }))
  return body
}

/** 填的 App ID / App Secret 为什么不对；空着和填对了为 null。和后端查的一样。 */
export function appProblem(text: string, what: 'App ID' | 'App Secret'): string | null {
  const value = text.trim()
  return value.length > MAX_APP || /\s/.test(value) ? `${what} 是一串字母和数字，中间没有空格` : null
}

/** 「老板（ou_…）」；没有名字时只有 ID。 */
export function remoteUserText(user: WhackRemoteUser): string {
  return user.name ? `${user.name}（${user.id}）` : user.id
}

/** 和飞书的连接现在怎么样，一句话。 */
export function linkText(link: WhackRemoteLink): string {
  switch (link.state) {
    case 'off': return '没开：不连飞书，不收指令，也不发通知'
    case 'connecting': return '正在连飞书…'
    case 'connected': return `连着飞书，可以发指令了（${clockText(link.since)} 起）`
    case 'failed': return `没连上：${link.error ?? '没有说明原因'}`
  }
}

/** 「12-19 10:05 有一句回话没发出去（指令照做了，只是飞书里看不到回答）：…」。 */
export function unsentText(unsent: WhackRemoteUnsent): string {
  return `${clockText(unsent.at)} 有一句回话没发出去（指令照做了，只是飞书里看不到回答）：${unsent.error}`
}

/** 指令按类分开，类和类里的指令都照后端给的先后。 */
export function groupCommands(commands: readonly WhackRemoteCommand[]): { group: string; commands: WhackRemoteCommand[] }[] {
  const groups: { group: string; commands: WhackRemoteCommand[] }[] = []
  for (const command of commands) {
    const found = groups.find(entry => entry.group === command.group)
    if (found) found.commands.push(command)
    else groups.push({ group: command.group, commands: [command] })
  }
  return groups
}

/**
 * 机器人设置到了哪一步（页面上的四步）：0 还没填应用的凭据；1 填了，还没打开；2 开着，还没连上飞书；3 连上了，
 * 还没有允许任何人；4 都好了。
 */
export function remoteStage(state: WhackRemoteState): 0 | 1 | 2 | 3 | 4 {
  const { remote, link } = state
  if (remote.appId === '' || remote.appSecret === '') return 0
  if (!remote.enabled) return 1
  if (link.state !== 'connected') return 2
  return remote.users.length === 0 ? 3 : 4
}
