import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { WHACK_STAKES } from '../../entities/whack'
import {
  MAX_PLANS, MAX_RULES, NAME_MAX, NET_MAX, PAYOUT_MAX, TAPS_MAX, WAN_MAX, WHEN_KIND_LABELS, WHEN_KINDS, blankWhen,
  planProblem, type ReplayPlan, type ReplayRule, type ReplayValueKind,
} from '../../entities/whack-replay'
import { PlanEditor } from './PlanEditor'
import {
  CHASE_NOTES, NEW_PLAN_LABEL, NO_PLAN, NO_PLAN_LABEL, RULES_NOTE, RULE_NOTES, STAKE_FIELDS, UNSAVED_MARK, VALUE_LABELS,
  chaseHint, createChoices, createPlan, emptyRulesText, firesText, focusAfterMove, focusAfterRemove, isSaved, isStairs, nameFits, parseAmount,
  parseStep, parseWhole, planChoices, planName, planNow, ruleTitle, stakeChoices, stakeFits, takenIds, tidyDrafts,
  valueBounds, withDraft, withNewRule, withRule, withRuleMoved, withStake, withStepSize, withoutDraft, withoutRule,
  type Drafts,
} from './editor'

// --- 样本 ---

/** 一条规则：不另说就是「这只超时了 → 升 1 档」，开着。 */
function rule(id: string, patch: Partial<ReplayRule> = {}): ReplayRule {
  return { id, on: true, when: blankWhen('timeout'), then: { kind: 'step', by: 1, stake: 0 }, ...patch }
}

/** 一个方案：不另说就是「超时升一档」，起始档 5 万、最低档 1 万、最高档 20 万，两条规则。 */
function plan(patch: Partial<ReplayPlan> = {}): ReplayPlan {
  return {
    id: 'p-up', name: '超时升一档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0,
    stopGainPct: 0, stopLossWan: 0, chase: 0,
    rules: [rule('r1'), rule('r2', { when: blankWhen('kill'), then: { kind: 'base', by: 1, stake: 0 } })],
    ...patch,
  }
}

const UP = plan()
const CALM = plan({ id: 'p-calm', name: '只用五万', rules: [] })
const PLANS: readonly ReplayPlan[] = [UP, CALM]
const EXAMPLES: readonly ReplayPlan[] = [
  plan({ id: 'ex-timeout', rules: [rule('r1')] }),
  plan({
    id: 'ex-stop', name: '亏到 2,000 万就停',
    rules: [rule('r1', { when: blankWhen('pnl'), then: { kind: 'stop', by: 1, stake: 0 } })],
  }),
]

/** 手上改过的就是这几个。 */
function held(...edited: ReplayPlan[]): Drafts {
  return new Map(edited.map(entry => [entry.id, entry]))
}

/**
 * 每种参数都用上的一个方案：超时 → 升 1 档；累计 2 只打出至少 300 倍 → 降 2 档；大怪盈亏每多亏 300 次 →
 * 设成 100,000；本场盈利回落到 2,000 万以内 → 回到起始档；比最高点回落 3,000 万 → 到此为止；回到最高点 →
 * 回到起始档（关着）。
 */
const EVERY = plan({
  id: 'p-every', name: '各种规则',
  rules: [
    rule('r1'),
    rule('r2', { when: { ...blankWhen('payout'), count: 2, streak: false }, then: { kind: 'step', by: -2, stake: 0 } }),
    rule('r3', { when: { ...blankWhen('net'), repeat: true }, then: { kind: 'set', by: 1, stake: 100_000 } }),
    rule('r4', { when: { ...blankWhen('pnl'), side: 'gain', mode: 'back' }, then: { kind: 'base', by: 1, stake: 0 } }),
    rule('r5', { when: blankWhen('drawdown'), then: { kind: 'stop', by: 1, stake: 0 } }),
    rule('r6', { on: false, when: blankWhen('high'), then: { kind: 'base', by: 1, stake: 0 } }),
  ],
})

const VALUE_KINDS: readonly ReplayValueKind[] = ['payout', 'taps', 'net', 'pnl', 'drawdown']

/** 只有一条规则的方案，条件带着这个数：面板底下会说什么。 */
function valueProblem(kind: ReplayValueKind, value: number, repeat = false): string | null {
  return planProblem(plan({ rules: [rule('r1', { when: { ...blankWhen(kind), value, repeat } })] }))
}

describe('输入框里打的数', () => {
  it('整数：从 0 起的整数才算数', () => {
    expect(parseWhole('12')).toBe(12)
    expect(parseWhole(' 7 ')).toBe(7)
    expect(parseWhole('0')).toBe(0)
    expect(parseWhole('1e3')).toBe(1000)
    // 「-0」当 0，不留着那个负号
    expect(Object.is(parseWhole('-0'), 0)).toBe(true)
  })

  it('整数：空着、小数、负数、不是数的都不算，草稿不动', () => {
    for (const text of ['', '   ', '1.5', '-3', 'abc', '1,000', 'Infinity', 'NaN']) expect(parseWhole(text)).toBeNull()
  })

  it('整数：出了范围的照样算数，哪里不合格由面板底下那句话说', () => {
    // 满几只打了 0：草稿跟着变成 0，底下写「满几只要在 1 到 50 之间」，保存不了
    const typed = parseWhole('0')
    expect(typed).toBe(0)
    const draft = plan({ rules: [rule('r1', { when: { ...blankWhen('timeout'), count: typed ?? 1 } })] })
    expect(planProblem(draft)).toBe('第 1 条规则：满几只要在 1 到 50 之间')
    expect(parseWhole('99999999999')).toBe(99_999_999_999)
  })

  it('升降的档数：从 1 起的整数才算数，0 分不出是升还是降', () => {
    expect(parseStep('1')).toBe(1)
    expect(parseStep('5')).toBe(5)
    // 超过 5 档的也算数：底下写「升降的档数要在 1 到 5 之间」
    expect(parseStep('9')).toBe(9)
    for (const text of ['0', '-0', '', '2.5', '-1', 'abc']) expect(parseStep(text)).toBeNull()
  })

  it('条件里的数：不小于 0 的数才算数，可以是小数，留 4 位', () => {
    expect(parseAmount('300')).toBe(300)
    expect(parseAmount('0')).toBe(0)
    expect(parseAmount(' 2.5 ')).toBe(2.5)
    expect(parseAmount('0.123456')).toBe(0.1235)
    expect(parseAmount('1999.99996')).toBe(2000)
    expect(Object.is(parseAmount('-0'), 0)).toBe(true)
    for (const text of ['', '  ', '-1', '-0.5', 'abc', 'Infinity']) expect(parseAmount(text)).toBeNull()
  })
})

