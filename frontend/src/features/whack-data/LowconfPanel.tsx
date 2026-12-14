import { useEffect, useState } from 'react'
import { Images, LoaderCircle, ScanSearch, Settings2, Tags, TriangleAlert } from 'lucide-react'
import { isLowconfVideo, type Video } from '../../entities/video'
import { getWhackConfig, isWhackTapping, lowconfOfSession, type WhackConfig } from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { formatBytes } from '../../shared/lib'
import { EmptyState, Metric } from '../../shared/ui'
import { count } from '../whack-stats'
import { useWorkbench } from '../workbench'
import { lowconfRuleText } from './format'
import { PictureVideoList } from './PictureVideoList'

/** While tapping, the pictures of the session grow: the list is read again this often. */
const LIVE_REFRESH_MS = 5000

/**
 * 低置信度截图: the frames the model was unsure of while tapping, a video of the save directory per session.
 * What they are kept by, how the session under way is doing, and every session's pictures, to be annotated in
 * the workbench (its suggestions confirmed or corrected) and so become training data.
 */
export function LowconfPanel({ onLive, onSettings, onAnnotate, onReview }: {
  onLive: () => void
  /** To the parameters of 低置信度截图. */
  onSettings: () => void
  /** Opens a video in the annotation workbench, at this picture when one is given. */
  onAnnotate: (videoKey: string, index: number | null) => void
  /** Opens a video in the annotation workbench with only the pictures waiting to be confirmed. */
  onReview: (videoKey: string) => void
}) {
  const { videos, loaded, workspace, whack, refreshVideos } = useWorkbench()
  const tapping = isWhackTapping(whack)
  const [config, setConfig] = useState<WhackConfig | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)

  useEffect(() => { void refreshVideos() }, [refreshVideos])
  useEffect(() => {
    if (!tapping) return
    const timer = window.setInterval(() => void refreshVideos(), LIVE_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [tapping, refreshVideos])

  useEffect(() => {
    const controller = new AbortController()
    getWhackConfig(controller.signal)
      .then(state => { setConfig(state.config); setConfigError(null) })
      .catch(cause => { if (!isAbort(cause)) setConfigError(errorMessage(cause)) })
    return () => controller.abort()
  }, [])

  const kept = videos.filter(isLowconfVideo)
  const sum = (pick: (video: Video) => number) => kept.reduce((total, video) => total + pick(video), 0)
  const pictures = sum(video => video.frameCount)
  const suggested = sum(video => video.suggestedCount)
  const done = sum(video => video.doneCount)
  const skipped = sum(video => video.skippedCount)
  const live = whack ? lowconfOfSession(whack) : null
  const noPlace = workspace !== null && !workspace.available

  return (
    <>
      <section className="mg-panel" aria-label="低置信度截图的规则">
        <div className="mg-panel-heading">
          <div>
            <h2>低置信度截图</h2>
            <p className="ws-subtitle">
              点击时模型拿不准的原始画面（不带框），每次点击存成一个视频；在标注工作台里确认或改正模型的框，就能拿去训练
            </p>
          </div>
          <button type="button" className="mg-btn mg-small mg-secondary" onClick={onSettings}>
            <Settings2 size={14} />改参数
          </button>
        </div>
        <div className="wd-lowconf-rule">
          <p>{config ? lowconfRuleText(config) : configError ?? '正在读取参数…'}</p>
          {live && (
            <p role="status">
              这一次（第 {live.sessionId} 次）已存 <strong>{count(live.saved)}</strong> 张{live.full ? '，存满了，这次不再存' : ''}
              {live.dropped > 0 ? `；没存成 ${count(live.dropped)} 张` : ''}
            </p>
          )}
          {live?.error && <p className="mg-field-error">最近一张没存成：{live.error}</p>}
          {noPlace && (
            <div className="mg-warning" role="status">
              <TriangleAlert size={14} /><span>现在没有可用的保存位置，截图存不下来：先在左下角「保存位置」选一个目录。</span>
            </div>
          )}
        </div>
      </section>

      {kept.length > 0 && (
        <div className="mg-metrics">
          <Metric label="截图" value={`${count(pictures)} 张`} icon={Images}
            detail={`${count(kept.length)} 次点击 · ${formatBytes(sum(video => video.sizeBytes))}`} />
          <Metric label="待确认" value={`${count(suggested)} 张`} icon={ScanSearch} detail="带着模型的框，确认或改正后才进数据集" />
          <Metric label="已标注" value={`${count(done)} 张`} icon={Tags}
            detail={skipped > 0 ? `跳过 ${count(skipped)} 张` : '生成数据集时就会用上'} />
        </div>
      )}

      <section className="mg-panel" aria-label="每一次的低置信度截图">
        {!loaded ? (
          <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取…</h3></div>
        ) : kept.length === 0 ? (
          <EmptyState icon={Images} title="还没有低置信度截图"
            description={config && !config.lowconf
              ? '现在是关闭的：点「改参数」，在「画面 → 低置信度截图」里打开。'
              : '开始点击后，模型拿不准的画面会自动存进当前保存位置，存下的每一次点击都列在这里。'}>
            <button type="button" className="mg-btn mg-primary" onClick={config && !config.lowconf ? onSettings : onLive}>
              {config && !config.lowconf ? '改参数' : '去打地鼠'}
            </button>
          </EmptyState>
        ) : (
          <>
            <div className="mg-panel-heading">
              <div>
                <h2>每一次的截图</h2>
                <p className="ws-subtitle">在当前保存位置里，最新的在最上面；展开看每一张，点一张在标注工作台里打开</p>
              </div>
            </div>
            <PictureVideoList videos={kept} noun="截图" onAnnotate={onAnnotate} onReview={onReview} />
          </>
        )}
      </section>
    </>
  )
}
