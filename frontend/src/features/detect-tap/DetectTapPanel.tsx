import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  CheckCircle2, CircleStop, Info, LoaderCircle, MousePointerClick, RefreshCw, Smartphone, XCircle,
} from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { MessageBanner } from '../../components/MessageBanner'
import {
  applyDetectTapJob, isDetectTapActive, isDeviceReady, jobSummary, jobTitle,
  postDetectTapPreview, startDetectTap, stopDetectTap, tapProgress, type DetectTapDetection, type DetectTapDevice,
  type DetectTapJob, type DetectTapMode,
} from '../../entities/detect-tap'
import { classColor, classTextColor, type LabelClass } from '../../entities/label-class'
import { apiUrl, errorMessage, isAbort } from '../../shared/api'
import { fileName } from '../../shared/lib'
import { EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import './detect-tap.css'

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
    <div className="dt-log">
      {truncated && <p className="dt-log-note">更早的日志已被截断，只保留最近部分。</p>}
      <pre
        ref={body}
        className="dt-log-body"
        onScroll={event => {
          const element = event.currentTarget
          stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24
        }}
      >{lines.join('\n')}</pre>
    </div>
  )
}

function JobBanner({
  job, logLines, logTruncated, stopping, onStop,
}: {
  job: DetectTapJob
  logLines: readonly string[]
  logTruncated: boolean
  stopping: boolean
  onStop: () => void
}) {
  const active = isDetectTapActive(job)
  const Icon = job.status === 'finished' ? CheckCircle2
    : job.status === 'failed' ? XCircle
      : LoaderCircle
  return (
    <div className={`dt-flow-status dt-job${active ? ' dt-job-active' : ''}`}>
      <div>
        <strong>
          <Icon size={16} className={active ? 'dt-spin' : undefined} />
          {jobTitle(job)}
        </strong>
        <p>{jobSummary(job)}{active ? ` · ${job.currentStep}` : ''}</p>
        {active && (
          <progress className="mg-progress" aria-label="点击进度" value={tapProgress(job)} max={1} />
        )}
      </div>
      {active && (
        <button type="button" className="mg-btn mg-secondary" disabled={job.status === 'cancelling' || stopping}
          onClick={onStop}>
          <CircleStop size={15} />取消
        </button>
      )}
      <DetectLog lines={logLines} truncated={logTruncated} />
    </div>
  )
}

function deviceHeadline(device: DetectTapDevice): { kind: 'ok' | 'warn' | 'bad'; text: string } {
  if (!device.adbAvailable) {
    return { kind: 'bad', text: '本机未找到 adb。请安装 Android platform-tools 并保证标注服务能调用。' }
  }
  if (device.state === 'unauthorized') {
    return { kind: 'warn', text: '设备未授权调试。请在平板/手机上点「允许 USB 调试」，小米还需开启「USB 调试（安全设置）」。' }
  }
  if (device.state === 'offline') {
    return { kind: 'bad', text: '设备离线，请重新插拔或重连无线调试。' }
  }
  if (!device.connected || device.state === 'none' || !device.state) {
    return { kind: 'bad', text: '未检测到安卓设备。请用 USB 或无线调试连接，并只保留一台。' }
  }
  if (device.state === 'device') {
    const transport = device.transport === 'usb' ? 'USB' : device.transport === 'tcp' ? 'Wi‑Fi' : null
    const name = device.model || device.product || '安卓设备'
    return { kind: 'ok', text: ['已连接', transport, name].filter(Boolean).join(' · ') }
  }
  return { kind: 'warn', text: `设备状态：${device.state}` }
}

function sortedDetections(list: readonly DetectTapDetection[]): DetectTapDetection[] {
  return [...list].sort((a, b) => b.confidence - a.confidence || a.classId - b.classId)
}

