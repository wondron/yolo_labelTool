import type { ReactNode } from 'react'
import { CheckCircle2, X, XCircle } from 'lucide-react'

export function MessageBanner({ kind, children, onClose }: {
  kind: 'error' | 'success'
  children: ReactNode
  onClose?: () => void
}) {
  return <div className={`message-banner message-${kind}`} role={kind === 'error' ? 'alert' : 'status'}>
    {kind === 'error' ? <XCircle size={18} /> : <CheckCircle2 size={18} />}
    <span>{children}</span>
    {onClose && <button type="button" className="icon-button" aria-label="关闭提示" onClick={onClose}><X size={16} /></button>}
  </div>
}
