import { describe, expect, it } from 'vitest'
import type { WhackFlowTriggerWire, WhackFlowWire } from '../../shared/api'
import {
  ONCE_MIN_CHANGE_MS, blankCondition, blankFlow, blankStep, blankTrigger, buttonHome, changeConditionKind,
  changeStepKind, conditionSummary, flowFits, flowProblem, flowRunText, onceChangeMs, parseSeconds, recordedSteps,
  secondsText, stepSummary, toFlowLog, toFlowRun, toFlowsBody, toOperateBody, toTriggerState, toWhackFlows,
  triggerProblem, triggerStateText, triggerSummary, triggersOf, withoutFlow, type WhackCondition, type WhackFlow,
  type WhackTrigger,
} from './flows'

const ROOM: WhackFlowWire = {
  id: 'room', name: '换房间',
  steps: [
    { kind: 'tap', x: 0.95, y: 0.05, x2: 0.95, y2: 0.05, ms: 0, classes: [], gone: false, on_timeout: 'next', note: '退出' },
    { kind: 'wait', x: 0.5, y: 0.5, x2: 0.5, y2: 0.5, ms: 1500, classes: [], gone: false, on_timeout: 'next', note: '' },
    { kind: 'wait_for', x: 0.5, y: 0.5, x2: 0.5, y2: 0.5, ms: 8000, classes: ['老鼠', '鼹鼠'], gone: false,
      on_timeout: 'stop', note: '' },
  ],
  leaves_board: true, frame_width: 1280, frame_height: 592, button: { x: 0.9, y: 0.15 },
}

/** 看到龙、余额又不多的时候换房间。 */
const ON_DRAGON: WhackFlowTriggerWire = {
  id: 'dragon', flow_id: 'room', enabled: true,
  conditions: [
    { kind: 'seen', classes: ['龙'], confidence: 0.6, op: 'gte', value: 0 },
    { kind: 'balance', classes: [], confidence: 0.5, op: 'lte', value: 500_000 },
  ],
  hold_ms: 500, cooldown_ms: 20_000, once: true,
}

function body(flows: unknown[], triggers: unknown[] = []) {
  return { ok: true, flows, triggers }
}

function flow(changes: Partial<WhackFlow> = {}): WhackFlow {
  return { ...blankFlow(), steps: [blankStep('tap')], ...changes }
}

function trigger(changes: Partial<WhackTrigger> = {}): WhackTrigger {
  return { ...blankTrigger('room'), conditions: [{ ...blankCondition('seen'), classes: ['龙'] }], ...changes }
}

