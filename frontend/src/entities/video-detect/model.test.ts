import { describe, expect, it } from 'vitest'
import type { VideoDetectJobWire } from '../../shared/api'
import {
  LOG_LIMIT, detectProgress, isPackaging, isVideoDetectActive, jobTitle, toStartVideoDetectRequest, toVideoDetectJob,
  toVideoDetectState, withJob, type VideoDetectJob, type VideoDetectState,
} from './model'

const DEFAULTS = {
  model_source: 'default' as const,
  model_name: 'yolo26.onnx',
  confidence: 0.25,
  max_video_bytes: 10737418240,
  extensions: ['mp4', 'mov'],
}

function wire(patch: Partial<VideoDetectJobWire> = {}): VideoDetectJobWire {
  return {
    id: 'j1',
    status: 'running',
    current_frame: 3,
    total_frames: 10,
    boxes_total: 5,
    error: null,
    source_id: 'vdsrc_1',
    source_name: 'demo.mp4',
    model_source: 'default',
    model_name: 'yolo26.onnx',
    confidence: 0.25,
    device: 'CPU',
    result_ready: false,
    result_name: null,
    result_media_type: null,
    result_url: null,
    download_url: null,
    log_tail: [],
    log_line_count: 0,
    log_truncated: false,
    ...patch,
  }
}

function job(patch: Partial<VideoDetectJobWire> = {}): VideoDetectJob {
  return toVideoDetectJob(wire(patch))!
}

function state(patch: Partial<VideoDetectJobWire> = {}): VideoDetectState {
  return toVideoDetectState({ ok: true, defaults: DEFAULTS, source: null, job: wire(patch) }, null)!
}

describe('video-detect mapping', () => {
  it('maps defaults, source and job without absolute paths', () => {
    const mapped = toVideoDetectState({
      ok: true,
      defaults: DEFAULTS,
      source: {
        id: 'vdsrc_1', name: 'demo.mp4', size_bytes: 1024, width: 640, height: 480, fps: 25, duration_seconds: 1.2,
      },
      job: wire({
        result_ready: true,
        result_name: 'demo.detected.mp4',
        result_media_type: 'video/mp4',
        result_url: '/api/video-detect/result',
        download_url: '/api/video-detect/result/download',
        status: 'finished',
        current_frame: 10,
        total_frames: 10,
      }),
    })!
    expect(mapped.defaults.modelName).toBe('yolo26.onnx')
    expect(mapped.defaults.modelSource).toBe('default')
    expect(mapped.source?.name).toBe('demo.mp4')
    expect(mapped.job?.resultUrl).toBe('/api/video-detect/result')
    expect(mapped.job?.downloadUrl).toBe('/api/video-detect/result/download')
    expect(JSON.stringify(mapped)).not.toMatch(/[A-Za-z]:\\/)
    expect(JSON.stringify(mapped)).not.toContain('file://')
  })

  it('builds a start body with only contract fields', () => {
    expect(toStartVideoDetectRequest({ sourceId: 'vdsrc_1', confidence: 0.4, modelPath: null })).toEqual({
      source_id: 'vdsrc_1', confidence: 0.4, model_path: null,
    })
    expect(toStartVideoDetectRequest({ sourceId: 'vdsrc_1' })).toEqual({ source_id: 'vdsrc_1' })
  })
})

describe('video-detect logs', () => {
  it('does not repeat lines when an answer carries the whole log again', () => {
    const before = state({ log_tail: ['a', 'b'], log_line_count: 2 })
    const after = withJob(before, job({ status: 'cancelling', log_tail: ['a', 'b', 'c'], log_line_count: 3 }))!
    expect(after.logLines).toEqual(['a', 'b', 'c'])
    expect(withJob(after, job({ status: 'cancelling', log_tail: ['a', 'b', 'c'], log_line_count: 3 }))!.logLines)
      .toEqual(['a', 'b', 'c'])
  })

  it('marks the log incomplete when lines were dropped before they were read', () => {
    const before = state({ log_tail: ['a'], log_line_count: 1 })
    const after = withJob(before, job({ log_tail: ['x', 'y'], log_line_count: 9 }))!
    expect(after.logLines).toEqual(['a', 'x', 'y'])
    expect(after.logTruncated).toBe(true)
  })

  it('keeps only the latest lines of a long job', () => {
    let current = state({ log_tail: [], log_line_count: 0 })
    for (let count = 1; count <= LOG_LIMIT + 5; count++) {
      current = withJob(current, job({ log_tail: [`line ${count}`], log_line_count: count }))!
    }
    expect(current.logLines).toHaveLength(LOG_LIMIT)
    expect(current.logLines[0]).toBe('line 6')
    expect(current.logTruncated).toBe(true)
  })
})

describe('video-detect progress copy', () => {
  it('treats starting/running/cancelling as active', () => {
    expect(isVideoDetectActive(job({ status: 'starting' }))).toBe(true)
    expect(isVideoDetectActive(job({ status: 'running' }))).toBe(true)
    expect(isVideoDetectActive(job({ status: 'cancelling' }))).toBe(true)
    expect(isVideoDetectActive(job({ status: 'finished' }))).toBe(false)
  })

  it('uses packaging copy when frames are full but status is still running', () => {
    const packaging = job({ status: 'running', current_frame: 10, total_frames: 10 })
    expect(isPackaging(packaging)).toBe(true)
    expect(jobTitle(packaging)).toBe('正在生成结果视频…')
    expect(jobTitle(job({ status: 'running', current_frame: 3, total_frames: 10 }))).toBe('正在检测')
    expect(detectProgress(packaging)).toBe(1)
  })
})
