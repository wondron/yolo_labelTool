import { useCallback, useEffect, useImperativeHandle, useRef, useState, type PointerEvent, type Ref } from 'react'
import { LoaderCircle, Maximize, Maximize2, Minimize2, Minus, Plus } from 'lucide-react'
import { classColor, classTextColor, className, type LabelClass } from '../../entities/label-class'
import { editorBox, type EditorBox } from './editor'
import {
  HANDLES, boxAt, boxBetween, clamp, contains, fitViewport, isLargeEnough, moveBox, resizeBox, setScale, toFraction, toScreen, zoomAt,
  type Handle, type Point, type Size, type Viewport,
} from './geometry'

/** Screen pixels the pointer has to travel before a press becomes a drag. */
const DRAG_THRESHOLD = 3
const DRAFT_ID = 'draft'

type Drag =
  | { kind: 'pan'; from: Point; viewport: Viewport }
  | { kind: 'draw'; from: Point; started: boolean }
  | { kind: 'move'; from: Point; started: boolean; box: EditorBox }
  | { kind: 'resize'; handle: Handle; box: EditorBox }

export interface BoxCanvasHandle {
  /** Show the whole image. */
  fit: () => void
  /** The pointer is held down: drawing, moving or panning. */
  isDragging: () => boolean
}

interface Props {
  ref?: Ref<BoxCanvasHandle>
  imageUrl: string
  boxes: readonly EditorBox[]
  /** A model found these boxes and nobody has confirmed them. */
  suggested: boolean
  classes: readonly LabelClass[]
  selectedId: string | null
  /** Class of the next box; null when there is no class yet. */
  activeClassId: number | null
  /** Looking only: the annotation is not loaded. */
  disabled: boolean
  onSelect: (id: string | null) => void
  /** One finished change: a box drawn, moved or resized. */
  onChange: (boxes: readonly EditorBox[], selectedId: string) => void
  onClassMissing: () => void
  /** The picture of imageUrl is on the screen. */
  onShown: () => void
}

/**
 * The image with its boxes. Dragging draws a box; dragging inside the selected box moves it and its
 * handles resize it; a click selects. Shift+drag always draws. The wheel zooms, the middle button or
 * the space bar pans.
 */
