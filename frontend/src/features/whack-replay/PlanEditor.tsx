import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Copy, LoaderCircle, Plus, Save, Trash2, X } from 'lucide-react'
import { WHACK_STAKES, stakeText } from '../../entities/whack'
import {
  BANKROLL_MAX, CHASE_MAX, GAIN_PCT_MAX, MAX_PLANS, MAX_RULES, NAME_MAX, WAN_MAX, copyPlan, planProblem, type ReplayPlan,
  type ReplayRule,
} from '../../entities/whack-replay'
import { NumberField } from '../whack'
import {
  CHASE_NOTES, NEW_PLAN_LABEL, NO_PLAN, RULES_NOTE, RULE_NOTES, STAKE_FIELDS, chaseHint, createChoices, createPlan,
  emptyRulesText, focusAfterMove, focusAfterRemove, isSaved, nameFits, parseWhole, planChoices, planName, stakeChoices,
  stakeFits, takenIds, withNewRule, withRule, withRuleMoved, withStake, withoutRule, type Drafts,
} from './editor'
import { RuleRow } from './RuleRow'
import './editor.css'

/** 挪、删、加了一条规则以后键盘焦点该去的地方：某一条规则上的某个控件，或者「加一条规则」。 */
type RuleFocus = { index: number; part: 'up' | 'down' | 'remove' | 'when' } | 'add'

/**
 * 「来财复盘」右栏的「倍率方案」：选一个已保存的方案（或不套规则）、新建、复制、删除；下面改正在用的这一个：
 * 名字、起始档和上下限、余额和止盈止损的限制、追分、一条一条规则。改的是草稿，改完页面马上按它重放；存不存由底下的
 * 「保存方案」定，那一条一直粘在这一栏的底边上。没保存就换到别的方案，改的还留着，下拉里标着「（没保存）」。草稿
 * 在上层：这里不存任何方案的内容。
 */
