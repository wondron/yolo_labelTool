import { describe, expect, it } from 'vitest'
import type { TrainExportJobWire } from '../../shared/api'
import {
  LOG_LIMIT, isTrainExportActive, secondsLeft, stripAnsi, toStartTrainRequest, toTrainExportJob, toTrainExportState,
  trainProgress, withJob, type TrainExportJob, type TrainExportState,
} from './model'

const DEFAULTS = {
  default_data_path: 'backend/data/data.yaml',
  default_project: 'runs',
  default_pretrained_weights: null,
  default_model_path: 'backend/config/model/yolo26.onnx',
}

function wire(patch: Partial<TrainExportJobWire> = {}): TrainExportJobWire {
  return {
    id: 'j1', kind: 'train', status: 'running', current_epoch: null, total_epochs: 10, metrics_note: null, error: null,
    data_path: null, run_dir: null, best_pt_path: null, last_pt_path: null, onnx_path: null, used_weights_path: null,
    log_tail: [], log_line_count: 0, log_truncated: false, ...patch,
  }
}

function job(patch: Partial<TrainExportJobWire> = {}): TrainExportJob {
  return toTrainExportJob(wire(patch))!
}

function state(patch: Partial<TrainExportJobWire> = {}, now = 0): TrainExportState {
  return toTrainExportState({ ok: true, defaults: DEFAULTS, job: wire(patch) }, null, now)!
}

