import { useEffect, useState } from 'react'
import { FolderInput, Images, LoaderCircle, ScanSearch, Settings2, Tags, TriangleAlert } from 'lucide-react'
import { isUncertainVideo, type Video } from '../../entities/video'
import {
  getWhackConfig, isWhackTapping, putWhackUncertainFrames, type WhackConfig, type WhackUncertainImport,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { formatBytes } from '../../shared/lib'
import { EmptyState, Metric } from '../../shared/ui'
import { count } from '../whack-stats'
import { useWorkbench } from '../workbench'
import { uncertainImportText, uncertainReasonsText, uncertainRuleText } from './format'
import { PictureVideoList } from './PictureVideoList'

/** 点击时这一次的画面会变多：隔这么久重新读一遍列表。 */
const LIVE_REFRESH_MS = 5000

/**
 * 不确定的画面：记成不确定的动物的画面，每次点击一个视频，放在保存位置里。有的不确定是模型认错了类型、漏认了几帧
 * 造成的，这些画面标好之后拿去再训练。只放设置里勾了原因的：点击时自动放（原始画面；开关和每次点击的上限在参数的
 * 「画面」页）；以前的记录用按钮放（只有「确认出现时」那一张关键帧没画框），不看开关和上限。
 */
export function UncertainPanel({ onSettings, onAnnotate, onReview }: {
  /** 去参数的「画面」页：「不确定的画面」的开关、上限和原因在那里。 */
  onSettings: () => void
  onAnnotate: (videoKey: string, index: number | null) => void
  onReview: (videoKey: string) => void
}) {
  const { videos, loaded, workspace, whack, refreshVideos } = useWorkbench()
  const tapping = isWhackTapping(whack)
  const [config, setConfig] = useState<WhackConfig | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)
  const [putting, setPutting] = useState(false)
  const [result, setResult] = useState<WhackUncertainImport | null>(null)
  const [error, setError] = useState<string | null>(null)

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

  const kept = videos.filter(isUncertainVideo)
  const sum = (pick: (video: Video) => number) => kept.reduce((total, video) => total + pick(video), 0)
  const pictures = sum(video => video.frameCount)
  const suggested = sum(video => video.suggestedCount)
  const done = sum(video => video.doneCount)
  const skipped = sum(video => video.skippedCount)
  const pending = Math.max(0, pictures - suggested - done - skipped)
  const noPlace = workspace !== null && !workspace.available

  async function putRecords() {
    setPutting(true)
    setError(null)
    try {
      setResult(await putWhackUncertainFrames())
    } catch (cause) {
      setResult(null)
      setError(errorMessage(cause))
    } finally {
      await refreshVideos() // 失败了也读一遍：可能已经放进去了一部分
      setPutting(false)
    }
  }

  // 点击时自动放是关着的、或者一种原因都没勾：还没有画面时，告诉人去哪里改
  const liveOff = config !== null && (!config.uncertainFrames || config.uncertainReasons.length === 0)

  return (
    <>
      <section className="mg-panel" aria-label="不确定的画面怎么放进来">
        <div className="mg-panel-heading">
          <div>
            <h2>不确定的画面</h2>
            <p className="ws-subtitle">
              记成不确定的动物的画面，每次点击存成一个视频；有的不确定是模型认错了类型、漏认了几帧造成的，标好之后拿去再训练
            </p>
          </div>
          <button type="button" className="mg-btn mg-small mg-secondary" onClick={onSettings}>
            <Settings2 size={14} />改参数
          </button>
        </div>
        <div className="wd-lowconf-rule">
          <p>{config ? uncertainRuleText(config) : configError ?? '正在读取参数…'}</p>
          {config && (
            <p>
              {uncertainReasonsText(config.uncertainReasons)}
              {config.uncertainReasons.length > 0 ? '点击时和下面的按钮都按它；' : ''}
              开关、每次点击的上限和原因在「改参数」的「画面 → 不确定的画面」里改。
            </p>
          )}
          <p>
            以前的记录用下面的按钮放：同样只放勾了原因的，不看开关和每次点击的上限。只有「确认出现时」那一张关键帧没画框，可以放进来；
            另外两张画着框和点击的位置，拿去训练会教坏模型，不放；第一帧没看到它的那一张不存在关键帧里，只有点击时自动放的才有。
            开始点击之前的画面、已经放过的、在标注里删掉的都不会再放，可以放心重复点。
          </p>
          <p>放进来的画面没有标注：先到「自动标注」勾选这些视频让模型标一遍，再到标注工作台确认或改正。</p>
          <div className="wd-uncertain-put">
            <button type="button" className="mg-btn mg-small mg-primary" disabled={putting || noPlace}
              title={noPlace ? '先选一个保存位置' : undefined} onClick={() => void putRecords()}>
              {putting ? <LoaderCircle size={14} className="spin" /> : <FolderInput size={14} />}
              {putting ? '正在放…' : '把记录里的放进来'}
            </button>
            {result && <span role="status">{uncertainImportText(result)}</span>}
          </div>
          {error && <p className="mg-field-error" role="alert">{error}</p>}
          {noPlace && (
            <div className="mg-warning" role="status">
              <TriangleAlert size={14} /><span>现在没有可用的保存位置，放不进去：先在左下角「保存位置」选一个目录。</span>
            </div>
          )}
        </div>
      </section>

      {kept.length > 0 && (
        <div className="mg-metrics">
          <Metric label="画面" value={`${count(pictures)} 张`} icon={Images}
            detail={`${count(kept.length)} 次点击 · ${formatBytes(sum(video => video.sizeBytes))}`} />
          <Metric label="未标注" value={`${count(pending)} 张`} icon={ScanSearch}
            detail={suggested > 0 ? `另有 ${count(suggested)} 张待确认` : '可以先用自动标注标一遍'} />
          <Metric label="已标注" value={`${count(done)} 张`} icon={Tags}
            detail={skipped > 0 ? `跳过 ${count(skipped)} 张` : '生成数据集时就会用上'} />
        </div>
      )}

      <section className="mg-panel" aria-label="每一次的不确定的画面">
        {!loaded ? (
          <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取…</h3></div>
        ) : kept.length === 0 ? (
          <EmptyState icon={Images} title="还没有不确定的画面"
            description={liveOff
              ? '点上面的「把记录里的放进来」。点击时自动放现在不会放：点「改参数」，在「画面 → 不确定的画面」里打开并勾选原因。'
              : '点上面的「把记录里的放进来」，或者开始点击后，记成不确定、原因勾了的动物的画面会自动放进当前保存位置。'} />
        ) : (
          <>
            <div className="mg-panel-heading">
              <div>
                <h2>每一次的画面</h2>
                <p className="ws-subtitle">在当前保存位置里，最新的在最上面；展开看每一张，点一张在标注工作台里打开</p>
              </div>
            </div>
            <PictureVideoList videos={kept} noun="画面" onAnnotate={onAnnotate} onReview={onReview} />
          </>
        )}
      </section>
    </>
  )
}
