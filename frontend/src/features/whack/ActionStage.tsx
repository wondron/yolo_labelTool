import { useEffect, useState, type ReactNode } from 'react'
import { LoaderCircle, MonitorSmartphone } from 'lucide-react'
import { whackPreviewUrl, type WhackStatus } from '../../entities/whack'
import { StreamImage } from './StreamImage'

/** 预览没加载出来时，过这么久（仍然连接着）再要一次。 */
const PREVIEW_RETRY_MS = 2000

/**
 * 「打地鼠动作」页左边的实时画面。画面上叠什么（动作的步骤、快捷按钮）、画面下面放什么（工具、提示）由页面
 * 决定；整个页面只有这一个画面流。
 */
export function ActionStage({ whack, stream, title, subtitle, overlay, children, onLive }: {
  whack: WhackStatus | null
  /** 每连接一次换一个 */
  stream: number
  title: string
  subtitle: string
  /** 叠在画面上的；画面没出来时不显示 */
  overlay?: ReactNode
  /** 画面下面的 */
  children?: ReactNode
  /** 去「打地鼠」页（在那里连接设备） */
  onLive: () => void
}) {
  const [broken, setBroken] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const state = whack?.state ?? 'idle'
  const connected = state === 'connected'

  useEffect(() => { setBroken(false) }, [stream])
  useEffect(() => {
    if (!broken || !connected) return
    const timer = window.setTimeout(() => { setBroken(false); setAttempt(value => value + 1) }, PREVIEW_RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [broken, connected])

  return (
    <section className="mg-panel wk-stage" aria-label="设备的实时画面">
      <div className="mg-panel-heading">
        <div>
          <h2>{title}</h2>
          <p className="wk-subtitle">{subtitle}</p>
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
                  className="wk-preview-img wk-stage-img"
                  src={whackPreviewUrl(`actions-${stream}-${attempt}`)}
                  alt="设备实时画面：洞位、检测框和点击位置由后端画上"
                  onError={() => setBroken(true)}
                />
              )}
              {!broken && overlay}
            </div>
          ) : (
            <div className="wk-preview-empty">
              {state === 'connecting' ? <LoaderCircle size={26} className="wk-spin" /> : <MonitorSmartphone size={26} />}
              <p>
                {state === 'connecting'
                  ? '正在启动 scrcpy 并加载模型…'
                  : '还没有连接设备。动作的步骤和触发条件现在也能改；要在画面上选点、录制、摆快捷按钮，先连接设备。'}
              </p>
              {state !== 'connecting' && (
                <button type="button" className="mg-btn mg-small mg-secondary" onClick={onLive}>去「打地鼠」页连接</button>
              )}
            </div>
          )}
        </div>
        {children}
      </div>
    </section>
  )
}
