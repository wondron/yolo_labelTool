import { describe, expect, it } from 'vitest'
import type { Frame, FrameStatus } from '../../entities/frame'
import type { Video } from '../../entities/video'
import {
  NO_FILTER, byVideo, findFrames, frameId, neighbours, placeAfterDelete, searchTerms, toQuery, videoMatches, videosInRange,
  type FrameFilter, type FrameRef,
} from './filter'

function video(key: string, name = `${key}.mp4`): Video {
  return {
    key, name, sizeBytes: 0, width: 800, height: 400, fps: 10, durationSeconds: 1, intervalSeconds: 0.1, importedAt: '',
    status: 'ready', progress: 1, added: null, error: null, warning: null, frameCount: 0, doneCount: 0, suggestedCount: 0,
    skippedCount: 0, coverIndex: 0, source: null,
  }
}

function frame(index: number, status: FrameStatus = 'pending', classIds: readonly number[] | null = []): Frame {
  return { index, seconds: index / 10, status, hasBoxes: (classIds?.length ?? 0) > 0, classIds }
}

const CLASSES = [{ id: 0 }, { id: 1 }, { id: 2 }]
const KITCHEN = video('厨房_01_3f2a9c1e', '厨房 01.mp4')
const YARD = video('yard_9b8c7d6e', 'Yard.MOV')
const LISTS = new Map<string, readonly Frame[]>([
  [KITCHEN.key, [frame(0, 'done', [0]), frame(10, 'pending'), frame(20, 'suggested', [1]), frame(123, 'skipped', [0, 1])]],
  [YARD.key, [frame(0, 'done', [1]), frame(5, 'done', []), frame(9, 'pending')]],
])

function find(filter: Partial<FrameFilter>, open: FrameRef | null = null, lists = LISTS) {
  return findFrames([KITCHEN, YARD], lists, toQuery({ ...NO_FILTER, ...filter }, CLASSES), open)
}

const ids = (refs: readonly FrameRef[]) => refs.map(frameId)

describe('search words', () => {
  it('keeps the file name of a pasted path, without its extension', () => {
    expect(searchTerms('D:\\data\\images\\厨房_01_3f2a9c1e\\厨房_01_3f2a9c1e_000123.jpg')).toEqual(['厨房_01_3f2a9c1e_000123'])
    expect(searchTerms('labels/yard_9b8c7d6e_000005.txt')).toEqual(['yard_9b8c7d6e_000005'])
  })

  it('splits words, ignores case and full-width letters', () => {
    expect(searchTerms('  Yard   ０００１２３  ')).toEqual(['yard', '000123'])
    expect(searchTerms('')).toEqual([])
  })
})