describe('flows on the wire', () => {
  it('动作和触发条件读进来，再写回去是一样的', () => {
    const book = toWhackFlows(body([ROOM], [ON_DRAGON]))!
    expect(book.flows).toHaveLength(1)
    const [room] = book.flows
    expect(room.steps.map(step => step.kind)).toEqual(['tap', 'wait', 'wait_for'])
    expect(room.steps[2]).toMatchObject({ classes: ['老鼠', '鼹鼠'], onTimeout: 'stop', gone: false })
    expect([room.frameWidth, room.frameHeight]).toEqual([1280, 592])
    expect(room.button).toEqual({ x: 0.9, y: 0.15 })
    expect(book.triggers).toEqual([{
      id: 'dragon', flowId: 'room', enabled: true, holdMs: 500, cooldownMs: 20_000, once: true,
      conditions: [
        { kind: 'seen', classes: ['龙'], confidence: 0.6, op: 'gte', value: 0 },
        { kind: 'balance', classes: [], confidence: 0.5, op: 'lte', value: 500_000 },
      ],
    }])
    expect(toFlowsBody(book)).toEqual({ flows: [ROOM], triggers: [ON_DRAGON] })
  })

  it('不是动作、不是触发条件的不收', () => {
    expect(toWhackFlows(body([{ ...ROOM, steps: [{ ...ROOM.steps[0], x: 1.5 }] }]))).toBeNull()
    expect(toWhackFlows(body([{ ...ROOM, steps: [{ ...ROOM.steps[0], kind: 'jump' }] }]))).toBeNull()
    const [seen] = ON_DRAGON.conditions
    expect(toWhackFlows(body([ROOM], [{ ...ON_DRAGON, conditions: [{ ...seen, kind: 'often' }] }]))).toBeNull()
    expect(toWhackFlows(body([ROOM], [{ ...ON_DRAGON, conditions: [{ ...seen, op: 'about' }] }]))).toBeNull()
    expect(toWhackFlows(body([ROOM], [{ ...ON_DRAGON, flow_id: '' }]))).toBeNull()
    expect(toWhackFlows({ ok: true, flows: [ROOM] })).toBeNull()  // 第一版的后端：触发条件还写在流程里
    expect(toWhackFlows({ ok: true })).toBeNull()
  })

  it('reads a flow without a frame as fitting any', () => {
    const { flows: [room] } = toWhackFlows(body([{ ...ROOM, frame_width: null, frame_height: null }]))!
    expect([room.frameWidth, room.frameHeight]).toEqual([null, null])
    expect(flowFits(room, { width: 100, height: 900 })).toBe(true)
  })

  it('没有放快捷按钮，或位置不在画面里：当作没放', () => {
    expect(toWhackFlows(body([{ ...ROOM, button: null }]))!.flows[0].button).toBeNull()
    expect(toWhackFlows(body([{ ...ROOM, button: { x: 1.5, y: 0.5 } }]))!.flows[0].button).toBeNull()
  })

  it('reads the flow running and those run', () => {
    expect(toFlowRun({
      flow_id: 'room', name: '换房间', trigger: 'auto', trigger_id: 'dragon', status: 'running', leaves_board: true,
      step: 1, steps: 3, step_kind: 'wait', step_note: null, elapsed_s: 0.8, cancelling: false,
    })).toMatchObject({ flowId: 'room', step: 1, stepKind: 'wait', stepNote: null, triggerId: 'dragon' })
    expect(toFlowRun({ flow_id: 'room', name: 'x', trigger: 'auto', status: 'gone' })).toBeNull()
    expect(toFlowLog({
      flow_id: 'room', name: '换房间', trigger: 'manual', trigger_id: null, status: 'failed', error: '等不到',
      started_at: '2026-12-08T10:00:00+08:00', elapsed_s: 8.1, steps_done: 2, steps: 3,
    })).toMatchObject({ status: 'failed', error: '等不到', stepsDone: 2, triggerId: null })
  })

  it('读每个触发条件现在的情况', () => {
    expect(toTriggerState({ id: 'dragon', holds: true, rest_s: 3.2, spent: true }))
      .toEqual({ id: 'dragon', holds: true, restS: 3.2, spent: true })
    // 旧后端没有 spent：当作没执行过
    expect(toTriggerState({ id: 'dragon', holds: null, rest_s: 0 })).toEqual({ id: 'dragon', holds: null, restS: 0, spent: false })
    expect(toTriggerState({ id: 'dragon', holds: true })).toBeNull()
  })

  it('旧后端的触发条件没有「只执行一次」：当作不勾', () => {
    const { once: _once, ...old } = ON_DRAGON
    const [read] = toWhackFlows(body([ROOM], [old]))!.triggers
    expect(read.once).toBe(false)
    expect(toFlowsBody({ flows: [], triggers: [read] }).triggers[0].once).toBe(false)
    expect(blankTrigger('room').once).toBe(false)
  })

  it('sends only what the device can do at once', () => {
    expect(toOperateBody(blankStep('back'))).toEqual({ kind: 'back' })
    expect(toOperateBody({ ...blankStep('tap', { x: 0.25, y: 0.75 }), ms: 0 })).toEqual({ kind: 'tap', x: 0.25, y: 0.75, ms: 0 })
    expect(() => toOperateBody(blankStep('wait'))).toThrow()
  })
})

