import type { ReactNode } from 'react'
import { ArrowDown, ArrowUp, Trash2 } from 'lucide-react'
import { stakeText } from '../../entities/whack'
import {
  COUNT_MAX, REPEAT_LABEL, STEP_MAX, STREAK_LABELS, THEN_CHOICES, THEN_CHOICE_LABELS, WHEN_GROUPS, WHEN_KIND_LABELS,
  WHEN_LINES, WHEN_LINE_LABELS, WHEN_OPS, WHEN_OP_LABELS, WHEN_VALUE_UNITS, changeThenChoice, changeWhenKind,
  isCompareWhen, isCountWhen, isTotalWhen, lineOf, stakesWithin, thenChoiceOf, withLine,
  type ReplayLine, type ReplayOp, type ReplayPlan, type ReplayRule, type ReplayThen, type ReplayThenChoice,
  type ReplayValueKind, type ReplayWhen, type ReplayWhenKind,
} from '../../entities/whack-replay'
import { NumberField } from '../whack'
import {
  VALUE_LABELS, firesText, isStairs, parseAmount, parseStep, parseWhole, ruleTitle, stakeChoices, valueBounds,
  withStepSize,
} from './editor'
import './editor.css'

/** 条件里的那个数（倍数、下数、次数、金额）和它的单位；连同前面的字或下拉，这几样不拆开折行。 */
function ValueField({ which, when, kind, lead, tail = '', children, onChange }: {
  which: string
  when: ReplayWhen
  kind: ReplayValueKind
  /** 数前面的字（「至少」） */
  lead?: string
  /** 单位后面的标点 */
  tail?: string
  /** 数前面、和它连在一起的下拉（「至少 / 至多」） */
  children?: ReactNode
  onChange: (when: ReplayWhen) => void
}) {
  const [low, high] = valueBounds(kind, isStairs(when))
  return (
    <span className="wr-plan-chunk">
      {children}
      {lead && <span>{lead}</span>}
      <NumberField label={`${which}的${VALUE_LABELS[kind]}`} value={when.value} format={String} parse={parseAmount}
        min={low} max={high} step={1}
        className={`wk-fnum ${kind === 'payout' || kind === 'taps' ? 'wr-plan-num-m' : 'wr-plan-num-l'}`}
        onChange={value => onChange({ ...when, value })} />
      <span>{WHEN_VALUE_UNITS[kind]}{tail}</span>
    </span>
  )
}

/** 条件下拉后面的参数，照这种条件用得上的字段来。 */
function WhenFields({ which, when, onChange }: {
  which: string
  when: ReplayWhen
  onChange: (when: ReplayWhen) => void
}) {
  const { kind } = when
  return (
    <>
      {/* 「至少 300 倍，」是一截，「连续 2 只」是一截：一行放不下时在两截之间折，不把一截拆开 */}
      {isCompareWhen(kind) && (
        <ValueField which={which} when={when} kind={kind} tail="，" onChange={onChange}>
          <select aria-label={`${which}怎么比`} value={when.op}
            onChange={event => onChange({ ...when, op: event.target.value as ReplayOp })}>
            {WHEN_OPS.map(op => <option key={op} value={op}>{WHEN_OP_LABELS[op]}</option>)}
          </select>
        </ValueField>
      )}
      {isCountWhen(kind) && (
        <span className="wr-plan-chunk">
          <select aria-label={`${which}连续还是累计`} value={when.streak ? 'streak' : 'total'}
            onChange={event => onChange({ ...when, streak: event.target.value === 'streak' })}>
            <option value="streak">{STREAK_LABELS.streak}</option>
            <option value="total">{STREAK_LABELS.total}</option>
          </select>
          <NumberField label={`${which}满几只`} value={when.count} format={String} parse={parseWhole} min={1}
            max={COUNT_MAX} step={1} className="wk-fnum wr-plan-num-s"
            onChange={count => onChange({ ...when, count })} />
          <span>只</span>
        </span>
      )}
      {isTotalWhen(kind) && (
        <>
          <select aria-label={`${which}怎么比`} value={lineOf(when)}
            onChange={event => onChange(withLine(when, event.target.value as ReplayLine))}>
            {WHEN_LINES.map(line => <option key={line} value={line}>{WHEN_LINE_LABELS[line]}</option>)}
          </select>
          <ValueField which={which} when={when} kind={kind} onChange={onChange} />
          {/* 只有「亏到」「赚到」能勾；别处来的草稿在「回到…以内」上勾着的也露出来，好让人去掉 */}
          {(when.mode === 'reach' || when.repeat) && (
            <label className="wr-plan-check">
              <input type="checkbox" checked={when.repeat} aria-label={`${which}${REPEAT_LABEL}`}
                onChange={event => onChange({ ...when, repeat: event.target.checked })} />
              {REPEAT_LABEL}
            </label>
          )}
        </>
      )}
      {kind === 'drawdown' && <ValueField which={which} when={when} kind={kind} lead="至少" onChange={onChange} />}
    </>
  )
}

