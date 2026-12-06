import { describe, expect, it } from 'vitest'
import type { DetectTapJobWire } from '../../shared/api'
import {
  isDetectTapActive, isDeviceReady, jobTitle, tapProgress, toDetectTapState, toRunRequest, withJob,
  type DetectTapJob, type DetectTapState,
} from './model'

const DEFAULTS = {
  model_source: 'default' as const,
  model_name: 'yolo26.onnx',
  model_path: 'backend/config/model/yolo26.onnx',
  confidence: 0.25,
  tap_interval_ms: 800,
  max_taps: 50,
  mode: 'rescan' as const,
  confidence_min: 0.01,
  confidence_max: 0.99,
  tap_interval_ms_min: 100,
  tap_interval_ms_max: 10000,
  max_taps_min: 1,
  max_taps_max: 500,
}

const DEVICE = {
  adb_available: true,
  connected: true,
  serial: 'ABCD',
  transport: 'usb' as const,
  state: 'device',
  product: 'nabu',
  model: 'Pad',
  wm_size_width: 1600,
  wm_size_height: 2560,
  wm_density: 360,
  capture_width: null,
  capture_height: null,
}

function wire(patch: Partial<DetectTapJobWire> = {}): DetectTapJobWire {
  return {
    id: 'j1',
    status: 'running',
    mode: 'rescan',
    class_ids: [0, 1],
    class_names: ['老鼠', '按钮'],
    confidence: 0.25,
    tap_interval_ms: 800,
    max_taps: 50,
    taps_done: 3,
    current_step: 'tapping',
    last_tap: { class_id: 0, class_name: '老鼠', tap_x: 320, tap_y: 896, confidence: 0.91 },
    model_source: 'default',
    model_name: 'yolo26.onnx',
    preview_id: 'dtprev_1',
    device_serial: 'ABCD',
    error: null,
    log_tail: [],
    log_line_count: 0,
    log_truncated: false,
    started_at: null,
    finished_at: null,
    ...patch,
  }
}

function job(patch: Partial<DetectTapJobWire> = {}): DetectTapJob {
  return toDetectTapState({ ok: true, defaults: DEFAULTS, device: DEVICE, preview: null, job: wire(patch) })!.job!
}

function state(patch: Partial<DetectTapJobWire> = {}): DetectTapState {
  return toDetectTapState({ ok: true, defaults: DEFAULTS, device: DEVICE, preview: null, job: wire(patch) })!
}

describe('detect-tap mapping', () => {
  it('maps relative defaults and never requires a drive letter', () => {
    const mapped = toDetectTapState({
      ok: true,
      defaults: DEFAULTS,
      device: DEVICE,
      preview: {
        id: 'dtprev_1',
        created_at: '2026-12-05T10:00:00-07:00',
        image_url: '/api/detect-tap/preview/image',
        media_type: 'image/jpeg',
        capture_width: 1600,
        capture_height: 2560,
        wm_size_width: 1600,
        wm_size_height: 2560,
        scale_x: 1,
        scale_y: 1,
        model_source: 'default',
        model_name: 'yolo26.onnx',
        confidence: 0.25,
        detections: [{
          class_id: 0, class_name: '老鼠', confidence: 0.91,
          x1: 0.1, y1: 0.2, x2: 0.3, y2: 0.5, center_x: 0.2, center_y: 0.35,
          tap_x: 320, tap_y: 896, selected: true,
        }],
      },
      job: null,
    })!
    expect(mapped.defaults.modelName).toBe('yolo26.onnx')
    expect(mapped.defaults.modelPath).toBe('backend/config/model/yolo26.onnx')
    expect(mapped.preview?.imageUrl).toBe('/api/detect-tap/preview/image')
    expect(mapped.preview?.detections[0]?.className).toBe('老鼠')
    expect(JSON.stringify(mapped)).not.toMatch(/[A-Za-z]:\\/)
    expect(JSON.stringify(mapped)).not.toContain('file://')
  })

  it('builds a run body with class_ids and no client tap coordinates', () => {
    expect(toRunRequest({
      classIds: [0, 2],
      confidence: 0.3,
      mode: 'rescan',
      previewId: 'dtprev_1',
    })).toEqual({
      class_ids: [0, 2],
      confidence: 0.3,
      mode: 'rescan',
      preview_id: 'dtprev_1',
    })
    const body = toRunRequest({ classIds: [1] })
    expect(body).not.toHaveProperty('tap_x')
    expect(body).not.toHaveProperty('tap_y')
    expect(body).not.toHaveProperty('adb')
  })
})

describe('detect-tap job helpers', () => {
  it('treats starting/running/cancelling as active', () => {
    expect(isDetectTapActive(job({ status: 'starting' }))).toBe(true)
    expect(isDetectTapActive(job({ status: 'running' }))).toBe(true)
    expect(isDetectTapActive(job({ status: 'cancelling' }))).toBe(true)
    expect(isDetectTapActive(job({ status: 'finished' }))).toBe(false)
  })

  it('maps current_step titles and tap progress', () => {
    expect(jobTitle(job({ status: 'running', current_step: 'waiting' }))).toBe('等待间隔…')
    expect(jobTitle(job({ status: 'running', current_step: 'tapping' }))).toBe('正在点击…')
    expect(tapProgress(job({ taps_done: 25, max_taps: 50 }))).toBe(0.5)
  })

  it('accumulates logs without repeating full tails', () => {
    const before = state({ log_tail: ['a', 'b'], log_line_count: 2 })
    const after = withJob(before, job({ log_tail: ['a', 'b', 'c'], log_line_count: 3 }))!
    expect(after.logLines).toEqual(['a', 'b', 'c'])
  })

  it('marks device ready only for adb + state device', () => {
    expect(isDeviceReady(state().device)).toBe(true)
    const mapped = toDetectTapState({
      ok: true, defaults: DEFAULTS,
      device: { ...DEVICE, connected: false, state: 'unauthorized' },
      preview: null, job: null,
    })!
    expect(isDeviceReady(mapped.device)).toBe(false)
  })
})
