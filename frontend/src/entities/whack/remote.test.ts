import { describe, expect, it } from 'vitest'
import {
  appProblem, groupCommands, linkText, remoteStage, remoteUserText, toRemotePatch, toWhackRemoteState,
  toWhackRemoteTry, unsentText, type WhackRemoteState,
} from './remote'

const REMOTE = {
  enabled: true, app_id: 'cli_app', app_secret: 's3cret', users: [{ id: 'ou_boss', name: '老板' }, { id: 'ou_li' }],
}
const LINK = { state: 'connected', error: null, since: '2026-12-18T22:30:00' }
const COMMANDS = [
  { group: '查看', usage: '状态', what: '现在怎么样' },
  { group: '点击', usage: '开始', what: '开始点击' },
  { group: '查看', usage: '帮助', what: '能发哪些指令' },
]

function stateOf(remote: Partial<typeof REMOTE>, link: string): WhackRemoteState {
  const state = toWhackRemoteState({
    ok: true, remote: { ...REMOTE, ...remote }, link: { ...LINK, state: link }, recent: [], commands: [],
  })
  if (!state) throw new Error('这份设置应该读得懂')
  return state
}

describe('飞书机器人的设置', () => {
  it('reads the settings, the link, who waits to be allowed, what was heard and what can be said', () => {
    const state = toWhackRemoteState({
      ok: true, remote: REMOTE, link: LINK, commands: COMMANDS,
      pending: { id: 'ou_wang', name: '小王', at: '2026-12-18T22:31:00' },
      recent: [
        { at: '2026-12-18T22:32:00', name: '老板', text: '开始', reply: '开始点击了。' },
        { at: '2026-12-18T22:31:30', name: '老板', text: '状态', reply: '设备连着，没在点击' },
      ],
    })
    expect(state).toEqual({
      remote: {
        enabled: true, appId: 'cli_app', appSecret: 's3cret',
        users: [{ id: 'ou_boss', name: '老板' }, { id: 'ou_li', name: '' }],
      },
      link: { state: 'connected', error: null, since: '2026-12-18T22:30:00' },
      pending: { id: 'ou_wang', name: '小王', at: '2026-12-18T22:31:00' },
      recent: [
        { at: '2026-12-18T22:32:00', name: '老板', text: '开始', reply: '开始点击了。' },
        { at: '2026-12-18T22:31:30', name: '老板', text: '状态', reply: '设备连着，没在点击' },
      ],
      unsent: null,
      commands: COMMANDS,
      // 通知另外配置的旧后端：状态里没有通知这一块
      notify: null,
      notified: null,
    })
  })

  it('reads the notices with it: what was said to the robot, and how the last one went', () => {
    const notify = { enabled: true, chat: { group: true, by: '老板' }, on_stop: true, on_error: false, boss_net_threshold: 300 }
    const notified = { at: '2026-12-18T21:30:05', kind: 'stop', ok: false, error: '机器人不在那个群里了：把它重新拉进群' }
    const state = toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK, recent: [], commands: [], notify, notified })
    expect(state?.notify).toEqual({
      enabled: true, chat: { group: true, by: '老板' }, onStop: true, onError: false, bossNetThreshold: 300,
    })
    expect(state?.notified).toEqual(notified)
    // 还没定会话、还没发过
    const fresh = toWhackRemoteState({
      ok: true, remote: REMOTE, link: LINK, notify: { ...notify, chat: null }, notified: null,
    })
    expect([fresh?.notify?.chat, fresh?.notified]).toEqual([null, null])
    // 读不懂的通知：当没有，机器人的设置照样能用
    const odd = toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK, notify: { enabled: 'yes' }, notified: { kind: 'later' } })
    expect([odd?.notify, odd?.notified]).toEqual([null, null])
    expect(odd?.remote.users).toHaveLength(2)
  })

  it('reads an answer that could not be sent, and puts it into words', () => {
    const unsent = { at: '2026-12-19T10:05:00', error: '应用没有发消息的权限' }
    const state = toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK, recent: [], commands: [], unsent })
    expect(state?.unsent).toEqual(unsent)
    expect(unsentText(unsent)).toBe('12-19 10:05 有一句回话没发出去（指令照做了，只是飞书里看不到回答）：应用没有发消息的权限')
    expect(toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK, unsent: { at: '2026-12-19T10:05:00' } })?.unsent)
      .toEqual({ at: '2026-12-19T10:05:00', error: '没有说明原因' })
    // 读不懂：当没有，设置照样能用
    expect(toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK, unsent: 'x' })?.unsent).toBeNull()
    expect(toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK, unsent: null })?.unsent).toBeNull()
  })

  it('does without what only explains, not without the settings', () => {
    const state = toWhackRemoteState({
      ok: true, remote: REMOTE, link: LINK, pending: { name: '没有 id' }, recent: 'x',
      // 读得懂的留下：没写怎么写的那一条不要，没写类的归到「其他」
      commands: [{ group: '查看', what: '没有写法' }, { usage: '截图' }, 7],
    })
    expect(state?.remote.users).toHaveLength(2)
    expect([state?.pending, state?.recent]).toEqual([null, []])
    expect(state?.commands).toEqual([{ group: '其他', usage: '截图', what: '' }])
    expect(toWhackRemoteState({ ok: true, remote: REMOTE, link: LINK })?.commands).toEqual([])
  })

  it('refuses a body whose settings cannot be trusted', () => {
    for (const body of [
      null, {}, { remote: REMOTE }, { remote: REMOTE, link: { state: 'sleeping', since: '' } },
      { remote: { ...REMOTE, enabled: 'yes' }, link: LINK }, { remote: { ...REMOTE, users: 'all' }, link: LINK },
      // 名单里有一个读不懂：整份不认，免得页面上少显示了能下指令的人
      { remote: { ...REMOTE, users: [{ id: 'ou_boss' }, { name: '没有 id' }] }, link: LINK },
    ]) {
      expect(toWhackRemoteState(body)).toBeNull()
    }
  })

  it('sends only what changed, trimmed', () => {
    expect(toRemotePatch({})).toEqual({})
    expect(toRemotePatch({ appId: ' cli_app ', appSecret: 's3cret\n' }))
      .toEqual({ app_id: 'cli_app', app_secret: 's3cret' })
    expect(toRemotePatch({ enabled: false, users: [{ id: 'ou_boss', name: '老板' }] }))
      .toEqual({ enabled: false, users: [{ id: 'ou_boss', name: '老板' }] })
    expect(toRemotePatch({ users: [] })).toEqual({ users: [] })
  })

  it('says what is wrong with the credentials typed', () => {
    expect(appProblem('', 'App ID')).toBeNull()
    expect(appProblem(' cli_app ', 'App ID')).toBeNull()
    expect(appProblem('cli app', 'App ID')).toBe('App ID 是一串字母和数字，中间没有空格')
    expect(appProblem('s'.repeat(201), 'App Secret')).toBe('App Secret 是一串字母和数字，中间没有空格')
  })

  it('puts the link and a person into words', () => {
    expect(linkText({ state: 'off', error: null, since: '' })).toBe('没开：不连飞书，不收指令，也不发通知')
    expect(linkText({ state: 'connecting', error: null, since: '' })).toBe('正在连飞书…')
    expect(linkText({ state: 'connected', error: null, since: '2026-12-18T22:30:00' }))
      .toBe('连着飞书，可以发指令了（12-18 22:30 起）')
    expect(linkText({ state: 'failed', error: '飞书不认这组 App ID 和 App Secret', since: '' }))
      .toBe('没连上：飞书不认这组 App ID 和 App Secret')
    expect(linkText({ state: 'failed', error: null, since: '' })).toBe('没连上：没有说明原因')
    expect(remoteUserText({ id: 'ou_boss', name: '老板' })).toBe('老板（ou_boss）')
    expect(remoteUserText({ id: 'ou_li', name: '' })).toBe('ou_li')
  })

  it('reads what a sentence would do', () => {
    expect(toWhackRemoteTry({ ok: true, understood: true, meaning: '开始点击' }))
      .toEqual({ understood: true, meaning: '开始点击' })
    expect(toWhackRemoteTry({ ok: true, understood: false, meaning: '没看懂这一句' }))
      .toEqual({ understood: false, meaning: '没看懂这一句' })
    for (const body of [null, {}, { understood: 'yes', meaning: '' }, { understood: true }]) {
      expect(toWhackRemoteTry(body)).toBeNull()
    }
  })

  it('sorts the commands into their kinds, in the order they came', () => {
    expect(groupCommands(COMMANDS)).toEqual([
      { group: '查看', commands: [COMMANDS[0], COMMANDS[2]] },
      { group: '点击', commands: [COMMANDS[1]] },
    ])
    expect(groupCommands([])).toEqual([])
  })

  it('knows how far the setting up has come', () => {
    expect(remoteStage(stateOf({ enabled: false, app_id: '', app_secret: '' }, 'off'))).toBe(0)
    expect(remoteStage(stateOf({ enabled: false, app_secret: '' }, 'off'))).toBe(0)
    expect(remoteStage(stateOf({ enabled: false }, 'off'))).toBe(1)
    expect(remoteStage(stateOf({}, 'connecting'))).toBe(2)
    expect(remoteStage(stateOf({}, 'failed'))).toBe(2)
    expect(remoteStage(stateOf({ users: [] }, 'connected'))).toBe(3)
    expect(remoteStage(stateOf({}, 'connected'))).toBe(4)
  })
})
