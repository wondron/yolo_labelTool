import { useRef, type MouseEvent as ReactMouseEvent } from 'react'
import type { WhackHolePoint, WhackHoles } from '../../entities/whack'

function clamp01(value: number): number {
  return Math.min(1, Math.max(0, value))
}

/** The holes drawn over the preview, to drag into place; a double click on an empty spot adds one. */
export function HoleEditor({ holes, selected, onChange, onSelect }: {
  holes: WhackHoles
  selected: number | null
  onChange: (holes: WhackHoles) => void
  onSelect: (index: number | null) => void
}) {
  const svg = useRef<SVGSVGElement>(null)
  const dragging = useRef<number | null>(null)
  const width = holes.frameWidth
  const height = holes.frameHeight
  const radius = holes.radius * height
  const label = Math.max(12, height * 0.035)

  function at(event: ReactMouseEvent): WhackHolePoint | null {
    const rect = svg.current?.getBoundingClientRect()
    if (!rect || rect.width === 0 || rect.height === 0) return null
    return { x: clamp01((event.clientX - rect.left) / rect.width), y: clamp01((event.clientY - rect.top) / rect.height) }
  }

  function move(index: number, point: WhackHolePoint) {
    onChange({ ...holes, points: holes.points.map((entry, position) => position === index ? point : entry) })
  }

  return (
    <svg
      ref={svg}
      className="wk-editor"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      role="application"
      aria-label="洞位编辑：拖动圆圈调整位置，双击空白处加一个洞"
      onPointerMove={event => {
        if (dragging.current === null) return
        const point = at(event)
        if (point) move(dragging.current, point)
      }}
      onPointerUp={() => { dragging.current = null }}
      onPointerCancel={() => { dragging.current = null }}
      onPointerDown={event => { if (event.target === svg.current) onSelect(null) }}
      onDoubleClick={event => {
        if (event.target !== svg.current) return
        const point = at(event)
        if (!point) return
        onChange({ ...holes, points: [...holes.points, point] })
        onSelect(holes.points.length)
      }}
    >
      {holes.points.map((point, index) => {
        const x = point.x * width
        const y = point.y * height
        return (
          <g
            key={index}
            className={`wk-hole${selected === index ? ' wk-hole-selected' : ''}`}
            onPointerDown={event => {
              event.stopPropagation()
              event.currentTarget.setPointerCapture(event.pointerId)
              dragging.current = index
              onSelect(index)
            }}
          >
            <circle cx={x} cy={y} r={radius} vectorEffect="non-scaling-stroke" />
            <circle className="wk-hole-anchor" cx={x} cy={y} r={Math.max(2, radius * 0.08)} />
            <text x={x} y={y - radius * 0.35} fontSize={label} textAnchor="middle" dominantBaseline="middle">
              {index + 1}
            </text>
          </g>
        )
      })}
    </svg>
  )
}
