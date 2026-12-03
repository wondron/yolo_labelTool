import { useEffect, useState, type FormEvent } from 'react'
import { Check, Info, LoaderCircle, Pencil, Plus, Tags, Trash2, X } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import { addClass, classColor, deleteClass, getClassUsage, renameClass, type LabelClass } from '../../entities/label-class'
import { errorMessage, isAbort } from '../../shared/api'
import { EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import '../../components/management.css'
import './class-config.css'

export function ClassConfigPanel() {
  const { classes, loaded, workspace, setClasses, refreshAutoLabel } = useWorkbench()
  const [name, setName] = useState('')
  const [editing, setEditing] = useState<LabelClass | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [usage, setUsage] = useState<ReadonlyMap<number, number> | null>(null)
  const path = workspace?.path

  // Counted when the page opens: it reads every label file
  useEffect(() => {
    const controller = new AbortController()
    setUsage(null)
    getClassUsage(controller.signal).then(setUsage).catch(cause => { if (!isAbort(cause)) setError(errorMessage(cause)) })
    return () => controller.abort()
  }, [path])

  async function run(change: () => Promise<readonly LabelClass[]>): Promise<boolean> {
    if (busy) return false
    setBusy(true)
    setError(null)
    try {
      setClasses(await change())
      return true
    } catch (cause) {
      setError(errorMessage(cause))
      return false
    } finally {
      setBusy(false)
    }
  }

  async function add(event: FormEvent) {
    event.preventDefault()
    if (name.trim() && await run(() => addClass(name.trim()))) setName('')
  }

  async function rename(event: FormEvent) {
    event.preventDefault()
    if (!editing?.name.trim()) return
    if (await run(() => renameClass(editing.id, editing.name.trim()))) setEditing(null)
  }

  async function remove(id: number) {
    if (await run(() => deleteClass(id))) await refreshAutoLabel() // it no longer offers what was chosen for this class
  }

  return <div className="mg-page">
    <form className="mg-page-toolbar" onSubmit={event => void add(event)}>
      <label className="mg-search"><Tags size={17} /><input aria-label="新类别名称" placeholder="输入类别名称，如：锅" maxLength={64} value={name} onChange={event => setName(event.target.value)} /></label>
      <button type="submit" className="mg-btn mg-primary" disabled={!name.trim() || busy}><Plus size={17} />添加类别</button>
      <span className="mg-toolbar-summary">{classes.length} 个类别</span>
    </form>
    {error && <MessageBanner kind="error" onClose={() => setError(null)}>{error}</MessageBanner>}
    <section className="mg-panel" aria-label="类别列表">
      {!loaded && <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取类别…</h3></div>}
      {loaded && classes.length === 0 && <EmptyState icon={Tags} title="还没有类别" description="类别是要让 YOLO26 识别的目标，例如：锅、铲子、手。添加后就可以画框了。" />}
      {classes.length > 0 && <div className="mg-table-scroll"><table className="mg-table cc-table">
        <thead><tr><th>编号</th><th>名称</th><th className="mg-number">标注框</th><th>操作</th></tr></thead>
        <tbody>{classes.map(entry => {
          const boxes = usage?.get(entry.id) ?? 0
          const last = entry.id === classes.length - 1
          const blocked = !last ? '只能删除最后一个类别：删掉中间的会让后面的编号错位，可以改名代替' : boxes > 0 ? `还有 ${boxes} 个标注框在用` : null
          return <tr key={entry.id}>
            <td><code>{entry.id}</code></td>
            <td>{editing?.id === entry.id
              ? <form className="cc-rename" onSubmit={event => void rename(event)}>
                <input autoFocus aria-label={`「${entry.name}」的新名称`} maxLength={64} value={editing.name}
                  onChange={event => setEditing({ ...editing, name: event.target.value })}
                  onKeyDown={event => { if (event.key === 'Escape') setEditing(null) }} />
                <button type="submit" className="icon-button" aria-label="保存名称" disabled={busy || !editing.name.trim()}><Check size={16} /></button>
                <button type="button" className="icon-button" aria-label="取消改名" onClick={() => setEditing(null)}><X size={16} /></button>
              </form>
              : <span className="cc-name"><span className="mg-swatch" style={{ background: classColor(entry.id) }} />{entry.name}</span>}</td>
            <td className="mg-number">{usage ? boxes : '…'}</td>
            <td><span className="cc-actions">
              <button type="button" className="icon-button" aria-label={`改名 ${entry.name}`} title="改名" disabled={busy} onClick={() => setEditing(entry)}><Pencil size={15} /></button>
              <button type="button" className="icon-button" aria-label={`删除 ${entry.name}`} title={blocked ?? '删除'} disabled={busy || !usage || blocked !== null} onClick={() => void remove(entry.id)}><Trash2 size={15} /></button>
            </span></td>
          </tr>
        })}</tbody>
      </table></div>}
    </section>
    <div className="mg-info"><Info size={14} /><p>类别保存在 <code>classes.txt</code>，行号就是 YOLO 的类别编号。标注文件里存的是编号，所以改名会立即对所有标注生效，而顺序不能变。</p></div>
  </div>
}
