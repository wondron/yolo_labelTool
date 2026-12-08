import { describe, expect, it } from 'vitest'
import type { WhackFlowWire } from '../../shared/api'
import {
  blankFlow, blankStep, changeStepKind, flowFits, flowProblem, flowRunText, parseSeconds, recordedSteps, secondsText,
  stepSummary, toFlowLog, toFlowRun, toFlowsBody, toOperateBody, toWhackFlows, triggerSummary, type WhackFlow,
} from './flows'

const ROOM: WhackFlowWire = {
  id: 'room', name: '出现龙换房间', enabled: true,
  trigger: { kind: 'seen', classes: ['龙'], confidence: 0.6, hold_ms: 500 },
  steps: [
    { kind: 'tap', x: 0.95, y: 0.05, x2: 0.95, y2: 0.05, ms: 0, classes: [], gone: false, on_timeout: 'next', note: '退出' },
    { kind: 'wait', x: 0.5, y: 0.5, x2: 0.5, y2: 0.5, ms: 1500, classes: [], gone: false, on_timeout: 'next', note: '' },
    { kind: 'wait_for', x: 0.5, y: 0.5, x2: 0.5, y2: 0.5, ms: 8000, classes: ['老鼠', '鼹鼠'], gone: false,
      on_timeout: 'stop', note: '' },
  ],
  cooldown_ms: 20000, leaves_board: true, frame_width: 1280, frame_height: 592,
}

describe('flows on the wire', () => {
  it('reads them and writes them back the same', () => {
    const flows = toWhackFlows({ ok: true, flows: [ROOM] })!
    expect(flows).toHaveLength(1)
    const [flow] = flows
    expect(flow.trigger).toEqual({ kind: 'seen', classes: ['龙'], confidence: 0.6, holdMs: 500 })
    expect(flow.steps.map(step => step.kind)).toEqual(['tap', 'wait', 'wait_for'])
    expect(flow.steps[2]).toMatchObject({ classes: ['老鼠', '鼹鼠'], onTimeout: 'stop', gone: false })
    expect([flow.frameWidth, flow.frameHeight]).toEqual([1280, 592])
    expect(toFlowsBody(flows)).toEqual({ flows: [ROOM] })
  })

  it('rejects what is not a flow', () => {
    expect(toWhackFlows({ ok: true, flows: [{ ...ROOM, steps: [{ ...ROOM.steps[0], x: 1.5 }] }] })).toBeNull()
    expect(toWhackFlows({ ok: true, flows: [{ ...ROOM, steps: [{ ...ROOM.steps[0], kind: 'jump' }] }] })).toBeNull()
    expect(toWhackFlows({ ok: true, flows: [{ ...ROOM, trigger: { ...ROOM.trigger, kind: 'often' } }] })).toBeNull()
    expect(toWhackFlows({ ok: true })).toBeNull()
  })

  it('reads a flow without a frame as fitting any', () => {
    const [flow] = toWhackFlows({ ok: true, flows: [{ ...ROOM, frame_width: null, frame_height: null }] })!
    expect([flow.frameWidth, flow.frameHeight]).toEqual([null, null])
    expect(flowFits(flow, { width: 100, height: 900 })).toBe(true)
  })

  it('reads the flow running and those run', () => {
    expect(toFlowRun({
      flow_id: 'room', name: '出现龙换房间', trigger: 'auto', status: 'running', leaves_board: true, step: 1, steps: 3,
      step_kind: 'wait', step_note: null, elapsed_s: 0.8, cancelling: false,
    })).toMatchObject({ flowId: 'room', step: 1, stepKind: 'wait', stepNote: null })
    expect(toFlowRun({ flow_id: 'room', name: 'x', trigger: 'auto', status: 'gone' })).toBeNull()
    expect(toFlowLog({
      flow_id: 'room', name: '出现龙换房间', trigger: 'manual', status: 'failed', error: '等不到', started_at: '2026-12-08T10:00:00+08:00',
      elapsed_s: 8.1, steps_done: 2, steps: 3,
    })).toMatchObject({ status: 'failed', error: '等不到', stepsDone: 2 })
  })

  it('sends only what the device can do at once', () => {
    expect(toOperateBody(blankStep('back'))).toEqual({ kind: 'back' })
    expect(toOperateBody({ ...blankStep('tap', { x: 0.25, y: 0.75 }), ms: 0 })).toEqual({ kind: 'tap', x: 0.25, y: 0.75, ms: 0 })
    expect(() => toOperateBody(blankStep('wait'))).toThrow()
  })
})

