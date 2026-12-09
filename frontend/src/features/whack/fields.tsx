import { useState } from 'react'
import { X } from 'lucide-react'
import { CONFIDENCE_RANGE, parseSeconds, secondsText, type WhackClass } from '../../entities/whack'
import { classColor } from '../../entities/label-class'
import { fraction } from './flowEdit'

/** 照打字的样子显示的数字：离开输入框之前，打的是什么就显示什么；只有打的数有效时值才跟着变。 */
export function NumberField({ value, format, parse, onChange, label, min, max, step, className }: {
  value: number
  format: (value: number) => string
  parse: (text: string) => number | null
  onChange: (value: number) => void
  label: string
  min?: number
  max?: number
  step?: number
  className?: string
}) {
  const [text, setText] = useState<string | null>(null)
  return (
    <input
      type="number"
      inputMode="decimal"
      className={className}
      aria-label={label}
      title={label}
      min={min}
      max={max}
      step={step}
      value={text ?? format(value)}
      aria-invalid={text !== null && parse(text) === null}
      onChange={event => {
        setText(event.target.value)
        const parsed = parse(event.target.value)
        if (parsed !== null) onChange(parsed)
      }}
      onBlur={() => setText(null)}
    />
  )
}

export function SecondsField({ ms, range, onChange, label }: {
  ms: number
  range: readonly [number, number]
  onChange: (ms: number) => void
  label: string
}) {
  return (
    <NumberField value={ms} format={secondsText} parse={text => parseSeconds(text, range)} onChange={onChange}
      label={`${label}（${secondsText(range[0])}–${secondsText(range[1])} 秒）`} min={range[0] / 1000}
      max={range[1] / 1000} step={0.1} className="wk-fnum" />
  )
}

function percentText(value: number): string {
  return String(Math.round(value * 1000) / 10)
}

function parsePercent(text: string): number | null {
  const number = Number(text.trim())
  return text.trim() !== '' && Number.isFinite(number) && number >= 0 && number <= 100 ? fraction(number / 100) : null
}

export function PercentField({ value, onChange, label }: { value: number; onChange: (value: number) => void; label: string }) {
  return (
    <NumberField value={value} format={percentText} parse={parsePercent} onChange={onChange} label={`${label}（%）`}
      min={0} max={100} step={0.5} className="wk-fnum wk-fnum-short" />
  )
}

function parseConfidence(text: string): number | null {
  const number = Number(text.trim())
  return text.trim() !== '' && Number.isFinite(number) && number >= CONFIDENCE_RANGE[0] && number <= CONFIDENCE_RANGE[1]
    ? Math.round(number * 100) / 100 : null
}

export function ConfidenceField({ value, onChange }: { value: number; onChange: (value: number) => void }) {
  return (
    <NumberField label={`置信度下限（${CONFIDENCE_RANGE[0]}–${CONFIDENCE_RANGE[1]}）`} value={value}
      format={confidence => confidence.toFixed(2)} parse={parseConfidence} onChange={onChange}
      min={CONFIDENCE_RANGE[0]} max={CONFIDENCE_RANGE[1]} step={0.05} className="wk-fnum wk-fnum-short" />
  )
}

/** 0 到 max 的整数（比如金币数）。 */
export function WholeField({ value, max, onChange, label }: {
  value: number
  max: number
  onChange: (value: number) => void
  label: string
}) {
  const parse = (text: string) => {
    const number = Number(text.trim())
    return text.trim() !== '' && Number.isInteger(number) && number >= 0 && number <= max ? number : null
  }
  return (
    <NumberField value={value} format={String} parse={parse} onChange={onChange} label={label} min={0} max={max}
      step={1} className="wk-fnum wk-fnum-long" />
  )
}

/** 可选的类别，一个一个的小块；选了但模型里没有的名字留着，直到被去掉。 */
export function ClassPicker({ classes, chosen, onChange, label }: {
  classes: readonly WhackClass[]
  chosen: readonly string[]
  onChange: (names: string[]) => void
  label: string
}) {
  const known = new Set(classes.map(entry => entry.name))
  const missing = chosen.filter(name => !known.has(name))
  return (
    <div className="wk-chips" role="group" aria-label={label}>
      {classes.map(entry => {
        const on = chosen.includes(entry.name)
        return (
          <button key={entry.id} type="button" className={`wk-chip${on ? ' wk-chip-on' : ''}`} aria-pressed={on}
            onClick={() => onChange(on ? chosen.filter(name => name !== entry.name) : [...chosen, entry.name])}>
            <span className="mg-swatch" style={{ background: classColor(entry.id) }} aria-hidden="true" />
            {entry.name}
          </button>
        )
      })}
      {missing.map(name => (
        <button key={name} type="button" className="wk-chip wk-chip-on wk-chip-missing" aria-pressed="true"
          title="现在的模型里没有这个类别，点一下去掉" onClick={() => onChange(chosen.filter(entry => entry !== name))}>
          {name}<X size={12} />
        </button>
      ))}
      {classes.length === 0 && missing.length === 0 && (
        <span className="wk-muted">读不到模型的类别：确认默认模型存在，或先连接设备。</span>
      )}
    </div>
  )
}
