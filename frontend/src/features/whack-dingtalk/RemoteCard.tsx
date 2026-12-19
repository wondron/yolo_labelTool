import { useState, type ReactNode } from 'react'
import { Check, ChevronRight, LoaderCircle, MessageSquareReply, RefreshCw, Save, UserCheck, X } from 'lucide-react'
import {
  clientProblem, clockText, linkText, putWhackRemote, reconnectWhackRemote, remoteStage, remoteUserText,
  type WhackRemote, type WhackRemoteState, type WhackRemoteUser,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { Field, OutcomeLine, Pill, Toggle, type Outcome } from './parts'
import { remoteSteps, remoteSummary, type Tone } from './status'

const LINK_TONES: Readonly<Record<WhackRemoteState['link']['state'], Tone>> = {
  off: 'off', connecting: 'busy', connected: 'on', failed: 'bad',
}

/** 每一步怎么做；第三步看连接现在怎么样。 */
function stepDetail(index: number, state: WhackRemoteState): ReactNode {
  switch (index) {
    case 0:
      return (
        <>
          发通知的群机器人只能发、不能收，所以要另建一个。用电脑打开
          <a href="https://open-dev.dingtalk.com" target="_blank" rel="noreferrer">钉钉开放平台</a>
          {'，选一个自己是管理员的企业或团队（没有就先在钉钉里建一个团队）：「应用开发 → 企业内部应用 → 创建应用」；'
            + '在应用里添加「机器人」，消息接收模式选「Stream 模式」，然后发布应用。再到「凭证与基础信息」里复制 '
            + 'Client ID 和 Client Secret，填到下面，点「保存」。钉钉后台的菜单叫法可能和这里写的不完全一样。'}
        </>
      )
    case 1:
      return '打开下面的「打开遥控」。连接是这台电脑连出去的，不用公网地址；后端开着才收得到。'
    case 2:
      return state.link.state === 'failed'
        ? '没连上，原因写在下面。在钉钉那边改好了（比如应用还没发布、凭据抄错了），点「重新连接」。'
        : '正在连，一般几秒钟。'
    default:
      return '在钉钉里找到这个机器人，给它发一句「状态」。第一次它会回「还没有允许你」，这时下面「允许的人」里会出现你的名字，'
        + '点「允许」；以后你发的才算数。'
  }
}

/**
 * 「遥控」：在钉钉里给机器人发一句话（「开始」「停止」「换房间」「倍率 5万」…），这台电脑照着做再回一句。机器人是钉钉
 * 「企业内部应用」的机器人（Stream 模式），和发通知的群机器人不是一个。凭据要点「保存」；开关、允许和移除点了就生效。
 * 只有「允许的人」发的才做：第一次发会被拒绝，这里出现他的名字，点「允许」。
 */
export function RemoteCard({ state, onState }: {
  state: WhackRemoteState
  onState: (next: WhackRemoteState) => void
}) {
  // 改了、还没保存的：没动过为 null
  const [idEdit, setIdEdit] = useState<string | null>(null)
  const [secretEdit, setSecretEdit] = useState<string | null>(null)
  const [busy, setBusy] = useState<'save' | 'switch' | 'users' | 'reconnect' | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  // 步骤展开着没有：null 是没点过，没设置完就展开着
  const [stepsOpen, setStepsOpen] = useState<boolean | null>(null)

  const saved = state.remote
  const clientId = idEdit ?? saved.clientId
  const clientSecret = secretEdit ?? saved.clientSecret
  const badId = clientProblem(clientId, 'Client ID')
  const badSecret = clientProblem(clientSecret, 'Client Secret')
  const invalid = badId !== null || badSecret !== null
  const filled = clientId.trim() !== '' && clientSecret.trim() !== ''
  const patch: Partial<WhackRemote> = {}
  if (clientId.trim() !== saved.clientId) patch.clientId = clientId
  if (clientSecret.trim() !== saved.clientSecret) patch.clientSecret = clientSecret
  const changed = Object.keys(patch).length > 0
  // 开着的时候凭据不能存成空的：要清空先关掉
  const emptied = saved.enabled && !filled
  const summary = remoteSummary(state)
  const stage = remoteStage(state)
  const steps = remoteSteps(state)
  const settled = stage === 4
  const open = stepsOpen ?? !settled
  const pending = state.pending
  const link = state.link

  /** 做一件要存的事：做完换上后端给的新状态，说一句结果。 */
  async function run(kind: NonNullable<typeof busy>, work: () => Promise<WhackRemoteState>, done: (next: WhackRemoteState) => string) {
    if (busy !== null) return
    setBusy(kind)
    setOutcome(null)
    try {
      const next = await work()
      onState(next)
      setOutcome({ ok: true, text: done(next) })
      return true
    } catch (error) {
      setOutcome({ ok: false, text: errorMessage(error) })
      return false
    } finally {
      setBusy(null)
    }
  }

  function forget() {
    setIdEdit(null)
    setSecretEdit(null)
  }

  async function save() {
    if (invalid || emptied || !changed) return
    const ok = await run('save', () => putWhackRemote(patch),
      next => next.remote.enabled ? '已保存，正在用新的凭据连钉钉' : '已保存')
    if (ok) forget()
  }

  /** 打开时把正填着、还没保存的凭据一起存：要用的就是它们。关掉只关，不动别的。 */
  async function turn(on: boolean) {
    if (on && (invalid || !filled)) return
    const ok = await run('switch', () => putWhackRemote(on ? { ...patch, enabled: true } : { enabled: false }),
      () => on ? '已打开，正在连钉钉' : '已关掉：不连钉钉，不收指令')
    if (ok && on) forget()
  }

  /** 名单点了就存：允许一个人、移除一个人都是一下子的事。 */
  function saveUsers(users: WhackRemoteUser[], done: string) {
    void run('users', () => putWhackRemote({ users }), () => done)
  }

  const switchDetail = saved.enabled
    ? '后端开着就连着钉钉，收到允许的人发来的指令就照做。'
    : !filled ? '先填上面的 Client ID 和 Client Secret。'
      : invalid ? '上面填的还不对。'
        : `打开后这台电脑连上钉钉，收到允许的人发来的指令就照做${changed ? '；上面改的会一起保存' : ''}。`

  return (
    <section className="mg-panel dt-card" aria-labelledby="dt-remote-title">
      <header className="mg-panel-heading">
        <div className="dt-card-title">
          <MessageSquareReply size={17} aria-hidden="true" />
          <h2 id="dt-remote-title">遥控</h2>
          <span>钉钉 → 电脑</span>
        </div>
        <Pill tone={summary.tone}>{summary.label}</Pill>
      </header>
      <div className="dt-card-body">
        <p className="dt-lead">在钉钉里给机器人发一句话（「开始」「停止」「换房间」「倍率 5万」…），这台电脑照着做，再回一句结果。</p>

        <div className="dt-steps-box">
          <button type="button" className="dt-steps-head" aria-expanded={open} aria-controls="dt-remote-steps"
            onClick={() => setStepsOpen(!open)}>
            <ChevronRight size={14} aria-hidden="true" />
            <span>设置步骤</span>
            <small>{settled ? '四步都做完了' : `做到第 ${stage + 1} 步，一共 4 步`}</small>
          </button>
          {open && (
            <ol className="dt-steps" id="dt-remote-steps">
              {steps.map((step, index) => (
                <li key={step.title} className={`dt-step dt-step-${step.state}`}
                  aria-current={step.state === 'now' ? 'step' : undefined}>
                  <span className="dt-step-mark" aria-hidden="true">
                    {step.state === 'done' ? <Check size={12} strokeWidth={3} /> : index + 1}
                  </span>
                  <div>
                    <strong>
                      {step.title}
                      {step.state === 'done' && <span className="dt-sr">（做完了）</span>}
                    </strong>
                    {(step.state === 'now' || settled) && <p>{stepDetail(index, state)}</p>}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </div>

        <Field id="dt-remote-id" label="Client ID" value={clientId} edited={'clientId' in patch}
          placeholder="ding…（原来叫 AppKey）" problem={badId} help="钉钉应用「凭证与基础信息」里的 Client ID。"
          onChange={value => { setIdEdit(value === saved.clientId ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />
        <Field id="dt-remote-secret" label="Client Secret" value={clientSecret} edited={'clientSecret' in patch}
          placeholder="原来叫 AppSecret" problem={badSecret}
          help={emptied && changed ? '遥控开着：要清空凭据，先把遥控关掉。' : '同一页上的 Client Secret。只存在这台电脑上，不要发给别人。'}
          onChange={value => { setSecretEdit(value === saved.clientSecret ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />
        {changed && (
          <div className="dt-actions">
            <span className="dt-actions-end">
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null}
                onClick={() => { forget(); setOutcome(null) }}>放弃</button>
              <button type="button" className="mg-btn mg-small mg-primary" disabled={busy !== null || invalid || emptied}
                onClick={() => void save()}>
                {busy === 'save' ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}保存
              </button>
            </span>
          </div>
        )}

        <div className="dt-toggles">
          {/* 点了马上动：正在存的时候先显示成要改成的样子，存不成再回去 */}
          <Toggle title="打开遥控" detail={switchDetail} checked={busy === 'switch' ? !saved.enabled : saved.enabled}
            busy={busy === 'switch'}
            disabled={busy !== null || (!saved.enabled && (invalid || !filled))} onChange={on => void turn(on)} />
        </div>
        {saved.enabled && (
          <div className={`dt-link dt-link-${LINK_TONES[link.state]}`} role="status">
            <Pill tone={LINK_TONES[link.state]}>和钉钉的连接</Pill>
            <span>{linkText(link)}</span>
            {link.state === 'failed' && (
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null}
                onClick={() => void run('reconnect', reconnectWhackRemote, () => '正在重新连钉钉')}>
                {busy === 'reconnect' ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}重新连接
              </button>
            )}
          </div>
        )}

        <h3 className="dt-sub">允许的人<small>只有这些人发的指令才做</small></h3>
        {pending && (
          <div className="dt-pending" role="status">
            <p>
              <strong>{remoteUserText(pending)}</strong>
              {` ${clockText(pending.at)} 给机器人发了消息，还没被允许。确认是你自己（或你信得过的人）再点。`}
            </p>
            <button type="button" className="mg-btn mg-small mg-primary" disabled={busy !== null}
              onClick={() => saveUsers([...saved.users, { id: pending.id, name: pending.name }],
                `已允许：${pending.name || pending.id} 发的指令会照做`)}>
              {busy === 'users' ? <LoaderCircle size={14} className="spin" /> : <UserCheck size={14} />}允许
            </button>
          </div>
        )}
        {saved.users.length === 0 ? (
          <p className="dt-note">
            {pending ? '还没有允许任何人。'
              : '还没有允许任何人：谁发的指令都不做。打开遥控并连上以后，在钉钉里给机器人发一句话，这里会出现「允许」。'}
          </p>
        ) : (
          <ul className="dt-users">
            {saved.users.map(user => (
              <li key={user.id}>
                <span><strong>{user.name || user.id}</strong>{user.name && <small>{user.id}</small>}</span>
                <button type="button" className="mg-text-button" disabled={busy !== null}
                  aria-label={`移除 ${remoteUserText(user)}`}
                  onClick={() => saveUsers(saved.users.filter(entry => entry.id !== user.id),
                    `已移除：${user.name || user.id} 发的指令不再做`)}>
                  <X size={13} />移除
                </button>
              </li>
            ))}
          </ul>
        )}

        <OutcomeLine outcome={outcome} />
      </div>
    </section>
  )
}