describe('条件里的数', () => {
  it('叫法和面板底下那句话里的一样：看了句子找得到是哪一格', () => {
    expect(VALUE_LABELS).toEqual({ payout: '倍数', taps: '下数', net: '次数', pnl: '金额', drawdown: '金额' })
    for (const kind of VALUE_KINDS) {
      expect(valueProblem(kind, -1)).toContain(`第 1 条规则：${VALUE_LABELS[kind]}要在`)
    }
  })

  it('要在哪两个数之间', () => {
    expect(valueBounds('payout', false)).toEqual([1, PAYOUT_MAX])
    expect(valueBounds('taps', false)).toEqual([1, TAPS_MAX])
    expect(valueBounds('net', false)).toEqual([0, NET_MAX])
    expect(valueBounds('pnl', false)).toEqual([0, WAN_MAX])
    expect(valueBounds('drawdown', false)).toEqual([1, WAN_MAX])
  })

  it('两头的数都合格，再出去一点就不合格：输入框标红的范围和底下那句话认的是同一个', () => {
    for (const kind of VALUE_KINDS) {
      const [low, high] = valueBounds(kind, false)
      expect(valueProblem(kind, low)).toBeNull()
      expect(valueProblem(kind, high)).toBeNull()
      expect(valueProblem(kind, low - 1)).not.toBeNull()
      expect(valueProblem(kind, high + 1)).not.toBeNull()
    }
  })

  it('每多这么多再触发一次：数不能小于 1', () => {
    expect(valueBounds('net', true)).toEqual([1, NET_MAX])
    expect(valueBounds('pnl', true)).toEqual([1, WAN_MAX])
    // 本来就从 1 起的不变
    expect(valueBounds('payout', true)).toEqual([1, PAYOUT_MAX])
    for (const kind of ['net', 'pnl'] as const) {
      expect(valueProblem(kind, 1, true)).toBeNull()
      expect(valueProblem(kind, 0, true)).toBe('第 1 条规则：「每多这么多再触发一次」的数不能小于 1')
    }
  })

  it('是不是「每多这么多再触发一次」的走法：只有「亏到」「赚到」勾了才是', () => {
    expect(isStairs({ ...blankWhen('net'), repeat: true })).toBe(true)
    expect(isStairs({ ...blankWhen('pnl'), side: 'gain', repeat: true })).toBe(true)
    expect(isStairs(blankWhen('net'))).toBe(false)
    expect(isStairs({ ...blankWhen('pnl'), mode: 'back', repeat: true })).toBe(false)
    // 别的条件用不上这个字段：留着真也不算
    expect(isStairs({ ...blankWhen('timeout'), repeat: true })).toBe(false)
    expect(isStairs({ ...blankWhen('drawdown'), repeat: true })).toBe(false)
  })
})

describe('升、降几档', () => {
  it('换了档数，升还是降不变', () => {
    expect(withStepSize({ kind: 'step', by: 1, stake: 0 }, 3)).toEqual({ kind: 'step', by: 3, stake: 0 })
    expect(withStepSize({ kind: 'step', by: -2, stake: 0 }, 4)).toEqual({ kind: 'step', by: -4, stake: 0 })
  })
})

describe('档位的下拉', () => {
  it('列能选的那几档，从低到高', () => {
    expect(stakeChoices(50_000, WHACK_STAKES)).toEqual([100, 1000, 10_000, 50_000, 100_000, 200_000])
    expect(stakeChoices(50_000, [10_000, 50_000, 100_000])).toEqual([10_000, 50_000, 100_000])
    // 给的是一份新的，不动传进来的那一份
    expect(stakeChoices(50_000, WHACK_STAKES)).not.toBe(WHACK_STAKES)
  })

  it('现在的值不在能选的里面时也列上，不然下拉上写的就不是它了', () => {
    // 最高档从 20 万改到了 10 万，规则里原来设成的 20 万落在外面
    expect(stakeChoices(200_000, [10_000, 50_000, 100_000])).toEqual([10_000, 50_000, 100_000, 200_000])
    expect(stakeChoices(100, [10_000, 50_000])).toEqual([100, 10_000, 50_000])
    // 游戏里没有的档（别处来的方案）：按大小插进去
    expect(stakeChoices(30_000, WHACK_STAKES)).toEqual([100, 1000, 10_000, 30_000, 50_000, 100_000, 200_000])
  })

  it('方案的三个档：起始档、最低档、最高档', () => {
    expect(STAKE_FIELDS.map(entry => [entry.field, entry.label])).toEqual([
      ['base', '起始档'], ['floor', '最低档'], ['cap', '最高档'],
    ])
    for (const entry of STAKE_FIELDS) expect(entry.title.length).toBeGreaterThan(0)
  })

  it('改一个档只动它自己', () => {
    expect(withStake(UP, 'cap', 100_000)).toEqual({ ...UP, cap: 100_000 })
    expect(withStake(UP, 'base', 10_000)).toEqual({ ...UP, base: 10_000 })
    expect(withStake(UP, 'floor', 100)).toEqual({ ...UP, floor: 100 })
    expect(UP.cap).toBe(200_000)
  })

  it('哪个下拉标红：和面板底下那句话说的是同一个', () => {
    expect(STAKE_FIELDS.every(entry => stakeFits(UP, entry.field))).toBe(true)

    const high = { base: 10_000, floor: 50_000, cap: 200_000 }
    expect(planProblem(plan(high))).toBe('最低档不能高于起始档')
    expect([stakeFits(high, 'base'), stakeFits(high, 'floor'), stakeFits(high, 'cap')]).toEqual([true, false, true])

    const low = { base: 100_000, floor: 10_000, cap: 50_000 }
    expect(planProblem(plan(low))).toBe('最高档不能低于起始档')
    expect([stakeFits(low, 'base'), stakeFits(low, 'floor'), stakeFits(low, 'cap')]).toEqual([true, true, false])

    const odd = { base: 30_000, floor: 10_000, cap: 200_000 }
    expect(planProblem(plan(odd))).toBe('起始档要是游戏里有的档')
    expect([stakeFits(odd, 'base'), stakeFits(odd, 'floor'), stakeFits(odd, 'cap')]).toEqual([false, true, true])
  })
})

