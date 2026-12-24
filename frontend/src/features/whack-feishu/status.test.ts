import { describe, expect, it } from 'vitest'
import type { WhackNotify, WhackRemoteState } from '../../entities/whack'
import { notifySummary, remoteSteps, remoteSummary, sentKey } from './status'

const NOTIFY: WhackNotify = {
  enabled: true, chat: { group: false, by: '老板' }, onStop: true, onError: true, bossNetThreshold: 0,
}

function remote(over: Partial<WhackRemoteState['remote']> = {}, link: WhackRemoteState['link']['state'] = 'connected',
  rest: Partial<WhackRemoteState> = {}): WhackRemoteState {
  return {
    remote: { enabled: true, appId: 'cli_app', appSecret: 's3cret', users: [{ id: 'ou_boss', name: '老板' }], ...over },
    link: { state: link, error: link === 'failed' ? '飞书不认这组 App ID 和 App Secret' : null, since: '2026-12-18T22:30:00' },
    pending: null, recent: [], unsent: null, commands: [], notify: NOTIFY, notified: null, ...rest,
  }
}

/** 机器人开着、连着时的通知：设置改几项，最近一次发得怎么样。 */
function notices(over: Partial<WhackNotify> = {}, notified: WhackRemoteState['notified'] = null): WhackRemoteState {
  return remote({}, 'connected', { notify: { ...NOTIFY, ...over }, notified })
}

describe('来财飞书页两张卡片右上角的状态', () => {
  it('says how the notices stand', () => {
    expect(notifySummary(notices())).toEqual({ tone: 'on', label: '开着：发到单聊', detail: '还没发过。' })
    expect(notifySummary(notices({ chat: { group: true, by: '' } })).label).toBe('开着：发到群里')
    expect(notifySummary(notices({}, { at: '2026-12-18T21:30:00', kind: 'test', ok: true, error: null })).detail)
      .toBe('最近一次：12-18 21:30 测试消息已发出')
    expect(notifySummary(notices({}, { at: '2026-12-18T21:30:00', kind: 'stop', ok: false, error: '机器人不在那个群里了' })))
      .toEqual({ tone: 'bad', label: '最近一次没发出去', detail: '12-18 21:30 自动停止的消息没发出去：机器人不在那个群里了' })
  })

  it('says what is missing before anything would be told, the first thing first', () => {
    // 通知另外配置的旧后端
    expect(notifySummary(remote({}, 'connected', { notify: null }))).toMatchObject({ tone: 'warn', label: '没读到' })
    // 通知由机器人发：机器人没设置、没打开，说的是它
    expect(notifySummary(remote({ enabled: false, appId: '', appSecret: '' }, 'off'))).toMatchObject({ tone: 'off', label: '机器人没开' })
    expect(notifySummary(remote({ enabled: false }, 'off'))).toMatchObject({ tone: 'off', label: '机器人没开' })
    expect(notifySummary(remote({ enabled: false }, 'off', { notify: { ...NOTIFY, enabled: false } })).label).toBe('机器人没开')
    expect(notifySummary(notices({ enabled: false }))).toMatchObject({ tone: 'off', label: '关着' })
    expect(notifySummary(notices({ enabled: false, chat: null })).label).toBe('关着')
    expect(notifySummary(notices({ chat: null }))).toMatchObject({ tone: 'warn', label: '还没定发到哪里' })
    expect(notifySummary(notices({ onStop: false, onError: false }))).toMatchObject({ tone: 'warn', label: '开着，但哪种都不发' })
    // 只开着盈亏提醒也算有得发
    expect(notifySummary(notices({ onStop: false, onError: false, bossNetThreshold: 100 })).tone).toBe('on')
    // 机器人开着、还没连上飞书：消息照样会去发，不说它没开
    expect(notifySummary(remote({}, 'failed')).tone).toBe('on')
    // 最近一次没发出去，不盖过「现在根本不会发」
    const failed = { at: '2026-12-18T21:30:00', kind: 'stop' as const, ok: false, error: '连不上飞书' }
    expect(notifySummary(notices({ enabled: false }, failed)).label).toBe('关着')
    expect(notifySummary(notices({ chat: null }, failed)).label).toBe('还没定发到哪里')
  })

  it('tells one notice sent from another', () => {
    const sent = { at: '2026-12-18T21:30:05+08:00', kind: 'test' as const, ok: true, error: null }
    expect(sentKey(null)).toBe('')
    expect(sentKey(sent)).toBe(sentKey({ ...sent }))
    // 晚一秒的、另一种的、没发出去的，都是另一次
    expect(sentKey({ ...sent, at: '2026-12-18T21:30:06+08:00' })).not.toBe(sentKey(sent))
    expect(sentKey({ ...sent, kind: 'stop' })).not.toBe(sentKey(sent))
    expect(sentKey({ ...sent, ok: false, error: '连不上飞书' })).not.toBe(sentKey(sent))
    expect(sentKey(sent)).not.toBe(sentKey(null))
  })

  it('says how the robot stands', () => {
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

  it('walks the four steps of setting the robot up', () => {
    const states = (state: WhackRemoteState) => remoteSteps(state).map(step => step.state)
    expect(remoteSteps(remote())).toHaveLength(4)
    expect(remoteSteps(remote())[1].title).toBe('打开机器人')
    expect(states(remote({ enabled: false, appId: '', appSecret: '' }, 'off'))).toEqual(['now', 'later', 'later', 'later'])
    expect(states(remote({ enabled: false }, 'off'))).toEqual(['done', 'now', 'later', 'later'])
    expect(states(remote({}, 'connecting'))).toEqual(['done', 'done', 'now', 'later'])
    expect(states(remote({}, 'failed'))).toEqual(['done', 'done', 'now', 'later'])
    expect(states(remote({ users: [] }))).toEqual(['done', 'done', 'done', 'now'])
    expect(states(remote())).toEqual(['done', 'done', 'done', 'done'])
  })
})
