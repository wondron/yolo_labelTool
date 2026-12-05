import { useEffect, useId, useRef, useState, type DragEvent, type FormEvent } from 'react'
import {
  CheckCircle2, CircleStop, Film, Info, LoaderCircle, Trash2, Upload, XCircle,
} from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { MessageBanner } from '../../components/MessageBanner'
import {
  applyVideoDetectJob, deleteVideoDetectSource, detectProgress, isPackaging, isVideoDetectActive, jobSummary, jobTitle,
  startVideoDetect, stopVideoDetect, uploadVideoDetectSource, type VideoDetectJob,
} from '../../entities/video-detect'
import { ApiError, apiUrl, errorMessage, isAbort } from '../../shared/api'
import { fileName, formatBytes, formatDuration } from '../../shared/lib'
import { EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import './video-detect.css'

function DetectLog({ lines, truncated }: { lines: readonly string[]; truncated: boolean }) {
  const body = useRef<HTMLPreElement>(null)
  const stick = useRef(true)
  useEffect(() => {
    const element = body.current
    if (!element || !stick.current) return
    element.scrollTop = element.scrollHeight
  }, [lines])
  if (lines.length === 0 && !truncated) return null
  return (
    <div className="vd-log">
      {truncated && <p className="vd-log-note">更早的日志已被截断，只保留最近部分。</p>}
      <pre
        ref={body}
        className="vd-log-body"
        onScroll={event => {
          const element = event.currentTarget
          stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24
        }}
      >{lines.join('\n')}</pre>
    </div>
  )
}

function DetectJobBanner({
  job, logLines, logTruncated, stopping, onStop,
}: {
  job: VideoDetectJob
  logLines: readonly string[]
  logTruncated: boolean
  stopping: boolean
  onStop: () => void
}) {
  const active = isVideoDetectActive(job)
  const progress = detectProgress(job)
  const packaging = isPackaging(job)
  const Icon = job.status === 'finished' ? CheckCircle2
    : job.status === 'failed' ? XCircle
      : LoaderCircle
  return (
    <div className={`vd-flow-status vd-job${active ? ' vd-job-active' : ''}`}>
      <div>
        <strong>
          <Icon size={16} className={active ? 'vd-spin' : undefined} />
          {jobTitle(job)}
        </strong>
        <p>{jobSummary(job)}</p>
        {active && progress !== null && (
          <progress className="mg-progress" aria-label={packaging ? '正在生成结果视频' : '检测进度'} value={progress} max={1} />
        )}
      </div>
      {active && (
        <button type="button" className="mg-btn mg-secondary" disabled={job.status === 'cancelling' || stopping}
          onClick={onStop}>
          <CircleStop size={15} />停止
        </button>
      )}
      <DetectLog lines={logLines} truncated={logTruncated} />
    </div>
  )
}

export function VideoDetectPanel() {
  const { videoDetect, refreshVideoDetect, setVideoDetect } = useWorkbench()
  const fileInput = useRef<HTMLInputElement>(null)
  const fileId = useId()
  const [banner, setBanner] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)
  const [confidence, setConfidence] = useState<number | null>(null)
  const [confidenceTouched, setConfidenceTouched] = useState(false)
  const [pendingModelPath, setPendingModelPath] = useState<string | null>(null)
  const [modelDialogOpen, setModelDialogOpen] = useState(false)
  const [modelDraft, setModelDraft] = useState('')
  const [uploading, setUploading] = useState(false)
  const [uploadFraction, setUploadFraction] = useState(0)
  const [starting, setStarting] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [playFailed, setPlayFailed] = useState(false)
  const [nextSourceNote, setNextSourceNote] = useState(false)
  const uploadAbort = useRef<AbortController | null>(null)

  const defaults = videoDetect?.defaults ?? null
  const source = videoDetect?.source ?? null
  const job = videoDetect?.job ?? null
  const active = isVideoDetectActive(job)
  const effectiveConfidence = confidence ?? defaults?.confidence ?? 0.25

  // Custom chip: pending path wins; else last finished/custom job without path needs re-specify
  const customName = pendingModelPath
    ? fileName(pendingModelPath)
    : (job?.modelSource === 'custom' ? job.modelName : null)
  const customNeedsPath = !pendingModelPath && job?.modelSource === 'custom'
  const modelChipLabel = customName
    ? (customNeedsPath ? `自定义 · ${customName}（请重新指定路径）` : `自定义 · ${customName}`)
    : `默认 · ${defaults?.modelName ?? '…'}`

  useEffect(() => {
    if (!defaults || confidenceTouched) return
    setConfidence(defaults.confidence)
  }, [defaults, confidenceTouched])

  useEffect(() => {
    if (videoDetect !== null) return
    void refreshVideoDetect().catch(error => {
      if (!isAbort(error)) setBanner({ kind: 'error', text: errorMessage(error) })
    })
  }, [videoDetect, refreshVideoDetect])

  useEffect(() => {
    setPlayFailed(false)
  }, [job?.id, job?.resultUrl])

  function acceptAttr(): string {
    if (!defaults) return 'video/*'
    return defaults.extensions.map(ext => `.${ext}`).join(',')
  }

  function limitHint(): string {
    if (!defaults) return ''
    return `可 ${defaults.extensions.join(' / ')} · 最大 ${formatBytes(defaults.maxVideoBytes)}`
  }

  async function handleUpload(file: File) {
    if (!file) return
    setBanner(null)
    setUploading(true)
    setUploadFraction(0)
    uploadAbort.current?.abort()
    const controller = new AbortController()
    uploadAbort.current = controller
    const wasActive = active
    try {
      const next = await uploadVideoDetectSource(file, setUploadFraction, controller.signal)
      setVideoDetect(current => current
        ? { ...current, source: next }
        : current)
      setNextSourceNote(wasActive)
      setBanner({ kind: 'success', text: wasActive
        ? '已准备下一轮视频。当前检测仍使用开始时的那份输入，不会被这次更换打断。'
        : `已上传 ${next.name}` })
      await refreshVideoDetect().catch(() => { /* source already applied */ })
    } catch (error) {
      if (!isAbort(error)) setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      if (uploadAbort.current === controller) uploadAbort.current = null
      setUploading(false)
      setUploadFraction(0)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  function onFileChosen(list: FileList | null) {
    const file = list?.[0]
    if (file) void handleUpload(file)
  }

  function onDrop(event: DragEvent) {
    event.preventDefault()
    if (uploading) return
    const file = event.dataTransfer.files?.[0]
    if (file) void handleUpload(file)
  }

  async function onDeleteSource() {
    if (active) {
      setBanner({ kind: 'error', text: '正在检测展示，无法删除当前视频。可先停止检测。' })
      return
    }
    setDeleting(true)
    setBanner(null)
    try {
      await deleteVideoDetectSource()
      setVideoDetect(current => current
        ? { ...current, source: null }
        : current)
      setNextSourceNote(false)
    } catch (error) {
      setBanner({ kind: 'error', text: error instanceof ApiError && error.code === 'VIDEO_DETECT_BUSY'
        ? '正在检测展示，无法删除当前视频。可先停止检测。'
        : errorMessage(error) })
    } finally {
      setDeleting(false)
    }
  }

  async function onStart() {
    if (!source || active || starting) return
    if (customNeedsPath) {
      setBanner({ kind: 'error', text: '自定义模型路径已失效，请重新指定 ONNX 路径或恢复默认模型。' })
      return
    }
    setStarting(true)
    setBanner(null)
    setNextSourceNote(false)
    try {
      const nextJob = await startVideoDetect({
        sourceId: source.id,
        confidence: effectiveConfidence,
        modelPath: pendingModelPath,
      })
      setVideoDetect(current => applyVideoDetectJob(current, nextJob))
      await refreshVideoDetect()
    } catch (error) {
      setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setStarting(false)
    }
  }

  async function onStop() {
    setStopping(true)
    try {
      const nextJob = await stopVideoDetect()
      setVideoDetect(current => applyVideoDetectJob(current, nextJob))
      await refreshVideoDetect()
    } catch (error) {
      setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setStopping(false)
    }
  }

  function confirmModel(event: FormEvent) {
    event.preventDefault()
    const path = modelDraft.trim()
    if (!path) return
    setPendingModelPath(path)
    setModelDialogOpen(false)
    setModelDraft('')
  }

  function restoreDefaultModel() {
    setPendingModelPath(null)
  }

  const showResult = job?.status === 'finished' && job.resultReady && job.resultUrl
  const resultSrc = showResult && job.resultUrl ? apiUrl(job.resultUrl) : null
  const downloadHref = showResult && job.downloadUrl ? apiUrl(job.downloadUrl) : null

  return (
    <div className="mg-page vd-page">
      {banner && <MessageBanner kind={banner.kind} onClose={() => setBanner(null)}>{banner.text}</MessageBanner>}

      <div className="mg-split">
        <div className="vd-main">
          <section className="mg-panel vd-source">
            <div className="mg-panel-heading">
              <div><h2>测试视频</h2><p>上传到检测展示专用临时区，不会写入标注工程。</p></div>
            </div>
            <div className="mg-panel-body">
              {!source && !uploading && (
                <EmptyState icon={Film} title="还没有测试视频"
                  description="上传一段视频，用当前默认模型逐帧检测，生成带框成片。不会写入标注工程。">
                  <button type="button" className="mg-btn mg-primary" onClick={() => fileInput.current?.click()}>
                    <Upload size={15} />选择视频
                  </button>
                  <p className="vd-hint">{limitHint()}</p>
                  <div
                    className="vd-drop"
                    onDragOver={event => event.preventDefault()}
                    onDrop={onDrop}
                  >或把视频拖到这里</div>
                </EmptyState>
              )}

              {uploading && (
                <div className="vd-upload">
                  <LoaderCircle size={18} className="vd-spin" />
                  <div>
                    <strong>正在上传…</strong>
                    <p>{Math.round(uploadFraction * 100)}%</p>
                    <progress className="mg-progress" aria-label="上传进度" value={uploadFraction} max={1} />
                  </div>
                </div>
              )}

              {source && !uploading && (
                <div className="vd-source-card">
                  <div>
                    <strong title={source.name}>{source.name}</strong>
                    <p>
                      {source.width}×{source.height}
                      {' · '}{source.fps.toFixed(1)} fps
                      {' · '}{formatDuration(source.durationSeconds, true)}
                      {' · '}{formatBytes(source.sizeBytes)}
                    </p>
                    {nextSourceNote && active && (
                      <p className="vd-next-note">已准备下一轮视频。当前检测仍使用开始时的那份输入，不会被这次更换打断。</p>
                    )}
                  </div>
                  <div className="vd-source-actions">
                    <button type="button" className="mg-btn mg-secondary" disabled={uploading}
                      onClick={() => fileInput.current?.click()}>
                      <Upload size={15} />更换视频
                    </button>
                    <button type="button" className="mg-btn mg-secondary" disabled={active || deleting}
                      title={active ? '正在检测展示，无法删除当前视频。可先停止检测。' : undefined}
                      onClick={() => void onDeleteSource()}>
                      <Trash2 size={15} />删除视频
                    </button>
                  </div>
                </div>
              )}

              <input id={fileId} ref={fileInput} type="file" hidden accept={acceptAttr()}
                onChange={event => onFileChosen(event.target.files)} />
            </div>
          </section>

          <section className="mg-panel vd-flow">
            <div className="mg-panel-heading">
              <div><h2>检测与成片</h2><p>逐帧 ONNX 检测，再合成带框展示视频。</p></div>
            </div>
            <div className="mg-panel-body">
              {job && (
                <DetectJobBanner
                  job={job}
                  logLines={videoDetect?.logLines ?? []}
                  logTruncated={videoDetect?.logTruncated ?? false}
                  stopping={stopping}
                  onStop={() => void onStop()}
                />
              )}

              <div className="vd-model-row">
                <span className="vd-chip" title="页面只显示文件名，不展示盘符路径">{modelChipLabel}</span>
                {!active && (
                  <>
                    <button type="button" className="mg-text-button" onClick={() => {
                      setModelDraft(pendingModelPath ?? '')
                      setModelDialogOpen(true)
                    }}>使用其它 ONNX…</button>
                    {(pendingModelPath || customNeedsPath) && (
                      <button type="button" className="mg-text-button" onClick={restoreDefaultModel}>恢复默认</button>
                    )}
                  </>
                )}
              </div>

              <div className="vd-actions">
                <button type="button" className="mg-btn mg-primary"
                  disabled={!source || active || starting || uploading || customNeedsPath}
                  onClick={() => void onStart()}>
                  {starting ? <LoaderCircle size={15} className="vd-spin" /> : null}
                  开始检测
                </button>
              </div>

              <details className="vd-advanced">
                <summary>进阶设置</summary>
                <label className="mg-range">置信度<strong>{effectiveConfidence.toFixed(2)}</strong>
                  <input type="range" min={0.01} max={0.99} step={0.01} value={effectiveConfidence}
                    disabled={active || !defaults}
                    onChange={event => {
                      setConfidenceTouched(true)
                      setConfidence(Number(event.target.value))
                    }} />
                </label>
              </details>

              {showResult && resultSrc && (
                <div className="vd-result">
                  <h3>结果视频</h3>
                  {!playFailed ? (
                    <video
                      key={job!.id}
                      className="vd-player"
                      controls
                      src={resultSrc}
                      onError={() => setPlayFailed(true)}
                    />
                  ) : (
                    <p className="vd-play-fallback">浏览器无法预览此格式，请下载查看。</p>
                  )}
                  <div className="vd-result-meta">
                    <span>模型：{job!.modelName} · {job!.modelSource === 'custom' ? '自定义' : '默认模型'}</span>
                    <span>置信度 {job!.confidence.toFixed(2)}</span>
                    {job!.device && <span>{job!.device}</span>}
                    <span>检出 {job!.boxesTotal} 框</span>
                  </div>
                  {downloadHref && (
                    <a className="mg-btn mg-secondary" href={downloadHref} download={job!.resultName ?? undefined}>
                      下载 {job!.resultName ?? '结果视频'}
                    </a>
                  )}
                </div>
              )}
            </div>
          </section>

          <div className="mg-info"><Info size={14} /><p>本页不写回标注工程的 images / labels。切换保存位置不影响正在进行的检测作业。</p></div>
        </div>

        <aside>
          <section className="mg-panel mg-aside">
            <div className="mg-panel-heading"><div><h2>说明</h2></div></div>
            <div className="mg-panel-body vd-aside">
              <p>用标注服务上的默认 ONNX（或你指定的本机模型）对测试视频逐帧检测，生成带框成片，方便快速查看效果。</p>
              <ul>
                <li>输入走专用上传接口，不进入工程区视频库。</li>
                <li>进度按帧更新；帧满后还会封装结果视频。</li>
                <li>活动中可先上传下一轮源，不会打断当前检测。</li>
              </ul>
              {defaults && <p className="vd-hint">{limitHint()}</p>}
            </div>
          </section>
        </aside>
      </div>

      {modelDialogOpen && (
        <Dialog title="使用其它 ONNX" onClose={() => setModelDialogOpen(false)}>
          <form className="dialog-content vd-model-form" onSubmit={confirmModel}>
            <p>填写标注服务所在电脑上的 ONNX 路径；页面上只显示文件名。</p>
            <label>
              ONNX 路径
              <input
                data-dialog-initial-focus
                type="text"
                value={modelDraft}
                onChange={event => setModelDraft(event.target.value)}
                placeholder="例如 C:\models\yolo26.onnx"
                spellCheck={false}
              />
            </label>
            <div className="dialog-actions">
              <button type="button" className="mg-btn mg-secondary" onClick={() => setModelDialogOpen(false)}>取消</button>
              <button type="submit" className="mg-btn mg-primary" disabled={!modelDraft.trim()}>确认</button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  )
}
