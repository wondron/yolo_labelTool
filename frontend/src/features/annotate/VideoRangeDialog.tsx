import { useState } from 'react'
import { Search } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { isLowconfVideo, isUncertainVideo, type Video } from '../../entities/video'
import { videoMatches } from './filter'

/** 「指定视频」：勾选要在哪些视频的图片里筛选。可以先按名称找，再把找到的一起勾上。 */
export function VideoRangeDialog({ videos, initial, onClose, onChoose }: {
  /** 有帧的视频，按视频列表的顺序。 */
  videos: readonly Video[]
  /** 打开时已经勾上的。 */
  initial: readonly string[]
  onClose: () => void
  /** 勾上的视频，按视频列表的顺序；至少一个。 */
  onChoose: (keys: string[]) => void
}) {
  const [picked, setPicked] = useState<ReadonlySet<string>>(() => new Set(initial))
  const [text, setText] = useState('')
  const shown = videos.filter(video => videoMatches(video, text))
  const chosen = videos.filter(video => picked.has(video.key))
  const pickedShown = shown.filter(video => picked.has(video.key)).length
  const all = shown.length > 0 && pickedShown === shown.length

  function toggle(key: string) {
    const next = new Set(picked)
    if (!next.delete(key)) next.add(key)
    setPicked(next)
  }

  /** 找到的全部勾上；已经全勾上了就全部取消。没找到的不动。 */
  function toggleShown() {
    const next = new Set(picked)
    for (const video of shown) {
      if (all) next.delete(video.key)
      else next.add(video.key)
    }
    setPicked(next)
  }

  return <Dialog title="指定视频范围" wide onClose={onClose}>
    <div className="dialog-content an-range-dialog">
      <p className="an-range-intro">在勾选的视频的图片里按名称、类型和状态筛选，上一帧 / 下一帧也在这些视频之间走。</p>
      <label className="mg-search">
        <Search size={15} aria-hidden="true" />
        <input data-dialog-initial-focus aria-label="按名称查找视频" placeholder="按名称查找视频，如：低置信度" value={text}
          onChange={event => setText(event.target.value)} />
      </label>
      <div className="an-range-bar">
        <label className="mg-check-all">
          <input type="checkbox" checked={all} disabled={shown.length === 0} onChange={toggleShown}
            ref={element => { if (element) element.indeterminate = pickedShown > 0 && !all }} />
          {text.trim() ? `全选找到的 ${shown.length} 个` : '全选'}
        </label>
        <span className="an-range-count" role="status">已选 {chosen.length} 个视频</span>
      </div>
      {shown.length > 0
        ? <ul className="mg-checklist an-range-list" aria-label="视频">{shown.map(video => <li key={video.key}>
          <label>
            <input type="checkbox" checked={picked.has(video.key)} onChange={() => toggle(video.key)} />
            <span title={video.name}>{video.name}</span>
            <small>{isLowconfVideo(video) ? '低置信度截图 · ' : isUncertainVideo(video) ? '不确定的画面 · ' : ''}{video.frameCount} 张</small>
          </label>
        </li>)}</ul>
        : <p className="an-note">没有名称里有「{text.trim()}」的视频。</p>}
      <div className="dialog-actions">
        <button type="button" className="mg-btn mg-secondary" onClick={onClose}>取消</button>
        <button type="button" className="mg-btn mg-primary" disabled={chosen.length === 0}
          title={chosen.length === 0 ? '至少勾选一个视频' : undefined} onClick={() => onChoose(chosen.map(video => video.key))}>确定</button>
      </div>
    </div>
  </Dialog>
}
