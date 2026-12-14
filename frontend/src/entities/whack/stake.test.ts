import { describe, expect, it } from 'vitest'
import type { WhackStakeLogWire, WhackStakeWire } from '../../shared/api'
import {
  asGameStake, stakeChangeBlocked, stakeChangingText, stakeInPlay, stakeLogText, stakeSummary, stakeText, stakeToTry,
  tableText, toStake, toStakeBody, type WhackStake,
} from './stake'

const LOG: WhackStakeLogWire = {
  target: 1000, origin: 'auto', method: 'arrows', fell_back: false, status: 'done', error: null,
  started_at: '2026-12-09T02:40:11+08:00', elapsed_s: 0.62, taps: 1, before: 100, after: 1000,
}

function wire(patch: Partial<WhackStakeWire> = {}): WhackStakeWire {
  return {
    ready: true, auto: true, stakes: [100, 1000, 10000, 50000, 100000, 200000], panel: true, layout_width: 1280,
    layout_height: 800, fits: true, current: 100, sure: true, seen: true, wanted: 100, why: 'quiet', taps: 'all',
    others: 0, seats: [null, null], balance: 2_350_000, changing: null, error: null, changes: 0, log: [],
    ...patch,
  }
}

function stake(patch: Partial<WhackStakeWire> = {}): WhackStake {
  return toStake(wire(patch))!
}

/** Connected and tapping, unless said otherwise. */
function summary(patch: Partial<WhackStakeWire> = {}, { connected = true, tapping = true } = {}) {
  return stakeSummary(stake(patch), connected, tapping)
}

describe('the stake as the backend sends it', () => {
  it('is mapped', () => {
    const mapped = stake({
      current: 1000, wanted: 1000, why: 'boss', taps: 'bosses', others: 1, seats: [50000, null], changes: 2,
      changing: { target: 100, origin: 'restore', method: 'panel', status: 'running', taps: 2, elapsed_s: 1.3, cancelling: false },
      log: [LOG, { ...LOG, status: 'failed', error: '读不出倍率', fell_back: true, after: null }],
    })
    expect(mapped).toMatchObject({
      ready: true, auto: true, panel: true, layoutWidth: 1280, layoutHeight: 800, fits: true, current: 1000, sure: true,
      seen: true, wanted: 1000, why: 'boss', taps: 'bosses', others: 1, seats: [50000, null], balance: 2_350_000,
      error: null, changes: 2,
    })
    expect(mapped.changing).toEqual({
      target: 100, origin: 'restore', method: 'panel', status: 'running', taps: 2, elapsedS: 1.3, cancelling: false,
    })
    expect(mapped.log.map(entry => [entry.status, entry.fellBack, entry.before, entry.after, entry.error])).toEqual([
      ['done', false, 100, 1000, null], ['failed', true, 100, null, '读不出倍率'],
    ])
  })

  it('is mapped while nothing is connected', () => {
    const idle = stake({
      fits: null, current: null, sure: false, seen: false, wanted: null, why: 'idle', taps: null, others: null, seats: [],
      balance: null,
    })
    expect([idle.fits, idle.current, idle.wanted, idle.taps, idle.others, idle.balance]).toEqual([null, null, null, null, null, null])
  })

  it('is rejected when it is not the contract', () => {
    expect(toStake(null)).toBeNull()
    expect(toStake({ ...wire(), ready: 'yes' })).toBeNull()
    expect(toStake({ ...wire(), why: 'bored' })).toBeNull()
    expect(toStake({ ...wire(), stakes: [100, '1000'] })).toBeNull()
    expect(toStake({ ...wire(), seats: [0] })).toBeNull()
    expect(toStake({ ...wire(), log: [{ ...LOG, origin: 'me' }] })).toBeNull()
    expect(toStake({ ...wire(), changing: { target: 1000 } })).toBeNull()
    expect(toStake({ ...wire(), layout_width: -1 })).toBeNull()
  })

  it('tells the stakes the game has', () => {
    expect([100, 1000, 10000, 50000, 100000, 200000].map(asGameStake)).toEqual([100, 1000, 10000, 50000, 100000, 200000])
    expect([0, 500, 2000, '100', null, 300000].map(asGameStake)).toEqual([null, null, null, null, null, null])
  })

  it('writes the order to change it', () => {
    expect(toStakeBody(1000, null)).toEqual({ stake: 1000 })
    expect(toStakeBody(100, 'panel')).toEqual({ stake: 100, method: 'panel' })
  })
})

