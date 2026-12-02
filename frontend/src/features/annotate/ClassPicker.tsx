import { useState, type FormEvent } from 'react'
import { Plus } from 'lucide-react'
import { addClass, classColor, type LabelClass } from '../../entities/label-class'
import { errorMessage } from '../../shared/api'
import type { EditorBox } from './editor'

/** Which class new boxes get; with a box selected, choosing a class changes that box. */
export function ClassPicker({ classes, activeId, boxes, onPick, onClasses }: {
  classes: readonly LabelClass[]
  activeId: number | null
  boxes: readonly EditorBox[]
  onPick: (id: number) => void
  /** The list after a class was added here; the new one is the last. */
  onClasses: (classes: readonly LabelClass[]) => void
}) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function add(event: FormEvent) {
    event.preventDefault()
    if (!name.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      onClasses(await addClass(name.trim()))
      setName('')
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  return <section className="an-section" aria-label="类别">
    <h2>类别</h2>
    <ul className="an-classes">{classes.map(({ id, name: label }) => {
      const count = boxes.filter(box => box.classId === id).length
      return <li key={id}><button type="button" className="an-class" aria-pressed={id === activeId} onClick={() => onPick(id)}>
        <span className="mg-swatch" style={{ background: classColor(id) }} />
        <span className="an-class-name" title={label}>{label}</span>
        {count > 0 && <small aria-label={`本帧 ${count} 个`}>{count}</small>}
        {id < 9 && <kbd>{id + 1}</kbd>}
      </button></li>
    })}</ul>
    {classes.length === 0 && <p className="an-note">还没有类别，先添加一个再画框。</p>}
    <form className="an-add-class" onSubmit={event => void add(event)}>
      <input aria-label="新类别名称" placeholder="新类别名称" maxLength={64} value={name} onChange={event => setName(event.target.value)} />
      <button type="submit" className="mg-btn mg-secondary mg-small" disabled={!name.trim() || busy}><Plus size={14} />添加</button>
    </form>
    {error && <p className="mg-field-error" role="alert">{error}</p>}
  </section>
}
