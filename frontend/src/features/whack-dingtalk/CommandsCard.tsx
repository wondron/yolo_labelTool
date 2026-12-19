import { useEffect, useRef, useState, type FormEvent } from 'react'
import { CircleCheck, CircleHelp, History, ListChecks, LoaderCircle, Search } from 'lucide-react'
import {
  clockText, getWhackFlows, groupCommands, tryWhackRemote, type WhackRemoteCommand, type WhackRemoteHeard,
  type WhackRemoteTry,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'

const MAX_TRY = 200

/**
 * 「能发的指令」：照后端给的指令表画，后端加一种这里就多一行，不用改页面。上面的「试一句」只看一句话会被认成什么，
 * 不真的去做；表里的每一句、存着的每个动作点一下就填进去试。
 */
export function CommandsCard({ commands, onActions }: {
  commands: readonly WhackRemoteCommand[]
  /** 去「打地鼠动作」页。 */
  onActions: () => void
}) {
  const [text, setText] = useState('')
  const [trying, setTrying] = useState(false)
  const [answer, setAnswer] = useState<{ text: string; result: WhackRemoteTry } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // 存着的动作的名字：发名字就执行。读不到就不列，不碍事
  const [flows, setFlows] = useState<string[] | null>(null)
  const asked = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    getWhackFlows(controller.signal)
      .then(book => setFlows(book.flows.map(flow => flow.name)))
      .catch(() => undefined)
    return () => controller.abort()
  }, [])

  useEffect(() => () => asked.current?.abort(), [])

  async function tryIt(sentence: string) {
    const said = sentence.trim()
    if (said === '') return
    // 连着试几句：只要最后一句的结果
    asked.current?.abort()
    const controller = new AbortController()
    asked.current = controller
    setTrying(true)
    setProblem(null)
    try {
      const result = await tryWhackRemote(said, controller.signal)
      setAnswer({ text: said, result })
    } catch (error) {
      if (isAbort(error)) return
      setAnswer(null)
      setProblem(errorMessage(error))
    } finally {
      if (asked.current === controller) setTrying(false)
    }
  }

  function fill(sentence: string) {
    setText(sentence)
    void tryIt(sentence)
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    void tryIt(text)
  }

  const groups = groupCommands(commands)

  return (
    <section className="mg-panel dt-card" aria-labelledby="dt-commands-title">
      <header className="mg-panel-heading">
        <div className="dt-card-title">
          <ListChecks size={17} aria-hidden="true" />
          <h2 id="dt-commands-title">能发的指令</h2>
          <span>发给机器人的话</span>
        </div>
        {commands.length > 0 && <span className="dt-count">{commands.length} 种</span>}
      </header>
      <div className="dt-card-body">
        <form className="dt-try" onSubmit={onSubmit}>
          <label htmlFor="dt-try-text">试一句</label>
          <div className="dt-try-row">
            <input id="dt-try-text" type="text" autoComplete="off" spellCheck={false} maxLength={MAX_TRY}
              placeholder="比如：倍率 5万" value={text} aria-describedby="dt-try-help"
              onChange={event => { setText(event.target.value); setAnswer(null); setProblem(null) }} />
            <button type="submit" className="mg-btn mg-small mg-secondary" disabled={text.trim() === ''}>
              {trying ? <LoaderCircle size={14} className="spin" /> : <Search size={14} />}看它会做什么
            </button>
          </div>
          <p className="dt-help" id="dt-try-help">只看这一句会被认成什么，不会真的去做。下面表里的每一句点一下就填进来。</p>
          {answer && (answer.result.understood ? (
            <p className="dt-try-answer dt-try-yes" role="status">
              <CircleCheck size={14} aria-hidden="true" />
              <span>「{answer.text}」会：{answer.result.meaning}</span>
            </p>
          ) : (
            <p className="dt-try-answer dt-try-no" role="status">
              <CircleHelp size={14} aria-hidden="true" />
              <span>「{answer.text}」认不出：{answer.result.meaning}</span>
            </p>
          ))}
          {problem && <p className="dt-try-answer dt-bad" role="alert">{problem}</p>}
        </form>

        {groups.length === 0 ? (
          <p className="dt-note">没读到指令表：后端可能还是旧的，重启后端再看。</p>
        ) : (
          <table className="dt-commands">
            <thead>
              <tr><th scope="col">类</th><th scope="col">发这句</th><th scope="col">它会做</th></tr>
            </thead>
            {groups.map(group => (
              <tbody key={group.group}>
                {group.commands.map((command, index) => (
                  <tr key={command.usage}>
                    {index === 0 && <th scope="rowgroup" rowSpan={group.commands.length}>{group.group}</th>}
                    <td>
                      <button type="button" className="dt-usage" title="填到「试一句」里" onClick={() => fill(command.usage)}>
                        {command.usage}
                      </button>
                    </td>
                    <td>{command.what}</td>
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
        )}

        <div className="dt-flows">
          {flows === null ? null : flows.length === 0 ? (
            <p className="dt-note">
              还没有存着的动作：「换房间」这样的一串点击，先在
              <button type="button" className="mg-text-button" onClick={onActions}>打地鼠动作</button>
              页里存成动作，再发它的名字。
            </p>
          ) : (
            <>
              <p className="dt-note">
                现在存着的动作，发名字就执行（在
                <button type="button" className="mg-text-button" onClick={onActions}>打地鼠动作</button>
                页里改）：
              </p>
              <ul className="dt-flow-names" aria-label="存着的动作">
                {flows.map(name => (
                  <li key={name}>
                    <button type="button" className="dt-usage" title="填到「试一句」里" onClick={() => fill(name)}>{name}</button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </div>
    </section>
  )
}

/** 「最近的指令」：机器人收到了什么、回了什么，最新的在上面。 */
export function RecentCard({ recent, listening }: {
  recent: readonly WhackRemoteHeard[]
  /** 遥控开着：这一块在自动刷新。 */
  listening: boolean
}) {
  return (
    <section className="mg-panel dt-card" aria-labelledby="dt-recent-title">
      <header className="mg-panel-heading">
        <div className="dt-card-title">
          <History size={17} aria-hidden="true" />
          <h2 id="dt-recent-title">最近的指令</h2>
          <span>收到的和回的</span>
        </div>
        {listening && <span className="dt-count">自动刷新</span>}
      </header>
      <div className="dt-card-body">
        {recent.length === 0 ? (
          <p className="dt-none">
            {listening ? '还没有收到过指令。在钉钉里给机器人发一句「状态」试试。' : '还没有收到过指令。遥控打开并连上以后，收到的会列在这里。'}
          </p>
        ) : (
          <ol className="dt-recent">
            {recent.map((heard, index) => (
              <li key={`${heard.at}-${index}`}>
                <div className="dt-recent-head">
                  <strong>{heard.name || '有人'}</strong>
                  <time dateTime={heard.at}>{clockText(heard.at)}</time>
                </div>
                <p className="dt-said">{heard.text}</p>
                <p className="dt-replied">{heard.reply || '（没有回话）'}</p>
              </li>
            ))}
          </ol>
        )}
        <p className="dt-note">后端启动以来最近的 20 条，只有回话的第一行。名单外的人发的不在这里。</p>
      </div>
    </section>
  )
}
