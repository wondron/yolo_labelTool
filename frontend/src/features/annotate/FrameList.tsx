import { memo, useCallback, useEffect, useRef, useState } from 'react'
import { Ban, Check, Circle, ImageMinus, ListChecks, Sparkles, SquareDashed, Trash2 } from 'lucide-react'
import { frameThumbUrl, type Frame, type FrameStatus } from '../../entities/frame'
import { formatDuration } from '../../shared/lib'
import { EMPTY_SELECTION, pickedShown, toggle, toggleAll, type Selection } from './selection'

export type FrameFilter = 'all' | FrameStatus

const FILTERS: readonly { value: FrameFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'pending', label: '未标' },
  { value: 'suggested', label: '待确认' },
  { value: 'done', label: '已标' },
  { value: 'skipped', label: '跳过' },
]

export function matches(frame: Frame, filter: FrameFilter): boolean {
  return filter === 'all' || frame.status === filter
}

function stateOf(frame: Frame) {
  if (frame.status === 'skipped') return { icon: Ban, text: '已跳过', kind: 'skipped' }
  if (frame.status === 'pending') return { icon: Circle, text: '未标注', kind: 'pending' }
  if (frame.status === 'suggested') return { icon: Sparkles, text: '待确认', kind: 'suggested' }
  return frame.hasBoxes
    ? { icon: Check, text: '已标注', kind: 'done' }
    : { icon: SquareDashed, text: '无目标', kind: 'empty' }
}

const FrameRow = memo(function FrameRow({ videoKey, frame, current, picked, onOpen, onToggle }: {
  videoKey: string
  frame: Frame
  current: boolean
  /** null: the list is not picking frames; else whether this one is picked. */
  picked: boolean | null
  onOpen: (index: number) => void
  onToggle: (index: number, range: boolean) => void
}) {
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => { if (current) button.current?.scrollIntoView({ block: 'nearest' }) }, [current])
  const { icon: Icon, text, kind } = stateOf(frame)
  const content = <>
    {picked !== null && <span className="an-check" aria-hidden="true">{picked && <Check size={12} strokeWidth={3} />}</span>}
    <img src={frameThumbUrl(videoKey, frame.index)} alt="" loading="lazy" decoding="async" />
    <span><b>{formatDuration(frame.seconds, true)}</b><small>第 {frame.index} 帧</small><span className={`an-frame-state is-${kind}`}><Icon size={12} />{text}</span></span>
  </>
  return <li>
    {picked === null
      ? <button type="button" ref={button} className="an-frame" aria-current={current ? 'true' : undefined} onClick={() => onOpen(frame.index)}>{content}</button>
      : <button type="button" ref={button} role="checkbox" aria-checked={picked} className={`an-frame${picked ? ' is-picked' : ''}`}
        aria-current={current ? 'true' : undefined} onClick={event => onToggle(frame.index, event.shiftKey)}>{content}</button>}
  </li>
})

export function FrameList({ videoKey, frames, currentIndex, filter, onFilter, onOpen, deleteBlocked, onDelete }: {
  videoKey: string
  frames: readonly Frame[]
  currentIndex: number | null
  filter: FrameFilter
  onFilter: (filter: FrameFilter) => void
  /** Must keep its identity, or every row renders again. */
  onOpen: (index: number) => void
  /** Why frames cannot be deleted now; null when they can. */
  deleteBlocked: string | null
  /** Asks before deleting these frames, in list order. */
  onDelete: (indexes: readonly number[]) => void
}) {
  const [picking, setPicking] = useState(false)
  const [selection, setSelection] = useState<Selection>(EMPTY_SELECTION)
  // The current frame stays in the list when annotating it makes it leave the filter
  const shown = frames.filter(frame => matches(frame, filter) || frame.index === currentIndex)
  const shownIndexes = shown.map(frame => frame.index)
  const count = (value: FrameFilter) => frames.filter(frame => matches(frame, value)).length
  // Without auto-labelling nothing ever waits to be confirmed
  const filters = FILTERS.filter(({ value }) => value !== 'suggested' || value === filter || count(value) > 0)

  // Deleted frames and frames the filter hides drop out of what is picked by themselves
  const picked = pickedShown(selection, shownIndexes)
  const all = shown.length > 0 && picked.length === shown.length
  const allBox = useRef<HTMLInputElement>(null)
  useEffect(() => { if (allBox.current) allBox.current.indeterminate = picked.length > 0 && !all })

  // A Shift+click picks a run of the list as it is on the screen
  const listed = useRef<readonly number[]>([])
  useEffect(() => { listed.current = shownIndexes })
  const togglePicked = useCallback((index: number, range: boolean) => {
    setSelection(current => toggle(current, index, listed.current, range))
  }, [])

  function stopPicking() {
    setPicking(false)
    setSelection(EMPTY_SELECTION)
  }

  return <>
    <div className="segmented an-filter" role="group" aria-label="筛选帧">{filters.map(({ value, label }) => <button
      type="button" key={value} className={filter === value ? 'selected' : ''} aria-pressed={filter === value}
      onClick={() => { setSelection(EMPTY_SELECTION); onFilter(value) }}
    >{label}<small>{count(value)}</small></button>)}</div>
    <div className={`an-pick-bar${picking ? ' is-picking' : ''}`}>
      {picking ? <>
        <label className="an-pick-all" title="当前筛选下的帧全部选中，或全部取消">
          <input type="checkbox" ref={allBox} checked={all} disabled={shown.length === 0}
            onChange={() => setSelection(current => toggleAll(current, shownIndexes))} />全选
        </label>
        <span className="an-pick-count" role="status">已选 {picked.length}</span>
        <button type="button" className="mg-btn mg-danger mg-small" disabled={picked.length === 0 || deleteBlocked !== null}
          title={deleteBlocked ?? '删除选中的图片和它们的标注'} onClick={() => onDelete(picked)}>
          <Trash2 size={13} />删除
        </button>
        <button type="button" className="mg-text-button" onClick={stopPicking}>完成</button>
      </> : <>
        <button type="button" className="mg-text-button an-delete-open" disabled={currentIndex === null || deleteBlocked !== null}
          title={deleteBlocked ?? '删除正在看的这张图片和它的标注，会先确认；按 Shift+Delete 不确认直接删'}
          onClick={() => { if (currentIndex !== null) onDelete([currentIndex]) }}>
          <ImageMinus size={14} />删除当前图片
        </button>
        <button type="button" className="mg-text-button" disabled={shown.length === 0} onClick={() => setPicking(true)}
          title="勾选多张图片一起删除；按住 Shift 点击可以选中一段">
          <ListChecks size={14} />选择
        </button>
      </>}
    </div>
    {shown.length > 0
      ? <ul className={`an-frames${picking ? ' is-picking' : ''}`} aria-label="帧列表">
        {shown.map(frame => <FrameRow
          key={frame.index} videoKey={videoKey} frame={frame} current={frame.index === currentIndex}
          picked={picking ? selection.picked.has(frame.index) : null} onOpen={onOpen} onToggle={togglePicked}
        />)}
      </ul>
      : <p className="an-note">没有符合筛选条件的帧。</p>}
  </>
}