describe('方案的名字', () => {
  it('下拉和问话里写的名字：去掉首尾的空白，空着的写「（没有名字）」', () => {
    expect(planName({ name: '  超时升一档 ' })).toBe('超时升一档')
    expect(planName({ name: '' })).toBe('（没有名字）')
    expect(planName({ name: '   ' })).toBe('（没有名字）')
  })

  it('名字合不合格：有 1 到 40 个字，和面板底下那句话一样按字数算', () => {
    expect(nameFits('a')).toBe(true)
    expect(nameFits('  超时升一档  ')).toBe(true)
    expect(nameFits('')).toBe(false)
    expect(nameFits('   ')).toBe(false)
    expect(planProblem(plan({ name: '   ' }))).toBe('方案要有名字')
    // 「𠮷」一个字占两个码元：40 个是 40 个字，不是 80 个
    for (const letter of ['字', '𠮷']) {
      const full = letter.repeat(NAME_MAX)
      expect(nameFits(full)).toBe(true)
      expect(planProblem(plan({ name: full }))).toBeNull()
      expect(nameFits(`${full}${letter}`)).toBe(false)
      expect(planProblem(plan({ name: `${full}${letter}` }))).toBe('方案名最多 40 个字')
    }
  })
})

describe('没保存的修改', () => {
  const edited = { ...UP, base: 100_000 }
  const fresh = plan({ id: 'p-new', name: '新方案', rules: [] })

  it('按方案记着：换到别的方案再换回来，改的还在', () => {
    const drafts = withDraft(withDraft(new Map(), edited), { ...CALM, bankroll: 0 })
    expect(planNow(PLANS, drafts, 'p-up')).toBe(edited)
    expect(planNow(PLANS, drafts, 'p-calm')).toMatchObject({ bankroll: 0 })
    // 接着改同一个：换成新的样子
    expect(planNow(PLANS, withDraft(drafts, { ...edited, cap: 100_000 }), 'p-up')).toMatchObject({ base: 100_000, cap: 100_000 })
  })

  it('没改过的就是保存的那一份；新建的只在手上；没有这个方案、没选方案是没有', () => {
    expect(planNow(PLANS, new Map(), 'p-calm')).toBe(CALM)
    expect(planNow(PLANS, held(fresh), 'p-new')).toBe(fresh)
    expect(planNow(PLANS, new Map(), 'p-new')).toBeNull()
    expect(planNow(PLANS, held(fresh), null)).toBeNull()
  })

  it('改回和保存的一样了也照原样留着：名字末尾刚打的空格不会一打上就没了', () => {
    const typing = { ...UP, name: '超时升一档 ' }
    expect(planNow(PLANS, withDraft(new Map(), typing), 'p-up')?.name).toBe('超时升一档 ')
  })

  it('放弃、存好、删掉以后不再记着它；本来就没记时还是原来那一份', () => {
    const drafts = held(edited, fresh)
    expect([...withoutDraft(drafts, 'p-up').keys()]).toEqual(['p-new'])
    expect(planNow(PLANS, withoutDraft(drafts, 'p-up'), 'p-up')).toBe(UP)
    expect(withoutDraft(drafts, 'p-calm')).toBe(drafts)
  })

  it('换方案的时候收拾一下：和保存的一样的不留，真改过的、新建的都留着', () => {
    const drafts = held({ ...UP, name: ' 超时升一档' }, { ...CALM, bankroll: 0 }, fresh)
    expect([...tidyDrafts(drafts, PLANS).keys()]).toEqual(['p-calm', 'p-new'])
    // 已保存的方案没读出来：哪个都不丢
    expect([...tidyDrafts(drafts, []).keys()]).toEqual(['p-up', 'p-calm', 'p-new'])
  })

  it('不动原来的那一份', () => {
    const drafts = held(edited, fresh)
    withDraft(drafts, CALM)
    withoutDraft(drafts, 'p-up')
    tidyDrafts(drafts, [edited])
    expect([...drafts]).toEqual([['p-up', edited], ['p-new', fresh]])
  })
})

describe('「方案」下拉', () => {
  it('第一项是不套规则，然后是已保存的方案', () => {
    expect(NO_PLAN).toBe('')
    expect(NO_PLAN_LABEL).toBe('不套规则（只看实际）')
    expect(planChoices(PLANS, new Map())).toEqual([
      { value: '', text: '不套规则（只看实际）' }, { value: 'p-up', text: '超时升一档' }, { value: 'p-calm', text: '只用五万' },
    ])
    expect(planChoices([], new Map())).toEqual([{ value: '', text: '不套规则（只看实际）' }])
  })

  it('动过又改回来了、名字末尾多个空格：不算没保存，后面什么也不跟', () => {
    expect(planChoices(PLANS, held(UP)).map(choice => choice.text)).toEqual(['不套规则（只看实际）', '超时升一档', '只用五万'])
    expect(planChoices(PLANS, held({ ...UP, name: '超时升一档 ' }))[1].text).toBe('超时升一档')
  })

  it('有没保存的修改：写它现在的名字，后面跟着「（没保存）」；别的方案不跟', () => {
    expect(UNSAVED_MARK).toBe('（没保存）')
    expect(planChoices(PLANS, held({ ...UP, name: '超时升两档' }))).toEqual([
      { value: '', text: '不套规则（只看实际）' },
      { value: 'p-up', text: '超时升两档（没保存）' },
      { value: 'p-calm', text: '只用五万' },
    ])
    // 换到了别的方案：改过的那个还标着
    expect(planChoices(PLANS, held({ ...UP, base: 100_000 }, { ...CALM, bankroll: 0 })).map(choice => choice.text))
      .toEqual(['不套规则（只看实际）', '超时升一档（没保存）', '只用五万（没保存）'])
  })

  it('新建的、还没保存的也列在里面：按新建的先后排在最后，都带着「（没保存）」', () => {
    const drafts = held(plan({ id: 'p-new', name: '新方案', rules: [] }), plan({ id: 'p-more', name: '新方案 副本' }))
    expect(planChoices(PLANS, drafts)).toEqual([
      { value: '', text: '不套规则（只看实际）' }, { value: 'p-up', text: '超时升一档' },
      { value: 'p-calm', text: '只用五万' }, { value: 'p-new', text: '新方案（没保存）' },
      { value: 'p-more', text: '新方案 副本（没保存）' },
    ])
  })

  it('名字还空着的写「（没有名字）」', () => {
    expect(planChoices(PLANS, held({ ...UP, name: ' ' }))[1]).toEqual({ value: 'p-up', text: '（没有名字）（没保存）' })
  })

  it('正在用的是不是已经保存的那些里的一个：按 id 认', () => {
    expect(isSaved(PLANS, UP)).toBe(true)
    expect(isSaved(PLANS, { ...UP, name: '改过名字' })).toBe(true)
    expect(isSaved(PLANS, plan({ id: 'p-new' }))).toBe(false)
    expect(isSaved(PLANS, null)).toBe(false)
  })
})