describe('building flows', () => {
  it('says what keeps a flow from being saved', () => {
    expect(flowProblem(flow())).toBeNull()
    expect(flowProblem(flow({ name: '  ' }))).toBe('动作要有名字')
    expect(flowProblem(flow({ steps: [] }))).toBe('至少要有一步')
    expect(flowProblem(flow({ steps: [blankStep('tap'), blankStep('wait_for')] }))).toBe('第 2 步要选等哪些类别')
    expect(flowProblem(flow({ steps: [{ ...blankStep('swipe'), ms: 20 }] }))).toContain('第 1 步的时长')
  })

  it('新建的动作和触发条件各有各的 id', () => {
    const made = [
      ...Array.from({ length: 50 }, () => blankFlow().id), ...Array.from({ length: 50 }, () => blankTrigger('room').id),
    ]
    expect(new Set(made).size).toBe(100)
    expect(made.every(id => /^[A-Za-z0-9_-]{1,40}$/.test(id))).toBe(true)
  })

  it('a step of another kind keeps where it was', () => {
    const swipe = changeStepKind({ ...blankStep('tap', { x: 0.2, y: 0.9 }), note: '这里' }, 'swipe')
    expect(swipe).toMatchObject({ kind: 'swipe', x: 0.2, y: 0.9, ms: 300, note: '这里' })
    expect(swipe.y2).toBeCloseTo(0.6)
    expect(changeStepKind(blankStep('tap'), 'wait').ms).toBe(1000)
  })

  it('records the pauses between operations as waits', () => {
    const tap = blankStep('tap', { x: 0.1, y: 0.1 })
    const first = recordedSteps([], tap, 5000)
    expect(first).toEqual([tap])  // nothing to wait for before the first one
    const second = recordedSteps(first, blankStep('back'), 1234)
    expect(second.map(step => [step.kind, step.ms])).toEqual([['tap', 0], ['wait', 1200], ['back', 0]])
    expect(recordedSteps(second, blankStep('back'), 150)).toHaveLength(4)  // a quick one: no wait
  })

  it('reads seconds as people type them', () => {
    expect(parseSeconds('1.5', [0, 10_000])).toBe(1500)
    expect(parseSeconds(' 0 ', [0, 10_000])).toBe(0)
    expect(parseSeconds('', [0, 10_000])).toBeNull()
    expect(parseSeconds('abc', [0, 10_000])).toBeNull()
    expect(parseSeconds('11', [0, 10_000])).toBeNull()
    expect(secondsText(1500)).toBe('1.5')
    expect(secondsText(10_600)).toBe('10.6')
  })

  it('fits frames of the aspect it was picked on', () => {
    const picked = { frameWidth: 1280, frameHeight: 592 }
    expect(flowFits(picked, { width: 2560, height: 1184 })).toBe(true)
    expect(flowFits(picked, { width: 1280, height: 720 })).toBe(false)
  })

  it('快捷按钮刚放上去时挨着第一下点的地方，不叠在别的按钮上', () => {
    // 在第一下点的地方下面
    expect(buttonHome({ steps: [blankStep('wait'), blankStep('tap', { x: 0.3, y: 0.4 })] })).toEqual({ x: 0.3, y: 0.5 })
    // 太靠下：放到上面
    expect(buttonHome({ steps: [blankStep('tap', { x: 0.5, y: 0.9 })] })).toEqual({ x: 0.5, y: 0.8 })
    // 太靠边：往里收，整个按钮都在画面里
    expect(buttonHome({ steps: [blankStep('tap', { x: 0.99, y: 0.02 })] })).toEqual({ x: 0.94, y: 0.12 })
    // 没有点击的动作：画面下方中间
    const first = buttonHome({ steps: [blankStep('back')] })
    expect(first).toEqual({ x: 0.5, y: 0.9 })
    // 那里已经有按钮了：往上挪
    const second = buttonHome({ steps: [blankStep('back')] }, [first])
    expect(second.x).toBe(0.5)
    expect(second.y).toBeLessThan(first.y)
    const third = buttonHome({ steps: [blankStep('back')] }, [first, second])
    expect(new Set([first.y, second.y, third.y]).size).toBe(3)
  })
})

