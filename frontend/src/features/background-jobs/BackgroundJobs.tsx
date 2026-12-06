import { useEffect, useRef, useState, type ReactNode } from 'react'
import { CheckCircle2, LoaderCircle, X, XCircle } from 'lucide-react'
import { isLabelling, type AutoLabelJob } from '../../entities/auto-label'
import { isTrainExportActive, secondsLeft, trainProgress, type TrainExportJob } from '../../entities/train-export'
import { detectProgress, isPackaging, isVideoDetectActive, type VideoDetectJob } from '../../entities/video-detect'
import { isDetectTapActive, tapProgress, type DetectTapJob } from '../../entities/detect-tap'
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

function detectValue(job: VideoDetectJob): string {
  if (job.status === 'starting') return '启动中'
  if (job.status === 'cancelling') return '停止中'
  if (isPackaging(job)) return '生成成片'
  if (job.currentFrame === null || job.totalFrames === null) return '准备中'
  return `${job.currentFrame}/${job.totalFrames}`
}

/**
 * Long jobs on every page: training, export, auto labelling and detect-demo show their progress in the top bar,
 * and say so when they end while another page is shown. Their own page shows them in full instead.
 */
function detectTapValue(job: DetectTapJob): string {
  if (job.status === 'starting') return '启动中'
  if (job.status === 'cancelling') return '停止中'
  return `${job.tapsDone}/${job.maxTaps}`
}

export function BackgroundJobs({ page, onDataset, onAutoLabel, onDetect, onDetectTap, onReview }: {
  page: 'dataset' | 'auto' | 'detect' | 'detect-tap' | 'other'
  onDataset: () => void
  onAutoLabel: () => void
  onDetect: () => void
  onDetectTap: () => void
  /** Open the frames of this video that wait to be confirmed. */
  onReview: (videoKey: string) => void
}) {
  const { trainExport, autoLabel, videoDetect, detectTap, videos } = useWorkbench()
  const train = trainExport?.job ?? null
  const auto = autoLabel?.job ?? null
  const detect = videoDetect?.job ?? null
  const tap = detectTap?.job ?? null
  const training = isTrainExportActive(train)
  const labelling = isLabelling(auto)
  const detecting = isVideoDetectActive(detect)
  const tapping = isDetectTapActive(tap)
  const [trainNotice, dismissTrain] = useEndNotice(train, training, page === 'dataset', job => job.status !== 'cancelled')
  const [autoNotice, dismissAuto] = useEndNotice(auto, labelling, page === 'auto', job => job.status !== 'cancelled')
  const [detectNotice, dismissDetect] = useEndNotice(detect, detecting, page === 'detect', job => job.status !== 'cancelled')
  const [tapNotice, dismissTap] = useEndNotice(tap, tapping, page === 'detect-tap', job => job.status !== 'cancelled')

  const left = train && training && train.kind === 'train' && trainExport
    ? secondsLeft(trainExport.epochSamples, train.totalEpochs, Date.now())
    : null
  const trainText = train && training ? trainLabel(train, left) : null

  // The browser tab tells how far a long job is, and that it ended, while another window is in front
  const ended = (notice: { status: string } | null, what: string) =>
    notice ? `${what}${notice.status === 'finished' ? '完成' : '出错'}` : null
  const tabTitle = trainText ? `${trainText.text} ${trainText.value}`
    : auto && labelling ? `自动标注 ${autoValue(auto)}`
      : detect && detecting ? `检测展示 ${detectValue(detect)}`
        : tap && tapping ? `检测并点击 ${detectTapValue(tap)}`
          : ended(trainNotice, trainNotice?.kind === 'export' ? '导出' : '训练')
            ?? ended(autoNotice, '自动标注')
            ?? ended(detectNotice, '检测展示')
            ?? ended(tapNotice, '检测并点击')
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
  if (tap && tapping && page !== 'detect-tap') {
    pills.push(<Pill key="detect-tap" label={`正在检测并点击，已点 ${tap.tapsDone} / ${tap.maxTaps}，查看`} onClick={onDetectTap}
      progress={tapping ? tapProgress(tap) : null}>
      <span className="job-pill-text">检测并点击</span><span className="job-pill-value">{detectTapValue(tap)}</span>
    </Pill>)
  } else if (tapNotice) {
    const done = tapNotice.status === 'finished'
    pills.push(<Notice key="detect-tap" ok={done} text={done ? '检测并点击完成' : '检测并点击出错'} action="查看"
      onOpen={() => { dismissTap(); onDetectTap() }} onDismiss={dismissTap} />)
  }

  if (pills.length === 0) return null
  return <div className="jobs" role="group" aria-label="后台任务">{pills}</div>
}
