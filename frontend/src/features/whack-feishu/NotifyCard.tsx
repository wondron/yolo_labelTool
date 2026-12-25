import { useState } from 'react'
import { BellRing, CircleHelp, LoaderCircle, Save, Send } from 'lucide-react'
import {
  FEISHU_WEBHOOK_PREFIX, MAX_BOSS_NET_THRESHOLD, putWhackNotify, secretProblem, sentText, testWhackNotify, webhookProblem,
  type WhackNotify, type WhackNotifyState,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { Field, OutcomeLine, Pill, Toggle, type Outcome } from './parts'
import { notifySummary } from './status'

type EventKey = 'onStop' | 'onError' | 'onReply'

/** 会发消息的几种情况：以后多一种，在这里加一行（后端的设置里也要有这一项）。on、off：点了开关以后说的那一句。 */
const EVENTS: readonly { key: EventKey; title: string; detail: string; on?: string; off?: string }[] = [
  { key: 'onStop', title: '自动停止点击时', detail: '发送一条本场总结，汇报实际用时、盈亏金额、起止余额、点击数和停止原因。' },
  { key: 'onError', title: '点击中出错、设备断开时', detail: '点击失败、手机连接断了、循环出错' },
  {
    key: 'onReply', title: '遥控收到指令时',
    detail: '回话发到这个群里，第一行写着回的是哪一句；开始、停止、改设置这类指令，后面接着现在的情况。'
      + '关掉就回在和机器人的对话里。',
    on: '遥控的回话会发到这个群里了', off: '遥控的回话不发到群里了，回在和机器人的对话里',
  },
]

/**
 * 「通知」：大怪盈亏达标、自动停止点击、点击中出错或设备断开时发到飞书群，遥控的回话也可以发到这里。地址、密钥和
 * 提醒阈值要点「保存」；「什么时候发」的开关点了就生效；「发一条测试」用正填着的地址和密钥，不用先保存。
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
  const [thresholdEdit, setThresholdEdit] = useState<string | null>(null)
  const [busy, setBusy] = useState<'save' | 'test' | EventKey | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  const saved = state.notify
  const webhook = webhookEdit ?? saved.feishuWebhook
  const secret = secretEdit ?? saved.feishuSecret
  const badWebhook = webhookProblem(webhook)
  const badSecret = secretProblem(secret)
  const thresholdText = thresholdEdit ?? String(saved.bossNetThreshold ?? 0)
  const threshold = Number(thresholdText)
  const badThreshold = /^\d+$/.test(thresholdText.trim()) && threshold <= MAX_BOSS_NET_THRESHOLD
    ? null : `请输入 0 到 ${MAX_BOSS_NET_THRESHOLD.toLocaleString('zh-CN')} 之间的整数，填 0 关闭提醒。`
  const example = threshold || 100
  const thresholdHelp = threshold === 0 ? '填 0 关闭。例如填 100，' : '填 0 关闭。'
  const invalidAddress = badWebhook !== null || badSecret !== null
  const invalid = invalidAddress || badThreshold !== null
  const patch: Partial<WhackNotify> = {}
  if (webhook.trim() !== saved.feishuWebhook) patch.feishuWebhook = webhook
  if (secret.trim() !== saved.feishuSecret) patch.feishuSecret = secret
  const thresholdChanged = saved.bossNetThreshold !== undefined && (badThreshold !== null || threshold !== saved.bossNetThreshold)
  if (badThreshold === null && thresholdChanged) patch.bossNetThreshold = threshold
  const changed = badThreshold !== null || Object.keys(patch).length > 0
  const off = webhook.trim() === ''
  const summary = notifySummary(state)
  // 旧后端没有「遥控的回话」这一项：不显示它的开关
  const events = EVENTS.filter(event => saved[event.key] !== undefined)

  function discard() {
    setWebhookEdit(null)
    setSecretEdit(null)
    setThresholdEdit(null)
    setOutcome(null)
  }

  async function save() {
    if (busy !== null || invalid || !changed) return
    setBusy('save')
    setOutcome(null)
    try {
      const next = await putWhackNotify(patch)
      onState(next)
      discard()
      setOutcome({ ok: true, text: next.notify.feishuWebhook === '' ? '已保存：地址空着，不会发消息' : '已保存，立即生效' })
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
    } finally {
      setBusy(null)
    }
  }

  async function toggle(event: (typeof EVENTS)[number], checked: boolean) {
    if (busy !== null) return
    setBusy(event.key)
    setOutcome(null)
    const change: Partial<WhackNotify> = event.key === 'onStop' ? { onStop: checked }
      : event.key === 'onError' ? { onError: checked } : { onReply: checked }
    try {
      onState(await putWhackNotify(change))
      setOutcome({ ok: true, text: (checked ? event.on : event.off) ?? `「${event.title}」${checked ? '会发了' : '不发了'}` })
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
    } finally {
      setBusy(null)
    }
  }

  async function test() {
    if (busy !== null || invalidAddress || off) return
    setBusy('test')
    setOutcome(null)
    try {
      const next = await testWhackNotify(webhook, secret)
      // 存着的设置没变；最近一次的结果是新的
      onState({ ...state, last: next.last })
      setOutcome({ ok: true, text: `测试消息已发出，去飞书群里看一下${changed ? '；收到了记得点「保存」' : ''}` })
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
      onReload()
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="mg-panel fs-card" aria-labelledby="fs-notify-title">
      <header className="mg-panel-heading">
        <div className="fs-card-title">
          <BellRing size={17} aria-hidden="true" />
          <h2 id="fs-notify-title">通知</h2>
          <span>电脑 → 飞书群</span>
        </div>
        <Pill tone={summary.tone}>{summary.label}</Pill>
      </header>
      <div className="fs-card-body">
        <p className="fs-lead">
          大怪盈亏达到提醒线、自动停止点击、点击中出错或设备断开时，往飞书群里发一条消息
          {saved.onReply === undefined ? '。' : '；遥控收到指令后的回话也可以发到这里。'}
        </p>

        <details className="fs-howto" open={saved.feishuWebhook === ''}>
          <summary><CircleHelp size={13} aria-hidden="true" />怎么拿到 Webhook 地址</summary>
          <ol>
            <li>在飞书里打开一个群（只有自己的群也行）：群设置 → 群机器人 → 添加机器人 → 自定义机器人。</li>
            <li>安全设置选「自定义关键词」，关键词填「来财」（每条消息都以【来财】开头）；或者选「签名校验」，把密钥填到下面。</li>
            <li>添加完成后复制 Webhook 地址，填到下面，点「发一条测试」；群里收到了再点「保存」。</li>
          </ol>
          <p>
            {'找不到「自定义机器人」时，换一个只有本企业（团队）成员的群试试：有的群不让加。'
              + '地址和密钥只存在这台电脑上；谁拿到地址都能往群里发消息，不要发给别人。'}
          </p>
        </details>

        <Field id="fs-notify-webhook" type="url" label="Webhook 地址" value={webhook} edited={'feishuWebhook' in patch}
          placeholder={`${FEISHU_WEBHOOK_PREFIX}…`} problem={badWebhook}
          help={off ? '空着：不发消息。' : '飞书群自定义机器人的 Webhook 地址。清空就是不发。'}
          onChange={value => { setWebhookEdit(value === saved.feishuWebhook ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />
        <Field id="fs-notify-secret" label="签名密钥" value={secret} edited={'feishuSecret' in patch}
          placeholder="没开「签名校验」就空着" problem={badSecret}
          help="机器人的安全设置开了「签名校验」才要填；选的是「自定义关键词」就空着。"
          onChange={value => { setSecretEdit(value === saved.feishuSecret ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />

        {saved.bossNetThreshold === undefined ? (
          <p className="fs-note">当前后端还不支持大怪盈亏提醒。结束本次点击后，重启后端并刷新页面即可设置。</p>
        ) : (
          <Field id="fs-notify-boss-net" label="大怪盈亏提醒阈值（次数）" value={thresholdText} edited={thresholdChanged}
            inputMode="numeric" placeholder="0 表示关闭" problem={badThreshold}
            help={`${thresholdHelp}本次大怪盈亏（倍数 − 击打数）每到新的一档（±${example}、±${example * 2}……）就提醒一次。跨多档合并发，回到同一档不重发。只通知，不停止点击。`}
            onChange={value => { setThresholdEdit(value === String(saved.bossNetThreshold) ? null : value); setOutcome(null) }}
            onEnter={() => void save()} />
        )}

        <div className="fs-actions">
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null || invalidAddress || off}
            title={off ? '先填 Webhook 地址' : '用上面正填着的地址和密钥发，不用先保存'} onClick={() => void test()}>
            {busy === 'test' ? <LoaderCircle size={14} className="spin" /> : <Send size={14} />}发一条测试
          </button>
          <span className="fs-actions-end">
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

        <h3 className="fs-sub">什么时候发</h3>
        <div className="fs-toggles">
          {events.map(event => (
            // 点了马上动：正在存的那一项先显示成要改成的样子，存不成再回去
            <Toggle key={event.key} title={event.title} detail={event.detail}
              checked={busy === event.key ? saved[event.key] !== true : saved[event.key] === true}
              disabled={busy !== null} busy={busy === event.key}
              onChange={checked => void toggle(event, checked)} />
          ))}
        </div>
        <p className="fs-note">
          {'消息里有原因、这次点了多久多少下、余额从多少到多少、大怪盈亏。自己按的「停止」「急停」不发，没在点击时断开的也不发。'
            + '发不出去不影响点击'}
          {saved.onReply === undefined ? '。' : '；遥控的回话没发出去时，「遥控」那里会提醒。'}
        </p>

        <OutcomeLine outcome={outcome} />
        {state.last && (
          <p className={`fs-last${state.last.ok ? '' : ' fs-bad'}`}>最近一次：{sentText(state.last)}</p>
        )}
      </div>
    </section>
  )
}
