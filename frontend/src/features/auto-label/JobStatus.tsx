import { ArrowRight, CheckCircle2, CircleStop, LoaderCircle, XCircle } from 'lucide-react'
import { isLabelling, type AutoLabelJob } from '../../entities/auto-label'

function summary({ status, total, done, labelled, boxes, error }: AutoLabelJob, waiting: boolean): string {
  if (status === 'loading') return `第一次要几秒。一共 ${total} 帧。`
  const found = `${labelled} 帧标出 ${boxes} 个框`
  if (status === 'running') return `已处理 ${done} / ${total} 帧，${found}。`
  if (status === 'failed') return `${error ?? '请查看后端日志'}${done > 0 ? `（停下前处理了 ${done} / ${total} 帧，${found}）` : ''}`
  if (done > 0 && labelled === 0) return `处理了 ${done} 帧，一个框也没有标出来。试试调低置信度，或检查类别对应。`
  const rest = done > labelled ? `；其余 ${done - labelled} 帧没有标出框` : ''
  return `处理了 ${done}${done < total ? ` / ${total}` : ''} 帧：${found}${waiting ? '，等你确认' : ''}${rest}。`
}

const TITLE: Record<AutoLabelJob['status'], string> = {
  loading: '正在加载模型…', running: '正在自动标注', finished: '自动标注完成', cancelled: '自动标注已停止', failed: '自动标注出错',
}

/** The latest run: its progress, then what came out of it. */
export function JobStatus({ job, busy, onStop, onReview }: {
  job: AutoLabelJob
  busy: boolean
  onStop: () => void
  /** Null when nothing of it waits to be confirmed. */
  onReview: (() => void) | null
}) {
  const active = isLabelling(job)
  return <section className="mg-panel al-job" aria-label="自动标注进度">
    <div>
      <strong role="status">
        {active ? <LoaderCircle size={15} className="spin" /> : job.status === 'failed' ? <XCircle size={15} /> : <CheckCircle2 size={15} />}
        {TITLE[job.status]}
      </strong>
      <p>{summary(job, onReview !== null)}{job.status === 'running' && job.device === 'CPU' && '用的是 CPU，会比较慢。'}</p>
      {active && <progress className="mg-progress" aria-label="自动标注进度" value={job.done} max={Math.max(job.total, 1)} />}
    </div>
    {active
      ? <button type="button" className="mg-btn mg-secondary" disabled={busy} onClick={onStop}><CircleStop size={16} />停止</button>
      : onReview && <button type="button" className="mg-btn mg-primary" onClick={onReview}>去检查<ArrowRight size={16} /></button>}
  </section>
}
