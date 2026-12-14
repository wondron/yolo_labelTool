import { useState } from 'react'
import { ArrowRight, CheckCircle2, Film, Images, Info, LoaderCircle, Plus, Search, Tags, Trash2, TriangleAlert, X, XCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { frameThumbUrl } from '../../entities/frame'
import { VIDEO_STATUS_TEXT, deleteVideo, isExtracting, pictureSourceText, type Video } from '../../entities/video'
import { errorMessage } from '../../shared/api'
import { formatBytes, formatDuration } from '../../shared/lib'
import { EmptyState, Metric } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import '../../components/management.css'

function VideoState({ video }: { video: Video }) {
  if (isExtracting(video)) {
    return <span className="mg-state mg-state-active"><LoaderCircle size={12} className="spin" />{VIDEO_STATUS_TEXT[video.status]}{video.status === 'extracting' && ` ${Math.floor(video.progress * 100)}%`}</span>
  }
  if (video.status === 'failed') return <span className="mg-state mg-state-bad"><XCircle size={12} />{VIDEO_STATUS_TEXT.failed}</span>
  if (video.status === 'interrupted') return <span className="mg-state mg-state-warn"><TriangleAlert size={12} />{VIDEO_STATUS_TEXT.interrupted}</span>
  const finished = video.doneCount + video.skippedCount
  return finished >= video.frameCount && finished > 0
    ? <span className="mg-state mg-state-good"><CheckCircle2 size={12} />已标完</span>
    : <span className="mg-state">已标 {video.doneCount} / {video.frameCount}</span>
}

function VideoCard({ video, onAnnotate, onDelete }: { video: Video; onAnnotate: () => void; onDelete: () => void }) {
  return <article className="mg-card">
    <div className="mg-card-picture">{video.coverIndex === null
      ? <Film size={28} strokeWidth={1.4} />
      : <img src={frameThumbUrl(video.key, video.coverIndex)} alt="" loading="lazy" />}</div>
    <div className="mg-card-body">
      <strong title={video.name}>{video.name}</strong>
      {pictureSourceText(video) !== null ? <>
        <span>{video.width}×{video.height} · {formatBytes(video.sizeBytes)}</span>
        <span>{pictureSourceText(video)} · 共 {video.frameCount} 张{video.skippedCount > 0 && ` · 跳过 ${video.skippedCount}`}</span>
      </> : <>
        <span>{video.durationSeconds > 0 && `${formatDuration(video.durationSeconds)} · `}{video.width}×{video.height} · {formatBytes(video.sizeBytes)}</span>
        <span>每 {video.intervalSeconds} 秒一帧 · 共 {video.frameCount} 帧{video.skippedCount > 0 && ` · 跳过 ${video.skippedCount}`}</span>
      </>}
      {video.suggestedCount > 0 && <span className="mg-card-note">自动标注了 {video.suggestedCount} 帧，等你确认</span>}
      <progress className="mg-progress" aria-label={`${video.name} 的标注进度`} value={video.doneCount + video.skippedCount} max={Math.max(video.frameCount, 1)} />
      {video.error && <span className="mg-card-error">{video.error}</span>}
      {video.warning && <span className="mg-card-note">{video.warning}</span>}
      {video.status === 'interrupted' && <span className="mg-card-note">抽帧没有做完。重新上传同一个视频会接着抽，已抽出的帧可以先标。</span>}
      <div className="mg-card-actions">
        <VideoState video={video} />
        <span>
          <button type="button" className="icon-button" aria-label={`删除 ${video.name}`} title="删除" onClick={onDelete}><Trash2 size={15} /></button>
          <button type="button" className="mg-text-button" disabled={video.frameCount === 0} onClick={onAnnotate}>标注<ArrowRight size={13} /></button>
        </span>
      </div>
    </div>
  </article>
}

export function VideoLibraryPanel({ onAnnotate, onImport }: { onAnnotate: (key: string) => void; onImport: () => void }) {
  const { videos, loaded, refreshVideos } = useWorkbench()
  const [query, setQuery] = useState('')
  const [removing, setRemoving] = useState<Video | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const total = (pick: (video: Video) => number) => videos.reduce((sum, video) => sum + pick(video), 0)
  const frames = total(video => video.frameCount)
  const done = total(video => video.doneCount)
  const shown = videos.filter(video => video.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))

  async function remove(video: Video) {
    setBusy(true)
    setError(null)
    try {
      await deleteVideo(video.key)
      setRemoving(null)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      await refreshVideos() // also after a failure: part of it may be gone
      setBusy(false)
    }
  }

  return <div className="mg-page">
    <div className="mg-page-toolbar">
      <label className="mg-search"><Search size={17} /><input aria-label="搜索视频" placeholder="搜索视频名称…" value={query} onChange={event => setQuery(event.target.value)} />{query && <button type="button" aria-label="清空搜索" onClick={() => setQuery('')}><X size={15} /></button>}</label>
      <button type="button" className="mg-btn mg-primary" onClick={onImport}><Plus size={17} />导入视频</button>
    </div>
    <div className="mg-metrics">
      <Metric label="视频" value={String(videos.length)} detail={videos.some(isExtracting) ? '有视频正在抽帧' : '当前保存位置'} icon={Film} />
      <Metric label="抽出的帧" value={String(frames)} detail="全部视频合计" icon={Images} />
      <Metric label="已标注" value={String(done)} detail={frames > 0 ? `占 ${Math.round(done / frames * 100)}%` : '标注后显示进度'} icon={Tags} />
    </div>
    <section className="mg-panel" aria-label="视频列表">
      {!loaded && <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取视频…</h3></div>}
      {loaded && videos.length === 0 && <EmptyState icon={Film} title="还没有导入视频" description="导入后会自动抽帧，图片和标注都保存在当前的保存位置。">
        <button type="button" className="mg-btn mg-secondary" onClick={onImport}>去导入<ArrowRight size={16} /></button>
      </EmptyState>}
      {videos.length > 0 && shown.length === 0 && <EmptyState icon={Search} title="没有匹配的视频" description="换个关键词试试。" />}
      {shown.length > 0 && <div className="mg-grid">{shown.map(video => <VideoCard
        key={video.key} video={video} onAnnotate={() => onAnnotate(video.key)} onDelete={() => { setError(null); setRemoving(video) }}
      />)}</div>}
    </section>
    <div className="mg-info"><Info size={14} /><p>想抽得更密：在「视频导入」里用更小的间隔再上传一次同一个视频，只会补上中间的帧，已有标注不变。</p></div>

    {removing && <Dialog title="删除视频" dismissDisabled={busy} onClose={() => setRemoving(null)}>
      <div className="dialog-content">
        <p>确定删除「{removing.name}」吗？会删除{pictureSourceText(removing) !== null ? '这' : '抽出的 '}{removing.frameCount} 张图片{removing.doneCount > 0 && <>和 <strong>{removing.doneCount} 张图片的标注</strong></>}，不能恢复。{pictureSourceText(removing) !== null ? '' : '你电脑上的原视频不受影响。'}</p>
        {error && <p className="mg-field-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={busy} onClick={() => setRemoving(null)}>取消</button>
          <button type="button" className="mg-btn mg-danger" disabled={busy} onClick={() => void remove(removing)}>{busy && <LoaderCircle size={14} className="spin" />}{busy ? '正在删除…' : '删除'}</button>
        </div>
      </div>
    </Dialog>}
  </div>
}
