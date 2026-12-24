import { useCallback, useEffect, useRef, useState } from 'react'
import { LoaderCircle, RefreshCw, RotateCcw } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import { getWhackRemote } from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { CommandsCard, RecentCard } from './CommandsCard'
import { NotifyCard } from './NotifyCard'
import { RemoteCard } from './RemoteCard'
import '../../components/management.css'
import './whack-feishu.css'

/** 机器人开着的时候隔这么久读一次：连没连上、有没有人等着被允许、最近的指令、在飞书里改的通知设置都是后端那边变的。 */
const REFRESH_MS = 3000

/**
 * 后端的一份状态：进页面读一次，可以再读、可以悄悄刷新，页面上改了以后换成后端给的新的。
 * 页面上刚改过，就不要改之前发出去的那次读到的：免得旧的盖掉新的。
 */
function useLoaded<T>(read: (signal?: AbortSignal) => Promise<T>) {
  const [value, setValue] = useState<T | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [settled, setSettled] = useState(-1)
  const version = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    const at = version.current
    read(controller.signal)
      .then(next => {
        if (version.current === at) setValue(next)
        setProblem(null)
        setSettled(attempt)
      })
      .catch(error => {
        if (isAbort(error)) return
        setProblem(errorMessage(error))
        setSettled(attempt)
      })
    return () => controller.abort()
  }, [read, attempt])

  const set = useCallback((next: T) => {
    version.current += 1
    setValue(next)
    setProblem(null)
  }, [])
  const reload = useCallback(() => setAttempt(count => count + 1), [])
  /** 悄悄再读一次：读不到就留着上一次的。 */
  const refresh = useCallback((signal?: AbortSignal) => {
    const at = version.current
    read(signal).then(next => { if (version.current === at) setValue(next) }).catch(() => undefined)
  }, [read])

  return { value, problem, loading: settled !== attempt, set, reload, refresh }
}

/** 还没读到的那张卡片：正在读，或者没读到、可以重试。 */
function Waiting({ title, problem, onRetry }: { title: string; problem: string | null; onRetry: () => void }) {
  return (
    <section className="mg-panel fs-card">
      <header className="mg-panel-heading"><div className="fs-card-title"><h2>{title}</h2></div></header>
      <div className="fs-card-body">
        {problem === null ? <p className="fs-none">正在读取…</p> : (
          <>
            <p className="fs-outcome fs-outcome-bad" role="alert">{problem}</p>
            <div className="fs-actions">
              <button type="button" className="mg-btn mg-small mg-secondary" onClick={onRetry}>
                <RotateCcw size={14} />重试
              </button>
            </div>
          </>
        )}
      </div>
    </section>
  )
}

/**
 * 「来财飞书」：来财和飞书之间的事都在这一页，一件事一张卡片。两件事用的是同一个机器人（飞书「企业自建应用」的
 * 机器人）：「机器人」是你发给电脑（给它发指令），「通知」是电脑发给你（它往会话里发消息）；通知的设置在飞书里对它说，
 * 页面上只看。两张卡片读的是后端的同一份状态。下面是能发的指令和最近收到的。
 * 以后飞书这边多一种来往，在这里加一张卡片；多一种指令只要后端的指令表里加一行。
 */
export function WhackFeishuPanel({ onActions }: {
  /** 去「来财动作」页：机器人能叫的动作在那里建。 */
  onActions: () => void
}) {
  const remote = useLoaded(getWhackRemote)

  const listening = remote.value?.remote.enabled === true
  const refreshRemote = remote.refresh
  useEffect(() => {
    if (!listening) return
    const controller = new AbortController()
    const timer = window.setInterval(() => {
      // 页面没在看的时候不读
      if (!document.hidden) refreshRemote(controller.signal)
    }, REFRESH_MS)
    return () => { window.clearInterval(timer); controller.abort() }
  }, [listening, refreshRemote])

  const loading = remote.loading
  // 已经有内容时再读没读到：卡片照旧，原因写在最上面
  const stale = remote.value ? remote.problem : null

  return (
    <div className="mg-page fs-page">
      {stale && <MessageBanner kind="error">{stale}</MessageBanner>}
      <div className="mg-page-toolbar">
        <button type="button" className="mg-btn mg-small mg-secondary" disabled={loading}
          onClick={remote.reload}>
          {loading ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}刷新
        </button>
        <span className="mg-toolbar-summary">
          一个飞书机器人管两件事：你在飞书里对它说话是发指令，来财的通知它发回会话里。
          {listening && ` 机器人开着，每 ${REFRESH_MS / 1000} 秒自动刷新。`}
        </span>
      </div>

      {remote.value ? (
        <>
          <div className="fs-grid">
            <RemoteCard state={remote.value} onState={remote.set} />
            <NotifyCard state={remote.value} onState={remote.set} />
          </div>
          <div className="fs-grid fs-grid-wide">
            <CommandsCard commands={remote.value.commands} onActions={onActions} />
            <RecentCard recent={remote.value.recent} listening={listening} />
          </div>
        </>
      ) : (
        <div className="fs-grid">
          <Waiting title="机器人和通知" problem={remote.problem} onRetry={remote.reload} />
        </div>
      )}
    </div>
  )
}
