import { WHACK_STAKES } from '../../entities/whack'
import {
  MAX_RULES, NAME_MAX, WHEN_VALUE_RANGES, blankPlan, blankRule, fromExample, isTotalWhen, samePlan,
  type ReplayPlan, type ReplayRule, type ReplayThen, type ReplayValueKind, type ReplayWhen,
} from '../../entities/whack-replay'

/**
 * 「倍率方案」面板（PlanEditor、RuleRow）里不画页面也能算的东西：两个下拉里列什么、打进输入框的字算不算数、
 * 规则的增删挪、挪完以后键盘焦点落在哪、面板上的几句说明。方案本身的模型、校验和句子在
 * entities/whack-replay 的 plan.ts 里。
 */

// --- 输入框里打的数 ---

function typedNumber(text: string): number | null {
  const trimmed = text.trim()
  // Number('') 是 0：空着不算打了 0
  if (trimmed === '') return null
  const value = Number(trimmed)
  return Number.isFinite(value) ? value : null
}

/**
 * 打的整数（余额倍数、止盈止损、满几只）：从 0 起的整数才算数。空着、小数、负数不算：输入框标红，草稿不动。
 * 出了范围的照样算数，草稿跟着变，哪里不合格由 planProblem 在面板底下说（「满几只要在 1 到 50 之间」）：
 * 比悄悄不认、一离开输入框又变回去强。
 */
export function parseWhole(text: string): number | null {
  const value = typedNumber(text)
  // Math.abs：「-0」当 0
  return value !== null && Number.isSafeInteger(value) && value >= 0 ? Math.abs(value) : null
}

/** 升、降几档：从 1 起的整数才算数。0 不算：升还是降记在这个数的正负上，0 档分不出是哪一个。 */
export function parseStep(text: string): number | null {
  const value = parseWhole(text)
  return value !== null && value >= 1 ? value : null
}

/** 条件里的数（倍数、下数、次数、金额）：不小于 0 的数才算数，可以是小数，留 4 位（句子里也只写到 4 位）。 */
export function parseAmount(text: string): number | null {
  const value = typedNumber(text)
  if (value === null || value < 0) return null
  return Number.isInteger(value) ? Math.abs(value) : Math.round(value * 10_000) / 10_000
}

// --- 条件里的数 ---

/** 条件里的数叫什么：和 planProblem 的句子用同一个词（「倍数要在 1 到 5000 之间」），看了句子找得到是哪一格。 */
export const VALUE_LABELS: Readonly<Record<ReplayValueKind, string>> = {
  payout: '倍数', taps: '下数', net: '次数', pnl: '金额', drawdown: '金额',
}

/** 这个条件现在是不是「每多这么多再触发一次」的走法。 */
export function isStairs(when: ReplayWhen): boolean {
  return isTotalWhen(when.kind) && when.mode === 'reach' && when.repeat
}

/** 条件里的数要在哪两个数之间，两头都算；stairs（每多这么多再触发一次）时不能小于 1。 */
export function valueBounds(kind: ReplayValueKind, stairs: boolean): readonly [number, number] {
  const [low, high] = WHEN_VALUE_RANGES[kind]
  return stairs ? [Math.max(low, 1), high] : [low, high]
}

// --- 动作 ---

/** 「升 / 降 [几] 档」里的数换了：升还是降不变。 */
export function withStepSize(then: ReplayThen, size: number): ReplayThen {
  return { ...then, by: then.by < 0 ? -size : size }
}

// --- 档位的下拉 ---

/** 档位下拉里列哪几档，从低到高：能选的那些；现在的值不在里面时也列上，不然下拉上写的就不是它了。 */
export function stakeChoices(current: number, allowed: readonly number[]): number[] {
  const all = allowed.includes(current) ? [...allowed] : [...allowed, current]
  return all.sort((a, b) => a - b)
}

/** 方案的三个档：起始档、最低档、最高档。 */
export type StakeField = 'base' | 'floor' | 'cap'

export const STAKE_FIELDS: readonly { field: StakeField; label: string; title: string }[] = [
  { field: 'base', label: '起始档', title: '每场开始时大怪用的倍率；「回到起始档」回的也是它' },
  { field: 'floor', label: '最低档', title: '规则怎么降都不低于这一档；余额不够时最低也只退到这一档' },
  { field: 'cap', label: '最高档', title: '规则怎么升都不高于这一档' },
]

