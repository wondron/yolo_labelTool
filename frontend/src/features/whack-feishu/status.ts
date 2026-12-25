import {
  clockText, remoteStage, sentText, type WhackNotifyState, type WhackRemoteState,
} from '../../entities/whack'

/** 状态点的颜色：on 好着；off 没开；busy 正在弄；warn 开着但还差一步；bad 出错了。 */
export type Tone = 'on' | 'off' | 'busy' | 'warn' | 'bad'

/** 页面最上面的一格：一句话说现在怎么样，再补一句细的。 */
export interface Summary {
  tone: Tone
  label: string
  detail: string
}

/** 通知现在怎么样。 */
export function notifySummary({ notify, last }: WhackNotifyState): Summary {
  if (notify.feishuWebhook === '') {
    return { tone: 'off', label: '没设置', detail: '填了群机器人的 Webhook 地址才会发。' }
  }
  const when = [
    notify.onStop ? '自动停止' : null, notify.onError ? '出错或断开' : null, notify.onReply ? '遥控收到指令' : null,
  ].filter(Boolean).join('、')
  const threshold = notify.bossNetThreshold
  if (!when && !threshold) {
    return { tone: 'warn', label: '地址填了，但不会发', detail: '没有设置盈亏提醒，「什么时候发」的开关也都关着。' }
  }
  if (last && !last.ok) return { tone: 'bad', label: '最近一次没发出去', detail: sentText(last) }
  const label = threshold
    ? `大怪盈亏每 ${threshold.toLocaleString('zh-CN')} 次提醒${when ? ` · ${when}` : ''}`
    : `开着：${when}时发到群里`
  return { tone: 'on', label, detail: last ? `最近一次：${sentText(last)}` : '还没发过。' }
}

/** 遥控现在怎么样。 */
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

/** 设置遥控的一步。 */
export interface Step {
  title: string
  /** done 做完了；now 该做这一步；later 还没轮到。 */
  state: 'done' | 'now' | 'later'
}

const STEP_TITLES = [
  '在飞书开放平台建一个应用，把它的凭据填到下面', '打开遥控', '连上飞书', '在飞书那边订阅消息、开权限并发布，再允许自己发指令',
] as const

/** 四步各到了哪里：前面的做完了，轮到的那一步是 now。 */
export function remoteSteps(state: WhackRemoteState): Step[] {
  const stage = remoteStage(state)
  return STEP_TITLES.map((title, index) => ({
    title, state: index < stage ? 'done' : index === stage ? 'now' : 'later',
  }))
}
