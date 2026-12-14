import { describe, expect, it } from 'vitest'
import {
  NO_CHECK_FILTER, classDifferences, framesQuery, handledDifferences, isCheckingLabels, openDifferences, stillOpen, toChangeRequest,
  toLabelCheck, toLabelCheckFrameChange, toLabelCheckFrames, toStartRequest, totalDifferences,
  type LabelCheckFrame, type LabelCheckJob,
} from './model'

const CHOICES = { model_path: 'D:\\models\\best.onnx', confidence: 0.25, iou: 0.5 }

const JOB = {
  status: 'running', device: 'GPU', model_path: 'D:\\models\\best.onnx', confidence: 0.3, iou: 0.6,
  video_keys: ['a', 'b'], total: 120, done: 40, differing: 7, open: 5, unreadable: 1, boxes: 310,
  skipped_class_ids: [33], skipped_boxes: 4,
  counts: { missing: 5, extra: 2, class: 1, shifted: 3 },
  classes: [
    { class_id: 0, labels: 200, missing: 4, extra: 1, wrong: 0, shifted: 2 },
    { class_id: 5, labels: 110, missing: 1, extra: 1, wrong: 1, shifted: 1 },
  ],
  error: null, started_at: '2026-12-13T10:00:00+08:00', finished_at: null,
}

const LABEL = { class_id: 2, x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.4 }
const FOUND = { class_id: 3, x1: 0.11, y1: 0.21, x2: 0.31, y2: 0.41, confidence: 0.87 }

function frame(differences: unknown[]) {
  return { video_key: 'a', index: 12, score: 1.87, changed: false, gone: false, differences }
}

describe('toLabelCheck', () => {
  it('读出设置和一次检查', () => {
    const check = toLabelCheck({ ok: true, choices: CHOICES, job: JOB })
    expect(check?.choices).toEqual({ modelPath: 'D:\\models\\best.onnx', confidence: 0.25, iou: 0.5 })
    expect(check?.job).toEqual({
      status: 'running', device: 'GPU', modelPath: 'D:\\models\\best.onnx', confidence: 0.3, iou: 0.6,
      videoKeys: ['a', 'b'], total: 120, done: 40, differing: 7, open: 5, unreadable: 1, boxes: 310,
      skippedClassIds: [33], skippedBoxes: 4,
      counts: { missing: 5, extra: 2, class: 1, shifted: 3 },
      classes: [
        { classId: 0, labels: 200, missing: 4, extra: 1, wrong: 0, shifted: 2 },
        { classId: 5, labels: 110, missing: 1, extra: 1, wrong: 1, shifted: 1 },
      ],
      error: null, startedAt: '2026-12-13T10:00:00+08:00', finishedAt: null,
    })
  })

  it('还没检查过时 job 是 null', () => {
    expect(toLabelCheck({ ok: true, choices: CHOICES, job: null })).toEqual({
      choices: { modelPath: 'D:\\models\\best.onnx', confidence: 0.25, iou: 0.5 }, job: null,
    })
  })

  it('没有设置、状态不认识、少了一类时不要', () => {
    expect(toLabelCheck({ ok: true, job: null })).toBeNull()
    expect(toLabelCheck({ ok: true, choices: { ...CHOICES, iou: '0.5' }, job: null })).toBeNull()
    expect(toLabelCheck({ ok: true, choices: CHOICES, job: { ...JOB, status: 'paused' } })).toBeNull()
    expect(toLabelCheck({ ok: true, choices: CHOICES, job: { ...JOB, classes: [{ labels: 3 }] } })).toBeNull()
    expect(toLabelCheck(null)).toBeNull()
  })

  it('各种差异的处数缺了的当 0', () => {
    const check = toLabelCheck({ ok: true, choices: CHOICES, job: { ...JOB, counts: { missing: 2 } } })
    expect(check?.job?.counts).toEqual({ missing: 2, extra: 0, class: 0, shifted: 0 })
  })

  it('没说还有几帧没处理的当 0', () => {
    const { open: _open, ...old } = JOB
    expect(toLabelCheck({ ok: true, choices: CHOICES, job: old })?.job?.open).toBe(0)
  })
})

