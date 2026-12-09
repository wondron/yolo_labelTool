import { Archive, CircleStop, LoaderCircle, OctagonX, Play } from 'lucide-react'
import { isWhackTapping, lowconfOfSession, statusTitle, type WhackClip, type WhackStatus } from '../../entities/whack'
import type { WhackCommand } from './WhackPanel'

/** Why 保留数据 cannot be pressed now; undefined when it can. */
function keepBlocked(clip: WhackClip, connected: boolean, saveDirReady: boolean): string | undefined {
  if (!saveDirReady) return '还没有可用的保存位置：先在左下角「保存位置」选一个目录'
  if (clip.frames > 0) return undefined
  return connected ? '正在缓存画面…' : '连接设备后才会缓存最近的画面；已经保留过的不会再存一次'
}

function isCalibrating(whack: WhackStatus | null): boolean {
  const status = whack?.calibration?.status
  return status === 'running' || status === 'computing'
}

/** Why tapping cannot start now; undefined when it can. */
function startBlocked(whack: WhackStatus | null, editingHoles: boolean): string | undefined {
  if (whack?.state !== 'connected') return '先连接设备'
  if (whack.session) return '已经在点击'
  if (isCalibrating(whack)) return '正在标定洞位，等它结束'
  if (!whack.frame) return '还没有收到画面'
  if (whack.holesMatch === false) return '洞位和当前画面的比例不同，先标定洞位'
  if (editingHoles) return '先保存或放弃正在编辑的洞位'
  return undefined
}

/** The lamp before the title: off, busy (connecting, calibrating), connected, tapping, or broken. */
function lamp(whack: WhackStatus | null): 'off' | 'busy' | 'on' | 'live' | 'bad' {
  if (!whack || whack.state === 'idle') return 'off'
  if (whack.state === 'error') return 'bad'
  if (whack.state === 'connecting' || isCalibrating(whack)) return 'busy'
  return whack.session ? 'live' : 'on'
}

/** Under the title: what to do next while there is no device, else how the loop is doing. */
function statusNote(whack: WhackStatus): string | null {
  if (whack.state === 'idle') return '在「设备」里选一台设备并连接：连上后只检测，不点击'
  if (whack.state === 'connecting') return '正在启动 scrcpy 并加载模型，通常要几秒'
  if (whack.state === 'error') return '在「设备」里重新连接'
  const loop = whack.loop
  if (!loop) return null
  const kept = lowconfOfSession(whack)
  return `检测 ${loop.fps.toFixed(1)} 帧/秒 · 每帧 ${loop.detectMs.toFixed(0)} ms · 已点 ${loop.taps}`
    + (loop.tapErrors > 0 ? ` · 点击失败 ${loop.tapErrors}` : '')
    + (loop.pending > 0 ? ` · 等判定 ${loop.pending}` : '')
    + (kept && (kept.saved > 0 || kept.dropped > 0)
      ? ` · 低置信度截图 ${kept.saved} 张${kept.full ? '（存满了）' : ''}${kept.dropped > 0 ? `，没存成 ${kept.dropped}` : ''}`
      : '')
}

/**
 * What the loop is doing, and start / stop / 保留数据 / emergency stop. It stays at the top of the page while
 * the page scrolls: the way out is always at hand.
 */
export function ControlBar({
  whack, busy, estopping, keeping, saveDirReady, editingHoles, onStart, onStop, onEstop, onKeep,
}: {
  whack: WhackStatus | null
  busy: WhackCommand | null
  estopping: boolean
  /** 保留数据 is being saved. */
  keeping: boolean
  /** A save directory is in use: 保留数据 writes into it. */
  saveDirReady: boolean
  /** The holes are being moved on the picture: tapping waits for them to be saved or dropped. */
  editingHoles: boolean
  onStart: () => void
  onStop: () => void
  onEstop: () => void
  onKeep: () => void
}) {
  const state = whack?.state ?? 'idle'
  const connected = state === 'connected'
  const tapping = isWhackTapping(whack)
  const startTitle = startBlocked(whack, editingHoles)
  // Said next to the title when a press on 开始点击 would do nothing and the title does not say why
  const waitingFor = connected && !tapping && !isCalibrating(whack) ? startTitle : undefined
  const note = whack ? statusNote(whack) : null
  const clip = whack?.clip ?? null
  const keepTitle = clip ? keepBlocked(clip, connected, saveDirReady) : undefined

  return (
    <div className="wk-bar">
      <div className="wk-bar-status">
        <span className={`wk-lamp wk-lamp-${lamp(whack)}`} aria-hidden="true" />
        <div>
          <h2>{whack ? statusTitle(whack) : '打地鼠'}</h2>
          {(note || waitingFor) && (
            <p className="wk-subtitle">
              {note}
              {waitingFor && <span className="wk-bar-wait">{waitingFor}</span>}
            </p>
          )}
        </div>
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
  )
}