describe('触发条件', () => {
  const FLOWS = [{ id: 'room' }]

  it('说出触发条件为什么存不了', () => {
    expect(triggerProblem(trigger(), FLOWS)).toBeNull()
    expect(triggerProblem(trigger({ flowId: 'gone' }), FLOWS)).toBe('要选一个动作')
    expect(triggerProblem(trigger({ conditions: [] }), FLOWS)).toBe('至少要有一个条件')
    expect(triggerProblem(trigger({ conditions: [blankCondition('seen')] }), FLOWS)).toContain('至少一个类别')
    expect(triggerProblem(trigger({ conditions: [blankCondition('absent')] }), FLOWS)).toBeNull()  // 不选：任何动物
    expect(triggerProblem(
      trigger({ conditions: [blankCondition('players'), { ...blankCondition('stake'), value: 123 }] }), FLOWS,
    )).toBe('第 2 个条件要选一档倍率')
    expect(triggerProblem(trigger({ conditions: [{ ...blankCondition('balance'), value: 1.5 }] }), FLOWS))
      .toBe('条件的余额要是 0 以上的整数')
    expect(triggerProblem(trigger({ conditions: Array.from({ length: 9 }, () => blankCondition('alone')) }), FLOWS))
      .toBe('最多 8 个条件')
  })

  it('新加的条件一开始就存得了', () => {
    expect(blankCondition('stake').value).toBe(100)
    expect(blankCondition('player_stake').value).toBe(100)
    expect(blankCondition('balance').value).toBeGreaterThan(0)  // 「至少 0」总是成立：忘了改就会一直触发
    expect(blankCondition('players')).toMatchObject({ classes: [], op: 'gte', value: 0 })
    for (const kind of ['absent', 'players', 'alone', 'player_stake', 'stake', 'balance'] as const) {
      expect(triggerProblem(trigger({ conditions: [blankCondition(kind)] }), FLOWS)).toBeNull()
    }
  })

  it('换一种条件：两种都用的字段留着', () => {
    const seen: WhackCondition = { ...blankCondition('seen'), classes: ['龙'], confidence: 0.7 }
    expect(changeConditionKind(seen, 'absent')).toMatchObject({ kind: 'absent', classes: ['龙'], confidence: 0.7 })
    expect(changeConditionKind(seen, 'players')).toEqual(blankCondition('players'))
    const stake: WhackCondition = { ...blankCondition('stake'), op: 'eq', value: 50_000 }
    expect(changeConditionKind(stake, 'player_stake')).toMatchObject({ kind: 'player_stake', op: 'eq', value: 50_000 })
    // 倍率换成余额：怎么比留着，数不是一回事
    expect(changeConditionKind(stake, 'balance'))
      .toMatchObject({ kind: 'balance', op: 'eq', value: blankCondition('balance').value })
    expect(changeConditionKind(stake, 'stake')).toBe(stake)
  })

  it('找出绑定一个动作的触发条件；删动作时把它们一起去掉', () => {
    const book = {
      flows: [flow({ id: 'room' }), flow({ id: 'up' })],
      triggers: [trigger({ id: 'a' }), trigger({ id: 'b', flowId: 'up' }), trigger({ id: 'c' })],
    }
    expect(triggersOf(book.triggers, 'room').map(entry => entry.id)).toEqual(['a', 'c'])
    const left = withoutFlow(book, 'room')
    expect(left.flows.map(entry => entry.id)).toEqual(['up'])
    expect(left.triggers.map(entry => entry.id)).toEqual(['b'])
  })
})

