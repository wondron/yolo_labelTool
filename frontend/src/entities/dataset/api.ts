import { checked, requestJson, type BuildDatasetRequestWire } from '../../shared/api'
import { toDatasetSummary, type DatasetSummary, type SplitMode } from './model'

export interface BuildDatasetOptions {
  videoKeys: string[]
  split: SplitMode
  /** 0.01..0.5 */
  valRatio: number
}

/** Writes data.yaml, train.txt and val.txt into the save directory, replacing earlier ones. */
export async function buildDataset({ videoKeys, split, valRatio }: BuildDatasetOptions): Promise<DatasetSummary> {
  const action = '生成数据集'
  const json: BuildDatasetRequestWire = { video_keys: videoKeys, split, val_ratio: valRatio }
  return checked(toDatasetSummary(await requestJson('/api/dataset', { method: 'POST', json, action })), action)
}
