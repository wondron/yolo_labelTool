import { useCallback, useEffect, useState } from 'react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  connectWhack, disconnectWhack, estopWhack, getWhackStats, isWhackTapping, lowconfOfSession, saveWhackClip,
  startWhack, stopWhack, type WhackStatus,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { useWorkbench } from '../workbench'
import { BannerLine, useBanner } from './banner'
import { ControlBar } from './ControlBar'
import { DeviceSection } from './DeviceSection'
import { useFlowBook } from './flowBook'
import { FlowRunStrip } from './FlowRuns'
import { LiveSection } from './LiveSection'
import { SettingsSection } from './SettingsSection'
import { SlotsSection, type Forecasts } from './SlotsSection'
import { TriggersSection } from './TriggersSection'
import './whack.css'

/** While tapping, what each type takes is read again this often: the records grow. */
const FORECAST_REFRESH_MS = 60_000

export type WhackCommand = 'connect' | 'disconnect' | 'start' | 'stop'

export interface Banner {
  kind: 'error' | 'success'
  text: string
  /** A button after the text, e.g. to go and annotate what was just kept. */
  action?: { label: string; run: () => void }
}

export type ShowBanner = (banner: Banner | null) => void

/**
 * The whack-a-mole loop on a device. The main column: what it is doing with start / stop / emergency stop (kept
 * in view while the page scrolls), the picture, every hole, the automatic flows. Beside it, kept in view as
 * well: the device and the parameters.
 * 画面上和画面下面有动作的快捷按钮（点一下就执行）；动作和触发条件本身在「打地鼠动作」页设置。
 */
