import { useLayoutEffect, useState, type RefObject } from 'react'

/** The element's width in whole pixels, kept up to date as it resizes; 0 until it is laid out. */
export function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    setWidth(Math.floor(element.clientWidth))
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(entries => {
      const next = Math.floor(entries[0]?.contentRect.width ?? 0)
      setWidth(current => (current === next ? current : next))
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return width
}
