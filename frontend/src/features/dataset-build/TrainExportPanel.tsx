import { useEffect, useState } from 'react'
import { ArrowRight, LoaderCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { MessageBanner } from '../../components/MessageBanner'
import { isLabelling } from '../../entities/auto-label'
import {
  applyDefaultOnnx, isTrainExportActive, startExport, startTrain, type ExportParams, type TrainParams,
} from '../../entities/train-export'
import { errorMessage } from '../../shared/api'
import { useWorkbench } from '../workbench'
import { JobLog } from './JobLog'

export function TrainExportPanel({
  yamlPath, canStartDataset, onAutoLabel,
}: {
  /** This session's generated yaml, if any. */
  yamlPath: string | null
  /** False when there are no annotated videos and no session result. */
  canStartDataset: boolean
  onAutoLabel: () => void
}) {
  const { trainExport, setTrainExport, refreshTrainExport, refreshAutoLabel, autoLabel, workspace } = useWorkbench()
  const job = trainExport?.job ?? null
  const defaults = trainExport?.defaults ?? null
  const active = isTrainExportActive(job)
  const labelling = isLabelling(autoLabel?.job)

  const dataPath = yamlPath
    ?? defaults?.defaultDataPath
    ?? (workspace?.path ? `${workspace.path.replace(/[\\/]$/, '')}\\data.yaml` : '')

  const [epochs, setEpochs] = useState(100)
  const [device, setDevice] = useState('0')
  const [model, setModel] = useState('')
  const [imgsz, setImgsz] = useState(640)
  const [batch, setBatch] = useState('')
  const [name, setName] = useState('train')
  const [project, setProject] = useState('')
  const [existOk, setExistOk] = useState(false)
  const [exportModel, setExportModel] = useState('')
  const [exportImgsz, setExportImgsz] = useState(640)
  const [simplify, setSimplify] = useState(false)
  const [seeded, setSeeded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [applying, setApplying] = useState(false)

  useEffect(() => {
    if (!defaults || seeded) return
    setModel(defaults.defaultPretrainedWeights)
    setProject(defaults.defaultProject)
    setSeeded(true)
  }, [defaults, seeded])

  // After a finished train, prefer locking that best.pt in the advanced export field when empty.
  useEffect(() => {
    if (job?.kind === 'train' && job.status === 'finished' && job.bestPtPath && !exportModel) {
      setExportModel(job.bestPtPath)
    }
  }, [job?.id, job?.status, job?.bestPtPath, job?.kind, exportModel])

  const trainParams = (): TrainParams => ({
    data: dataPath, epochs, device, model, imgsz, batch, name, project, existOk,
  })
  const exportParams = (): ExportParams => ({
    model: exportModel, imgsz: exportImgsz, simplify,
  })

  const localTrainError = (() => {
    if (!dataPath.trim()) return '缺少数据集路径'
    if (!Number.isInteger(epochs) || epochs < 1) return '训练轮数至少为 1'
    if (!Number.isInteger(imgsz) || imgsz < 1) return '图像边长至少为 1'
    if (batch.trim() !== '') {
      const value = Number(batch)
      if (!Number.isInteger(value) || value < 1) return '批次大小至少为 1，或留空'
    }
    return null
  })()

  const lockedBest = job?.kind === 'train' && job.bestPtPath ? job.bestPtPath : null
  const needsExplicitModel = Boolean(job?.kind === 'train' && !job.bestPtPath && job.lastPtPath && !exportModel.trim())
  const exportDisabledReason = needsExplicitModel
    ? '没有 best.pt。请在高级参数里把权重指到 last.pt 再导出。'
    : null

  async function runTrain() {
    if (localTrainError || active || !canStartDataset) return
    setBusy(true)
    setError(null)
    setSuccess(null)
    try {
      const next = await startTrain(trainParams())
      setTrainExport(current => current
        ? { defaults: current.defaults, job: next, logLines: [...next.logTail], logTruncated: next.logTruncated }
        : current)
      await refreshTrainExport()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function runExport() {
    if (active || exportDisabledReason) return
    setBusy(true)
    setError(null)
    setSuccess(null)
    try {
      const next = await startExport(exportParams())
      setTrainExport(current => current
        ? { defaults: current.defaults, job: next, logLines: [...next.logTail], logTruncated: next.logTruncated }
        : current)
      await refreshTrainExport()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function applyDefault() {
    const onnxPath = job?.onnxPath
    if (!onnxPath || labelling) return
    setApplying(true)
    setError(null)
    try {
      const result = await applyDefaultOnnx(onnxPath, true)
      setConfirmOpen(false)
      setSuccess(`默认模型已更新：${result.defaultModelPath}${result.backupPath ? `（备份 ${result.backupPath}）` : ''}`)
      await refreshAutoLabel()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setApplying(false)
    }
  }

  const readOnly = active
  const trainDisabled = busy || active || !canStartDataset || Boolean(localTrainError)
  const exportDisabled = busy || active || Boolean(exportDisabledReason)
  const showApply = job?.kind === 'export' && job.status === 'finished' && Boolean(job.onnxPath)

  return <section className="mg-panel" aria-label="训练与导出">
    <div className="mg-panel-heading"><h2>训练与导出</h2></div>
    {error && <div className="ds-inline-banner"><MessageBanner kind="error" onClose={() => setError(null)}>{error}</MessageBanner></div>}
    {success && <div className="ds-inline-banner"><MessageBanner kind="success" onClose={() => setSuccess(null)}>{success}</MessageBanner></div>}

    <div className="ds-train-grid">
      <label className="mg-field">数据集
        <input type="text" value={dataPath} readOnly disabled title={dataPath} />
        <small>来自本次生成的 data.yaml，或当前保存位置下的默认路径。</small>
      </label>
      <label className="mg-field">训练轮数
        <input type="number" min={1} step={1} value={epochs} disabled={readOnly}
          onChange={event => setEpochs(Number(event.target.value))} />
      </label>
      <label className="mg-field">设备
        <input type="text" value={device} disabled={readOnly} onChange={event => setDevice(event.target.value)} />
        <small>GPU 编号，例如 0；没有 GPU 时填 cpu</small>
      </label>
    </div>

    <details className="ds-advanced">
      <summary>高级参数</summary>
      <label className="mg-field">预训练权重
        <input type="text" value={model} disabled={readOnly} onChange={event => setModel(event.target.value)} />
      </label>
      <label className="mg-field">图像边长
        <input type="number" min={1} step={1} value={imgsz} disabled={readOnly}
          onChange={event => setImgsz(Number(event.target.value))} />
      </label>
      <label className="mg-field">批次大小
        <input type="text" inputMode="numeric" value={batch} disabled={readOnly} placeholder="留空 = 不传"
          onChange={event => setBatch(event.target.value)} />
      </label>
      <label className="mg-field">运行名称
        <input type="text" value={name} disabled={readOnly} onChange={event => setName(event.target.value)} />
      </label>
      <label className="mg-field">输出根目录
        <input type="text" value={project} disabled={readOnly} onChange={event => setProject(event.target.value)} />
      </label>
      <label className="mg-check-all ds-check">
        <input type="checkbox" checked={existOk} disabled={readOnly} onChange={event => setExistOk(event.target.checked)} />
        覆盖同名运行
      </label>
      <small className="ds-hint">勾选后会覆盖同名目录；不勾选时实际目录名由训练过程决定（可能变成 train2 等），以任务开始后返回的路径为准。</small>
    </details>

    {!canStartDataset && <p className="mg-warning">先生成数据集，再开始训练。</p>}
    {localTrainError && canStartDataset && <p className="mg-field-error">{localTrainError}</p>}

    <div className="ds-actions">
      <button type="button" className="mg-btn mg-primary" disabled={trainDisabled} onClick={() => void runTrain()}>
        {busy && !job ? <LoaderCircle size={16} className="spin" /> : null}
        {active && job?.kind === 'train' ? '正在训练…' : '开始训练'}
      </button>
    </div>

    {(job?.runDir || job?.bestPtPath || job?.lastPtPath) && <div className="ds-artifacts" aria-label="训练产物">
      <h3>训练产物</h3>
      {job.runDir && <p>运行目录：<code>{job.runDir}</code></p>}
      {job.bestPtPath && <p>best.pt：<code>{job.bestPtPath}</code></p>}
      {job.lastPtPath && <p>last.pt：<code>{job.lastPtPath}</code></p>}
      {!job.bestPtPath && job.lastPtPath && <p className="ds-hint">没有 best.pt，可用高级参数把权重指到 last.pt 再导出。</p>}
    </div>}

    <div className="ds-export">
      <h3>导出 ONNX</h3>
      <p className="ds-hint">
        {lockedBest
          ? <>将优先导出这次训练的 best.pt：<code>{lockedBest}</code></>
          : exportDisabledReason}
      </p>
      <details className="ds-advanced">
        <summary>高级导出参数</summary>
        <label className="mg-field">权重文件
          <input type="text" value={exportModel} disabled={readOnly}
            placeholder="留空则由服务端解析"
            onChange={event => setExportModel(event.target.value)} />
        </label>
        <label className="mg-field">图像边长
          <input type="number" min={1} step={1} value={exportImgsz} disabled={readOnly}
            onChange={event => setExportImgsz(Number(event.target.value))} />
        </label>
        <label className="mg-check-all ds-check">
          <input type="checkbox" checked={simplify} disabled={readOnly} onChange={event => setSimplify(event.target.checked)} />
          简化 ONNX（需环境已有 onnxslim）
        </label>
      </details>
      <div className="ds-actions">
        <button type="button" className="mg-btn mg-primary" disabled={exportDisabled} onClick={() => void runExport()}>
          {active && job?.kind === 'export' ? '正在导出…' : '开始导出'}
        </button>
      </div>
    </div>

    {showApply && <div className="ds-apply" aria-label="用于自动标注">
      <h3>用于自动标注</h3>
      <p>已导出：<code>{job!.onnxPath}</code></p>
      <div className="ds-actions">
        <button type="button" className="mg-btn mg-primary" disabled={labelling || applying}
          title={labelling ? '正在自动标注，先停止后再更换默认模型' : undefined}
          onClick={() => setConfirmOpen(true)}>
          用作自动标注的默认模型
        </button>
        <button type="button" className="mg-btn mg-secondary" onClick={onAutoLabel}>
          去自动标注<ArrowRight size={16} />
        </button>
      </div>
      {labelling && <p className="ds-hint">正在自动标注，先停止后再更换默认模型，以免替换正在使用的文件。</p>}
    </div>}

    {(job || (trainExport?.logLines.length ?? 0) > 0) && (
      <JobLog lines={trainExport?.logLines ?? []} truncated={trainExport?.logTruncated ?? false} active={active} />
    )}

    {confirmOpen && job?.onnxPath && defaults && <Dialog
      title="用作自动标注的默认模型"
      onClose={() => { if (!applying) setConfirmOpen(false) }}
      dismissDisabled={applying}
    >
      <div className="dialog-content">
        <p>将把这次导出的 ONNX 覆盖为自动标注的默认模型：</p>
        <p><code>{defaults.defaultModelPath}</code></p>
        <p>若该文件已经存在，会先备份为同目录的 <code>yolo26.onnx.bak</code>（已有 bak 则覆盖这份备份）。</p>
        <p>正在进行的自动标注仍用已经加载的模型；下次点「开始自动标注」才会用新文件。</p>
        <p>源文件：<code>{job.onnxPath}</code></p>
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={applying}
            onClick={() => setConfirmOpen(false)}>取消</button>
          <button type="button" className="mg-btn mg-primary" disabled={applying} onClick={() => void applyDefault()}>
            {applying ? <LoaderCircle size={16} className="spin" /> : null}
            {applying ? '正在覆盖…' : '覆盖默认模型'}
          </button>
        </div>
      </div>
    </Dialog>}
  </section>
}
