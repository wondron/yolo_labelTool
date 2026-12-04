import { useEffect, useRef } from 'react'

/** Scrollable job log under the train/export banner. Sticks to bottom unless the user scrolled up. */
export function JobLog({ lines, truncated, active }: {
  lines: readonly string[]
  truncated: boolean
  active: boolean
}) {
  const scroller = useRef<HTMLPreElement>(null)
  const stick = useRef(true)

  useEffect(() => {
    const element = scroller.current
    if (!element || !stick.current) return
    element.scrollTop = element.scrollHeight
  }, [lines])

  return <div className="ds-log" aria-label="训练与导出日志">
    {truncated && <p className="ds-log-note">更早的日志已被截断，只显示最近的行。</p>}
    <pre
      ref={scroller}
      className="ds-log-body"
      onScroll={event => {
        const element = event.currentTarget
        stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24
      }}
    >{lines.length === 0 ? (active ? '等待日志…' : '暂无日志') : lines.join('\n')}</pre>
  </div>
}
