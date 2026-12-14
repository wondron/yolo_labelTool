import { describe, expect, it } from 'vitest'
import type { VideoItemWire } from '../../shared/api'
import { isLowconfVideo, isUncertainVideo, pictureSourceText, toDeletedFrames, toVideo } from './model'

const VIDEO: VideoItemWire = {
  key: '厨房_01_3f2a9c1e', name: '厨房 01.mp4', size_bytes: 1024, width: 320, height: 180, fps: 10,
  duration_seconds: 5, interval_seconds: 1, imported_at: '2026-12-07T10:00:00+00:00', status: 'ready', progress: 1,
  added: null, error: null, warning: null, frame_count: 2, done_count: 0, suggested_count: 0, skipped_count: 0,
  cover_index: 0,
}

describe('deleting frames', () => {
  it('reads the count and the video after deleting', () => {
    const result = toDeletedFrames({ ok: true, deleted: 3, video: VIDEO })!
    expect(result.deleted).toBe(3)
    expect(result.video.key).toBe(VIDEO.key)
    expect(result.video.frameCount).toBe(2)
  })

  it('rejects a body that is not the contract', () => {
    expect(toDeletedFrames({ ok: true, deleted: -1, video: VIDEO })).toBeNull()
    expect(toDeletedFrames({ ok: true, deleted: 3 })).toBeNull()
  })
})

describe('打地鼠存下的画面', () => {
  it('reads where the pictures came from', () => {
    const lowconf = toVideo({ ...VIDEO, source: 'whack_lowconf' })!
    const uncertain = toVideo({ ...VIDEO, source: 'whack_uncertain' })!
    const imported = toVideo(VIDEO)!
    expect([lowconf.source, uncertain.source, imported.source]).toEqual(['whack_lowconf', 'whack_uncertain', null])
    expect([isLowconfVideo(uncertain), isUncertainVideo(uncertain), isUncertainVideo(lowconf)]).toEqual([false, true, false])
    expect([pictureSourceText(lowconf), pictureSourceText(uncertain), pictureSourceText(imported)])
      .toEqual(['打地鼠低置信度截图', '打地鼠不确定的画面', null])
  })

  it('takes a source it does not know for an imported video', () => {
    expect(toVideo({ ...VIDEO, source: 'something_else' as never })!.source).toBeNull()
  })

  it('「保留数据」存下的片段照旧和导入的视频一样显示', () => {
    const clip = toVideo({ ...VIDEO, source: 'whack_clip' })!
    expect(clip.source).toBeNull()
    expect([isLowconfVideo(clip), isUncertainVideo(clip), pictureSourceText(clip)]).toEqual([false, false, null])
  })
})
