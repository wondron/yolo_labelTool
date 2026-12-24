import { Info, LoaderCircle, Plus, Save, Trash2, X } from 'lucide-react'
import {
  COMPARISONS, COMPARISON_LABELS, CONDITION_KINDS, CONDITION_KIND_LABELS, COOLDOWN_RANGE_MS, HOLD_RANGE_MS,
  MAX_BALANCE, MAX_CONDITIONS, WHACK_STAKES, blankCondition, changeConditionKind, isClassCondition,
  isNumberCondition, onceChangeMs, readsTable, secondsText, stakeText, tableText, triggerProblem, triggerSummary,
  type WhackClass, type WhackComparison, type WhackCondition, type WhackConditionKind, type WhackFlow,
  type WhackStatus, type WhackTrigger,
} from '../../entities/whack'
import { ClassPicker, ConfidenceField, SecondsField, WholeField } from './fields'

export type TriggerUpdate = (change: (trigger: WhackTrigger) => WhackTrigger) => void

/** 每一种条件看的是什么，写在它下面。 */
const KIND_HINTS: Record<WhackConditionKind, string> = {
  seen: '模型在画面上找到选的类别之一，置信度不低于下限。',
  absent: '选的类别一个都找不到；不选类别就是任何动物（小怪、大怪）都找不到。',
  players: '画面左右两侧的玩家位上有人。',
  alone: '左右两侧的玩家位都空着；刚连上、刚进房间时要先看一会儿才确定。',
  player_stake: '别的玩家头像下面写的倍率，有一位满足就算；桌上没有别人时不满足。',
  stake: '画面底部中间的倍率控件上现在的那一档。',
  balance: '画面左下角的余额；被飘过的金币数字挡住的那几帧读不出。',
}

/**
 * 游戏的控件现在读到了什么（自己的倍率、余额、桌上有没有别人）：写看这些的条件时，对着它知道该填多少、
 * 程序看到的和自己看到的是不是一回事。
 */
export function TableFacts({ whack }: { whack: WhackStatus | null }) {
  const stake = whack?.stake ?? null
  if (!whack || whack.state !== 'connected' || !stake) return null
  if (!stake.ready) {
    return (
      <p className="wk-note wk-note-bad">
        读倍率用的数字模板没有加载，读不了游戏的控件：看玩家、倍率、余额的条件会一直看不出来，不会触发。请查看后端日志。
      </p>
    )
  }
  if (stake.fits === null) return null
  if (!stake.fits) {
    return (
      <p className="wk-note wk-note-bad">
        游戏控件的位置是在 {stake.layoutWidth}×{stake.layoutHeight} 的画面上量的，和现在的画面比例不同，读不了：
        看玩家、倍率、余额的条件会一直看不出来，不会触发。
      </p>
    )
  }
  const current = stake.current !== null ? `${stakeText(stake.current)}${stake.sure ? '' : '？'}` : '读不出'
  const balance = stake.balance !== null ? stakeText(stake.balance) : '读不出'
  return (
    <p className="wk-note">
      程序现在读到的：自己的倍率 <strong>{current}</strong>，余额 <strong>{balance}</strong>，桌上 <strong>{tableText(stake)}</strong>。
      {!stake.seen && '（控件这会儿看不见，比如被奖励挡住了：这是之前读到的，条件现在看不出来。）'}
    </p>
  )
}

