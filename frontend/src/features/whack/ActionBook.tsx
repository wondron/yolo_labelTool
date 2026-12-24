import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import {
  ArrowDown, ArrowRight, ArrowUp, Copy, LoaderCircle, Pencil, Pin, Play, Plus, Trash2, TriangleAlert, Workflow, Zap,
} from 'lucide-react'
import {
  MAX_FLOWS, MAX_TRIGGERS, flowFits, flowHasPoints, triggerStateText, triggerSummary, triggersOf,
  type TriggerTone, type WhackFlow, type WhackFlowBook, type WhackStatus, type WhackTrigger,
} from '../../entities/whack'
import { flowMeta, triggerRest, type BookTab } from './actionView'
import { runBlocked } from './flowBook'

const TABS: readonly { key: BookTab; label: string }[] = [
  { key: 'actions', label: '动作' },
  { key: 'triggers', label: '触发条件' },
]

/** 列表里一行在页面上的 id：刚保存的、在画面上点到的那一行靠它滚到看得见的地方。 */
function itemId(id: string): string {
  return `wka-item-${id}`
}

/** 行尾的小图标按钮。pressed：开关那样的按钮现在是不是按下的。 */
function Tool({ label, title, danger, pressed, disabled, onClick, children }: {
  /** 读屏读的：对哪个动作、哪个触发条件做什么 */
  label: string
  /** 鼠标停上去写的 */
  title: string
  danger?: boolean
  pressed?: boolean
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button type="button" className={`wka-tool${danger ? ' wka-tool-danger' : ''}`} aria-label={label} title={title}
      aria-pressed={pressed} disabled={disabled} onClick={onClick}>
      {children}
    </button>
  )
}

/** 删除之前再问一句，出现在要删的那一行下面；焦点先落在「取消」上。 */
function Confirm({ children, saving, onYes, onNo }: {
  children: ReactNode
  saving: boolean
  onYes: () => void
  onNo: () => void
}) {
  return (
    <div className="wka-confirm" role="group" aria-label="确认删除">
      <span>{children}</span>
      <button type="button" className="mg-btn mg-small mg-secondary" autoFocus onClick={onNo}>取消</button>
      <button type="button" className="mg-btn mg-small mg-danger" disabled={saving} onClick={onYes}>删除</button>
    </div>
  )
}

/**
 * 一个触发条件：开关、什么时候、现在满不满足、歇多久。按动作看时它列在自己的动作下面；按先后看时前面有
 * 序号，后面写着执行哪个动作，可以上下挪。
 */
function TriggerLine({ trigger, flowName, state, order, saving, firing, flash, confirming, onToggle, onEdit, onAsk, onRemove, onCancel }: {
  trigger: WhackTrigger
  /** 它执行的动作的名字 */
  flowName: string
  /** 现在满不满足；null：没有连接，看不出来 */
  state: { tone: TriggerTone; text: string } | null
  /** 按先后看的那一页才有：第几个、一共几个、怎么挪 */
  order?: { index: number; count: number; onMove: (delta: number) => void }
  saving: boolean
  /** 正在执行的动作是它启动的 */
  firing: boolean
  flash: boolean
  /** 正在问要不要删它 */
  confirming: boolean
  onToggle: () => void
  onEdit: () => void
  onAsk: () => void
  onRemove: () => void
  onCancel: () => void
}) {
  const summary = triggerSummary(trigger)
  return (
    <li id={itemId(trigger.id)}
      className={`wka-trigger${trigger.enabled ? '' : ' wka-off'}${firing ? ' wka-running' : ''}${flash ? ' wka-flash' : ''}`}>
      <div className="wka-row">
        {order && <span className="wka-order" aria-hidden="true">{order.index + 1}</span>}
        <label className="wka-switch" title={trigger.enabled ? '开着：点击进行中，条件满足就执行动作' : '关着：不会执行动作'}>
          <input type="checkbox" role="switch" checked={trigger.enabled} disabled={saving}
            aria-label={`${summary}时执行「${flowName}」：启用`} onChange={onToggle} />
        </label>
        <div className="wka-body">
          <strong className="wka-when">
            <span>{summary}</span>
            {order && (
              // 箭头和动作的名字不拆开；名字太长就截断，鼠标停上去看全名
              <span className="wka-then">
                <ArrowRight size={13} aria-label="就执行" />
                <span className="wk-trigger-flow" title={flowName}>{flowName}</span>
              </span>
            )}
          </strong>
          <p>
            {state && <span className={`wk-trigger-state wk-trigger-${state.tone}`}>{state.text}</span>}
            {state && ' · '}
            {triggerRest(trigger)}
          </p>
        </div>
        <div className="wka-tools">
          <Tool label={`编辑触发条件：${summary}`} title="编辑" disabled={saving} onClick={onEdit}><Pencil size={14} /></Tool>
          {order && (
            <>
              <Tool label={`第 ${order.index + 1} 个触发条件上移`} title="上移：几个触发条件同时到期时，靠前的先执行"
                disabled={saving || order.index === 0} onClick={() => order.onMove(-1)}>
                <ArrowUp size={14} />
              </Tool>
              <Tool label={`第 ${order.index + 1} 个触发条件下移`} title="下移"
                disabled={saving || order.index === order.count - 1} onClick={() => order.onMove(1)}>
                <ArrowDown size={14} />
              </Tool>
            </>
          )}
          <Tool danger label={`删除触发条件：${summary}`} title="删除" disabled={saving} onClick={onAsk}><Trash2 size={14} /></Tool>
        </div>
      </div>
      {confirming && <Confirm saving={saving} onYes={onRemove} onNo={onCancel}>删除这个触发条件？</Confirm>}
    </li>
  )
}

