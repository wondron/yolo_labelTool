import { describe, expect, it } from 'vitest'
import type { LabelCheckJob, LabelDifference } from '../../entities/label-check'
import {
  applyNote, applyText, classCount, classRows, differenceText, handledText, jobSummary, openText, pageText, ratio, shareText,
} from './format'

const CLASSES = [{ id: 0, name: '小怪' }, { id: 1, name: '狮子' }, { id: 2, name: '牛魔王' }]
const LABEL = { classId: 1, x1: 0.1, y1: 0.1, x2: 0.3, y2: 0.3 }
const FOUND = { classId: 2, x1: 0.1, y1: 0.1, x2: 0.3, y2: 0.3, confidence: 0.934 }

function job(patch: Partial<LabelCheckJob> = {}): LabelCheckJob {
  return {
    status: 'finished', device: 'GPU', modelPath: 'D:\\m.onnx', confidence: 0.25, iou: 0.5, videoKeys: ['a'],
    total: 200, done: 200, differing: 25, open: 25, unreadable: 0, boxes: 900, skippedClassIds: [], skippedBoxes: 0,
    counts: { missing: 10, extra: 8, class: 4, shifted: 6 },
    classes: [], error: null, startedAt: '2026-12-13T10:00:00+08:00', finishedAt: '2026-12-13T10:02:00+08:00',
    ...patch,
  }
}

/** 一处差异；编号、状态不说就是 0 号、还没处理。 */
function difference(body: Omit<LabelDifference, 'id' | 'state'> & Partial<Pick<LabelDifference, 'id' | 'state'>>): LabelDifference {
  return { id: 0, state: 'open', ...body }
}

const MISSING = difference({ kind: 'missing', label: null, found: FOUND, iou: null })
const EXTRA = difference({ kind: 'extra', label: LABEL, found: null, iou: null })
const WRONG = difference({ kind: 'class', label: LABEL, found: FOUND, iou: 0.82 })
const SHIFTED = difference({ kind: 'shifted', label: LABEL, found: { ...FOUND, classId: 1 }, iou: 0.314 })

describe('differenceText', () => {
  it('四种差异各写一句话', () => {
    const say = (entry: LabelDifference) => differenceText(entry, CLASSES)
    expect(say(MISSING)).toBe('模型找到「牛魔王」（置信度 0.93），标注里没有')
    expect(say(EXTRA)).toBe('标注了「狮子」，模型没找到')
    expect(say(WRONG)).toBe('标注是「狮子」，模型说是「牛魔王」（置信度 0.93）')
    expect(say(SHIFTED)).toBe('「狮子」的框没对齐：重叠只有 0.31')
  })

  it('这里没有的类别照样说得出来', () => {
    expect(differenceText(difference({ kind: 'extra', label: { ...LABEL, classId: 9 }, found: null, iou: null }), CLASSES))
      .toBe('标注了「类别 9（未定义）」，模型没找到')
  })

  it('模型的框没带置信度就不写', () => {
    const bare = { classId: 2, x1: 0, y1: 0, x2: 1, y2: 1 }
    expect(differenceText(difference({ kind: 'missing', label: null, found: bare, iou: null }), CLASSES))
      .toBe('模型找到「牛魔王」，标注里没有')
  })
})

describe('处理一处差异', () => {
  it('「按模型改」的按钮上写会怎么改', () => {
    const say = (entry: LabelDifference) => applyText(entry, CLASSES)
    expect(say(MISSING)).toBe('加上')
    expect(say(EXTRA)).toBe('删掉')
    expect(say(WRONG)).toBe('改成「牛魔王」')
    expect(say(SHIFTED)).toBe('用模型的框')
  })

  it('鼠标停在按钮上时说清楚改的是哪个框、改成什么', () => {
    const say = (entry: LabelDifference) => applyNote(entry, CLASSES)
    expect(say(MISSING)).toBe('把模型找到的「牛魔王」的框加进这一帧的标注')
    expect(say(EXTRA)).toBe('把标注里这个「狮子」的框删掉')
    expect(say(WRONG)).toBe('把这个框的类别从「狮子」改成「牛魔王」，位置不动')
    expect(say(SHIFTED)).toBe('把标注的这个「狮子」的框换成模型的框，类别不动')
  })

  it('处理过的写怎么处理的', () => {
    const say = (entry: LabelDifference, state: LabelDifference['state']) => handledText({ ...entry, state }, CLASSES)
    expect(say(MISSING, 'applied')).toBe('已加上')
    expect(say(EXTRA, 'applied')).toBe('已删掉')
    expect(say(WRONG, 'applied')).toBe('已改成「牛魔王」')
    expect(say(SHIFTED, 'applied')).toBe('已换成模型的框')
    expect(say(MISSING, 'kept')).toBe('没改')
    expect(say(WRONG, 'kept')).toBe('没改')
  })
})