function ConditionItem({ condition, index, count, classes, onChange, onRemove }: {
  condition: WhackCondition
  index: number
  count: number
  classes: readonly WhackClass[]
  onChange: (change: (condition: WhackCondition) => WhackCondition) => void
  onRemove: () => void
}) {
  const { kind } = condition
  const which = `第 ${index + 1} 个条件`
  return (
    <li className="wk-condition">
      <div className="wk-frow">
        <span className="wk-condition-and">{index === 0 ? '当' : '并且'}</span>
        <select aria-label={`${which}看什么`} value={kind}
          onChange={event => onChange(current => changeConditionKind(current, event.target.value as WhackConditionKind))}>
          {CONDITION_KINDS.map(entry => <option key={entry} value={entry}>{CONDITION_KIND_LABELS[entry]}</option>)}
        </select>
        {isNumberCondition(kind) && (
          <>
            <select aria-label={`${which}怎么比`} value={condition.op}
              onChange={event => onChange(current => ({ ...current, op: event.target.value as WhackComparison }))}>
              {COMPARISONS.map(op => <option key={op} value={op}>{COMPARISON_LABELS[op]}</option>)}
            </select>
            {kind === 'balance' ? (
              <>
                <WholeField label={`${which}的余额（金币）`} value={condition.value} max={MAX_BALANCE}
                  onChange={value => onChange(current => ({ ...current, value }))} />
                <small>金币，即 {stakeText(condition.value)}</small>
              </>
            ) : (
              <select aria-label={`${which}的倍率`} value={condition.value}
                onChange={event => onChange(current => ({ ...current, value: Number(event.target.value) }))}>
                {WHACK_STAKES.map(stake => <option key={stake} value={stake}>{stakeText(stake)}</option>)}
              </select>
            )}
          </>
        )}
        <span className="wk-spacer" />
        <button type="button" className="wk-icon-button wk-icon-danger" title={count > 1 ? '去掉这个条件' : '至少要有一个条件'}
          aria-label={`去掉${which}`} disabled={count <= 1} onClick={onRemove}>
          <Trash2 size={14} />
        </button>
      </div>
      {isClassCondition(kind) && (
        <>
          <div className="wk-frow wk-frow-top">
            <span>类别</span>
            <ClassPicker label={`${which}的类别`} classes={classes} chosen={condition.classes}
              onChange={names => onChange(current => ({ ...current, classes: names }))} />
          </div>
          <div className="wk-frow">
            <span>置信度至少</span>
            <ConfidenceField value={condition.confidence} onChange={confidence => onChange(current => ({ ...current, confidence }))} />
          </div>
        </>
      )}
      <p className="wk-hint">{KIND_HINTS[kind]}</p>
    </li>
  )
}

/**
 * 一个触发条件的表单：执行哪个动作、什么时候（几个条件要同时满足，并持续一会儿）、执行之后歇多久。
 * 表单在面板里滚动，「保存」和「放弃」留在面板底下。
 */