export function PlanEditor({
  plans, examples, drafts, draft, dirty, unread, saving, fires, onReload, onPick, onCreate, onChange, onSave, onRevert,
  onDelete,
}: {
  /** 已保存的方案 */
  plans: readonly ReplayPlan[]
  /** 后端给的示例：「新建方案」里一个示例一项 */
  examples: readonly ReplayPlan[]
  /** 手上改过的方案现在的样子，新建的、还没保存的也在里面 */
  drafts: Drafts
  /** 正在用的方案（可能还没保存）；null：不套规则 */
  draft: ReplayPlan | null
  /** 正在用的这个有没保存的修改（或是新建的还没保存） */
  dirty: boolean
  /** 已保存的方案没读出来：下拉里没有它们 */
  unread: boolean
  saving: boolean
  /** 这一场里每条规则触发了几次；没有重放结果为 null */
  fires: ReadonlyMap<string, number> | null
  /** 再读一次已保存的方案 */
  onReload(): void
  /** 选一个已保存的方案，或「不套规则」（null） */
  onPick(planId: string | null): void
  /** 新建（空白、从示例、复制）；plan 已经带着新 id */
  onCreate(plan: ReplayPlan): void
  /** 改了草稿 */
  onChange(plan: ReplayPlan): void
  onSave(): void
  /** 放弃修改 */
  onRevert(): void
  onDelete(planId: string): void
}) {
  /** 正在问要不要删的那个方案的 id */
  const [asking, setAsking] = useState<string | null>(null)
  const pickRef = useRef<HTMLSelectElement>(null)
  const removeRef = useRef<HTMLButtonElement>(null)
  const rulesRef = useRef<HTMLOListElement>(null)
  const addRef = useRef<HTMLButtonElement>(null)
  const pending = useRef<RuleFocus | null>(null)

  // 挪、删、加规则以后，等草稿换成新的、页面画好了，把焦点放到该去的地方：挪的那一条换了位置，删的那个按钮没了
  useEffect(() => {
    const target = pending.current
    pending.current = null
    if (target === null) return
    if (target === 'add') {
      addRef.current?.focus()
      return
    }
    const row = rulesRef.current?.children[target.index]
    row?.scrollIntoView({ block: 'nearest' })
    row?.querySelector<HTMLElement>(`[data-part="${target.part}"]`)?.focus({ preventScroll: true })
  }, [draft])

  const saved = isSaved(plans, draft)
  const plansFull = plans.length >= MAX_PLANS
  const problem = draft ? planProblem(draft) : null
  const confirming = draft !== null && asking === draft.id

  function create(plan: ReplayPlan | null) {
    if (!plan) return
    setAsking(null)
    onCreate(plan)
  }

  function cancelRemove() {
    setAsking(null)
    removeRef.current?.focus()
  }

  function removePlan() {
    if (!draft) return
    setAsking(null)
    pickRef.current?.focus()
    // 还没保存的：列表里没有它，不要了就是放弃它，回到「不套规则」
    if (saved) onDelete(draft.id)
    else onRevert()
  }

  function onConfirmKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Escape') return
    event.stopPropagation()
    cancelRemove()
  }

  function changeRule(index: number, rule: ReplayRule) {
    if (draft) onChange(withRule(draft, index, rule))
  }

  function moveRule(index: number, delta: -1 | 1) {
    if (!draft) return
    const moved = withRuleMoved(draft, index, delta)
    // 挪不动（到头了）：方案没变，页面不重画，所以不记要去的地方；记了的话，下一次改别的东西时焦点会被它抢走
    if (moved === draft) return
    pending.current = focusAfterMove(index, delta, draft.rules.length)
    onChange(moved)
  }

  function removeRule(index: number) {
    if (!draft) return
    const next = focusAfterRemove(index, draft.rules.length)
    pending.current = next === null ? 'add' : { index: next, part: 'remove' }
    onChange(withoutRule(draft, index))
  }

  function addRule() {
    if (!draft || draft.rules.length >= MAX_RULES) return
    // 新加的那一条排在最后：接着就去选它的条件
    pending.current = { index: draft.rules.length, part: 'when' }
    onChange(withNewRule(draft))
  }

  const rulesFull = draft !== null && draft.rules.length >= MAX_RULES

  return (
    <section className="mg-panel wr-plan" aria-label="倍率方案">
      <div className="mg-panel-heading">
        <h2>倍率方案</h2>
      </div>
      <div className="wr-plan-body">
        <div className="wr-plan-pick">
          <label className="wr-plan-pick-plan">
            <span>方案</span>
            <select ref={pickRef} aria-label="方案" value={draft?.id ?? NO_PLAN} disabled={saving}
              onChange={event => {
                setAsking(null)
                onPick(event.target.value === NO_PLAN ? null : event.target.value)
              }}>
              {planChoices(plans, drafts).map(choice => (
                <option key={choice.value} value={choice.value}>{choice.text}</option>
              ))}
            </select>
          </label>
          {/* 新建、复制、删除是一组：这一栏太窄时三样一起折到下一行 */}
          <span className="wr-plan-pick-tools">
            {/* 一直停在「新建…」上：选了哪一项就建哪一种，建完回到它 */}
            <select className="wr-plan-new" aria-label="新建方案" value="" disabled={saving || plansFull}
              title={plansFull ? `最多 ${MAX_PLANS} 个方案` : '新建一个方案：空白的，或者照一个示例'}
              onChange={event => create(createPlan(event.target.value, examples, takenIds(plans, examples, drafts)))}>
              <option value="">{NEW_PLAN_LABEL}</option>
              {createChoices(examples).map(choice => <option key={choice.value} value={choice.value}>{choice.text}</option>)}
            </select>
            <button type="button" className="wr-plan-icon" aria-label="复制方案" disabled={!draft || saving || plansFull}
              title={plansFull ? `最多 ${MAX_PLANS} 个方案` : '复制成一个新方案（连同没保存的修改）'}
              onClick={() => draft && create(copyPlan(draft, takenIds(plans, examples, drafts)))}>
              <Copy size={15} />
            </button>
            <button ref={removeRef} type="button" className="wr-plan-icon wr-plan-icon-danger" aria-label="删除方案"
              title="删除这个方案" aria-expanded={confirming} disabled={!draft || saving}
              onClick={() => draft && setAsking(draft.id)}>
              <Trash2 size={15} />
            </button>
          </span>
        </div>
        {unread && (
          <p className="wr-plan-unread" role="status">
            已保存的方案没读出来，下拉里没有它们。
            <button type="button" className="mg-text-button" onClick={onReload}>再读一次</button>
          </p>
        )}
        {draft && confirming && (
          <div className="wr-plan-confirm" role="group" aria-label="确认删除" onKeyDown={onConfirmKey}>
            <span>删除「{planName(draft)}」？</span>
            <button type="button" className="mg-btn mg-small mg-secondary" autoFocus onClick={cancelRemove}>取消</button>
            <button type="button" className="mg-btn mg-small mg-danger" disabled={saving} onClick={removePlan}>删除</button>
          </div>
        )}

        {draft === null ? (
          <p className="wr-plan-none">现在只看实际。选一个方案或新建一个，就能看到换一种倍率打法这一场会怎样。</p>
        ) : (
          // 换了方案整个表单重来：打到一半的数不带到另一个方案上
          <div key={draft.id} className="wr-plan-form">
            <fieldset className="wk-fset">
              <legend>基本</legend>
              <label className="wr-plan-field">
                <span>方案名</span>
                <input type="text" aria-label="方案名" value={draft.name} maxLength={NAME_MAX}
                  aria-invalid={!nameFits(draft.name) || undefined}
                  onChange={event => onChange({ ...draft, name: event.target.value })} />
              </label>
              <div className="wr-plan-stakes">
                {STAKE_FIELDS.map(({ field, label, title }) => (
                  <label key={field} className="wr-plan-field" title={title}>
                    <span>{label}</span>
                    <select aria-label={label} value={draft[field]} aria-invalid={!stakeFits(draft, field) || undefined}
                      onChange={event => onChange(withStake(draft, field, Number(event.target.value)))}>
                      {stakeChoices(draft[field], WHACK_STAKES).map(stake => (
                        <option key={stake} value={stake}>{stakeText(stake)}</option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
              <div className="wk-frow">
                <span className="wr-plan-chunk">
                  <span>余额至少是倍率的</span>
                  <NumberField label="余额倍数" value={draft.bankroll} format={String} parse={parseWhole} min={0}
                    max={BANKROLL_MAX} step={1} className="wk-fnum wr-plan-num-l"
                    onChange={bankroll => onChange({ ...draft, bankroll })} />
                  <span>倍</span>
                </span>
                <small>不够就退一档；0 是不管余额</small>
              </div>
              <div className="wk-frow">
                <span className="wr-plan-chunk">
                  <span>赚到</span>
                  <NumberField label="赚到多少万就停" value={draft.stopGainWan} format={String} parse={parseWhole} min={0}
                    max={WAN_MAX} step={1} className="wk-fnum wr-plan-num-l"
                    onChange={stopGainWan => onChange({ ...draft, stopGainWan })} />
                  <span>万就停</span>
                </span>
                <span className="wr-plan-chunk">
                  <span>亏到</span>
                  <NumberField label="亏到多少万就停" value={draft.stopLossWan} format={String} parse={parseWhole} min={0}
                    max={WAN_MAX} step={1} className="wk-fnum wr-plan-num-l"
                    onChange={stopLossWan => onChange({ ...draft, stopLossWan })} />
                  <span>万就停</span>
                </span>
                <small>0 是不用</small>
              </div>
              <div className="wk-frow">
                <span className="wr-plan-chunk">
                  <span>赚到本金的</span>
                  <NumberField label="赚到本金的百分之几就停" value={draft.stopGainPct} format={String} parse={parseWhole}
                    min={0} max={GAIN_PCT_MAX} step={1} className="wk-fnum wr-plan-num-m"
                    onChange={stopGainPct => onChange({ ...draft, stopGainPct })} />
                  <span>% 就停</span>
                </span>
                <small>0 是不用；和「赚到多少万」都填了时哪条先到按哪条</small>
              </div>
              <div className="wk-frow">
                <span>追分：离目标差的金币</span>
                <span className="wr-plan-chunk">
                  <span>至少是倍率的</span>
                  <NumberField label="追分的倍数" value={draft.chase} format={String} parse={parseWhole} min={0}
                    max={CHASE_MAX} step={1} className="wk-fnum wr-plan-num-l"
                    onChange={chase => onChange({ ...draft, chase })} />
                  <span>倍</span>
                </span>
                <small>{chaseHint(draft)}</small>
              </div>
              <details className="wr-plan-more">
                <summary>追分怎么算</summary>
                <ul>
                  {CHASE_NOTES.map(note => <li key={note}>{note}</li>)}
                </ul>
              </details>
            </fieldset>

            <fieldset className="wk-fset">
              <legend>规则</legend>
              {draft.rules.length === 0 ? (
                <p className="wr-plan-empty">{emptyRulesText(draft)}</p>
              ) : (
                <ol ref={rulesRef} className="wr-plan-rules">
                  {draft.rules.map((rule, index) => (
                    <RuleRow key={rule.id} rule={rule} index={index} count={draft.rules.length} plan={draft}
                      fired={fires?.get(rule.id) ?? null} onChange={next => changeRule(index, next)}
                      onMove={delta => moveRule(index, delta)} onRemove={() => removeRule(index)} />
                  ))}
                </ol>
              )}
              <div className="wr-plan-add">
                <button ref={addRef} type="button" className="mg-btn mg-small mg-secondary" disabled={rulesFull}
                  title={rulesFull ? `最多 ${MAX_RULES} 条规则` : '在最后面加一条规则'} onClick={addRule}>
                  <Plus size={14} />加一条规则
                </button>
                {rulesFull && <small>最多 {MAX_RULES} 条规则</small>}
              </div>
              <p className="wk-hint">{RULES_NOTE}</p>
              <details className="wr-plan-more">
                <summary>每种条件怎么算</summary>
                <ul>
                  {RULE_NOTES.map(note => <li key={note}>{note}</li>)}
                </ul>
              </details>
            </fieldset>
          </div>
        )}
      </div>

      {draft !== null && (
        <div className="wr-plan-foot">
          {/* 不合格的那句话单占一行；一直在页面上，换了字读屏会读 */}
          <div className={`wr-plan-state${problem ? ' wr-plan-state-wide' : ''}`} aria-live="polite">
            {problem
              ? <p className="mg-field-error">{problem}</p>
              : dirty && <p className="wr-plan-dirty">有没保存的修改</p>}
          </div>
          <button type="button" className="mg-btn mg-secondary" disabled={saving || !dirty}
            title={saved ? undefined : '不要这个新方案了，回到「不套规则」'} onClick={() => onRevert()}>
            <X size={15} />放弃修改
          </button>
          <button type="button" className="mg-btn mg-primary" disabled={saving || !dirty || problem !== null}
            onClick={() => onSave()}>
            {saving ? <LoaderCircle size={15} className="wr-plan-spin" /> : <Save size={15} />}保存方案
          </button>
        </div>
      )}
    </section>
  )
}
