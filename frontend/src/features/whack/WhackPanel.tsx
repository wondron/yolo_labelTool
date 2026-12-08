import { useCallback, useEffect, useState } from 'react'
import { Ban, Crosshair, Hammer, Hourglass, Swords } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  connectWhack, disconnectWhack, estopWhack, getWhackStats, isWhackTapping, percent, saveWhackClip, startWhack,
  stopWhack, type WhackSession, type WhackStatus,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { formatDuration } from '../../shared/lib'
import { Metric } from '../../shared/ui'
import { useWorkbench } from '../workbench'
import { DeviceSection } from './DeviceSection'
import { FlowsSection } from './FlowsSection'
import { LiveSection } from './LiveSection'
import { SettingsSection } from './SettingsSection'
import { SlotsSection, type Forecasts } from './SlotsSection'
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

function SessionMetrics({ session, last }: { session: WhackSession | null; last: WhackSession | null }) {
  const shown = session ?? last
  const what = session ? '本次' : last ? '上一次' : '还没有开始'
  // The ones a result is known of: the uncertain ones say nothing about how well it went
  const decided = shown ? shown.killed + shown.stolen + shown.escaped : 0
  // All the taps over the kills: what one kill cost, the taps that knocked nothing out included
  const perKill = shown && shown.killed > 0 ? ` · 每只花 ${(shown.taps / shown.killed).toFixed(1)} 下` : ''
  return <div className="mg-metrics wk-metrics">
    <Metric label="已点" value={shown ? String(shown.taps) : '—'} icon={Crosshair}
      detail={shown ? `${what} · 用时 ${formatDuration(shown.elapsedS)}` : what} />
    <Metric label="打掉" value={shown ? String(shown.killed) : '—'} icon={Hammer}
      detail={!shown ? '小怪打掉；大怪等到奖励'
        : decided > 0 ? `打掉率 ${percent(shown.killed / decided)}${perKill}` : `${what}还没有判定的`} />
    <Metric label="被抢" value={shown ? String(shown.stolen) : '—'} icon={Swords}
      detail="小怪被抢；大怪没等到奖励" />
    <Metric label="超时" value={shown ? String(shown.escaped) : '—'} icon={Hourglass}
      detail="没被打掉就不见了" />
    <Metric label="不确定" value={shown ? String(shown.uncertain) : '—'} icon={Ban}
      detail="判断不了，不计入统计" />
  </div>
}

export function WhackPanel({ onStats, onAnnotate }: {
  onStats: () => void
  /** Opens a video in the annotation workbench. */
  onAnnotate: (videoKey: string) => void
}) {
  const { whack, workspace, refreshWhack, refreshVideos, setWhack } = useWorkbench()
  const [banner, setBanner] = useState<Banner | null>(null)
  const [busy, setBusy] = useState<WhackCommand | null>(null)
  const [estopping, setEstopping] = useState(false)
  const [keeping, setKeeping] = useState(false)
  // A new MJPEG address per connection, so the browser never keeps showing a stream that has ended
  const [stream, setStream] = useState(0)
  const connected = whack?.state === 'connected'
  useEffect(() => { if (connected) setStream(Date.now()) }, [connected])

  // Another tab may have connected or started meanwhile
  useEffect(() => { void refreshWhack() }, [refreshWhack])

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
  }, [refreshWhack, setWhack])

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
  }, [refreshWhack, setWhack])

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
  }, [onAnnotate, refreshVideos, refreshWhack])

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
      {banner && (
        <MessageBanner kind={banner.kind} onClose={() => setBanner(null)}>
          {banner.text}
          {banner.action && (
            <button type="button" className="mg-text-button wk-banner-action" onClick={banner.action.run}>
              {banner.action.label}
            </button>
          )}
        </MessageBanner>
      )}
      {whack?.state === 'error' && whack.error && <MessageBanner kind="error">{whack.error}</MessageBanner>}
      {whack?.notice && whack.state !== 'error' && <MessageBanner kind="success">{whack.notice}</MessageBanner>}
      {whack?.storeError && <MessageBanner kind="error">点击记录写入失败：{whack.storeError}</MessageBanner>}

      <SessionMetrics session={whack?.session ?? null} last={whack?.lastSession ?? null} />

      <div className="mg-split wk-split">
        <div className="wk-main">
          <LiveSection
            whack={whack}
            stream={stream}
            busy={busy}
            estopping={estopping}
            onStart={() => void command('start', startWhack)}
            onStop={() => void command('stop', stopWhack)}
            onEstop={() => void estop()}
            keeping={keeping}
            saveDirReady={workspace?.available === true}
            onKeep={() => void keep()}
            onStatus={setWhack}
            onBanner={setBanner}
          />
          <SlotsSection whack={whack} forecasts={forecasts} onStats={onStats} />
          <FlowsSection whack={whack} stream={stream} onStatus={setWhack} onBanner={setBanner} />
        </div>
        <aside className="wk-side">
          <DeviceSection
            whack={whack}
            busy={busy}
            onConnect={(serial, modelPath) => void command('connect', () => connectWhack(serial, modelPath))}
            onDisconnect={() => void command('disconnect', disconnectWhack)}
            onBanner={setBanner}
          />
          <SettingsSection onBanner={setBanner} />
        </aside>
      </div>
    </div>
  )
}
