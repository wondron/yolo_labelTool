import { useEffect, useRef, useState, type ReactNode } from 'react'
import { CheckCircle2, LoaderCircle, X, XCircle } from 'lucide-react'
import { isLabelling, type AutoLabelJob } from '../../entities/auto-label'
import { isCheckingLabels, type LabelCheckJob } from '../../entities/label-check'
import { isTrainExportActive, secondsLeft, trainProgress, type TrainExportJob } from '../../entities/train-export'
import { detectProgress, isPackaging, isVideoDetectActive, type VideoDetectJob } from '../../entities/video-detect'
import { isWhackTapping, type WhackStatus } from '../../entities/whack'
import { formatRemaining } from '../../shared/lib'
import { useWorkbench } from '../workbench'
import './background-jobs.css'

const APP_TITLE = 'YOLO26 视频标注'

/**
 * The job that ended while its page was not shown, until the user looks at it. Only an end that was
 * watched happening counts: a job that had already ended when the page was opened tells nothing new.
 */
function useEndNotice<T>(job: T | null, active: boolean, here: boolean, worthTelling: (job: T) => boolean): [T | null, () => void] {
  const [notice, setNotice] = useState<T | null>(null)
  const wasActive = useRef(active)
  useEffect(() => {
    if (active) setNotice(null)
    else if (wasActive.current && job !== null && !here && worthTelling(job)) setNotice(job)
    wasActive.current = active
  }, [active, job, here]) // worthTelling is a fixed rule, not state
  useEffect(() => { if (here) setNotice(null) }, [here])
  return [notice, () => setNotice(null)]
}

function Pill({ label, onClick, progress, children }: {
  label: string
  onClick: () => void
  /** 0..1, drawn as a line under the pill. */
  progress: number | null
  children: ReactNode
}) {
  return <button type="button" className="job-pill" title={label} aria-label={label} onClick={onClick}>
    <LoaderCircle size={14} className="spin" />
    {children}
    {progress !== null && <span className="job-pill-bar" style={{ width: `${Math.round(progress * 100)}%` }} />}
  </button>
}

function Notice({ ok, text, action, onOpen, onDismiss }: {
  ok: boolean
  text: string
  action: string
  onOpen: () => void
  onDismiss: () => void
}) {
  return <span className={`job-pill job-notice ${ok ? 'job-ok' : 'job-bad'}`}>
    <button type="button" className="job-notice-open" title={`${text}，${action}`} onClick={onOpen}>
      {ok ? <CheckCircle2 size={14} /> : <XCircle size={14} />}
      <span className="job-pill-text">{text}</span>
      <strong>{action}</strong>
    </button>
    <button type="button" className="job-notice-dismiss" aria-label={`知道了：${text}`} title="知道了" onClick={onDismiss}><X size={13} /></button>
  </span>
}

function trainLabel(job: TrainExportJob, left: number | null): { text: string; value: string; label: string } {
  if (job.kind === 'export') return { text: '导出', value: 'ONNX', label: '正在导出 ONNX，查看' }
  if (job.status === 'cancelling') return { text: '训练', value: '停止中', label: '正在停止训练，查看' }
  if (job.currentEpoch === null || !job.totalEpochs) return { text: '训练', value: '启动中', label: '正在启动训练，查看' }
  const value = `${job.currentEpoch}/${job.totalEpochs}`
  const extra = [job.metricsNote, left !== null ? `还需${formatRemaining(left)}` : null].filter(Boolean).join('，')
  return { text: '训练', value, label: `正在训练，第 ${value} 轮${extra ? `，${extra}` : ''}，查看` }
}

function autoValue(job: AutoLabelJob): string {
  return job.status === 'loading' ? '加载模型' : `${Math.floor((job.done / Math.max(job.total, 1)) * 100)}%`
}

function checkValue(job: LabelCheckJob): string {
  return job.status === 'loading' ? '加载模型' : `${Math.floor((job.done / Math.max(job.total, 1)) * 100)}%`
}

