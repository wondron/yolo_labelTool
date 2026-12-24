import {
  clockText, notifyWantsNothing, remoteStage, sentText, type WhackNotifySent, type WhackRemoteState,
} from '../../entities/whack'

/** 状态点的颜色：on 好着；off 没开；busy 正在弄；warn 开着但还差一步；bad 出错了。 */
export type Tone = 'on' | 'off' | 'busy' | 'warn' | 'bad'

/** 卡片标题右边的一格：一句话说现在怎么样，再补一句细的。 */
export interface Summary {
  tone: Tone
  label: string
  detail: string
}

/**
 * 通知现在怎么样。要机器人开着、通知开着、定了发到哪个会话、至少有一种要发，才真的会发；差哪一样就说哪一样，
 * 先说最前面的那一样。
 */
export function notifySummary(state: WhackRemoteState): Summary {
  const { notify, notified } = state
  if (notify === null) {
    return { tone: 'warn', label: '没读到', detail: '后端可能还是旧的：结束本次点击后重启后端，再刷新页面。' }
  }
  if (remoteStage(state) < 2) {
    return { tone: 'off', label: '机器人没开', detail: '通知由机器人发：先把机器人设置好、打开。' }
  }
  if (!notify.enabled) {
    return { tone: 'off', label: '关着', detail: '在飞书里对机器人说「通知 开」才会发。' }
  }
  if (notify.chat === null) {
    return { tone: 'warn', label: '还没定发到哪里', detail: '在飞书里给机器人发一句话，通知就发到那个会话。' }
  }
  if (notifyWantsNothing(notify)) {
    return { tone: 'warn', label: '开着，但哪种都不发', detail: '盈亏提醒没开，自动停止和出错的通知也都关着。' }
  }
  if (notified && !notified.ok) return { tone: 'bad', label: '最近一次没发出去', detail: sentText(notified) }
  return {
    tone: 'on', label: notify.chat.group ? '开着：发到群里' : '开着：发到单聊',
    detail: notified ? `最近一次：${sentText(notified)}` : '还没发过。',
  }
}

/**
 * 一次发通知的结果是哪一次：时刻、哪一种、成没成；还没发过是空的。两回读到的「最近一次」是不是同一次，比它。
 * 页面上刚点的「发一条测试通知」的结果只在「最近一次」还是它那一次时留着：之后后端又发过别的（在飞书里说了
 * 「测试通知」、点击中发了一条），「最近一次」说的已经是那一条，那句再留着就和它对不上。
 */
export function sentKey(sent: WhackNotifySent | null): string {
  return sent ? `${sent.at} ${sent.kind} ${sent.ok ? '发出去了' : '没发出去'}` : ''
}

/** 机器人现在怎么样。 */
export function remoteSummary(state: WhackRemoteState): Summary {
  const { remote, link, pending } = state
  if (!remote.enabled) {
    return remoteStage(state) === 0
      ? { tone: 'off', label: '没设置', detail: '要先在飞书开放平台建一个带机器人的应用。' }
      : { tone: 'off', label: '关着', detail: '凭据填好了，打开就能用。' }
  }
  if (link.state === 'failed') return { tone: 'bad', label: '没连上飞书', detail: link.error ?? '没有说明原因' }
  if (link.state !== 'connected') return { tone: 'busy', label: '正在连飞书…', detail: '一般几秒钟。' }
  if (pending) {
    return { tone: 'warn', label: '有人等着被允许', detail: `「${pending.name || pending.id}」给机器人发了消息。` }
  }
  if (remote.users.length === 0) {
    return { tone: 'warn', label: '连着，但还没有允许任何人', detail: '谁发的指令都不做：在飞书里给机器人发一句话。' }
  }
  if (state.unsent) {
    return { tone: 'warn', label: '指令收得到，但回话发不出去', detail: state.unsent.error }
  }
  const since = link.since ? `${clockText(link.since)} 连上的` : '连着'
  return { tone: 'on', label: '连着飞书，可以发指令', detail: `${since}，允许 ${remote.users.length} 个人发指令。` }
}

/** 设置机器人的一步。 */
export interface Step {
  title: string
  /** done 做完了；now 该做这一步；later 还没轮到。 */
  state: 'done' | 'now' | 'later'
}

const STEP_TITLES = [
  '在飞书开放平台建一个应用，把它的凭据填到下面', '打开机器人', '连上飞书', '在飞书那边订阅消息、开权限并发布，再允许自己发指令',
] as const

/** 四步各到了哪里：前面的做完了，轮到的那一步是 now。 */
export function remoteSteps(state: WhackRemoteState): Step[] {
  const stage = remoteStage(state)
  return STEP_TITLES.map((title, index) => ({
    title, state: index < stage ? 'done' : index === stage ? 'now' : 'later',
  }))
}
