import { checked, requestJson } from '../../shared/api'
import {
  toApplyDefaultOnnxResult, toStartExportRequest, toStartTrainRequest, toTrainExportJob, toTrainExportState,
  type ApplyDefaultOnnxResult, type ExportParams, type TrainExportJob, type TrainExportState, type TrainParams,
} from './model'

/** Defaults, latest job, and (when sinceLine > 0) incremental log lines merged via previous. */
export async function getTrainExport(
  sinceLine?: number,
  previous?: TrainExportState | null,
  signal?: AbortSignal,
): Promise<TrainExportState> {
  const action = '读取训练与导出状态'
  const path = sinceLine !== undefined && sinceLine > 0
    ? `/api/train-export?${new URLSearchParams({ since_line: String(sinceLine) })}`
    : '/api/train-export'
  return checked(toTrainExportState(await requestJson(path, { signal, action }), previous ?? null), action)
}

export async function startTrain(params: TrainParams): Promise<TrainExportJob> {
  const action = '开始训练'
  return checked(toTrainExportJob((await requestJson('/api/train-export/train', {
    method: 'POST', json: toStartTrainRequest(params), action,
  }) as { job?: unknown }).job), action)
}

export async function startExport(params: ExportParams): Promise<TrainExportJob> {
  const action = '开始导出'
  return checked(toTrainExportJob((await requestJson('/api/train-export/export', {
    method: 'POST', json: toStartExportRequest(params), action,
  }) as { job?: unknown }).job), action)
}

export async function stopTrainExport(): Promise<TrainExportJob | null> {
  const action = '停止训练或导出'
  const body = await requestJson('/api/train-export', { method: 'DELETE', action }) as { job?: unknown }
  if (body.job === null || body.job === undefined) return null
  return checked(toTrainExportJob(body.job), action)
}

export async function applyDefaultOnnx(onnxPath: string, updateWorkspaceModelPath = true): Promise<ApplyDefaultOnnxResult> {
  const action = '覆盖默认模型'
  return checked(toApplyDefaultOnnxResult(await requestJson('/api/train-export/default-onnx', {
    method: 'POST',
    json: { onnx_path: onnxPath, update_workspace_model_path: updateWorkspaceModelPath },
    action,
  })), action)
}
