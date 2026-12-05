import { useState, type ReactNode } from 'react'
import { ArrowRight, CheckCircle2, CircleSlash, CircleStop, FileOutput, LoaderCircle, Star, XCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { isLabelling } from '../../entities/auto-label'
import {
  applyDefaultOnnx, isTrainExportActive, secondsLeft, startExport, stopTrainExport, trainProgress, withJob,
  type ApplyDefaultOnnxResult, type TrainExportJob, type TrainExportKind, type TrainExportState, type TrainExportStatus as Status,
} from '../../entities/train-export'
import { errorMessage } from '../../shared/api'
import { fileName, formatRemaining } from '../../shared/lib'
import { useWorkbench } from '../workbench'
import { JobLog } from './JobLog'
import { exportSettingsProblem, toExportParams, type TrainSettings } from './settings'

const TITLE: Record<TrainExportKind, Record<Status, string>> = {
  train: {
    starting: '正在启动训练…', running: '正在训练', cancelling: '正在停止训练…',
    finished: '训练完成', cancelled: '训练已停止', failed: '训练出错',
  },
  export: {
    starting: '正在启动导出…', running: '正在导出 ONNX', cancelling: '正在停止导出…',
    finished: '导出完成', cancelled: '导出已停止', failed: '导出出错',
  },
}

function epochText(job: TrainExportJob): string | null {
  return job.currentEpoch !== null && job.totalEpochs ? `第 ${job.currentEpoch} / ${job.totalEpochs} 轮` : null
}

function Path({ label, path }: { label: string; path: string }) {
  return <p className="ds-status-path"><span>{label}</span><code title={path}>{path}</code></p>
}

/** What the job is doing or what came out of it. */
function Details({ job, left }: { job: TrainExportJob; left: number | null }): ReactNode {
  if (job.status === 'failed') return <p>{job.error ?? '没有说明原因，请展开下面的日志查看。'}</p>
  const active = isTrainExportActive(job)
  if (job.kind === 'export') {
    if (active) return job.usedWeightsPath ? <Path label="权重" path={job.usedWeightsPath} /> : <p>正在准备导出。</p>
    if (job.status === 'cancelled') return <p>没有写出 ONNX。可以重新导出。</p>
    return <>
      {job.onnxPath ? <Path label="ONNX" path={job.onnxPath} /> : <p>导出结束，但没有找到 ONNX 文件，请展开日志查看。</p>}
      {job.metricsNote && <p className="ds-status-note">{job.metricsNote}</p>}
    </>
  }
  const epoch = epochText(job)
  if (active) {
    if (!epoch) return <p>正在加载模型和数据，第一轮开始前要等一会儿。</p>
    return <p className="ds-status-numbers">{[epoch, job.metricsNote, left !== null ? `还需${formatRemaining(left)}` : null].filter(Boolean).join(' · ')}</p>
  }
  const summary = job.status === 'cancelled'
    ? `停在${epoch ?? '第一轮之前'}。${job.bestPtPath || job.lastPtPath ? '已写出的权重仍可导出。' : '还没有写出权重。'}`
    : [job.totalEpochs ? `共 ${job.totalEpochs} 轮` : null, job.metricsNote].filter(Boolean).join(' · ')
  return <>
    {summary && <p className="ds-status-numbers">{summary}</p>}
    {job.runDir && <Path label="运行目录" path={job.runDir} />}
    {job.bestPtPath && <Path label="best.pt" path={job.bestPtPath} />}
    {!job.bestPtPath && job.lastPtPath && <Path label="last.pt" path={job.lastPtPath} />}
    {job.status === 'finished' && !job.bestPtPath && !job.lastPtPath && <p>训练结束，但没有找到权重文件，请展开日志查看。</p>}
  </>
}

/**
 * The latest train or export job at the top of the page: its progress, then the step that comes next
 * (export the weights it wrote, use the ONNX for auto labelling).
 */
export function TrainExportStatus({ state, job, settings, onUseModel }: {
  state: TrainExportState
  job: TrainExportJob
  settings: TrainSettings
  /** Open auto labelling with this ONNX model. */
  onUseModel: (path: string) => void
}) {
  const { autoLabel, setTrainExport, refreshTrainExport, refreshAutoLabel } = useWorkbench()
  const [pending, setPending] = useState<'stop' | 'export' | 'apply' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [asking, setAsking] = useState<'stop' | 'apply' | null>(null)
  const [applied, setApplied] = useState<{ onnx: string; result: ApplyDefaultOnnxResult } | null>(null)
  // The log opens by itself when a job fails, and folds again for the next job
  const failed = job.status === 'failed'
  const [logOpen, setLogOpen] = useState(failed)
  const [seen, setSeen] = useState({ id: job.id, failed })
  if (seen.id !== job.id || seen.failed !== failed) {
    setSeen({ id: job.id, failed })
    setLogOpen(failed)
    if (seen.id !== job.id) setError(null)
  }

  const active = isTrainExportActive(job)
  const labelling = isLabelling(autoLabel?.job)
  const progress = active ? trainProgress(job) : null
  const left = active && job.kind === 'train' ? secondsLeft(state.epochSamples, job.totalEpochs, Date.now()) : null
  const appliedHere = applied && applied.onnx === job.onnxPath ? applied.result : null

  async function act(kind: 'stop' | 'export' | 'apply', change: () => Promise<void>) {
    setPending(kind)
    setError(null)
    try {
      await change()
      setAsking(null)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setPending(null)
    }
  }

  const stop = () => act('stop', async () => {
    const next = await stopTrainExport()
    setTrainExport(current => withJob(current, next))
    await refreshTrainExport()
  })

  const exportWeights = (weights: string) => act('export', async () => {
    const problem = exportSettingsProblem(settings)
    if (problem) throw new Error(`${problem}（在下面「导出 ONNX」的高级参数里改）`)
    const next = await startExport(toExportParams(settings, weights))
    setTrainExport(current => withJob(current, next))
    await refreshTrainExport()
  })

  const applyDefault = (onnx: string) => act('apply', async () => {
    setApplied({ onnx, result: await applyDefaultOnnx(onnx, true) })
    await refreshAutoLabel()
  })

  const icon = active
    ? <LoaderCircle size={16} className="spin" />
    : failed ? <XCircle size={16} /> : job.status === 'cancelled' ? <CircleSlash size={16} /> : <CheckCircle2 size={16} />
  const busy = pending !== null

  let actions: ReactNode = null
  if (active) {
    actions = <button type="button" className="mg-btn mg-secondary" disabled={busy || job.status === 'cancelling'}
      onClick={() => { if (job.kind === 'train') { setError(null); setAsking('stop') } else void stop() }}>
      {pending === 'stop' ? <LoaderCircle size={16} className="spin" /> : <CircleStop size={16} />}
      {job.status === 'cancelling' ? '正在停止…' : '停止'}
    </button>
  } else if (job.kind === 'train' && (job.status === 'finished' || job.status === 'cancelled')) {
    const weights = job.bestPtPath ?? job.lastPtPath
    if (weights) {
      actions = <button type="button" className={`mg-btn ${job.bestPtPath ? 'mg-primary' : 'mg-secondary'}`} disabled={busy}
        onClick={() => void exportWeights(weights)}>
        {pending === 'export' ? <LoaderCircle size={16} className="spin" /> : <FileOutput size={16} />}
        {job.bestPtPath ? '导出 ONNX' : '用 last.pt 导出 ONNX'}
      </button>
    }
  } else if (job.kind === 'export' && job.status === 'finished' && job.onnxPath) {
    const onnx = job.onnxPath
    actions = <>
      {!appliedHere && <button type="button" className="mg-btn mg-secondary" disabled={busy || labelling}
        title={labelling ? '正在自动标注，先停止再换默认模型' : '复制为自动标注默认读取的模型'}
        onClick={() => { setError(null); setAsking('apply') }}>
        <Star size={15} />设为默认模型
      </button>}
      <button type="button" className="mg-btn mg-primary" disabled={busy}
        onClick={() => onUseModel(appliedHere?.defaultModelPath ?? onnx)}>
        用它自动标注<ArrowRight size={16} />
      </button>
    </>
  }

  return <section className={`mg-panel ds-status ds-status-${job.status}`} aria-label="训练与导出进度">
    <div className="ds-status-main">
      <div className="ds-status-text">
        <strong role="status">{icon}{TITLE[job.kind][job.status]}</strong>
        <Details job={job} left={left} />
        {progress !== null && <progress className="mg-progress" aria-label="训练进度" value={progress} max={1} />}
        {active && job.kind === 'train' && labelling && <p className="ds-status-note">自动标注也在运行：两者都用显卡，会互相拖慢。</p>}
        {appliedHere && <p className="ds-status-done">
          已设为默认模型 <code title={appliedHere.defaultModelPath}>{fileName(appliedHere.defaultModelPath)}</code>
          {appliedHere.backupPath && <>，原来的备份为 <code title={appliedHere.backupPath}>{fileName(appliedHere.backupPath)}</code></>}
        </p>}
        {error && !asking && <p className="mg-field-error" role="alert">{error}</p>}
      </div>
      {actions && <div className="ds-status-actions">{actions}</div>}
    </div>
    <JobLog lines={state.logLines} truncated={state.logTruncated} active={active} open={logOpen} onToggle={() => setLogOpen(open => !open)} />

    {asking === 'stop' && <Dialog title="停止训练？" onClose={() => setAsking(null)} dismissDisabled={busy}>
      <div className="dialog-content">
        <p>{epochText(job) ? `已经训练到${epochText(job)}。` : '训练刚开始。'}停止后不能从这里接着训练，再训练要从头开始。</p>
        <p>{job.bestPtPath || job.lastPtPath
          ? '已经写出的权重（best.pt / last.pt）会留在运行目录里，停止后仍然可以导出 ONNX。'
          : '目前还没有写出权重，停止后没有可以导出的模型。'}</p>
        {error && <p className="mg-field-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={busy} onClick={() => setAsking(null)}>继续训练</button>
          <button type="button" className="mg-btn mg-danger" disabled={busy} onClick={() => void stop()}>
            {pending === 'stop' ? <LoaderCircle size={16} className="spin" /> : <CircleStop size={16} />}停止训练
          </button>
        </div>
      </div>
    </Dialog>}

    {asking === 'apply' && job.onnxPath && <Dialog title="设为自动标注的默认模型" onClose={() => setAsking(null)} dismissDisabled={busy}>
      <div className="dialog-content">
        <p>把这次导出的模型复制为默认模型，以后自动标注默认读取它（换保存位置也一样）：</p>
        <p><code>{state.defaults.defaultModelPath}</code></p>
        <p>原来的默认模型会备份为 <code>{state.defaults.defaultModelPath}.bak</code>（只保留最近一份）。当前保存位置的自动标注也会改用它。</p>
        {error && <p className="mg-field-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={busy} onClick={() => setAsking(null)}>取消</button>
          <button type="button" className="mg-btn mg-primary" disabled={busy} onClick={() => void applyDefault(job.onnxPath!)}>
            {pending === 'apply' ? <LoaderCircle size={16} className="spin" /> : <Star size={15} />}设为默认模型
          </button>
        </div>
      </div>
    </Dialog>}
  </section>
}
