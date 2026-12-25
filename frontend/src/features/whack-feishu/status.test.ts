import { describe, expect, it } from 'vitest'
import type { WhackNotifyState, WhackRemoteState } from '../../entities/whack'
import { notifySummary, remoteSteps, remoteSummary } from './status'

const WEBHOOK = 'https://open.feishu.cn/open-apis/bot/v2/hook/0123abcd-4567-89ab-cdef-0123456789ab'

function notify(over: Partial<WhackNotifyState['notify']> = {}, last: WhackNotifyState['last'] = null): WhackNotifyState {
  return { notify: { feishuWebhook: WEBHOOK, feishuSecret: '', onStop: true, onError: true, bossNetThreshold: 0, ...over }, last }
}

function remote(over: Partial<WhackRemoteState['remote']> = {}, link: WhackRemoteState['link']['state'] = 'connected',
  rest: Partial<WhackRemoteState> = {}): WhackRemoteState {
  return {
    remote: { enabled: true, appId: 'cli_app', appSecret: 's3cret', users: [{ id: 'ou_boss', name: '老板' }], ...over },
    link: { state: link, error: link === 'failed' ? '飞书不认这组 App ID 和 App Secret' : null, since: '2026-12-18T22:30:00' },
    pending: null, recent: [], unsent: null, commands: [], ...rest,
  }
}

describe('来财飞书页最上面的两格', () => {
  it('says how the notices stand', () => {
    expect(notifySummary(notify({ feishuWebhook: '' })).label).toBe('没设置')
    expect(notifySummary(notify({ onStop: false, onError: false }))).toMatchObject({ tone: 'warn', label: '地址填了，但不会发' })
    expect(notifySummary(notify())).toEqual({ tone: 'on', label: '开着：自动停止、出错或断开时发到群里', detail: '还没发过。' })
    expect(notifySummary(notify({ onError: false })).label).toBe('开着：自动停止时发到群里')
    expect(notifySummary(notify({ onReply: true })).label).toBe('开着：自动停止、出错或断开、遥控收到指令时发到群里')
    expect(notifySummary(notify({ onStop: false, onError: false, onReply: true })).label).toBe('开着：遥控收到指令时发到群里')
    expect(notifySummary(notify({ onStop: false, onError: false, onReply: false })))
      .toEqual({ tone: 'warn', label: '地址填了，但不会发', detail: '没有设置盈亏提醒，「什么时候发」的开关也都关着。' })
    expect(notifySummary(notify({ onStop: false, onError: false, onReply: true, bossNetThreshold: 100 })).label)
      .toBe('大怪盈亏每 100 次提醒 · 遥控收到指令')
    expect(notifySummary(notify({ onStop: false, onError: false, bossNetThreshold: 100 })).label)
      .toBe('大怪盈亏每 100 次提醒')
    expect(notifySummary(notify({}, { at: '2026-12-18T21:30:00', kind: 'test', ok: true, error: null })).detail)
      .toBe('最近一次：12-18 21:30 测试消息已发出')
    expect(notifySummary(notify({}, { at: '2026-12-18T21:30:00', kind: 'stop', ok: false, error: '关键词不匹配' })))
      .toEqual({ tone: 'bad', label: '最近一次没发出去', detail: '12-18 21:30 自动停止的消息没发出去：关键词不匹配' })
  })

  it('says how the remote control stands', () => {
    expect(remoteSummary(remote({ enabled: false, appId: '', appSecret: '' }, 'off')))
      .toMatchObject({ tone: 'off', label: '没设置' })
    expect(remoteSummary(remote({ enabled: false }, 'off'))).toMatchObject({ tone: 'off', label: '关着' })
    expect(remoteSummary(remote({}, 'connecting'))).toMatchObject({ tone: 'busy', label: '正在连飞书…' })
    expect(remoteSummary(remote({}, 'failed')))
      .toEqual({ tone: 'bad', label: '没连上飞书', detail: '飞书不认这组 App ID 和 App Secret' })
    expect(remoteSummary(remote({ users: [] }))).toMatchObject({ tone: 'warn', label: '连着，但还没有允许任何人' })
    expect(remoteSummary(remote({}, 'connected', { pending: { id: 'ou_wang', name: '小王', at: '2026-12-18T22:31:00' } })))
      .toEqual({ tone: 'warn', label: '有人等着被允许', detail: '「小王」给机器人发了消息。' })
    expect(remoteSummary(remote()))
      .toEqual({ tone: 'on', label: '连着飞书，可以发指令', detail: '12-18 22:30 连上的，允许 1 个人发指令。' })
    // 指令照做了，回话没发出去：提醒一下（有人等着被允许时先说那个）
    const unsent = { at: '2026-12-19T10:05:00', error: '应用没有发消息的权限' }
    expect(remoteSummary(remote({}, 'connected', { unsent })))
      .toEqual({ tone: 'warn', label: '指令收得到，但回话发不出去', detail: '应用没有发消息的权限' })
    expect(remoteSummary(remote({}, 'connected', { unsent, pending: { id: 'ou_wang', name: '', at: '2026-12-18T22:31:00' } })))
      .toEqual({ tone: 'warn', label: '有人等着被允许', detail: '「ou_wang」给机器人发了消息。' })
  })

  it('walks the four steps of setting the remote control up', () => {
    const states = (state: WhackRemoteState) => remoteSteps(state).map(step => step.state)
    expect(remoteSteps(remote())).toHaveLength(4)
    expect(states(remote({ enabled: false, appId: '', appSecret: '' }, 'off'))).toEqual(['now', 'later', 'later', 'later'])
    expect(states(remote({ enabled: false }, 'off'))).toEqual(['done', 'now', 'later', 'later'])
    expect(states(remote({}, 'connecting'))).toEqual(['done', 'done', 'now', 'later'])
    expect(states(remote({}, 'failed'))).toEqual(['done', 'done', 'now', 'later'])
    expect(states(remote({ users: [] }))).toEqual(['done', 'done', 'done', 'now'])
    expect(states(remote())).toEqual(['done', 'done', 'done', 'done'])
  })
})
