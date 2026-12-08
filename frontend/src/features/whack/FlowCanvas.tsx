import { useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import type { WhackFlowStep, WhackPoint } from '../../entities/whack'
import { DRAG_PX, arrowHead, fraction, type Handle } from './flowEdit'

/** edit: drag the steps' points; place: show the selected step where to go; record: operate the device. */
export type CanvasMode = 'edit' | 'place' | 'record'

interface Gesture {
  pointerId: number
  /** edit: the step whose end is dragged */
  index: number | null
  handle: Handle
  from: WhackPoint
  to: WhackPoint
  /** Where the button went down, in screen pixels, and the furthest it got from there. */
  startX: number
  startY: number
  movedPx: number
  startedAt: number
}

const LABELS: Record<CanvasMode, string> = {
  edit: '流程的点击和滑动位置：拖动圆点调整',
  place: '在画面上点一下（滑动：从起点拖到终点）设置选中步骤的位置，不会操作设备',
  record: '录制：在画面上点击或拖动，会真的在设备上点击或滑动并记成步骤',
}

/** The flow's taps and swipes drawn over the preview, numbered as the steps; what is done on it depends on mode. */
export function FlowCanvas({ width, height, steps, selected, mode, busy, onSelect, onMove, onPlace, onGesture }: {
  /** The frame's size: the picture's aspect. */
  width: number
  height: number
  steps: readonly WhackFlowStep[]
  selected: number | null
  mode: CanvasMode
  /** An operation is under way on the device: nothing new is taken meanwhile. */
  busy: boolean
  onSelect: (index: number) => void
  /** edit: an end of a step dragged to point. */
  onMove: (index: number, handle: Handle, point: WhackPoint) => void
  /** place: where the button went down and came up. */
  onPlace: (from: WhackPoint, to: WhackPoint, movedPx: number) => void
  /** record: a click or drag, and how long the button was held. */
  onGesture: (from: WhackPoint, to: WhackPoint, heldMs: number, movedPx: number) => void
}) {
  const svg = useRef<SVGSVGElement>(null)
  const [gesture, setGesture] = useState<Gesture | null>(null)
  const radius = height * 0.045  // marks are sized by the frame's height
  const font = radius * 1.15

  function at(event: ReactPointerEvent): WhackPoint | null {
    const rect = svg.current?.getBoundingClientRect()
    if (!rect || rect.width === 0 || rect.height === 0) return null
    return { x: fraction((event.clientX - rect.left) / rect.width), y: fraction((event.clientY - rect.top) / rect.height) }
  }

  function begin(event: ReactPointerEvent, index: number | null, handle: Handle) {
    const point = at(event)
    if (!point) return
    svg.current?.setPointerCapture(event.pointerId)
    setGesture({
      pointerId: event.pointerId, index, handle, from: point, to: point, startX: event.clientX, startY: event.clientY,
      movedPx: 0, startedAt: performance.now(),
    })
  }

  function onPointerDown(event: ReactPointerEvent<SVGSVGElement>) {
    if (event.button !== 0 || gesture || mode === 'edit' || (mode === 'record' && busy)) return
    event.preventDefault()
    begin(event, null, 'from')
  }

  function onPointerMove(event: ReactPointerEvent<SVGSVGElement>) {
    if (!gesture || event.pointerId !== gesture.pointerId) return
    const point = at(event)
    if (!point) return
    const movedPx = Math.max(gesture.movedPx, Math.hypot(event.clientX - gesture.startX, event.clientY - gesture.startY))
    setGesture({ ...gesture, to: point, movedPx })
    if (mode === 'edit' && gesture.index !== null) onMove(gesture.index, gesture.handle, point)
  }

  function onPointerUp(event: ReactPointerEvent<SVGSVGElement>) {
    if (!gesture || event.pointerId !== gesture.pointerId) return
    setGesture(null)
    if (mode === 'place') onPlace(gesture.from, gesture.to, gesture.movedPx)
    else if (mode === 'record') onGesture(gesture.from, gesture.to, performance.now() - gesture.startedAt, gesture.movedPx)
  }

  /** A point of a step to drag (edit). */
  function grab(index: number, handle: Handle) {
    return (event: ReactPointerEvent<SVGElement>) => {
      if (mode !== 'edit' || event.button !== 0) return
      event.stopPropagation()
      event.preventDefault()
      onSelect(index)
      begin(event, index, handle)
    }
  }

  const drawn = gesture && mode !== 'edit' ? gesture : null
  const dragged = drawn !== null && drawn.movedPx >= DRAG_PX

  return (
    <svg
      ref={svg}
      className={`wk-flow-canvas wk-flow-canvas-${mode}${busy ? ' wk-flow-canvas-busy' : ''}`}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      role="application"
      aria-label={LABELS[mode]}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => setGesture(null)}
    >
      {steps.map((step, index) => {
        if (step.kind !== 'tap' && step.kind !== 'swipe') return null
        const x = step.x * width
        const y = step.y * height
        const on = index === selected
        return (
          <g key={index} className={`wk-fmark${on ? ' wk-fmark-on' : ''}`}>
            {step.kind === 'swipe' && (
              <>
                <line className="wk-fmark-under" x1={x} y1={y} x2={step.x2 * width} y2={step.y2 * height}
                  vectorEffect="non-scaling-stroke" />
                <line x1={x} y1={y} x2={step.x2 * width} y2={step.y2 * height} vectorEffect="non-scaling-stroke" />
                <polygon points={arrowHead(x, y, step.x2 * width, step.y2 * height, radius * 1.3)}
                  vectorEffect="non-scaling-stroke" />
                <circle className="wk-fmark-end" cx={step.x2 * width} cy={step.y2 * height} r={radius * 0.75}
                  vectorEffect="non-scaling-stroke" onPointerDown={grab(index, 'to')}>
                  <title>第 {index + 1} 步滑到这里</title>
                </circle>
              </>
            )}
            <circle cx={x} cy={y} r={radius} vectorEffect="non-scaling-stroke" onPointerDown={grab(index, 'from')}>
              <title>第 {index + 1} 步{step.kind === 'swipe' ? '从这里滑动' : '点这里'}</title>
            </circle>
            <text x={x} y={y} fontSize={font} textAnchor="middle" dominantBaseline="central">{index + 1}</text>
          </g>
        )
      })}
      {drawn && (
        <g className="wk-fmark wk-fmark-drawn">
          {dragged ? (
            <>
              <line x1={drawn.from.x * width} y1={drawn.from.y * height} x2={drawn.to.x * width} y2={drawn.to.y * height}
                vectorEffect="non-scaling-stroke" />
              <polygon points={arrowHead(drawn.from.x * width, drawn.from.y * height, drawn.to.x * width,
                drawn.to.y * height, radius * 1.3)} vectorEffect="non-scaling-stroke" />
              <circle cx={drawn.from.x * width} cy={drawn.from.y * height} r={radius * 0.6} vectorEffect="non-scaling-stroke" />
            </>
          ) : (
            <circle cx={drawn.to.x * width} cy={drawn.to.y * height} r={radius} vectorEffect="non-scaling-stroke" />
          )}
        </g>
      )}
    </svg>
  )
}
