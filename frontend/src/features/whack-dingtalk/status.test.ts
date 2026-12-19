import { describe, expect, it } from 'vitest'
import type { WhackNotifyState, WhackRemoteState } from '../../entities/whack'
import { notifySummary, remoteSteps, remoteSummary } from './status'

const WEBHOOK = 'https://oapi.dingtalk.com/robot/send?access_token=0123456789abcdef'

function notify(over: Partial<WhackNotifyState['notify']> = {}, last: WhackNotifyState['last'] = null): WhackNotifyState {
  return { notify: { dingtalkWebhook: WEBHOOK, dingtalkSecret: '', onStop: true, onError: true, ...over }, last }
}

function remote(over: Partial<WhackRemoteState['remote']> = {}, link: WhackRemoteState['link']['state'] = 'connected',
  rest: Partial<WhackRemoteState> = {}): WhackRemoteState {
  return {
    remote: { enabled: true, clientId: 'dingapp', clientSecret: 's3cret', users: [{ id: 'manager42', name: '老板' }], ...over },
    link: { state: link, error: link === 'failed' ? '钉钉不认这组 Client ID 和 Client Secret' : null, since: '2026-12-18T22:30:00' },
    pending: null, recent: [], commands: [], ...rest,
  }
}

describe('打地鼠钉钉页最上面的两格', () => {
  it('says how the notices stand', () => {
    expect(notifySummary(notify({ dingtalkWebhook: '' })).label).toBe('没设置')
    expect(notifySummary(notify({ onStop: false, onError: false }))).toMatchObject({ tone: 'warn', label: '地址填了，但不会发' })
    expect(notifySummary(notify())).toEqual({ tone: 'on', label: '开着：自动停止、出错或断开时发到群里', detail: '还没发过。' })
    expect(notifySummary(notify({ onError: false })).label).toBe('开着：自动停止时发到群里')
    expect(notifySummary(notify({}, { at: '2026-12-18T21:30:00', kind: 'test', ok: true, error: null })).detail)
      .toBe('最近一次：12-18 21:30 测试消息已发出')
    expect(notifySummary(notify({}, { at: '2026-12-18T21:30:00', kind: 'stop', ok: false, error: '关键词不匹配' })))
      .toEqual({ tone: 'bad', label: '最近一次没发出去', detail: '12-18 21:30 自动停止的消息没发出去：关键词不匹配' })
  })

  it('says how the remote control stands', () => {
    expect(remoteSummary(remote({ enabled: false, clientId: '', clientSecret: '' }, 'off')))
      .toMatchObject({ tone: 'off', label: '没设置' })
    expect(remoteSummary(remote({ enabled: false }, 'off'))).toMatchObject({ tone: 'off', label: '关着' })
    expect(remoteSummary(remote({}, 'connecting'))).toMatchObject({ tone: 'busy', label: '正在连钉钉…' })
    expect(remoteSummary(remote({}, 'failed')))
      .toEqual({ tone: 'bad', label: '没连上钉钉', detail: '钉钉不认这组 Client ID 和 Client Secret' })
    expect(remoteSummary(remote({ users: [] }))).toMatchObject({ tone: 'warn', label: '连着，但还没有允许任何人' })
    expect(remoteSummary(remote({}, 'connected', { pending: { id: 'staff9', name: '小王', at: '2026-12-18T22:31:00' } })))
      .toEqual({ tone: 'warn', label: '有人等着被允许', detail: '「小王」给机器人发了消息。' })
    expect(remoteSummary(remote()))
      .toEqual({ tone: 'on', label: '连着钉钉，可以发指令', detail: '12-18 22:30 连上的，允许 1 个人发指令。' })
  })

  it('walks the four steps of setting the remote control up', () => {
    const states = (state: WhackRemoteState) => remoteSteps(state).map(step => step.state)
    expect(remoteSteps(remote())).toHaveLength(4)
    expect(states(remote({ enabled: false, clientId: '', clientSecret: '' }, 'off'))).toEqual(['now', 'later', 'later', 'later'])
    expect(states(remote({ enabled: false }, 'off'))).toEqual(['done', 'now', 'later', 'later'])
    expect(states(remote({}, 'connecting'))).toEqual(['done', 'done', 'now', 'later'])
    expect(states(remote({}, 'failed'))).toEqual(['done', 'done', 'now', 'later'])
    expect(states(remote({ users: [] }))).toEqual(['done', 'done', 'done', 'now'])
    expect(states(remote())).toEqual(['done', 'done', 'done', 'done'])
  })
})