export function withStake(plan: ReplayPlan, field: StakeField, stake: number): ReplayPlan {
  return { ...plan, [field]: stake }
}

/** 这一档合不合格：是游戏里有的档；最低档不高于起始档，最高档不低于起始档（不合格的那个下拉标红）。 */
export function stakeFits(plan: Pick<ReplayPlan, StakeField>, field: StakeField): boolean {
  if (!WHACK_STAKES.includes(plan[field])) return false
  if (field === 'floor') return plan.floor <= plan.base
  if (field === 'cap') return plan.cap >= plan.base
  return true
}

// --- 方案的名字 ---

/** 下拉和问话里写的方案名；名字空着的（正在改、还没打上）写「（没有名字）」。 */
export function planName(plan: Pick<ReplayPlan, 'name'>): string {
  return plan.name.trim() || '（没有名字）'
}

/** 名字合不合格：去掉首尾的空白以后有 1 到 40 个字（和 planProblem 一样按字数，不按码元数）。 */
export function nameFits(name: string): boolean {
  const length = [...name.trim()].length
  return length >= 1 && length <= NAME_MAX
}

// --- 没保存的修改 ---

/**
 * 手上改过的方案，按 id 记着它现在的样子，先改的在前：改过的已保存方案，和新建的、还没保存的。换到别的方案再换回来，
 * 没保存的修改还在。
 */
export type Drafts = ReadonlyMap<string, ReplayPlan>

/**
 * 改了（或者新建了）一个方案：记下它现在的样子。改回和保存的一样了也照记：名字末尾刚打的那个空格不算修改，可是
 * 不能一打上就没了。
 */
export function withDraft(drafts: Drafts, plan: ReplayPlan): Drafts {
  return new Map(drafts).set(plan.id, plan)
}

/** 这个方案没保存的修改不要了（放弃了、存好了、删掉了）；本来就没有时还是原来那一份。 */
export function withoutDraft(drafts: Drafts, planId: string): Drafts {
  if (!drafts.has(planId)) return drafts
  const next = new Map(drafts)
  next.delete(planId)
  return next
}

/** 去掉和保存的一样的那些：换到别的方案的时候收拾一下，以后读到更新的那一份时才不会被它们盖着。 */
export function tidyDrafts(drafts: Drafts, plans: readonly ReplayPlan[]): Drafts {
  return new Map([...drafts].filter(([planId, draft]) => !plans.some(plan => plan.id === planId && samePlan(plan, draft))))
}

/** 一个方案现在的样子：手上改过的那一份，没改过就是保存的那一份；没有这个方案、或者没选（null）为 null。 */
export function planNow(plans: readonly ReplayPlan[], drafts: Drafts, planId: string | null): ReplayPlan | null {
  if (planId === null) return null
  return drafts.get(planId) ?? plans.find(plan => plan.id === planId) ?? null
}

// --- 「方案」下拉 ---

export interface PlanChoice {
  value: string
  text: string
}

/** 「方案」下拉里「不套规则」那一项的值：方案的 id 不会是空的。 */
export const NO_PLAN = ''
export const NO_PLAN_LABEL = '不套规则（只看实际）'
/** 有没保存的修改，或者是新建的、还没保存：下拉里它的名字后面跟着这个。 */
export const UNSAVED_MARK = '（没保存）'

/** 正在用的方案是不是已经保存的那些里的一个（按 id）；新建的、还没保存的不是。 */
export function isSaved(plans: readonly ReplayPlan[], draft: ReplayPlan | null): boolean {
  return draft !== null && plans.some(plan => plan.id === draft.id)
}

/**
 * 「方案」下拉的各项：第一项「不套规则」，然后是已保存的方案，新建的、还没保存的按新建的先后排在最后。改过的写它
 * 现在的名字（改了名字还没保存时，页面上别处写的也是现在的名字），有没保存的修改时后面跟着「（没保存）」。
 */
