import { describe, expect, it } from 'vitest'
import {
  clientProblem, groupCommands, linkText, remoteStage, remoteUserText, toRemotePatch, toWhackRemoteState,
  toWhackRemoteTry, type WhackRemoteState,
} from './remote'

const REMOTE = {
  enabled: true, client_id: 'dingapp', client_secret: 's3cret', users: [{ id: 'manager42', name: '老板' }, { id: 'staff7' }],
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

describe('钉钉遥控的设置', () => {
  it('reads the settings, the link, who waits to be allowed, what was heard and what can be said', () => {
    const state = toWhackRemoteState({
      ok: true, remote: REMOTE, link: LINK, commands: COMMANDS,
      pending: { id: 'staff9', name: '小王', at: '2026-12-18T22:31:00' },
      recent: [
        { at: '2026-12-18T22:32:00', name: '老板', text: '开始', reply: '开始点击了。' },
        { at: '2026-12-18T22:31:30', name: '老板', text: '状态', reply: '设备连着，没在点击' },
      ],
    })
    expect(state).toEqual({
      remote: {
        enabled: true, clientId: 'dingapp', clientSecret: 's3cret',
        users: [{ id: 'manager42', name: '老板' }, { id: 'staff7', name: '' }],
      },
      link: { state: 'connected', error: null, since: '2026-12-18T22:30:00' },
      pending: { id: 'staff9', name: '小王', at: '2026-12-18T22:31:00' },
      recent: [
        { at: '2026-12-18T22:32:00', name: '老板', text: '开始', reply: '开始点击了。' },
        { at: '2026-12-18T22:31:30', name: '老板', text: '状态', reply: '设备连着，没在点击' },
      ],
      commands: COMMANDS,
    })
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
      { remote: { ...REMOTE, users: [{ id: 'manager42' }, { name: '没有 id' }] }, link: LINK },
    ]) {
      expect(toWhackRemoteState(body)).toBeNull()
    }
  })

  it('sends only what changed, trimmed', () => {
    expect(toRemotePatch({})).toEqual({})
    expect(toRemotePatch({ clientId: ' dingapp ', clientSecret: 's3cret\n' }))
      .toEqual({ client_id: 'dingapp', client_secret: 's3cret' })
    expect(toRemotePatch({ enabled: false, users: [{ id: 'manager42', name: '老板' }] }))
      .toEqual({ enabled: false, users: [{ id: 'manager42', name: '老板' }] })
    expect(toRemotePatch({ users: [] })).toEqual({ users: [] })
  })

  it('says what is wrong with the credentials typed', () => {
    expect(clientProblem('', 'Client ID')).toBeNull()
    expect(clientProblem(' dingapp ', 'Client ID')).toBeNull()
    expect(clientProblem('ding app', 'Client ID')).toBe('Client ID 是一串字母和数字，中间没有空格')
    expect(clientProblem('s'.repeat(201), 'Client Secret')).toBe('Client Secret 是一串字母和数字，中间没有空格')
  })

  it('puts the link and a person into words', () => {
    expect(linkText({ state: 'off', error: null, since: '' })).toBe('没开：不连钉钉，不收指令')
    expect(linkText({ state: 'connecting', error: null, since: '' })).toBe('正在连钉钉…')
    expect(linkText({ state: 'connected', error: null, since: '2026-12-18T22:30:00' }))
      .toBe('连着钉钉，可以发指令了（12-18 22:30 起）')
    expect(linkText({ state: 'failed', error: '钉钉不认这组 Client ID 和 Client Secret', since: '' }))
      .toBe('没连上：钉钉不认这组 Client ID 和 Client Secret')
    expect(linkText({ state: 'failed', error: null, since: '' })).toBe('没连上：没有说明原因')
    expect(remoteUserText({ id: 'manager42', name: '老板' })).toBe('老板（manager42）')
    expect(remoteUserText({ id: 'staff7', name: '' })).toBe('staff7')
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
    expect(remoteStage(stateOf({ enabled: false, client_id: '', client_secret: '' }, 'off'))).toBe(0)
    expect(remoteStage(stateOf({ enabled: false, client_secret: '' }, 'off'))).toBe(0)
    expect(remoteStage(stateOf({ enabled: false }, 'off'))).toBe(1)
    expect(remoteStage(stateOf({}, 'connecting'))).toBe(2)
    expect(remoteStage(stateOf({}, 'failed'))).toBe(2)
    expect(remoteStage(stateOf({ users: [] }, 'connected'))).toBe(3)
    expect(remoteStage(stateOf({}, 'connected'))).toBe(4)
  })
})
