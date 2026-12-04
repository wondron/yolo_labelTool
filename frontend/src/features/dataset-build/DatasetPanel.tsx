import { useState } from 'react'
import { ArrowRight, Info, Layers, LoaderCircle, PackageCheck, Tags } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import { EXPORT_COMMAND } from '../../entities/auto-label'
import { buildDataset, datasetWarnings, trainCommand, type DatasetSummary, type SplitMode } from '../../entities/dataset'
import { isTrainExportActive, stopTrainExport, withJob } from '../../entities/train-export'
import { errorMessage } from '../../shared/api'
import { Command, EmptyState } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import '../../components/management.css'
import './dataset-build.css'
import { TrainExportJobBanner } from './TrainExportJobBanner'
import { TrainExportPanel } from './TrainExportPanel'

const SPLITS: readonly { value: SplitMode; label: string; hint: string }[] = [
  { value: 'time', label: '按时间', hint: '每段视频靠后的部分做验证集。只有一两个视频时用这个。' },
  { value: 'video', label: '按视频', hint: '整段视频归训练集或验证集，最能反映对新视频的效果。视频多时推荐。' },
  { value: 'random', label: '随机', hint: '逐帧随机。相邻帧几乎一样，会让验证精度虚高，一般不建议。' },
]

function Result({ summary }: { summary: DatasetSummary }) {
  return <section className="mg-panel ds-result" aria-label="生成结果">
    <div className="mg-panel-heading"><h2>已生成</h2><span className="mg-toolbar-summary">训练集 {summary.train.images} 张 · 验证集 {summary.val.images} 张</span></div>
    {datasetWarnings(summary).map(warning => <p key={warning} className="mg-warning"><Info size={14} />{warning}</p>)}
    <div className="mg-table-scroll"><table className="mg-table">
      <thead><tr><th>内容</th><th className="mg-number">训练集</th><th className="mg-number">验证集</th></tr></thead>
      <tbody>
        <tr><td>图片</td><td className="mg-number">{summary.train.images}</td><td className="mg-number">{summary.val.images}</td></tr>
        <tr><td>其中无目标（负样本）</td><td className="mg-number">{summary.train.backgrounds}</td><td className="mg-number">{summary.val.backgrounds}</td></tr>
        {summary.classes.map(entry => <tr key={entry.id}><td><code>{entry.id}</code> {entry.name} 的框</td><td className="mg-number">{entry.train}</td><td className="mg-number">{entry.val}</td></tr>)}
      </tbody>
    </table></div>
  </section>
}

