import { useId, useRef, useState, type DragEvent } from 'react'
import { ArrowRight, CheckCircle2, Circle, Clock3, CloudUpload, Film, FolderOpen, Info, LoaderCircle, Play, Square, X, XCircle } from 'lucide-react'
import { EmptyState } from '../../shared/ui'
import { formatBytes, formatDuration } from '../../shared/lib'
import { VIDEO_STATUS_TEXT, expectedFrames, isExtracting, type Video } from '../../entities/video'
import type { Workspace } from '../../entities/workspace'
import { useWorkbench } from '../workbench'
import { canStart, intervalProblem, type UploadJob } from './queue'
import type { UploadQueue } from './useUploadQueue'
import '../../components/management.css'
import './video-import.css'

const PRESETS = [0.2, 0.5, 1, 2, 5]

function JobState({ job, video }: { job: UploadJob; video: Video | undefined }) {
  if (job.status === 'running') {
    return <span className="mg-state mg-state-active"><LoaderCircle size={12} className="spin" />{job.progress < 1 ? `正在上传 ${Math.floor(job.progress * 100)}%` : '正在检查视频…'}</span>
  }
  if (job.status === 'error') return <span className="mg-state mg-state-bad"><XCircle size={12} />上传失败</span>
  if (job.status === 'cancelled') return <span className="mg-state mg-state-warn"><Clock3 size={12} />已停止</span>
  if (job.status === 'pending') return <span className="mg-state"><Circle size={11} />等待上传</span>
  if (!video) return <span className="mg-state mg-state-good"><CheckCircle2 size={12} />已上传</span>
  if (isExtracting(video)) {
    return <span className="mg-state mg-state-active"><LoaderCircle size={12} className="spin" />{VIDEO_STATUS_TEXT[video.status]}{video.status === 'extracting' && ` ${Math.floor(video.progress * 100)}%`}</span>
  }
  if (video.status === 'ready') {
    return <span className="mg-state mg-state-good"><CheckCircle2 size={12} />{video.added === 0 ? '没有新增帧，之前已导入过' : `新增 ${video.added ?? video.frameCount} 帧`}</span>
  }
  return <span className="mg-state mg-state-bad"><XCircle size={12} />{VIDEO_STATUS_TEXT[video.status]}</span>
}

function JobCard({ job, video, frames, onDuration, onRemove, onAnnotate }: {
  job: UploadJob
  video: Video | undefined
  frames: number | null
  onDuration: (seconds: number) => void
  onRemove: () => void
  onAnnotate: (key: string) => void
}) {
  const [unreadable, setUnreadable] = useState(false)
  const problem = job.error ?? video?.error
  const progress = job.status === 'running' ? job.progress : video && isExtracting(video) ? video.progress : null
  return <article className="mg-card">
    <div className="mg-card-picture">
      {unreadable
        ? <Film size={28} strokeWidth={1.4} aria-label="浏览器无法预览这种格式，不影响上传" />
        // #t makes browsers show a picture instead of black
        : <video src={`${job.url}#t=0.1`} preload="metadata" muted playsInline aria-label={`${job.file.name} 的画面`}
          onLoadedMetadata={event => { if (Number.isFinite(event.currentTarget.duration)) onDuration(event.currentTarget.duration) }}
          onError={() => setUnreadable(true)} />}
    </div>
    {job.status !== 'running' && <button type="button" className="mg-card-remove" aria-label={`从列表移除 ${job.file.name}`} title="从列表移除" onClick={onRemove}><X size={14} /></button>}
    <div className="mg-card-body">
      <strong title={job.file.name}>{job.file.name}</strong>
      <span>{formatBytes(job.file.size)}{job.duration !== null && ` · ${formatDuration(job.duration)}`}{frames !== null && ` · 约 ${frames} 帧`}</span>
      <div className="mg-card-actions">
        <JobState job={job} video={video} />
        {video && video.frameCount > 0 && <button type="button" className="mg-text-button" onClick={() => onAnnotate(video.key)}>去标注<ArrowRight size={13} /></button>}
      </div>
      {progress !== null && <progress className="mg-progress" aria-label={`${job.file.name} 进度`} value={progress} max={1} />}
      {problem && <span className="mg-card-error">{problem}</span>}
      {video?.warning && <span className="mg-card-note">{video.warning}</span>}
    </div>
  </article>
}