describe('toLabelCheckFrames', () => {
  it('读出四种差异', () => {
    const frames = toLabelCheckFrames({
      ok: true, total: 31, offset: 24,
      frames: [frame([
        { id: 0, state: 'open', kind: 'missing', label: null, found: FOUND, iou: null },
        { id: 1, state: 'kept', kind: 'extra', label: LABEL, found: null, iou: null },
        { id: 2, state: 'applied', kind: 'class', label: LABEL, found: FOUND, iou: 0.82 },
        { id: 5, state: 'open', kind: 'shifted', label: LABEL, found: { ...FOUND, class_id: 2 }, iou: 0.31 },
      ])],
    })
    expect(frames?.total).toBe(31)
    expect(frames?.offset).toBe(24)
    expect(frames?.open).toBeNull()
    expect(frames?.frames).toEqual([{
      videoKey: 'a', index: 12, score: 1.87, changed: false, gone: false,
      differences: [
        {
          id: 0, state: 'open', kind: 'missing', label: null,
          found: { classId: 3, x1: 0.11, y1: 0.21, x2: 0.31, y2: 0.41, confidence: 0.87 }, iou: null,
        },
        { id: 1, state: 'kept', kind: 'extra', label: { classId: 2, x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.4 }, found: null, iou: null },
        {
          id: 2, state: 'applied', kind: 'class', label: { classId: 2, x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.4 },
          found: { classId: 3, x1: 0.11, y1: 0.21, x2: 0.31, y2: 0.41, confidence: 0.87 }, iou: 0.82,
        },
        {
          id: 5, state: 'open', kind: 'shifted', label: { classId: 2, x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.4 },
          found: { classId: 2, x1: 0.11, y1: 0.21, x2: 0.31, y2: 0.41, confidence: 0.87 }, iou: 0.31,
        },
      ],
    }])
  })

  it('记下检查之后改过的帧、不再是已标注的帧', () => {
    const extra = { id: 0, state: 'open', kind: 'extra', label: LABEL, found: null, iou: null }
    const frames = toLabelCheckFrames({
      ok: true, total: 2, offset: 0, frames: [{ ...frame([extra]), changed: true }, { ...frame([]), index: 13, gone: true }],
    })
    expect(frames?.frames.map(({ changed, gone }) => ({ changed, gone }))).toEqual([
      { changed: true, gone: false }, { changed: false, gone: true },
    ])
    expect(frames?.frames[1].differences).toEqual([])
  })

  it('该有的框没有时整页不要', () => {
    const page = (difference: object) => toLabelCheckFrames({
      ok: true, total: 1, offset: 0, frames: [frame([{ id: 0, state: 'open', ...difference }])],
    })
    expect(page({ kind: 'missing', label: null, found: FOUND, iou: null })).not.toBeNull()
    // 漏标要有模型的框，多标要有标注的框，另外两种两个都要
    expect(page({ kind: 'missing', label: null, found: null, iou: null })).toBeNull()
    expect(page({ kind: 'extra', label: null, found: FOUND, iou: null })).toBeNull()
    expect(page({ kind: 'class', label: LABEL, found: null, iou: 0.8 })).toBeNull()
    expect(page({ kind: 'shifted', label: null, found: FOUND, iou: 0.3 })).toBeNull()
    expect(page({ kind: 'moved', label: LABEL, found: FOUND, iou: 0.3 })).toBeNull()
    expect(page({ kind: 'extra', label: { ...LABEL, x2: '0.3' }, found: null, iou: null })).toBeNull()
  })

  it('一处差异没有编号、状态不认识时整页不要：处理它时要靠编号指它', () => {
    const page = (difference: object) => toLabelCheckFrames({
      ok: true, total: 1, offset: 0, frames: [frame([{ kind: 'extra', label: LABEL, found: null, iou: null, ...difference }])],
    })
    expect(page({ id: 3, state: 'kept' })).not.toBeNull()
    expect(page({ state: 'open' })).toBeNull()
    expect(page({ id: -1, state: 'open' })).toBeNull()
    expect(page({ id: 0 })).toBeNull()
    expect(page({ id: 0, state: 'done' })).toBeNull()
  })

  it('不是列表、没有帧数时不要', () => {
    expect(toLabelCheckFrames({ ok: true, total: 1, offset: 0 })).toBeNull()
    expect(toLabelCheckFrames({ ok: true, offset: 0, frames: [] })).toBeNull()
    expect(toLabelCheckFrames({ ok: true, total: 0, offset: 0, frames: [] })).toEqual({ total: 0, offset: 0, open: null, frames: [] })
  })

  it('带着现在还有几帧没处理', () => {
    expect(toLabelCheckFrames({ ok: true, total: 0, offset: 0, open: 4, frames: [] })?.open).toBe(4)
  })
})

