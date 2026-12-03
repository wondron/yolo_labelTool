import { X } from 'lucide-react'
import type { ClassMap } from '../../entities/auto-label'
import { classColor, type LabelClass } from '../../entities/label-class'
import { namesFor, withName } from './classMap'

function NameSelect({ label, placeholder, names, disabled, onPick }: {
  label: string
  placeholder: string
  names: readonly string[]
  disabled?: boolean
  onPick: (name: string) => void
}) {
  return <select className="al-select" aria-label={label} value="" disabled={disabled || names.length === 0} onChange={event => onPick(event.target.value)}>
    <option value="" disabled>{placeholder}</option>
    {names.map(name => <option key={name} value={name}>{name}</option>)}
  </select>
}

/** Which of the model's classes become which class here. */
export function ClassMapTable({ modelClasses, classes, map, busy, onChange, onAddClass }: {
  modelClasses: readonly string[]
  classes: readonly LabelClass[]
  map: ClassMap
  busy: boolean
  onChange: (map: ClassMap) => void
  /** Make a new class with this name of the model's. */
  onAddClass: (name: string) => void
}) {
  const free = modelClasses.filter(name => !map.has(name))
  return <section className="mg-panel" aria-label="类别对应">
    <div className="mg-panel-heading"><h2>类别对应</h2><span className="mg-toolbar-summary">没有选的模型类别不标</span></div>
    {classes.length > 0 && <div className="mg-table-scroll"><table className="mg-table">
      <thead><tr><th>标成</th><th>模型里的类别</th></tr></thead>
      <tbody>{classes.map(entry => <tr key={entry.id}>
        <td><span className="al-class"><span className="mg-swatch" style={{ background: classColor(entry.id) }} />{entry.name}</span></td>
        <td><span className="al-names">
          {namesFor(map, modelClasses, entry.id).map(name => <span key={name} className="al-name">{name}
            <button type="button" className="icon-button" aria-label={`不再把模型的 ${name} 标成${entry.name}`} title="去掉" onClick={() => onChange(withName(map, name, null))}><X size={13} /></button>
          </span>)}
          <NameSelect label={`模型的哪些类别标成${entry.name}`} placeholder="选择…" names={free} onPick={name => onChange(withName(map, name, entry.id))} />
        </span></td>
      </tr>)}</tbody>
    </table></div>}
    <div className="al-add">
      {classes.length === 0 ? '还没有类别。从模型里选一个加进来：' : '要标的目标不在上面？从模型里加一个类别：'}
      <NameSelect label="把模型的类别加为新类别" placeholder="选择…" names={free} disabled={busy} onPick={onAddClass} />
    </div>
  </section>
}