describe('what the page says about the stake', () => {
  it('writes amounts with their thousands apart', () => {
    expect([stakeText(100), stakeText(1000), stakeText(200000), stakeText(2_350_000)])
      .toEqual(['100', '1,000', '200,000', '2,350,000'])
  })

  it('goes by the stake only while it is sure', () => {
    expect(stakeInPlay(stake({ current: 1000 }))).toBe(1000)
    expect(stakeInPlay(stake({ current: 1000, sure: false }))).toBeNull()
    expect(stakeInPlay(stake({ current: null, sure: false }))).toBeNull()
  })

  it('says who else is at the table', () => {
    expect(tableText(stake({ others: null }))).toBe('还不确定')
    expect(tableText(stake({ others: 0 }))).toBe('只有自己')
    expect(tableText(stake({ others: 1, seats: [null, 50000] }))).toBe('另有 1 人（倍率 50,000）')
    expect(tableText(stake({ others: 2, seats: [1000, 200000] }))).toBe('另有 2 人（倍率 1,000、200,000）')
  })

  it('says why nothing can be read', () => {
    expect(summary({}, { connected: false })).toMatchObject({ tone: 'idle' })
    expect(summary({ ready: false })).toEqual({
      tone: 'bad', text: '读倍率用的数字模板没有加载，读不了倍率，自动倍率没有生效。请查看后端日志。',
    })
    expect(summary({ ready: false, auto: false }).text).toBe('读倍率用的数字模板没有加载，读不了倍率。请查看后端日志。')
    const misfit = summary({ fits: false, why: 'misfit', wanted: null, taps: null, current: null, sure: false })
    expect(misfit.tone).toBe('bad')
    expect(misfit.text).toContain('1280×800')
    expect(misfit.text).toContain('自动倍率没有生效，点击照常进行')
    expect(misfit.text).toContain('hud.json')
    expect(summary({ fits: false, auto: false }).text).not.toContain('自动倍率')
    expect(summary({ fits: null }).text).toBe('正在等设备画面…')
  })

  it('says what a tap costs while 自动倍率 is off, loudly at more than the lowest stake', () => {
    const off = { auto: false, wanted: null, why: 'off', taps: null } as const
    expect(summary({ ...off, current: 100 })).toEqual({
      tone: 'idle', text: '自动倍率没开，倍率不会被改动（龙头在场时除外）：每一下都按游戏里现在的倍率 100 算。',
    })
    expect(summary({ ...off, current: 200000 })).toEqual({
      tone: 'warn', text: '自动倍率没开，倍率不会被改动（龙头在场时除外）：每一下都按游戏里现在的倍率 200,000 算。',
    })
    expect(summary({ ...off, current: 1000 }, { tapping: false })).toEqual({
      tone: 'warn', text: '自动倍率没开，倍率不会被改动（龙头在场时除外）：开始点击后每一下都按游戏里现在的倍率 1,000 算。',
    })
    expect(summary({ ...off, current: null, sure: false })).toEqual({
      tone: 'idle', text: '自动倍率没开，倍率不会被改动（龙头在场时除外）：每一下都按游戏里现在的倍率算（现在读不出是多少）。',
    })
  })

  it('自动倍率关着时只管龙头：在场时调到打龙头的倍率，走了调回原来的', () => {
    const off = { auto: false } as const
    expect(summary({ ...off, why: 'dragon', wanted: 100, current: 1000, taps: 'nothing' })).toEqual({
      tone: 'warn', text: '自动倍率没开，只管龙头。龙头在场：倍率用 100。游戏里现在是 1,000，调下来之前先不点。',
    })
    expect(summary({ ...off, why: 'dragon', wanted: 100, current: 100, taps: 'all' }))
      .toEqual({ tone: 'ok', text: '自动倍率没开，只管龙头。龙头在场：倍率用 100。都点。' })
    // 调回去的这一会儿照旧都点，读不出倍率也一样
    expect(summary({ ...off, why: 'back', wanted: 1000, current: 100, taps: null })).toEqual({
      tone: 'ok', text: '自动倍率没开，只管龙头。龙头走了，调回原来的倍率：倍率用 1,000。游戏里现在是 100，都点。',
    })
    expect(summary({ ...off, why: 'back', wanted: 1000, current: null, sure: false, taps: null }).text)
      .toBe('自动倍率没开，只管龙头。龙头走了，调回原来的倍率：倍率用 1,000。读不出游戏里现在的倍率，都点。')
    expect(summary({ ...off, why: 'back', wanted: 1000, current: 1000, taps: null, error: '倍率没有变' })).toEqual({
      tone: 'bad', text: '自动倍率没开，只管龙头。龙头走了，调回原来的倍率：倍率用 1,000。都点。上一次没切成：倍率没有变；过一会儿再试。',
    })
    // 没在点击时还是平常那句
    expect(summary({ ...off, why: 'off', wanted: null, current: 1000, taps: null }, { tapping: false }).text)
      .toBe('自动倍率没开，倍率不会被改动（龙头在场时除外）：开始点击后每一下都按游戏里现在的倍率 1,000 算。')
  })

  it('waits for tapping to start', () => {
    expect(summary({ why: 'idle', wanted: null, taps: null }, { tapping: false }))
      .toEqual({ tone: 'idle', text: '自动倍率已开：开始点击后生效。' })
  })

  it('says which stake 自动倍率 plays at, why, and what it taps meanwhile', () => {
    expect(summary({ why: 'others', others: 1 })).toEqual({ tone: 'ok', text: '桌上有别的玩家：倍率用 100。都点。' })
    expect(summary({ why: 'unsure', others: null }).text).toBe('还不确定桌上有没有别的玩家：倍率用 100。都点。')
    expect(summary({ why: 'quiet' }).text).toBe('只有自己，没有大怪：倍率用 100。都点。')
    expect(summary({ why: 'boss', wanted: 1000, current: 1000, taps: 'bosses' }))
      .toEqual({ tone: 'ok', text: '只有自己，有大怪在场：倍率用 1,000。只点大怪。' })
    // On its way up: the small ones are still tapped at the low stake
    expect(summary({ why: 'boss', wanted: 1000, current: 100, taps: 'all' }).text)
      .toBe('只有自己，有大怪在场：倍率用 1,000。游戏里现在是 100，都点。')
    expect(summary({ why: 'poor', wanted: 100, balance: 30000 }).text)
      .toBe('只有自己，有大怪在场，但余额不够用更高的倍率：倍率用 100。都点。')
    expect(summary({ why: 'poor', wanted: 100, balance: null }).text)
      .toBe('只有自己，有大怪在场，但读不出余额：倍率用 100。都点。')
  })

  it('说龙头在场时用的是打龙头的倍率', () => {
    // 桌上有别人也一样：龙头按它自己的倍率打
    expect(summary({ why: 'dragon', wanted: 100, current: 100, taps: 'all', others: 2, seats: [1000, 50000] }))
      .toEqual({ tone: 'ok', text: '龙头在场：倍率用 100。都点。' })
    expect(summary({ why: 'dragon', wanted: 1000, current: 1000, taps: 'bosses' }).text)
      .toBe('龙头在场：倍率用 1,000。只点大怪。')
    // 游戏里的倍率比它高：调下来之前什么都不点
    expect(summary({ why: 'dragon', wanted: 100, current: 200000, taps: 'nothing' }))
      .toEqual({ tone: 'warn', text: '龙头在场：倍率用 100。游戏里现在是 200,000，调下来之前先不点。' })
  })

  it('says why nothing is tapped', () => {
    expect(summary({ why: 'quiet', wanted: 100, current: 1000, taps: 'nothing' }))
      .toEqual({ tone: 'warn', text: '只有自己，没有大怪：倍率用 100。游戏里现在是 1,000，调下来之前先不点。' })
    expect(summary({ why: 'others', current: null, sure: false, taps: 'nothing' }))
      .toEqual({ tone: 'warn', text: '桌上有别的玩家：倍率用 100。读不出游戏里现在的倍率，先不点。' })
    // The last one read is not gone by once it is stale
    expect(summary({ why: 'others', current: 100, sure: false, taps: 'nothing' }).text)
      .toBe('桌上有别的玩家：倍率用 100。读不出游戏里现在的倍率，先不点。')
  })

  it('says that the last change failed', () => {
    const failed = summary({ why: 'boss', wanted: 1000, current: 100, taps: 'all', error: '点了 3 次箭头，倍率一直是 100，没有变：箭头的位置可能不对' })
    expect(failed.tone).toBe('bad')
    expect(failed.text).toBe('只有自己，有大怪在场：倍率用 1,000。游戏里现在是 100，都点。'
      + '上一次没切成：点了 3 次箭头，倍率一直是 100，没有变：箭头的位置可能不对；过一会儿再试。')
  })

  it('says that the stake is being changed, before anything else about it', () => {
    const changing = { target: 1000, origin: 'auto', method: 'arrows', status: 'running', taps: 1, elapsed_s: 0.42, cancelling: false } as const
    expect(summary({ changing, current: null, sure: false, taps: 'nothing' })).toEqual({
      tone: 'busy', text: '正在把倍率调到 1,000（自动倍率，点箭头）：点了 1 下，已用 0.4 秒。这期间不点地鼠。',
    })
    expect(stakeChangingText({ ...stake({ changing }).changing!, status: 'waiting', origin: 'manual' }))
      .toBe('等正在进行的那次点击做完，就把倍率调到 1,000（手动）。')
    expect(stakeChangingText({ ...stake({ changing }).changing!, cancelling: true })).toBe('正在取消把倍率调到 1,000…')
    expect(stakeChangingText({ ...stake({ changing }).changing!, origin: 'restore', method: 'panel', target: 100 }))
      .toContain('正在把倍率调到 100（停止后调回，面板直选）')
  })
})

