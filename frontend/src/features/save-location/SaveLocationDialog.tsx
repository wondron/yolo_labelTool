import { useState, type FormEvent } from 'react'
import { Check, LoaderCircle } from 'lucide-react'
import { Dialog } from '../../components/Dialog'
import { chooseWorkspace, type Workspace } from '../../entities/workspace'
import { errorMessage } from '../../shared/api'
import '../../components/management.css'

/** Where frames, labels and the dataset files are saved. */
export function SaveLocationDialog({ workspace, onChosen, onClose }: {
  workspace: Workspace
  onChosen: (workspace: Workspace) => void
  onClose: () => void
}) {
  const [path, setPath] = useState(workspace.path)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(workspace.problem)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!path.trim()) return
    setBusy(true)
    setError(null)
    try {
      onChosen(await chooseWorkspace(path))
      onClose()
    } catch (cause) {
      setError(errorMessage(cause))
      setBusy(false)
    }
  }

  return <Dialog title="保存位置" dismissDisabled={busy} onClose={onClose}>
    <form className="dialog-content" onSubmit={event => void submit(event)}>
      <p>抽出的图片、标注和数据集文件都保存在这个目录，没有数据库。目录不存在会自动新建。</p>
      <label className="mg-field">完整路径
        <input data-dialog-initial-focus spellCheck={false} autoComplete="off" placeholder="例如 D:\datasets\kitchen" value={path}
          aria-invalid={error !== null} onChange={event => setPath(event.target.value)} />
        <small>可以在资源管理器的地址栏里复制路径，粘贴到这里。换位置不会移动或删除原来的内容，切回去还在。</small>
      </label>
      {error && <p className="mg-field-error" role="alert">{error}</p>}
      <div className="dialog-actions">
        <button type="button" className="mg-btn mg-secondary" disabled={busy} onClick={onClose}>取消</button>
        <button type="submit" className="mg-btn mg-primary" disabled={busy || !path.trim()}>{busy ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}使用这个位置</button>
      </div>
    </form>
  </Dialog>
}
