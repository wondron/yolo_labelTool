import { useState } from 'react'
import { BellRing, CircleHelp, LoaderCircle, Save, Send } from 'lucide-react'
import {
  DINGTALK_WEBHOOK_PREFIX, putWhackNotify, secretProblem, sentText, testWhackNotify, webhookProblem,
  type WhackNotify, type WhackNotifyState,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { Field, OutcomeLine, Pill, Toggle, type Outcome } from './parts'
import { notifySummary } from './status'

/** 会发消息的几种情况：以后多一种，在这里加一行（后端的设置里也要有这一项）。 */
const EVENTS: readonly { key: 'onStop' | 'onError'; title: string; detail: string }[] = [
  { key: 'onStop', title: '自动停止点击时', detail: '点满时间、赚或亏到了设的数、大怪盈亏到了设的数、余额不够点一下' },
  { key: 'onError', title: '点击中出错、设备断开时', detail: '点击失败、手机连接断了、循环出错' },
]

/**
 * 「通知」：自动停止点击、点击中出错或设备断开时，往钉钉群的自定义机器人发一条消息。地址和密钥要点「保存」；
 * 「什么时候发」的开关点了就生效；「发一条测试」用正填着的地址和密钥，不用先保存。
 */
export function NotifyCard({ state, onState, onReload }: {
  state: WhackNotifyState
  onState: (next: WhackNotifyState) => void
  /** 再读一次：没发出去的原因后端记成了「最近一次」。 */
  onReload: () => void
}) {
  // 改了、还没保存的：没动过为 null
  const [webhookEdit, setWebhookEdit] = useState<string | null>(null)
  const [secretEdit, setSecretEdit] = useState<string | null>(null)
  const [busy, setBusy] = useState<'save' | 'test' | 'onStop' | 'onError' | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  const saved = state.notify
  const webhook = webhookEdit ?? saved.dingtalkWebhook
  const secret = secretEdit ?? saved.dingtalkSecret
  const badWebhook = webhookProblem(webhook)
  const badSecret = secretProblem(secret)
  const invalid = badWebhook !== null || badSecret !== null
  const patch: Partial<WhackNotify> = {}
  if (webhook.trim() !== saved.dingtalkWebhook) patch.dingtalkWebhook = webhook
  if (secret.trim() !== saved.dingtalkSecret) patch.dingtalkSecret = secret
  const changed = Object.keys(patch).length > 0
  const off = webhook.trim() === ''
  const summary = notifySummary(state)

  function discard() {
    setWebhookEdit(null)
    setSecretEdit(null)
    setOutcome(null)
  }

  async function save() {
    if (busy !== null || invalid || !changed) return
    setBusy('save')
    setOutcome(null)
    try {
      const next = await putWhackNotify(patch)
      onState(next)
      setWebhookEdit(null)
      setSecretEdit(null)
      setOutcome({ ok: true, text: next.notify.dingtalkWebhook === '' ? '已保存：地址空着，不会发消息' : '已保存，立即生效' })
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
    } finally {
      setBusy(null)
    }
  }

  async function toggle(key: 'onStop' | 'onError', title: string, checked: boolean) {
    if (busy !== null) return
    setBusy(key)
    setOutcome(null)
    try {
      onState(await putWhackNotify(key === 'onStop' ? { onStop: checked } : { onError: checked }))
      setOutcome({ ok: true, text: `「${title}」${checked ? '会发了' : '不发了'}` })
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
    } finally {
      setBusy(null)
    }
  }

  async function test() {
    if (busy !== null || invalid || off) return
    setBusy('test')
    setOutcome(null)
    try {
      const next = await testWhackNotify(webhook, secret)
      // 存着的设置没变；最近一次的结果是新的
      onState({ ...state, last: next.last })
      setOutcome({ ok: true, text: `测试消息已发出，去钉钉群里看一下${changed ? '；收到了记得点「保存」' : ''}` })
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
      onReload()
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="mg-panel dt-card" aria-labelledby="dt-notify-title">
      <header className="mg-panel-heading">
        <div className="dt-card-title">
          <BellRing size={17} aria-hidden="true" />
          <h2 id="dt-notify-title">通知</h2>
          <span>电脑 → 钉钉群</span>
        </div>
        <Pill tone={summary.tone}>{summary.label}</Pill>
      </header>
      <div className="dt-card-body">
        <p className="dt-lead">自动停止点击、点击中出错或设备断开时，往钉钉群里发一条消息：人不在电脑前也知道。</p>

        <details className="dt-howto" open={saved.dingtalkWebhook === ''}>
          <summary><CircleHelp size={13} aria-hidden="true" />怎么拿到 Webhook 地址</summary>
          <ol>
            <li>在电脑版钉钉里打开一个群（只有自己的群也行）：群设置 → 机器人 → 添加机器人 → 自定义。</li>
            <li>安全设置选「自定义关键词」，关键词填「打地鼠」（每条消息都以【打地鼠】开头）；或者选「加签」，把 SEC 开头的密钥填到下面。</li>
            <li>添加完成后复制 Webhook 地址，填到下面，点「发一条测试」；群里收到了再点「保存」。</li>
          </ol>
          <p>
            {'找不到「自定义」机器人时，换一个企业（团队）内部的群试试：有的群不让加。'
              + '地址和密钥只存在这台电脑上；谁拿到地址都能往群里发消息，不要发给别人。'}
          </p>
        </details>

        <Field id="dt-notify-webhook" type="url" label="Webhook 地址" value={webhook} edited={'dingtalkWebhook' in patch}
          placeholder={`${DINGTALK_WEBHOOK_PREFIX}…`} problem={badWebhook}
          help={off ? '空着：不发消息。' : '钉钉群自定义机器人的 Webhook 地址。清空就是不发。'}
          onChange={value => { setWebhookEdit(value === saved.dingtalkWebhook ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />
        <Field id="dt-notify-secret" label="加签密钥" value={secret} edited={'dingtalkSecret' in patch}
          placeholder="SEC…（没选「加签」就空着）" problem={badSecret}
          help="机器人的安全设置选了「加签」才要填；选的是「自定义关键词」就空着。"
          onChange={value => { setSecretEdit(value === saved.dingtalkSecret ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />

        <div className="dt-actions">
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null || invalid || off}
            title={off ? '先填 Webhook 地址' : '用上面正填着的地址和密钥发，不用先保存'} onClick={() => void test()}>
            {busy === 'test' ? <LoaderCircle size={14} className="spin" /> : <Send size={14} />}发一条测试
          </button>
          <span className="dt-actions-end">
            {changed && (
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null} onClick={discard}>
                放弃
              </button>
            )}
            <button type="button" className="mg-btn mg-small mg-primary" disabled={busy !== null || invalid || !changed}
              onClick={() => void save()}>
              {busy === 'save' ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}保存
            </button>
          </span>
        </div>

        <h3 className="dt-sub">什么时候发</h3>
        <div className="dt-toggles">
          {EVENTS.map(event => (
            // 点了马上动：正在存的那一项先显示成要改成的样子，存不成再回去
            <Toggle key={event.key} title={event.title} detail={event.detail}
              checked={busy === event.key ? !saved[event.key] : saved[event.key]}
              disabled={busy !== null} busy={busy === event.key}
              onChange={checked => void toggle(event.key, event.title, checked)} />
          ))}
        </div>
        <p className="dt-note">
          {'消息里有原因、这次点了多久多少下、余额从多少到多少、大怪盈亏。自己按的「停止」「急停」不发，没在点击时断开的也不发。'
            + '发不出去不影响点击。'}
        </p>

        <OutcomeLine outcome={outcome} />
        {state.last && (
          <p className={`dt-last${state.last.ok ? '' : ' dt-bad'}`}>最近一次：{sentText(state.last)}</p>
        )}
      </div>
    </section>
  )
}
