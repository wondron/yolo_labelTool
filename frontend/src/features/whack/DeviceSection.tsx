import { useCallback, useEffect, useState } from 'react'
import { Info, LoaderCircle, Plug, RefreshCw, Unplug } from 'lucide-react'
import {
  deviceEntryLabel, deviceLabel, deviceStateLabel, getWhackDevices, isDeviceUsable, type WhackDevices,
  type WhackStatus,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { fileName } from '../../shared/lib'
import type { ShowBanner, WhackCommand } from './WhackPanel'

/** Pick a device, connect (scrcpy video + touch, and the model), and what is connected. */
export function DeviceSection({ whack, busy, onConnect, onDisconnect, onBanner }: {
  whack: WhackStatus | null
  busy: WhackCommand | null
  onConnect: (serial: string | null, modelPath: string | null) => void
  onDisconnect: () => void
  onBanner: ShowBanner
}) {
  const [devices, setDevices] = useState<WhackDevices | null>(null)
  const [loading, setLoading] = useState(false)
  const [serial, setSerial] = useState('')
  const [modelPath, setModelPath] = useState('')

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    try {
      const next = await getWhackDevices(signal)
      setDevices(next)
      // The only usable device is the obvious choice; a choice that went away is dropped
      setSerial(current => {
        const usable = next.devices.filter(isDeviceUsable)
        if (current && usable.some(device => device.serial === current)) return current
        return usable.length === 1 ? usable[0].serial : ''
      })
    } catch (error) {
      if (!isAbort(error)) onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [onBanner])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const state = whack?.state ?? 'idle'
  const linked = state === 'connected' || state === 'connecting'
  const usable = devices?.devices.filter(isDeviceUsable) ?? []
  const connecting = busy === 'connect' || state === 'connecting'
  const canConnect = !linked && busy === null && devices?.adb === true && usable.length > 0
    && (serial !== '' || usable.length === 1)
  const connectTitle = !devices ? '正在读取设备' : !devices.adb ? '本机没有可用的 adb'
    : usable.length === 0 ? '没有可用的设备' : serial === '' && usable.length > 1 ? '先选择一台设备' : undefined

  const device = whack?.device ?? null
  const model = whack?.model ?? null
  const loop = whack?.loop ?? null

  return (
    <section className="mg-panel wk-device">
      <div className="mg-panel-heading">
        <div><h2>设备</h2></div>
        <button type="button" className="mg-text-button" disabled={loading} onClick={() => void load()}>
          <RefreshCw size={14} className={loading ? 'wk-spin' : undefined} />刷新
        </button>
      </div>
      <div className="wk-panel-body">
        {devices && !devices.adb && (
          <p className="wk-note wk-note-bad">{devices.adbError ?? '本机找不到 adb。'}</p>
        )}
        {devices?.scrcpyError && (
          <p className="wk-note wk-note-bad">{devices.scrcpyError}</p>
        )}

        {linked && (
          <div className="wk-connected">
            <span className={`wk-dot ${state === 'connected' ? 'wk-dot-ok' : 'wk-dot-busy'}`} aria-hidden="true" />
            <div>
              <strong>{state === 'connecting' ? '正在连接…' : deviceLabel(device)}</strong>
              {device && state === 'connected' && (
                <p>
                  {device.width && device.height ? `画面 ${device.width}×${device.height}` : '还没有画面'}
                  {device.fps !== null ? ` · ${device.fps.toFixed(0)} 帧/秒` : ''}
                  {device.decodeErrors ? ` · 解码出错 ${device.decodeErrors} 次` : ''}
                </p>
              )}
              {model && (
                <p title={model.name}>模型 {model.name} · {model.device} · {model.classes} 类</p>
              )}
              {loop && (
                <p>检测 {loop.fps.toFixed(1)} 帧/秒 · 每帧 {loop.detectMs.toFixed(0)} ms · 画面延迟 {loop.frameAgeMs.toFixed(0)} ms</p>
              )}
              {device?.serverVersion && <p>scrcpy-server {device.serverVersion}</p>}
            </div>
          </div>
        )}

        {!linked && (
          <>
            {devices && devices.adb && usable.length === 0 && (
              <p className="wk-note">没有可用的设备。用 USB 连接手机或平板，打开「USB 调试」，并在设备上允许这台电脑调试。</p>
            )}
            {devices && devices.devices.length > 0 && (
              <label className="wk-field">设备
                <select value={serial} disabled={busy !== null} onChange={event => setSerial(event.target.value)}>
                  {usable.length !== 1 && <option value="">选择一台设备</option>}
                  {devices.devices.map(entry => (
                    <option key={entry.serial} value={entry.serial} disabled={!isDeviceUsable(entry)}>
                      {deviceEntryLabel(entry)}{isDeviceUsable(entry) ? '' : ` · ${deviceStateLabel(entry.state)}`}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <details className="wk-more">
              <summary>换一个模型</summary>
              <label className="wk-field">ONNX 路径（须在 runs/train 或 backend/config/model 下；留空用默认模型）
                <input type="text" value={modelPath} spellCheck={false} placeholder="例如 runs/train/xxx/weights/best.onnx"
                  onChange={event => setModelPath(event.target.value)} />
              </label>
              {modelPath.trim() && <p className="wk-hint">将使用 {fileName(modelPath.trim())}</p>}
            </details>
          </>
        )}

        <div className="wk-buttons">
          {linked ? (
            <button type="button" className="mg-btn mg-secondary" disabled={busy !== null || state === 'connecting'}
              onClick={onDisconnect}>
              {busy === 'disconnect' ? <LoaderCircle size={15} className="wk-spin" /> : <Unplug size={15} />}断开
            </button>
          ) : (
            <button type="button" className="mg-btn mg-primary" disabled={!canConnect} title={connectTitle}
              onClick={() => onConnect(serial || null, modelPath.trim() || null)}>
              {connecting ? <LoaderCircle size={15} className="wk-spin" /> : <Plug size={15} />}
              {connecting ? '正在连接…' : '连接'}
            </button>
          )}
        </div>
        {!linked && (
          <div className="mg-info">
            <Info size={14} />
            <p>连接后用 scrcpy 的视频流取画面、用它的控制通道点击，只检测不点击；点「开始点击」才会点。连接通常要几秒。</p>
          </div>
        )}
      </div>
    </section>
  )
}
