import { describe, expect, it } from 'vitest'
import type { VideoLimits } from '../../entities/workspace'
import { intervalProblem, selectVideos, type UploadJob } from './queue'

const limits: VideoLimits = {
  extensions: ['mp4', 'mov'], maxVideoBytes: 100, maxFramesPerVideo: 50,
  defaultIntervalSeconds: 1, minIntervalSeconds: 0.01, maxIntervalSeconds: 3600,
}
const file = (name: string, size = 10) => new File([new Uint8Array(size)], name, { lastModified: 1 })
const job = (name: string, duration: number | null, status: UploadJob['status'] = 'pending'): UploadJob =>
  ({ id: name, file: file(name), url: '', duration, status, progress: 0, error: null, videoKey: null })

describe('selectVideos', () => {
  it('takes several videos at once and explains what it leaves out', () => {
    const queued = file('old.mp4')
    const { files, issues } = selectVideos(
      [file('a.mp4'), file('B.MOV'), file('a.mp4'), file('old.mp4'), file('empty.mp4', 0), file('big.mp4', 101), file('x.txt'), file('mp4')],
      [queued], limits,
    )
    expect(files.map(entry => entry.name)).toEqual(['a.mp4', 'B.MOV'])
    expect(issues.map(issue => issue.split('：')[0])).toEqual(['a.mp4', 'old.mp4', 'empty.mp4', 'big.mp4', 'x.txt', 'mp4'])
  })
})

describe('intervalProblem', () => {
  it('accepts a usable interval', () => {
    expect(intervalProblem(1, limits, [job('a.mp4', 50), job('b.mp4', null)])).toBeNull()
  })

  it('refuses values outside the limits', () => {
    for (const value of [0, -1, 3601, Number.NaN]) expect(intervalProblem(value, limits, [])).toContain('0.01')
  })

  it('names the longest video and an interval that works', () => {
    const jobs = [job('a.mp4', 60), job('long.mp4', 100), job('done.mp4', 9999, 'success')]
    const problem = intervalProblem(1, limits, jobs)
    expect(problem).toContain('long.mp4')
    expect(problem).toContain('2 秒以上')
    expect(intervalProblem(2, limits, jobs)).toBeNull()
  })
})
