import { useState, type InputHTMLAttributes, type ReactNode } from 'react'
import { CheckCircle2, FileOutput, Info, LoaderCircle, Play } from 'lucide-react'
import { EXPORT_COMMAND } from '../../entities/auto-label'
import { trainCommand, type DatasetSummary } from '../../entities/dataset'
import { isTrainExportActive, startExport, startTrain, withJob } from '../../entities/train-export'
import { errorMessage } from '../../shared/api'
import { Command } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import {
  exportSettingsProblem, toExportParams, toTrainParams, trainSettingsProblem, type TrainSettings,
} from './settings'

/** Where the training data comes from. */
export type DatasetSource =
  /** Generated on this visit, with the videos and split now chosen. */
  | { state: 'fresh'; summary: DatasetSummary }
  /** Generated, then the choice changed; or not generated on this visit. Training generates it first. */
  | { state: 'stale' | 'none' }
  | { state: 'blocked'; reason: string }

function NumberInput({ value, onValue, ...rest }: { value: number; onValue: (value: number) => void }
  & Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'type'>) {
  return <input type="number" {...rest} value={Number.isNaN(value) ? '' : value} onChange={event => onValue(event.target.valueAsNumber)} />
}

function SourceLine({ dataset, yamlPath }: { dataset: DatasetSource; yamlPath: string }) {
  if (dataset.state === 'fresh') {
    const { train, val } = dataset.summary
    return <p className="ds-source ds-source-ready"><CheckCircle2 size={15} />
      <span>用刚生成的数据集：训练集 {train.images} 张 · 验证集 {val.images} 张 <code title={yamlPath}>{yamlPath}</code></span></p>
  }
  const text = dataset.state === 'blocked'
    ? dataset.reason
    : dataset.state === 'stale'
      ? '勾选的视频或划分方式改过了，开始训练前会按现在的选择重新生成数据集。'
      : '开始训练前会按上面勾选的视频和右侧的划分方式生成数据集，用上最新的标注。'
  return <p className={`ds-source ${dataset.state === 'blocked' ? 'ds-source-blocked' : ''}`}><Info size={15} /><span>{text}</span></p>
}