describe('「新建方案」下拉', () => {
  const taken = takenIds(PLANS, EXAMPLES, new Map())

  it('「新建…」后面是空白方案，然后一个示例一项', () => {
    expect(NEW_PLAN_LABEL).toBe('新建…')
    const choices = createChoices(EXAMPLES)
    expect(choices.map(choice => choice.text)).toEqual(['空白方案', '示例：超时升一档', '示例：亏到 2,000 万就停'])
    // 每一项的值都不一样，也都不是「新建…」自己的那个空值
    const values = choices.map(choice => choice.value)
    expect(new Set(values).size).toBe(values.length)
    expect(values).not.toContain('')
    expect(createChoices([]).map(choice => choice.text)).toEqual(['空白方案'])
  })

  it('选了空白方案：名字「新方案」，没有规则，带一个没用过的 id，直接存得了', () => {
    const made = createPlan(createChoices(EXAMPLES)[0].value, EXAMPLES, taken)
    expect(made).toMatchObject({ name: '新方案', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, rules: [] })
    expect(taken).not.toContain(made?.id)
    expect(made && planProblem(made)).toBeNull()
  })

  it('选了一个示例：内容和名字照示例，换一个新 id；改它不动示例', () => {
    const made = createPlan(createChoices(EXAMPLES)[2].value, EXAMPLES, taken)
    expect(made).toEqual({ ...EXAMPLES[1], id: made?.id })
    expect(taken).not.toContain(made?.id)
    expect(made?.rules[0]).not.toBe(EXAMPLES[1].rules[0])
    expect(made?.rules[0].when).not.toBe(EXAMPLES[1].rules[0].when)
  })

  it('不是能新建的项就什么也不建', () => {
    expect(createPlan('', EXAMPLES, taken)).toBeNull()
    expect(createPlan('example:没有这个示例', EXAMPLES, taken)).toBeNull()
    expect(createPlan('p-up', EXAMPLES, taken)).toBeNull()
  })

  it('用掉的 id：已保存的、示例的、手上改着的（新建的还没保存）', () => {
    expect(taken).toEqual(['p-up', 'p-calm', 'ex-timeout', 'ex-stop'])
    expect(takenIds(PLANS, EXAMPLES, held({ ...UP, base: 100_000 }, plan({ id: 'p-new' }))))
      .toEqual(['p-up', 'p-calm', 'ex-timeout', 'ex-stop', 'p-new'])
  })
})

describe('规则的增、删、改、挪', () => {
  const three = plan({ rules: [rule('r1'), rule('r2'), rule('r3')] })
  const ids = (entry: ReplayPlan) => entry.rules.map(item => item.id)

  it('每个控件的名字以「第 N 条规则」开头，行上写「本场触发 N 次」', () => {
    expect(ruleTitle(0)).toBe('第 1 条规则')
    expect(ruleTitle(19)).toBe('第 20 条规则')
    expect(firesText(12)).toBe('本场触发 12 次')
    expect(firesText(0)).toBe('本场触发 0 次')
    expect(firesText(1234)).toBe('本场触发 1,234 次')
  })

  it('改一条：只换它，别的还是原来的那几条，原来的方案不动', () => {
    const changed = rule('r2', { on: false })
    const next = withRule(three, 1, changed)
    expect(next.rules[1]).toBe(changed)
    expect(next.rules[0]).toBe(three.rules[0])
    expect(next.rules[2]).toBe(three.rules[2])
    expect(three.rules[1].on).toBe(true)
    expect({ ...next, rules: [] }).toEqual({ ...three, rules: [] })
  })

  it('删一条', () => {
    expect(ids(withoutRule(three, 1))).toEqual(['r1', 'r3'])
    expect(ids(withoutRule(three, 0))).toEqual(['r2', 'r3'])
    expect(ids(three)).toEqual(['r1', 'r2', 'r3'])
  })

  it('加一条：排在最后，先是「这只超时了 → 升 1 档」，开着，直接存得了', () => {
    const next = withNewRule(three)
    expect(ids(next)).toEqual(['r1', 'r2', 'r3', 'r4'])
    expect(next.rules[3]).toEqual({ id: 'r4', on: true, when: blankWhen('timeout'), then: { kind: 'step', by: 1, stake: 0 } })
    expect(planProblem(next)).toBeNull()
    // 删掉中间的一条再加：不用回它的 id（重放的结果是按 id 认规则的）
    expect(ids(withNewRule(withoutRule(next, 1)))).toEqual(['r1', 'r3', 'r4', 'r5'])
  })

  it('已经有 20 条就不加，还是原来那个方案', () => {
    const almost = plan({ rules: Array.from({ length: MAX_RULES - 1 }, (_, index) => rule(`r${index + 1}`)) })
    const full = withNewRule(almost)
    expect(full.rules).toHaveLength(MAX_RULES)
    expect(planProblem(full)).toBeNull()
    expect(withNewRule(full)).toBe(full)
  })

  it('上移、下移一条', () => {
    expect(ids(withRuleMoved(three, 2, -1))).toEqual(['r1', 'r3', 'r2'])
    expect(ids(withRuleMoved(three, 0, 1))).toEqual(['r2', 'r1', 'r3'])
    expect(ids(withRuleMoved(three, 0, 2))).toEqual(['r2', 'r3', 'r1'])
    expect(ids(three)).toEqual(['r1', 'r2', 'r3'])
  })

  it('挪不动（到头了、没有这一条）还是原来那个方案', () => {
    expect(withRuleMoved(three, 0, -1)).toBe(three)
    expect(withRuleMoved(three, 2, 1)).toBe(three)
    expect(withRuleMoved(three, 1, 0)).toBe(three)
    expect(withRuleMoved(three, 3, -1)).toBe(three)
    expect(withRuleMoved(three, -1, 1)).toBe(three)
  })
})

describe('挪、删以后键盘焦点落在哪', () => {
  it('挪了一条：跟着它走，还落在挪它的那个按钮上，接着按就接着挪', () => {
    expect(focusAfterMove(2, -1, 4)).toEqual({ index: 1, part: 'up' })
    expect(focusAfterMove(1, 1, 4)).toEqual({ index: 2, part: 'down' })
  })

  it('挪到头了：那个按钮是灰的，换到反方向的按钮上', () => {
    expect(focusAfterMove(1, -1, 4)).toEqual({ index: 0, part: 'down' })
    expect(focusAfterMove(2, 1, 4)).toEqual({ index: 3, part: 'up' })
    // 只有两条：往哪边挪都到头
    expect(focusAfterMove(1, -1, 2)).toEqual({ index: 0, part: 'down' })
    expect(focusAfterMove(0, 1, 2)).toEqual({ index: 1, part: 'up' })
  })

  it('删了一条：落在补到它位置上的那一条的「删除」上，没有就前一条', () => {
    expect(focusAfterRemove(0, 3)).toBe(0)
    expect(focusAfterRemove(1, 3)).toBe(1)
    expect(focusAfterRemove(2, 3)).toBe(1)
  })

  it('删得一条都不剩：落在「加一条规则」上', () => {
    expect(focusAfterRemove(0, 1)).toBeNull()
  })
})

