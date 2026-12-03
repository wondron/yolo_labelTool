import { useState } from 'react'
import { Check, Copy } from 'lucide-react'

/** A command for the terminal, with a button that copies it. */
export function Command({ children }: { children: string }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(children)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch { /* clipboard not allowed: the command can be selected by hand */ }
  }
  return <div className="mg-command">
    <code>{children}</code>
    <button type="button" className="mg-btn mg-secondary mg-small" onClick={() => void copy()}>{copied ? <Check size={14} /> : <Copy size={14} />}{copied ? '已复制' : '复制命令'}</button>
  </div>
}
