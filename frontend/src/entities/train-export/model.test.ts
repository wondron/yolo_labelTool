import { describe, expect, it } from 'vitest'
import { isTrainExportActive, toStartTrainRequest, toTrainExportState } from './model'

describe('train-export model', () => {
  it('maps defaults and accumulates logs for the same job', () => {
    const first = toTrainExportState({
      ok: true,
      defaults: {
        default_data_path: 'D:/data/data.yaml',
        default_project: 'D:/runs',
        default_pretrained_weights: 'D:/yolo26n.pt',
        default_model_path: 'D:/model/yolo26.onnx',
      },
      job: {
        id: 'j1', kind: 'train', status: 'running',
        current_epoch: 1, total_epochs: 100, metrics_note: null, error: null,
        data_path: 'D:/data/data.yaml', run_dir: 'D:/runs/train', best_pt_path: null, last_pt_path: null,
        onnx_path: null, used_weights_path: null,
        log_tail: ['line-a'], log_line_count: 1, log_truncated: false,
      },
    })
    expect(first?.defaults.defaultDataPath).toBe('D:/data/data.yaml')
    expect(first?.logLines).toEqual(['line-a'])

    const second = toTrainExportState({
      ok: true,
      defaults: first!.defaults && {
        default_data_path: 'D:/data/data.yaml',
        default_project: 'D:/runs',
        default_pretrained_weights: 'D:/yolo26n.pt',
        default_model_path: 'D:/model/yolo26.onnx',
      },
      job: {
        ...{
          id: 'j1', kind: 'train', status: 'running',
          current_epoch: 2, total_epochs: 100, metrics_note: null, error: null,
          data_path: 'D:/data/data.yaml', run_dir: 'D:/runs/train', best_pt_path: null, last_pt_path: null,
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
        default_data_path: 'D:/data/data.yaml',
        default_project: 'D:/runs',
        default_pretrained_weights: 'D:/yolo26n.pt',
        default_model_path: 'D:/model/yolo26.onnx',
      },
      job: {
        id: 'old', kind: 'train', status: 'finished',
        current_epoch: 100, total_epochs: 100, metrics_note: null, error: null,
        data_path: null, run_dir: null, best_pt_path: 'D:/best.pt', last_pt_path: null,
        onnx_path: null, used_weights_path: null,
        log_tail: ['old-line'], log_line_count: 1, log_truncated: false,
      },
    })
    const next = toTrainExportState({
      ok: true,
      defaults: {
        default_data_path: 'D:/data/data.yaml',
        default_project: 'D:/runs',
        default_pretrained_weights: 'D:/yolo26n.pt',
        default_model_path: 'D:/model/yolo26.onnx',
      },
      job: {
        id: 'new', kind: 'export', status: 'starting',
        current_epoch: null, total_epochs: null, metrics_note: null, error: null,
        data_path: null, run_dir: null, best_pt_path: null, last_pt_path: null,
        onnx_path: null, used_weights_path: 'D:/best.pt',
        log_tail: ['export'], log_line_count: 1, log_truncated: false,
      },
    }, previous)
    expect(next?.logLines).toEqual(['export'])
  })

  it('omits empty batch and model in the train request', () => {
    expect(toStartTrainRequest({
      data: 'D:/data.yaml', epochs: 100, device: '0', model: '', imgsz: 640, batch: '', name: 'train', project: '', existOk: false,
    })).toEqual({
      data: 'D:/data.yaml', epochs: 100, device: '0', model: null, imgsz: 640, batch: null, name: 'train', project: null, exist_ok: false,
    })
  })

  it('treats starting, running and cancelling as active', () => {
    expect(isTrainExportActive({ status: 'starting' } as never)).toBe(true)
    expect(isTrainExportActive({ status: 'running' } as never)).toBe(true)
    expect(isTrainExportActive({ status: 'cancelling' } as never)).toBe(true)
    expect(isTrainExportActive({ status: 'finished' } as never)).toBe(false)
    expect(isTrainExportActive(null)).toBe(false)
  })
})
