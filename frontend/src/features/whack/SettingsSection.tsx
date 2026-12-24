import {
  useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type MouseEvent, type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react'
import { ChevronRight, CircleCheck, CircleHelp, LoaderCircle, RotateCcw, Save, TriangleAlert, Undo2 } from 'lucide-react'
import {
  FRACTION_KEYS, KEYFRAME_MODE_LABELS, KEYFRAME_MODES, REASON_LABELS, STAKE_METHOD_LABELS, STAKE_METHODS,
  UNCERTAIN_REASONS, WHACK_STAKES, getWhackConfig, putWhackConfig, resetWhackConfig, stakeText, type WhackClass,
  type WhackConfigState, type WhackKeyframeMode, type WhackNumberKey, type WhackStakeMethod,
  type WhackUncertainReason,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { SettingsClasses } from './SettingsClasses'
import {
  LOWCONF_SKIP_FIELD_ID, NO_EDITS, PARAM_SECTIONS, SETTINGS_TABS, STAKE_FIELD_IDS, UNCERTAIN_FIELD_IDS, buildPatch,
  editsAfterSave, firstInvalid, groupClasses,
  lowconfBandProblem, markTabs, paramFieldId, paramStep, pickedLowconfSkip, pickedUncertainReasons, settleLife,
  settleText, settleWait, shownNumber, stakeProblem, totalMark, typedNumber,
  withDefault, withKeyframes, withLife, withLowconf, withLowconfSkip, withLowconfSkipClass, withRole, withStakeAuto,
  withStakeBoss, withStakeDragon, withStakeLow, withStakeMethod, withText, withUncertainFrames, withUncertainReason,
  withUncertainReasons, withWait, withoutUnreadable,
  type ClassGroup, type ParamField, type ParamSection, type SettingsEdits, type SettingsTab, type TypedNumber,
} from './settings'

const TAB_KEY = 'yolo26-annotation.whack-settings-tab'
/** 「已保存」 stays this long. */
const DONE_MS = 2600

function loadTab(): SettingsTab {
  try {
    const saved = window.localStorage.getItem(TAB_KEY)
    return SETTINGS_TABS.find(entry => entry.key === saved)?.key ?? 'tap'
  } catch {
    return 'tap'
  }
}

function saveTab(tab: SettingsTab): void {
  try {
    window.localStorage.setItem(TAB_KEY, tab)
  } catch {
    // Private mode or full storage: the page is simply not remembered
  }
}

/** The page of the parameters panel that opens when it is drawn next (from another page of the app, say). */
export function showSettingsTab(tab: SettingsTab): void {
  saveTab(tab)
}

/** A field that may sit in a group folded shut: opened, then given the keyboard. */
function focusField(id: string): void {
  const element = document.getElementById(id)
  element?.closest('details')?.setAttribute('open', '')
  element?.focus()
}

/**
 * 一行参数的说明只在键盘停在这一行时展开（:focus-within）。鼠标按下这一行以外的地方，键盘一离开，说明马上收起，下面的
 * 东西整体上移：抬起时要点的已经不在鼠标底下，这一下就点空了（比如下一行的名字、下一节的「规则」）。按下时把这一行的
 * 高度定住，这一下点完再放开：说明照样收起，只是空出的地方晚一点才合上。
 */
function holdFocusedRow(event: ReactPointerEvent<HTMLElement>): void {
  const focused = document.activeElement
  const row = focused instanceof HTMLElement ? focused.closest<HTMLElement>('.wk-param') : null
  if (row === null || !event.currentTarget.contains(row) || row.contains(event.target as Node)) return
  row.style.minHeight = `${row.getBoundingClientRect().height}px`
  const release = () => {
    window.removeEventListener('pointerup', release, true)
    window.removeEventListener('pointercancel', release, true)
    // 点击在抬起之后才派发：等它派发完再放开
    window.setTimeout(() => { row.style.minHeight = '' }, 0)
  }
  window.addEventListener('pointerup', release, true)
  window.addEventListener('pointercancel', release, true)
}

/**
 * One number on one line; what it is for, its default and its range show while it has the keyboard, and stay
 * while it cannot be saved as typed.
 */
function ParamRow({ field, state, text, onText, onSettle, onDefault }: {
  field: ParamField
  state: WhackConfigState
  /** As typed; undefined while untouched. */
  text: string | undefined
  onText: (key: WhackNumberKey, text: string) => void
  onSettle: (key: WhackNumberKey) => void
  onDefault: (key: WhackNumberKey) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const key = field.key
  const id = paramFieldId(key)
  const limits = state.limits[key]
  const typed: TypedNumber = text === undefined ? { kind: 'same' } : typedNumber(key, text, state)
  const fallback = state.defaults[key]
  // What it would be once saved; null while what is typed is no number
  const next = typed.kind === 'invalid' ? null : typed.kind === 'same' ? state.config[key] : typed.value
  const flag = typed.kind === 'invalid' ? ' wk-param-bad' : typed.kind === 'adjusted' ? ' wk-param-warn' : ''
  return (
    <div className={`wk-param${typed.kind === 'same' ? '' : ' wk-param-edited'}${flag}`}>
      <div className="wk-param-row">
        <span className="wk-param-name">
          <label htmlFor={id}>{field.label}</label>
          {next !== fallback && (
            <button type="button" className="wk-param-reset" title={`改回默认的 ${shownNumber(fallback, key)}`}
              aria-label={`「${field.label}」改回默认的 ${shownNumber(fallback, key)}`}
              // The field keeps the keyboard: its line stays open, so nothing moves under the pointer
              onMouseDown={event => event.preventDefault()}
              onClick={() => { onDefault(key); input.current?.focus() }}>
              <Undo2 size={13} />
            </button>
          )}
        </span>
        <span className="wk-param-field">
          <input
            ref={input}
            id={id}
            type="number"
            inputMode={FRACTION_KEYS.has(key) ? 'decimal' : 'numeric'}
            min={limits?.[0]}
            max={limits?.[1]}
            step={paramStep(field)}
            value={text ?? shownNumber(state.config[key], key)}
            aria-invalid={typed.kind === 'invalid'}
            aria-describedby={`${id}-help`}
            onChange={event => onText(key, event.target.value)}
            onBlur={() => onSettle(key)}
          />
          <span className="wk-param-unit">{field.unit ?? ''}</span>
        </span>
      </div>
      <p className="wk-param-help" id={`${id}-help`}>
        {typed.kind === 'invalid' && <strong>要填一个数字。</strong>}
        {typed.kind === 'adjusted' && <strong>保存时改成 {shownNumber(typed.value, key)}。</strong>}
        {field.hint ? `${field.hint}。` : ''}默认 {shownNumber(fallback, key)}
        {limits ? `，范围 ${shownNumber(limits[0], key)}–${shownNumber(limits[1], key)}` : ''}
      </p>
    </div>
  )
}

function KeyframesRow({ state, picked, onPick }: {
  state: WhackConfigState
  /** null while untouched. */
  picked: WhackKeyframeMode | null
  onPick: (mode: WhackKeyframeMode) => void
}) {
  const id = 'wk-param-keyframes'
  return (
    <div className={`wk-param${picked === null ? '' : ' wk-param-edited'}`}>
      <div className="wk-param-row">
        <span className="wk-param-name"><label htmlFor={id}>关键帧截图</label></span>
        <select id={id} className="wk-param-select" value={picked ?? state.config.keyframes} aria-describedby={`${id}-help`}
          onChange={event => onPick(event.target.value as WhackKeyframeMode)}>
          {KEYFRAME_MODES.map(mode => <option key={mode} value={mode}>{KEYFRAME_MODE_LABELS[mode]}</option>)}
        </select>
      </div>
      <p className="wk-param-help" id={`${id}-help`}>
        出现、最后一帧和特效三张，存在数据目录 keyframes 下，在「来财数据」页的「自动截图」里看。
        拿去标注的画面由下面的「不确定的画面」管，和这里各管各的。默认「{KEYFRAME_MODE_LABELS[state.defaults.keyframes]}」
      </p>
    </div>
  )
}

function LowconfRow({ state, picked, onPick }: {
  state: WhackConfigState
  /** null while untouched. */
  picked: boolean | null
  onPick: (on: boolean) => void
}) {
  const id = 'wk-param-lowconf'
  const label = (on: boolean) => on ? '自动存' : '不存'
  return (
    <div className={`wk-param${picked === null ? '' : ' wk-param-edited'}`}>
      <div className="wk-param-row">
        <span className="wk-param-name"><label htmlFor={id}>点击时存截图</label></span>
        <select id={id} className="wk-param-select" value={(picked ?? state.config.lowconf) ? 'on' : 'off'}
          aria-describedby={`${id}-help`} onChange={event => onPick(event.target.value === 'on')}>
          <option value="on">{label(true)}</option>
          <option value="off">{label(false)}</option>
        </select>
      </div>
      <p className="wk-param-help" id={`${id}-help`}>
        模型拿不准的原始画面存进当前保存位置，用来标注、再训练。默认「{label(state.defaults.lowconf)}」
      </p>
    </div>
  )
}

/** One setting picked from a few: its line, and what it is for while it has the keyboard. */
function ChoiceRow<T extends string | number>({ id, label, value, options, edited, invalid, help, onPick }: {
  id: string
  label: string
  /** As it would be saved. */
  value: T
  options: readonly { value: T; label: string }[]
  /** Picked and not saved yet. */
  edited: boolean
  /** It cannot be saved as picked. */
  invalid?: boolean
  help: string
  onPick: (value: T) => void
}) {
  return (
    <div className={`wk-param${edited ? ' wk-param-edited' : ''}${invalid ? ' wk-param-bad' : ''}`}>
      <div className="wk-param-row">
        <span className="wk-param-name"><label htmlFor={id}>{label}</label></span>
        <select id={id} className="wk-param-select" value={String(value)} aria-invalid={invalid === true}
          aria-describedby={`${id}-help`}
          onChange={event => {
            const picked = options.find(option => String(option.value) === event.target.value)
            if (picked) onPick(picked.value)
          }}>
          {options.map(option => <option key={String(option.value)} value={String(option.value)}>{option.label}</option>)}
        </select>
      </div>
      <p className="wk-param-help" id={`${id}-help`}>{help}</p>
    </div>
  )
}

const ON_OFF: readonly { value: 'on' | 'off'; label: string }[] = [
  { value: 'on', label: '打开' }, { value: 'off', label: '关闭' },
]
/** 不确定的画面：点击时放不放。 */
const PUT_OPTIONS: readonly { value: 'on' | 'off'; label: string }[] = [
  { value: 'on', label: '自动放' }, { value: 'off', label: '不放' },
]
const STAKE_OPTIONS = WHACK_STAKES.map(stake => ({ value: stake, label: stakeText(stake) }))
const METHOD_OPTIONS = STAKE_METHODS.map(method => ({ value: method, label: STAKE_METHOD_LABELS[method] }))

/** 自动倍率 on or off, and the stakes it plays at（平时、独自打大怪时、龙头在场时）. */
function StakeRuleRows({ state, edits, problem, onAuto, onLow, onBoss, onDragon }: {
  state: WhackConfigState
  edits: SettingsEdits
  /** Why the two stakes do not go together; null when they do. */
  problem: string | null
  onAuto: (on: boolean) => void
  onLow: (stake: number) => void
  onBoss: (stake: number) => void
  onDragon: (stake: number) => void
}) {
  const { config, defaults } = state
  return (
    <>
      <ChoiceRow id={STAKE_FIELD_IDS.auto} label="点击时自动调倍率" options={ON_OFF} edited={edits.stakeAuto !== null}
        value={(edits.stakeAuto ?? config.stakeAuto) ? 'on' : 'off'} onPick={value => onAuto(value === 'on')}
        help={'按下面的规则点游戏里的倍率控件；关着的时候只管龙头（在场时调到「龙头在场时」那一档，走了调回原来的），'
          + `别的时候不动游戏里的倍率。默认「${defaults.stakeAuto ? '打开' : '关闭'}」`} />
      <ChoiceRow id={STAKE_FIELD_IDS.low} label="平时的倍率" options={STAKE_OPTIONS} edited={edits.stakeLow !== null}
        value={edits.stakeLow ?? config.stakeLow} onPick={onLow}
        help={`桌上有别的玩家、没有大怪在场、或者还不确定有没有别人时用它；小怪只在这一档点。默认 ${stakeText(defaults.stakeLow)}`} />
      <ChoiceRow id={STAKE_FIELD_IDS.boss} label="独自打大怪时" options={STAKE_OPTIONS} edited={edits.stakeBoss !== null}
        invalid={problem !== null} value={edits.stakeBoss ?? config.stakeBoss} onPick={onBoss}
        help={`桌上只有自己、又有大怪在场时调到这一档，这期间只点大怪。不能低于平时的倍率。默认 ${stakeText(defaults.stakeBoss)}`} />
      {problem !== null && <p className="mg-field-error wk-param-band" role="alert">{problem}</p>}
      <ChoiceRow id={STAKE_FIELD_IDS.dragon} label="龙头在场时" options={STAKE_OPTIONS} edited={edits.stakeDragon !== null}
        value={edits.stakeDragon ?? config.stakeDragon} onPick={onDragon}
        help={'「龙」的横幅之后进场的龙头用这一档打，不看桌上有没有别人；和上面两个谁高谁低都行。比平时的倍率高时同样要余额够'
          + '「余额至少是倍率的」那么多倍，不够就用够得着的一档。自动倍率关着时也用它：龙头出来就调到这一档，'
          + `走了调回它出来之前的倍率。默认 ${stakeText(defaults.stakeDragon)}`} />
    </>
  )
}

function StakeMethodRow({ state, picked, onPick }: {
  state: WhackConfigState
  /** null while untouched. */
  picked: WhackStakeMethod | null
  onPick: (method: WhackStakeMethod) => void
}) {
  return (
    <ChoiceRow id={STAKE_FIELD_IDS.method} label="切换方式" options={METHOD_OPTIONS} edited={picked !== null}
      value={picked ?? state.config.stakeMethod} onPick={onPick}
      help={`点箭头：倍率两边的箭头，一次一档。面板直选：点开倍率面板直接选，还没有在真机上验证过，没切成会改用箭头。`
        + `默认「${STAKE_METHOD_LABELS[state.defaults.stakeMethod]}」`} />
  )
}

/**
 * 不确定的画面：只放哪些原因的。一行一种，勾了的才放；默认勾的那几种（可能是模型漏认、认错造成的）单独一组，排在
 * 前面，其余的折叠着（一共十几种，全展开要占一屏多），标题上写着勾了几种；有勾上的就先展开。整组算一项改动：发出去的
 * 是整张列表。说明一直显示（别的参数是键盘在上面时才显示）：它排在勾选框上面，点一下才冒出来的话，会把勾选框从鼠标
 * 底下推开，这一下就点空了。
 */
function UncertainReasons({ state, edits, onToggle, onAll }: {
  state: WhackConfigState
  edits: SettingsEdits
  onToggle: (reason: WhackUncertainReason, on: boolean) => void
  /** 整组换成这些：改回默认时用。 */
  onAll: (reasons: readonly WhackUncertainReason[]) => void
}) {
  const id = UNCERTAIN_FIELD_IDS.reasons
  const picked = pickedUncertainReasons(edits, state)
  const fallback = state.defaults.uncertainReasons
  const asDefault = picked.length === fallback.length && fallback.every(reason => picked.includes(reason))
  const none = picked.length === 0
  // 鼠标按下时不把键盘从别的参数上拿走：那个参数的说明就不会在这一下之后收起，这一组也不会跟着往上一跳（照样勾得上、点得着）
  const keepFocus = (event: MouseEvent) => event.preventDefault()
  const common = UNCERTAIN_REASONS.filter(reason => fallback.includes(reason))
  const others = UNCERTAIN_REASONS.filter(reason => !fallback.includes(reason))
  const othersPicked = others.filter(reason => picked.includes(reason)).length
  const [othersOpen, setOthersOpen] = useState(othersPicked > 0)
  const box = (reason: WhackUncertainReason) => (
    <li key={reason}>
      <label onMouseDown={keepFocus}>
        <input type="checkbox" checked={picked.includes(reason)}
          onChange={event => onToggle(reason, event.target.checked)} />
        <span>{REASON_LABELS[reason]}</span>
      </label>
    </li>
  )
  return (
    <div id={id} role="group" aria-labelledby={`${id}-name`} aria-describedby={`${id}-help`}
      className={`wk-reasons${edits.uncertainReasons === null ? '' : ' wk-reasons-edited'}`}>
      <div className="wk-reasons-head">
        <span id={`${id}-name`}>只放这些原因的</span>
        {!asDefault && (
          <button type="button" className="wk-param-reset" title="改回默认勾的那几种"
            aria-label="「只放这些原因的」改回默认勾的那几种" onMouseDown={keepFocus}
            onClick={() => onAll(fallback)}>
            <Undo2 size={13} />
          </button>
        )}
        <small>勾了 {picked.length} / {UNCERTAIN_REASONS.length} 种</small>
      </div>
      {/* 一种都没勾时换成提醒，仍在同一个位置：下面的勾选框不跟着挪 */}
      <p className={`wk-param-help${none ? ' wk-reasons-none' : ''}`} id={`${id}-help`} aria-live="polite">
        {none
          ? '一种都没勾：点击时不会放，「把记录里的放进来」也放不进来。'
          : '点击时自动放、数据页的「把记录里的放进来」都只放勾了的原因。默认只勾第一组'}
      </p>
      {common.length > 0 && (
        <div role="group" aria-label="可能是模型漏认、认错造成的">
          <span className="wk-reasons-title">可能是模型漏认、认错造成的</span>
          <ul>{common.map(box)}</ul>
        </div>
      )}
      {others.length > 0 && (
        <details className="wk-reasons-more" open={othersOpen} onToggle={event => setOthersOpen(event.currentTarget.open)}>
          <summary>
            <ChevronRight size={14} className="wk-reasons-caret" aria-hidden="true" />
            <span>其余 {others.length} 种：多半和模型认得准不准无关</span>
            <small className={othersPicked > 0 ? 'wk-reasons-some' : undefined}>
              {othersPicked > 0 ? `勾了 ${othersPicked} 种` : '都没勾'}
            </small>
          </summary>
          <ul>{others.map(box)}</ul>
        </details>
      )}
    </div>
  )
}

/**
 * 要看的类型里的一组（小怪、大怪……）：折叠成一行，标题上写着勾了几类；有没勾的就先展开（默认每一类都勾着，
 * 没勾的才是改过的）。
 */
function WatchGroup({ group, skipped, box }: {
  group: ClassGroup
  /** 不看的类型：页面上没勾的那些。 */
  skipped: readonly string[]
  box: (entry: WhackClass) => ReactNode
}) {
  const total = group.entries.length
  const count = group.entries.filter(entry => !skipped.includes(entry.name)).length
  const [open, setOpen] = useState(count < total)
  return (
    <details className="wk-reasons-more" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>
        <ChevronRight size={14} className="wk-reasons-caret" aria-hidden="true" />
        <span>{group.title}（{total} 类）</span>
        <small className={count < total ? 'wk-reasons-some' : undefined}>
          {count === total ? '都勾了' : count > 0 ? `勾了 ${count} 类` : '都没勾'}
        </small>
      </summary>
      <ul>{group.entries.map(box)}</ul>
    </details>
  )
}

/**
 * 低置信度截图：只存这些类型拿不准的。页面上勾的是要看的类型，勾上才存（2026-12-24 用户要的：原来是「这些类型拿不准也
 * 不存」，勾上的不存，用户按「勾上才存」理解，结果存下的全是没勾的那些）。存的还是反过来的那一张：不看的类型
 * （lowconf_skip_classes），没勾的才记在里面，所以默认每一类都勾着，换了模型多出来的类别也是勾着的。
 * 模型的类别按作用分组（和「类别」页一样）；现在的模型里没有、之前没勾的单独列在最后，勾上、保存以后就不再留着。
 * 整组算一项改动：发出去的是整张列表。说明一直显示，理由和「只放这些原因的」一样：它排在勾选框上面，点一下才冒出来的话
 * 会把勾选框从鼠标底下推开。
 */
function LowconfClasses({ state, edits, onToggle, onAll }: {
  state: WhackConfigState
  edits: SettingsEdits
  /** 勾上（看）或去掉勾（不看）一类。 */
  onToggle: (name: string, watched: boolean) => void
  /** 不看的类型整组换成这些：改回默认时用。 */
  onAll: (skipped: readonly string[]) => void
}) {
  const id = LOWCONF_SKIP_FIELD_ID
  const title = '只存这些类型拿不准的'
  const skipped = pickedLowconfSkip(edits, state)
  const fallback = state.defaults.lowconfSkipClasses
  const asDefault = skipped.length === fallback.length && fallback.every(name => skipped.includes(name))
  const fallbackText = fallback.length === 0 ? '每一类都勾上' : `不勾${fallback.map(name => `「${name}」`).join('')}`
  const total = state.classes.length
  const watched = state.classes.filter(entry => !skipped.includes(entry.name)).length
  const none = total > 0 && watched === 0
  const known = new Set(state.classes.map(entry => entry.name))
  // 保存的也算上：勾上的那一类保存之前还在原处，不会从鼠标底下消失，还能把勾去掉
  const missing = [...new Set([...state.config.lowconfSkipClasses, ...skipped])].filter(name => !known.has(name))
  // 读不到模型的类别时数不出勾了几类，只说得出记着几类不看
  const countText = total === 0 ? (skipped.length === 0 ? '每一类都看' : `记着 ${skipped.length} 类不看`)
    : watched === total ? '每一类都看' : watched === 0 ? '一类都不看' : `只看 ${watched} / ${total} 类`
  // 鼠标按下时不把键盘从别的参数上拿走：那个参数的说明不会在这一下之后收起，这一组也不会跟着往上一跳
  const keepFocus = (event: MouseEvent) => event.preventDefault()
  const box = (name: string) => (
    <li key={name}>
      <label onMouseDown={keepFocus} title={name}>
        <input type="checkbox" checked={!skipped.includes(name)} onChange={event => onToggle(name, event.target.checked)} />
        <span>{name}</span>
      </label>
    </li>
  )
  return (
    <div id={id} role="group" aria-labelledby={`${id}-name`} aria-describedby={`${id}-help`}
      className={`wk-reasons wk-skip${edits.lowconfSkip === null ? '' : ' wk-reasons-edited'}`}>
      <div className="wk-reasons-head">
        <span id={`${id}-name`}>{title}</span>
        {!asDefault && (
          <button type="button" className="wk-param-reset" title={`改回默认：${fallbackText}`}
            aria-label={`「${title}」改回默认：${fallbackText}`} onMouseDown={keepFocus}
            onClick={() => onAll(fallback)}>
            <Undo2 size={13} />
          </button>
        )}
        <small>{countText}</small>
      </div>
      {/* 一类都没勾时换成提醒，仍在同一个位置：下面的勾选框不跟着挪 */}
      <p className={`wk-param-help${none ? ' wk-reasons-none' : ''}`} id={`${id}-help`} aria-live="polite">
        {none
          ? '一类都没勾：点击时一张低置信度截图都不会存。'
          : '勾上的类型，框的置信度落在上面的区间里才算拿不准、才存；没勾的类型拿不准也不存，也不占间隔和张数。'
            + `存下的是整张画面，里面没勾的类型的框照样是待确认的标注。默认「${fallbackText}」`}
      </p>
      {total === 0 && (
        <p className="wk-param-help wk-reasons-none">读不到模型的类别：确认默认模型存在，或先连接设备。</p>
      )}
      {groupClasses(state.classes).map(group => (
        <WatchGroup key={group.key} group={group} skipped={skipped} box={entry => box(entry.name)} />
      ))}
      {missing.length > 0 && (
        <div role="group" aria-label="现在的模型里没有的">
          <span className="wk-reasons-title">现在的模型里没有的（之前没勾，还记着；勾上保存后就不再留着）</span>
          <ul>{missing.map(name => box(name))}</ul>
        </div>
      )}
    </div>
  )
}

/** A heading and its numbers; the rules they belong to open from the heading. */
function Section({ section, children }: { section: ParamSection; children: ReactNode }) {
  return (
    <div className="wk-sec">
      {section.note ? (
        <details className="wk-sec-head">
          <summary><h3>{section.title}</h3><span><CircleHelp size={13} />规则</span></summary>
          <p className="wk-hint">{section.note}</p>
        </details>
      ) : (
        <div className="wk-sec-head"><h3>{section.title}</h3></div>
      )}
      {children}
    </div>
  )
}

/**
 * The tunables and what each class of the model does, on four pages inside one panel that scrolls on its own.
 * Nothing is sent until 保存参数; what is saved applies at once, also while tapping.
 */
export function SettingsSection({ model }: {
  /** The model connected: its classes are the ones listed, so they are read again when it changes. */
  model: string
}) {
  const [state, setState] = useState<WhackConfigState | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [edits, setEdits] = useState<SettingsEdits>(NO_EDITS)
  const [tab, setTab] = useState<SettingsTab>(loadTab)
  /** What is being sent: the changes, or the order to go back to the defaults. */
  const [busy, setBusy] = useState<'save' | 'reset' | null>(null)
  const [asking, setAsking] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const tabRefs = useRef<Partial<Record<SettingsTab, HTMLButtonElement | null>>>({})

  // What is typed and not saved stays: it sits on top of whatever is read
  useEffect(() => {
    const controller = new AbortController()
    getWhackConfig(controller.signal)
      .then(next => { setState(next); setProblem(null) })
      .catch(error => { if (!isAbort(error)) setProblem(errorMessage(error)) })
    return () => controller.abort()
  }, [model, attempt])

  useEffect(() => {
    if (done === null) return
    const timer = window.setTimeout(() => setDone(null), DONE_MS)
    return () => window.clearTimeout(timer)
  }, [done])

  if (!state) {
    return (
      <section className="mg-panel wk-params">
        <div className="mg-panel-heading"><div><h2>参数</h2></div></div>
        <div className="wk-panel-body">
          {problem === null ? <p className="wk-muted">正在读取参数…</p> : (
            <>
              <p className="wk-note wk-note-bad" role="alert">{problem}</p>
              <div className="wk-buttons">
                <button type="button" className="mg-btn mg-small mg-secondary"
                  onClick={() => { setProblem(null); setAttempt(value => value + 1) }}>
                  <RotateCcw size={14} />重试
                </button>
              </div>
            </>
          )}
        </div>
      </section>
    )
  }

  const current = state
  const marks = markTabs(edits, current)
  const total = totalMark(marks)
  const band = lowconfBandProblem(edits, current)
  const stakes = stakeProblem(edits, current)

  function open(next: SettingsTab) {
    // 离开类别页时框会卸载，打的不成数的字跟着没了：状态里的也去掉，回来时框里是保存的值
    if (tab === 'classes' && next !== 'classes') setEdits(now => withoutUnreadable(now))
    setTab(next)
    saveTab(next)
  }

  // Arrow keys move between the pages, as in any tab list
  function onTabKey(event: KeyboardEvent<HTMLDivElement>) {
    const index = SETTINGS_TABS.findIndex(entry => entry.key === tab)
    let next: number
    if (event.key === 'ArrowRight') next = (index + 1) % SETTINGS_TABS.length
    else if (event.key === 'ArrowLeft') next = (index - 1 + SETTINGS_TABS.length) % SETTINGS_TABS.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = SETTINGS_TABS.length - 1
    else return
    event.preventDefault()
    open(SETTINGS_TABS[next].key)
    tabRefs.current[SETTINGS_TABS[next].key]?.focus()
  }

  /** To the first setting that cannot be saved, on whichever page it is. */
  function locate() {
    const target = firstInvalid(edits, current)
    if (!target) return
    open(target.tab)
    // Once its page is drawn
    window.requestAnimationFrame(() => focusField(target.fieldId))
  }

  async function save(event: FormEvent) {
    event.preventDefault()
    if (busy !== null || asking) return
    if (total.invalid > 0) { locate(); return }
    const patch = buildPatch(edits, current)
    setFailure(null)
    if (Object.keys(patch).length === 0) { setEdits(NO_EDITS); return }
    const sent = edits
    setBusy('save')
    try {
      const next = await putWhackConfig(patch)
      setState(next)
      // 只去掉发出去、存下了的：请求在路上时又改的留着
      setEdits(now => editsAfterSave(now, sent, current, next))
      setDone('已保存，立即生效')
    } catch (error) {
      setFailure(errorMessage(error))
    } finally {
      setBusy(null)
    }
  }

  async function reset() {
    const sent = edits
    setBusy('reset')
    setAsking(false)
    setFailure(null)
    try {
      const next = await resetWhackConfig()
      setState(next)
      // 确认时没保存的改动按说好的丢掉；请求在路上时又改的留着
      setEdits(now => editsAfterSave(now, sent, current, next))
      setDone('已恢复默认')
    } catch (error) {
      setFailure(errorMessage(error))
    } finally {
      setBusy(null)
    }
  }

  const pending = total.changed + total.invalid

  return (
    <section className="mg-panel wk-params">
      <form noValidate onSubmit={event => void save(event)} onPointerDownCapture={holdFocusedRow}>
        <div className="mg-panel-heading">
          <div><h2>参数</h2></div>
          <button type="button" className="mg-text-button" disabled={busy !== null || asking} onClick={() => setAsking(true)}>
            <RotateCcw size={14} />恢复默认
          </button>
        </div>

        <div className="wk-params-nav">
          <div className="segmented" role="tablist" aria-label="参数分类" onKeyDown={onTabKey}>
            {SETTINGS_TABS.map(entry => {
              const selected = entry.key === tab
              const mark = marks[entry.key]
              const note = mark.invalid > 0 ? `，${mark.invalid} 项填得不对` : mark.changed > 0 ? `，${mark.changed} 项未保存` : ''
              return (
                <button key={entry.key} ref={element => { tabRefs.current[entry.key] = element }} type="button"
                  role="tab" id={`wk-params-tab-${entry.key}`} aria-selected={selected} aria-label={`${entry.label}${note}`}
                  aria-controls={selected ? 'wk-params-panel' : undefined} tabIndex={selected ? 0 : -1}
                  className={selected ? 'selected' : undefined} onClick={() => open(entry.key)}>
                  {entry.label}
                  {note && <span className={`wk-tab-dot${mark.invalid > 0 ? ' wk-tab-dot-bad' : ''}`} aria-hidden="true" />}
                </button>
              )
            })}
          </div>
        </div>

        {/* A page starts at its top: keyed, so each has its own scroll */}
        <div key={tab} className="wk-params-body" role="tabpanel" id="wk-params-panel" aria-labelledby={`wk-params-tab-${tab}`}>
          {tab === 'classes' ? (
            <SettingsClasses
              state={current}
              edits={edits}
              onRole={(entry, role) => setEdits(now => withRole(now, entry, role))}
              onLife={(name, text) => setEdits(now => withLife(now, name, text))}
              onSettleLife={name => setEdits(now => settleLife(now, name, current))}
              onWait={(name, text) => setEdits(now => withWait(now, name, text))}
              onSettleWait={name => setEdits(now => settleWait(now, name, current))}
            />
          ) : PARAM_SECTIONS[tab].map(section => (
            <Section key={section.title} section={section}>
              {section.lowconf && (
                <LowconfRow state={current} picked={edits.lowconf}
                  onPick={on => setEdits(now => withLowconf(now, on, current))} />
              )}
              {section.uncertain && (
                <ChoiceRow id={UNCERTAIN_FIELD_IDS.on} label="点击时放画面" options={PUT_OPTIONS}
                  edited={edits.uncertainFrames !== null}
                  value={(edits.uncertainFrames ?? current.config.uncertainFrames) ? 'on' : 'off'}
                  onPick={value => setEdits(now => withUncertainFrames(now, value === 'on', current))}
                  help={'记成不确定、原因在下面勾了的动物，把它的原始画面（不带框）放进当前保存位置，用来标注、再训练。'
                    + '选「不放」时，下面勾的原因仍然管数据页的「把记录里的放进来」。'
                    + `默认「${current.defaults.uncertainFrames ? '自动放' : '不放'}」`} />
              )}
              {section.stake === 'rule' && (
                <StakeRuleRows state={current} edits={edits} problem={stakes}
                  onAuto={on => setEdits(now => withStakeAuto(now, on, current))}
                  onLow={stake => setEdits(now => withStakeLow(now, stake, current))}
                  onBoss={stake => setEdits(now => withStakeBoss(now, stake, current))}
                  onDragon={stake => setEdits(now => withStakeDragon(now, stake, current))} />
              )}
              {section.stake === 'method' && (
                <StakeMethodRow state={current} picked={edits.stakeMethod}
                  onPick={method => setEdits(now => withStakeMethod(now, method, current))} />
              )}
              {section.fields.map(field => (
                <ParamRow
                  key={field.key}
                  field={field}
                  state={current}
                  text={edits.texts[field.key]}
                  onText={(key, text) => setEdits(now => withText(now, key, text))}
                  onSettle={key => setEdits(now => settleText(now, key, current))}
                  onDefault={key => setEdits(now => withDefault(now, key, current))}
                />
              ))}
              {section.keyframes && (
                <KeyframesRow state={current} picked={edits.keyframes}
                  onPick={mode => setEdits(now => withKeyframes(now, mode, current))} />
              )}
              {section.lowconf && band !== null && <p className="mg-field-error wk-param-band" role="alert">{band}</p>}
              {section.lowconf && (
                <LowconfClasses state={current} edits={edits}
                  onToggle={(name, watched) => setEdits(now => withLowconfSkipClass(now, name, !watched, current))}
                  onAll={skipped => setEdits(now => withLowconfSkip(now, skipped, current))} />
              )}
              {section.uncertain && (
                <UncertainReasons state={current} edits={edits}
                  onToggle={(reason, on) => setEdits(now => withUncertainReason(now, reason, on, current))}
                  onAll={reasons => setEdits(now => withUncertainReasons(now, reasons, current))} />
              )}
            </Section>
          ))}
        </div>

        {asking ? (
          <div className="wk-params-foot wk-params-ask">
            <p>全部数字、关键帧截图、低置信度截图（开关和勾选的类型）、不确定的画面（开关和勾选的原因）、自动倍率、类别的作用、出场时长和出来后先等都恢复默认？没保存的修改也会丢掉。</p>
            <span className="wk-params-actions">
              <button type="button" className="mg-btn mg-small mg-secondary" onClick={() => setAsking(false)}>取消</button>
              <button type="button" className="mg-btn mg-small mg-danger" onClick={() => void reset()}>恢复默认</button>
            </span>
          </div>
        ) : busy === 'reset' ? (
          <div className="wk-params-foot wk-params-done" role="status"><LoaderCircle size={15} className="wk-spin" />正在恢复默认…</div>
        ) : pending > 0 ? (
          <div className="wk-params-foot">
            {failure && <p className="mg-field-error wk-params-failure" role="alert">{failure}</p>}
            {/* 保存的请求在路上时又改了几项：存下的照样说一声，下面写着还有几项没保存 */}
            {done && <p className="wk-params-saved" role="status"><CircleCheck size={14} />{done}</p>}
            {total.invalid > 0 ? (
              <button type="button" className="wk-params-count wk-params-count-bad" title="去看第一处" onClick={locate}>
                <TriangleAlert size={14} />{total.invalid} 项填得不对
              </button>
            ) : (
              <span className="wk-params-count" role="status">{total.changed} 项未保存</span>
            )}
            <span className="wk-params-actions">
              <button type="button" className="mg-btn mg-small mg-secondary" disabled={busy !== null}
                onClick={() => { setEdits(NO_EDITS); setFailure(null) }}>放弃</button>
              <button type="submit" className="mg-btn mg-small mg-primary" disabled={busy !== null || total.invalid > 0}>
                {busy === 'save' ? <LoaderCircle size={14} className="wk-spin" /> : <Save size={14} />}保存参数
              </button>
            </span>
          </div>
        ) : failure ? (
          <div className="wk-params-foot"><p className="mg-field-error wk-params-failure" role="alert">{failure}</p></div>
        ) : done ? (
          <div className="wk-params-foot wk-params-done" role="status"><CircleCheck size={15} />{done}</div>
        ) : null}
      </form>
    </section>
  )
}
