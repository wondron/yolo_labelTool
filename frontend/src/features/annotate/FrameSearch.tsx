import { useState, type Ref } from 'react'
import { Search, SlidersHorizontal, X } from 'lucide-react'
import { classColor, type LabelClass } from '../../entities/label-class'
import type { Video } from '../../entities/video'
import { NO_FILTER, type FrameFilter, type VideoRange } from './filter'
import { VideoRangeDialog } from './VideoRangeDialog'

const RANGES: readonly { kind: VideoRange['kind']; label: string; title: string }[] = [
  { kind: 'current', label: '当前视频', title: '只在正在看的视频里找' },
  { kind: 'all', label: '全部视频', title: '在所有视频里找，列表按视频分段' },
  { kind: 'some', label: '指定视频', title: '勾选要在哪些视频里找' },
]

/**
 * 帧列表上方的搜索：按图片名称（输入框）、类型（框的类别）和视频范围筛选。类型和范围收在一个可以展开的
 * 面板里，收起时有条件的话在下面写一行，免得忘了列表是筛过的。
 */
export function FrameSearch({ filter, classes, videos, openKey, inputRef, onFilter, onRange, onSubmit }: {
  filter: FrameFilter
  classes: readonly LabelClass[]
  /** 有帧的视频，按视频列表的顺序：指定范围时从中挑。 */
  videos: readonly Video[]
  /** 正在看的视频。 */
  openKey: string
  inputRef: Ref<HTMLInputElement>
  onFilter: (filter: FrameFilter) => void
  /** 换了视频范围；正在看的视频不在新范围里时，页面会跳到范围里找到的第一张。 */
  onRange: (range: VideoRange) => void
  /** 在输入框里按了回车：打开找到的第一张。 */
  onSubmit: () => void
}) {
  const [expanded, setExpanded] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const chosenClasses = classes.filter(entry => filter.classIds.includes(entry.id))
  const rangeKeys = filter.range.kind === 'some' ? filter.range.keys : []
  const someCount = videos.filter(video => rangeKeys.includes(video.key)).length
  const rangeText = filter.range.kind === 'all' ? '全部视频' : filter.range.kind === 'some' ? `${someCount} 个视频` : null
  const active = Number(chosenClasses.length > 0) + Number(rangeText !== null)
  const summary = [rangeText, chosenClasses.map(entry => entry.name).join('、')].filter(Boolean).join(' · ')

  function toggleClass(id: number) {
    const classIds = filter.classIds.includes(id) ? filter.classIds.filter(other => other !== id) : [...filter.classIds, id]
    onFilter({ ...filter, classIds })
  }

  function clearMore() {
    onFilter({ ...filter, classIds: NO_FILTER.classIds, range: NO_FILTER.range })
  }

  const initialKeys = filter.range.kind === 'some' ? filter.range.keys
    : filter.range.kind === 'all' ? videos.map(video => video.key) : [openKey]

  return <div className="an-search">
    <div className="an-search-row">
      <label className="an-search-box" title="按图片文件名或视频名称搜索（快捷键 /），可以直接粘贴文件名或路径；回车打开找到的第一张">
        <Search size={14} aria-hidden="true" />
        <input ref={inputRef} aria-label="搜索图片名称" placeholder="搜索图片名称" value={filter.text} spellCheck={false}
          onChange={event => onFilter({ ...filter, text: event.target.value })}
          onKeyDown={event => {
            if (event.key === 'Enter') {
              event.preventDefault()
              onSubmit()
            } else if (event.key === 'Escape') {
              event.preventDefault()
              if (filter.text) onFilter({ ...filter, text: '' })
              else event.currentTarget.blur()
            }
          }} />
        {filter.text && <button type="button" aria-label="清空搜索" title="清空搜索（Esc）" onClick={() => onFilter({ ...filter, text: '' })}>
          <X size={13} />
        </button>}
      </label>
      <button type="button" className={`icon-button an-filter-toggle${active > 0 ? ' is-active' : ''}`} aria-expanded={expanded}
        aria-label="按类型和视频范围筛选" title="按类型和视频范围筛选" onClick={() => setExpanded(value => !value)}>
        <SlidersHorizontal size={15} />{active > 0 && <small>{active}</small>}
      </button>
    </div>

    {expanded ? <div className="an-filter-panel">
      <div className="an-filter-field">
        <span className="an-filter-label">视频范围</span>
        <div className="segmented an-range" role="group" aria-label="视频范围">{RANGES.map(({ kind, label, title }) => <button
          type="button" key={kind} title={title} className={filter.range.kind === kind ? 'selected' : ''} aria-pressed={filter.range.kind === kind}
          onClick={() => { if (kind === 'some') setChoosing(true); else onRange({ kind }) }}
        >{label}</button>)}</div>
        {filter.range.kind === 'some' && <p className="an-filter-note">
          已选 {someCount} 个视频<button type="button" className="mg-text-button" onClick={() => setChoosing(true)}>修改</button>
        </p>}
      </div>
      <div className="an-filter-field">
        <span className="an-filter-label">类型</span>
        {classes.length === 0
          ? <p className="an-filter-note">还没有类别，先在右侧添加</p>
          : <div className="an-chips" role="group" aria-label="类型">{classes.map(entry => {
            const on = filter.classIds.includes(entry.id)
            return <button type="button" key={entry.id} className="an-chip" aria-pressed={on} onClick={() => toggleClass(entry.id)}
              title={on ? `不再只看有「${entry.name}」框的图片` : `只看有「${entry.name}」框的图片（待确认的看模型标的框）`}>
              <span className="mg-swatch" style={{ background: classColor(entry.id) }} />{entry.name}
            </button>
          })}</div>}
        {chosenClasses.length > 1 && <p className="an-filter-note">有其中任何一类的框就算</p>}
      </div>
      {active > 0 && <button type="button" className="mg-text-button an-filter-clear" onClick={clearMore}>清除类型和范围</button>}
    </div>
      : active > 0 && <p className="an-filter-summary">
        <button type="button" className="an-filter-summary-text" title={`${summary}；点击展开`} onClick={() => setExpanded(true)}>{summary}</button>
        <button type="button" className="mg-text-button" onClick={clearMore}>清除</button>
      </p>}

    {choosing && <VideoRangeDialog videos={videos} initial={initialKeys} onClose={() => setChoosing(false)}
      onChoose={keys => { setChoosing(false); onRange({ kind: 'some', keys }) }} />}
  </div>
}