export function planChoices(plans: readonly ReplayPlan[], drafts: Drafts): PlanChoice[] {
  const saved = plans.map(plan => {
    const draft = drafts.get(plan.id) ?? plan
    return { value: plan.id, text: `${planName(draft)}${samePlan(draft, plan) ? '' : UNSAVED_MARK}` }
  })
  const fresh = [...drafts.values()].filter(draft => !isSaved(plans, draft))
    .map(draft => ({ value: draft.id, text: `${planName(draft)}${UNSAVED_MARK}` }))
  return [{ value: NO_PLAN, text: NO_PLAN_LABEL }, ...saved, ...fresh]
}

// --- 「新建方案」下拉 ---

/** 「新建方案」下拉平时停在的那一项：选了别的就新建，然后回到它。 */
export const NEW_PLAN_LABEL = '新建…'
const BLANK_CHOICE = 'blank'
const EXAMPLE_CHOICE = 'example:'

/** 「新建方案」下拉里「新建…」后面的各项：空白方案，然后一个示例一项。 */
export function createChoices(examples: readonly ReplayPlan[]): PlanChoice[] {
  return [
    { value: BLANK_CHOICE, text: '空白方案' },
    ...examples.map(example => ({ value: `${EXAMPLE_CHOICE}${example.id}`, text: `示例：${planName(example)}` })),
  ]
}

/** 「新建方案」下拉里选的那一项造出来的方案，已经带着新 id；不是能新建的项（「新建…」本身）为 null。 */
export function createPlan(choice: string, examples: readonly ReplayPlan[], taken: Iterable<string>): ReplayPlan | null {
  if (choice === BLANK_CHOICE) return blankPlan(taken)
  if (!choice.startsWith(EXAMPLE_CHOICE)) return null
  const example = examples.find(entry => entry.id === choice.slice(EXAMPLE_CHOICE.length))
  return example ? fromExample(example, taken) : null
}

/** 已经用掉的方案 id：已保存的、示例的、手上改着的（新建的还没保存）。新建的方案不和它们重复。 */
export function takenIds(plans: readonly ReplayPlan[], examples: readonly ReplayPlan[], drafts: Drafts): string[] {
  return [...new Set([...plans, ...examples, ...drafts.values()].map(plan => plan.id))]
}

// --- 规则的增、删、改、挪 ---

/** 「第 N 条规则」：每个控件的名字都以它开头，planProblem 的句子也是这么叫的。 */
export function ruleTitle(index: number): string {
  return `第 ${index + 1} 条规则`
}

/** 行上写的「本场触发 N 次」。 */
export function firesText(fired: number): string {
  return `本场触发 ${fired.toLocaleString('zh-CN')} 次`
}

export function withRule(plan: ReplayPlan, index: number, rule: ReplayRule): ReplayPlan {
  return { ...plan, rules: plan.rules.map((entry, position) => position === index ? rule : entry) }
}

export function withoutRule(plan: ReplayPlan, index: number): ReplayPlan {
  return { ...plan, rules: plan.rules.filter((_, position) => position !== index) }
}

/** 最后面加一条规则（这只超时了 → 升 1 档）；已经有 20 条就不加，还是原来那个方案。 */
export function withNewRule(plan: ReplayPlan): ReplayPlan {
  return plan.rules.length >= MAX_RULES ? plan : { ...plan, rules: [...plan.rules, blankRule(plan)] }
}

/** 第 index 条规则往上（delta 是负数）或往下挪 delta 条；挪不动（到头了）还是原来那个方案。 */
export function withRuleMoved(plan: ReplayPlan, index: number, delta: number): ReplayPlan {
  const target = index + delta
  if (delta === 0 || index < 0 || index >= plan.rules.length || target < 0 || target >= plan.rules.length) return plan
  const rules = [...plan.rules]
  const [rule] = rules.splice(index, 1)
  rules.splice(target, 0, rule)
  return { ...plan, rules }
}

// --- 挪、删以后键盘焦点落在哪 ---

/**
 * 用键盘挪了一条规则以后焦点该在哪：跟着这条规则走，还落在挪它的那个按钮上，接着按就接着挪；挪到头了那个按钮
 * 是灰的，换到反方向的按钮上。index：挪之前它是第几条（从 0 起）；count：一共几条。
 */
export function focusAfterMove(index: number, delta: number, count: number): { index: number; part: 'up' | 'down' } {
  const target = Math.min(Math.max(index + delta, 0), count - 1)
  if (delta < 0) return { index: target, part: target === 0 ? 'down' : 'up' }
  return { index: target, part: target === count - 1 ? 'up' : 'down' }
}

