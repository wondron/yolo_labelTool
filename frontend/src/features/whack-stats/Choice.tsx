/** 一排按钮选一个，前面写着它选的是什么。 */
export function Choice<T extends string>({ id, label, options, labels, value, onChange }: {
  id: string
  label: string
  options: readonly T[]
  labels: Record<T, string>
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div className="ws-control">
      <span className="ws-control-label" id={id}>{label}</span>
      <div className="segmented ws-seg" role="group" aria-labelledby={id}>
        {options.map(option => (
          <button key={option} type="button" className={value === option ? 'selected' : undefined}
            aria-pressed={value === option} onClick={() => onChange(option)}>{labels[option]}</button>
        ))}
      </div>
    </div>
  )
}