/** 动作下拉后面的参数：升、降几档，或者设成哪一档。 */
function ThenFields({ which, then, plan, onChange }: {
  which: string
  then: ReplayThen
  plan: Pick<ReplayPlan, 'floor' | 'cap'>
  onChange: (then: ReplayThen) => void
}) {
  if (then.kind === 'step') {
    return (
      <span className="wr-plan-chunk">
        <NumberField label={`${which}升降的档数`} value={Math.abs(then.by)} format={String} parse={parseStep} min={1}
          max={STEP_MAX} step={1} className="wk-fnum wr-plan-num-s"
          onChange={size => onChange(withStepSize(then, size))} />
        <span>档</span>
      </span>
    )
  }
  if (then.kind === 'set') {
    // 只列最低档到最高档之间的；改过最低档、最高档以后原来设的档可能落到外面：照样列出来，标红
    const allowed = stakesWithin(plan)
    return (
      <select aria-label={`${which}要设成的档`} value={then.stake} aria-invalid={!allowed.includes(then.stake) || undefined}
        onChange={event => onChange({ ...then, stake: Number(event.target.value) })}>
        {stakeChoices(then.stake, allowed).map(stake => <option key={stake} value={stake}>{stakeText(stake)}</option>)}
      </select>
    )
  }
  return null
}

/**
 * 方案里的一条规则。第一行是不属于句子的东西：开关、第几条、这一场触发了几次、上移下移和删除；下面读下来是
 * 一句话：「当 [条件] …参数… 就 [动作] …参数…」，一行放不下就折行。改的是草稿，保存在面板底下。
 */
export function RuleRow({ rule, index, count, plan, fired, onChange, onMove, onRemove }: {
  rule: ReplayRule
  /** 第几条，从 0 起 */
  index: number
  /** 这个方案一共几条规则 */
  count: number
  /** 规则所在的方案：「设成」能选哪几档看它的最低档、最高档，换成「设成」时先用它的起始档 */
  plan: Pick<ReplayPlan, 'base' | 'floor' | 'cap'>
  /** 这一场里它触发了几次；null：没有它的重放结果（还没重放，或者是重放以后才加的） */
  fired: number | null
  onChange: (rule: ReplayRule) => void
  /** 往上（-1）或往下（1）挪一条 */
  onMove: (delta: -1 | 1) => void
  onRemove: () => void
}) {
  const which = ruleTitle(index)
  const { when, then } = rule
  return (
    <li className={`wr-plan-rule${rule.on ? '' : ' wr-plan-rule-off'}`}>
      <div className="wr-plan-rule-head">
        <label className="wka-switch" title={rule.on ? '开着：每只大怪打完时都看这条规则' : '关着：完全跳过，计数也不动'}>
          <input type="checkbox" role="switch" checked={rule.on} aria-label={`${which}：启用`}
            onChange={event => onChange({ ...rule, on: event.target.checked })} />
        </label>
        <span className="wr-plan-rule-no">{index + 1}.</span>
        {fired !== null && <span className="wr-plan-rule-fires">{firesText(fired)}</span>}
        <span className="wr-plan-rule-tools">
          <button type="button" className="wr-plan-tool" data-part="up" aria-label={`${which}上移`}
            title="上移：规则从上到下依次看，后面的盖过前面的" disabled={index === 0} onClick={() => onMove(-1)}>
            <ArrowUp size={14} />
          </button>
          <button type="button" className="wr-plan-tool" data-part="down" aria-label={`${which}下移`} title="下移"
            disabled={index >= count - 1} onClick={() => onMove(1)}>
            <ArrowDown size={14} />
          </button>
          <button type="button" className="wr-plan-tool wr-plan-tool-danger" data-part="remove"
            aria-label={`删除${which}`} title="删除这条规则" onClick={onRemove}>
            <Trash2 size={14} />
          </button>
        </span>
      </div>
      <div className="wr-plan-rule-body">
        {/* 「当」「就」各占行首；后面的控件放不下时折到下一行，从「当」「就」的后面对齐 */}
        <div className="wr-plan-clause">
          <span className="wr-plan-word">当</span>
          <div className="wk-frow wr-plan-parts">
            <select data-part="when" aria-label={`${which}的条件`} value={when.kind}
              onChange={event => onChange({ ...rule, when: changeWhenKind(when, event.target.value as ReplayWhenKind) })}>
              {WHEN_GROUPS.map(group => (
                <optgroup key={group.label} label={group.label}>
                  {group.kinds.map(kind => <option key={kind} value={kind}>{WHEN_KIND_LABELS[kind]}</option>)}
                </optgroup>
              ))}
            </select>
            <WhenFields which={which} when={when} onChange={next => onChange({ ...rule, when: next })} />
          </div>
        </div>
        <div className="wr-plan-clause">
          <span className="wr-plan-word">就</span>
          <div className="wk-frow wr-plan-parts">
            <select aria-label={`${which}的动作`} value={thenChoiceOf(then)}
              onChange={event => onChange({
                ...rule, then: changeThenChoice(then, event.target.value as ReplayThenChoice, plan),
              })}>
              {THEN_CHOICES.map(choice => <option key={choice} value={choice}>{THEN_CHOICE_LABELS[choice]}</option>)}
            </select>
            <ThenFields which={which} then={then} plan={plan} onChange={next => onChange({ ...rule, then: next })} />
          </div>
        </div>
      </div>
    </li>
  )
}
