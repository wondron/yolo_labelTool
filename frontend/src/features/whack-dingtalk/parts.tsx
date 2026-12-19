import { useId, type KeyboardEvent, type ReactNode } from 'react'
import { CircleCheck, LoaderCircle, TriangleAlert } from 'lucide-react'
import type { Tone } from './status'

/** 这一页几张卡片共用的小零件：状态点、开关、输入框、做完一件事后的那一行字。以后加新的卡片也用它们。 */

/** 带颜色点的一小段状态。 */
export function Pill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`dt-pill dt-tone-${tone}`}><i aria-hidden="true" />{children}</span>
}

/** 一行开关：左边是名字和说明，右边是开关；点整行都行。点了就生效，不用另外保存。 */
export function Toggle({ title, detail, checked, disabled = false, busy = false, onChange }: {
  title: string
  detail: ReactNode
  checked: boolean
  disabled?: boolean
  /** 正在存这一项。 */
  busy?: boolean
  onChange: (checked: boolean) => void
}) {
  const id = useId()
  return (
    <label className={`dt-toggle${disabled && !busy ? ' dt-toggle-off' : ''}`}>
      <span className="dt-toggle-text">
        <span id={`${id}-title`}>{title}</span>
        <small id={`${id}-detail`}>{detail}</small>
      </span>
      {busy && <LoaderCircle size={14} className="spin" aria-hidden="true" />}
      <span className="dt-switch">
        <input type="checkbox" role="switch" checked={checked} disabled={disabled} aria-labelledby={`${id}-title`}
          aria-describedby={`${id}-detail`} onChange={event => onChange(event.target.checked)} />
        <i aria-hidden="true" />
      </span>
    </label>
  )
}

/** 一个输入框：名字在上，下面一直有一句说明；填得不对时说明换成哪里不对。 */
export function Field({ id, label, value, placeholder, help, problem, edited, type = 'text', onChange, onEnter }: {
  id: string
  label: string
  value: string
  placeholder: string
  help: string
  /** 填得不对的原因；没有问题为 null。 */
  problem: string | null
  /** 改了还没保存。 */
  edited: boolean
  type?: 'text' | 'url'
  onChange: (value: string) => void
  onEnter: () => void
}) {
  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== 'Enter') return
    event.preventDefault()
    onEnter()
  }
  return (
    <div className={`dt-field${edited ? ' dt-field-edited' : ''}`}>
      <label htmlFor={id}>{label}{edited && <small>改了，还没保存</small>}</label>
      <input id={id} type={type} inputMode={type === 'url' ? 'url' : undefined} autoComplete="off" spellCheck={false}
        placeholder={placeholder} value={value} aria-invalid={problem !== null} aria-describedby={`${id}-help`}
        onChange={event => onChange(event.target.value)} onKeyDown={onKey} />
      <p className={`dt-help${problem !== null ? ' dt-bad' : ''}`} id={`${id}-help`}>{problem ?? help}</p>
    </div>
  )
}

/** 刚做的那件事怎么样了。 */
export interface Outcome {
  ok: boolean
  text: string
}

export function OutcomeLine({ outcome }: { outcome: Outcome | null }) {
  if (!outcome) return null
  return outcome.ok
    ? <p className="dt-outcome dt-outcome-ok" role="status"><CircleCheck size={14} aria-hidden="true" />{outcome.text}</p>
    : <p className="dt-outcome dt-outcome-bad" role="alert"><TriangleAlert size={14} aria-hidden="true" />{outcome.text}</p>
}