describe('building flows', () => {
  function flow(changes: Partial<WhackFlow> = {}): WhackFlow {
    return { ...blankFlow(), trigger: { kind: 'seen', classes: ['龙'], confidence: 0.5, holdMs: 500 },
      steps: [blankStep('tap')], ...changes }
  }

  it('says what keeps a flow from being saved', () => {
    expect(flowProblem(flow())).toBeNull()
    expect(flowProblem(flow({ name: '  ' }))).toBe('流程要有名字')
    expect(flowProblem(flow({ trigger: { kind: 'seen', classes: [], confidence: 0.5, holdMs: 0 } }))).toContain('至少一个类别')
    expect(flowProblem(flow({ trigger: { kind: 'absent', classes: [], confidence: 0.5, holdMs: 0 } }))).toBeNull()
    expect(flowProblem(flow({ steps: [] }))).toBe('至少要有一步')
    expect(flowProblem(flow({ steps: [blankStep('tap'), blankStep('wait_for')] }))).toBe('第 2 步要选等哪些类别')
    expect(flowProblem(flow({ steps: [{ ...blankStep('swipe'), ms: 20 }] }))).toContain('第 1 步的时长')
  })

  it('new flows get ids of their own', () => {
    const ids = new Set(Array.from({ length: 50 }, () => blankFlow().id))
    expect(ids.size).toBe(50)
    expect([...ids].every(id => /^[A-Za-z0-9_-]{1,40}$/.test(id))).toBe(true)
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
})

describe('what the page says', () => {
  it('sums up triggers', () => {
    expect(triggerSummary({ kind: 'seen', classes: ['龙', '腾蛇'], confidence: 0.5, holdMs: 500 }))
      .toBe('看到「龙」「腾蛇」之一持续 0.5 秒')
    expect(triggerSummary({ kind: 'absent', classes: [], confidence: 0.5, holdMs: 30_000 })).toBe('看不到任何动物持续 30 秒')
    expect(triggerSummary({ kind: 'manual', classes: ['龙'], confidence: 0.5, holdMs: 0 })).toBe('只手动执行')
  })

  it('sums up steps', () => {
    expect(stepSummary({ ...blankStep('tap', { x: 0.95, y: 0.05 }), ms: 0 })).toBe('点击 (95%, 5%)')
    expect(stepSummary({ ...blankStep('tap', { x: 0.5, y: 0.5 }), ms: 800 })).toBe('点击 (50%, 50%)，按住 0.8 秒')
    expect(stepSummary({ ...blankStep('swipe', { x: 0.5, y: 0.8 }), y2: 0.2 })).toBe('滑动 (50%, 80%) → (50%, 20%)，0.3 秒')
    expect(stepSummary({ ...blankStep('wait_for'), classes: ['龙'], gone: true, onTimeout: 'stop' }))
      .toBe('等「龙」都消失，最多 5 秒，等不到就停止流程')
  })

  it('tells how far the running flow is', () => {
    const run = {
      flowId: 'room', name: '换房间', trigger: 'auto' as const, status: 'running' as const, leavesBoard: true, step: 1,
      steps: 3, stepKind: 'wait' as const, stepNote: '等加载', elapsedS: 1.23, cancelling: false,
    }
    expect(flowRunText(run)).toBe('正在执行流程「换房间」：第 2/3 步 等待（等加载），已用 1.2 秒')
    expect(flowRunText({ ...run, cancelling: true })).toBe('正在停止流程「换房间」…')
  })
})