export function TriggerEditor({ trigger, update, isNew, flows, classes, saving, onSave, onCancel }: {
  trigger: WhackTrigger
  update: TriggerUpdate
  isNew: boolean
  /** 可以绑定的动作 */
  flows: readonly WhackFlow[]
  classes: readonly WhackClass[]
  saving: boolean
  onSave: () => void
  onCancel: () => void
}) {
  const problem = triggerProblem(trigger, flows)
  const several = trigger.conditions.length > 1
  const full = trigger.conditions.length >= MAX_CONDITIONS
  const bound = flows.some(flow => flow.id === trigger.flowId)

  function changeCondition(index: number, change: (condition: WhackCondition) => WhackCondition) {
    update(current => ({
      ...current,
      conditions: current.conditions.map((condition, position) => position === index ? change(condition) : condition),
    }))
  }

  return (
    <section className="mg-panel wka-panel" aria-label={isNew ? '新建触发条件' : '编辑触发条件'}>
      <div className="wka-head">
        <div className="wka-title">
          <h2>{isNew ? '新建触发条件' : '编辑触发条件'}</h2>
          <p className="wk-subtitle">{triggerSummary(trigger)}</p>
        </div>
      </div>
      <div className="wka-scroll wka-form wk-flow-editor">
        <fieldset className="wk-fset">
          <legend>什么时候</legend>
          <ol className="wk-conditions">
            {trigger.conditions.map((condition, index) => (
              <ConditionItem key={index} condition={condition} index={index} count={trigger.conditions.length}
                classes={classes} onChange={change => changeCondition(index, change)}
                onRemove={() => update(current => ({
                  ...current, conditions: current.conditions.filter((_, position) => position !== index),
                }))} />
            ))}
          </ol>
          <div className="wk-add-steps">
            <button type="button" className="mg-btn mg-small mg-secondary" disabled={full}
              title={full ? `最多 ${MAX_CONDITIONS} 个条件` : '再加一个条件：几个条件要同时满足'}
              onClick={() => update(current => ({ ...current, conditions: [...current.conditions, blankCondition('players')] }))}>
              <Plus size={14} />再加一个条件
            </button>
            {several && <small className="wk-muted">这 {trigger.conditions.length} 个条件要同时满足</small>}
          </div>
          <div className="wk-frow">
            <span>{several ? '同时满足并持续' : '满足并持续'}</span>
            <SecondsField label="要持续多久" ms={trigger.holdMs} range={HOLD_RANGE_MS}
              onChange={holdMs => update(current => ({ ...current, holdMs }))} />
            <small>秒才执行；0 表示一满足就执行</small>
          </div>
        </fieldset>

        <fieldset className="wk-fset">
          <legend>就执行</legend>
          <label className="wk-frow">
            <span>动作</span>
            <select value={bound ? trigger.flowId : ''}
              onChange={event => update(current => ({ ...current, flowId: event.target.value }))}>
              {!bound && <option value="">（请选择）</option>}
              {flows.map(flow => <option key={flow.id} value={flow.id}>{flow.name}</option>)}
            </select>
          </label>
          <div className="wk-frow">
            <span>执行完之后</span>
            <SecondsField label="冷却" ms={trigger.cooldownMs} range={COOLDOWN_RANGE_MS}
              onChange={cooldownMs => update(current => ({ ...current, cooldownMs }))} />
            <small>秒内不再触发（手动执行的那次也算）</small>
          </div>
          <label className="wk-fcheck">
            <input type="checkbox" checked={trigger.once}
              onChange={event => update(current => ({ ...current, once: event.target.checked }))} />
            条件一直满足时只执行一次
          </label>
          <p className="wk-hint">
            {trigger.once
              ? `执行过以后（手动执行的也算），条件一直满足就不再执行；要等条件不满足、并持续 ${secondsText(onceChangeMs(trigger.holdMs))} 秒，`
                + '之后再满足才会再执行一次。画面被奖励挡住、看不出来的时候不算条件变了；'
                + '重新开始点击，或执行了「重新计数」的动作（比如换房间）之后，都重新算。'
              : '不勾：冷却一过，条件还满足就再执行一次，条件一直满足就一直反复执行。'}
          </p>
          <label className="wk-fcheck">
            <input type="checkbox" checked={trigger.enabled}
              onChange={event => update(current => ({ ...current, enabled: event.target.checked }))} />
            启用
          </label>
        </fieldset>

        <div className="mg-info">
          <Info size={14} />
          <p>
            只在「开始点击」之后才会触发，动作执行期间不点地鼠。
            {trigger.conditions.some(condition => readsTable(condition.kind))
              && '看玩家、倍率、余额的条件读的是游戏自己的控件：控件被奖励挡住、压暗的那几帧看不出来，既不算满足，也不算中断，等看得出来了接着算。'}
            {'动作有可能没做成的（比如点倍率时被奖励挡住），还可以加一个做成了就不再满足的条件，比如「自己的倍率 不等于 1000」：'
              + '做成了就不再执行，没做成冷却过后会再试（这时不用勾「只执行一次」，勾了的没做成也要等条件变过才再试）。'}
          </p>
        </div>
      </div>
      <div className="wka-foot">
        {problem && <p className="mg-field-error wk-flow-problem">{problem}</p>}
        <button type="button" className="mg-btn mg-secondary" disabled={saving} onClick={onCancel}>
          <X size={15} />{isNew ? '不建了' : '放弃修改'}
        </button>
        <button type="button" className="mg-btn mg-primary" disabled={saving || problem !== null} onClick={onSave}>
          {saving ? <LoaderCircle size={15} className="wk-spin" /> : <Save size={15} />}保存触发条件
        </button>
      </div>
    </section>
  )
}
