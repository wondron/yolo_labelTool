import { useEffect, useState } from 'react'
import { ArrowRight, ChevronDown, ChevronRight, Images, LoaderCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { frameThumbUrl, listFrames, type Frame, type FrameStatus } from '../../entities/frame'
import { deleteVideo, type Video } from '../../entities/video'
import { errorMessage, isAbort } from '../../shared/api'
import { formatBytes } from '../../shared/lib'
import { count } from '../whack-stats'
import { useWorkbench } from '../workbench'
import { afterStartText } from './format'

/** 一次点击的画面一次显示这么多张。 */
const FRAMES_PAGE = 60

const FRAME_STATE: Readonly<Record<FrameStatus, string>> = {
  pending: '未标注', suggested: '待确认', done: '已标注', skipped: '跳过',
}

/** 一个视频的画面的形状，用作 CSS aspect-ratio；不知道时为 undefined。 */
export function ratioOf(video: Video): { aspectRatio: string } | undefined {
  return video.width > 0 && video.height > 0 ? { aspectRatio: `${video.width} / ${video.height}` } : undefined
}

/** 一次点击的画面，每一张都在标注工作台的那个位置打开。 */
function SessionFrames({ video, noun, onOpen }: { video: Video; noun: string; onOpen: (index: number) => void }) {
  const [frames, setFrames] = useState<Frame[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [shown, setShown] = useState(FRAMES_PAGE)

  // 这次点击又存了几张，或者其间有几张标好了：重新读
  useEffect(() => {
    const controller = new AbortController()
    listFrames(video.key, controller.signal)
      .then(next => { setFrames(next); setError(null) })
      .catch(cause => { if (!isAbort(cause)) setError(errorMessage(cause)) })
    return () => controller.abort()
  }, [video.key, video.frameCount, video.doneCount, video.suggestedCount, video.skippedCount])

  if (error) return <p className="mg-field-error wd-lowconf-frames-note" role="alert">{error}</p>
  if (!frames) return <p className="ws-muted wd-lowconf-frames-note"><LoaderCircle size={14} className="spin" /> 正在读取…</p>
  if (frames.length === 0) return <p className="ws-muted wd-lowconf-frames-note">这一次的{noun}都删掉了。</p>
  return (
    <>
      <ul className="wd-lowconf-frames" aria-label={`${video.name} 的${noun}`}>
        {frames.slice(0, shown).map(frame => (
          <li key={frame.index}>
            <button type="button" className="wd-lowconf-frame" style={ratioOf(video)} onClick={() => onOpen(frame.index)}
              title={`点击开始后 ${afterStartText(frame.seconds)}，${FRAME_STATE[frame.status]}：在标注工作台打开`}>
              <img src={frameThumbUrl(video.key, frame.index)} alt="" loading="lazy" decoding="async" />
              <span className={`wd-frame-state wd-frame-${frame.status}`}>{FRAME_STATE[frame.status]}</span>
              <small>{afterStartText(frame.seconds)}</small>
            </button>
          </li>
        ))}
      </ul>
      {frames.length > shown && (
        <div className="ws-more">
          <button type="button" className="mg-btn mg-small mg-secondary" onClick={() => setShown(value => value + FRAMES_PAGE)}>
            再显示 {Math.min(FRAMES_PAGE, frames.length - shown)} 张（还有 {count(frames.length - shown)} 张）
          </button>
        </div>
      )}
    </>
  )
}

/**
 * 打地鼠存进保存位置的画面（低置信度截图、不确定的画面），每次点击一行：展开看每一张，确认模型的框或去标注，
 * 也可以整次删掉。
 */
export function PictureVideoList({ videos, noun, onAnnotate, onReview }: {
  /** 最新的在前。 */
  videos: readonly Video[]
  /** 这些画面叫什么：「截图」「画面」。 */
  noun: string
  /** 在标注工作台打开一个视频；给了帧号就停在那一张。 */
  onAnnotate: (videoKey: string, index: number | null) => void
  /** 在标注工作台打开一个视频，只看等着确认的那些。 */
  onReview: (videoKey: string) => void
}) {
  const { refreshVideos } = useWorkbench()
  const [opened, setOpened] = useState<string | null>(null)
  const [removing, setRemoving] = useState<Video | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function remove(video: Video) {
    setBusy(true)
    setError(null)
    try {
      await deleteVideo(video.key)
      setRemoving(null)
      if (opened === video.key) setOpened(null)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      await refreshVideos() // 失败了也读一遍：可能删掉了一部分
      setBusy(false)
    }
  }

  return (
    <>
      <ul className="wd-lowconf-list">
        {videos.map(video => {
          const open = opened === video.key
          return (
            <li key={video.key}>
              <div className="wd-lowconf-row">
                <button type="button" className="wd-lowconf-toggle" aria-expanded={open}
                  onClick={() => setOpened(open ? null : video.key)}>
                  {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                  <span className="wd-lowconf-cover" style={ratioOf(video)}>
                    {video.coverIndex === null
                      ? <Images size={18} strokeWidth={1.5} />
                      : <img src={frameThumbUrl(video.key, video.coverIndex)} alt="" loading="lazy" />}
                  </span>
                  <span className="wd-lowconf-name">
                    <strong>{video.name}</strong>
                    <small>
                      {count(video.frameCount)} 张 · 待确认 {count(video.suggestedCount)} · 已标注 {count(video.doneCount)}
                      {video.skippedCount > 0 && ` · 跳过 ${count(video.skippedCount)}`} · {formatBytes(video.sizeBytes)}
                    </small>
                  </span>
                </button>
                <span className="wd-actions">
                  {video.suggestedCount > 0 ? (
                    <button type="button" className="mg-btn mg-small mg-primary" onClick={() => onReview(video.key)}>
                      确认 {count(video.suggestedCount)} 张<ArrowRight size={13} />
                    </button>
                  ) : (
                    <button type="button" className="mg-btn mg-small mg-secondary" disabled={video.frameCount === 0}
                      onClick={() => onAnnotate(video.key, null)}>
                      去标注<ArrowRight size={13} />
                    </button>
                  )}
                  <button type="button" className="mg-text-button wd-danger"
                    onClick={() => { setError(null); setRemoving(video) }}>
                    删除…
                  </button>
                </span>
              </div>
              {open && <SessionFrames video={video} noun={noun} onOpen={index => onAnnotate(video.key, index)} />}
            </li>
          )
        })}
      </ul>

      {removing && (
        <Dialog title={`删除这一次的${noun}`} dismissDisabled={busy} onClose={() => setRemoving(null)}>
          <div className="dialog-content wd-dialog">
            <p>
              确定删除「{removing.name}」吗？这 {count(removing.frameCount)} 张{noun}
              {removing.doneCount > 0 && <>和 <strong>{count(removing.doneCount)} 张的标注</strong></>}
              会从保存位置删掉，<strong>不能恢复</strong>。
            </p>
            {error && <p className="mg-field-error" role="alert">{error}</p>}
            <div className="dialog-actions">
              <button type="button" className="mg-btn mg-secondary" data-dialog-initial-focus disabled={busy}
                onClick={() => setRemoving(null)}>
                取消
              </button>
              <button type="button" className="mg-btn mg-danger" disabled={busy} onClick={() => void remove(removing)}>
                {busy && <LoaderCircle size={14} className="spin" />}{busy ? '正在删除…' : '删除'}
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </>
  )
}
