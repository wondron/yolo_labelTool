import { memo, useEffect, useRef } from 'react'
import { Ban, Check, Circle, Sparkles, SquareDashed } from 'lucide-react'
import { frameThumbUrl, type Frame, type FrameStatus } from '../../entities/frame'
import { formatDuration } from '../../shared/lib'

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

const FrameRow = memo(function FrameRow({ videoKey, frame, current, onOpen }: {
  videoKey: string
  frame: Frame
  current: boolean
  onOpen: (index: number) => void
}) {
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => { if (current) button.current?.scrollIntoView({ block: 'nearest' }) }, [current])
  const { icon: Icon, text, kind } = stateOf(frame)
  return <li>
    <button type="button" ref={button} className="an-frame" aria-current={current ? 'true' : undefined} onClick={() => onOpen(frame.index)}>
      <img src={frameThumbUrl(videoKey, frame.index)} alt="" loading="lazy" decoding="async" />
      <span><b>{formatDuration(frame.seconds, true)}</b><small>第 {frame.index} 帧</small><span className={`an-frame-state is-${kind}`}><Icon size={12} />{text}</span></span>
    </button>
  </li>
})

export function FrameList({ videoKey, frames, currentIndex, filter, onFilter, onOpen }: {
  videoKey: string
  frames: readonly Frame[]
  currentIndex: number | null
  filter: FrameFilter
  onFilter: (filter: FrameFilter) => void
  /** Must keep its identity, or every row renders again. */
  onOpen: (index: number) => void
}) {
  // The current frame stays in the list when annotating it makes it leave the filter
  const shown = frames.filter(frame => matches(frame, filter) || frame.index === currentIndex)
  const count = (value: FrameFilter) => frames.filter(frame => matches(frame, value)).length
  // Without auto-labelling nothing ever waits to be confirmed
  const filters = FILTERS.filter(({ value }) => value !== 'suggested' || value === filter || count(value) > 0)
  return <>
    <div className="segmented an-filter" role="group" aria-label="筛选帧">{filters.map(({ value, label }) => <button
      type="button" key={value} className={filter === value ? 'selected' : ''} aria-pressed={filter === value} onClick={() => onFilter(value)}
    >{label}<small>{count(value)}</small></button>)}</div>
    {shown.length > 0
      ? <ul className="an-frames" aria-label="帧列表">{shown.map(frame => <FrameRow
        key={frame.index} videoKey={videoKey} frame={frame} current={frame.index === currentIndex} onOpen={onOpen}
      />)}</ul>
      : <p className="an-note">没有符合筛选条件的帧。</p>}
  </>
}