export function WhackPanel({ onStats, onBalance, onAnnotate, onActions }: {
  onStats: () => void
  /** 去「打地鼠统计」页看余额曲线 */
  onBalance: () => void
  /** Opens a video in the annotation workbench. */
  onAnnotate: (videoKey: string) => void
  /** 去「打地鼠动作」页 */
  onActions: () => void
}) {
  const { whack, workspace, refreshWhack, refreshVideos, setWhack } = useWorkbench()
  const [banner, setBanner] = useBanner()
  // 动作和触发条件：画面上的快捷按钮和下面的自动执行都用
  const actions = useFlowBook(setBanner)
  const [busy, setBusy] = useState<WhackCommand | null>(null)
  const [estopping, setEstopping] = useState(false)
  const [keeping, setKeeping] = useState(false)
  const [editingHoles, setEditingHoles] = useState(false)
  // A new MJPEG address per connection, so the browser never keeps showing a stream that has ended
  const [stream, setStream] = useState(0)
  const connected = whack?.state === 'connected'
  useEffect(() => { if (connected) setStream(Date.now()) }, [connected])

  // Another tab may have connected or started meanwhile
  useEffect(() => { void refreshWhack() }, [refreshWhack])

  // 低置信度截图 went into a new video of the save directory: the lists of videos show it
  const lowconfVideo = whack?.lowconf?.videoKey ?? null
  useEffect(() => { if (lowconfVideo) void refreshVideos() }, [lowconfVideo, refreshVideos])
  const lowconfError = whack ? lowconfOfSession(whack)?.error ?? null : null

  const command = useCallback(async (name: WhackCommand, call: () => Promise<WhackStatus>) => {
    setBusy(name)
    setBanner(null)
    try {
      setWhack(await call())
    } catch (error) {
      if (!isAbort(error)) setBanner({ kind: 'error', text: errorMessage(error) })
      void refreshWhack()
    } finally {
      setBusy(null)
    }
  }, [refreshWhack, setBanner, setWhack])

  // Never waits for another command: it is the way out of all of them
  const estop = useCallback(async () => {
    setEstopping(true)
    try {
      setWhack(await estopWhack())
    } catch (error) {
      setBanner({ kind: 'error', text: errorMessage(error) })
      void refreshWhack()
    } finally {
      setEstopping(false)
    }
  }, [refreshWhack, setBanner, setWhack])

  // 保留数据: also while tapping, and after disconnecting (what was on the screen before)
  const keep = useCallback(async () => {
    setKeeping(true)
    setBanner(null)
    try {
      const kept = await saveWhackClip()
      setBanner({
        kind: 'success',
        text: `已保留 ${kept.frames} 帧（${kept.seconds.toFixed(1)} 秒），在标注工作台里是视频「${kept.videoName}」。`,
        action: { label: '去标注', run: () => onAnnotate(kept.videoKey) },
      })
      void refreshVideos()
    } catch (error) {
      if (!isAbort(error)) setBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setKeeping(false)
      void refreshWhack() // what is left in memory
    }
  }, [onAnnotate, refreshVideos, refreshWhack, setBanner])

  const tapping = isWhackTapping(whack)

  // What each type takes, for the board: from every record, our own kills only (被抢 has others' taps in it)
  const [forecasts, setForecasts] = useState<Forecasts>(() => new Map())
  useEffect(() => {
    const controller = new AbortController()
    const read = () => {
      getWhackStats({ sessionId: null, effect: 'kill_self' }, controller.signal)
        .then(stats => setForecasts(new Map(
          stats.classes.flatMap(entry => entry.forecast ? [[entry.className, entry.forecast] as const] : []),
        )))
        .catch(() => { /* The board works without them: it just shows the taps so far */ })
    }
    read()
    const timer = tapping ? window.setInterval(read, FORECAST_REFRESH_MS) : null
    return () => {
      if (timer !== null) window.clearInterval(timer)
      controller.abort()
    }
  }, [tapping])

  useEffect(() => {
    if (!tapping) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.repeat) return
      event.preventDefault()
      void estop()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [tapping, estop])

  return (
    <div className="mg-page wk-page">
      <div className="mg-split wk-split">
        <div className="wk-main">
          {/* Stays at the top while the page scrolls: stopping, and what was just said, are never out of view */}
          <div className="wk-dock">
            <ControlBar
              whack={whack}
              busy={busy}
              estopping={estopping}
              keeping={keeping}
              saveDirReady={workspace?.available === true}
              editingHoles={editingHoles}
              onStart={() => void command('start', startWhack)}
              onStop={() => void command('stop', stopWhack)}
              onEstop={() => void estop()}
              onKeep={() => void keep()}
            />
            {whack?.flow && <FlowRunStrip run={whack.flow} onStatus={setWhack} onBanner={setBanner} />}
            {banner && <BannerLine banner={banner} onClose={() => setBanner(null)} />}
            {whack?.state === 'error' && whack.error && <MessageBanner kind="error">{whack.error}</MessageBanner>}
            {whack?.notice && whack.state !== 'error' && <MessageBanner kind="success">{whack.notice}</MessageBanner>}
            {whack?.storeError && <MessageBanner kind="error">点击记录写入失败：{whack.storeError}</MessageBanner>}
            {lowconfError && <MessageBanner kind="error">低置信度截图没存成：{lowconfError}</MessageBanner>}
          </div>
          <LiveSection whack={whack} stream={stream} flows={actions.book?.flows ?? null} onEditing={setEditingHoles}
            onActions={onActions} onStatus={setWhack} onBanner={setBanner} />
          <SlotsSection whack={whack} forecasts={forecasts} onStats={onStats} onBalance={onBalance} />
          <TriggersSection whack={whack} {...actions} onActions={onActions} />
        </div>
        <aside className="wk-side" aria-label="设备和参数">
          <DeviceSection
            whack={whack}
            busy={busy}
            onConnect={(serial, modelPath) => void command('connect', () => connectWhack(serial, modelPath))}
            onDisconnect={() => void command('disconnect', disconnectWhack)}
            onBanner={setBanner}
          />
          <SettingsSection model={whack?.model?.name ?? ''} />
        </aside>
      </div>
    </div>
  )
}
