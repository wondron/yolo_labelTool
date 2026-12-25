import { describe, expect, it } from 'vitest'
import {
  FEISHU_WEBHOOK_PREFIX, repliesInGroup, secretProblem, sentText, toNotifyPatch, toWhackNotifyState, webhookProblem,
} from './notify'

const WEBHOOK = `${FEISHU_WEBHOOK_PREFIX}0123abcd-4567-89ab-cdef-0123456789ab`
const NOTIFY = { feishu_webhook: WEBHOOK, feishu_secret: 'k3yabc', on_stop: true, on_error: false, boss_net_threshold: 0 }

describe('通知的设置', () => {
  it('reads the settings and the last message sent', () => {
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY, last: null })).toEqual({
      notify: { feishuWebhook: WEBHOOK, feishuSecret: 'k3yabc', onStop: true, onError: false, bossNetThreshold: 0 },
      last: null,
    })
    const sent = toWhackNotifyState({
      ok: true, notify: { ...NOTIFY, feishu_webhook: '', feishu_secret: '' },
      last: { at: '2026-12-18T21:30:05-07:00', kind: 'stop', ok: false, error: '连不上飞书' },
    })
    // 空的地址也是一种设置：不发
    expect(sent?.notify.feishuWebhook).toBe('')
    expect(sent?.last).toEqual({ at: '2026-12-18T21:30:05-07:00', kind: 'stop', ok: false, error: '连不上飞书' })
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY, last: { at: '2026-12-18T21:30:05-07:00', kind: 'test', ok: true } })
      ?.last).toEqual({ at: '2026-12-18T21:30:05-07:00', kind: 'test', ok: true, error: null })
  })

  it('reads the threshold, identifies a boss alert and can turn it off', () => {
    expect(toWhackNotifyState({ notify: { ...NOTIFY, boss_net_threshold: undefined } })?.notify)
      .toMatchObject({ onStop: true, bossNetThreshold: undefined })
    const state = toWhackNotifyState({
      notify: { ...NOTIFY, boss_net_threshold: 100 },
      last: { at: '2026-12-18T21:30:05', kind: 'boss_net', ok: true },
    })
    expect(state?.notify.bossNetThreshold).toBe(100)
    expect(state?.last && sentText(state.last)).toBe('12-18 21:30 大怪盈亏提醒已发出')
    expect(toNotifyPatch({ bossNetThreshold: 0 })).toEqual({ boss_net_threshold: 0 })
    for (const value of [true, -1, 0.1, '100', 1_000_001]) {
      expect(toWhackNotifyState({ notify: { ...NOTIFY, boss_net_threshold: value } })).toBeNull()
    }
  })

  it('reads whether the answers of the remote control go to the group, which an older backend does not have', () => {
    const state = toWhackNotifyState({
      notify: { ...NOTIFY, on_reply: true }, last: { at: '2026-12-25T10:05:00', kind: 'reply', ok: true },
    })
    expect(state?.notify.onReply).toBe(true)
    expect(state?.last && sentText(state.last)).toBe('12-25 10:05 遥控的回话已发出')
    expect(state && repliesInGroup(state.notify)).toBe(true)
    expect(toWhackNotifyState({ notify: { ...NOTIFY, on_reply: false } })?.notify.onReply).toBe(false)
    // 旧后端：没有这一项，回话都回在消息下面
    const older = toWhackNotifyState({ notify: NOTIFY })
    expect(older?.notify.onReply).toBeUndefined()
    expect(older && repliesInGroup(older.notify)).toBe(false)
    // 地址空着：开着也发不到群里
    expect(repliesInGroup({ feishuWebhook: '', feishuSecret: '', onStop: true, onError: true, onReply: true })).toBe(false)
    expect(toWhackNotifyState({ notify: { ...NOTIFY, on_reply: 'yes' } })).toBeNull()
    expect(toNotifyPatch({ onReply: false })).toEqual({ on_reply: false })
  })

  it('does without the last message when it cannot be read, not without the settings', () => {
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY })?.last).toBeNull()
    expect(toWhackNotifyState({ ok: true, notify: NOTIFY, last: { kind: 'later' } })?.last).toBeNull()
  })

  it('refuses settings that are not whole', () => {
    expect(toWhackNotifyState(null)).toBeNull()
    expect(toWhackNotifyState({ ok: true })).toBeNull()
    expect(toWhackNotifyState({ ok: true, notify: { ...NOTIFY, on_stop: 'yes' } })).toBeNull()
    expect(toWhackNotifyState({ ok: true, notify: { ...NOTIFY, feishu_webhook: null } })).toBeNull()
  })

  it('sends only what is changed, without the blanks around it', () => {
    expect(toNotifyPatch({})).toEqual({})
    expect(toNotifyPatch({ feishuWebhook: ` ${WEBHOOK}\n`, onError: true }))
      .toEqual({ feishu_webhook: WEBHOOK, on_error: true })
    expect(toNotifyPatch({ feishuWebhook: '', feishuSecret: ' k3yabc ', onStop: false }))
      .toEqual({ feishu_webhook: '', feishu_secret: 'k3yabc', on_stop: false })
  })

  it('takes only a robot webhook of Feishu, or none', () => {
    expect(webhookProblem('')).toBeNull()
    expect(webhookProblem(`  ${WEBHOOK} `)).toBeNull()
    expect(webhookProblem('https://example.com/hook')).toContain(FEISHU_WEBHOOK_PREFIX)
    expect(webhookProblem(WEBHOOK.replace('https://', 'http://'))).toContain(FEISHU_WEBHOOK_PREFIX)
    expect(webhookProblem(FEISHU_WEBHOOK_PREFIX)).toContain('整条复制')
    expect(webhookProblem(`${WEBHOOK}?x=1`)).toContain('不带别的东西')
    expect(webhookProblem(`${WEBHOOK}/more`)).toContain('不带别的东西')
  })

  it('takes a secret without blanks in it, or none', () => {
    expect(secretProblem('')).toBeNull()
    expect(secretProblem(' k3yabc123 ')).toBeNull()
    expect(secretProblem('k3y abc')).toContain('签名密钥')
    expect(secretProblem('S'.repeat(201))).toContain('签名密钥')
  })

  it('says when the last message went, and why it did not', () => {
    // 不带时区的时刻按这台电脑的本地时间读，写出来的就是它
    expect(sentText({ at: '2026-12-18T21:30:05', kind: 'test', ok: true, error: null })).toBe('12-18 21:30 测试消息已发出')
    expect(sentText({ at: '2026-01-05T08:03:00', kind: 'stop', ok: false, error: '连不上飞书' }))
      .toBe('01-05 08:03 自动停止的消息没发出去：连不上飞书')
    expect(sentText({ at: '不是时刻', kind: 'error', ok: true, error: null })).toBe('不是时刻 出错的消息已发出')
  })
})