describe('how a change went', () => {
  const entry = (patch: Partial<WhackStakeLogWire>) => stake({ log: [{ ...LOG, ...patch }] }).log[0]

  it('says so in a line', () => {
    expect(stakeLogText(entry({}))).toBe('自动调到 1,000，切好了（100 → 1,000，点了 1 下，用时 0.6 秒）。')
    expect(stakeLogText(entry({ origin: 'manual', method: 'panel', fell_back: true, taps: 3, elapsed_s: 2.31 })))
      .toBe('手动调到 1,000，切好了（100 → 1,000，点了 3 下，用时 2.3 秒；面板没切成，改用了箭头）。')
    expect(stakeLogText(entry({ origin: 'restore', target: 100, before: 1000, after: 100 })))
      .toBe('停止后调回 100，切好了（1,000 → 100，点了 1 下，用时 0.6 秒）。')
    expect(stakeLogText(entry({ origin: 'manual', taps: 0, before: 1000, after: 1000 })))
      .toBe('手动调到 1,000，本来就是这一档，没有点。')
  })

  it('says why it did not work', () => {
    expect(stakeLogText(entry({ status: 'failed', error: '读不出倍率：控件被挡住了，或者画面上不是打地鼠的桌面', taps: 0, after: null })))
      .toBe('自动调到 1,000，没切成：读不出倍率：控件被挡住了，或者画面上不是打地鼠的桌面（点了 0 下）。')
    expect(stakeLogText(entry({ status: 'cancelled', origin: 'manual', error: '开始点击了', taps: 1, after: null })))
      .toBe('手动调到 1,000，取消了：开始点击了（点了 1 下）。')
    expect(stakeLogText(entry({ status: 'cancelled', error: null, after: null }))).toBe('自动调到 1,000，取消了（点了 1 下）。')
  })
})