function detectValue(job: VideoDetectJob): string {
  if (job.status === 'starting') return '启动中'
  if (job.status === 'cancelling') return '停止中'
  if (isPackaging(job)) return '生成成片'
  if (job.currentFrame === null || job.totalFrames === null) return '准备中'
  return `${job.currentFrame}/${job.totalFrames}`
}

/** A session that ended on its own (the device went away), not because someone pressed stop. */
function whackBroke(status: WhackStatus): boolean {
  return status.state === 'error'
}

/**
 * Long jobs on every page: training, export, auto labelling, detect-demo and whack-a-mole show their progress in
 * the top bar, and say so when they end while another page is shown. Their own page shows them in full instead.
 * 标注质检也一样。
 */
export function BackgroundJobs({ page, onDataset, onAutoLabel, onCheck, onDetect, onWhack, onReview }: {
  page: 'dataset' | 'auto' | 'check' | 'detect' | 'whack' | 'other'
  onDataset: () => void
  onAutoLabel: () => void
  /** 去「标注质检」页 */
  onCheck: () => void
  onDetect: () => void
  onWhack: () => void
  /** Open the frames of this video that wait to be confirmed. */
  onReview: (videoKey: string) => void
}) {
  const { trainExport, autoLabel, labelCheck, videoDetect, whack, videos } = useWorkbench()
  const train = trainExport?.job ?? null
  const auto = autoLabel?.job ?? null
  const check = labelCheck?.job ?? null
  const checking = isCheckingLabels(check)
  const detect = videoDetect?.job ?? null
  const training = isTrainExportActive(train)
  const labelling = isLabelling(auto)
  const detecting = isVideoDetectActive(detect)
  const tapping = isWhackTapping(whack)
  const session = whack?.session ?? null
  const [trainNotice, dismissTrain] = useEndNotice(train, training, page === 'dataset', job => job.status !== 'cancelled')
  const [autoNotice, dismissAuto] = useEndNotice(auto, labelling, page === 'auto', job => job.status !== 'cancelled')
  const [checkNotice, dismissCheck] = useEndNotice(check, checking, page === 'check', job => job.status !== 'cancelled')
  const [detectNotice, dismissDetect] = useEndNotice(detect, detecting, page === 'detect', job => job.status !== 'cancelled')
  const [whackNotice, dismissWhack] = useEndNotice(whack, tapping, page === 'whack', whackBroke)

  const left = train && training && train.kind === 'train' && trainExport
    ? secondsLeft(trainExport.epochSamples, train.totalEpochs, Date.now())
    : null
  const trainText = train && training ? trainLabel(train, left) : null

  // The browser tab tells how far a long job is, and that it ended, while another window is in front
  const ended = (notice: { status: string } | null, what: string) =>
    notice ? `${what}${notice.status === 'finished' ? '完成' : '出错'}` : null
  const tabTitle = trainText ? `${trainText.text} ${trainText.value}`
    : auto && labelling ? `自动标注 ${autoValue(auto)}`
      : check && checking ? `标注质检 ${checkValue(check)}`
        : detect && detecting ? `检测展示 ${detectValue(detect)}`
          : session && tapping ? `打地鼠 已点 ${session.taps}`
            : ended(trainNotice, trainNotice?.kind === 'export' ? '导出' : '训练')
              ?? ended(autoNotice, '自动标注')
              ?? ended(checkNotice, '标注质检')
              ?? ended(detectNotice, '检测展示')
              ?? (whackNotice ? '打地鼠中断' : null)
  useEffect(() => {
    document.title = tabTitle ? `${tabTitle} · ${APP_TITLE}` : APP_TITLE
  }, [tabTitle])

  const toReview = autoNotice?.status === 'finished'
    ? videos.find(video => autoNotice.videoKeys.includes(video.key) && video.suggestedCount > 0) ?? null
    : null

  const pills: ReactNode[] = []
  if (train && trainText && page !== 'dataset') {
    pills.push(<Pill key="train" label={trainText.label} onClick={onDataset} progress={training ? trainProgress(train) : null}>
      <span className="job-pill-text">{trainText.text}</span><span className="job-pill-value">{trainText.value}</span>
    </Pill>)
  } else if (trainNotice) {
    const done = trainNotice.status === 'finished'
    const what = trainNotice.kind === 'train' ? '训练' : '导出'
    pills.push(<Notice key="train" ok={done} text={done ? `${what}完成` : `${what}出错`}
      action={!done ? '查看' : trainNotice.kind === 'train' ? '去导出' : '去使用'}
      onOpen={() => { dismissTrain(); onDataset() }} onDismiss={dismissTrain} />)
  }
  if (auto && labelling && page !== 'auto') {
    pills.push(<Pill key="auto" label={`正在自动标注，已处理 ${auto.done} / ${auto.total} 帧，查看`} onClick={onAutoLabel}
      progress={auto.status === 'running' ? auto.done / Math.max(auto.total, 1) : null}>
      <span className="job-pill-text">自动标注</span><span className="job-pill-value">{autoValue(auto)}</span>
    </Pill>)
  } else if (autoNotice) {
    const done = autoNotice.status === 'finished'
    pills.push(<Notice key="auto" ok={done} text={done ? '自动标注完成' : '自动标注出错'} action={toReview ? '去检查' : '查看'}
      onOpen={() => { dismissAuto(); if (toReview) onReview(toReview.key); else onAutoLabel() }} onDismiss={dismissAuto} />)
  }
  if (check && checking && page !== 'check') {
    pills.push(<Pill key="check" label={`正在做标注质检，已比 ${check.done} / ${check.total} 帧，查看`} onClick={onCheck}
      progress={check.status === 'running' ? check.done / Math.max(check.total, 1) : null}>
      <span className="job-pill-text">标注质检</span><span className="job-pill-value">{checkValue(check)}</span>
    </Pill>)
  } else if (checkNotice) {
    const done = checkNotice.status === 'finished'
    pills.push(<Notice key="check" ok={done} text={done ? `标注质检完成：${checkNotice.differing} 帧对不上` : '标注质检出错'} action="查看"
      onOpen={() => { dismissCheck(); onCheck() }} onDismiss={dismissCheck} />)
  }
  if (detect && detecting && page !== 'detect') {
    const frames = detect.currentFrame !== null && detect.totalFrames !== null
      ? `${detect.currentFrame} / ${detect.totalFrames}`
      : '准备中'
    pills.push(<Pill key="detect" label={`正在检测展示，已处理 ${frames} 帧，查看`} onClick={onDetect}
      progress={detecting ? detectProgress(detect) : null}>
      <span className="job-pill-text">检测展示</span><span className="job-pill-value">{detectValue(detect)}</span>
    </Pill>)
  } else if (detectNotice) {
    const done = detectNotice.status === 'finished'
    pills.push(<Notice key="detect" ok={done} text={done ? '检测展示完成' : '检测展示出错'} action="查看"
      onOpen={() => { dismissDetect(); onDetect() }} onDismiss={dismissDetect} />)
  }
  if (session && tapping && page !== 'whack') {
    pills.push(<Pill key="whack" label={`正在打地鼠，已点 ${session.taps} 下，打掉 ${session.killed} 只，查看`} onClick={onWhack}
      progress={null}>
      <span className="job-pill-text">打地鼠</span><span className="job-pill-value">{session.killed} 只</span>
    </Pill>)
  } else if (whackNotice) {
    pills.push(<Notice key="whack" ok={false} text="打地鼠中断" action="查看"
      onOpen={() => { dismissWhack(); onWhack() }} onDismiss={dismissWhack} />)
  }

  if (pills.length === 0) return null
  return <div className="jobs" role="group" aria-label="后台任务">{pills}</div>
}