describe('面板上的说明', () => {
  it('规则清单下面常驻的那一句', () => {
    expect(RULES_NOTE).toBe('每只大怪打完时，从上到下把规则看一遍，成立的都执行，后面的盖过前面的。档位不会超出最低档和最高档。')
  })

  it('「每种条件怎么算」：每条一句整话，互不重复，条件的叫法和下拉里的一样', () => {
    expect(new Set(RULE_NOTES).size).toBe(RULE_NOTES.length)
    for (const note of RULE_NOTES) expect(note.endsWith('。')).toBe(true)
    const all = RULE_NOTES.join('')
    for (const kind of ['loss', 'gain', 'net', 'pnl', 'drawdown', 'high'] as const) {
      expect(all).toContain(`「${WHEN_KIND_LABELS[kind]}」`)
    }
  })

  it('不用「模拟」「回测」「基准」这几个词', () => {
    for (const text of [RULES_NOTE, ...RULE_NOTES]) expect(text).not.toMatch(/模拟|回测|基准/)
  })
})

describe('面板渲染出来的样子（静态渲染）', () => {
  const nothing = () => undefined
  /** drafts 不给时就是正在用的这一个：它不在已保存的那些里，就一定在手上改着的里面。 */
  const editor = (props: Partial<Parameters<typeof PlanEditor>[0]> = {}) =>
    renderToStaticMarkup(createElement(PlanEditor, {
      plans: PLANS, examples: EXAMPLES, drafts: props.draft ? held(props.draft) : new Map(), draft: null, dirty: false,
      unread: false, saving: false, fires: null, onReload: nothing, onPick: nothing, onCreate: nothing, onChange: nothing,
      onSave: nothing, onRevert: nothing, onDelete: nothing, ...props,
    }))
  /** 带这个 aria-label 的那个控件的开头标签；没有这个控件为 null。 */
  const find = (html: string, label: string) =>
    new RegExp(`<[a-z]+[^>]*aria-label="${label}"[^>]*>`).exec(html)?.[0] ?? null
  /** 同上，但这个控件得在：不在就算用例失败，免得「不带某个属性」的断言因为没找到控件白白通过。 */
  const tag = (html: string, label: string) => {
    const found = find(html, label)
    if (found === null) throw new Error(`没有找到「${label}」`)
    return found
  }
  /** 写着这几个字的那个按钮的开头标签（字前面可以有一个图标：图标只认到它自己的结尾，不跨到别的按钮上）；也得在。 */
  const button = (html: string, text: string) => {
    const found = new RegExp(`(<button[^>]*>)(?:<svg[^>]*>(?:(?!</svg>).)*</svg>)?${text}</button>`).exec(html)?.[1]
    if (found === undefined) throw new Error(`没有找到「${text}」按钮`)
    return found
  }
  const selectBody = (html: string, label: string) =>
    new RegExp(`<select[^>]*aria-label="${label}"[^>]*>(.*?)</select>`).exec(html)?.[1] ?? ''
  /** 这个下拉里各项的字。 */
  const options = (html: string, label: string) =>
    [...selectBody(html, label).matchAll(/<option[^>]*>(.*?)<\/option>/g)].map(match => match[1])
  /** 这个下拉现在选着的那一项的字。 */
  const chosen = (html: string, label: string) =>
    /<option[^>]*selected=""[^>]*>(.*?)<\/option>/.exec(selectBody(html, label))?.[1] ?? null
  /** 规则清单里的各条（每条是它那个 <li> 里的 HTML）。 */
  const rows = (html: string) => (/<ol[^>]*>(.*)<\/ol>/.exec(html)?.[1] ?? '').split('<li ').slice(1)

  it('样本里的方案都是合格的', () => {
    for (const entry of [UP, CALM, EVERY, ...EXAMPLES]) expect(planProblem(entry)).toBeNull()
  })

  it('没有方案：选方案的那一行和一句话，后面的都不显示', () => {
    const html = editor()
    expect(html).toContain('<section class="mg-panel wr-plan" aria-label="倍率方案">')
    expect(html).toContain('<h2>倍率方案</h2>')
    expect(options(html, '方案')).toEqual(['不套规则（只看实际）', '超时升一档', '只用五万'])
    expect(chosen(html, '方案')).toBe('不套规则（只看实际）')
    expect(options(html, '新建方案')).toEqual(['新建…', '空白方案', '示例：超时升一档', '示例：亏到 2,000 万就停'])
    expect(chosen(html, '新建方案')).toBe('新建…')
    expect(html).toContain('现在只看实际。选一个方案或新建一个，就能看到换一种倍率打法这一场会怎样。')
    // 没有可以复制、删除的
    expect(tag(html, '复制方案')).toContain('disabled=""')
    expect(tag(html, '删除方案')).toContain('disabled=""')
    expect(tag(html, '新建方案')).not.toContain('disabled')
    for (const text of ['<fieldset', '<ol', '加一条规则', '保存方案', '放弃修改', RULES_NOTE]) expect(html).not.toContain(text)
  })

  it('选了一个方案：基本设置的每一格都有名字，写着方案里的数', () => {
    const draft = plan({ bankroll: 120, stopGainWan: 3000, stopGainPct: 18, stopLossWan: 8000, chase: 800 })
    const html = editor({ plans: [draft, CALM], draft })
    expect(chosen(html, '方案')).toBe('超时升一档')
    expect(html).not.toContain('现在只看实际。')
    expect(html).toContain('<legend>基本</legend>')
    expect(html).toContain('<legend>规则</legend>')
    expect(tag(html, '方案名')).toContain('value="超时升一档"')
    expect(tag(html, '方案名')).toContain(`maxLength="${NAME_MAX}"`)
    for (const label of ['起始档', '最低档', '最高档']) {
      expect(options(html, label)).toEqual(['100', '1,000', '10,000', '50,000', '100,000', '200,000'])
    }
    expect([chosen(html, '起始档'), chosen(html, '最低档'), chosen(html, '最高档')]).toEqual(['50,000', '10,000', '200,000'])
    expect(tag(html, '余额倍数')).toContain('value="120"')
    expect(tag(html, '赚到多少万就停')).toContain('value="3000"')
    expect(tag(html, '亏到多少万就停')).toContain('value="8000"')
    expect(tag(html, '赚到本金的百分之几就停')).toContain('value="18"')
    expect(tag(html, '追分的倍数')).toContain('value="800"')
    for (const text of [
      '余额至少是倍率的', '不够就退一档；0 是不管余额', '赚到', '亏到', '万就停', '0 是不用', '赚到本金的', '% 就停',
      '0 是不用；和「赚到多少万」都填了时哪条先到按哪条', '追分：离目标差的金币', '至少是倍率的',
      '0 是不用；目标是近的那一条「赚了就停」', '<summary>追分怎么算</summary>', ...CHASE_NOTES,
    ]) {
      expect(html).toContain(text)
    }
    expect(html).not.toContain('aria-invalid="true"')
  })

  it('五个数的名字和面板底下那句话里的叫法一样', () => {
    const html = editor({ draft: UP })
    const fields = [
      ['bankroll', '余额倍数'], ['stopGainWan', '赚到多少万就停'], ['stopGainPct', '赚到本金的百分之几就停'],
      ['stopLossWan', '亏到多少万就停'], ['chase', '追分的倍数'],
    ] as const
    for (const [field, label] of fields) {
      expect(tag(html, label)).toContain('type="number"')
      expect(planProblem(plan({ [field]: -1 }))).toContain(`${label}要在 0 到 `)
    }
  })

  it('追分：填了倍数、可一条「赚了就停」都没设时，说一声不会追', () => {
    expect(chaseHint(plan())).toBe('0 是不用；目标是近的那一条「赚了就停」')
    expect(chaseHint(plan({ chase: 800 }))).toBe('没设「赚了就停」，不会追')
    expect(chaseHint(plan({ chase: 800, stopGainWan: 500 }))).toBe('0 是不用；目标是近的那一条「赚了就停」')
    expect(chaseHint(plan({ chase: 800, stopGainPct: 18 }))).toBe('0 是不用；目标是近的那一条「赚了就停」')
    expect(editor({ draft: plan({ chase: 800 }) })).toContain('<small>没设「赚了就停」，不会追</small>')
    expect(emptyRulesText(plan({ chase: 0, stopGainWan: 500 }))).toBe('还没有规则：这个方案一直用起始档。')
  })

  it('规则：一条一块，开关、条件、动作、上移下移删除都有名字', () => {
    const html = editor({ draft: UP })
    const [first, second] = rows(html)
    expect(rows(html)).toHaveLength(2)
    for (const label of [
      '第 1 条规则：启用', '第 1 条规则的条件', '第 1 条规则连续还是累计', '第 1 条规则满几只', '第 1 条规则的动作',
      '第 1 条规则升降的档数', '第 1 条规则上移', '第 1 条规则下移', '删除第 1 条规则',
    ]) {
      expect(find(first, label)).not.toBeNull()
    }
    expect(tag(first, '第 1 条规则：启用')).toContain('role="switch"')
    expect(tag(first, '第 1 条规则：启用')).toContain('checked=""')
    expect(first).toContain('>1.</span>')
    expect(second).toContain('>2.</span>')
    // 读下来是一句话：当 [条件] … 就 [动作] …
    const order = [
      '<span class="wr-plan-word">当</span>', 'aria-label="第 1 条规则的条件"',
      '<span class="wr-plan-word">就</span>', 'aria-label="第 1 条规则的动作"',
    ].map(part => first.indexOf(part))
    expect(order.every(at => at >= 0)).toBe(true)
    expect([...order].sort((a, b) => a - b)).toEqual(order)
    // 条件分两组
    expect(html).toContain('<optgroup label="看这一只">')
    expect(html).toContain('<optgroup label="看累计">')
    expect(options(first, '第 1 条规则的条件')).toEqual(WHEN_KINDS.map(kind => WHEN_KIND_LABELS[kind]))
    expect(options(first, '第 1 条规则的条件')).toEqual([
      '这只超时了', '这只打掉了', '打掉的倍数', '这只亏了', '这只赚了', '这只实扣的下数',
      '大怪盈亏（次）', '本场盈亏（万）', '比最高点回落', '回到最高点',
    ])
    expect(chosen(first, '第 1 条规则的条件')).toBe('这只超时了')
    expect(chosen(second, '第 2 条规则的条件')).toBe('这只打掉了')
    expect(options(first, '第 1 条规则的动作')).toEqual(['升', '降', '设成', '回到起始档', '这一场到此为止'])
    expect(chosen(first, '第 1 条规则的动作')).toBe('升')
    expect(chosen(second, '第 2 条规则的动作')).toBe('回到起始档')
    // 第一条不能再往上，最后一条不能再往下
    expect(tag(first, '第 1 条规则上移')).toContain('disabled=""')
    expect(tag(first, '第 1 条规则下移')).not.toContain('disabled')
    expect(tag(second, '第 2 条规则上移')).not.toContain('disabled')
    expect(tag(second, '第 2 条规则下移')).toContain('disabled=""')
    expect(tag(first, '删除第 1 条规则')).not.toContain('disabled')
    // 清单下面：加一条规则、常驻的那一句
    expect(button(html, '加一条规则')).not.toContain('disabled')
    expect(html).toContain(`<p class="wk-hint">${RULES_NOTE}</p>`)
    expect(html).toContain('每种条件怎么算')
  })

  it('规则的参数：照条件和动作的种类来', () => {
    const [timeout, payout, net, pnl, drawdown, high] = rows(editor({ draft: EVERY }))

    // 这只超时了：[连续 | 累计] [1] 只；升：[1] 档
    expect(options(timeout, '第 1 条规则连续还是累计')).toEqual(['连续', '累计'])
    expect(chosen(timeout, '第 1 条规则连续还是累计')).toBe('连续')
    expect(tag(timeout, '第 1 条规则满几只')).toContain('value="1"')
    expect(tag(timeout, '第 1 条规则升降的档数')).toContain('value="1"')
    for (const label of ['第 1 条规则怎么比', '第 1 条规则的倍数', '第 1 条规则要设成的档']) {
      expect(find(timeout, label)).toBeNull()
    }

    // 打掉的倍数：[至少 | 至多] [300] 倍，[连续 | 累计] [2] 只；降：档数写正的
    expect(options(payout, '第 2 条规则怎么比')).toEqual(['至少', '至多'])
    expect(tag(payout, '第 2 条规则的倍数')).toContain('value="300"')
    expect(payout).toContain('<span>倍，</span>')
    expect(chosen(payout, '第 2 条规则连续还是累计')).toBe('累计')
    expect(tag(payout, '第 2 条规则满几只')).toContain('value="2"')
    expect(chosen(payout, '第 2 条规则的动作')).toBe('降')
    expect(tag(payout, '第 2 条规则升降的档数')).toContain('value="2"')
    // 「至少 300 倍，」是一截，「累计 2 只」是一截，「2 档」是一截：一行放不下时在两截之间折，不把一截拆开
    const chunks = payout.split('<span class="wr-plan-chunk">').slice(1)
    expect(chunks).toHaveLength(3)
    for (const label of ['第 2 条规则怎么比', '第 2 条规则的倍数']) {
      expect(find(chunks[0], label)).not.toBeNull()
      expect(find(chunks[1], label)).toBeNull()
    }
    for (const label of ['第 2 条规则连续还是累计', '第 2 条规则满几只']) {
      expect(find(chunks[0], label)).toBeNull()
      expect(find(chunks[1], label)).not.toBeNull()
    }
    expect(find(chunks[2], '第 2 条规则升降的档数')).not.toBeNull()

    // 大怪盈亏（次）：[亏到 | 赚到 | 亏损回到…以内 | 盈利回落到…以内] [300] 次，「亏到」「赚到」后面多一个勾选
    expect(options(net, '第 3 条规则怎么比')).toEqual(['亏到', '赚到', '亏损回到…以内', '盈利回落到…以内'])
    expect(chosen(net, '第 3 条规则怎么比')).toBe('亏到')
    expect(tag(net, '第 3 条规则的次数')).toContain('value="300"')
    expect(net).toContain('<span>次</span>')
    expect(tag(net, '第 3 条规则每多这么多再触发一次')).toContain('checked=""')
    // 勾着的时候数不能小于 1
    expect(tag(net, '第 3 条规则的次数')).toContain('min="1"')
    for (const label of ['第 3 条规则满几只', '第 3 条规则连续还是累计']) expect(find(net, label)).toBeNull()
    // 设成：只列最低档到最高档之间的
    expect(options(net, '第 3 条规则要设成的档')).toEqual(['10,000', '50,000', '100,000', '200,000'])
    expect(chosen(net, '第 3 条规则要设成的档')).toBe('100,000')
    expect(find(net, '第 3 条规则升降的档数')).toBeNull()

    // 本场盈亏（万）：单位是万；「回到…以内」没有那个勾选
    expect(chosen(pnl, '第 4 条规则怎么比')).toBe('盈利回落到…以内')
    expect(tag(pnl, '第 4 条规则的金额')).toContain('value="2000"')
    expect(tag(pnl, '第 4 条规则的金额')).toContain('min="0"')
    expect(pnl).toContain('<span>万</span>')
    expect(find(pnl, '第 4 条规则每多这么多再触发一次')).toBeNull()
    // 回到起始档：没有参数
    for (const label of ['第 4 条规则升降的档数', '第 4 条规则要设成的档']) expect(find(pnl, label)).toBeNull()

    // 比最高点回落：至少 [3000] 万
    expect(drawdown).toContain('<span>至少</span>')
    expect(tag(drawdown, '第 5 条规则的金额')).toContain('value="3000"')
    expect(tag(drawdown, '第 5 条规则的金额')).toContain('min="1"')
    expect(find(drawdown, '第 5 条规则怎么比')).toBeNull()
    expect(chosen(drawdown, '第 5 条规则的动作')).toBe('这一场到此为止')

    // 回到最高点：没有参数
    expect(chosen(high, '第 6 条规则的条件')).toBe('回到最高点')
    expect(high.split('<select').length - 1).toBe(2)
    expect(high).not.toContain('type="number"')
  })

  it('规则关着：那一条标成关着的，开关没勾上', () => {
    const list = rows(editor({ draft: EVERY }))
    expect(list[5]).toContain('class="wr-plan-rule wr-plan-rule-off"')
    expect(tag(list[5], '第 6 条规则：启用')).not.toContain('checked')
    expect(list[0]).toContain('class="wr-plan-rule"')
  })

  it('这一场每条规则触发了几次：0 次也写；结果里没有这条规则就不写', () => {
    const fires = new Map([['r1', 12], ['r2', 0]])
    const [first, second] = rows(editor({ draft: UP, fires }))
    expect(first).toContain('本场触发 12 次')
    expect(second).toContain('本场触发 0 次')
    // 重放以后才加的那一条：结果里还没有它
    const added = rows(editor({ draft: withNewRule(UP), dirty: true, fires }))
    expect(added).toHaveLength(3)
    expect(added[2]).not.toContain('本场触发')
    // 还没有重放的结果
    expect(editor({ draft: UP })).not.toContain('本场触发')
  })

  it('没有规则：说这个方案一直用起始档，还能加规则', () => {
    const html = editor({ draft: CALM })
    expect(html).toContain('还没有规则：这个方案一直用起始档。')
    // 会追分时起始档上照样加档；填了追分、可没设「赚了就停」的不追
    expect(editor({ draft: { ...CALM, chase: 800, stopGainWan: 500 } })).toContain('还没有规则：这个方案用起始档，追分照加。')
    expect(editor({ draft: { ...CALM, chase: 800, stopGainPct: 18 } })).toContain('还没有规则：这个方案用起始档，追分照加。')
    expect(editor({ draft: { ...CALM, chase: 800 } })).toContain('还没有规则：这个方案一直用起始档。')
    expect(html).not.toContain('<ol')
    expect(button(html, '加一条规则')).not.toContain('disabled')
    expect(html).toContain(RULES_NOTE)
  })

  it('到 20 条规则：「加一条规则」禁用，旁边说明', () => {
    const full = plan({ rules: Array.from({ length: MAX_RULES }, (_, index) => rule(`r${index + 1}`)) })
    const html = editor({ draft: full })
    expect(rows(html)).toHaveLength(20)
    expect(button(html, '加一条规则')).toContain('disabled=""')
    expect(html).toContain('<small>最多 20 条规则</small>')
    expect(tag(html, '删除第 20 条规则')).not.toContain('disabled')
    // 没到 20 条不写
    expect(editor({ draft: withoutRule(full, 0) })).not.toContain('最多 20 条规则')
  })

  it('到 20 个方案：不能再新建、复制，还能删', () => {
    const many = Array.from({ length: MAX_PLANS }, (_, index) => plan({ id: `p-${index}`, name: `方案 ${index + 1}` }))
    const html = editor({ plans: many, draft: many[0] })
    expect(tag(html, '新建方案')).toContain('disabled=""')
    expect(tag(html, '复制方案')).toContain('disabled=""')
    expect(tag(html, '删除方案')).not.toContain('disabled')
    expect(options(html, '方案')).toHaveLength(MAX_PLANS + 1)
  })

  it('没有修改：底下的两个按钮都点不了，也不说有没保存的修改', () => {
    const html = editor({ draft: UP })
    expect(button(html, '放弃修改')).toContain('disabled=""')
    expect(button(html, '保存方案')).toContain('disabled=""')
    expect(html).not.toContain('有没保存的修改')
    expect(html).not.toContain('mg-field-error')
    expect(html).not.toContain('wr-plan-spin')
    expect(tag(html, '复制方案')).not.toContain('disabled')
    expect(tag(html, '删除方案')).not.toContain('disabled')
    expect(tag(html, '删除方案')).toContain('aria-expanded="false"')
  })

  it('有没保存的修改：下拉里那一项后面跟着「（没保存）」，底下说一句，两个按钮都能点', () => {
    const html = editor({ draft: { ...UP, name: '超时升两档' }, dirty: true })
    expect(options(html, '方案')).toEqual(['不套规则（只看实际）', '超时升两档（没保存）', '只用五万'])
    expect(chosen(html, '方案')).toBe('超时升两档（没保存）')
    expect(html).toContain('<p class="wr-plan-dirty">有没保存的修改</p>')
    expect(button(html, '放弃修改')).not.toContain('disabled')
    expect(button(html, '保存方案')).not.toContain('disabled')
  })

  it('新建的、还没保存的方案：列在下拉的最后，放弃就是不要它了', () => {
    const fresh = plan({ id: 'p-new', name: '新方案', rules: [] })
    const html = editor({ draft: fresh, dirty: true })
    expect(options(html, '方案')).toEqual(['不套规则（只看实际）', '超时升一档', '只用五万', '新方案（没保存）'])
    expect(chosen(html, '方案')).toBe('新方案（没保存）')
    expect(button(html, '放弃修改')).toContain('title="不要这个新方案了，回到「不套规则」"')
    expect(button(html, '保存方案')).not.toContain('disabled')
    // 已保存的方案上「放弃修改」不带这句
    expect(button(editor({ draft: UP, dirty: true }), '放弃修改')).not.toContain('title=')
  })

  it('已保存的方案没读出来：说一声，给一个再读一次的按钮；手上新建的照样能用', () => {
    const fresh = plan({ id: 'p-new', name: '新方案', rules: [] })
    const html = editor({ plans: [], draft: fresh, dirty: true, unread: true })
    expect(html).toContain('已保存的方案没读出来，下拉里没有它们。')
    expect(button(html, '再读一次')).not.toContain('disabled')
    expect(options(html, '方案')).toEqual(['不套规则（只看实际）', '新方案（没保存）'])
    expect(button(html, '保存方案')).not.toContain('disabled')
    // 读出来了就不说
    expect(editor({ draft: UP })).not.toContain('没读出来')
  })

  it('方案不合格：底下写那句话，不能保存，还能放弃', () => {
    const bad = plan({ rules: [rule('r1', { when: { ...blankWhen('timeout'), count: 0 } })] })
    const html = editor({ draft: bad, dirty: true })
    expect(html).toContain('<p class="mg-field-error">第 1 条规则：满几只要在 1 到 50 之间</p>')
    expect(html).toContain('aria-live="polite"')
    expect(html).not.toContain('有没保存的修改')
    expect(button(html, '保存方案')).toContain('disabled=""')
    expect(button(html, '放弃修改')).not.toContain('disabled')
    // 那一格里还是打的那个 0，没被悄悄改回去
    expect(tag(html, '第 1 条规则满几只')).toContain('value="0"')
    expect(tag(html, '第 1 条规则满几只')).toContain('min="1"')
  })

  it('名字空着、档位排反了：那一格标出来，底下说是哪里', () => {
    const unnamed = editor({ draft: { ...UP, name: '  ' }, dirty: true })
    expect(tag(unnamed, '方案名')).toContain('aria-invalid="true"')
    expect(unnamed).toContain('<p class="mg-field-error">方案要有名字</p>')
    expect(chosen(unnamed, '方案')).toBe('（没有名字）（没保存）')

    const upside = editor({ draft: { ...UP, floor: 100_000 }, dirty: true })
    expect(tag(upside, '最低档')).toContain('aria-invalid="true"')
    expect(tag(upside, '起始档')).not.toContain('aria-invalid')
    expect(tag(upside, '最高档')).not.toContain('aria-invalid')
    expect(upside).toContain('<p class="mg-field-error">最低档不能高于起始档</p>')
  })

  it('改了最高档以后，规则里原来设成的档落在外面：下拉里还列着它，标出来', () => {
    const moved = plan({ cap: 50_000, rules: [rule('r1', { then: { kind: 'set', by: 1, stake: 200_000 } })] })
    const html = editor({ draft: moved, dirty: true })
    expect(options(html, '第 1 条规则要设成的档')).toEqual(['10,000', '50,000', '200,000'])
    expect(chosen(html, '第 1 条规则要设成的档')).toBe('200,000')
    expect(tag(html, '第 1 条规则要设成的档')).toContain('aria-invalid="true"')
    expect(html).toContain('<p class="mg-field-error">第 1 条规则：要设成的档不在最低档和最高档之间</p>')
    expect(button(html, '保存方案')).toContain('disabled=""')

    // 在范围里面的不标
    const fine = editor({ draft: plan({ rules: [rule('r1', { then: { kind: 'set', by: 1, stake: 200_000 } })] }) })
    expect(options(fine, '第 1 条规则要设成的档')).toEqual(['10,000', '50,000', '100,000', '200,000'])
    expect(tag(fine, '第 1 条规则要设成的档')).not.toContain('aria-invalid')
  })

  it('正在保存：两个按钮都点不了，保存上转圈，选方案的那一行也点不了', () => {
    const html = editor({ draft: { ...UP, name: '超时升两档' }, dirty: true, saving: true })
    expect(button(html, '放弃修改')).toContain('disabled=""')
    expect(button(html, '保存方案')).toContain('disabled=""')
    expect(html).toContain('wr-plan-spin')
    for (const label of ['方案', '新建方案', '复制方案', '删除方案']) expect(tag(html, label)).toContain('disabled=""')
    // 字还在：下拉里的名字、没保存的记号
    expect(chosen(html, '方案')).toBe('超时升两档（没保存）')
  })

  it('面板上不用「模拟」「回测」「基准」这几个词', () => {
    for (const html of [editor(), editor({ draft: EVERY, dirty: true, fires: new Map([['r1', 3]]) })]) {
      expect(html).not.toMatch(/模拟|回测|基准/)
    }
  })
})