export function DetectTapPanel() {
  const { detectTap, refreshDetectTap, setDetectTap, classes, workspace } = useWorkbench()
  const [banner, setBanner] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)
  const [selectedClassIds, setSelectedClassIds] = useState<number[]>([])
  const [confidence, setConfidence] = useState<number | null>(null)
  const [confidenceTouched, setConfidenceTouched] = useState(false)
  const [tapIntervalMs, setTapIntervalMs] = useState<number | null>(null)
  const [intervalTouched, setIntervalTouched] = useState(false)
  const [maxTaps, setMaxTaps] = useState<number | null>(null)
  const [maxTapsTouched, setMaxTapsTouched] = useState(false)
  const [sameFrame, setSameFrame] = useState(false)
  const [pendingModelPath, setPendingModelPath] = useState<string | null>(null)
  const [modelDialogOpen, setModelDialogOpen] = useState(false)
  const [modelDraft, setModelDraft] = useState('')
  const [previewing, setPreviewing] = useState(false)
  const [starting, setStarting] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [refreshing, setRefreshing] = useState(false)

  const defaults = detectTap?.defaults ?? null
  const device = detectTap?.device ?? null
  const preview = detectTap?.preview ?? null
  const job = detectTap?.job ?? null
  const active = isDetectTapActive(job)
  const ready = device ? isDeviceReady(device) : false
  const effectiveConfidence = confidence ?? defaults?.confidence ?? 0.25
  const effectiveInterval = tapIntervalMs ?? defaults?.tapIntervalMs ?? 800
  const effectiveMaxTaps = maxTaps ?? defaults?.maxTaps ?? 50
  const mode: DetectTapMode = sameFrame ? 'same_frame' : 'rescan'

  const customName = pendingModelPath
    ? fileName(pendingModelPath)
    : (preview?.modelSource === 'custom' ? preview.modelName
      : job?.modelSource === 'custom' ? job.modelName : null)
  const customNeedsPath = !pendingModelPath && (preview?.modelSource === 'custom' || job?.modelSource === 'custom')
  const modelChipLabel = customName
    ? (customNeedsPath ? `自定义 · ${customName}（请重新指定路径）` : `自定义 · ${customName}`)
    : `默认 · ${defaults?.modelName ?? preview?.modelName ?? '…'}`

  const classOptions: LabelClass[] = useMemo(() => {
    if (workspace?.available && classes.length > 0) return [...classes]
    if (!preview) return []
    const seen = new Map<number, string>()
    for (const det of preview.detections) {
      if (!seen.has(det.classId)) seen.set(det.classId, det.className)
    }
    return [...seen.entries()].map(([id, name]) => ({ id, name })).sort((a, b) => a.id - b.id)
  }, [workspace?.available, classes, preview])

  useEffect(() => {
    if (!defaults) return
    if (!confidenceTouched) setConfidence(defaults.confidence)
    if (!intervalTouched) setTapIntervalMs(defaults.tapIntervalMs)
    if (!maxTapsTouched) setMaxTaps(defaults.maxTaps)
  }, [defaults, confidenceTouched, intervalTouched, maxTapsTouched])

  useEffect(() => {
    if (detectTap !== null) return
    void refreshDetectTap().catch(error => {
      if (!isAbort(error)) setBanner({ kind: 'error', text: errorMessage(error) })
    })
  }, [detectTap, refreshDetectTap])

  const canStart = ready
    && !active
    && !previewing
    && !starting
    && preview !== null
    && selectedClassIds.length >= 1
    && !customNeedsPath
    && (!sameFrame || Boolean(preview?.id))

  const startTitle = !ready ? '请先连接并授权一台安卓设备'
    : preview === null ? '请先截屏并检测'
      : selectedClassIds.length < 1 ? '请先选择要点击的类别'
        : sameFrame && !preview?.id ? '同帧模式需要当前预览'
          : customNeedsPath ? '请重新指定 ONNX 路径或恢复默认'
            : undefined

  async function onRefresh() {
    setRefreshing(true)
    setBanner(null)
    try {
      await refreshDetectTap()
    } catch (error) {
      if (!isAbort(error)) setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setRefreshing(false)
    }
  }

  async function onPreview() {
    if (!ready || active || previewing) return
    setPreviewing(true)
    setBanner(null)
    try {
      const result = await postDetectTapPreview({
        confidence: effectiveConfidence,
        modelPath: pendingModelPath,
        classIds: selectedClassIds.length > 0 ? selectedClassIds : undefined,
      })
      setDetectTap(current => current
        ? { ...current, preview: result.preview, device: result.device }
        : current)
      // Mark selected classes from preview selected flags if user had none
      if (selectedClassIds.length === 0) {
        const ids = [...new Set(result.preview.detections.filter(d => d.selected).map(d => d.classId))]
        if (ids.length > 0) setSelectedClassIds(ids)
      }
      await refreshDetectTap().catch(() => { /* preview already applied */ })
    } catch (error) {
      setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setPreviewing(false)
    }
  }

  async function onStart() {
    if (!canStart || !preview) return
    setStarting(true)
    setBanner(null)
    try {
      const nextJob = await startDetectTap({
        classIds: selectedClassIds,
        confidence: effectiveConfidence,
        modelPath: pendingModelPath,
        tapIntervalMs: effectiveInterval,
        maxTaps: effectiveMaxTaps,
        mode,
        previewId: preview.id,
      })
      setDetectTap(current => applyDetectTapJob(current, nextJob))
      await refreshDetectTap()
    } catch (error) {
      setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setStarting(false)
    }
  }

  async function onStop() {
    setStopping(true)
    try {
      const nextJob = await stopDetectTap()
      setDetectTap(current => applyDetectTapJob(current, nextJob))
      await refreshDetectTap()
    } catch (error) {
      setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setStopping(false)
    }
  }

  function toggleClass(id: number) {
    if (active) return
    setSelectedClassIds(current => current.includes(id)
      ? current.filter(entry => entry !== id)
      : [...current, id])
  }

  function toggleDetectionClass(det: DetectTapDetection) {
    toggleClass(det.classId)
  }

  function selectAllDetected() {
    if (!preview || active) return
    setSelectedClassIds([...new Set(preview.detections.map(d => d.classId))])
  }

  function confirmModel(event: FormEvent) {
    event.preventDefault()
    const path = modelDraft.trim()
    if (!path) return
    setPendingModelPath(path)
    setModelDialogOpen(false)
    setModelDraft('')
  }

  const headline = device ? deviceHeadline(device) : null
  const previewSrc = preview ? `${apiUrl(preview.imageUrl)}${apiUrl(preview.imageUrl).includes('?') ? '&' : '?'}t=${encodeURIComponent(preview.id)}` : null
  const detections = preview ? sortedDetections(preview.detections) : []

  return (
    <div className="mg-page dt-page">
      {banner && <MessageBanner kind={banner.kind} onClose={() => setBanner(null)}>{banner.text}</MessageBanner>}

      <div className="mg-split dt-split">
        <div className="dt-main">
          <section className="mg-panel">
            <div className="mg-panel-heading">
              <div><h2>设备状态</h2><p>通过本机 adb 查看已连接的安卓设备（只保留一台）。</p></div>
              <button type="button" className="mg-text-button" disabled={refreshing || active}
                onClick={() => void onRefresh()}>
                <RefreshCw size={14} className={refreshing ? 'dt-spin' : undefined} />刷新状态
              </button>
            </div>
            <div className="mg-panel-body">
              {device && headline && (
                <div className={`dt-device dt-device-${headline.kind}`}>
                  <span className={`dt-dot dt-dot-${headline.kind}`} aria-hidden="true" />
                  <div>
                    <strong title={device.serial ?? undefined}>{headline.text}</strong>
                    <p>
                      {device.wmSizeWidth && device.wmSizeHeight
                        ? `${device.wmSizeWidth} × ${device.wmSizeHeight}`
                        : '分辨率未知'}
                      {device.state ? ` · state: ${device.state}` : ''}
                      {device.captureWidth && device.captureHeight
                        ? ` · 截图 ${device.captureWidth}×${device.captureHeight}`
                        : ''}
                    </p>
                  </div>
                </div>
              )}
              {!device && <p className="dt-muted">正在读取设备状态…</p>}
            </div>
          </section>

          <section className="mg-panel">
            <div className="mg-panel-heading">
              <div><h2>屏幕预览</h2><p>服务端截屏并画框；预览仅供查看。</p></div>
            </div>
            <div className="mg-panel-body">
              {!preview && !previewing && (
                <EmptyState icon={Smartphone} title="还没有屏幕预览"
                  description="连接设备后，截取当前屏幕并用默认模型识别目标。点击由本机 adb 注入到设备，不会点电脑上的投屏窗口。">
                  <button type="button" className="mg-btn mg-primary" disabled={!ready || active}
                    onClick={() => void onPreview()}>
                    <MousePointerClick size={15} />截屏并检测
                  </button>
                </EmptyState>
              )}

              {(preview || previewing) && (
                <>
                  <div className="dt-preview-frame">
                    {previewSrc
                      ? <img className="dt-preview-img" src={previewSrc} alt="设备屏幕预览（服务端画框）" />
                      : <div className="dt-preview-placeholder">正在截屏并检测…</div>}
                  </div>
                  <div className="dt-preview-actions">
                    <button type="button"
                      className={`mg-btn ${preview && canStart ? 'mg-secondary' : 'mg-primary'}`}
                      disabled={!ready || active || previewing}
                      onClick={() => void onPreview()}>
                      {previewing ? <LoaderCircle size={15} className="dt-spin" /> : <MousePointerClick size={15} />}
                      {previewing ? '正在截屏并检测…' : '截屏并检测'}
                    </button>
                    <span className="dt-chip" title="页面只显示文件名，不展示盘符路径">{modelChipLabel}</span>
                    {!active && (
                      <>
                        <button type="button" className="mg-text-button" onClick={() => {
                          setModelDraft(pendingModelPath ?? '')
                          setModelDialogOpen(true)
                        }}>使用其它 ONNX…</button>
                        {(pendingModelPath || customNeedsPath) && (
                          <button type="button" className="mg-text-button" onClick={() => setPendingModelPath(null)}>恢复默认</button>
                        )}
                      </>
                    )}
                  </div>
                </>
              )}
            </div>
          </section>

          <section className="mg-panel">
            <div className="mg-panel-heading">
              <div><h2>点击作业</h2><p>确认类别后手动开始；不会因设备连上而自动点击。</p></div>
            </div>
            <div className="mg-panel-body">
              {job && (
                <JobBanner
                  job={job}
                  logLines={detectTap?.logLines ?? []}
                  logTruncated={detectTap?.logTruncated ?? false}
                  stopping={stopping}
                  onStop={() => void onStop()}
                />
              )}
              <div className="dt-actions">
                <button type="button" className="mg-btn mg-primary" disabled={!canStart}
                  title={startTitle}
                  onClick={() => void onStart()}>
                  {starting || (active && job?.status !== 'cancelling')
                    ? <LoaderCircle size={15} className="dt-spin" />
                    : <MousePointerClick size={15} />}
                  {starting ? '正在启动…' : active ? '正在点击…' : '开始点击'}
                  {sameFrame && !active && <span className="dt-mode-tag">同帧</span>}
                </button>
              </div>
              <div className="mg-info">
                <Info size={14} />
                <p>点击由标注服务通过 adb 注入到<strong>手机/平板屏幕</strong>。预览图仅供查看，请勿以为要点击电脑上的画面或 scrcpy 窗口。设备连上后不会自动开始，需你确认类别后手动点「开始点击」。</p>
              </div>
            </div>
          </section>
        </div>

        <aside>
          <section className="mg-panel mg-aside dt-side">
            <div className="mg-panel-heading"><div><h2>要点击的类别</h2></div></div>
            <div className="mg-panel-body">
              {classOptions.length === 0 ? (
                <p className="dt-muted">{preview ? '本次检出没有类别。' : '先截屏并检测，或打开有类别配置的保存位置。'}</p>
              ) : (
                <div className="dt-chips">
                  {classOptions.map(entry => {
                    const on = selectedClassIds.includes(entry.id)
                    return (
                      <button
                        key={entry.id}
                        type="button"
                        className={`dt-chip-btn${on ? ' dt-chip-on' : ''}`}
                        disabled={active}
                        style={on ? { background: classColor(entry.id), color: classTextColor(entry.id) } : undefined}
                        onClick={() => toggleClass(entry.id)}
                      >{entry.name}</button>
                    )
                  })}
                </div>
              )}
              {preview && preview.detections.length > 0 && !active && (
                <button type="button" className="mg-text-button dt-select-all" onClick={selectAllDetected}>
                  全选本次检出类别
                </button>
              )}

              <h3 className="dt-subhead">本次检出</h3>
              {detections.length === 0 ? (
                <p className="dt-muted">截屏并检测后，这里列出识别到的目标。</p>
              ) : (
                <ul className="dt-detections">
                  {detections.map((det, index) => {
                    const on = selectedClassIds.includes(det.classId)
                    return (
                      <li key={`${det.classId}-${det.tapX}-${det.tapY}-${index}`}>
                        <label className={on ? 'dt-det-on' : undefined}>
                          <input type="checkbox" checked={on} disabled={active}
                            onChange={() => toggleDetectionClass(det)} />
                          <span className="dt-swatch" style={{ background: classColor(det.classId) }} aria-hidden="true" />
                          <span>
                            {det.className} {det.confidence.toFixed(2)}
                            <small> tap ({det.tapX},{det.tapY})</small>
                          </span>
                        </label>
                      </li>
                    )
                  })}
                </ul>
              )}

              <label className="mg-range">置信度<strong>{effectiveConfidence.toFixed(2)}</strong>
                <input type="range"
                  min={defaults?.confidenceMin ?? 0.01}
                  max={defaults?.confidenceMax ?? 0.99}
                  step={0.01}
                  value={effectiveConfidence}
                  disabled={active || !defaults}
                  onChange={event => {
                    setConfidenceTouched(true)
                    setConfidence(Number(event.target.value))
                  }} />
              </label>

              <label className="mg-field">点击间隔（ms）
                <input type="number"
                  min={defaults?.tapIntervalMsMin ?? 100}
                  max={defaults?.tapIntervalMsMax ?? 10000}
                  step={50}
                  value={effectiveInterval}
                  disabled={active || !defaults}
                  onChange={event => {
                    setIntervalTouched(true)
                    setTapIntervalMs(event.target.valueAsNumber)
                  }} />
              </label>

              <label className="mg-field">次数上限
                <input type="number"
                  min={defaults?.maxTapsMin ?? 1}
                  max={defaults?.maxTapsMax ?? 500}
                  step={1}
                  value={effectiveMaxTaps}
                  disabled={active || !defaults}
                  onChange={event => {
                    setMaxTapsTouched(true)
                    setMaxTaps(event.target.valueAsNumber)
                  }} />
              </label>

              <details className="dt-advanced">
                <summary>进阶设置</summary>
                <label className="ds-check">
                  <input type="checkbox" checked={sameFrame} disabled={active}
                    onChange={event => setSameFrame(event.target.checked)} />
                  同帧连点（不重新截屏）
                </label>
                {sameFrame && (
                  <p className="dt-warn" role="status">
                    同帧模式按当前预览框依次点击，中途不重新截屏。若设备旋转或分辨率变化，坐标可能点偏。需要稳妥请用默认的「每次点击后重新检测」。
                  </p>
                )}
              </details>
            </div>
          </section>
        </aside>
      </div>

      {modelDialogOpen && (
        <Dialog title="使用其它 ONNX" onClose={() => setModelDialogOpen(false)}>
          <form className="dialog-content dt-model-form" onSubmit={confirmModel}>
            <p>填写标注服务所在电脑上的 ONNX 路径（须在 runs/train 或 backend/config/model 下）；页面上只显示文件名。</p>
            <label>
              ONNX 路径
              <input
                data-dialog-initial-focus
                type="text"
                value={modelDraft}
                onChange={event => setModelDraft(event.target.value)}
                placeholder="例如 backend/config/model/yolo26.onnx"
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