describe('请求', () => {
  it('开始检查发的内容', () => {
    expect(toStartRequest({ modelPath: 'D:\\m.onnx', confidence: 0.4, iou: 0.6 }, ['a', 'b'])).toEqual({
      model_path: 'D:\\m.onnx', confidence: 0.4, iou: 0.6, video_keys: ['a', 'b'],
    })
  })

  it('读有差异的帧时只带设了的筛选', () => {
    expect(framesQuery(NO_CHECK_FILTER, 0, 24)).toBe('offset=0&limit=24')
    expect(framesQuery({ kind: 'missing', classId: 0, videoKey: '视频 1', openOnly: false }, 48, 24))
      .toBe('kind=missing&class_id=0&video_key=%E8%A7%86%E9%A2%91+1&offset=48&limit=24')
    expect(framesQuery({ ...NO_CHECK_FILTER, openOnly: true }, 0, 24)).toBe('open_only=true&offset=0&limit=24')
  })

  it('处理差异发的内容：不指明哪几处就是这一帧里能做的每一处', () => {
    expect(toChangeRequest('apply')).toEqual({ action: 'apply' })
    expect(toChangeRequest('keep', [2, 5])).toEqual({ action: 'keep', differences: [2, 5] })
    expect(toChangeRequest('undo', [0])).toEqual({ action: 'undo', differences: [0] })
  })
})

describe('toLabelCheckFrameChange', () => {
  const applied = { id: 0, state: 'applied', kind: 'missing', label: null, found: FOUND, iou: null }

  it('读出这一帧现在的样子和这次检查现在的汇总', () => {
    const change = toLabelCheckFrameChange({ ok: true, frame: { ...frame([applied]), changed: true }, job: { ...JOB, open: 4 } })
    expect(change?.frame.changed).toBe(true)
    expect(change?.frame.differences.map(({ id, state }) => ({ id, state }))).toEqual([{ id: 0, state: 'applied' }])
    expect(change?.job.open).toBe(4)
  })

  it('帧或汇总读不出来时不要', () => {
    expect(toLabelCheckFrameChange({ ok: true, frame: frame([applied]) })).toBeNull()
    expect(toLabelCheckFrameChange({ ok: true, job: JOB })).toBeNull()
    expect(toLabelCheckFrameChange({ ok: true, frame: frame([{ ...applied, state: 'gone' }]), job: JOB })).toBeNull()
    expect(toLabelCheckFrameChange(null)).toBeNull()
  })
})

describe('处理到哪儿了', () => {
  const box = { classId: 2, x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.4 }
  const found = { classId: 3, x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.4, confidence: 0.9 }
  const one: LabelCheckFrame = {
    videoKey: 'a', index: 12, score: 2.9, changed: true, gone: false,
    differences: [
      { id: 0, state: 'applied', kind: 'missing', label: null, found, iou: null },
      { id: 1, state: 'open', kind: 'extra', label: box, found: null, iou: null },
      { id: 2, state: 'kept', kind: 'class', label: box, found, iou: 0.8 },
    ],
  }
  const ids = (differences: readonly { id: number }[]) => differences.map(difference => difference.id)

  it('没处理的和处理过的分开', () => {
    expect(ids(openDifferences(one))).toEqual([1])
    expect(ids(handledDifferences(one))).toEqual([0, 2])
  })

  it('不再是已标注的帧没有可处理的', () => {
    expect(openDifferences({ ...one, gone: true })).toEqual([])
    expect(handledDifferences({ ...one, gone: true })).toEqual([])
  })

  it('只看没处理的时，一帧还在不在列表里：要没处理的那一处符合筛选', () => {
    expect(stillOpen(one, NO_CHECK_FILTER)).toBe(true)
    expect(stillOpen(one, { kind: 'extra', classId: null })).toBe(true)
    expect(stillOpen(one, { kind: 'extra', classId: 2 })).toBe(true)
    // 漏标、类别不同的那两处都处理过了
    expect(stillOpen(one, { kind: 'missing', classId: null })).toBe(false)
    expect(stillOpen(one, { kind: 'class', classId: null })).toBe(false)
    // 涉及类别 3 的只有处理过的那两处
    expect(stillOpen(one, { kind: null, classId: 3 })).toBe(false)
    const done = { ...one, differences: one.differences.map(difference => ({ ...difference, state: 'kept' as const })) }
    expect(stillOpen(done, NO_CHECK_FILTER)).toBe(false)
    expect(stillOpen({ ...one, gone: true }, NO_CHECK_FILTER)).toBe(false)
  })
})

describe('汇总', () => {
  const job = toLabelCheck({ ok: true, choices: CHOICES, job: JOB })?.job as LabelCheckJob

  it('加载和进行中算正在检查', () => {
    expect(isCheckingLabels(job)).toBe(true)
    expect(isCheckingLabels({ ...job, status: 'loading' })).toBe(true)
    expect(isCheckingLabels({ ...job, status: 'finished' })).toBe(false)
    expect(isCheckingLabels({ ...job, status: 'cancelled' })).toBe(false)
    expect(isCheckingLabels({ ...job, status: 'failed' })).toBe(false)
    expect(isCheckingLabels(null)).toBe(false)
  })

  it('数差异一共多少处', () => {
    expect(totalDifferences(job)).toBe(11)
    expect(classDifferences(job.classes[0])).toBe(7)
    expect(classDifferences(job.classes[1])).toBe(4)
  })
})
