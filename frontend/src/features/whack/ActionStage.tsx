import { useEffect, useState, type ReactNode } from 'react'
import { LoaderCircle, MonitorSmartphone } from 'lucide-react'
import { whackPreviewUrl, type WhackStatus } from '../../entities/whack'
import { stageStatus, type StageTone } from './actionView'
import { StreamImage } from './StreamImage'

/** 预览没加载出来时，过这么久（仍然连接着）再要一次。 */
const PREVIEW_RETRY_MS = 2000

/** 标题右边那盏小灯：和「来财」页状态栏上的是同一套。 */
const LAMPS: Record<StageTone, string> = {
  off: 'wk-lamp', busy: 'wk-lamp wk-lamp-busy', on: 'wk-lamp wk-lamp-on', live: 'wk-lamp wk-lamp-live', bad: 'wk-lamp wk-lamp-bad',
}

/**
 * 「来财动作」页左边的实时画面。标题右边写着连的是哪台设备、画面多大；画面上叠什么（动作的步骤、快捷按钮）、
 * 画面下面放什么（正在执行的动作、工具、提示）由页面决定。整个页面只有这一个画面流。
 */
export function ActionStage({ whack, stream, overlay, children, onLive }: {
  whack: WhackStatus | null
  /** 每连接一次换一个 */
  stream: number
  /** 叠在画面上的；画面没出来时不显示 */
  overlay?: ReactNode
  /** 画面下面的 */
  children?: ReactNode
  /** 去「来财」页（在那里连接设备） */
  onLive: () => void
}) {
  const [broken, setBroken] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const state = whack?.state ?? 'idle'
  const connected = state === 'connected'
  const status = stageStatus(whack)

  useEffect(() => { setBroken(false) }, [stream])
  useEffect(() => {
    if (!broken || !connected) return
    const timer = window.setTimeout(() => { setBroken(false); setAttempt(value => value + 1) }, PREVIEW_RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [broken, connected])

  return (
    <section className="mg-panel wka-stage" aria-label="设备的实时画面">
      <div className="wka-stage-head">
        <h2>实时画面</h2>
        <span className="wka-conn" role="status">
          <span className={LAMPS[status.tone]} aria-hidden="true" />
          <span>{status.text}</span>
        </span>
      </div>
      <div className="wka-stage-body">
        <div className="wk-preview">
          {connected && !broken ? (
            <div className="wk-preview-frame">
              <StreamImage
                className="wk-preview-img wka-stage-img"
                src={whackPreviewUrl(`actions-${stream}-${attempt}`)}
                alt="设备实时画面：洞位、检测框和点击位置由后端画上"
                onError={() => setBroken(true)}
              />
              {overlay}
            </div>
          ) : connected ? (
            <div className="wk-preview-empty wka-stage-empty">预览暂时连不上，马上重试…</div>
          ) : (
            <div className="wk-preview-empty wka-stage-empty">
              {state === 'connecting' ? <LoaderCircle size={26} className="wk-spin" /> : <MonitorSmartphone size={26} />}
              <p>
                {state === 'connecting'
                  ? '正在启动 scrcpy 并加载模型…'
                  : '还没有连接设备。动作的步骤和触发条件现在也能改；要在画面上选点、录制、摆快捷按钮，先连接设备。'}
              </p>
              {state !== 'connecting' && (
                <button type="button" className="mg-btn mg-small mg-secondary" onClick={onLive}>去「来财」页连接</button>
              )}
            </div>
          )}
        </div>
        <div className="wka-stage-foot">{children}</div>
      </div>
    </section>
  )
}