describe('what the page says', () => {
  it('一句话说出什么时候执行', () => {
    const seen: WhackCondition = { ...blankCondition('seen'), classes: ['龙', '腾蛇'] }
    expect(triggerSummary({ conditions: [seen], holdMs: 500 })).toBe('看到「龙」「腾蛇」之一，持续 0.5 秒')
    expect(triggerSummary({ conditions: [blankCondition('absent')], holdMs: 30_000 })).toBe('看不到任何动物，持续 30 秒')
    expect(triggerSummary({
      conditions: [blankCondition('players'), { ...blankCondition('stake'), value: 10_000 }], holdMs: 0,
    })).toBe('桌上有别的玩家 且 自己的倍率至少 10,000')
    expect(conditionSummary({ ...blankCondition('player_stake'), op: 'eq', value: 200_000 })).toBe('有别的玩家的倍率等于 200,000')
    expect(conditionSummary({ ...blankCondition('balance'), op: 'lte', value: 500_000 })).toBe('余额至多 500,000')
    expect(conditionSummary(blankCondition('alone'))).toBe('桌上只有自己')
    expect(conditionSummary({ ...blankCondition('absent'), classes: ['龙'] })).toBe('看不到「龙」')
    expect(conditionSummary({ ...blankCondition('absent'), classes: ['龙', '腾蛇'] })).toBe('「龙」「腾蛇」都看不到')
  })

  it('说出一个触发条件现在怎么样', () => {
    const state = { id: 'a', holds: true, restS: 0, spent: false }
    expect(triggerStateText(state, false)).toBeNull()  // 没有连接
    expect(triggerStateText(undefined, true)).toBeNull()
    expect(triggerStateText(state, true)).toEqual({ tone: 'holds', text: '现在满足' })
    expect(triggerStateText({ ...state, holds: false }, true)).toEqual({ tone: 'not', text: '现在不满足' })
    expect(triggerStateText({ ...state, holds: null }, true)).toEqual({ tone: 'unsure', text: '现在看不出来' })
    expect(triggerStateText({ ...state, restS: 7.2 }, true)).toEqual({ tone: 'rest', text: '现在满足，冷却还剩 8 秒' })
    // 只执行一次的、已经执行过的：满足也不会执行，不显示成「马上要执行」
    expect(triggerStateText({ ...state, spent: true }, true)).toEqual({ tone: 'rest', text: '现在满足，已执行过一次' })
    expect(triggerStateText({ ...state, holds: false, spent: true, restS: 2.5 }, true))
      .toEqual({ tone: 'not', text: '现在不满足，已执行过一次，冷却还剩 3 秒' })
  })

  it('只执行一次的：条件不满足要和满足一样久才算变了，至少 0.3 秒', () => {
    expect([onceChangeMs(5000), onceChangeMs(500), onceChangeMs(0)]).toEqual([5000, 500, ONCE_MIN_CHANGE_MS])
  })

  it('sums up steps', () => {
    expect(stepSummary({ ...blankStep('tap', { x: 0.95, y: 0.05 }), ms: 0 })).toBe('点击 (95%, 5%)')
    expect(stepSummary({ ...blankStep('tap', { x: 0.5, y: 0.5 }), ms: 800 })).toBe('点击 (50%, 50%)，按住 0.8 秒')
    expect(stepSummary({ ...blankStep('swipe', { x: 0.5, y: 0.8 }), y2: 0.2 })).toBe('滑动 (50%, 80%) → (50%, 20%)，0.3 秒')
    expect(stepSummary({ ...blankStep('wait_for'), classes: ['龙'], gone: true, onTimeout: 'stop' }))
      .toBe('等「龙」都消失，最多 5 秒，等不到就停止动作')
  })

  it('tells how far the running flow is', () => {
    const run = {
      flowId: 'room', name: '换房间', trigger: 'auto' as const, triggerId: 'dragon', status: 'running' as const,
      leavesBoard: true, step: 1, steps: 3, stepKind: 'wait' as const, stepNote: '等加载', elapsedS: 1.23, cancelling: false,
    }
    expect(flowRunText(run)).toBe('正在执行动作「换房间」：第 2/3 步 等待（等加载），已用 1.2 秒')
    expect(flowRunText({ ...run, cancelling: true })).toBe('正在停止动作「换房间」…')
  })
})
