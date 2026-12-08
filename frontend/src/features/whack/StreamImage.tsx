import { useLayoutEffect, useRef } from 'react'

/**
 * An <img> showing an MJPEG stream. The browser keeps such a stream open after the element has gone, until it gets
 * round to collecting it, and takes at most six connections to the backend: with six of them open nothing else
 * loads (the parameters, the next picture). So the stream is let go of on purpose when the element goes or shows
 * another one; the src is set here, not by React, for that.
 */
export function StreamImage({ src, className, alt, onError }: {
  src: string
  className?: string
  alt: string
  onError?: () => void
}) {
  const image = useRef<HTMLImageElement>(null)
  useLayoutEffect(() => {
    const element = image.current
    if (!element) return
    element.src = src
    return () => element.removeAttribute('src')
  }, [src])
  return <img ref={image} className={className} alt={alt} draggable={false} onError={onError} />
}