describe('changing the stake by hand', () => {
  const free = { connected: true, tapping: false, flowName: null }

  it('is refused for the reasons the backend refuses it', () => {
    expect(stakeChangeBlocked(stake(), free)).toBeUndefined()
    expect(stakeChangeBlocked(stake({ auto: false }), free)).toBeUndefined() // nothing to do with 自动倍率
    expect(stakeChangeBlocked(stake(), { ...free, connected: false })).toBe('先连接设备')
    expect(stakeChangeBlocked(stake({ ready: false }), free)).toBe('读倍率用的数字模板没有加载')
    expect(stakeChangeBlocked(stake({ fits: null }), free)).toBe('还没有收到画面')
    expect(stakeChangeBlocked(stake({ fits: false }), free)).toContain('比例不同')
    expect(stakeChangeBlocked(stake(), { ...free, tapping: true })).toBe('点击进行中不能手动切换，先停止')
    expect(stakeChangeBlocked(stake(), { ...free, flowName: '换房间' })).toBe('动作「换房间」正在执行，等它结束')
    const changing = { target: 1000, origin: 'manual', method: 'arrows', status: 'running', taps: 0, elapsed_s: 0, cancelling: false } as const
    expect(stakeChangeBlocked(stake({ changing }), free)).toBe('正在切换倍率，等它结束')
  })

  it('starts out at the neighbour of the stake the game shows, so that two changes end where they began', () => {
    expect(stakeToTry(stake({ current: 100 }))).toBe(1000)
    expect(stakeToTry(stake({ current: 1000 }))).toBe(100)
    expect(stakeToTry(stake({ current: 200000 }))).toBe(100000)
    // Not known: the lowest, the cheapest one to end up at
    expect(stakeToTry(stake({ current: null, sure: false }))).toBe(100)
    // Under way to 1,000: what comes after that
    const changing = { target: 1000, origin: 'manual', method: 'arrows', status: 'running', taps: 1, elapsed_s: 0.2, cancelling: false } as const
    expect(stakeToTry(stake({ current: null, sure: false, changing }))).toBe(100)
  })
})
