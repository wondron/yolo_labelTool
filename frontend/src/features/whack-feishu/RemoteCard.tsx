import { useState, type ReactNode } from 'react'
import { Check, ChevronRight, LoaderCircle, MessageSquareReply, RefreshCw, Save, UserCheck, X } from 'lucide-react'
import {
  appProblem, clockText, linkText, putWhackRemote, reconnectWhackRemote, remoteStage, remoteUserText, unsentText,
  type WhackRemote, type WhackRemoteState, type WhackRemoteUser,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { Field, OutcomeLine, Pill, Toggle, type Outcome } from './parts'
import { remoteSteps, remoteSummary, type Tone } from './status'

const LINK_TONES: Readonly<Record<WhackRemoteState['link']['state'], Tone>> = {
  off: 'off', connecting: 'busy', connected: 'on', failed: 'bad',
}

/** 每一步怎么做；第三步看连接现在怎么样。inGroup：回话由「通知」的群机器人发到群里。 */
function stepDetail(index: number, state: WhackRemoteState, inGroup: boolean | undefined): ReactNode {
  switch (index) {
    case 0:
      return (
        <p>
          发通知的群机器人只能发、不能收，所以要另建一个应用。用电脑打开
          <a href="https://open.feishu.cn/app" target="_blank" rel="noreferrer">飞书开放平台</a>
          {'的开发者后台：「创建企业自建应用」，在应用里「添加应用能力」加上「机器人」。再到「凭证与基础信息」里复制 '
            + 'App ID 和 App Secret，填到下面，点「保存」。飞书后台的菜单叫法可能和这里写的不完全一样。'}
        </p>
      )
    case 1:
      return <p>打开下面的「打开遥控」。连接是这台电脑连出去的，不用公网地址；后端开着才收得到。</p>
    case 2:
      return (
        <p>
          {state.link.state === 'failed'
            ? '没连上，原因写在下面。在飞书那边改好了（比如凭据抄错了），点「重新连接」。'
            : '正在连，一般几秒钟。'}
        </p>
      )
    default:
      return (
        <>
          <p>这边连上以后，回到飞书开放平台的那个应用里：</p>
          <ol>
            <li>
              「事件与回调」里订阅方式选「使用长连接接收事件」（要这边先连着，飞书才让保存），再添加事件「接收消息」
              （<code>im.message.receive_v1</code>）。
            </li>
            <li>
              「权限管理」里开通「读取用户发给机器人的单聊消息」（<code>im:message.p2p_msg:readonly</code>）和
              「以应用的身份发消息」（<code>im:message:send_as_bot</code>）。想在群里 @机器人 发指令，再开
              「接收群聊中@机器人消息事件」（<code>im:message.group_at_msg:readonly</code>）；想让这里显示名字而不是一串
              ID，再开「获取用户基本信息」（<code>contact:user.base:readonly</code>）。
            </li>
            <li>「版本管理与发布」里创建版本并发布。</li>
          </ol>
          <p>
            {`然后在飞书里搜到这个机器人，给它发一句「状态」。第一次它会回「还没有允许你」${inGroup ? '（回在「通知」的群里）' : ''}，`
              + '这时下面「允许的人」里会出现你，点「允许」；以后你发的才算数。'}
          </p>
        </>
      )
  }
}

/**
 * 「遥控」：在飞书里给机器人发一句话（「开始」「停止」「换房间」「倍率 5万」…），这台电脑照着做再回一句。机器人是飞书
 * 「企业自建应用」的机器人（用长连接收消息），和发通知的群机器人不是一个；回话默认交给群机器人发到群里（「通知」那里设）。
 * 凭据要点「保存」；开关、允许和移除点了就生效。
 * 只有「允许的人」发的才做：第一次发会被拒绝，这里出现他（应用能问到名字时是名字，不然是一串 ID），点「允许」。
 */
export function RemoteCard({ state, onState, repliesInGroup }: {
  state: WhackRemoteState
  onState: (next: WhackRemoteState) => void
  /** 回话由「通知」的群机器人发到群里（true），还是回在和机器人的对话里（false）；不知道（通知还没读到、旧后端）为 undefined。 */
  repliesInGroup?: boolean
}) {
  // 改了、还没保存的：没动过为 null
  const [idEdit, setIdEdit] = useState<string | null>(null)
  const [secretEdit, setSecretEdit] = useState<string | null>(null)
  const [busy, setBusy] = useState<'save' | 'switch' | 'users' | 'reconnect' | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  // 步骤展开着没有：null 是没点过，没设置完就展开着
  const [stepsOpen, setStepsOpen] = useState<boolean | null>(null)

  const saved = state.remote
  const appId = idEdit ?? saved.appId
  const appSecret = secretEdit ?? saved.appSecret
  const badId = appProblem(appId, 'App ID')
  const badSecret = appProblem(appSecret, 'App Secret')
  const invalid = badId !== null || badSecret !== null
  const filled = appId.trim() !== '' && appSecret.trim() !== ''
  const patch: Partial<WhackRemote> = {}
  if (appId.trim() !== saved.appId) patch.appId = appId
  if (appSecret.trim() !== saved.appSecret) patch.appSecret = appSecret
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
      next => next.remote.enabled ? '已保存，正在用新的凭据连飞书' : '已保存')
    if (ok) forget()
  }

  /** 打开时把正填着、还没保存的凭据一起存：要用的就是它们。关掉只关，不动别的。 */
  async function turn(on: boolean) {
    if (on && (invalid || !filled)) return
    const ok = await run('switch', () => putWhackRemote(on ? { ...patch, enabled: true } : { enabled: false }),
      () => on ? '已打开，正在连飞书' : '已关掉：不连飞书，不收指令')
    if (ok && on) forget()
  }

  /** 名单点了就存：允许一个人、移除一个人都是一下子的事。 */
  function saveUsers(users: WhackRemoteUser[], done: string) {
    void run('users', () => putWhackRemote({ users }), () => done)
  }

  const switchDetail = saved.enabled
    ? '后端开着就连着飞书，收到允许的人发来的指令就照做。'
    : !filled ? '先填上面的 App ID 和 App Secret。'
      : invalid ? '上面填的还不对。'
        : `打开后这台电脑连上飞书，收到允许的人发来的指令就照做${changed ? '；上面改的会一起保存' : ''}。`

  return (
    <section className="mg-panel fs-card" aria-labelledby="fs-remote-title">
      <header className="mg-panel-heading">
        <div className="fs-card-title">
          <MessageSquareReply size={17} aria-hidden="true" />
          <h2 id="fs-remote-title">遥控</h2>
          <span>飞书 → 电脑</span>
        </div>
        <Pill tone={summary.tone}>{summary.label}</Pill>
      </header>
      <div className="fs-card-body">
        <p className="fs-lead">在飞书里给机器人发一句话（「开始」「停止」「换房间」「倍率 5万」…），这台电脑照着做，再回一句结果。</p>

        <div className="fs-steps-box">
          <button type="button" className="fs-steps-head" aria-expanded={open} aria-controls="fs-remote-steps"
            onClick={() => setStepsOpen(!open)}>
            <ChevronRight size={14} aria-hidden="true" />
            <span>设置步骤</span>
            <small>{settled ? '四步都做完了' : `做到第 ${stage + 1} 步，一共 4 步`}</small>
          </button>
          {open && (
            <ol className="fs-steps" id="fs-remote-steps">
              {steps.map((step, index) => (
                <li key={step.title} className={`fs-step fs-step-${step.state}`}
                  aria-current={step.state === 'now' ? 'step' : undefined}>
                  <span className="fs-step-mark" aria-hidden="true">
                    {step.state === 'done' ? <Check size={12} strokeWidth={3} /> : index + 1}
                  </span>
                  <div>
                    <strong>
                      {step.title}
                      {step.state === 'done' && <span className="fs-sr">（做完了）</span>}
                    </strong>
                    {(step.state === 'now' || settled) && stepDetail(index, state, repliesInGroup)}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </div>

        <Field id="fs-remote-id" label="App ID" value={appId} edited={'appId' in patch}
          placeholder="cli_…" problem={badId} help="飞书应用「凭证与基础信息」里的 App ID。"
          onChange={value => { setIdEdit(value === saved.appId ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />
        <Field id="fs-remote-secret" label="App Secret" value={appSecret} edited={'appSecret' in patch}
          placeholder="和 App ID 在同一页上" problem={badSecret}
          help={emptied && changed ? '遥控开着：要清空凭据，先把遥控关掉。' : '同一页上的 App Secret。只存在这台电脑上，不要发给别人。'}
          onChange={value => { setSecretEdit(value === saved.appSecret ? null : value); setOutcome(null) }}
          onEnter={() => void save()} />
        {changed && (
          <div className="fs-actions">
            <span className="fs-actions-end">
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null}
                onClick={() => { forget(); setOutcome(null) }}>放弃</button>
              <button type="button" className="mg-btn mg-small mg-primary" disabled={busy !== null || invalid || emptied}
                onClick={() => void save()}>
                {busy === 'save' ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}保存
              </button>
            </span>
          </div>
        )}

        <div className="fs-toggles">
          {/* 点了马上动：正在存的时候先显示成要改成的样子，存不成再回去 */}
          <Toggle title="打开遥控" detail={switchDetail} checked={busy === 'switch' ? !saved.enabled : saved.enabled}
            busy={busy === 'switch'}
            disabled={busy !== null || (!saved.enabled && (invalid || !filled))} onChange={on => void turn(on)} />
        </div>
        {saved.enabled && (
          <div className={`fs-link fs-link-${LINK_TONES[link.state]}`} role="status">
            <Pill tone={LINK_TONES[link.state]}>和飞书的连接</Pill>
            <span>{linkText(link)}</span>
            {link.state === 'failed' && (
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null}
                onClick={() => void run('reconnect', reconnectWhackRemote, () => '正在重新连飞书')}>
                {busy === 'reconnect' ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}重新连接
              </button>
            )}
          </div>
        )}
        {saved.enabled && repliesInGroup !== undefined && (
          <p className="fs-note fs-replies">
            {repliesInGroup
              ? '回话由「通知」的群机器人发到群里，第一行写着回的是哪一句；不在和机器人的对话里回。'
              : '回话回在和机器人的对话里。想发到群里：在「通知」里填群机器人的地址，打开「遥控收到指令时」。'}
          </p>
        )}
        {saved.enabled && state.unsent && (
          <p className="fs-unsent" role="status">{unsentText(state.unsent)}</p>
        )}

        <h3 className="fs-sub">允许的人<small>只有这些人发的指令才做</small></h3>
        {pending && (
          <div className="fs-pending" role="status">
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
          <p className="fs-note">
            {pending ? '还没有允许任何人。'
              : '还没有允许任何人：谁发的指令都不做。打开遥控并连上以后，在飞书里给机器人发一句话，这里会出现「允许」。'}
          </p>
        ) : (
          <ul className="fs-users">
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
