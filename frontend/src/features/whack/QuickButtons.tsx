import { useRef, type CSSProperties, type PointerEvent as ReactPointerEvent } from 'react'
import { LoaderCircle, Move, Play, Settings2 } from 'lucide-react'
import type { WhackFlow, WhackPoint } from '../../entities/whack'
import { fraction } from './flowEdit'

interface Drag {
  pointerId: number
  id: string
  /** 按下时指针离按钮的位置（动作存的那个点）多远（屏幕像素）：拖的时候按钮不跳到指针底下 */
  dx: number
  dy: number
  last: WhackPoint
}

/**
 * 按钮摆在画面的哪里（样式里用这两个数算）。点在画面的哪个比例上，按钮自己的同一个比例就对在那个点上：在正中间时
 * 对的是按钮的中心，越靠边越偏向那一边，贴边时按钮的边对着画面的边。所以不管画面显示得多大、名字多长，按钮
 * 都整个在画面里。
 */
function at(point: WhackPoint): CSSProperties {
  return { '--wk-x': point.x, '--wk-y': point.y } as CSSProperties
}

/**
 * 摆在实时画面上的快捷按钮，每个放了按钮的动作一个，摆在动作的 button 那里。run：点一下就执行那个动作，
 * 盯着画面的时候顺手就能点；place：把按钮拖到要放的位置（不执行）。
 */
export function QuickButtons({ flows, mode, blocked, ordering, running, selected, onRun, onPlace, onPoint }: {
  flows: readonly WhackFlow[]
  mode: 'run' | 'place'
  /** run：这个动作现在为什么不能执行 */
  blocked?: (flow: WhackFlow) => string | undefined
  /** run：刚点了、后端还没回话的那个动作 */
  ordering?: string | null
  /** 正在执行的那个动作 */
  running?: string | null
  /** place：突出显示的那个动作 */
  selected?: string | null
  onRun?: (flow: WhackFlow) => void
  /** place：按钮被拖到的位置；done：松手了 */
  onPlace?: (flow: WhackFlow, point: WhackPoint, done: boolean) => void
  /** place：指针停在哪个动作的按钮上；null：离开了 */
  onPoint?: (flow: WhackFlow | null) => void
}) {
  const layer = useRef<HTMLDivElement>(null)
  const drag = useRef<Drag | null>(null)
  const placed = flows.filter(flow => flow.button !== null)
  if (placed.length === 0) return null

  function grab(event: ReactPointerEvent<HTMLButtonElement>, flow: WhackFlow) {
    const rect = layer.current?.getBoundingClientRect()
    if (event.button !== 0 || !rect || !flow.button || drag.current) return
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = {
      pointerId: event.pointerId, id: flow.id, last: flow.button,
      dx: event.clientX - (rect.left + flow.button.x * rect.width),
      dy: event.clientY - (rect.top + flow.button.y * rect.height),
    }
  }

  function move(event: ReactPointerEvent<HTMLButtonElement>, flow: WhackFlow) {
    const held = drag.current
    const rect = layer.current?.getBoundingClientRect()
    if (!held || held.pointerId !== event.pointerId || held.id !== flow.id || !rect || rect.width === 0 || rect.height === 0) return
    held.last = {
      x: fraction((event.clientX - held.dx - rect.left) / rect.width),
      y: fraction((event.clientY - held.dy - rect.top) / rect.height),
    }
    onPlace?.(flow, held.last, false)
  }

  function drop(event: ReactPointerEvent<HTMLButtonElement>, flow: WhackFlow) {
    const held = drag.current
    if (!held || held.pointerId !== event.pointerId) return
    drag.current = null
    onPlace?.(flow, held.last, true)
  }

  return (
    <div ref={layer} className={`wk-quick-layer wk-quick-layer-${mode}`}>
      {placed.map(flow => {
        if (!flow.button) return null
        if (mode === 'place') {
          return (
            <button key={flow.id} type="button" style={at(flow.button)}
              className={`wk-quick wk-quick-movable${selected === flow.id ? ' wk-quick-on' : ''}`}
              title="拖到要放的位置" aria-label={`动作「${flow.name}」的快捷按钮：拖动调整位置`}
              onPointerDown={event => grab(event, flow)} onPointerMove={event => move(event, flow)}
              onPointerUp={event => drop(event, flow)} onPointerCancel={event => drop(event, flow)}
              onPointerEnter={() => onPoint?.(flow)} onPointerLeave={() => onPoint?.(null)}>
              <Move size={12} aria-hidden="true" /><span>{flow.name}</span>
            </button>
          )
        }
        const why = blocked?.(flow)
        const busy = ordering === flow.id || running === flow.id
        return (
          <button key={flow.id} type="button" style={at(flow.button)}
            className={`wk-quick${running === flow.id ? ' wk-quick-running' : ''}`}
            disabled={why !== undefined || (ordering !== null && ordering !== undefined)}
            title={why ?? `执行动作「${flow.name}」`} onClick={() => onRun?.(flow)}>
            {busy ? <LoaderCircle size={12} className="wk-spin" aria-hidden="true" /> : <Play size={11} aria-hidden="true" />}
            <span>{flow.name}</span>
          </button>
        )
      })}
    </div>
  )
}

/**
 * 画面下面的一排：没有摆到画面上的动作，点一下就执行（摆上去的在画面上点）；末尾是去「来财动作」页的入口。
 */
export function QuickBar({ flows, blocked, ordering, running, onRun, onActions }: {
  /** 全部动作；null：还在读 */
  flows: readonly WhackFlow[] | null
  /** 这个动作现在为什么不能执行 */
  blocked: (flow: WhackFlow) => string | undefined
  /** 刚点了、后端还没回话的那个动作 */
  ordering: string | null
  /** 正在执行的那个动作 */
  running: string | null
  onRun: (flow: WhackFlow) => void
  onActions: () => void
}) {
  const unplaced = (flows ?? []).filter(flow => flow.button === null)
  return (
    <div className="wk-quickbar" role="group" aria-label="手动执行动作">
      <span className="wk-quickbar-label">动作</span>
      {unplaced.map(flow => {
        const why = blocked(flow)
        return (
          <button key={flow.id} type="button" className={`mg-btn mg-small mg-secondary${running === flow.id ? ' wk-quickbar-running' : ''}`}
            disabled={why !== undefined || ordering !== null} title={why ?? `执行动作「${flow.name}」`}
            onClick={() => onRun(flow)}>
            {ordering === flow.id || running === flow.id ? <LoaderCircle size={13} className="wk-spin" /> : <Play size={12} />}
            {flow.name}
          </button>
        )
      })}
      {flows?.length === 0 && <span className="wk-muted">还没有动作：把一串点击存成动作，在这里或画面上点一下就执行</span>}
      {flows && flows.length > 0 && unplaced.length === 0 && <span className="wk-muted">都摆在画面上了，在画面上点</span>}
      <span className="wk-spacer" />
      <button type="button" className="mg-text-button" onClick={onActions}>
        <Settings2 size={13} />设置动作
      </button>
    </div>
  )
}