export function DatasetPanel({ onAnnotate, onAutoLabel }: { onAnnotate: () => void; onAutoLabel: () => void }) {
  const { videos, workspace, trainExport, setTrainExport, refreshTrainExport } = useWorkbench()
  const annotated = videos.filter(video => video.doneCount > 0)
  const unconfirmed = videos.reduce((sum, video) => sum + video.suggestedCount, 0)
  const [excluded, setExcluded] = useState<ReadonlySet<string>>(new Set())
  const [split, setSplit] = useState<SplitMode>('time')
  const [percent, setPercent] = useState(20)
  const [busy, setBusy] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<DatasetSummary | null>(null)

  const chosen = annotated.filter(video => !excluded.has(video.key))
  const images = chosen.reduce((sum, video) => sum + video.doneCount, 0)
  const all = chosen.length === annotated.length
  const training = isTrainExportActive(trainExport?.job)
  const canStartDataset = annotated.length > 0 || result !== null
  const showTrain = Boolean(workspace?.available)

  function toggle(key: string) {
    const next = new Set(excluded)
    if (!next.delete(key)) next.add(key)
    setExcluded(next)
  }

  async function build() {
    if (training) return
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      setResult(await buildDataset({ videoKeys: chosen.map(video => video.key), split, valRatio: percent / 100 }))
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function stop() {
    setStopping(true)
    setError(null)
    try {
      const job = await stopTrainExport()
      setTrainExport(current => withJob(current, job))
      await refreshTrainExport()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setStopping(false)
    }
  }

  const yamlFallback = !result && showTrain
    ? (trainExport?.defaults.defaultDataPath
      ?? (workspace?.path ? `${workspace.path.replace(/[\\/]$/, '')}\\data.yaml` : null))
    : null

  return <div className="mg-page">
    {error && <MessageBanner kind="error" onClose={() => setError(null)}>{error}</MessageBanner>}
    {trainExport?.job && <TrainExportJobBanner job={trainExport.job} busy={stopping} onStop={() => void stop()} />}
    <div className="mg-split">
      <div className="ds-main">
        <section className="mg-panel" aria-label="选择视频">
          <div className="mg-panel-heading"><h2>放进数据集的视频</h2>
            {annotated.length > 0 && <label className="mg-check-all"><input type="checkbox" checked={all}
              ref={element => { if (element) element.indeterminate = !all && chosen.length > 0 }}
              onChange={() => setExcluded(all ? new Set(annotated.map(video => video.key)) : new Set())}
              disabled={training} />全选</label>}
          </div>
          {unconfirmed > 0 && <p className="mg-warning"><Info size={14} /><span>还有 {unconfirmed} 帧自动标注没有确认，不会放进数据集。<button type="button" className="mg-text-button" onClick={onAutoLabel}>去确认</button></span></p>}
          {annotated.length === 0
            ? <EmptyState icon={Tags} title="还没有已标注的帧" description="先标注一些图片，再来生成数据集。标为「无目标」的图片会作为负样本。">
              <button type="button" className="mg-btn mg-secondary" onClick={onAnnotate}>去标注<ArrowRight size={16} /></button>
            </EmptyState>
            : <ul className="mg-checklist">{annotated.map(video => <li key={video.key}><label>
              <input type="checkbox" checked={!excluded.has(video.key)} disabled={training} onChange={() => toggle(video.key)} />
              <span title={video.name}>{video.name}</span>
              <small>已标 {video.doneCount} / {video.frameCount}</small>
            </label></li>)}</ul>}
        </section>
        {result && <Result summary={result} />}
        {!result && yamlFallback && <section className="mg-panel" aria-label="已有数据集">
          <div className="mg-panel-heading"><h2>已有数据集</h2></div>
          <p className="ds-hint">当前保存位置下的 <code>data.yaml</code>（若文件尚不存在，开始训练时会报错）：</p>
          <p className="mg-info" style={{ marginTop: 8 }}><code>{yamlFallback}</code></p>
        </section>}
        {showTrain && <TrainExportPanel
          yamlPath={result?.yamlPath ?? null}
          canStartDataset={canStartDataset}
          onAutoLabel={onAutoLabel}
        />}
        {result && <section className="mg-panel" aria-label="终端命令">
          <div className="mg-panel-heading"><h2>也可在终端运行</h2></div>
          <div className="ds-commands" style={{ borderTop: 0, paddingTop: 0 }}>
            <p>训练命令（需要装有 ultralytics 的环境）</p>
            <Command>{trainCommand(result.yamlPath)}</Command>
            <p>训练完把 best.pt 导出成 ONNX（best.pt 的位置训练结束时会显示），就能在「自动标注」里用它标新视频</p>
            <Command>{EXPORT_COMMAND}</Command>
          </div>
        </section>}
      </div>
      <aside>
        <section className="mg-panel mg-aside">
          <h2>划分方式</h2>
          <div className="segmented ds-split" role="group" aria-label="划分方式">{SPLITS.map(({ value, label }) => <button
            type="button" key={value} className={split === value ? 'selected' : ''} aria-pressed={split === value}
            disabled={training} onClick={() => setSplit(value)}
          >{label}</button>)}</div>
          <p>{SPLITS.find(entry => entry.value === split)!.hint}</p>
          <label className="mg-range">验证集占比<strong>{percent}%</strong>
            <input type="range" min={5} max={50} step={5} value={percent} disabled={training}
              onChange={event => setPercent(Number(event.target.value))} />
          </label>
          <button type="button" className="mg-btn mg-primary mg-full" disabled={busy || training || chosen.length === 0}
            onClick={() => void build()}>
            {busy ? <LoaderCircle size={16} className="spin" /> : <PackageCheck size={17} />}
            {busy ? '正在生成…' : training ? '训练或导出进行中…' : `生成数据集（${images} 张）`}
          </button>
          {training && <p className="ds-hint">正在训练或导出，无法生成数据集。</p>}
        </section>
        <div className="mg-info"><Layers size={14} /><p>不复制图片：在保存位置写入 <code>data.yaml</code>、<code>train.txt</code>、<code>val.txt</code>，整个目录就是 YOLO26 数据集，可以直接拷到别的机器训练。改了标注后重新生成即可。<br />{workspace?.path}</p></div>
      </aside>
    </div>
  </div>
}