/**
 * 删了第 index 条规则以后焦点落在第几条的「删除」上：补到它位置上的那一条，没有就前一条；一条都不剩为 null
 * （落在「加一条规则」上）。count：删之前一共几条。
 */
export function focusAfterRemove(index: number, count: number): number | null {
  const left = count - 1
  return left <= 0 ? null : Math.min(index, left - 1)
}

// --- 面板上的说明 ---

/** 规则清单是空的时那一句：不追分时一直用起始档；会追分时（填了倍数，也设了「赚了就停」）起始档上照样加档。 */
export function emptyRulesText(plan: Pick<ReplayPlan, 'chase' | 'stopGainWan' | 'stopGainPct'>): string {
  const chasing = plan.chase > 0 && (plan.stopGainWan > 0 || plan.stopGainPct > 0)
  return chasing ? '还没有规则：这个方案用起始档，追分照加。' : '还没有规则：这个方案一直用起始档。'
}

/** 「追分」那一行后面的小字：填了倍数、可一条「赚了就停」都没设时，说一声不会追。 */
export function chaseHint(plan: Pick<ReplayPlan, 'chase' | 'stopGainWan' | 'stopGainPct'>): string {
  if (plan.chase > 0 && plan.stopGainWan <= 0 && plan.stopGainPct <= 0) return '没设「赚了就停」，不会追'
  return '0 是不用；目标是近的那一条「赚了就停」'
}

/** 「追分怎么算」里的条目：照后端 replay.py 的 _replay 写的，改了那边的算法这里要跟着改。 */
export const CHASE_NOTES: readonly string[] = [
  '和实时点击时的追分是同一个算法：离「赚了就停」（两条都填了看近的那一条）还差的金币，够得上「倍率 × 这个数」的最高一档就用它；已经在用的那一档多留一会儿（差到门槛的八成才降），免得在门槛上来回换。',
  '只往规则给的档上面加，不超过最高档；钱不够点这一下、或者点了就到亏损线时先往回退，最多退到规则给的档，再不够才停。',
  '「只用起始档」那一份也带着追分，所以「规则带来的」只算规则的作用；想看追分本身值多少，另存一个追分填 0 的方案来比。',
  '实际打的时候点击中改过的设置（比如赚了就停、追分的倍数）这里看不到：方案从头到尾用同一套数。',
]

/** 规则清单下面常驻的一句：规则按什么先后看、怎么执行（和后端 stake_rules.py 里的说明是同一句）。 */
export const RULES_NOTE = '每只大怪打完时，从上到下把规则看一遍，成立的都执行，后面的盖过前面的。档位不会超出最低档和最高档。'

/** 「每种条件怎么算」里的条目：照后端 stake_rules.py 的 settle() 写的，改了那边的算法这里要跟着改。 */
export const RULE_NOTES: readonly string[] = [
  '「看这一只」的六种条件：成立的满了几只就触发一次，然后从头数。选「连续」，中间有一只不成立就从头数，被抢的、不确定的大怪也算一只；选「累计」，不成立的那只不算，接着数。',
  '「这只亏了」「这只赚了」比的是打掉的倍数和实扣的下数；没被我们打掉的，实扣了几下就算亏几次。',
  '「打掉的倍数」只看被我们打掉的大怪；「这只实扣的下数」打没打掉都算。',
  '「大怪盈亏（次）」是打完的每一只「倍数 − 实扣的下数」加起来的数，「本场盈亏（万）」是规则下这一场到这时的盈亏。到了填的数触发一次，要先回去、再到才再触发；「回到…以内」开场就成立，要先出去、再回来才触发。',
  '勾了「每多这么多再触发一次」：每多这么多触发一次，一下跨过几格就触发几次；退回去再回来不重复触发。',
  '「比最高点回落」：规则下的本场盈亏比它到过的最高点低了这么多万时触发一次；回升到没低这么多以后，再跌到才再触发。',
  '「回到最高点」：一路创新高不触发，掉下去以后再回来才触发。',
  '关着的规则完全跳过，计数也不动。执行了「这一场到此为止」，后面的大怪在规则下就不打了。',
]
