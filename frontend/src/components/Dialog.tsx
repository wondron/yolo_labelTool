import { useEffect, useId, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'

export function Dialog({
  title, children, onClose, wide = false, dismissDisabled = false,
}: {
  title: string
  children: ReactNode
  onClose: () => void
  wide?: boolean
  /** Keeps the dialog open while a submit is in flight. */
  dismissDisabled?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const element = ref.current!
    element.showModal()
    element.querySelector<HTMLElement>('[data-dialog-initial-focus]')?.focus()
    return () => {
      if (element.open) element.close()
    }
  }, [])
  return <dialog
    ref={ref}
    className={`dialog ${wide ? 'dialog-wide' : ''}`}
    onCancel={event => {
      event.preventDefault() // React removes the dialog; letting the browser close it too would double the event
      if (!dismissDisabled) onClose()
    }}
    onClick={event => { if (event.target === event.currentTarget && !dismissDisabled) onClose() }}
    aria-labelledby={titleId}
  >
    <div className="dialog-heading"><h2 id={titleId}>{title}</h2><button type="button" className="icon-button" onClick={onClose} disabled={dismissDisabled} aria-label="关闭弹窗"><X size={20} /></button></div>
    <div className="dialog-body">{children}</div>
  </dialog>
}
