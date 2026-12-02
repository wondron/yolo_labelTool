import type { BuildDatasetResponseWire, DatasetClassWire, SplitModeWire, SplitStatsWire } from '../../shared/api'
import { asCount, asText, untrusted } from '../../shared/lib'

export type SplitMode = SplitModeWire

export interface SplitStats {
  images: number
  /** Images without objects. */
  backgrounds: number
  boxes: number
}

export interface DatasetClass {
  id: number
  name: string
  /** Boxes in the training set. */
  train: number
  /** Boxes in the validation set. */
  val: number
}

export interface DatasetSummary {
  yamlPath: string
  train: SplitStats
  val: SplitStats
  classes: DatasetClass[]
}

function toStats(value: unknown): SplitStats | null {
  const body = untrusted<SplitStatsWire>(value)
  const images = asCount(body?.images)
  if (!body || images === null) return null
  return { images, backgrounds: asCount(body.backgrounds) ?? 0, boxes: asCount(body.boxes) ?? 0 }
}

export function toDatasetSummary(value: unknown): DatasetSummary | null {
  const body = untrusted<BuildDatasetResponseWire>(value)
  const yamlPath = asText(body?.yaml_path)
  const train = toStats(body?.train)
  const val = toStats(body?.val)
  if (!body || !yamlPath || !train || !val || !Array.isArray(body.classes)) return null
  return {
    yamlPath,
    train,
    val,
    classes: body.classes.flatMap(entry => {
      const item = untrusted<DatasetClassWire>(entry)
      const id = asCount(item?.id)
      const name = asText(item?.name)
      return item && id !== null && name
        ? [{ id, name, train: asCount(item.train) ?? 0, val: asCount(item.val) ?? 0 }]
        : []
    }),
  }
}

/** Classes the model cannot learn, or whose result cannot be measured. */
export function datasetWarnings({ classes }: Pick<DatasetSummary, 'classes'>): string[] {
  const list = (entries: DatasetClass[]) => entries.map(entry => `「${entry.name}」`).join('、')
  const unused = classes.filter(entry => entry.train === 0 && entry.val === 0)
  const noTrain = classes.filter(entry => entry.train === 0 && entry.val > 0)
  const noVal = classes.filter(entry => entry.train > 0 && entry.val === 0)
  return [
    ...(noTrain.length ? [`${list(noTrain)} 只出现在验证集，模型学不到；可以换一种划分方式。`] : []),
    ...(noVal.length ? [`${list(noVal)} 在验证集里没有框，这个类别的精度测不出来；可以换一种划分方式或提高验证集占比。`] : []),
    ...(unused.length ? [`${list(unused)} 还没有标注框。`] : []),
  ]
}

/** One line for the terminal. Quotes, because the path may contain spaces. */
export function trainCommand(yamlPath: string): string {
  return `yolo detect train model=yolo26n.pt data="${yamlPath}" epochs=100 imgsz=640`
}
