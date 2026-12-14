import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { ArrowRight, CheckCircle2, CircleStop, Film, Info, LoaderCircle, RefreshCw, ScanSearch, XCircle } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import { isLabelling } from '../../entities/auto-label'
import {
  IOU_RANGE, NO_CHECK_FILTER, getLabelCheck, isCheckingLabels, startLabelCheck, stopLabelCheck,
  type LabelCheck, type LabelCheckFilter, type LabelCheckJob,
} from '../../entities/label-check'
import { isTrainExportActive } from '../../entities/train-export'
import type { Video } from '../../entities/video'
import { isVideoDetectActive } from '../../entities/video-detect'
import { errorMessage, isAbort } from '../../shared/api'
import { fileName, samePath } from '../../shared/lib'
import { EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import { CheckSummary } from './CheckSummary'
import { FrameList, type CheckFocus } from './FrameList'
import { STATUS_TITLES, jobSummary } from './format'
import '../../components/management.css'
import './label-check.css'

/**
 * 这一页上看到哪儿了。由外面记着：这一页换到别的页面时不留着，回来时凭它回到原来的筛选和那一页，从标注工作台
 * 回来时翻到去之前看的那一帧。
 */
export interface LabelCheckPlace {
  /** 是哪一次检查的结果（它的开始时间）：每检查一次是一份新的结果，之前看到哪儿不算了。 */
  startedAt: string | null
  filter: LabelCheckFilter
  /** 列表从第几帧开始（翻页）。 */
  offset: number
  /** 去标注工作台改的那一帧；回到这一页、翻到它以后清掉。 */
  focus: CheckFocus | null
}

export const NO_CHECK_PLACE: LabelCheckPlace = { startedAt: null, filter: NO_CHECK_FILTER, offset: 0, focus: null }

interface Props {
  place: LabelCheckPlace
  onPlace: Dispatch<SetStateAction<LabelCheckPlace>>
  /** 到标注工作台改这一帧。 */
  onAnnotate: (videoKey: string, index: number) => void
  /** 去训练、导出模型的地方。 */
  onTrain: () => void
  /** 去标注工作台。 */
  onLabel: () => void
}

/**
 * 标注质检：用训练好的模型把已标注的帧再推理一遍，和标注对比，把对不上的帧按差得多少排出来。每一处可以在这一页
 * 上直接按模型的改（这会改那一帧的标注文件）或标明不改，都能撤销；要自己画的去标注工作台，回来还在原处。检查本身
 * 不改标注文件；结果只在后端的内存里，后端重启后要重新检查。
 */
export function LabelCheckPanel(props: Props) {
  const { labelCheck, setLabelCheck } = useWorkbench()
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  // 别的窗口可能刚开始或刚做完一次：打开这一页就读一遍
  useEffect(() => {
    const controller = new AbortController()
    getLabelCheck(controller.signal)
      .then(next => { setLabelCheck(next); setError(null) })
      .catch(cause => { if (!isAbort(cause)) setError(errorMessage(cause)) })
    return () => controller.abort()
  }, [attempt, setLabelCheck])

  if (!labelCheck) {
    return error ? (
      <div className="mg-page">
        <MessageBanner kind="error">
          {error} <button type="button" className="mg-text-button" onClick={() => { setError(null); setAttempt(value => value + 1) }}>
            <RefreshCw size={13} />重试
          </button>
        </MessageBanner>
      </div>
    ) : <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取设置…</h3></div>
  }
  return <LabelCheckForm labelCheck={labelCheck} {...props} />
}

/** 最近一次检查：进度，然后是比出了什么。 */
function JobStatus({ job, busy, onStop }: { job: LabelCheckJob; busy: boolean; onStop: () => void }) {
  const active = isCheckingLabels(job)
  return (
    <section className="mg-panel lc-job" aria-label="标注质检进度">
      <div>
        <strong role="status">
          {active ? <LoaderCircle size={15} className="spin" /> : job.status === 'failed' ? <XCircle size={15} /> : <CheckCircle2 size={15} />}
          {STATUS_TITLES[job.status]}
        </strong>
        <p>{jobSummary(job)}{job.status === 'running' && job.device === 'CPU' && '用的是 CPU，会比较慢。'}</p>
        {active && <progress className="mg-progress" aria-label="标注质检进度" value={job.done} max={Math.max(job.total, 1)} />}
      </div>
      {active && (
        <button type="button" className="mg-btn mg-secondary" disabled={busy} onClick={onStop}><CircleStop size={16} />停止</button>
      )}
    </section>
  )
}

function LabelCheckForm({
  labelCheck: { choices, job }, place, onPlace, onAnnotate, onTrain, onLabel,
}: Props & { labelCheck: LabelCheck }) {
  const {
    videos, classes, trainExport, autoLabel, videoDetect, whack, setLabelCheck, noteLabelEdit, flushLabels,
  } = useWorkbench()
  // 上一次检查用的设置；还没检查过就用自动标注上次的模型（没有就是默认模型）
  const [path, setPath] = useState(job?.modelPath || choices.modelPath)
  const [confidence, setConfidence] = useState(job ? job.confidence : choices.confidence)
  const [iou, setIou] = useState(job ? job.iou : choices.iou)
  // 用户勾上或去掉的；没动过的：检查过就是上次检查的那些视频（改完标注多半要重查同一批），没检查过就全勾上
  const [ticks, setTicks] = useState<ReadonlyMap<string, boolean>>(new Map())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // 每检查一次是一份新的结果：记着的是另一次检查看到哪儿的话，从头看
  const startedAt = job?.startedAt ?? null
  const view = place.startedAt === startedAt ? place : NO_CHECK_PLACE

  async function run(change: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await change()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  const checking = isCheckingLabels(job)
  const labelled = videos.filter(video => video.doneCount > 0)
  // 上次检查的视频都不在了（删掉了）就当没检查过
  const lastKeys = job && labelled.some(video => job.videoKeys.includes(video.key)) ? job.videoKeys : null
  const lastChecked = (video: Video) => lastKeys?.includes(video.key) ?? true
  const isTicked = (video: Video) => (checking ? lastChecked(video) : ticks.get(video.key) ?? lastChecked(video))
  const chosen = labelled.filter(isTicked)
  const frames = chosen.reduce((sum, video) => sum + video.doneCount, 0)

  // 别的任务正在用显卡做推理时后端不让开始：先在这里说明，不等点了才知道
  const blocked = isLabelling(autoLabel?.job) ? '自动标注正在进行：等它完成或先停止，再来检查。'
    : isVideoDetectActive(videoDetect?.job) ? '正在检测展示视频：等它完成或先取消，再来检查。'
      : whack?.state === 'connecting' || whack?.state === 'connected'
        ? '打地鼠正连着设备、在用显卡，检查会拖慢它的点击：先到「打地鼠」页断开设备，再来检查。'
        : null
  const missing = !path.trim() ? '先填模型文件的路径' : labelled.length === 0 ? '还没有已标注的帧' : chosen.length === 0 ? '先勾选视频' : null

  // 多半要用的模型：刚在「生成数据集」页导出的、自动标注上次用的、默认的
  const trainJob = trainExport?.job ?? null
  const exported = trainJob?.kind === 'export' && trainJob.status === 'finished' ? trainJob.onnxPath : null
  const picks = [
    exported ? { label: '刚导出的', path: exported } : null,
    choices.modelPath ? { label: '自动标注用的', path: choices.modelPath } : null,
    trainExport ? { label: '默认', path: trainExport.defaults.defaultModelPath } : null,
  ].filter((entry): entry is { label: string; path: string } => entry !== null && !samePath(entry.path, path))
    .filter((entry, index, all) => all.findIndex(other => samePath(other.path, entry.path)) === index)
  const training = isTrainExportActive(trainJob) && trainJob?.kind === 'train'

  const start = () => run(async () => {
    setLabelCheck(await startLabelCheck({ modelPath: path.trim(), confidence, iou }, chosen.map(video => video.key)))
    setTicks(new Map())
  })

  /** 改这一页看到哪儿：记着的是另一次检查的话，先当它是从头看的。 */
  const move = useCallback((change: (current: LabelCheckPlace) => LabelCheckPlace) => {
    onPlace(current => ({ ...change(current.startedAt === startedAt ? current : NO_CHECK_PLACE), startedAt }))
  }, [onPlace, startedAt])
  const setFilter = useCallback((filter: LabelCheckFilter) => move(current => ({ ...current, filter, offset: 0 })), [move])
  const setOffset = useCallback((offset: number) => move(current => ({ ...current, offset })), [move])
  const takeFocus = useCallback(() => move(current => ({ ...current, focus: null })), [move])
  /** 去标注工作台改一帧：记下是哪一帧，回来时列表翻到它那里。 */
  const annotateFrame = useCallback((videoKey: string, index: number, zoomed: boolean) => {
    move(current => ({ ...current, focus: { videoKey, index, zoomed } }))
    onAnnotate(videoKey, index)
  }, [move, onAnnotate])
  // 处理了一帧、或列表重读以后，「还有几帧没处理」跟着变。两个函数不能跟着 job 换：列表拿它们当依赖，换了会重读
  const latest = useRef({ choices, job })
  useEffect(() => { latest.current = { choices, job } })
  const showJob = useCallback((next: LabelCheckJob) => {
    setLabelCheck({ choices: latest.current.choices, job: next })
  }, [setLabelCheck])
  const showOpen = useCallback((open: number) => {
    const now = latest.current
    if (now.job && now.job.open !== open) setLabelCheck({ choices: now.choices, job: { ...now.job, open } })
  }, [setLabelCheck])
  // 从汇总的表里点了一个数：列表在下面，带过去
  const pickFromSummary = (filter: LabelCheckFilter) => {
    setFilter(filter)
    document.querySelector('.lc-list')?.scrollIntoView({ block: 'start', behavior: 'auto' })
  }

  return (
    <div className="mg-page lc-page">
      {error && <MessageBanner kind="error" onClose={() => setError(null)}>{error}</MessageBanner>}
      {job && <JobStatus job={job} busy={busy} onStop={() => void run(async () => setLabelCheck(await stopLabelCheck()))} />}
      <div className="mg-split lc-split">
        <div className="lc-main">
          {job ? (
            <>
              <CheckSummary job={job} classes={classes} filter={view.filter} onFilter={pickFromSummary} />
              {/* 每检查一次是一份新的结果：列表从头来 */}
              <FrameList key={job.startedAt} job={job} videos={videos} classes={classes} filter={view.filter} offset={view.offset}
                focus={view.focus} onFilter={setFilter} onOffset={setOffset} onFocusTaken={takeFocus} onAnnotate={annotateFrame}
                onJob={showJob} onOpen={showOpen} onLabelsChanged={noteLabelEdit} beforeRead={flushLabels} onError={setError} />
            </>
          ) : (
            <section className="mg-panel">
              {labelled.length === 0 ? (
                <EmptyState icon={Film} title="还没有已标注的帧"
                  description="标注质检比的是人标过的帧：先在标注工作台标一些，训练出模型，再回来检查。">
                  <button type="button" className="mg-btn mg-secondary" onClick={onLabel}>去标注<ArrowRight size={16} /></button>
                </EmptyState>
              ) : (
                <EmptyState icon={ScanSearch} title="用模型检查标注"
                  description={'选一个训练好的模型，把已标注的帧再推理一遍，和标注对比：漏标、多标、类别不同、框没对齐的帧会按差得多少排出来，'
                    + '每一处可以直接按模型的改，或标明不改。检查本身不改标注文件。'} />
              )}
            </section>
          )}
          <div className="mg-info">
            <Info size={14} />
            <p>
              模型是从这些标注里学出来的：它和某一帧对不上，可能是标注错了，也可能是模型错了，每一处都要人看一眼再决定。
              「按模型改」会直接改那一帧的标注文件，可以撤销；「不改」只记在这次的结果里。改完标注后重新训练，再来检查一遍。
              结果只留在后端的内存里：后端重启或重新检查以后，标过「不改」的要重新标。
            </p>
          </div>
        </div>

        <aside>
          <section className="mg-panel mg-aside">
            <h2>检查设置</h2>
            <label className="mg-field" htmlFor="lc-model">YOLO26 模型文件（ONNX 格式）
              <input id="lc-model" placeholder="D:\models\yolo26.onnx" maxLength={1000} value={path} disabled={checking}
                onChange={event => setPath(event.target.value)} />
            </label>
            {!checking && picks.length > 0 && (
              <div className="lc-picks" aria-label="换用模型">
                <span>换用</span>
                {picks.map(entry => (
                  <button type="button" key={entry.path} className="lc-pick" title={entry.path} onClick={() => setPath(entry.path)}>
                    {entry.label}<code>{fileName(entry.path)}</code>
                  </button>
                ))}
              </div>
            )}
            <label className="mg-range">置信度<strong>{confidence.toFixed(2)}</strong>
              <input type="range" min={0.01} max={0.99} step={0.01} value={confidence} disabled={checking}
                onChange={event => setConfidence(Number(event.target.value))} />
              <small>模型低于它的框不算。调高：只有模型很有把握的才算漏标；调低：提示变多，也更杂。</small>
            </label>
            <label className="mg-range">重叠阈值<strong>{iou.toFixed(2)}</strong>
              <input type="range" min={IOU_RANGE.min} max={IOU_RANGE.max} step={0.05} value={iou} disabled={checking}
                onChange={event => setIou(Number(event.target.value))} />
              <small>标注的框和模型的框重叠（IoU）到这个程度才算对上。调高：框画得不够准的也会列为「没对齐」。</small>
            </label>

            <div className="lc-videos-head">
              <h3>要检查的视频</h3>
              {labelled.length > 1 && (
                <label className="mg-check-all">
                  <input type="checkbox" checked={chosen.length === labelled.length} disabled={checking}
                    ref={element => { if (element) element.indeterminate = chosen.length > 0 && chosen.length < labelled.length }}
                    onChange={() => setTicks(new Map(labelled.map(video => [video.key, chosen.length < labelled.length])))} />全选
                </label>
              )}
            </div>
            {labelled.length === 0 ? <p className="lc-none">没有已标注的帧。</p> : (
              <ul className="mg-checklist lc-videos">
                {labelled.map(video => (
                  <li key={video.key}>
                    <label>
                      <input type="checkbox" checked={isTicked(video)} disabled={checking}
                        onChange={() => setTicks(new Map(ticks).set(video.key, !isTicked(video)))} />
                      <span title={video.name}>{video.name}</span>
                      <small>已标注 {video.doneCount}</small>
                    </label>
                  </li>
                ))}
              </ul>
            )}

            <button type="button" className="mg-btn mg-primary mg-full" disabled={busy || checking || blocked !== null || missing !== null}
              onClick={() => void start()}>
              {busy || checking ? <LoaderCircle size={16} className="spin" /> : <ScanSearch size={16} />}
              {checking ? '正在检查…' : job ? `重新检查（${frames} 帧）` : `开始检查（${frames} 帧）`}
            </button>
            {!checking && (blocked ?? missing) && <p>{blocked ?? missing}</p>}
            {training && <p className="lc-note">正在训练模型：训练和标注质检都用显卡，同时跑会互相拖慢。</p>}
          </section>
          {!path.trim() && (
            <div className="mg-info">
              <Info size={14} />
              <div className="lc-no-model">
                <p>还没有模型？到「生成数据集」训练并导出 ONNX，再把导出的文件路径填到上面。</p>
                <button type="button" className="mg-btn mg-secondary mg-small" onClick={onTrain}>去训练<ArrowRight size={14} /></button>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}
