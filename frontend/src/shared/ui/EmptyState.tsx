import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

type Props = {
  icon: LucideIcon
  title: string
  description: string
  children?: ReactNode
}

export function EmptyState({ icon: Icon, title, description, children }: Props) {
  return (
    <div className="mg-empty">
      <span className="mg-empty-icon"><Icon size={29} strokeWidth={1.4} /></span>
      <h3>{title}</h3>
      <p>{description}</p>
      {children}
    </div>
  )
}
