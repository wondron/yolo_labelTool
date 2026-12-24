import {
  deviceLabel, isWhackTapping, secondsText, type WhackFlow, type WhackStatus, type WhackTrigger,
} from '../../entities/whack'

/** 「来财动作」页右栏的两种看法：按动作（每个动作和它的触发条件），或按触发条件的先后。 */
export type BookTab = 'actions' | 'triggers'

/** 没连、正在连、连着、连着并且正在点击、出错。 */
export type StageTone = 'off' | 'busy' | 'on' | 'live' | 'bad'

/** 「实时画面」标题右边那一行：连着哪台设备、画面多大、是不是正在点击。 */
export function stageStatus(whack: WhackStatus | null): { tone: StageTone; text: string } {
  const state = whack?.state ?? 'idle'
  if (state === 'connecting') return { tone: 'busy', text: '正在连接…' }
  if (state === 'error') return { tone: 'bad', text: '连接出错' }
  if (!whack || state !== 'connected') return { tone: 'off', text: '未连接' }
  const size = whack.frame ? `${whack.frame.width}×${whack.frame.height}` : '还没有画面'
  const text = `${deviceLabel(whack.device)} · ${size}`
  return isWhackTapping(whack) ? { tone: 'live', text: `${text} · 点击进行中` } : { tone: 'on', text }
}

/** 动作那一行名字下面的小字：几步、换不换棋盘；没有触发条件的写明只能手动执行。bound：绑定它的触发条件有几个。 */
export function flowMeta(flow: Pick<WhackFlow, 'steps' | 'leavesBoard'>, bound: number): string {
  const parts = [`${flow.steps.length} 步`]
  if (flow.leavesBoard) parts.push('重新计数')
  if (bound === 0) parts.push('只手动执行')
  return parts.join(' · ')
}

/** 触发条件那一行状态后面的小字：执行完歇多久、是不是只执行一次。 */
export function triggerRest(trigger: Pick<WhackTrigger, 'cooldownMs' | 'once'>): string {
  const rest = trigger.cooldownMs > 0 ? `冷却 ${secondsText(trigger.cooldownMs)} 秒` : '不冷却'
  return trigger.once ? `${rest} · 只执行一次` : rest
}
