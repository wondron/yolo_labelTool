import { CheckCircle2, CircleStop, LoaderCircle, XCircle } from 'lucide-react'
import { isTrainExportActive, type TrainExportJob } from '../../entities/train-export'

const TRAIN_TITLE: Record<TrainExportJob['status'], string> = {
  starting: '正在启动训练…',
  running: '正在训练',
  cancelling: '正在停止训练…',
  finished: '训练完成',
  cancelled: '训练已停止',
  failed: '训练出错',
}

const EXPORT_TITLE: Record<TrainExportJob['status'], string> = {
  starting: '正在启动导出…',
  running: '正在导出',
  cancelling: '正在停止导出…',
  finished: '导出完成',
  cancelled: '导出已停止',
  failed: '导出出错',
}

function summary(job: TrainExportJob): string {
  if (job.kind === 'train') {
    if (job.status === 'starting') return '正在启动，请稍候。'
    if (job.status === 'running' || job.status === 'cancelling') {
      const epoch = job.currentEpoch !== null && job.totalEpochs !== null
        ? `第 ${job.currentEpoch} / ${job.totalEpochs} 轮`
        : '正在启动，请稍候。'
      return `${epoch}${job.metricsNote ? ` · ${job.metricsNote}` : ''}`
    }
    if (job.status === 'failed') return job.error ?? '请查看日志'
    const bits = [
      job.runDir ? `运行目录：${job.runDir}` : null,
      job.bestPtPath ? `best.pt：${job.bestPtPath}` : null,
      !job.bestPtPath && job.lastPtPath ? `没有 best.pt，可用高级参数把权重指到 last.pt 再导出（${job.lastPtPath}）` : null,
    ].filter(Boolean)
    return bits.join(' · ') || (job.status === 'cancelled' ? '停止不保证清掉已写入的文件。' : '训练结束。')
  }
  if (job.status === 'starting' || job.status === 'running' || job.status === 'cancelling') {
    return job.usedWeightsPath ? `权重：${job.usedWeightsPath}` : '正在导出。'
  }
  if (job.status === 'failed') return job.error ?? '请查看日志'
  if (job.onnxPath) return `ONNX：${job.onnxPath}`
  return job.usedWeightsPath ? `权重：${job.usedWeightsPath}` : '导出结束。'
}

/** Progress strip aligned with auto-label .al-job; does not reuse JobStatus types. */
export function TrainExportJobBanner({ job, busy, onStop }: {
  job: TrainExportJob
  busy: boolean
  onStop: () => void
}) {
  const active = isTrainExportActive(job)
  const title = (job.kind === 'train' ? TRAIN_TITLE : EXPORT_TITLE)[job.status]
  const progress = job.kind === 'train' && job.totalEpochs && job.totalEpochs > 0
    ? { value: job.currentEpoch ?? 0, max: job.totalEpochs }
    : null
  return <section className="mg-panel al-job ds-job" aria-label="训练与导出进度">
    <div>
      <strong role="status">
        {active ? <LoaderCircle size={15} className="spin" /> : job.status === 'failed' ? <XCircle size={15} /> : <CheckCircle2 size={15} />}
        {title}
      </strong>
      <p>{summary(job)}{job.kind === 'train' && active ? ' 训练占用 GPU 时，自动标注可能会变慢。' : ''}</p>
      {active && progress && <progress className="mg-progress" aria-label="训练进度" value={progress.value} max={progress.max} />}
      {active && <p className="ds-job-side">停止不保证清掉已写入的文件。训练目录里可能留下不完整的权重。</p>}
    </div>
    {active && <button type="button" className="mg-btn mg-secondary" disabled={busy || job.status === 'cancelling'} onClick={onStop}>
      <CircleStop size={16} />{job.status === 'cancelling' ? '正在停止…' : '停止'}
    </button>}
  </section>
}
