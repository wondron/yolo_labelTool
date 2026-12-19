import { describe, expect, it } from 'vitest'
import {
  DINGTALK_WEBHOOK_PREFIX, secretProblem, sentText, toNotifyPatch, toWhackNotifyState, webhookProblem,
} from './notify'

const WEBHOOK = `${DINGTALK_WEBHOOK_PREFIX}0123456789abcdef0123456789abcdef`
const NOTIFY = { dingtalk_webhook: WEBHOOK, dingtalk_secret: 'SECabc', on_stop: true, on_error: false }

describe('通知的设置', () => {
  it('reads the settings and the last message sent', () => {
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY, last: null })).toEqual({
      notify: { dingtalkWebhook: WEBHOOK, dingtalkSecret: 'SECabc', onStop: true, onError: false },
      last: null,
    })
    const sent = toWhackNotifyState({
      ok: true, notify: { ...NOTIFY, dingtalk_webhook: '', dingtalk_secret: '' },
      last: { at: '2026-12-18T21:30:05-07:00', kind: 'stop', ok: false, error: '连不上钉钉' },
    })
    // 空的地址也是一种设置：不发
    expect(sent?.notify.dingtalkWebhook).toBe('')
    expect(sent?.last).toEqual({ at: '2026-12-18T21:30:05-07:00', kind: 'stop', ok: false, error: '连不上钉钉' })
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY, last: { at: '2026-12-18T21:30:05-07:00', kind: 'test', ok: true } })
      ?.last).toEqual({ at: '2026-12-18T21:30:05-07:00', kind: 'test', ok: true, error: null })
  })

  it('does without the last message when it cannot be read, not without the settings', () => {
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY })?.last).toBeNull()
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY, last: { kind: 'later' } })?.last).toBeNull()
  })

  it('refuses settings that are not whole', () => {
    expect(toWhackNotifyState(null)).toBeNull()
    expect(toWhackNotifyState({ ok: true })).toBeNull()
    expect(toWhackNotifyState({ ok: true, notify: { ...NOTIFY, on_stop: 'yes' } })).toBeNull()
    expect(toWhackNotifyState({ ok: true, notify: { ...NOTIFY, dingtalk_webhook: null } })).toBeNull()
  })

  it('sends only what is changed, without the blanks around it', () => {
    expect(toNotifyPatch({})).toEqual({})
    expect(toNotifyPatch({ dingtalkWebhook: ` ${WEBHOOK}\n`, onError: true }))
      .toEqual({ dingtalk_webhook: WEBHOOK, on_error: true })
    expect(toNotifyPatch({ dingtalkWebhook: '', dingtalkSecret: ' SECabc ', onStop: false }))
      .toEqual({ dingtalk_webhook: '', dingtalk_secret: 'SECabc', on_stop: false })
  })

  it('takes only a robot webhook of DingTalk, or none', () => {
    expect(webhookProblem('')).toBeNull()
    expect(webhookProblem(`  ${WEBHOOK} `)).toBeNull()
    expect(webhookProblem('https://example.com/hook')).toContain(DINGTALK_WEBHOOK_PREFIX)
    expect(webhookProblem(WEBHOOK.replace('https://', 'http://'))).toContain(DINGTALK_WEBHOOK_PREFIX)
    expect(webhookProblem(DINGTALK_WEBHOOK_PREFIX)).toContain('整条复制')
    expect(webhookProblem(`${WEBHOOK}&timestamp=1`)).toContain('不带别的东西')
  })

  it('takes a secret without blanks in it, or none', () => {
    expect(secretProblem('')).toBeNull()
    expect(secretProblem(' SECabc123 ')).toBeNull()
    expect(secretProblem('SEC abc')).toContain('加签密钥')
    expect(secretProblem('S'.repeat(201))).toContain('加签密钥')
  })

  it('says when the last message went, and why it did not', () => {
    // 不带时区的时刻按这台电脑的本地时间读，写出来的就是它
    expect(sentText({ at: '2026-12-18T21:30:05', kind: 'test', ok: true, error: null })).toBe('12-18 21:30 测试消息已发出')
    expect(sentText({ at: '2026-01-05T08:03:00', kind: 'stop', ok: false, error: '连不上钉钉' }))
      .toBe('01-05 08:03 自动停止的消息没发出去：连不上钉钉')
    expect(sentText({ at: '不是时刻', kind: 'error', ok: true, error: null })).toBe('不是时刻 出错的消息已发出')
  })
})
