import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { CircleCheck, CircleHelp, LoaderCircle, RotateCcw, Save, Send } from 'lucide-react'
import {
  DINGTALK_WEBHOOK_PREFIX, getWhackNotify, putWhackNotify, secretProblem, sentText, testWhackNotify, webhookProblem,
  type WhackNotify, type WhackNotifyState,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'

/** 「通知」页上改了、还没保存的：每一项没动过为 null。换到别的页签再回来还在。 */
export interface NotifyEdits {
  webhook: string | null
  secret: string | null
  onStop: boolean | null
  onError: boolean | null
}

export const NO_NOTIFY_EDITS: NotifyEdits = { webhook: null, secret: null, onStop: null, onError: null }

/** 改了几项还没保存（页签上的小点用）。 */
export function notifyEditCount(edits: NotifyEdits): number {
  return [edits.webhook, edits.secret, edits.onStop, edits.onError].filter(value => value !== null).length
}

/** 保存时要发的：只有和存着的不一样的。 */
function patchOf(edits: NotifyEdits, saved: WhackNotify): Partial<WhackNotify> {
  const patch: Partial<WhackNotify> = {}
  if (edits.webhook !== null && edits.webhook.trim() !== saved.dingtalkWebhook) patch.dingtalkWebhook = edits.webhook
  if (edits.secret !== null && edits.secret.trim() !== saved.dingtalkSecret) patch.dingtalkSecret = edits.secret
  if (edits.onStop !== null && edits.onStop !== saved.onStop) patch.onStop = edits.onStop
  if (edits.onError !== null && edits.onError !== saved.onError) patch.onError = edits.onError
  return patch
}

/**
 * 参数面板的「通知」页：自动停止点击、点击中出错或设备断开时，往钉钉群的自定义机器人发一条消息。
 * 它不在「保存参数」里：设置单独存（恢复默认参数不动它），在这一页自己保存；「发一条测试」用正填着的地址和密钥，
 * 不用先保存。
 */
export function SettingsNotify({ edits, onEdits }: {
  edits: NotifyEdits
  onEdits: (next: NotifyEdits) => void
}) {
  const [state, setState] = useState<WhackNotifyState | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null)
  const resultLine = useRef<HTMLParagraphElement>(null)

  // 结果写在按钮下面，面板自己滚动：出来时滚到看得见的地方
  useEffect(() => { resultLine.current?.scrollIntoView({ block: 'nearest' }) }, [result])

  useEffect(() => {
    const controller = new AbortController()
    getWhackNotify(controller.signal)
      .then(next => { setState(next); setProblem(null) })
      .catch(error => { if (!isAbort(error)) setProblem(errorMessage(error)) })
    return () => controller.abort()
  }, [attempt])

  if (!state) {
    return (
      <div className="wk-sec">
        {problem === null ? <p className="wk-muted">正在读取通知设置…</p> : (
          <>
            <p className="wk-note wk-note-bad" role="alert">{problem}</p>
            <div className="wk-buttons">
              <button type="button" className="mg-btn mg-small mg-secondary"
                onClick={() => { setProblem(null); setAttempt(value => value + 1) }}>
                <RotateCcw size={14} />重试
              </button>
            </div>
          </>
        )}
      </div>
    )
  }

  const saved = state.notify
  const webhook = edits.webhook ?? saved.dingtalkWebhook
  const secret = edits.secret ?? saved.dingtalkSecret
  const onStop = edits.onStop ?? saved.onStop
  const onError = edits.onError ?? saved.onError
  const badWebhook = webhookProblem(webhook)
  const badSecret = secretProblem(secret)
  const invalid = badWebhook !== null || badSecret !== null
  const patch = patchOf(edits, saved)
  const changed = Object.keys(patch).length > 0
  const off = webhook.trim() === ''

  /** 改回存着的值就不算改过：页签上的小点、「放弃」跟着没有。 */
  function edit(next: Partial<NotifyEdits>) {
    const merged = { ...edits, ...next }
    onEdits({
      webhook: merged.webhook !== null && merged.webhook === saved.dingtalkWebhook ? null : merged.webhook,
      secret: merged.secret !== null && merged.secret === saved.dingtalkSecret ? null : merged.secret,
      onStop: merged.onStop === saved.onStop ? null : merged.onStop,
      onError: merged.onError === saved.onError ? null : merged.onError,
    })
    setResult(null)
  }

  async function save() {
    if (busy !== null || invalid || !changed) return
    setBusy('save')
    setResult(null)
    try {
      const next = await putWhackNotify(patch)
      setState(next)
      onEdits(NO_NOTIFY_EDITS)
      setResult({
        ok: true,
        text: next.notify.dingtalkWebhook === '' ? '已保存：地址空着，不会发消息' : '已保存，立即生效',
      })
    } catch (error) {
      setResult({ ok: false, text: errorMessage(error) })
    } finally {
      setBusy(null)
    }
  }

  async function test() {
    if (busy !== null || invalid || off) return
    setBusy('test')
    setResult(null)
    try {
      const next = await testWhackNotify(webhook, secret)
      // 存着的设置没变；最近一次的结果是新的
      setState(now => now ? { ...now, last: next.last } : next)
      setResult({ ok: true, text: `测试消息已发出，去钉钉群里看一下${changed ? '；收到了记得点「保存」' : ''}` })
    } catch (error) {
      setResult({ ok: false, text: errorMessage(error) })
      // 没发出去的原因后端也记成了最近一次：读回来，下面那一行跟着更新
      setAttempt(value => value + 1)
    } finally {
      setBusy(null)
    }
  }

  // 这一页在参数面板的表单里：回车保存的是这一页，不是参数
  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== 'Enter') return
    event.preventDefault()
    void save()
  }

  return (
    <>
      <div className="wk-sec">
        <details className="wk-sec-head">
          <summary><h3>钉钉群机器人</h3><span><CircleHelp size={13} />怎么设置</span></summary>
          <p className="wk-hint">
            {'在电脑版钉钉里打开一个群（只有自己的群也行）：群设置 → 机器人 → 添加机器人 → 自定义。'
              + '安全设置选「自定义关键词」，关键词填「打地鼠」（每条消息都以【打地鼠】开头）；'
              + '或者选「加签」，把 SEC 开头的密钥填到下面。添加完成后复制 Webhook 地址，填到这里，点「发一条测试」。'
              + '找不到「自定义」机器人时，换一个企业（团队）内部的群试试：有的群不让加。'
              + '地址和密钥只存在这台电脑上；谁拿到地址都能往群里发消息，不要发给别人。'}
          </p>
        </details>
        <div className={`wk-notify-field${edits.webhook !== null ? ' wk-param-edited' : ''}`}>
          <label htmlFor="wk-notify-webhook">Webhook 地址</label>
          <input id="wk-notify-webhook" type="url" inputMode="url" autoComplete="off" spellCheck={false}
            placeholder={`${DINGTALK_WEBHOOK_PREFIX}…`} value={webhook} aria-invalid={badWebhook !== null}
            aria-describedby="wk-notify-webhook-help" onChange={event => edit({ webhook: event.target.value })}
            onKeyDown={onKey} />
          <p className={`wk-notify-help${badWebhook !== null ? ' wk-notify-bad' : ''}`} id="wk-notify-webhook-help">
            {badWebhook ?? (off ? '空着：不发消息。' : '钉钉群自定义机器人的 Webhook 地址。清空就是不发。')}
          </p>
        </div>
        <div className={`wk-notify-field${edits.secret !== null ? ' wk-param-edited' : ''}`}>
          <label htmlFor="wk-notify-secret">加签密钥</label>
          <input id="wk-notify-secret" type="text" autoComplete="off" spellCheck={false} placeholder="SEC…（没选「加签」就空着）"
            value={secret} aria-invalid={badSecret !== null} aria-describedby="wk-notify-secret-help"
            onChange={event => edit({ secret: event.target.value })} onKeyDown={onKey} />
          <p className={`wk-notify-help${badSecret !== null ? ' wk-notify-bad' : ''}`} id="wk-notify-secret-help">
            {badSecret ?? '机器人的安全设置选了「加签」才要填；选的是「自定义关键词」就空着。'}
          </p>
        </div>
      </div>

      <div className="wk-sec">
        <div className="wk-sec-head"><h3>什么时候发</h3></div>
        <ul className="wk-notify-when">
          <li>
            <label>
              <input type="checkbox" checked={onStop} onChange={event => edit({ onStop: event.target.checked })} />
              <span>自动停止点击时<small>点满时间、赚或亏到了设的数、大怪盈亏到了设的数、余额不够点一下</small></span>
            </label>
          </li>
          <li>
            <label>
              <input type="checkbox" checked={onError} onChange={event => edit({ onError: event.target.checked })} />
              <span>点击中出错、设备断开时<small>点击失败、手机连接断了、循环出错</small></span>
            </label>
          </li>
        </ul>
        <p className="wk-hint">
          {'消息里有原因、这次点了多久多少下、余额从多少到多少、大怪盈亏。自己按的「停止」「急停」不发，没在点击时断开的也不发。'
            + '发不出去不影响点击，原因写在下面的「最近一次」和后端日志里。'}
        </p>
      </div>

      <div className="wk-notify-actions">
        <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null || invalid || off}
          title={off ? '先填 Webhook 地址' : '用上面正填着的地址和密钥发，不用先保存'} onClick={() => void test()}>
          {busy === 'test' ? <LoaderCircle size={14} className="wk-spin" /> : <Send size={14} />}发一条测试
        </button>
        <span className="wk-params-actions">
          {changed && (
            <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null}
              onClick={() => { onEdits(NO_NOTIFY_EDITS); setResult(null) }}>放弃</button>
          )}
          <button type="button" className="mg-btn mg-small mg-primary" disabled={busy !== null || invalid || !changed}
            onClick={() => void save()}>
            {busy === 'save' ? <LoaderCircle size={14} className="wk-spin" /> : <Save size={14} />}保存通知设置
          </button>
        </span>
      </div>
      {result && (result.ok
        ? <p ref={resultLine} className="wk-notify-result" role="status"><CircleCheck size={14} />{result.text}</p>
        : <p ref={resultLine} className="wk-note wk-note-bad" role="alert">{result.text}</p>)}
      {state.last && (
        <p className={`wk-hint wk-notify-last${state.last.ok ? '' : ' wk-notify-bad'}`}>最近一次：{sentText(state.last)}</p>
      )}
    </>
  )
}
