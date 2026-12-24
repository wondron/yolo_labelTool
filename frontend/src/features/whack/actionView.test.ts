import { describe, expect, it } from 'vitest'
import { blankFlow, blankStep, blankTrigger, toWhackStatus, type WhackStatus } from '../../entities/whack'
import { flowMeta, stageStatus, triggerRest } from './actionView'

const DEVICE = {
  serial: 'R58M', name: 'SM-G973F', label: 'SM G973F (R58M)', width: 1280, height: 800, fps: 59.8, frames: 1200,
  decode_errors: 0, server_version: '3.3.4', server_source: 'config',
}
const SESSION = {
  id: 3, started_at: '2026-12-06T10:00:00+08:00', ended_at: null, elapsed_s: 12.5, taps: 40, killed: 9, stolen: 2,
  escaped: 2, uncertain: 1,
}

/** 没连设备时后端给的状态；patch：这一条用例里不一样的地方。 */
function status(patch: Record<string, unknown> = {}): WhackStatus {
  return toWhackStatus({
    state: 'idle', error: null, notice: null, device: null, model: null, loop: null, frame: null, holes_match: null,
    session: null, last_session: null, slots: [], reward_showing: false, reward_due: false,
    layout: { points: [], regions: [] }, recent: [], calibration: null, store_error: null,
    ...patch,
  })!
}

describe('「实时画面」标题右边的连接情况', () => {
  it('没连、还没读到状态时都写未连接', () => {
    expect(stageStatus(null)).toEqual({ tone: 'off', text: '未连接' })
    expect(stageStatus(status())).toEqual({ tone: 'off', text: '未连接' })
  })

  it('正在连接和出错各有各的说法', () => {
    expect(stageStatus(status({ state: 'connecting' }))).toEqual({ tone: 'busy', text: '正在连接…' })
    expect(stageStatus(status({ state: 'error', error: 'scrcpy 退出了' }))).toEqual({ tone: 'bad', text: '连接出错' })
  })

  it('连着的写设备和画面多大', () => {
    const connected = status({ state: 'connected', device: DEVICE, frame: { width: 1280, height: 800 } })
    expect(stageStatus(connected)).toEqual({ tone: 'on', text: 'SM G973F (R58M) · 1280×800' })
    // 刚连上、第一帧还没到
    expect(stageStatus(status({ state: 'connected', device: DEVICE })).text).toBe('SM G973F (R58M) · 还没有画面')
  })

  it('正在点击的写出来：这时不能录制，触发条件也只在这时才会触发', () => {
    const tapping = status({ state: 'connected', device: DEVICE, frame: { width: 1280, height: 800 }, session: SESSION })
    expect(stageStatus(tapping)).toEqual({ tone: 'live', text: 'SM G973F (R58M) · 1280×800 · 点击进行中' })
  })
})

describe('动作那一行名字下面的小字', () => {
  const flow = { ...blankFlow(), steps: [blankStep('tap'), blankStep('wait'), blankStep('tap')] }

  it('没有触发条件的写明只能手动执行', () => {
    expect(flowMeta(flow, 0)).toBe('3 步 · 只手动执行')
  })

  it('有触发条件的不写：它们就列在这一行下面', () => {
    expect(flowMeta(flow, 2)).toBe('3 步')
  })

  it('会换棋盘的写重新计数', () => {
    expect(flowMeta({ ...flow, leavesBoard: true }, 0)).toBe('3 步 · 重新计数 · 只手动执行')
    expect(flowMeta({ ...flow, leavesBoard: true }, 1)).toBe('3 步 · 重新计数')
  })
})

describe('触发条件那一行状态后面的小字', () => {
  const trigger = blankTrigger('f1')

  it('写执行完歇多久', () => {
    expect(triggerRest({ ...trigger, cooldownMs: 10_000 })).toBe('冷却 10 秒')
    expect(triggerRest({ ...trigger, cooldownMs: 1500 })).toBe('冷却 1.5 秒')
    expect(triggerRest({ ...trigger, cooldownMs: 0 })).toBe('不冷却')
  })

  it('只执行一次的写出来', () => {
    expect(triggerRest({ ...trigger, cooldownMs: 5000, once: true })).toBe('冷却 5 秒 · 只执行一次')
  })
})
