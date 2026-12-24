import { useState } from 'react'
import { BellRing, LoaderCircle, Send } from 'lucide-react'
import {
  getWhackRemote, notifyChatText, remoteStage, sentText, testWhackNotify, type WhackNotify, type WhackRemoteState,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { OutcomeLine, Pill, type Outcome } from './parts'
import { notifySummary, sentKey } from './status'

/** 通知的一项：现在怎么样，在飞书里说哪一句改它。 */
interface Fact {
  key: string
  title: string
  /** 现在的样子。 */
  value: string
  /** 这一项现在起作用；关着、还没定的显示得淡一些。 */
  on: boolean
  /** 它是什么、说哪一句改它。 */
  note: string
}

/** 通知的每一项。以后多一种通知，在这里加一行（后端的设置和指令里也要有这一项）。 */
function factsOf(notify: WhackNotify): Fact[] {
  const threshold = notify.bossNetThreshold
  const step = threshold || 300
  const each = step.toLocaleString('zh-CN')
  return [
    {
      key: 'chat', title: '发到哪里', on: notify.chat !== null,
      value: notify.chat ? notifyChatText(notify.chat) : '还没定',
      note: notify.chat
        ? '要换一个会话：在那个会话里对机器人说「通知 开」。'
        : '允许的人给机器人发的第一条指令在哪个会话里，就发到哪个会话；也可以在要收通知的会话里说「通知 开」。',
    },
    {
      key: 'enabled', title: '通知', on: notify.enabled,
      value: notify.enabled ? '开着' : '关着：什么都不发',
      note: notify.enabled ? '全都不要了，说「通知 关」。' : '要打开，在要收通知的会话里说「通知 开」。',
    },
    {
      key: 'boss-net', title: '大怪盈亏提醒', on: threshold > 0,
      value: threshold > 0 ? `每多赚或多亏 ${each} 提醒一次` : '关着',
      note: `本次大怪盈亏（倍数 − 击打数）每到新的一档（±${each}、±${(step * 2).toLocaleString('zh-CN')}……）提醒一次，只通知、不停止点击。`
        + (threshold > 0 ? '要改说「盈亏提醒 500」（数字自己定），不要了说「盈亏提醒 关」。' : '要打开，说「盈亏提醒 300」（数字自己定）。'),
    },
    {
      key: 'stop', title: '自动停止点击时', on: notify.onStop,
      value: notify.onStop ? '发一条本场总结' : '不发',
      note: `总结里有实际用时、盈亏金额、起止余额、点击数和停止原因。${notify.onStop ? '不要了，说「停止通知 关」。' : '要打开，说「停止通知 开」。'}`,
    },
    {
      key: 'error', title: '点击中出错、设备断开时', on: notify.onError,
      value: notify.onError ? '发一条' : '不发',
      note: `点击失败、手机连接断了、循环出错。${notify.onError ? '不要了，说「出错通知 关」。' : '要打开，说「出错通知 开」。'}`,
    },
  ]
}

/** 现在为什么发不了测试通知；发得了为 null。和后端查的一样、先后也一样。 */
function testBlocked(state: WhackRemoteState, notify: WhackNotify): string | null {
  if (remoteStage(state) < 2) return '机器人没开着：先在「机器人」里填好凭据、打开它。'
  if (!notify.enabled) return '通知关着：先在飞书里对机器人说「通知 开」。'
  if (notify.chat === null) return '还没定发到哪个会话：先在飞书里给机器人发一句话。'
  return null
}

/**
 * 「通知」：大怪盈亏达标、自动停止点击、点击中出错或设备断开时，机器人往飞书的会话里发一条消息。发到哪个会话、
 * 哪几种要发，都是在飞书里对机器人说的；这张卡片只看：每一项现在怎么样、说哪一句改它。能点的只有「发一条测试通知」。
 */
export function NotifyCard({ state, onState }: {
  state: WhackRemoteState
  onState: (next: WhackRemoteState) => void
}) {
  const [busy, setBusy] = useState(false)
  // 刚点的那一下怎么样了，和那时的「最近一次」是哪一次（sentKey）
  const [done, setDone] = useState<{ outcome: Outcome; sent: string } | null>(null)

  const notify = state.notify
  const summary = notifySummary(state)
  const blocked = notify === null ? null : testBlocked(state, notify)
  // 之后后端又发过别的通知：「最近一次」说的是那一条了，这一下的结果不再留着
  const outcome = done && done.sent === sentKey(state.notified) ? done.outcome : null

  async function test() {
    if (busy || notify === null || blocked !== null) return
    setBusy(true)
    setDone(null)
    try {
      const next = await testWhackNotify()
      onState(next)
      setDone({ outcome: { ok: true, text: '测试通知发出去了，去飞书里看一下' }, sent: sentKey(next.notified) })
    } catch (error) {
      const failed: Outcome = { ok: false, text: errorMessage(error) }
      // 没发出去的原因后端记成了「最近一次」：再读一次。读不到就照现在的
      const next = await getWhackRemote().catch(() => null)
      if (next) onState(next)
      setDone({ outcome: failed, sent: sentKey((next ?? state).notified) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="mg-panel fs-card" aria-labelledby="fs-notify-title">
      <header className="mg-panel-heading">
        <div className="fs-card-title">
          <BellRing size={17} aria-hidden="true" />
          <h2 id="fs-notify-title">通知</h2>
          <span>电脑 → 飞书</span>
        </div>
        <Pill tone={summary.tone}>{summary.label}</Pill>
      </header>
      <div className="fs-card-body">
        <p className="fs-lead">
          大怪盈亏达到提醒线、自动停止点击、点击中出错或设备断开时，机器人往飞书的会话里发一条消息。发到哪里、哪几种要发，都在飞书里对机器人说；这里只看。
        </p>

        {notify === null ? (
          <p className="fs-note">没读到通知的设置：后端可能还是旧的，结束本次点击后重启后端，再刷新页面。</p>
        ) : (
          <>
            <dl className="fs-facts" aria-label="通知现在的设置">
              {factsOf(notify).map(fact => (
                <div key={fact.key} className={`fs-fact${fact.on ? '' : ' fs-fact-off'}`}>
                  <dt>{fact.title}</dt>
                  <dd>
                    <strong>{fact.value}</strong>
                    <small>{fact.note}</small>
                  </dd>
                </div>
              ))}
            </dl>
            <p className="fs-note">
              {'每条消息都以【来财】开头。自己按的「停止」「急停」不发，没在点击时断开的也不发；发不出去不影响点击。'
                + '在飞书里对机器人说「通知」，它会把上面这些回给你。'}
            </p>

            <div className="fs-actions">
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy || blocked !== null}
                aria-describedby={blocked !== null ? 'fs-notify-blocked' : undefined} onClick={() => void test()}>
                {busy ? <LoaderCircle size={14} className="spin" /> : <Send size={14} />}发一条测试通知
              </button>
              {blocked !== null && <span className="fs-actions-why" id="fs-notify-blocked">{blocked}</span>}
            </div>
          </>
        )}

        <OutcomeLine outcome={outcome} />
        {state.notified && (
          <p className={`fs-last${state.notified.ok ? '' : ' fs-bad'}`}>最近一次：{sentText(state.notified)}</p>
        )}
      </div>
    </section>
  )
}