describe('finding frames', () => {
  it('matches the image file name or the name of its video, every word', () => {
    expect(ids(find({ text: '000123' }).found)).toEqual([`${KITCHEN.key}/123`])
    expect(ids(find({ text: '厨房 01' }).found)).toHaveLength(4) // 视频名称
    expect(ids(find({ text: 'yard.mov' }).found)).toHaveLength(3) // 视频名称不分大小写
    expect(ids(find({ text: '3f2a9c1e_00001' }).found)).toEqual([`${KITCHEN.key}/10`]) // 跨过 key 和帧号
    expect(ids(find({ text: 'yard 000009' }).found)).toEqual([`${YARD.key}/9`])
    expect(find({ text: 'yard 000123' }).found).toEqual([])
  })

  it('matches any of the classes; frames without their classes read yet do not', () => {
    expect(ids(find({ classIds: [1] }).found)).toEqual([`${KITCHEN.key}/20`, `${KITCHEN.key}/123`, `${YARD.key}/0`])
    expect(ids(find({ classIds: [0, 1] }).found)).toHaveLength(4)
    const unread = new Map([[YARD.key, [frame(0, 'done', null)]]])
    expect(find({ classIds: [1] }, null, unread).found).toEqual([])
    // 已经没有的类别不算筛选条件
    expect(find({ classIds: [7] }).found).toHaveLength(7)
  })

  it('counts each status among what the words and classes find', () => {
    const { counts, found } = find({ classIds: [0, 1], status: 'skipped' })
    expect(counts).toEqual({ all: 4, pending: 0, suggested: 1, done: 2, skipped: 1 })
    expect(ids(found)).toEqual([`${KITCHEN.key}/123`])
  })

  it('keeps the open frame in the list, in its place, without counting it', () => {
    const open = { videoKey: KITCHEN.key, index: 10 }
    const { groups, order, found } = find({ status: 'done' }, open)
    expect(ids(order)).toEqual([`${KITCHEN.key}/0`, `${KITCHEN.key}/10`, `${YARD.key}/0`, `${YARD.key}/5`])
    expect(ids(found)).not.toContain(`${KITCHEN.key}/10`)
    expect(groups.map(group => [group.video.key, group.matches, group.frames.length])).toEqual([[KITCHEN.key, 1, 2], [YARD.key, 2, 2]])
  })

  it('leaves out videos without anything to show', () => {
    expect(find({ text: 'yard' }).groups.map(group => group.video.key)).toEqual([YARD.key])
  })
})

describe('moving through the list', () => {
  const { order } = find({ status: 'done' })

  it('steps across videos', () => {
    expect(neighbours(order, { videoKey: KITCHEN.key, index: 0 })).toEqual({ before: null, after: { videoKey: YARD.key, index: 0 } })
    expect(neighbours(order, { videoKey: YARD.key, index: 0 })).toEqual({
      before: { videoKey: KITCHEN.key, index: 0 }, after: { videoKey: YARD.key, index: 5 },
    })
    expect(neighbours(order, { videoKey: YARD.key, index: 9 })).toEqual({ before: null, after: null })
  })

  it('goes on to the next frame left after deleting, else back', () => {
    const open = { videoKey: KITCHEN.key, index: 0 }
    expect(placeAfterDelete(order, new Set([frameId(open), `${YARD.key}/0`]), open)).toEqual({ videoKey: YARD.key, index: 5 })
    const last = { videoKey: YARD.key, index: 5 }
    expect(placeAfterDelete(order, new Set([frameId(last)]), last)).toEqual({ videoKey: YARD.key, index: 0 })
    expect(placeAfterDelete(order, new Set(order.map(frameId)), last)).toBeNull()
  })

  it('sends the deletes one video at a time, in list order', () => {
    const refs = [{ videoKey: 'a', index: 3 }, { videoKey: 'b', index: 1 }, { videoKey: 'a', index: 1 }]
    expect([...byVideo(refs)]).toEqual([['a', [3, 1]], ['b', [1]]])
  })
})

describe('video range', () => {
  const usable = [KITCHEN, YARD, video('c')]

  it('shows the open video along with the range, in the order of the video list', () => {
    expect(videosInRange(usable, { kind: 'current' }, YARD.key)).toEqual([YARD])
    expect(videosInRange(usable, { kind: 'all' }, YARD.key)).toEqual(usable)
    expect(videosInRange(usable, { kind: 'some', keys: ['c', KITCHEN.key] }, KITCHEN.key).map(entry => entry.key)).toEqual([KITCHEN.key, 'c'])
    expect(videosInRange(usable, { kind: 'some', keys: ['c', 'gone'] }, YARD.key).map(entry => entry.key)).toEqual([YARD.key, 'c'])
  })

  it('finds videos by name or key', () => {
    expect(videoMatches(KITCHEN, '厨房')).toBe(true)
    expect(videoMatches(KITCHEN, '3F2A')).toBe(true)
    expect(videoMatches(YARD, 'yard 厨房')).toBe(false)
    expect(videoMatches(YARD, ' ')).toBe(true)
  })
})
