import { useEffect, useRef } from 'react'
import { ChevronRight } from 'lucide-react'

/**
 * The job's console output, folded to its last line by default. Open, it sticks to the bottom
 * unless the user scrolled up to read.
 */
export function JobLog({ lines, truncated, active, open, onToggle }: {
  lines: readonly string[]
  truncated: boolean
  active: boolean
  open: boolean
  onToggle: () => void
}) {
  const scroller = useRef<HTMLPreElement>(null)
  const stick = useRef(true)

  useEffect(() => {
    const element = scroller.current
    if (!element || !stick.current) return
    element.scrollTop = element.scrollHeight
  }, [lines, open])

  const last = lines.findLast(line => line.trim() !== '')
  return <div className="ds-log">
    <button type="button" className="ds-log-toggle" aria-expanded={open} onClick={() => { stick.current = true; onToggle() }}>
      <ChevronRight size={14} className="ds-log-chevron" />
      <span>日志</span>
      <small>{lines.length > 0 ? `${lines.length} 行` : active ? '等待输出…' : '没有输出'}</small>
      {!open && last && <code className="ds-log-last" title={last}>{last.trim()}</code>}
    </button>
    {open && <>
      {truncated && <p className="ds-log-note">更早的日志已省略，这里只有最近的部分。</p>}
      <pre
        ref={scroller}
        className="ds-log-body"
        aria-label="训练与导出日志"
        tabIndex={0}
        onScroll={event => {
          const element = event.currentTarget
          stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24
        }}
      >{lines.length === 0 ? (active ? '等待输出…' : '没有输出') : lines.join('\n')}</pre>
    </>}
  </div>
}