export function BoxCanvas({
  ref, imageUrl, boxes, suggested, classes, selectedId, activeClassId, disabled, onSelect, onChange, onClassMissing, onShown,
}: Props) {
  const root = useRef<HTMLDivElement>(null)
  const surface = useRef<HTMLDivElement>(null)
  const horizontal = useRef<SVGLineElement>(null)
  const vertical = useRef<SVGLineElement>(null)
  const [fullscreen, setFullscreen] = useState(false)
  const [container, setContainer] = useState<Size>({ width: 0, height: 0 })
  // Kept while the next frame loads, so stepping through a video does not flicker or lose the zoom
  const [image, setImage] = useState<(Size & { url: string }) | null>(null)
  const [failedUrl, setFailedUrl] = useState<string | null>(null)
  const [viewport, setViewport] = useState<Viewport | null>(null)
  const [draft, setDraft] = useState<EditorBox | null>(null)
  const [spaceHeld, setSpaceHeld] = useState(false)
  const [panning, setPanning] = useState(false)
  const drag = useRef<Drag | null>(null)
  const hovering = useRef(false)
  /** True until the user zooms or pans: the image then follows the size of the window. */
  const fitted = useRef(true)

  const ready = image !== null && image.url === imageUrl && viewport !== null
  const active = ready && !disabled

  const fit = useCallback(() => {
    if (!image || !container.width) return
    fitted.current = true
    setViewport(fitViewport(image, container))
  }, [image, container])
  useImperativeHandle(ref, () => ({ fit, isDragging: () => drag.current !== null }), [fit])

  const imageWidth = image?.width
  const imageHeight = image?.height
  useEffect(() => { fitted.current = true }, [imageWidth, imageHeight]) // another video: start over
  useEffect(() => { if (fitted.current) fit() }, [fit])

  useEffect(() => {
    const element = surface.current!
    const observer = new ResizeObserver(() => setContainer({ width: element.clientWidth, height: element.clientHeight }))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const sync = () => setFullscreen(document.fullscreenElement === root.current)
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])

  function toggleFullscreen() {
    const element = root.current
    if (!element) return
    const action = document.fullscreenElement === element ? document.exitFullscreen() : element.requestFullscreen()
    void action.catch(() => {})
  }

  const [zoomDraft, setZoomDraft] = useState<string | null>(null)

  const zoom = useCallback((factor: number, at: Point) => {
    if (!image) return
    fitted.current = false
    const smallest = fitViewport(image, container).scale / 2
    setViewport(current => current && zoomAt(current, at, factor, smallest))
  }, [image, container])

  function commitZoom() {
    const typed = zoomDraft
    setZoomDraft(null)
    if (!image || !viewport) return
    const raw = (typed ?? `${Math.round(viewport.scale * 100)}%`).trim().replace(/%/g, '')
    const percent = Number(raw)
    if (raw === '' || !Number.isFinite(percent)) return
    fitted.current = false
    const smallest = fitViewport(image, container).scale / 2
    setViewport(current => current && setScale(current, { x: container.width / 2, y: container.height / 2 }, percent / 100, smallest))
  }

  // React's onWheel is passive, and the page must not scroll or zoom as well
  useEffect(() => {
    const element = surface.current!
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const bounds = element.getBoundingClientRect()
      const distance = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? event.deltaY * 30 : event.deltaY
      const speed = event.ctrlKey ? 0.01 : 0.0016 // touchpad pinches arrive as small ctrl+wheel steps
      zoom(clamp(Math.exp(-distance * speed), 0.5, 2), { x: event.clientX - bounds.left, y: event.clientY - bounds.top })
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [zoom])

  const cancelDrag = useCallback(() => { drag.current = null; setDraft(null); setPanning(false) }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && drag.current) { event.preventDefault(); cancelDrag() }
      if (event.code === 'Space' && hovering.current && !(event.target instanceof HTMLInputElement)) {
        event.preventDefault() // or it would press the button that has the focus
        setSpaceHeld(true)
      }
    }
    const onKeyUp = (event: KeyboardEvent) => { if (event.code === 'Space') setSpaceHeld(false) }
    const onBlur = () => setSpaceHeld(false)
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('keyup', onKeyUp)
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('keyup', onKeyUp)
      window.removeEventListener('blur', onBlur)
    }
  }, [cancelDrag])

  // Another frame, or its annotation is gone: a drag must not end up on it
  useEffect(cancelDrag, [imageUrl, disabled, cancelDrag])

  function position(event: PointerEvent): Point {
    const bounds = surface.current!.getBoundingClientRect()
    return { x: event.clientX - bounds.left, y: event.clientY - bounds.top }
  }

  /** Written straight to the DOM: rendering every box on every mouse move would be slow. */
  function moveCrosshair(at: Point | null) {
    for (const line of [horizontal.current, vertical.current]) line?.setAttribute('visibility', at && active ? 'visible' : 'hidden')
    if (!at) return
    horizontal.current?.setAttribute('transform', `translate(0 ${at.y})`)
    vertical.current?.setAttribute('transform', `translate(${at.x} 0)`)
  }

  function onPointerDown(event: PointerEvent<SVGSVGElement>) {
    if (!image || !viewport || drag.current) return
    const pan = event.button === 1 || (event.button === 0 && spaceHeld)
    if (!pan && (event.button !== 0 || !active)) return
    // Also keeps the middle button from scrolling; the focus leaves any text field, so shortcuts work
    event.preventDefault()
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
    event.currentTarget.setPointerCapture(event.pointerId)
    const from = position(event)
    if (pan) {
      fitted.current = false
      drag.current = { kind: 'pan', from, viewport }
      setPanning(true)
      return
    }
    const selected = boxes.find(box => box.id === selectedId)
    const handle = (event.target as Element).getAttribute('data-handle') as Handle | null
    if (selected && handle) drag.current = { kind: 'resize', handle, box: selected }
    else if (selected && !event.shiftKey && contains(selected, toFraction(viewport, image, from))) {
      drag.current = { kind: 'move', from, started: false, box: selected }
    } else drag.current = { kind: 'draw', from, started: false }
  }

  function onPointerMove(event: PointerEvent<SVGSVGElement>) {
    const at = position(event)
    moveCrosshair(at)
    const current = drag.current
    if (!current || !image || !viewport) return
    if (current.kind === 'pan') {
      setViewport({ ...current.viewport, x: current.viewport.x + at.x - current.from.x, y: current.viewport.y + at.y - current.from.y })
      return
    }
    const to = toFraction(viewport, image, at)
    if (current.kind === 'resize') { setDraft(resizeBox(current.box, current.handle, to, image)); return }
    if (!current.started) {
      if (Math.hypot(at.x - current.from.x, at.y - current.from.y) < DRAG_THRESHOLD) return
      if (current.kind === 'draw' && activeClassId === null) { cancelDrag(); onClassMissing(); return }
      current.started = true
    }
    const from = toFraction(viewport, image, current.from)
    if (current.kind === 'move') setDraft(moveBox(current.box, to.x - from.x, to.y - from.y))
    else setDraft({ id: DRAFT_ID, classId: activeClassId!, ...boxBetween(from, to) })
  }

  function onPointerUp() {
    const current = drag.current
    cancelDrag()
    if (!current || current.kind === 'pan' || !image || !viewport) return
    if (current.kind !== 'resize' && !current.started) {
      onSelect(boxAt(boxes, toFraction(viewport, image, current.from))?.id ?? null)
      return
    }
    if (!draft) return
    if (current.kind === 'draw') {
      if (!isLargeEnough(draft, image)) return
      const box = editorBox(draft)
      onChange([...boxes, box], box.id)
    } else onChange(boxes.map(box => box.id === draft.id ? draft : box), draft.id)
  }

  const shown = !active ? [] : draft?.id === DRAFT_ID ? [...boxes, draft] : boxes.map(box => box.id === draft?.id ? draft : box)
  const selected = shown.find(box => box.id === (draft?.id ?? selectedId))
  const centre = { x: container.width / 2, y: container.height / 2 }

  return <div className="an-canvas" ref={root}>
    <div className={`an-surface ${panning || spaceHeld ? 'is-panning' : ''}`} ref={surface}>
      <img src={imageUrl} alt="当前帧" draggable={false} className={viewport && viewport.scale >= 4 ? 'is-pixelated' : ''}
        style={image && viewport
          ? { left: viewport.x, top: viewport.y, width: image.width * viewport.scale, height: image.height * viewport.scale }
          : { visibility: 'hidden' }}
        onLoad={event => {
          const { naturalWidth: width, naturalHeight: height } = event.currentTarget
          setFailedUrl(null)
          setImage({ url: imageUrl, width, height })
          onShown()
        }}
        onError={() => setFailedUrl(imageUrl)} />
      <svg role="application" aria-label={`标注画布，${boxes.length} 个框`}
        onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={cancelDrag}
        onPointerEnter={() => { hovering.current = true }}
        onPointerLeave={() => { hovering.current = false; moveCrosshair(null) }}>
        {image && viewport && shown.map(box => {
          const color = classColor(box.classId)
          const isSelected = box === selected
          return <rect key={box.id} {...toScreen(viewport, image, box)} data-box={box.id}
            className={`${isSelected ? 'is-selected' : ''} ${suggested ? 'is-suggested' : ''}`}
            stroke={color} fill={color} fillOpacity={isSelected ? 0.2 : 0.06} />
        })}
        <line ref={horizontal} className="an-crosshair" x1="0" x2="100%" visibility="hidden" />
        <line ref={vertical} className="an-crosshair" y1="0" y2="100%" visibility="hidden" />
        {image && viewport && selected && draft?.id !== DRAFT_ID && HANDLES.map(handle => {
          const { x, y, width, height } = toScreen(viewport, image, selected)
          const left = x + (handle.includes('w') ? 0 : handle.includes('e') ? width : width / 2)
          const top = y + (handle.includes('n') ? 0 : handle.includes('s') ? height : height / 2)
          return <rect key={handle} data-handle={handle} className={`an-handle an-handle-${handle}`} x={left - 5} y={top - 5} width={10} height={10}
            stroke={classColor(selected.classId)} />
        })}
      </svg>
      {image && viewport && shown.map(box => {
        const { x, y } = toScreen(viewport, image, box)
        return <span key={box.id} className="an-label" aria-hidden="true"
          style={{ left: x - 1, top: Math.max(y, 20), background: classColor(box.classId), color: classTextColor(box.classId) }}
        >{className(classes, box.classId)}{suggested && box.confidence !== undefined && ` ${Math.round(box.confidence * 100)}%`}</span>
      })}
      {failedUrl === imageUrl
        ? <p className="an-canvas-note" role="alert">这一帧的图片加载失败，文件可能已被移动或删除</p>
        : !active && <p className="an-canvas-note" role="status"><LoaderCircle size={15} className="spin" />正在加载…</p>}
    </div>
    <div className="an-zoom" role="group" aria-label="缩放与全屏">
      <button type="button" className="icon-button" aria-label="缩小" title="缩小" onClick={() => zoom(1 / 1.4, centre)}><Minus size={15} /></button>
      <input type="text" inputMode="decimal" aria-label="缩放比例" title="缩放比例" disabled={!viewport}
        value={zoomDraft ?? (viewport ? `${Math.round(viewport.scale * 100)}%` : '—')}
        onChange={event => setZoomDraft(event.target.value)}
        onFocus={event => { setZoomDraft(event.currentTarget.value); event.currentTarget.select() }}
        onBlur={commitZoom}
        onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur() } }} />
      <button type="button" className="icon-button" aria-label="放大" title="放大" onClick={() => zoom(1.4, centre)}><Plus size={15} /></button>
      <button type="button" className="icon-button" aria-label="适应窗口" title="适应窗口（F）" onClick={fit}><Maximize size={14} /></button>
      <button type="button" className="icon-button" aria-label={fullscreen ? '退出全屏' : '全屏'} title={fullscreen ? '退出全屏（Esc）' : '全屏画布（Esc 退出）'} onClick={toggleFullscreen}>{fullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}</button>
    </div>
  </div>
}
