import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Ban, Check, Circle, ImageMinus, ListChecks, Sparkles, SquareDashed, Trash2 } from 'lucide-react'
import { frameThumbUrl, type Frame } from '../../entities/frame'
import { formatDuration } from '../../shared/lib'
import { frameId, imageName, type FrameGroup, type FrameRef, type StatusFilter } from './filter'
import { EMPTY_SELECTION, pickedShown, toggle, toggleAll, type Selection } from './selection'

const FILTERS: readonly { value: StatusFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'pending', label: '未标' },
  { value: 'suggested', label: '待确认' },
  { value: 'done', label: '已标' },
  { value: 'skipped', label: '跳过' },
]

/** 正在抽帧的视频，它的帧不能删。 */
export const DELETE_BUSY = '正在抽帧，抽完才能删除图片'

/**
 * 几千行时，屏幕外的行不排版（content-visibility: auto）。这个属性加在每 CHUNK 行一块上，不加在每一行上：
 * 带它的元素一多，增删就很慢（6000 行一次去掉要好几秒），块少就没事。
 */
const CHUNK = 40
/** 一行大概多高，块还没显示过时按它占位；显示过一次就按实际的高度。 */
const ROW_HEIGHT = 70

function inChunks<T>(items: readonly T[]): T[][] {
  const chunks: T[][] = []
  for (let start = 0; start < items.length; start += CHUNK) chunks.push(items.slice(start, start + CHUNK))
  return chunks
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
  onOpen: (videoKey: string, index: number) => void
  /** id：frameId。 */
  onToggle: (id: string, range: boolean) => void
}) {
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => { if (current) button.current?.scrollIntoView({ block: 'nearest' }) }, [current])
  const { icon: Icon, text, kind } = stateOf(frame)
  const ref = { videoKey, index: frame.index }
  const content = <>
    {picked !== null && <span className="an-check" aria-hidden="true">{picked && <Check size={12} strokeWidth={3} />}</span>}
    <img src={frameThumbUrl(videoKey, frame.index)} alt="" loading="lazy" decoding="async" />
    <span><b>{formatDuration(frame.seconds, true)}</b><small>第 {frame.index} 帧</small><span className={`an-frame-state is-${kind}`}><Icon size={12} />{text}</span></span>
  </>
  return <div role="listitem">
    {picked === null
      ? <button type="button" ref={button} className="an-frame" title={imageName(ref)} aria-current={current ? 'true' : undefined}
        onClick={() => onOpen(videoKey, frame.index)}>{content}</button>
      : <button type="button" ref={button} role="checkbox" aria-checked={picked} className={`an-frame${picked ? ' is-picked' : ''}`}
        title={imageName(ref)} aria-current={current ? 'true' : undefined} onClick={event => onToggle(frameId(ref), event.shiftKey)}>{content}</button>}
  </div>
})

