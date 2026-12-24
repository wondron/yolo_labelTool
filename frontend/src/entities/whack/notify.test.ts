import { describe, expect, it } from 'vitest'
import {
  notifyChatText, notifyWantsNothing, sentText, toWhackNotify, toWhackNotifySent, type WhackNotify,
} from './notify'

const NOTIFY = { enabled: true, chat: { group: false, by: '老板' }, on_stop: true, on_error: false, boss_net_threshold: 300 }

describe('通知的设置', () => {
  it('reads the settings said to the robot', () => {
    expect(toWhackNotify(NOTIFY)).toEqual({
      enabled: true, chat: { group: false, by: '老板' }, onStop: true, onError: false, bossNetThreshold: 300,
    })
    // 关着、还没定发到哪个会话，也都是设置
    expect(toWhackNotify({ ...NOTIFY, enabled: false, chat: null, boss_net_threshold: 0 })).toEqual({
      enabled: false, chat: null, onStop: true, onError: false, bossNetThreshold: 0,
    })
    expect(toWhackNotify({ ...NOTIFY, chat: undefined })?.chat).toBeNull()
    // 不知道是谁定的：名字空着
    expect(toWhackNotify({ ...NOTIFY, chat: { group: true } })?.chat).toEqual({ group: true, by: '' })
  })

  it('refuses settings that are not whole', () => {
    // 通知另外配置的旧后端：机器人的状态里没有这一块
    expect(toWhackNotify(undefined)).toBeNull()
    expect(toWhackNotify(null)).toBeNull()
    expect(toWhackNotify({})).toBeNull()
    // 那一版的设置（填 Webhook 地址的）也不是这一版的
    expect(toWhackNotify({ feishu_webhook: '', feishu_secret: '', on_stop: true, on_error: true, boss_net_threshold: 0 }))
      .toBeNull()
    expect(toWhackNotify({ ...NOTIFY, enabled: 'yes' })).toBeNull()
    expect(toWhackNotify({ ...NOTIFY, on_stop: 1 })).toBeNull()
    expect(toWhackNotify({ ...NOTIFY, on_error: undefined })).toBeNull()
    for (const value of [true, -1, 0.1, '100', 1_000_001, undefined]) {
      expect(toWhackNotify({ ...NOTIFY, boss_net_threshold: value })).toBeNull()
    }
    // 会话写了却读不懂：整份不认，免得页面上说「还没定」而其实在往别处发
    expect(toWhackNotify({ ...NOTIFY, chat: 'oc_chat' })).toBeNull()
    expect(toWhackNotify({ ...NOTIFY, chat: { by: '老板' } })).toBeNull()
  })

  it('reads how the last notice went', () => {
    expect(toWhackNotifySent({ at: '2026-12-18T21:30:05-07:00', kind: 'stop', ok: false, error: '连不上飞书' }))
      .toEqual({ at: '2026-12-18T21:30:05-07:00', kind: 'stop', ok: false, error: '连不上飞书' })
    expect(toWhackNotifySent({ at: '2026-12-18T21:30:05-07:00', kind: 'test', ok: true }))
      .toEqual({ at: '2026-12-18T21:30:05-07:00', kind: 'test', ok: true, error: null })
    // 发出去了就没有原因；没发出去又没说原因的，照实说没说
    expect(toWhackNotifySent({ at: '2026-12-18T21:30:05', kind: 'boss_net', ok: true, error: '多余的' })?.error).toBeNull()
    expect(toWhackNotifySent({ at: '2026-12-18T21:30:05', kind: 'error', ok: false })?.error).toBe('没有说明原因')
    for (const value of [
      null, {}, 'x', { at: '2026-12-18T21:30:05', kind: 'later', ok: true }, { at: '', kind: 'test', ok: true },
      { at: '2026-12-18T21:30:05', kind: 'test' },
    ]) {
      expect(toWhackNotifySent(value)).toBeNull()
    }
  })

  it('puts the chat the notices go to into words, as the robot does', () => {
    expect(notifyChatText({ group: false, by: '老板' })).toBe('和「老板」的单聊')
    expect(notifyChatText({ group: true, by: '老板' })).toBe('「老板」定的一个群')
    expect(notifyChatText({ group: false, by: '' })).toBe('和机器人的单聊')
    expect(notifyChatText({ group: true, by: '' })).toBe('一个群')
  })

  it('knows when nothing at all would be told', () => {
    const notify: WhackNotify = { enabled: true, chat: null, onStop: false, onError: false, bossNetThreshold: 0 }
    expect(notifyWantsNothing(notify)).toBe(true)
    expect(notifyWantsNothing({ ...notify, onStop: true })).toBe(false)
    expect(notifyWantsNothing({ ...notify, onError: true })).toBe(false)
    expect(notifyWantsNothing({ ...notify, bossNetThreshold: 100 })).toBe(false)
  })

  it('says when the last message went, and why it did not', () => {
    // 不带时区的时刻按这台电脑的本地时间读，写出来的就是它
    expect(sentText({ at: '2026-12-18T21:30:05', kind: 'test', ok: true, error: null })).toBe('12-18 21:30 测试消息已发出')
    expect(sentText({ at: '2026-12-18T21:30:05', kind: 'boss_net', ok: true, error: null })).toBe('12-18 21:30 大怪盈亏提醒已发出')
    expect(sentText({ at: '2026-01-05T08:03:00', kind: 'stop', ok: false, error: '连不上飞书' }))
      .toBe('01-05 08:03 自动停止的消息没发出去：连不上飞书')
    expect(sentText({ at: '不是时刻', kind: 'error', ok: true, error: null })).toBe('不是时刻 出错的消息已发出')
  })
})