/**
 * 「来财动作」页右边的清单，两种看法。按动作：一行一个动作，行首的圆钮现在就执行一次，行尾是放不放快捷按钮、
 * 加触发条件、复制、编辑、删除；它的触发条件列在它下面。按触发条件：全部触发条件按先后排，同时到期时靠前的
 * 先执行，在这里调先后。清单在面板里滚动，页签、「新建」和底下的一条说明一直看得见。
 */
export function ActionBook({
  book, whack, saving, tab, ordering, lit, flash, onTab, onPoint, onRun, onNewFlow, onEditFlow, onCopyFlow, onRemoveFlow,
  onTogglePin, onNewTrigger, onEditTrigger, onToggleTrigger, onMoveTrigger, onRemoveTrigger,
}: {
  /** 全部动作和触发条件；null：还在读 */
  book: WhackFlowBook | null
  whack: WhackStatus | null
  saving: boolean
  tab: BookTab
  /** 刚下令、后端还没回话的那个动作 */
  ordering: string | null
  /** 画面上正指着、拖着它的快捷按钮的那个动作 */
  lit: string | null
  /** 刚保存的、在画面上点到的那一行（动作或触发条件的 id）：滚到看得见的地方，闪一下 */
  flash: string | null
  onTab: (tab: BookTab) => void
  /** 指针停在哪个动作上：画面上它的快捷按钮跟着突出；null：离开了 */
  onPoint: (flowId: string | null) => void
  onRun: (flow: WhackFlow) => void
  onNewFlow: () => void
  onEditFlow: (flow: WhackFlow) => void
  onCopyFlow: (flow: WhackFlow) => void
  onRemoveFlow: (flow: WhackFlow) => void
  /** 把它的快捷按钮放到画面上，或拿掉 */
  onTogglePin: (flow: WhackFlow) => void
  /** 新建一个触发条件，先绑定这个动作 */
  onNewTrigger: (flowId: string) => void
  onEditTrigger: (trigger: WhackTrigger) => void
  onToggleTrigger: (trigger: WhackTrigger) => void
  onMoveTrigger: (index: number, delta: number) => void
  onRemoveTrigger: (trigger: WhackTrigger) => void
}) {
  /** 正在问要不要删的那一个（动作或触发条件的 id） */
  const [confirming, setConfirming] = useState<string | null>(null)
  const tabRefs = useRef<Partial<Record<BookTab, HTMLButtonElement | null>>>({})

  const flows = book?.flows ?? []
  const triggers = book?.triggers ?? []
  const connected = whack?.state === 'connected'
  const running = whack?.flow ?? null
  const flowsFull = flows.length >= MAX_FLOWS
  const triggersFull = triggers.length >= MAX_TRIGGERS
  const counts: Record<BookTab, number> = { actions: flows.length, triggers: triggers.length }

  useEffect(() => {
    if (flash) document.getElementById(itemId(flash))?.scrollIntoView({ block: 'nearest' })
  }, [flash, tab])

  function open(next: BookTab) {
    setConfirming(null)
    onTab(next)
  }

  function onTabKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
    event.preventDefault()
    const next = tab === 'actions' ? 'triggers' : 'actions'
    open(next)
    tabRefs.current[next]?.focus()
  }

  function line(trigger: WhackTrigger, order?: { index: number; count: number; onMove: (delta: number) => void }) {
    const flowName = flows.find(flow => flow.id === trigger.flowId)?.name ?? '（动作不在了）'
    return (
      <TriggerLine key={trigger.id} trigger={trigger} flowName={flowName} order={order} saving={saving}
        state={triggerStateText(whack?.triggers.find(entry => entry.id === trigger.id), connected)}
        firing={running?.triggerId === trigger.id} flash={flash === trigger.id} confirming={confirming === trigger.id}
        onToggle={() => onToggleTrigger(trigger)} onEdit={() => onEditTrigger(trigger)}
        onAsk={() => setConfirming(trigger.id)} onCancel={() => setConfirming(null)}
        onRemove={() => { setConfirming(null); onRemoveTrigger(trigger) }} />
    )
  }

  let content: ReactNode
  /** 清单底下一直看得见的一条说明 */
  let note: ReactNode = null
  if (book === null) {
    content = <p className="wk-muted wka-pad">正在读取动作和触发条件…</p>
  } else if (tab === 'actions' && flows.length === 0) {
    content = (
      <div className="wka-empty">
        <Workflow size={24} aria-hidden="true" />
        <p>
          {'还没有动作。动作是设备上的一串固定操作：点击、滑动、返回键、等待。点「新建动作」把步骤一步一步加上，'
            + '可以在画面上选点，也可以点「录制」直接在画面上操作一遍（比如点一下游戏里的「换房间」，或倍率旁边的箭头）。'
            + '存好以后可以手动执行，也可以加触发条件自动执行。'}
        </p>
        <button type="button" className="mg-btn mg-small mg-primary" disabled={saving} onClick={onNewFlow}>
          <Plus size={14} />新建动作
        </button>
      </div>
    )
  } else if (tab === 'actions') {
    content = (
      <ol className="wka-list">
        {flows.map(flow => {
          const bound = triggersOf(triggers, flow.id)
          const blocked = runBlocked(flow, whack)
          const misfit = whack?.frame && flowHasPoints(flow) && !flowFits(flow, whack.frame)
          const runningHere = running?.flowId === flow.id
          const pinned = flow.button !== null
          return (
            <li key={flow.id} id={itemId(flow.id)}
              className={`wka-action${runningHere ? ' wka-running' : ''}${lit === flow.id ? ' wka-lit' : ''}${flash === flow.id ? ' wka-flash' : ''}`}
              onPointerEnter={() => onPoint(flow.id)} onPointerLeave={() => onPoint(null)}
              onFocus={() => onPoint(flow.id)}
              // 行里的按钮在保存时变灰，焦点就丢了：指针还在这一行上的不算离开
              onBlur={event => { if (!event.currentTarget.matches(':hover')) onPoint(null) }}>
              <div className="wka-row">
                <button type="button" className="wka-run" disabled={blocked !== undefined || ordering !== null}
                  aria-label={`执行动作「${flow.name}」`}
                  title={blocked ?? '现在执行一次；点击进行中会等正在进行的那次点击做完'} onClick={() => onRun(flow)}>
                  {ordering === flow.id || runningHere ? <LoaderCircle size={15} className="wk-spin" /> : <Play size={14} />}
                </button>
                <div className="wka-body">
                  <strong>{flow.name}</strong>
                  <p>{flowMeta(flow, bound.length)}</p>
                  {misfit && (
                    <p className="wk-flow-warn">
                      <TriangleAlert size={13} />点是在 {flow.frameWidth}×{flow.frameHeight} 的画面上选的，和现在的画面比例不同，不会执行
                    </p>
                  )}
                </div>
                <div className="wka-tools">
                  <Tool pressed={pinned} disabled={saving} label={`动作「${flow.name}」的快捷按钮放在画面上`}
                    title={pinned
                      ? '快捷按钮在实时画面上（在这一页拖到顺手的位置，在「来财」页点一下就执行）。点一下拿掉'
                      : '在实时画面上放一个写着动作名字的快捷按钮：在这一页拖到顺手的位置，在「来财」页点一下就执行'}
                    onClick={() => onTogglePin(flow)}>
                    <Pin size={15} />
                  </Tool>
                  <Tool disabled={saving || triggersFull} label={`给动作「${flow.name}」加触发条件`}
                    title={triggersFull ? `最多 ${MAX_TRIGGERS} 个触发条件` : '加触发条件：设置什么情况下自动执行这个动作'}
                    onClick={() => onNewTrigger(flow.id)}>
                    <Zap size={15} /><Plus size={9} strokeWidth={3} className="wka-plus" aria-hidden="true" />
                  </Tool>
                  <Tool disabled={saving || flowsFull} label={`复制动作「${flow.name}」`}
                    title={flowsFull ? `最多 ${MAX_FLOWS} 个动作` : '复制成新动作'} onClick={() => onCopyFlow(flow)}>
                    <Copy size={14} />
                  </Tool>
                  {/* 编辑、删除排在最后：和下面触发条件的那两个对齐成两列 */}
                  <Tool disabled={saving} label={`编辑动作「${flow.name}」`} title="编辑" onClick={() => onEditFlow(flow)}>
                    <Pencil size={14} />
                  </Tool>
                  <Tool danger disabled={saving} label={`删除动作「${flow.name}」`} title="删除" onClick={() => setConfirming(flow.id)}>
                    <Trash2 size={14} />
                  </Tool>
                </div>
              </div>
              {confirming === flow.id && (
                <Confirm saving={saving} onNo={() => setConfirming(null)}
                  onYes={() => { setConfirming(null); onRemoveFlow(flow) }}>
                  删除「{flow.name}」{bound.length > 0 ? `和绑定它的 ${bound.length} 个触发条件` : ''}？
                </Confirm>
              )}
              {bound.length > 0 && <ul className="wka-bound" aria-label={`「${flow.name}」的触发条件`}>{bound.map(trigger => line(trigger))}</ul>}
            </li>
          )
        })}
      </ol>
    )
    note = (
      <p className="wka-note wka-legend">
        <span><Play size={11} aria-hidden="true" />现在执行一次</span>
        <span><Pin size={12} aria-hidden="true" />把快捷按钮放到画面上</span>
        <span><Zap size={12} aria-hidden="true" />加触发条件，条件满足时自动执行</span>
      </p>
    )
  } else if (triggers.length === 0) {
    content = (
      <div className="wka-empty">
        <Zap size={24} aria-hidden="true" />
        <p>
          {flows.length === 0
            ? '还没有触发条件。先建一个动作，再给它加触发条件。'
            : '还没有触发条件：动作都只手动执行。条件可以是看到（或看不到）某些类别、桌上有没有别的玩家、'
              + '别的玩家的倍率、自己的倍率、自己的余额，几个条件可以同时要求。'}
        </p>
        {flows.length === 0 ? (
          <button type="button" className="mg-btn mg-small mg-secondary" onClick={() => open('actions')}>去建动作</button>
        ) : (
          <button type="button" className="mg-btn mg-small mg-primary" disabled={saving} onClick={() => onNewTrigger(flows[0].id)}>
            <Plus size={14} />新建触发条件
          </button>
        )}
      </div>
    )
  } else {
    content = (
      <ol className="wka-list">
        {triggers.map((trigger, index) => line(trigger, {
          index, count: triggers.length, onMove: delta => onMoveTrigger(index, delta),
        }))}
      </ol>
    )
    note = (
      <p className="wka-note">
        {'只在「开始点击」之后才会触发，动作执行期间不点地鼠。几个同时到期时靠前的先执行，用箭头调先后。'
          + '每一行写着条件现在满不满足，没开的也写：可以先看看对不对再打开。'}
      </p>
    )
  }

  return (
    <section className="mg-panel wka-panel" aria-label="动作和触发条件">
      <div className="wka-head">
        <div className="segmented wka-tabs" role="tablist" aria-label="按动作看，还是按触发条件的先后看" onKeyDown={onTabKey}>
          {TABS.map(entry => {
            const selected = entry.key === tab
            return (
              <button key={entry.key} ref={element => { tabRefs.current[entry.key] = element }} type="button" role="tab"
                id={`wka-tab-${entry.key}`} aria-selected={selected} aria-controls={selected ? 'wka-tabpanel' : undefined}
                tabIndex={selected ? 0 : -1} className={selected ? 'selected' : undefined} onClick={() => open(entry.key)}>
                {entry.label}
                {book !== null && <small aria-label={`${counts[entry.key]} 个`}>{counts[entry.key]}</small>}
              </button>
            )
          })}
        </div>
        {tab === 'actions' ? (
          <button type="button" className="mg-btn mg-small mg-primary" disabled={book === null || flowsFull || saving}
            title={flowsFull ? `最多 ${MAX_FLOWS} 个动作` : undefined} onClick={onNewFlow}>
            <Plus size={14} />新建动作
          </button>
        ) : (
          <button type="button" className="mg-btn mg-small mg-primary"
            disabled={book === null || flows.length === 0 || triggersFull || saving}
            title={flows.length === 0 ? '先建一个动作' : triggersFull ? `最多 ${MAX_TRIGGERS} 个触发条件` : undefined}
            onClick={() => onNewTrigger(flows[0].id)}>
            <Plus size={14} />新建触发条件
          </button>
        )}
      </div>
      <div className="wka-scroll" role="tabpanel" id="wka-tabpanel" aria-labelledby={`wka-tab-${tab}`}>
        {content}
      </div>
      {note}
    </section>
  )
}