/** The two forms: train on the dataset, export weights to ONNX. Progress and results show in TrainExportStatus. */
export function TrainExportPanel({ settings, onSettings, dataset, yamlPath, onPrepareDataset, generating, onStarted }: {
  settings: TrainSettings
  onSettings: (patch: Partial<TrainSettings>) => void
  dataset: DatasetSource
  /** The data.yaml training reads. */
  yamlPath: string
  /** Writes the dataset of the current choice; rejects with the reason. */
  onPrepareDataset: () => Promise<DatasetSummary>
  generating: boolean
  /** A job was accepted: its progress is worth looking at. */
  onStarted: () => void
}) {
  const { trainExport, setTrainExport, refreshTrainExport } = useWorkbench()
  const job = trainExport?.job ?? null
  const defaults = trainExport?.defaults ?? null
  const active = isTrainExportActive(job)
  const [starting, setStarting] = useState<'train' | 'export' | null>(null)
  const [error, setError] = useState<{ step: 'train' | 'export'; message: string } | null>(null)
  // Only what the user typed: the weights of a finished training are offered without filling this in,
  // so a later training is never exported with the weights of an earlier one
  const [exportModel, setExportModel] = useState('')

  const trainProblem = trainSettingsProblem(settings)
  const latestTrain = job?.kind === 'train' ? job : null
  const onlyLast = latestTrain && !latestTrain.bestPtPath && latestTrain.lastPtPath ? latestTrain.lastPtPath : null
  const exportWeights = exportModel.trim() || latestTrain?.bestPtPath || ''
  const exportBlocked = onlyLast !== null && !exportModel.trim()
  const fresh = dataset.state === 'fresh'

  async function run(step: 'train' | 'export', start: () => Promise<void>) {
    setStarting(step)
    setError(null)
    try {
      await start()
      onStarted()
      await refreshTrainExport()
    } catch (cause) {
      setError({ step, message: errorMessage(cause) })
    } finally {
      setStarting(null)
    }
  }

  const runTrain = () => run('train', async () => {
    const data = dataset.state === 'fresh' ? dataset.summary.yamlPath : (await onPrepareDataset()).yamlPath
    const next = await startTrain(toTrainParams(settings, data))
    setTrainExport(current => withJob(current, next))
    setExportModel('')
    // The ONNX should take the size the model was trained at
    onSettings({ exportImgsz: settings.imgsz })
  })

  const runExport = () => run('export', async () => {
    const next = await startExport(toExportParams(settings, exportWeights))
    setTrainExport(current => withJob(current, next))
  })

  let trainLabel: ReactNode = fresh ? '开始训练' : '生成数据集并训练'
  if (starting === 'train') trainLabel = generating ? '正在生成数据集…' : '正在启动…'
  else if (active && job?.kind === 'train') trainLabel = '正在训练…'
  const trainDisabled = starting !== null || active || dataset.state === 'blocked' || trainProblem !== null || generating
  const exportProblem = exportSettingsProblem(settings)
  const exportDisabled = starting !== null || active || exportBlocked || exportProblem !== null

  let exportSource: ReactNode
  if (exportModel.trim()) exportSource = <>导出指定的权重 <code title={exportModel}>{exportModel}</code></>
  else if (latestTrain?.bestPtPath) exportSource = <>导出这次训练的 best.pt <code title={latestTrain.bestPtPath}>{latestTrain.bestPtPath}</code></>
  else if (onlyLast) {
    exportSource = <>这次训练没有写出 best.pt。<button type="button" className="mg-text-button" disabled={active}
      onClick={() => setExportModel(onlyLast)}>改用 last.pt</button>，或在高级参数里指定权重。</>
  } else exportSource = '不指定权重时，导出输出目录里最近一次训练的 best.pt。'

  return <section className="mg-panel ds-flow" aria-label="训练与导出">
    <div className="mg-panel-heading">
      <h2>训练与导出</h2>
      <span className="mg-toolbar-summary">在这台电脑上训练 YOLO26，导出的 ONNX 可以直接用于自动标注</span>
    </div>

    <section className="ds-step" aria-label="训练">
      <header className="ds-step-head"><span className="ds-step-index">1</span><h3>训练</h3></header>
      <SourceLine dataset={dataset} yamlPath={yamlPath} />

      <div className="ds-train-grid">
        <label className="mg-field">训练轮数
          <NumberInput min={1} step={1} value={settings.epochs} disabled={active} onValue={epochs => onSettings({ epochs })} />
          <small>先用 30～100 轮看效果，不够再加</small>
        </label>
        <label className="mg-field">设备
          <input type="text" list="ds-devices" value={settings.device} disabled={active} maxLength={32}
            onChange={event => onSettings({ device: event.target.value })} />
          <small>显卡编号，如 0；没有显卡填 cpu</small>
        </label>
        <datalist id="ds-devices"><option value="0" /><option value="1" /><option value="0,1" /><option value="cpu" /></datalist>
      </div>

      <details className="ds-advanced">
        <summary>高级参数</summary>
        <div className="ds-advanced-body">
          <label className="mg-field">预训练权重
            <input type="text" value={settings.model} disabled={active} placeholder={defaults?.defaultPretrainedWeights ?? '留空用默认'}
              onChange={event => onSettings({ model: event.target.value })} />
            <small>留空用默认的 yolo26n.pt；也可以填上次训练的 best.pt 接着学</small>
          </label>
          <div className="ds-advanced-row">
            <label className="mg-field">图像边长
              <NumberInput min={32} step={32} value={settings.imgsz} disabled={active} onValue={imgsz => onSettings({ imgsz })} />
            </label>
            <label className="mg-field">批次大小
              <input type="text" inputMode="numeric" value={settings.batch} disabled={active} placeholder="留空自动"
                onChange={event => onSettings({ batch: event.target.value })} />
            </label>
            <label className="mg-field">运行名称
              <input type="text" value={settings.name} disabled={active} maxLength={200} onChange={event => onSettings({ name: event.target.value })} />
            </label>
          </div>
          <label className="mg-field">输出目录
            <input type="text" value={settings.project} disabled={active} placeholder={defaults?.defaultProject ?? '留空用默认'}
              onChange={event => onSettings({ project: event.target.value })} />
          </label>
          <label className="ds-check">
            <input type="checkbox" checked={settings.existOk} disabled={active} onChange={event => onSettings({ existOk: event.target.checked })} />
            覆盖同名运行
          </label>
          <small className="ds-hint">不勾选时，同名目录已存在会自动改名为 {settings.name.trim() || 'train'}2、{settings.name.trim() || 'train'}3…，实际位置以训练开始后显示的为准。</small>
        </div>
      </details>

      {trainProblem && <p className="ds-field-error" role="alert">{trainProblem}</p>}
      {error?.step === 'train' && <p className="ds-field-error" role="alert">{error.message}</p>}
      <div className="ds-actions">
        <button type="button" className="mg-btn mg-primary" disabled={trainDisabled} onClick={() => void runTrain()}>
          {starting === 'train' || (active && job?.kind === 'train') ? <LoaderCircle size={16} className="spin" /> : <Play size={15} />}
          {trainLabel}
        </button>
        {active && job?.kind === 'export' && <span className="ds-hint">正在导出，完成后才能训练。</span>}
      </div>
    </section>

    <section className="ds-step" aria-label="导出 ONNX">
      <header className="ds-step-head"><span className="ds-step-index">2</span><h3>导出 ONNX</h3></header>
      <p className="ds-step-note">{exportSource}</p>
      <details className="ds-advanced">
        <summary>高级导出参数</summary>
        <div className="ds-advanced-body">
          <label className="mg-field">权重文件
            <input type="text" value={exportModel} disabled={active} placeholder={latestTrain?.bestPtPath ?? '留空：最近一次训练的 best.pt'}
              onChange={event => setExportModel(event.target.value)} />
          </label>
          <label className="mg-field">图像边长
            <NumberInput min={32} step={32} value={settings.exportImgsz} disabled={active} onValue={exportImgsz => onSettings({ exportImgsz })} />
            <small>和训练时一致；开始训练时会自动填成训练的边长</small>
          </label>
          <label className="ds-check">
            <input type="checkbox" checked={settings.simplify} disabled={active} onChange={event => onSettings({ simplify: event.target.checked })} />
            简化 ONNX（需要环境里有 onnxslim）
          </label>
        </div>
      </details>
      {exportProblem && <p className="ds-field-error" role="alert">{exportProblem}</p>}
      {error?.step === 'export' && <p className="ds-field-error" role="alert">{error.message}</p>}
      <div className="ds-actions">
        <button type="button" className="mg-btn mg-secondary" disabled={exportDisabled} onClick={() => void runExport()}>
          {starting === 'export' || (active && job?.kind === 'export') ? <LoaderCircle size={16} className="spin" /> : <FileOutput size={15} />}
          {starting === 'export' ? '正在启动…' : active && job?.kind === 'export' ? '正在导出…' : '开始导出'}
        </button>
        <span className="ds-hint">导出完成后，页面顶部可以一键把它用于自动标注。</span>
      </div>
    </section>

    <details className="ds-fallback">
      <summary>也可以在终端运行</summary>
      <div className="ds-commands">
        <p>训练命令（需要装有 ultralytics 的环境）</p>
        <Command>{trainCommand(yamlPath)}</Command>
        <p>训练完把 best.pt 导出成 ONNX（best.pt 的位置训练结束时会显示），就能在「自动标注」里用它标新视频</p>
        <Command>{EXPORT_COMMAND}</Command>
      </div>
    </details>
  </section>
}