export function VideoImportPanel({ queue, interval, onIntervalChange, workspace, onAnnotate }: {
  queue: UploadQueue
  /** As typed; may not be a number yet. */
  interval: string
  onIntervalChange: (value: string) => void
  workspace: Workspace
  onAnnotate: (key: string) => void
}) {
  const { videos } = useWorkbench()
  const input = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const hintId = useId()
  const { limits } = workspace
  const { jobs, running, issues } = queue

  const seconds = interval.trim() === '' ? Number.NaN : Number(interval)
  const problem = intervalProblem(seconds, limits, jobs)
  const waiting = jobs.filter(canStart)
  const size = waiting.reduce((total, job) => total + job.file.size, 0)
  const tooBig = workspace.freeBytes !== null && Math.max(0, ...waiting.map(job => job.file.size)) > workspace.freeBytes
  const framesOf = (job: UploadJob) => job.duration !== null && seconds > 0 ? expectedFrames(job.duration, seconds) : null
  const frames = waiting.reduce((total, job) => total + (framesOf(job) ?? 0), 0)
  const unknown = waiting.filter(job => job.duration === null).length
  const expected = [
    ...(waiting.length > unknown ? [`约 ${frames} 帧`] : []),
    ...(unknown > 0 ? [`${unknown} 个视频上传后才知道`] : []),
  ].join('，') || '—'
  const retry = waiting.length > 0 && waiting.every(job => job.status === 'error')

  function drop(event: DragEvent) {
    event.preventDefault()
    setDragging(false)
    queue.add(Array.from(event.dataTransfer.files), limits)
  }

  return <div className="mg-page">
    <div className="mg-page-toolbar">
      <button type="button" className="mg-btn mg-primary" onClick={() => input.current?.click()}><FolderOpen size={17} />选择视频</button>
      <span className="mg-toolbar-summary">可一次多选 · {limits.extensions.join('、')} · 每个最大 {formatBytes(limits.maxVideoBytes)}</span>
      <input ref={input} type="file" className="sr-only" tabIndex={-1} aria-label="选择要导入的视频" multiple
        accept={['video/*', ...limits.extensions.map(extension => `.${extension}`)].join(',')}
        onChange={event => {
          queue.add(Array.from(event.target.files ?? []), limits)
          event.target.value = '' // so the same file can be chosen again
        }} />
    </div>

    <div className="mg-split">
      <section className="mg-panel" aria-label="待导入的视频">
        <div className={`vi-dropzone ${dragging ? 'is-dragging' : ''}`}
          onDragOver={event => { event.preventDefault(); setDragging(true) }}
          onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false) }}
          onDrop={drop}>
          <CloudUpload size={28} strokeWidth={1.5} />
          <div><h3>把视频拖到这里</h3><p>可以一次拖入多个，或使用上方的「选择视频」</p></div>
        </div>
        {issues.length > 0 && <div className="mg-errors" role="alert">
          <div><strong>有 {issues.length} 个文件没有添加</strong><button type="button" onClick={queue.dismissIssues} aria-label="关闭文件提示"><X size={16} /></button></div>
          <ul>{issues.map((issue, index) => <li key={index}>{issue}</li>)}</ul>
        </div>}
        <div className="vi-queue-heading">
          <h3>视频列表 <span>{jobs.length}</span></h3>
          {jobs.some(job => job.status !== 'running') && <button type="button" className="mg-text-button" onClick={queue.clear}>清空列表</button>}
        </div>
        {jobs.length === 0
          ? <EmptyState icon={Film} title="还没有选择视频" description="选好的视频会列在这里，设置抽帧间隔后开始上传。清空列表不会删除已导入的内容。" />
          : <div className="mg-grid">{jobs.map(job => <JobCard
            key={job.id} job={job} frames={canStart(job) ? framesOf(job) : null}
            video={job.videoKey === null ? undefined : videos.find(video => video.key === job.videoKey)}
            onDuration={duration => queue.setDuration(job.id, duration)}
            onRemove={() => queue.remove(job.id)}
            onAnnotate={onAnnotate}
          />)}</div>}
      </section>

      <aside>
        <section className="mg-panel mg-aside">
          <h2>抽帧设置</h2>
          <p>上传后自动从视频里抽出图片，供标注和训练使用。</p>
          <label className="mg-field">每隔几秒抽一帧
            <input type="number" inputMode="decimal" step="any" min={limits.minIntervalSeconds} max={limits.maxIntervalSeconds}
              value={interval} disabled={running} aria-invalid={problem !== null} aria-describedby={hintId}
              onChange={event => onIntervalChange(event.target.value)} />
          </label>
          <div className="vi-presets" role="group" aria-label="常用间隔">{PRESETS.map(value => <button type="button" key={value} disabled={running}
            className={seconds === value ? 'selected' : ''} aria-pressed={seconds === value} onClick={() => onIntervalChange(String(value))}>{value} 秒</button>)}</div>
          <div id={hintId}>{problem
            ? <p className="mg-field-error" role="alert">{problem}</p>
            : <p className="vi-hint">动作快、目标变化多时调小；画面变化慢时调大，避免标一堆几乎一样的图。</p>}</div>
          <div className="vi-summary">
            <span>待上传<strong>{waiting.length} 个 · {formatBytes(size)}</strong></span>
            <span>预计抽出<strong>{expected}</strong></span>
            <span>磁盘剩余<strong>{workspace.freeBytes === null ? '—' : formatBytes(workspace.freeBytes)}</strong></span>
          </div>
          {tooBig && <p className="mg-field-error" role="alert">保存位置的磁盘空间不足，请清理磁盘或换一个保存位置。</p>}
          {running
            ? <button type="button" className="mg-btn mg-secondary mg-full" onClick={queue.stop}><Square size={15} />停止上传</button>
            : <button type="button" className="mg-btn mg-primary mg-full" disabled={waiting.length === 0 || problem !== null || tooBig} onClick={() => void queue.start(seconds)}><Play size={15} />{retry ? '重试失败的视频' : '开始上传并抽帧'}</button>}
        </section>
        <div className="mg-info"><Info size={14} /><p>抽帧在后端进行，可以先去标注已抽出的帧。同一个视频用更小的间隔再上传一次，只会补上中间的帧，已有标注不变。上传的视频抽完帧即删除，你电脑上的原文件不受影响。</p></div>
      </aside>
    </div>
  </div>
}
