import { useCallback, useEffect, useState } from 'react'
import {
  Archive, CircleStop, Info, LoaderCircle, MonitorSmartphone, OctagonX, Pencil, Play, RotateCcw, Save, ScanSearch, Trash2, X,
} from 'lucide-react'
import {
  calibrateWhackHoles, getWhackHoles, holesForFrame, isWhackTapping, putWhackHoles, resetWhackHoles, statusTitle,
  whackPreviewUrl, type WhackCalibration, type WhackClip, type WhackHoles, type WhackHolesState, type WhackStatus,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { FlowRunStrip } from './FlowsSection'
import { HoleEditor } from './HoleEditor'
import { StreamImage } from './StreamImage'
import type { ShowBanner, WhackCommand } from './WhackPanel'

const CALIBRATE_SECONDS = 20
const RADIUS_RANGE = [0.02, 0.3] as const
/** A preview that failed to load is asked for again this much later, while still connected. */
const PREVIEW_RETRY_MS = 2000

function calibrationText(calibration: WhackCalibration): string {
  if (calibration.status === 'running') {
    return `正在收集地鼠位置：${calibration.elapsedS.toFixed(0)} / ${calibration.seconds.toFixed(0)} 秒，`
      + `已看到 ${calibration.samples} 次地鼠`
  }
  if (calibration.status === 'computing') return '正在计算洞位…'
  if (calibration.status === 'done') return `自动标定完成：找到 ${calibration.holes ?? 0} 个洞，已保存。`
  return `自动标定失败：${calibration.error ?? '请重试'}`
}

/** Why 保留数据 cannot be pressed now; undefined when it can. */
function keepBlocked(clip: WhackClip, connected: boolean, saveDirReady: boolean): string | undefined {
  if (!saveDirReady) return '还没有可用的保存位置：先在左下角「保存位置」选一个目录'
  if (clip.frames > 0) return undefined
  return connected ? '正在缓存画面…' : '连接设备后才会缓存最近的画面；已经保留过的不会再存一次'
}

/** Start / stop / emergency stop, 保留数据, the live preview with the holes, and setting the holes up. */
export function LiveSection({
  whack, stream, busy, estopping, keeping, saveDirReady, onStart, onStop, onEstop, onKeep, onStatus, onBanner,
}: {
  whack: WhackStatus | null
  /** Changes with each new connection. */
  stream: number
  busy: WhackCommand | null
  estopping: boolean
  /** 保留数据 is being saved. */
  keeping: boolean
  /** A save directory is in use: 保留数据 writes into it. */
  saveDirReady: boolean
  onStart: () => void
  onStop: () => void
  onEstop: () => void
  onKeep: () => void
  onStatus: (status: WhackStatus) => void
  onBanner: ShowBanner
}) {
  const [holes, setHoles] = useState<WhackHolesState | null>(null)
  const [draft, setDraft] = useState<WhackHoles | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const [seconds, setSeconds] = useState(CALIBRATE_SECONDS)
  const [broken, setBroken] = useState(false)
  const [attempt, setAttempt] = useState(0)

  const state = whack?.state ?? 'idle'
  const connected = state === 'connected'
  const tapping = isWhackTapping(whack)
  const frame = whack?.frame ?? null
  const calibration = whack?.calibration ?? null
  const calibrating = calibration?.status === 'running' || calibration?.status === 'computing'

  const loadHoles = useCallback(async (signal?: AbortSignal) => {
    try {
      setHoles(await getWhackHoles(signal))
    } catch (error) {
      if (!isAbort(error)) onBanner({ kind: 'error', text: errorMessage(error) })
    }
  }, [onBanner])

  // Again for each frame size (it decides whether the holes fit) and after each calibration
  const frameKey = frame ? `${frame.width}x${frame.height}` : ''
  const calibrated = calibration?.status === 'done' ? `${calibration.holes}-${calibration.elapsedS}` : null
  useEffect(() => {
    const controller = new AbortController()
    void loadHoles(controller.signal)
    return () => controller.abort()
  }, [loadHoles, frameKey, calibrated])

  // Editing ends when the picture to edit on goes away or tapping starts
  const editable = connected && frame !== null && !tapping && !calibrating
  useEffect(() => {
    if (!editable) { setDraft(null); setSelected(null) }
  }, [editable])

  useEffect(() => { setBroken(false) }, [stream])
  useEffect(() => {
    if (!broken || !connected) return
    const timer = window.setTimeout(() => { setBroken(false); setAttempt(value => value + 1) }, PREVIEW_RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [broken, connected])

  async function saveHoles() {
    if (!draft) return
    setSaving(true)
    try {
      setHoles(await putWhackHoles(draft))
      setDraft(null)
      setSelected(null)
      onBanner({ kind: 'success', text: `洞位已保存：${draft.points.length} 个洞。` })
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setSaving(false)
    }
  }

  async function resetHoles() {
    setSaving(true)
    try {
      setHoles(await resetWhackHoles())
      setDraft(null)
      setSelected(null)
      onBanner({ kind: 'success', text: '已恢复默认洞位。' })
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setSaving(false)
    }
  }

  async function calibrate() {
    try {
      onStatus(await calibrateWhackHoles(seconds))
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    }
  }

  const startTitle = !connected ? '先连接设备'
    : tapping ? '已经在点击'
      : calibrating ? '正在标定洞位，等它结束'
        : !frame ? '还没有收到画面'
          : whack?.holesMatch === false ? '洞位和当前画面的比例不同，先标定洞位'
            : draft ? '先保存或放弃正在编辑的洞位'
              : undefined
  const loop = whack?.loop ?? null
  const shownHoles = draft ?? holes?.holes ?? null
  const clip = whack?.clip ?? null
  const keepTitle = clip ? keepBlocked(clip, connected, saveDirReady) : undefined

  return (
    <section className="mg-panel wk-live">
      <div className="mg-panel-heading">
        <div>
          <h2>{whack ? statusTitle(whack) : '打地鼠'}</h2>
          {loop && connected && (
            <p className="wk-subtitle">
              检测 {loop.fps.toFixed(1)} 帧/秒 · 每帧 {loop.detectMs.toFixed(0)} ms · 已点 {loop.taps}
              {loop.tapErrors > 0 ? ` · 点击失败 ${loop.tapErrors}` : ''}
              {loop.pending > 0 ? ` · 等判定 ${loop.pending}` : ''}
            </p>
          )}
        </div>
        <div className="wk-controls">
          {!tapping ? (
            <button type="button" className="mg-btn mg-primary" disabled={startTitle !== undefined || busy !== null}
              title={startTitle} onClick={onStart}>
              {busy === 'start' ? <LoaderCircle size={15} className="wk-spin" /> : <Play size={15} />}开始点击
            </button>
          ) : (
            <button type="button" className="mg-btn mg-secondary" disabled={busy !== null} onClick={onStop}
              title="做完正在进行的那次点击后停止；还在场的地鼠记为不确定">
              {busy === 'stop' ? <LoaderCircle size={15} className="wk-spin" /> : <CircleStop size={15} />}停止
            </button>
          )}
          {clip && (
            <button type="button" className="mg-btn mg-secondary wk-keep" disabled={keepTitle !== undefined || keeping}
              title={keepTitle ?? `把最近 ${clip.seconds.toFixed(1)} 秒的原始画面（${clip.frames} 帧，不带框）存进保存位置，`
                + '在标注工作台里像导入的视频一样标注'}
              onClick={onKeep}>
              {keeping ? <LoaderCircle size={15} className="wk-spin" /> : <Archive size={15} />}保留数据
              {clip.frames > 0 && <small>{clip.seconds.toFixed(1)} 秒</small>}
            </button>
          )}
          <button type="button" className="mg-btn mg-danger wk-estop" disabled={estopping || state === 'idle'}
            title="立即抬起手指、停止点击并断开设备（点击中按 Esc 也可以）" onClick={onEstop}>
            {estopping ? <LoaderCircle size={15} className="wk-spin" /> : <OctagonX size={15} />}急停
            {tapping && <kbd>Esc</kbd>}
          </button>
        </div>
      </div>

      <div className="wk-panel-body">
        <div className="wk-preview">
          {connected ? (
            <div className="wk-preview-frame">
              {broken ? (
                <div className="wk-preview-placeholder">预览暂时连不上，马上重试…</div>
              ) : (
                <StreamImage
                  className="wk-preview-img"
                  src={whackPreviewUrl(`${stream}-${attempt}`)}
                  alt="设备实时画面：洞位、检测框和点击位置由后端画上"
                  onError={() => setBroken(true)}
                />
              )}
              {draft && !broken && (
                <HoleEditor holes={draft} selected={selected} onChange={setDraft} onSelect={setSelected} />
              )}
            </div>
          ) : (
            <div className="wk-preview-empty">
              {state === 'connecting' ? <LoaderCircle size={26} className="wk-spin" /> : <MonitorSmartphone size={26} />}
              <p>{state === 'connecting' ? '正在启动 scrcpy 并加载模型…' : '连接设备后，这里显示带检测框和洞位的实时画面。'}</p>
            </div>
          )}
        </div>

        {whack?.flow && connected && <FlowRunStrip run={whack.flow} onStatus={onStatus} onBanner={onBanner} />}
        {holes && frame && holes.matchesFrame === false && !draft && (
          <p className="wk-note wk-note-bad">
            洞位是在 {holes.holes.frameWidth}×{holes.holes.frameHeight} 的画面上标定的，现在的画面是 {frame.width}×{frame.height}，比例不同：
            请自动标定，或点「编辑洞位」调整后保存。
          </p>
        )}
        {calibration && <p className={`wk-note${calibration.status === 'failed' ? ' wk-note-bad' : ''}`}>{calibrationText(calibration)}</p>}

        <div className="wk-holes-bar">
          {draft ? (
            <>
              <label className="wk-radius">洞的大小
                <input type="range" min={RADIUS_RANGE[0]} max={RADIUS_RANGE[1]} step={0.005} value={draft.radius}
                  onChange={event => setDraft({ ...draft, radius: Number(event.target.value) })} />
                <strong>{(draft.radius * 100).toFixed(1)}%</strong>
              </label>
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={selected === null || draft.points.length <= 1}
                onClick={() => {
                  if (selected === null) return
                  setDraft({ ...draft, points: draft.points.filter((_, index) => index !== selected) })
                  setSelected(null)
                }}>
                <Trash2 size={14} />删除选中的洞
              </button>
              <span className="wk-spacer" />
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={saving}
                onClick={() => { setDraft(null); setSelected(null) }}>
                <X size={14} />放弃
              </button>
              <button type="button" className="mg-btn mg-small mg-primary" disabled={saving} onClick={() => void saveHoles()}>
                {saving ? <LoaderCircle size={14} className="wk-spin" /> : <Save size={14} />}保存洞位
              </button>
            </>
          ) : (
            <>
              <span className="wk-holes-summary">
                {shownHoles ? `${shownHoles.points.length} 个洞` : '洞位读取中'}
                {holes?.isDefault ? '（默认洞位）' : ''}
              </span>
              <span className="wk-spacer" />
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={!editable || !holes || saving}
                title={editable ? undefined : '连接设备、停止点击后才能编辑'}
                onClick={() => {
                  if (!holes || !frame) return
                  setDraft(holesForFrame(holes.holes, frame))
                  setSelected(null)
                }}>
                <Pencil size={14} />编辑洞位
              </button>
              <label className="wk-seconds" title="收集多少秒的地鼠位置">
                <input type="number" min={5} max={120} step={5} value={seconds}
                  onChange={event => setSeconds(Math.min(120, Math.max(5, Math.round(event.target.valueAsNumber) || CALIBRATE_SECONDS)))} />秒
              </label>
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={!editable || saving}
                title={editable ? '游戏进行中、地鼠在冒出来时用：收集期间不点击' : '连接设备、停止点击后才能标定'}
                onClick={() => void calibrate()}>
                {calibrating ? <LoaderCircle size={14} className="wk-spin" /> : <ScanSearch size={14} />}自动标定
              </button>
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={tapping || saving || holes?.isDefault !== false}
                onClick={() => void resetHoles()}>
                <RotateCcw size={14} />恢复默认
              </button>
            </>
          )}
        </div>
        {draft && (
          <div className="mg-info">
            <Info size={14} />
            <p>拖动圆圈把它放到地鼠站的位置（圆心是地鼠框的底边中点）；双击空白处加一个洞，洞号按加入顺序。保存后后端用新洞位，旧圆圈会跟着更新。</p>
          </div>
        )}
      </div>
    </section>
  )
}