describe('openText', () => {
  it('对不上的帧里还有多少没处理', () => {
    expect(openText({ differing: 25, open: 25 })).toBe('25 帧都还没处理')
    expect(openText({ differing: 25, open: 9 })).toBe('还有 9 帧没处理（共 25 帧）')
    expect(openText({ differing: 25, open: 0 })).toBe('25 帧都处理过了')
  })

  it('一帧对不上的都没有时不写', () => {
    expect(openText({ differing: 0, open: 0 })).toBe('')
  })
})

describe('shareText', () => {
  it('写成百分比：大的取整，小的留一位，再小的说不到 0.1%', () => {
    expect(shareText(25, 200)).toBe('13%')
    expect(shareText(3, 200)).toBe('1.5%')
    expect(shareText(1, 5000)).toBe('<0.1%')
    expect(shareText(0, 200)).toBe('0%')
    expect(shareText(200, 200)).toBe('100%')
    expect(shareText(3, 0)).toBe('—')
  })
})

describe('jobSummary', () => {
  it('加载模型时说一共多少帧', () => {
    expect(jobSummary(job({ status: 'loading', done: 0, differing: 0 }))).toBe('第一次要几秒。一共 200 帧已标注的。')
  })

  it('进行中说比到哪儿、找到多少', () => {
    expect(jobSummary(job({ status: 'running', done: 40, differing: 7 }))).toBe('已比 40 / 200 帧，7 帧和模型对不上。')
    expect(jobSummary(job({ status: 'running', done: 40, differing: 0 }))).toBe('已比 40 / 200 帧，还没有和模型对不上的。')
  })

  it('做完说多少帧对不上、占多少', () => {
    expect(jobSummary(job())).toBe('比了 200 帧：25 帧和模型对不上（13%）。')
    expect(jobSummary(job({ differing: 0 }))).toBe('比了 200 帧，标注和模型全都对得上。')
  })

  it('中途停下的写比了多少帧里的多少', () => {
    expect(jobSummary(job({ status: 'cancelled', done: 80, differing: 4 }))).toBe('比了 80 / 200 帧：4 帧和模型对不上（5.0%）。')
  })

  it('读不出来的帧另外说', () => {
    expect(jobSummary(job({ unreadable: 3 }))).toBe('比了 200 帧：25 帧和模型对不上（13%）；另有 3 帧的图片或标注读不出来，没有比。')
  })

  it('出错时先说原因，再说停下前比了多少', () => {
    expect(jobSummary(job({ status: 'failed', error: '模型文件读不出来', done: 0, differing: 0 }))).toBe('模型文件读不出来')
    expect(jobSummary(job({ status: 'failed', error: null, done: 12, differing: 2 })))
      .toBe('请查看后端日志（停下前比了 12 / 200 帧，2 帧和模型对不上）')
  })
})

describe('按类别', () => {
  const classes = [
    { classId: 0, labels: 500, missing: 1, extra: 0, wrong: 0, shifted: 1 },
    { classId: 1, labels: 80, missing: 3, extra: 2, wrong: 4, shifted: 5 },
    { classId: 2, labels: 60, missing: 0, extra: 2, wrong: 0, shifted: 0 },
    { classId: 3, labels: 10, missing: 0, extra: 0, wrong: 0, shifted: 0 },
  ]

  it('差异多的在前，一样多的按类别 id', () => {
    expect(classRows(job({ classes })).map(entry => entry.classId)).toEqual([1, 0, 2, 3])
  })

  it('「类别不同」那一格是标注成这一类、模型说是别的类的处数', () => {
    expect(classCount(classes[1], 'missing')).toBe(3)
    expect(classCount(classes[1], 'extra')).toBe(2)
    expect(classCount(classes[1], 'class')).toBe(4)
    expect(classCount(classes[1], 'shifted')).toBe(5)
  })
})

describe('写法', () => {
  it('置信度和重叠写两位小数', () => {
    expect(ratio(0.9)).toBe('0.90')
    expect(ratio(0.314)).toBe('0.31')
  })

  it('页脚写这一页是第几到第几帧', () => {
    expect(pageText(0, 24, 131)).toBe('第 1–24 帧，共 131 帧')
    expect(pageText(120, 11, 131)).toBe('第 121–131 帧，共 131 帧')
    expect(pageText(0, 0, 0)).toBe('')
  })
})
