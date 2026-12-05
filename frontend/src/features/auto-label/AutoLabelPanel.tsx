import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowRight, CheckCheck, CheckCircle2, Eraser, Film, Info, LoaderCircle, WandSparkles } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { MessageBanner } from '../../components/MessageBanner'
import {
  EXPORT_COMMAND, clearSuggestions, confirmSuggestions, isLabelling, readModel, startAutoLabel, stopAutoLabel,
  type AutoLabel, type ClassMap, type ModelInfo,
} from '../../entities/auto-label'
import { addClass } from '../../entities/label-class'
import { isTrainExportActive } from '../../entities/train-export'
import { isExtracting, pendingCount, type Video } from '../../entities/video'
import { errorMessage, isAbort } from '../../shared/api'
import { fileName, samePath } from '../../shared/lib'
import { Command, EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import { ClassMapTable } from './ClassMapTable'
import { JobStatus } from './JobStatus'
import { defaultClassMap, withName } from './classMap'
import '../../components/management.css'
import './auto-label.css'

/** Frames a run goes through: those nobody has decided, earlier suggestions included. */
function openCount(video: Video): number {
  return pendingCount(video) + video.suggestedCount
}

interface Props {
  /** The model picked last on this page, or handed over by the dataset page; null: the one of the latest run. */
  modelPath: string | null
  /** A model was read and is the one shown. */
  onModelPath: (path: string) => void
  /** Open the frames of a video that wait to be confirmed. */
  onReview: (videoKey: string) => void
  onImport: () => void
  /** Where a model is trained and exported. */
  onTrain: () => void
}

export function AutoLabelPanel(props: Props) {
  const { autoLabel } = useWorkbench()
  if (!autoLabel) return <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取设置…</h3></div>
  return <AutoLabelForm autoLabel={autoLabel} {...props} />
}

function AutoLabelForm({ autoLabel: { choices, job }, modelPath, onModelPath, onReview, onImport, onTrain }: Props & { autoLabel: AutoLabel }) {
  const { videos, classes, trainExport, setClasses, setAutoLabel, refreshAutoLabel, refreshVideos } = useWorkbench()
  const [path, setPath] = useState(modelPath ?? choices.modelPath)
  const [confidence, setConfidence] = useState(choices.confidence)
  const [model, setModel] = useState<ModelInfo | null>(null)
  const [modelError, setModelError] = useState<string | null>(null)
  const [reading, setReading] = useState(false)
  const [classMap, setClassMap] = useState<ClassMap>(new Map())
  // What the user ticked or unticked; every other video is in as long as it has frames without any annotation
  const [ticks, setTicks] = useState<ReadonlyMap<string, boolean>>(new Map())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [asking, setAsking] = useState<{ action: 'confirm' | 'clear'; video: Video } | null>(null)
  const readingModel = useRef<AbortController | null>(null)

  async function read(text: string) {
    readingModel.current?.abort()
    const controller = new AbortController()
    readingModel.current = controller
    setReading(true)
    setModel(null)
    setModelError(null)
    try {
      const info = await readModel(text, controller.signal)
      setModel(info)
      setPath(info.path)
      setClassMap(defaultClassMap(info.classes, classes, choices.classMap))
      onModelPath(info.path)
    } catch (cause) {
      if (!isAbort(cause)) setModelError(errorMessage(cause))
    } finally {
      if (readingModel.current === controller) setReading(false)
    }
  }

  // The model picked last (or of the latest run), and a run that another window may have started
  useEffect(() => {
    void read(modelPath ?? choices.modelPath)
    void refreshAutoLabel()
    return () => readingModel.current?.abort()
  }, []) // once: later the user decides which model is read

  function pick(next: string) {
    setPath(next)
    void read(next)
  }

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

  const labelling = isLabelling(job)
  const open = videos.filter(video => openCount(video) > 0)
  const isTicked = (video: Video) => labelling ? job!.videoKeys.includes(video.key) : ticks.get(video.key) ?? pendingCount(video) > 0
  const chosen = open.filter(isTicked)
  const frames = chosen.reduce((sum, video) => sum + openCount(video), 0)
  const redone = chosen.reduce((sum, video) => sum + video.suggestedCount, 0)
  const toReview = job && videos.find(video => job.videoKeys.includes(video.key) && video.suggestedCount > 0)
  const missing = !model ? '先读取模型' : classMap.size === 0 ? '先在「类别对应」里选择要标的类别' : chosen.length === 0 ? '先勾选视频' : null
  const hint = missing ?? (redone > 0 ? `其中 ${redone} 帧待确认的会重新标` : null)

  // Models that are likely wanted: the one just exported on the dataset page, and the default one
  const trainJob = trainExport?.job ?? null
  const exported = trainJob?.kind === 'export' && trainJob.status === 'finished' ? trainJob.onnxPath : null
  const picks = [
    exported ? { label: '刚导出的', path: exported } : null,
    trainExport ? { label: '默认', path: trainExport.defaults.defaultModelPath } : null,
  ].filter((entry): entry is { label: string; path: string } => entry !== null && !samePath(entry.path, path))
    .filter((entry, index, all) => all.findIndex(other => samePath(other.path, entry.path)) === index)
  const training = isTrainExportActive(trainJob) && trainJob?.kind === 'train' ? trainJob : null

  const start = () => run(async () => {
    setAutoLabel(await startAutoLabel({ modelPath: model!.path, confidence, classMap }, chosen.map(video => video.key)))
    setTicks(new Map())
    await refreshVideos() // a short run may have ended already
  })

  const addFromModel = (name: string) => run(async () => {
    const next = await addClass(name)
    setClasses(next)
    setClassMap(withName(classMap, name, next.at(-1)!.id))
  })

  const decideAll = () => run(async () => {
    const { action, video } = asking!
    try {
      await (action === 'confirm' ? confirmSuggestions : clearSuggestions)(video.key)
      setAsking(null)
    } finally {
      await refreshVideos() // also after a failure: some frames may be done
    }
  })

  return <div className="mg-page">
    {error && !asking && <MessageBanner kind="error" onClose={() => setError(null)}>{error}</MessageBanner>}
    {job && <JobStatus job={job} busy={busy} onStop={() => void run(async () => setAutoLabel(await stopAutoLabel()))}
      onReview={toReview ? () => onReview(toReview.key) : null} />}
    <div className="mg-split">
      <div className="al-main">
        <section className="mg-panel" aria-label="选择视频">
          <div className="mg-panel-heading"><h2>要标注的视频</h2>
            {open.length > 1 && <label className="mg-check-all"><input type="checkbox" checked={chosen.length === open.length} disabled={labelling}
              ref={element => { if (element) element.indeterminate = chosen.length > 0 && chosen.length < open.length }}
              onChange={() => setTicks(new Map(open.map(video => [video.key, chosen.length < open.length])))} />全选</label>}
          </div>
          {open.length === 0
            ? <EmptyState icon={Film} title={videos.length === 0 ? '还没有视频' : '没有需要标注的帧'} description={videos.length === 0
              ? '先导入视频，抽出图片后就能自动标注。'
              : '每一帧都已标注或跳过。导入新视频后再来。'}>
              <button type="button" className="mg-btn mg-secondary" onClick={onImport}>导入视频<ArrowRight size={16} /></button>
            </EmptyState>
            : <ul className="mg-checklist al-videos">{open.map(video => <li key={video.key}>
              <label>
                <input type="checkbox" checked={isTicked(video)} disabled={labelling} onChange={() => setTicks(new Map(ticks).set(video.key, !isTicked(video)))} />
                <span title={video.name}>{video.name}</span>
                <small>未标 {pendingCount(video)}{video.suggestedCount > 0 && ` · 待确认 ${video.suggestedCount}`}{isExtracting(video) && ' · 还在抽帧'}</small>
              </label>
              {video.suggestedCount > 0 && <span className="al-actions">
                <button type="button" className="mg-text-button" onClick={() => onReview(video.key)}>去检查</button>
                <button type="button" className="mg-text-button" disabled={labelling} onClick={() => { setError(null); setAsking({ action: 'confirm', video }) }}>全部确认</button>
                <button type="button" className="mg-text-button" disabled={labelling} onClick={() => { setError(null); setAsking({ action: 'clear', video }) }}>清除</button>
              </span>}
            </li>)}</ul>}
        </section>
        {model && <ClassMapTable modelClasses={model.classes} classes={classes} map={classMap} busy={busy} onChange={setClassMap} onAddClass={name => void addFromModel(name)} />}
        <div className="mg-info"><Info size={14} /><p>模型标的框是「待确认」，不进数据集。到标注工作台逐帧检查：都对按 <kbd>S</kbd>，有错直接改。人标过和跳过的帧不会动；待确认的帧再次自动标注时会重新标。</p></div>
      </div>
      <aside>
        <section className="mg-panel mg-aside">
          <h2>模型</h2>
          <form onSubmit={(event: FormEvent) => { event.preventDefault(); void read(path) }}>
            <label className="mg-field" htmlFor="al-model">YOLO26 模型文件（ONNX 格式）</label>
            <div className="al-model">
              <input id="al-model" placeholder="D:\models\yolo26.onnx" maxLength={1000} value={path} disabled={labelling} aria-invalid={modelError !== null}
                onChange={event => { setPath(event.target.value); readingModel.current?.abort(); setModel(null); setModelError(null); setReading(false) }} />
              <button type="submit" className="mg-btn mg-secondary" disabled={reading || labelling || !path.trim()}>{reading && <LoaderCircle size={14} className="spin" />}读取</button>
            </div>
          </form>
          {modelError && <p className="mg-field-error" role="alert">{modelError}</p>}
          {model && <p className="al-model-ok"><CheckCircle2 size={14} /><span><code title={model.path}>{fileName(model.path)}</code> · 能识别 {model.classes.length} 个类别</span></p>}
          {!labelling && picks.length > 0 && <div className="al-picks" aria-label="换用模型">
            <span>换用</span>
            {picks.map(entry => <button type="button" key={entry.path} className="al-pick" title={entry.path} disabled={reading} onClick={() => pick(entry.path)}>
              {entry.label}<code>{fileName(entry.path)}</code>
            </button>)}
          </div>}
          <label className="mg-range">置信度<strong>{confidence.toFixed(2)}</strong>
            <input type="range" min={0.01} max={0.99} step={0.01} value={confidence} disabled={labelling} onChange={event => setConfidence(Number(event.target.value))} />
            <small>低于它的框不要。调低不容易漏，但错框会变多。</small>
          </label>
          <button type="button" className="mg-btn mg-primary mg-full" disabled={busy || labelling || missing !== null} onClick={() => void start()}>
            {busy || labelling ? <LoaderCircle size={16} className="spin" /> : <WandSparkles size={16} />}{labelling ? '正在自动标注…' : `开始自动标注（${frames} 帧）`}
          </button>
          {!labelling && hint && <p>{hint}</p>}
          {training && <p className="al-note">正在训练模型{training.currentEpoch !== null && training.totalEpochs ? `（第 ${training.currentEpoch} / ${training.totalEpochs} 轮）` : ''}：训练和自动标注都用显卡，同时跑会互相拖慢。</p>}
        </section>
        {!model && !reading && <div className="mg-info"><Info size={14} /><div className="al-no-model">
          <p>还没有模型？先手工标一部分帧，到「生成数据集」训练并导出 ONNX，导出后点「用它自动标注」就会带着模型回到这里。</p>
          <button type="button" className="mg-btn mg-secondary mg-small" onClick={onTrain}>去训练<ArrowRight size={14} /></button>
          <details>
            <summary>模型在别的机器上训练？</summary>
            <p>在装有 ultralytics 的环境里把 best.pt 导出成 ONNX，再把文件路径填到上面：</p>
            <Command>{EXPORT_COMMAND}</Command>
          </details>
        </div></div>}
      </aside>
    </div>

    {asking && <Dialog title={asking.action === 'confirm' ? '全部确认' : '清除自动标注'} dismissDisabled={busy} onClose={() => setAsking(null)}>
      <div className="dialog-content">
        {asking.action === 'confirm'
          ? <p>「{asking.video.name}」还有 <strong>{asking.video.suggestedCount} 帧</strong>是模型标的、没有人看过。全部确认后它们会直接进入数据集，错框和漏框也一起进去。</p>
          : <p>「{asking.video.name}」里 {asking.video.suggestedCount} 帧待确认的框会被删除，这些帧变回未标注。人标过的不受影响，之后可以再次自动标注。</p>}
        {error && <p className="mg-field-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={busy} onClick={() => setAsking(null)}>取消</button>
          <button type="button" className={`mg-btn ${asking.action === 'confirm' ? 'mg-primary' : 'mg-danger'}`} disabled={busy} onClick={() => void decideAll()}>
            {busy ? <LoaderCircle size={14} className="spin" /> : asking.action === 'confirm' ? <CheckCheck size={15} /> : <Eraser size={15} />}{asking.action === 'confirm' ? '全部确认' : '清除'}
          </button>
        </div>
      </div>
    </Dialog>}
  </div>
}