describe('train-export log', () => {
  it('drops the colour codes ultralytics writes', () => {
    expect(stripAnsi('\u001b[34m\u001b[1mONNX:\u001b[0m export success')).toBe('ONNX: export success')
    const mapped = job({ log_tail: ['\u001b[1mResults saved to D:\\runs\u001b[0m'], error: '\u001b[31m任务失败\u001b[0m', log_line_count: 1 })
    expect(mapped.logTail).toEqual(['Results saved to D:\\runs'])
    expect(mapped.error).toBe('任务失败')
  })

  it('does not repeat lines when an answer carries the whole log again, as stopping does', () => {
    const before = state({ log_tail: ['a', 'b'], log_line_count: 2 })
    // DELETE answers with every line the backend still holds
    const after = withJob(before, job({ status: 'cancelling', log_tail: ['a', 'b', 'c'], log_line_count: 3 }))!
    expect(after.logLines).toEqual(['a', 'b', 'c'])
    expect(withJob(after, job({ status: 'cancelling', log_tail: ['a', 'b', 'c'], log_line_count: 3 }))!.logLines).toEqual(['a', 'b', 'c'])
    expect(after.logTruncated).toBe(false)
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

describe('train-export time left', () => {
  it('only counts epoch changes it saw happen', () => {
    // First seen mid-epoch 3: when epoch 3 started is unknown
    let current = state({ current_epoch: 3 }, 0)
    expect(current.epochSamples).toEqual([])
    current = withJob(current, job({ current_epoch: 3 }), undefined, 5_000)!
    current = withJob(current, job({ current_epoch: 4 }), undefined, 10_000)!
    expect(secondsLeft(current.epochSamples, 10, 10_000)).toBeNull() // one change says nothing about the pace
    current = withJob(current, job({ current_epoch: 5 }), undefined, 40_000)!
    // 30 s per epoch; epochs 5..10 are 6 epochs, 10 s of epoch 5 are gone
    expect(secondsLeft(current.epochSamples, 10, 50_000)).toBe(170)
    expect(secondsLeft(current.epochSamples, 10, 10_000_000)).toBe(0)
  })

  it('starts over for another job', () => {
    let current = state({ current_epoch: null }, 0)
    current = withJob(current, job({ current_epoch: 1 }), undefined, 1_000)!
    current = withJob(current, job({ current_epoch: 2 }), undefined, 2_000)!
    expect(current.epochSamples).toHaveLength(2)
    current = withJob(current, job({ id: 'j2', current_epoch: 1 }), undefined, 3_000)!
    expect(current.epochSamples).toEqual([])
  })

  it('reports the epochs done, not the one running', () => {
    expect(trainProgress(job({ current_epoch: 1, total_epochs: 4 }))).toBe(0)
    expect(trainProgress(job({ current_epoch: 3, total_epochs: 4 }))).toBe(0.5)
    expect(trainProgress(job({ current_epoch: null }))).toBeNull()
    expect(trainProgress(job({ kind: 'export' }))).toBeNull()
  })
})

describe('train-export model', () => {
  it('maps defaults and accumulates logs for the same job', () => {
    const first = toTrainExportState({
      ok: true,
      defaults: {
        default_data_path: 'backend/data/data.yaml',
        default_project: 'runs',
        default_pretrained_weights: null,
        default_model_path: 'backend/config/model/yolo26.onnx',
      },
      job: {
        id: 'j1', kind: 'train', status: 'running',
        current_epoch: 1, total_epochs: 100, metrics_note: null, error: null,
        data_path: 'backend/data/data.yaml', run_dir: 'runs/train', best_pt_path: null, last_pt_path: null,
        onnx_path: null, used_weights_path: null,
        log_tail: ['line-a'], log_line_count: 1, log_truncated: false,
      },
    })
    expect(first?.defaults.defaultDataPath).toBe('backend/data/data.yaml')
    expect(first?.logLines).toEqual(['line-a'])

    const second = toTrainExportState({
      ok: true,
      defaults: first!.defaults && {
        default_data_path: 'backend/data/data.yaml',
        default_project: 'runs',
        default_pretrained_weights: null,
        default_model_path: 'backend/config/model/yolo26.onnx',
      },
      job: {
        ...{
          id: 'j1', kind: 'train', status: 'running',
          current_epoch: 2, total_epochs: 100, metrics_note: null, error: null,
          data_path: 'backend/data/data.yaml', run_dir: 'runs/train', best_pt_path: null, last_pt_path: null,
          onnx_path: null, used_weights_path: null,
          log_tail: ['line-b'], log_line_count: 2, log_truncated: false,
        },
      },
    }, first)
    expect(second?.job?.currentEpoch).toBe(2)
    expect(second?.logLines).toEqual(['line-a', 'line-b'])
  })

  it('resets logs when the job id changes', () => {
    const previous = toTrainExportState({
      ok: true,
      defaults: {
        default_data_path: 'backend/data/data.yaml',
        default_project: 'runs',
        default_pretrained_weights: null,
        default_model_path: 'backend/config/model/yolo26.onnx',
      },
      job: {
        id: 'old', kind: 'train', status: 'finished',
        current_epoch: 100, total_epochs: 100, metrics_note: null, error: null,
        data_path: null, run_dir: null, best_pt_path: 'runs/train/weights/best.pt', last_pt_path: null,
        onnx_path: null, used_weights_path: null,
        log_tail: ['old-line'], log_line_count: 1, log_truncated: false,
      },
    })
    const next = toTrainExportState({
      ok: true,
      defaults: {
        default_data_path: 'backend/data/data.yaml',
        default_project: 'runs',
        default_pretrained_weights: null,
        default_model_path: 'backend/config/model/yolo26.onnx',
      },
      job: {
        id: 'new', kind: 'export', status: 'starting',
        current_epoch: null, total_epochs: null, metrics_note: null, error: null,
        data_path: null, run_dir: null, best_pt_path: null, last_pt_path: null,
        onnx_path: null, used_weights_path: 'runs/train/weights/best.pt',
        log_tail: ['export'], log_line_count: 1, log_truncated: false,
      },
    }, previous)
    expect(next?.logLines).toEqual(['export'])
  })

  it('omits empty batch and model, and does not send project/name/exist_ok', () => {
    expect(toStartTrainRequest({
      data: 'backend/data/data.yaml', epochs: 100, device: '0', model: '', imgsz: 640, batch: '', name: 'train', project: '', existOk: false,
    })).toEqual({
      data: 'backend/data/data.yaml', epochs: 100, device: '0', model: null, imgsz: 640, batch: null,
    })
  })

  it('accepts null default_pretrained_weights and relative product paths', () => {
    const mapped = toTrainExportState({
      ok: true,
      defaults: DEFAULTS,
      job: wire({
        status: 'finished',
        run_dir: 'runs/train',
        best_pt_path: 'runs/train/weights/best.pt',
        last_pt_path: 'runs/train/weights/last.pt',
        data_path: 'backend/data/data.yaml',
      }),
    })!
    expect(mapped.defaults.defaultPretrainedWeights).toBeNull()
    expect(mapped.defaults.defaultModelPath).toBe('backend/config/model/yolo26.onnx')
    expect(mapped.defaults.defaultProject).toBe('runs')
    expect(mapped.job?.runDir).toBe('runs/train')
    expect(mapped.job?.bestPtPath).toBe('runs/train/weights/best.pt')
    expect(JSON.stringify(mapped)).not.toMatch(/[A-Za-z]:\\/)
  })

  it('treats starting, running and cancelling as active', () => {
    expect(isTrainExportActive({ status: 'starting' } as never)).toBe(true)
    expect(isTrainExportActive({ status: 'running' } as never)).toBe(true)
    expect(isTrainExportActive({ status: 'cancelling' } as never)).toBe(true)
    expect(isTrainExportActive({ status: 'finished' } as never)).toBe(false)
    expect(isTrainExportActive(null)).toBe(false)
  })
})