export function FrameList({ groups, grouped, current, status, counts, onStatus, onOpen, busyKeys, onDelete, empty }: {
  /** 要显示的帧，按视频分段。 */
  groups: readonly FrameGroup[]
  /** 列表里可以有不止一个视频的帧：每段前面写上视频的名字。 */
  grouped: boolean
  current: FrameRef | null
  status: StatusFilter
  /** 名称和类型都符合的帧，按状态分的个数。 */
  counts: Readonly<Record<StatusFilter, number>>
  onStatus: (status: StatusFilter) => void
  /** Must keep its identity, or every row renders again. */
  onOpen: (videoKey: string, index: number) => void
  /** 正在抽帧的视频：它们的帧现在不能删。 */
  busyKeys: ReadonlySet<string>
  /** Asks before deleting these frames, in list order. */
  onDelete: (frames: readonly FrameRef[]) => void
  /** 没有符合筛选的帧时显示它，代替列表；null：照常显示列表。 */
  empty: ReactNode
}) {
  const [picking, setPicking] = useState(false)
  const [selection, setSelection] = useState<Selection<string>>(EMPTY_SELECTION)
  // The current frame stays in the list when annotating it makes it leave the filter
  const shown = useMemo(() => new Map(groups.flatMap(group => group.frames.map(frame => {
    const ref = { videoKey: group.video.key, index: frame.index }
    return [frameId(ref), ref] as const
  }))), [groups])
  const shownIds = useMemo(() => [...shown.keys()], [shown])
  // Without auto-labelling nothing ever waits to be confirmed
  const filters = FILTERS.filter(({ value }) => value !== 'suggested' || value === status || counts[value] > 0)

  // Deleted frames and frames the filter hides drop out of what is picked by themselves
  const picked = pickedShown(selection, shownIds).map(id => shown.get(id)!)
  const all = shownIds.length > 0 && picked.length === shownIds.length
  const allBox = useRef<HTMLInputElement>(null)
  useEffect(() => { if (allBox.current) allBox.current.indeterminate = picked.length > 0 && !all })
  const pickedBlocked = picked.some(ref => busyKeys.has(ref.videoKey)) ? DELETE_BUSY : null
  const currentBlocked = current !== null && busyKeys.has(current.videoKey) ? DELETE_BUSY : null

  // A Shift+click picks a run of the list as it is on the screen
  const listed = useRef<readonly string[]>([])
  useEffect(() => { listed.current = shownIds })
  const togglePicked = useCallback((id: string, range: boolean) => {
    setSelection(currentSelection => toggle(currentSelection, id, listed.current, range))
  }, [])

  function stopPicking() {
    setPicking(false)
    setSelection(EMPTY_SELECTION)
  }

  return <>
    <div className="segmented an-filter" role="group" aria-label="筛选帧">{filters.map(({ value, label }) => <button
      type="button" key={value} className={status === value ? 'selected' : ''} aria-pressed={status === value}
      onClick={() => { setSelection(EMPTY_SELECTION); onStatus(value) }}
    >{label}<small>{counts[value]}</small></button>)}</div>
    <div className={`an-pick-bar${picking ? ' is-picking' : ''}`}>
      {picking ? <>
        <label className="an-pick-all" title="当前筛选下的帧全部选中，或全部取消">
          <input type="checkbox" ref={allBox} checked={all} disabled={shownIds.length === 0 || empty !== null}
            onChange={() => setSelection(currentSelection => toggleAll(currentSelection, shownIds))} />全选
        </label>
        <span className="an-pick-count" role="status">已选 {picked.length}</span>
        <button type="button" className="mg-btn mg-danger mg-small" disabled={picked.length === 0 || pickedBlocked !== null}
          title={pickedBlocked ?? '删除选中的图片和它们的标注'} onClick={() => onDelete(picked)}>
          <Trash2 size={13} />删除
        </button>
        <button type="button" className="mg-text-button" onClick={stopPicking}>完成</button>
      </> : <>
        <button type="button" className="mg-text-button an-delete-open" disabled={current === null || currentBlocked !== null}
          title={currentBlocked ?? '删除正在看的这张图片和它的标注，会先确认；按 Shift+Delete 不确认直接删'}
          onClick={() => { if (current !== null) onDelete([current]) }}>
          <ImageMinus size={14} />删除当前图片
        </button>
        <button type="button" className="mg-text-button" disabled={shownIds.length === 0 || empty !== null} onClick={() => setPicking(true)}
          title="勾选多张图片一起删除；按住 Shift 点击可以选中一段">
          <ListChecks size={14} />选择
        </button>
      </>}
    </div>
    {empty !== null ? empty
      : shownIds.length > 0
        // 行分成块包着，HTML 里 ul 只能直接放 li，所以用 div 加上列表的角色
        ? <div className={`an-frames${picking ? ' is-picking' : ''}${grouped ? ' is-grouped' : ''}`} role="list" aria-label="帧列表">
          {groups.map(group => <Fragment key={group.video.key}>
            {grouped && <div className="an-group-head">
              <span title={group.video.name}>{group.video.name}</span><small title="这个视频里符合筛选的帧">{group.matches}</small>
            </div>}
            {inChunks(group.frames).map((rows, position) => <div key={position} className="an-chunk"
              style={{ containIntrinsicSize: `auto ${rows.length * ROW_HEIGHT}px` }}>
              {rows.map(frame => {
                const id = frameId({ videoKey: group.video.key, index: frame.index })
                return <FrameRow
                  key={id} videoKey={group.video.key} frame={frame}
                  current={current !== null && current.videoKey === group.video.key && current.index === frame.index}
                  picked={picking ? selection.picked.has(id) : null} onOpen={onOpen} onToggle={togglePicked}
                />
              })}
            </div>)}
          </Fragment>)}
        </div>
        : <p className="an-note">没有符合筛选条件的帧。</p>}
  </>
}
