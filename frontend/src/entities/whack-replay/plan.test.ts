import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  BANKROLL_MAX, CHASE_MAX, COUNT_MAX, GAIN_PCT_MAX, ID_PATTERN, MAX_PLANS, MAX_RULES, NAME_MAX, NET_MAX, PAYOUT_MAX, REPEAT_LABEL, STEP_MAX,
  STREAK_LABELS, TAPS_MAX, THEN_CHOICES, THEN_CHOICE_LABELS, THEN_KINDS, WAN_MAX, WHEN_GROUPS, WHEN_KINDS,
  WHEN_KIND_LABELS, WHEN_LINES, WHEN_LINE_LABELS, WHEN_OP_LABELS, WHEN_VALUE_RANGES, WHEN_VALUE_UNITS, blankPlan,
  blankRule, blankWhen, changeThenChoice, changeThenKind, changeWhenKind, copyPlan, findRule, fromExample,
  isCompareWhen, isCountWhen, isTotalWhen, isValueWhen, lineOf, newPlanId, newRuleId, planProblem, plansProblem,
  ruleNumber, ruleSentence, samePlan, stakesWithin, thenChoiceOf, thenSentence, toPlanWire, toPlansBody,
  toReplayPlan, toReplayPlanBook, whenSentence, withLine,
  type ReplayPlan, type ReplayRule, type ReplayThen, type ReplayThenKind, type ReplayWhen, type ReplayWhenKind,
} from './plan'
import type { ReplayPlanWire, ReplayRuleWire } from './wire'

/** 十种条件、四种动作都有，每一条都是后端的规范形式：只带那一种用得上的字段。 */
const RULES: ReplayRuleWire[] = [
  { id: 'r1', on: true, when: { kind: 'timeout', count: 1, streak: true }, then: { kind: 'step', by: 1 } },
  { id: 'r2', on: true, when: { kind: 'kill', count: 3, streak: false }, then: { kind: 'base' } },
  { id: 'r3', on: false, when: { kind: 'payout', op: 'gte', value: 300, count: 1, streak: true }, then: { kind: 'set', stake: 200_000 } },
  { id: 'r4', on: true, when: { kind: 'loss', count: 2, streak: true }, then: { kind: 'step', by: -2 } },
  { id: 'r5', on: true, when: { kind: 'gain', count: 1, streak: true }, then: { kind: 'step', by: -1 } },
  { id: 'r6', on: true, when: { kind: 'taps', op: 'lte', value: 150, count: 2, streak: false }, then: { kind: 'step', by: 1 } },
  { id: 'r7', on: true, when: { kind: 'net', side: 'loss', mode: 'reach', value: 300, repeat: true }, then: { kind: 'step', by: 1 } },
  { id: 'r8', on: true, when: { kind: 'pnl', side: 'gain', mode: 'back', value: 2000.5, repeat: false }, then: { kind: 'base' } },
  { id: 'r9', on: true, when: { kind: 'drawdown', value: 3000 }, then: { kind: 'stop' } },
  { id: 'r10', on: true, when: { kind: 'high' }, then: { kind: 'base' } },
]

const WIRE: ReplayPlanWire = {
  id: 'p-k3x9', name: '超时升一档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stop_gain_wan: 0,
  stop_gain_pct: 18, stop_loss_wan: 3000, chase: 800, rules: RULES,
}

/** 后端给的四个示例（stake_rules.py 的 EXAMPLE_PLANS）。 */
const EXAMPLES: ReplayPlanWire[] = [
  {
    id: 'ex-timeout', name: '超时升一档，打掉回起始档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100,
    stop_gain_wan: 0, stop_gain_pct: 0, stop_loss_wan: 0, chase: 0,
    rules: [
      { id: 'r1', on: true, when: { kind: 'timeout', count: 1, streak: true }, then: { kind: 'step', by: 1 } },
      { id: 'r2', on: true, when: { kind: 'kill', count: 1, streak: true }, then: { kind: 'base' } },
    ],
  },
  {
    id: 'ex-net', name: '大怪盈亏每多亏 300 次升一档，每多赚 300 次降一档', base: 50_000, floor: 10_000, cap: 200_000,
    bankroll: 100, stop_gain_wan: 0, stop_gain_pct: 0, stop_loss_wan: 0, chase: 0,
    rules: [
      { id: 'r1', on: true, when: { kind: 'net', side: 'loss', mode: 'reach', value: 300, repeat: true }, then: { kind: 'step', by: 1 } },
      { id: 'r2', on: true, when: { kind: 'net', side: 'gain', mode: 'reach', value: 300, repeat: true }, then: { kind: 'step', by: -1 } },
    ],
  },
  {
    id: 'ex-payout', name: '打出 300 倍以上回起始档，连着 2 只超时降一档', base: 100_000, floor: 10_000, cap: 200_000,
    bankroll: 100, stop_gain_wan: 0, stop_gain_pct: 0, stop_loss_wan: 0, chase: 0,
    rules: [
      { id: 'r1', on: true, when: { kind: 'payout', op: 'gte', value: 300, count: 1, streak: true }, then: { kind: 'base' } },
      { id: 'r2', on: true, when: { kind: 'timeout', count: 2, streak: true }, then: { kind: 'step', by: -1 } },
    ],
  },
  {
    id: 'ex-flat', name: '一直用 5 万档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stop_gain_wan: 0,
    stop_gain_pct: 0, stop_loss_wan: 0, chase: 0, rules: [],
  },
]

function plan(patch: Partial<ReplayPlan> = {}): ReplayPlan {
  return {
    id: 'p-1', name: '试试', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0, stopGainPct: 0,
    stopLossWan: 0, chase: 0, rules: [], ...patch,
  }
}

function when(kind: ReplayWhenKind, patch: Partial<ReplayWhen> = {}): ReplayWhen {
  return { ...blankWhen(kind), ...patch }
}

function then(kind: ReplayThenKind, patch: Partial<ReplayThen> = {}): ReplayThen {
  return { kind, by: 1, stake: 0, ...patch }
}

function rule(patch: Partial<ReplayRule> = {}): ReplayRule {
  return { id: 'r1', on: true, when: when('timeout'), then: then('step'), ...patch }
}

/** 只有这一条规则的方案哪里不合格。 */
function ruleProblem(patch: Partial<ReplayRule>): string | null {
  return planProblem(plan({ rules: [rule(patch)] }))
}

/** 类型上写不出来的内容：从别处（存着的草稿、假数据）来的东西可能是这样。 */
function odd<T>(value: unknown): T {
  return value as T
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('方案的来回', () => {
  it('每种条件和动作读进来再写回去，就是后端的规范形式', () => {
    const read = toReplayPlan(WIRE)!
    expect(read.rules.map(entry => entry.when.kind)).toEqual(WHEN_KINDS)
    expect(new Set(read.rules.map(entry => entry.then.kind))).toEqual(new Set(THEN_KINDS))
    // 严格相等：多带一个这一种用不上的键也算不一样
    expect(toPlanWire(read)).toStrictEqual(WIRE)
  })

  it('读进来的模型是驼峰的，这一种用不到的字段留在缺省值上', () => {
    const read = toReplayPlan(WIRE)!
    expect({ ...read, rules: [] }).toEqual({
      id: 'p-k3x9', name: '超时升一档', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0,
      stopGainPct: 18, stopLossWan: 3000, chase: 800, rules: [],
    })
    expect(read.rules[0]).toEqual({
      id: 'r1', on: true,
      when: { kind: 'timeout', count: 1, streak: true, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'step', by: 1, stake: 0 },
    })
    expect(read.rules[2]).toEqual({
      id: 'r3', on: false,
      when: { kind: 'payout', count: 1, streak: true, op: 'gte', value: 300, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'set', by: 1, stake: 200_000 },
    })
    expect(read.rules[7].when).toEqual({
      kind: 'pnl', count: 1, streak: true, op: 'gte', value: 2000.5, side: 'gain', mode: 'back', repeat: false,
    })
    expect(read.rules[9]).toEqual({
      id: 'r10', on: true,
      when: { kind: 'high', count: 1, streak: true, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'base', by: 1, stake: 0 },
    })
  })

  it('缺的字段补缺省的', () => {
    const bare = toReplayPlan({ id: 'p-1', name: '光的', base: 1000, floor: 100, cap: 10_000 })!
    expect(bare).toEqual({
      id: 'p-1', name: '光的', base: 1000, floor: 100, cap: 10_000, bankroll: 100, stopGainWan: 0, stopGainPct: 0,
      stopLossWan: 0, chase: 0, rules: [],
    })
    const [first, second, third] = toReplayPlan({
      ...WIRE,
      rules: [
        { id: 'a', when: { kind: 'payout' }, then: { kind: 'step' } },
        { id: 'b', on: false, when: { kind: 'net' }, then: { kind: 'set' } },
        { id: 'c', on: null, when: { kind: 'taps', count: null, value: 20 }, then: { kind: 'stop' } },
      ],
    })!.rules
    expect(first).toEqual({
      id: 'a', on: true,
      when: { kind: 'payout', count: 1, streak: true, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'step', by: 1, stake: 0 },
    })
    expect(second).toEqual({
      id: 'b', on: false,
      when: { kind: 'net', count: 1, streak: true, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'set', by: 1, stake: 0 },
    })
    // null 和没带一样
    expect(third).toMatchObject({ on: true, when: { kind: 'taps', count: 1, value: 20 } })
  })

  it('这一种条件、动作用不上的字段带了也不读，写回去也不带', () => {
    const read = toReplayPlan({
      ...WIRE,
      rules: [{
        id: 'r1', on: true,
        when: { kind: 'timeout', count: 2, streak: false, op: '差不多', value: '很多', side: 5, mode: null, repeat: 'yes' },
        then: { kind: 'base', by: 9.5, stake: '高' },
      }],
    })!
    expect(read.rules[0]).toEqual({
      id: 'r1', on: true,
      when: { kind: 'timeout', count: 2, streak: false, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'base', by: 1, stake: 0 },
    })
    expect(toPlanWire(read).rules[0]).toStrictEqual({
      id: 'r1', on: true, when: { kind: 'timeout', count: 2, streak: false }, then: { kind: 'base' },
    })
  })

  it('形状不对的方案不要', () => {
    expect(toReplayPlan(null)).toBeNull()
    expect(toReplayPlan([WIRE])).toBeNull()
    expect(toReplayPlan('p-1')).toBeNull()
    const { id: _id, ...noId } = WIRE
    const { base: _base, ...noBase } = WIRE
    expect(toReplayPlan(noId)).toBeNull()
    expect(toReplayPlan(noBase)).toBeNull()
    expect(toReplayPlan({ ...WIRE, id: 7 })).toBeNull()
    expect(toReplayPlan({ ...WIRE, name: null })).toBeNull()
    expect(toReplayPlan({ ...WIRE, base: '50000' })).toBeNull()
    expect(toReplayPlan({ ...WIRE, floor: 10_000.5 })).toBeNull()
    expect(toReplayPlan({ ...WIRE, cap: true })).toBeNull()
    expect(toReplayPlan({ ...WIRE, bankroll: '100' })).toBeNull()
    expect(toReplayPlan({ ...WIRE, stop_gain_wan: 0.5 })).toBeNull()
    expect(toReplayPlan({ ...WIRE, stop_loss_wan: [] })).toBeNull()
    expect(toReplayPlan({ ...WIRE, stop_gain_pct: '18' })).toBeNull()
    expect(toReplayPlan({ ...WIRE, chase: 2.5 })).toBeNull()
    expect(toReplayPlan({ ...WIRE, rules: {} })).toBeNull()
  })

  it('有一条规则形状不对，整个方案都不要', () => {
    const [first] = RULES
    const withRule = (entry: unknown) => toReplayPlan({ ...WIRE, rules: [first, entry] })
    expect(withRule(first)).not.toBeNull()
    expect(withRule(null)).toBeNull()
    expect(withRule({ ...first, id: 3 })).toBeNull()
    expect(withRule({ ...first, on: 'yes' })).toBeNull()
    expect(withRule({ id: 'x', on: true, then: first.then })).toBeNull()
    expect(withRule({ id: 'x', on: true, when: first.when })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'often' } })).toBeNull()
    expect(withRule({ ...first, then: { kind: 'jump' } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'timeout', count: '2' } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'timeout', count: 2.5 } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'kill', streak: 1 } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'payout', op: 'eq', value: 300 } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'taps', value: '150' } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'net', side: 'both' } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'pnl', mode: 'near' } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'net', repeat: 1 } })).toBeNull()
    expect(withRule({ ...first, when: { kind: 'drawdown', value: Number.NaN } })).toBeNull()
    expect(withRule({ ...first, then: { kind: 'step', by: 1.5 } })).toBeNull()
    expect(withRule({ ...first, then: { kind: 'set', stake: '50000' } })).toBeNull()
  })

  it('数在不在范围里读的时候不管：读得进来，再由 planProblem 说哪里不对', () => {
    const read = toReplayPlan({ ...WIRE, rules: [{ ...RULES[0], when: { kind: 'timeout', count: 99 } }] })!
    expect(read.rules[0].when.count).toBe(99)
    expect(planProblem(read)).toBe('第 1 条规则：满几只要在 1 到 50 之间')
  })

  it('后端的四个示例都读得进来、合格，写回去一样', () => {
    for (const example of EXAMPLES) {
      const read = toReplayPlan(example)!
      expect(planProblem(read)).toBeNull()
      expect(toPlanWire(read)).toStrictEqual(example)
    }
    expect(EXAMPLES.map(example => toReplayPlan(example)!.rules.map(ruleSentence))).toEqual([
      ['大怪超时 → 升 1 档', '打掉大怪 → 回到起始档'],
      ['大怪盈亏每多亏 300 次 → 升 1 档', '大怪盈亏每多赚 300 次 → 降 1 档'],
      ['打出至少 300 倍 → 回到起始档', '连续 2 只超时 → 降 1 档'],
      [],
    ])
  })

  it('已保存的方案和示例一起读；有一个读不出来，整个回答都不要', () => {
    const book = toReplayPlanBook({ ok: true, plans: [WIRE], examples: EXAMPLES })!
    expect(book.plans.map(entry => entry.id)).toEqual(['p-k3x9'])
    expect(book.examples.map(entry => entry.id)).toEqual(['ex-timeout', 'ex-net', 'ex-payout', 'ex-flat'])
    expect(toReplayPlanBook({ ok: true, plans: [], examples: [] })).toEqual({ plans: [], examples: [] })
    expect(toReplayPlanBook({ ok: true, plans: [WIRE, { ...WIRE, base: null }], examples: EXAMPLES })).toBeNull()
    expect(toReplayPlanBook({ ok: true, plans: [WIRE], examples: [{}] })).toBeNull()
    expect(toReplayPlanBook({ ok: true, plans: [WIRE] })).toBeNull()
    expect(toReplayPlanBook({ ok: true, examples: EXAMPLES })).toBeNull()
    expect(toReplayPlanBook(null)).toBeNull()
  })

  it('发给后端的名字去掉首尾的空白；整份保存的请求体是 plans', () => {
    expect(toPlanWire(plan({ name: '  慢慢来 ' })).name).toBe('慢慢来')
    const body = toPlansBody([toReplayPlan(WIRE)!, toReplayPlan(EXAMPLES[3])!])
    expect(body).toStrictEqual({ plans: [WIRE, EXAMPLES[3]] })
  })

  it('不合格的草稿也写得出来：用不上的字段照样不带', () => {
    const draft = plan({
      rules: [
        rule({ when: when('net', { mode: 'back', repeat: true, count: 9 }), then: then('step', { by: 0, stake: 50_000 }) }),
        rule({ id: 'r2', when: odd<ReplayWhen>({ ...when('high'), kind: 'often' }) }),
      ],
    })
    expect(toPlanWire(draft).rules).toStrictEqual([
      { id: 'r1', on: true, when: { kind: 'net', side: 'loss', mode: 'back', value: 300, repeat: true }, then: { kind: 'step', by: 0 } },
      { id: 'r2', on: true, when: { kind: 'often' }, then: { kind: 'step', by: 1 } },
    ])
  })
})

describe('方案哪里不合格', () => {
  /** 后端 stake_rules.plan_from_json 会说的每一句，和一个让它说这一句的方案。 */
  const SENTENCES: readonly (readonly [string, ReplayPlan])[] = [
    ['方案的格式不对', odd<ReplayPlan>({ ...plan(), base: '50000' })],
    ['第 1 条规则：格式不对', plan({ rules: [rule({ id: 'r 1' })] })],
    ['方案要有名字', plan({ name: '   ' })],
    ['方案名最多 40 个字', plan({ name: '名'.repeat(41) })],
    ['方案的 id 不合格', plan({ id: 'p 1' })],
    ['起始档要是游戏里有的档', plan({ base: 20_000 })],
    ['最低档要是游戏里有的档', plan({ floor: 5000 })],
    ['最高档要是游戏里有的档', plan({ cap: 300_000 })],
    ['最低档不能高于起始档', plan({ floor: 100_000 })],
    ['最高档不能低于起始档', plan({ cap: 10_000 })],
    ['余额倍数要在 0 到 1000000 之间', plan({ bankroll: 1_000_001 })],
    ['赚到多少万就停要在 0 到 10000000 之间', plan({ stopGainWan: 10_000_001 })],
    ['赚到本金的百分之几就停要在 0 到 10000 之间', plan({ stopGainPct: 10_001 })],
    ['亏到多少万就停要在 0 到 10000000 之间', plan({ stopLossWan: -1 })],
    ['追分的倍数要在 0 到 100000 之间', plan({ chase: -1 })],
    ['规则最多 20 条', plan({ rules: Array.from({ length: 21 }, (_, index) => rule({ id: `r${index + 1}` })) })],
    ['规则的 id 重复了', plan({ rules: [rule(), rule()] })],
    ['第 1 条规则：不认识的条件', plan({ rules: [rule({ when: odd<ReplayWhen>({ ...when('high'), kind: 'often' }) })] })],
    ['第 1 条规则：不认识的动作', plan({ rules: [rule({ then: odd<ReplayThen>({ ...then('base'), kind: 'jump' }) })] })],
    ['第 1 条规则：满几只要在 1 到 50 之间', plan({ rules: [rule({ when: when('timeout', { count: 0 }) })] })],
    ['第 1 条规则：倍数要在 1 到 5000 之间', plan({ rules: [rule({ when: when('payout', { value: 0 }) })] })],
    ['第 1 条规则：下数要在 1 到 2000 之间', plan({ rules: [rule({ when: when('taps', { value: 2001 }) })] })],
    ['第 1 条规则：次数要在 0 到 1000000 之间', plan({ rules: [rule({ when: when('net', { value: 1_000_001 }) })] })],
    ['第 1 条规则：金额要在 0 到 10000000 万之间', plan({ rules: [rule({ when: when('pnl', { value: -1 }) })] })],
    ['第 1 条规则：金额要在 1 到 10000000 万之间', plan({ rules: [rule({ when: when('drawdown', { value: 0 }) })] })],
    [
      '第 1 条规则：「每多这么多再触发一次」的数不能小于 1',
      plan({ rules: [rule({ when: when('net', { repeat: true, value: 0.5 }) })] }),
    ],
    [
      '第 1 条规则：「回到…以内」不能和「每多这么多再触发一次」一起用',
      plan({ rules: [rule({ when: when('pnl', { mode: 'back', repeat: true }) })] }),
    ],
    ['第 1 条规则：升降的档数要在 1 到 5 之间', plan({ rules: [rule({ then: then('step', { by: 0 }) })] })],
    ['第 1 条规则：要设成的档不在最低档和最高档之间', plan({ rules: [rule({ then: then('set', { stake: 100 }) })] })],
  ]

  it('每一句都和后端说的一字不差', () => {
    for (const [sentence, bad] of SENTENCES) expect(planProblem(bad)).toBe(sentence)
    expect(new Set(SENTENCES.map(([sentence]) => sentence)).size).toBe(29)
  })

  it('合格的方案没有话说', () => {
    expect(planProblem(plan())).toBeNull()
    expect(planProblem(toReplayPlan(WIRE)!)).toBeNull()
    expect(planProblem(plan({ rules: [rule()] }))).toBeNull()
  })

  it('方案的格式不对：不是方案，或者哪一项不是该有的那种东西', () => {
    const says = (value: unknown) => planProblem(odd<ReplayPlan>(value))
    expect(says(null)).toBe('方案的格式不对')
    expect(says('p-1')).toBe('方案的格式不对')
    expect(says([plan()])).toBe('方案的格式不对')
    expect(says({ ...plan(), id: 7 })).toBe('方案的格式不对')
    expect(says({ ...plan(), name: undefined })).toBe('方案的格式不对')
    expect(says({ ...plan(), rules: null })).toBe('方案的格式不对')
    expect(says({ ...plan(), floor: '10000' })).toBe('方案的格式不对')
    // true 不是 1
    expect(says({ ...plan(), cap: true })).toBe('方案的格式不对')
    expect(says({ ...plan(), bankroll: null })).toBe('方案的格式不对')
    expect(says({ ...plan(), stopGainWan: '0' })).toBe('方案的格式不对')
    expect(says({ ...plan(), stopLossWan: [] })).toBe('方案的格式不对')
    expect(says({ ...plan(), stopGainPct: '18' })).toBe('方案的格式不对')
    expect(says({ ...plan(), chase: undefined })).toBe('方案的格式不对')
    // 格式先看：名字也不对时说的还是格式
    expect(says({ ...plan(), name: '', base: '50000' })).toBe('方案的格式不对')
  })

  it('是数但不是整数的：算哪个范围里都没有它，说的是各自的那一句', () => {
    expect(planProblem(plan({ base: 50_000.5 }))).toBe('起始档要是游戏里有的档')
    expect(planProblem(plan({ floor: Number.NaN }))).toBe('最低档要是游戏里有的档')
    expect(planProblem(plan({ cap: Number.POSITIVE_INFINITY }))).toBe('最高档要是游戏里有的档')
    expect(planProblem(plan({ bankroll: 99.5 }))).toBe('余额倍数要在 0 到 1000000 之间')
    expect(planProblem(plan({ bankroll: Number.NaN }))).toBe('余额倍数要在 0 到 1000000 之间')
    expect(planProblem(plan({ stopGainWan: 0.5 }))).toBe('赚到多少万就停要在 0 到 10000000 之间')
    expect(planProblem(plan({ stopLossWan: Number.POSITIVE_INFINITY }))).toBe('亏到多少万就停要在 0 到 10000000 之间')
    expect(planProblem(plan({ stopGainPct: 18.5 }))).toBe('赚到本金的百分之几就停要在 0 到 10000 之间')
    expect(planProblem(plan({ chase: Number.NaN }))).toBe('追分的倍数要在 0 到 100000 之间')
    expect(ruleProblem({ when: when('timeout', { count: 1.5 }) })).toBe('第 1 条规则：满几只要在 1 到 50 之间')
    expect(ruleProblem({ when: when('taps', { value: Number.NaN }) })).toBe('第 1 条规则：下数要在 1 到 2000 之间')
    expect(ruleProblem({ when: when('pnl', { value: Number.POSITIVE_INFINITY }) }))
      .toBe('第 1 条规则：金额要在 0 到 10000000 万之间')
    expect(ruleProblem({ then: then('step', { by: 1.5 }) })).toBe('第 1 条规则：升降的档数要在 1 到 5 之间')
    expect(ruleProblem({ then: then('set', { stake: 50_000.5 }) })).toBe('第 1 条规则：要设成的档不在最低档和最高档之间')
  })

  it('有几处不对时说最前面的那一处，先后和后端一样', () => {
    // 名字 → id → 三个档 → 档的大小 → 余额倍数 → 止盈（万、本金的百分之几） → 止损 → 追分 → 规则的条数
    const all = plan({
      name: '', id: 'p 1', base: 20_000, floor: 5000, cap: 300_000, bankroll: -1, stopGainWan: -1, stopGainPct: -1,
      stopLossWan: -1, chase: -1,
      rules: Array.from({ length: 21 }, () => rule({ when: when('timeout', { count: 0 }) })),
    })
    const steps: readonly (readonly [string, Partial<ReplayPlan>])[] = [
      ['方案要有名字', { name: '试试' }],
      ['方案的 id 不合格', { id: 'p-1' }],
      ['起始档要是游戏里有的档', { base: 100_000 }],
      ['最低档要是游戏里有的档', { floor: 200_000 }],
      ['最高档要是游戏里有的档', { cap: 50_000 }],
      ['最低档不能高于起始档', { floor: 10_000 }],
      ['最高档不能低于起始档', { cap: 200_000 }],
      ['余额倍数要在 0 到 1000000 之间', { bankroll: 100 }],
      ['赚到多少万就停要在 0 到 10000000 之间', { stopGainWan: 0 }],
      ['赚到本金的百分之几就停要在 0 到 10000 之间', { stopGainPct: 0 }],
      ['亏到多少万就停要在 0 到 10000000 之间', { stopLossWan: 0 }],
      ['追分的倍数要在 0 到 100000 之间', { chase: 0 }],
      ['规则最多 20 条', { rules: [rule({ when: when('timeout', { count: 0 }) }), rule(), odd<ReplayRule>(null)] }],
      // 规则：先看每一条的形状，再看 id 重复，最后一条一条看内容
      ['第 3 条规则：格式不对', { rules: [rule({ when: when('timeout', { count: 0 }) }), rule()] }],
      ['规则的 id 重复了', { rules: [rule({ when: when('timeout', { count: 0 }) }), rule({ id: 'r2' })] }],
      ['第 1 条规则：满几只要在 1 到 50 之间', { rules: [rule(), rule({ id: 'r2' })] }],
    ]
    let current = all
    for (const [sentence, fix] of steps) {
      expect(planProblem(current)).toBe(sentence)
      current = { ...current, ...fix }
    }
    expect(planProblem(current)).toBeNull()
  })

  it('一条规则里有几处不对：先认条件和动作的种类，再看字段，再看条件，最后看动作', () => {
    const strange = odd<ReplayWhen>({ ...when('high'), kind: 'often' })
    const jump = odd<ReplayThen>({ ...then('base'), kind: 'jump' })
    expect(ruleProblem({ when: strange, then: jump })).toBe('第 1 条规则：不认识的条件')
    // 动作不认识：条件里的数不对也先说动作
    expect(ruleProblem({ when: when('timeout', { count: 0 }), then: jump })).toBe('第 1 条规则：不认识的动作')
    expect(ruleProblem({ when: odd<ReplayWhen>({ ...when('payout'), op: 'eq' }), then: jump }))
      .toBe('第 1 条规则：不认识的动作')
    // 动作的字段不是数：条件里的数不对也先说格式
    expect(ruleProblem({ when: when('timeout', { count: 0 }), then: odd<ReplayThen>({ kind: 'step', by: '1', stake: 0 }) }))
      .toBe('第 1 条规则：格式不对')
    // 条件：满几只 → 数的范围 → 每多这么多；然后才是动作
    const messy = when('net', { value: -1, mode: 'back', repeat: true })
    expect(ruleProblem({ when: messy, then: then('step', { by: 0 }) })).toBe('第 1 条规则：次数要在 0 到 1000000 之间')
    expect(ruleProblem({ when: { ...messy, value: 0 }, then: then('step', { by: 0 }) }))
      .toBe('第 1 条规则：「回到…以内」不能和「每多这么多再触发一次」一起用')
    expect(ruleProblem({ when: { ...messy, value: 0, mode: 'reach' }, then: then('step', { by: 0 }) }))
      .toBe('第 1 条规则：「每多这么多再触发一次」的数不能小于 1')
    expect(ruleProblem({ when: { ...messy, value: 1, mode: 'reach' }, then: then('step', { by: 0 }) }))
      .toBe('第 1 条规则：升降的档数要在 1 到 5 之间')
    expect(ruleProblem({ when: when('payout', { count: 0, value: 0 }) })).toBe('第 1 条规则：满几只要在 1 到 50 之间')
  })

  it('名字去掉首尾的空白再看，按字数算', () => {
    expect(planProblem(plan({ name: '' }))).toBe('方案要有名字')
    expect(planProblem(plan({ name: `  ${'名'.repeat(40)}  ` }))).toBeNull()
    expect(planProblem(plan({ name: '名'.repeat(41) }))).toBe('方案名最多 40 个字')
    // 一个表情是一个字（后端按字数算），不是两个
    expect(planProblem(plan({ name: '🐻'.repeat(40) }))).toBeNull()
    expect(planProblem(plan({ name: '🐻'.repeat(41) }))).toBe('方案名最多 40 个字')
  })

  it('id 只能是 1–40 个字母、数字、- 或 _', () => {
    expect(planProblem(plan({ id: 'A_b-9' }))).toBeNull()
    expect(planProblem(plan({ id: 'p'.repeat(40) }))).toBeNull()
    for (const id of ['', 'p'.repeat(41), '方案', 'p.1', 'p 1']) expect(planProblem(plan({ id }))).toBe('方案的 id 不合格')
  })

  it('三个档都得是游戏里有的，最低档 ≤ 起始档 ≤ 最高档', () => {
    for (const stake of [100, 1000, 10_000, 50_000, 100_000, 200_000]) {
      expect(planProblem(plan({ base: stake, floor: stake, cap: stake }))).toBeNull()
    }
    expect(planProblem(plan({ base: 0 }))).toBe('起始档要是游戏里有的档')
    expect(planProblem(plan({ floor: 0 }))).toBe('最低档要是游戏里有的档')
    expect(planProblem(plan({ cap: 500_000 }))).toBe('最高档要是游戏里有的档')
    expect(planProblem(plan({ base: 1000, floor: 10_000 }))).toBe('最低档不能高于起始档')
    expect(planProblem(plan({ base: 200_000, cap: 100_000 }))).toBe('最高档不能低于起始档')
  })

  it('余额倍数、止盈止损和追分的范围，两头都算在内', () => {
    expect(planProblem(plan({ bankroll: 0, stopGainWan: 0, stopGainPct: 0, stopLossWan: 0, chase: 0 }))).toBeNull()
    expect(planProblem(plan({
      bankroll: BANKROLL_MAX, stopGainWan: WAN_MAX, stopGainPct: GAIN_PCT_MAX, stopLossWan: WAN_MAX, chase: CHASE_MAX,
    }))).toBeNull()
    expect(planProblem(plan({ stopGainPct: GAIN_PCT_MAX + 1 }))).toBe('赚到本金的百分之几就停要在 0 到 10000 之间')
    expect(planProblem(plan({ chase: CHASE_MAX + 1 }))).toBe('追分的倍数要在 0 到 100000 之间')
    expect(planProblem(plan({ bankroll: -1 }))).toBe('余额倍数要在 0 到 1000000 之间')
    expect(planProblem(plan({ stopGainWan: -1 }))).toBe('赚到多少万就停要在 0 到 10000000 之间')
    expect(planProblem(plan({ stopLossWan: WAN_MAX + 1 }))).toBe('亏到多少万就停要在 0 到 10000000 之间')
  })

  it('规则最多 20 条，id 不能重复', () => {
    const many = (length: number) => Array.from({ length }, (_, index) => rule({ id: `r${index + 1}` }))
    expect(planProblem(plan({ rules: many(MAX_RULES) }))).toBeNull()
    expect(planProblem(plan({ rules: many(MAX_RULES + 1) }))).toBe('规则最多 20 条')
    expect(planProblem(plan({ rules: [rule({ id: 'a' }), rule({ id: 'b' }), rule({ id: 'a' })] }))).toBe('规则的 id 重复了')
  })

  it('规则里的问题说是第几条；关着的规则也得合格', () => {
    const bad = rule({ id: 'r9', when: when('timeout', { count: 0 }) })
    expect(planProblem(plan({ rules: [rule(), bad] }))).toBe('第 2 条规则：满几只要在 1 到 50 之间')
    expect(planProblem(plan({ rules: [rule(), rule({ id: 'r2' }), { ...bad, on: false }] })))
      .toBe('第 3 条规则：满几只要在 1 到 50 之间')
    // 两条都不合格：说前面那一条
    expect(planProblem(plan({ rules: [{ ...bad, id: 'r8', then: then('step', { by: 9 }) }, bad] })))
      .toBe('第 1 条规则：满几只要在 1 到 50 之间')
  })

  it('一条规则的格式不对：不是规则，id 不合格，或者哪个字段不是该有的那种东西', () => {
    const says = (value: unknown) => planProblem(plan({ rules: [odd<ReplayRule>(value)] }))
    expect(says(null)).toBe('第 1 条规则：格式不对')
    expect(says('r1')).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), id: '' })).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), id: 'r'.repeat(41) })).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), id: 5 })).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), on: 1 })).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), when: null })).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), then: [] })).toBe('第 1 条规则：格式不对')
    // 条件、动作上没写是哪一种
    expect(says({ ...rule(), when: { ...when('timeout'), kind: 5 } })).toBe('第 1 条规则：格式不对')
    expect(says({ ...rule(), then: { by: 1, stake: 0 } })).toBe('第 1 条规则：格式不对')
    // 这一种用得上的字段不是该有的那种东西
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('timeout'), count: '2' }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('kill'), streak: 'yes' }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('payout'), op: 'eq' }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('taps'), value: true }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('drawdown'), value: '3000' }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('net'), side: 'both' }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('pnl'), mode: 'near' }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ when: odd<ReplayWhen>({ ...when('net'), repeat: 0 }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ then: odd<ReplayThen>({ kind: 'step', by: '1', stake: 0 }) }))).toBe('第 1 条规则：格式不对')
    expect(says(rule({ then: odd<ReplayThen>({ kind: 'set', by: 1, stake: null }) }))).toBe('第 1 条规则：格式不对')
  })

  it('这一种条件、动作用不上的字段不看', () => {
    const loose = odd<ReplayWhen>({
      kind: 'timeout', count: 1, streak: true, op: 'eq', value: Number.NaN, side: 'both', mode: 'back', repeat: true,
    })
    expect(ruleProblem({ when: loose, then: then('base', { by: 0, stake: 7 }) })).toBeNull()
    expect(ruleProblem({ when: when('high', { count: 0 }) })).toBeNull()
    expect(ruleProblem({ when: when('drawdown', { count: 99, repeat: true, mode: 'back' }) })).toBeNull()
  })

  it('满几只 1–50', () => {
    for (const kind of ['timeout', 'kill', 'payout', 'loss', 'gain', 'taps'] as const) {
      expect(ruleProblem({ when: when(kind, { count: 1 }) })).toBeNull()
      expect(ruleProblem({ when: when(kind, { count: COUNT_MAX }) })).toBeNull()
      expect(ruleProblem({ when: when(kind, { count: 0 }) })).toBe('第 1 条规则：满几只要在 1 到 50 之间')
      expect(ruleProblem({ when: when(kind, { count: COUNT_MAX + 1 }) })).toBe('第 1 条规则：满几只要在 1 到 50 之间')
    }
  })

  it('带数的五种条件各有各的范围，两头都算在内，可以是小数', () => {
    const says = (kind: ReplayWhenKind, value: number) => ruleProblem({ when: when(kind, { value }) })
    expect([says('payout', 1), says('payout', PAYOUT_MAX), says('payout', 2.5)]).toEqual([null, null, null])
    expect(says('payout', 0.99)).toBe('第 1 条规则：倍数要在 1 到 5000 之间')
    expect(says('payout', PAYOUT_MAX + 1)).toBe('第 1 条规则：倍数要在 1 到 5000 之间')
    expect([says('taps', 1), says('taps', TAPS_MAX)]).toEqual([null, null])
    expect(says('taps', 0)).toBe('第 1 条规则：下数要在 1 到 2000 之间')
    expect(says('taps', TAPS_MAX + 1)).toBe('第 1 条规则：下数要在 1 到 2000 之间')
    expect([says('net', 0), says('net', NET_MAX)]).toEqual([null, null])
    expect(says('net', -1)).toBe('第 1 条规则：次数要在 0 到 1000000 之间')
    expect(says('net', NET_MAX + 1)).toBe('第 1 条规则：次数要在 0 到 1000000 之间')
    expect([says('pnl', 0), says('pnl', WAN_MAX), says('pnl', 0.5)]).toEqual([null, null, null])
    expect(says('pnl', -0.5)).toBe('第 1 条规则：金额要在 0 到 10000000 万之间')
    expect(says('pnl', WAN_MAX + 1)).toBe('第 1 条规则：金额要在 0 到 10000000 万之间')
    expect([says('drawdown', 1), says('drawdown', WAN_MAX)]).toEqual([null, null])
    expect(says('drawdown', 0.5)).toBe('第 1 条规则：金额要在 1 到 10000000 万之间')
    expect(says('drawdown', WAN_MAX + 1)).toBe('第 1 条规则：金额要在 1 到 10000000 万之间')
  })

  it('「每多这么多再触发一次」只能和「亏到」「赚到」一起用，数至少是 1', () => {
    for (const kind of ['net', 'pnl'] as const) {
      expect(ruleProblem({ when: when(kind, { repeat: true, value: 1 }) })).toBeNull()
      expect(ruleProblem({ when: when(kind, { side: 'gain', repeat: true, value: 1 }) })).toBeNull()
      expect(ruleProblem({ when: when(kind, { repeat: true, value: 0 }) }))
        .toBe('第 1 条规则：「每多这么多再触发一次」的数不能小于 1')
      // 不勾的时候 0 是可以的
      expect(ruleProblem({ when: when(kind, { repeat: false, value: 0 }) })).toBeNull()
      expect(ruleProblem({ when: when(kind, { mode: 'back', repeat: false, value: 0 }) })).toBeNull()
      expect(ruleProblem({ when: when(kind, { mode: 'back', repeat: true }) }))
        .toBe('第 1 条规则：「回到…以内」不能和「每多这么多再触发一次」一起用')
      // 「回到…以内」勾着它：数小不小另说，先说这两样不能一起用
      expect(ruleProblem({ when: when(kind, { mode: 'back', repeat: true, value: 0 }) }))
        .toBe('第 1 条规则：「回到…以内」不能和「每多这么多再触发一次」一起用')
    }
  })

  it('升降 1–5 档，不能是 0', () => {
    for (const by of [1, STEP_MAX, -1, -STEP_MAX]) expect(ruleProblem({ then: then('step', { by }) })).toBeNull()
    for (const by of [0, STEP_MAX + 1, -STEP_MAX - 1]) {
      expect(ruleProblem({ then: then('step', { by }) })).toBe('第 1 条规则：升降的档数要在 1 到 5 之间')
    }
  })

  it('要设成的档得是游戏里有的，而且在最低档和最高档之间', () => {
    const says = (stake: number, patch: Partial<ReplayPlan> = {}) =>
      planProblem(plan({ ...patch, rules: [rule({ then: then('set', { stake }) })] }))
    expect([says(10_000), says(50_000), says(200_000)]).toEqual([null, null, null])
    expect(says(1000)).toBe('第 1 条规则：要设成的档不在最低档和最高档之间')
    expect(says(200_000, { cap: 100_000 })).toBe('第 1 条规则：要设成的档不在最低档和最高档之间')
    expect(says(60_000)).toBe('第 1 条规则：要设成的档不在最低档和最高档之间')
    expect(says(0)).toBe('第 1 条规则：要设成的档不在最低档和最高档之间')
  })

  it('整份方案：先一个一个看，再看个数和 id', () => {
    const good = (id: string) => plan({ id })
    expect(plansProblem([])).toBeNull()
    expect(plansProblem([good('a'), good('b')])).toBeNull()
    // 只有一个方案时不说是第几个
    expect(plansProblem([plan({ name: '' })])).toBe('方案要有名字')
    expect(plansProblem([good('a'), plan({ id: 'b', name: '' })])).toBe('第 2 个方案：方案要有名字')
    expect(plansProblem([good('a'), plan({ id: 'b', rules: [rule({ then: then('step', { by: 0 }) })] })]))
      .toBe('第 2 个方案：第 1 条规则：升降的档数要在 1 到 5 之间')
    const many = (length: number) => Array.from({ length }, (_, index) => good(`p-${index}`))
    expect(plansProblem(many(MAX_PLANS))).toBeNull()
    expect(plansProblem(many(MAX_PLANS + 1))).toBe('方案最多 20 个')
    expect(plansProblem([good('a'), good('b'), good('a')])).toBe('方案的 id 重复了')
  })
})

describe('新建、复制', () => {
  it('新方案的 id 合格，各不相同', () => {
    const made = Array.from({ length: 200 }, () => newPlanId([]))
    expect(new Set(made).size).toBe(200)
    expect(made.every(id => ID_PATTERN.test(id))).toBe(true)
    expect(made.every(id => id.startsWith('p-'))).toBe(true)
  })

  it('新方案的 id 撞上已有的就再取一个', () => {
    const uuid = vi.spyOn(globalThis.crypto, 'randomUUID')
      .mockReturnValueOnce('aaaaaaaa-0000-4000-8000-000000000000')
      .mockReturnValueOnce('aaaaaaaa-0000-4000-8000-000000000001')
      .mockReturnValueOnce('bbbbbbbb-0000-4000-8000-000000000000')
    expect(newPlanId(new Set(['p-aaaaaaaa', 'p-1']))).toBe('p-bbbbbbbb')
    expect(uuid).toHaveBeenCalledTimes(3)
  })

  it('新规则的 id 是「r」加一个比已有的都大的数', () => {
    expect(newRuleId(plan())).toBe('r1')
    expect(newRuleId(plan({ rules: [rule({ id: 'r1' }), rule({ id: 'r2' })] }))).toBe('r3')
    // 删掉中间的一条再加：不用回它的 id
    expect(newRuleId(plan({ rules: [rule({ id: 'r1' }), rule({ id: 'r7' })] }))).toBe('r8')
    // 别的写法的 id 不碍事
    expect(newRuleId(plan({ rules: [rule({ id: 'first' }), rule({ id: 'r-2' }), rule({ id: 'R9' })] }))).toBe('r1')
    expect(newRuleId(plan({ rules: [rule({ id: 'r007' })] }))).toBe('r8')
    let grown = plan()
    for (let index = 0; index < MAX_RULES; index += 1) grown = { ...grown, rules: [...grown.rules, blankRule(grown)] }
    expect(grown.rules.map(entry => entry.id)).toEqual(Array.from({ length: MAX_RULES }, (_, index) => `r${index + 1}`))
    expect(planProblem(grown)).toBeNull()
  })

  it('空白方案：名字「新方案」，起始档 5 万、1 万到 20 万、余额 100 倍，不追分，没有规则，存得了', () => {
    const blank = blankPlan(['p-1'])
    expect(blank).toEqual({
      id: blank.id, name: '新方案', base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stopGainWan: 0,
      stopGainPct: 0, stopLossWan: 0, chase: 0, rules: [],
    })
    expect(ID_PATTERN.test(blank.id)).toBe(true)
    expect(blank.id).not.toBe('p-1')
    expect(planProblem(blank)).toBeNull()
  })

  it('新加的规则是「超时 → 升 1 档」，开着，存得了', () => {
    const made = blankRule(plan({ rules: [rule({ id: 'r1' })] }))
    expect(made).toEqual({
      id: 'r2', on: true,
      when: { kind: 'timeout', count: 1, streak: true, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false },
      then: { kind: 'step', by: 1, stake: 0 },
    })
    expect(ruleSentence(made)).toBe('大怪超时 → 升 1 档')
    expect(planProblem(plan({ rules: [rule({ id: 'r1' }), made] }))).toBeNull()
  })

  it('每一种新选的条件一开始就存得了', () => {
    for (const kind of WHEN_KINDS) {
      expect(blankWhen(kind).kind).toBe(kind)
      expect(ruleProblem({ when: blankWhen(kind) })).toBeNull()
    }
    expect(WHEN_KINDS.filter(isValueWhen).map(kind => blankWhen(kind).value)).toEqual([300, 150, 300, 2000, 3000])
    expect(blankWhen('high').value).toBe(0)
  })

  it('复制：换一个新 id，名字后面加「 副本」，内容一样', () => {
    const source = toReplayPlan(WIRE)!
    const copy = copyPlan(source, [source.id])
    expect(copy.id).not.toBe(source.id)
    expect(ID_PATTERN.test(copy.id)).toBe(true)
    expect(copy.name).toBe('超时升一档 副本')
    expect({ ...copy, id: source.id, name: source.name }).toEqual(source)
    // 规则是另一份：改副本动不到原来的
    expect(copy.rules).not.toBe(source.rules)
    expect(copy.rules[0]).not.toBe(source.rules[0])
    expect(copy.rules[0].when).not.toBe(source.rules[0].when)
    expect(planProblem(copy)).toBeNull()
    expect(copyPlan(plan({ name: '  慢慢来  ' }), []).name).toBe('慢慢来 副本')
  })

  it('复制名字很长的方案：截短以后加「 副本」，还在 40 个字以内', () => {
    const copy = copyPlan(plan({ name: '名'.repeat(NAME_MAX) }), [])
    expect(copy.name).toBe(`${'名'.repeat(NAME_MAX - 3)} 副本`)
    expect([...copy.name]).toHaveLength(NAME_MAX)
    expect(planProblem(copy)).toBeNull()
  })

  it('从示例新建：内容和名字照示例，换一个新 id', () => {
    const example = toReplayPlan(EXAMPLES[0])!
    const made = fromExample(example, ['p-1'])
    expect(made.id).not.toBe('ex-timeout')
    expect(ID_PATTERN.test(made.id)).toBe(true)
    expect({ ...made, id: example.id }).toEqual(example)
    expect(made.rules[0]).not.toBe(example.rules[0])
    expect(planProblem(made)).toBeNull()
  })
})

describe('改种类', () => {
  it('条件分得清是哪一类', () => {
    expect(WHEN_KINDS.filter(isCountWhen)).toEqual(['timeout', 'kill', 'payout', 'loss', 'gain', 'taps'])
    expect(WHEN_KINDS.filter(isCompareWhen)).toEqual(['payout', 'taps'])
    expect(WHEN_KINDS.filter(isTotalWhen)).toEqual(['net', 'pnl'])
    expect(WHEN_KINDS.filter(isValueWhen)).toEqual(['payout', 'taps', 'net', 'pnl', 'drawdown'])
  })

  it('换成同一种：原样', () => {
    const same = when('payout', { value: 88 })
    expect(changeWhenKind(same, 'payout')).toBe(same)
    const step = then('step', { by: -3 })
    expect(changeThenKind(step, 'step', plan())).toBe(step)
  })

  it('看这一只的几种之间换：满几只和连续 / 累计留着', () => {
    const three = when('timeout', { count: 3, streak: false })
    expect(changeWhenKind(three, 'kill')).toEqual(when('kill', { count: 3, streak: false }))
    expect(changeWhenKind(three, 'loss')).toEqual(when('loss', { count: 3, streak: false }))
    // 换成带数的：数先写一个常用的
    expect(changeWhenKind(three, 'payout')).toEqual(when('payout', { count: 3, streak: false, op: 'gte', value: 300 }))
  })

  it('倍数和下数之间换：至少 / 至多也留着，数不是一回事', () => {
    const few = when('payout', { op: 'lte', value: 20, count: 2, streak: false })
    expect(changeWhenKind(few, 'taps')).toEqual(when('taps', { op: 'lte', value: 150, count: 2, streak: false }))
    // 换成不比数的：至少 / 至多和数回到缺省值
    expect(changeWhenKind(few, 'gain')).toEqual({
      kind: 'gain', count: 2, streak: false, op: 'gte', value: 0, side: 'loss', mode: 'reach', repeat: false,
    })
  })

  it('大怪盈亏和本场盈亏之间换：亏到 / 赚到那一项和「每多这么多」留着，数重新写', () => {
    const climb = when('net', { side: 'gain', mode: 'reach', repeat: true, value: 50 })
    expect(changeWhenKind(climb, 'pnl')).toEqual(when('pnl', { side: 'gain', mode: 'reach', repeat: true, value: 2000 }))
    const back = when('pnl', { side: 'loss', mode: 'back', value: 500 })
    expect(changeWhenKind(back, 'net')).toEqual(when('net', { side: 'loss', mode: 'back', value: 300 }))
  })

  it('不是一类的之间换：全部重新开始', () => {
    const climb = when('net', { side: 'gain', mode: 'back', value: 50 })
    expect(changeWhenKind(climb, 'timeout')).toEqual(blankWhen('timeout'))
    expect(changeWhenKind(climb, 'drawdown')).toEqual(blankWhen('drawdown'))
    expect(changeWhenKind(climb, 'high')).toEqual(blankWhen('high'))
    expect(changeWhenKind(when('timeout', { count: 5, streak: false }), 'pnl')).toEqual(blankWhen('pnl'))
    expect(changeWhenKind(when('drawdown', { value: 9 }), 'payout')).toEqual(blankWhen('payout'))
  })

  it('不管从哪一种换到哪一种，换完都存得了', () => {
    for (const from of WHEN_KINDS) {
      for (const to of WHEN_KINDS) {
        const changed = changeWhenKind(blankWhen(from), to)
        expect(changed.kind).toBe(to)
        expect(ruleProblem({ when: changed })).toBeNull()
      }
    }
  })

  it('换动作：字段回到缺省值，设成某一档时先用起始档', () => {
    const base = plan({ base: 100_000 })
    expect(changeThenKind(then('step', { by: -3 }), 'set', base)).toEqual({ kind: 'set', by: 1, stake: 100_000 })
    expect(changeThenKind(then('set', { stake: 200_000 }), 'step', base)).toEqual({ kind: 'step', by: 1, stake: 0 })
    expect(changeThenKind(then('set', { stake: 200_000 }), 'base', base)).toEqual({ kind: 'base', by: 1, stake: 0 })
    expect(changeThenKind(then('step', { by: 4 }), 'stop', base)).toEqual({ kind: 'stop', by: 1, stake: 0 })
    for (const from of THEN_KINDS) {
      for (const to of THEN_KINDS) {
        const changed = changeThenKind(then(from, { stake: from === 'set' ? 10_000 : 0 }), to, base)
        expect(planProblem({ ...base, rules: [rule({ then: changed })] })).toBeNull()
      }
    }
  })

  it('盈亏条件的下拉：四项对上 side 和 mode', () => {
    expect(WHEN_LINES.map(line => lineOf(withLine(blankWhen('net'), line)))).toEqual(WHEN_LINES)
    expect(lineOf(when('net'))).toBe('loss_reach')
    expect(withLine(when('pnl'), 'gain_back')).toMatchObject({ kind: 'pnl', side: 'gain', mode: 'back', value: 2000 })
    expect(withLine(when('net'), 'gain_reach')).toMatchObject({ side: 'gain', mode: 'reach' })
    expect(withLine(when('net'), 'loss_back')).toMatchObject({ side: 'loss', mode: 'back' })
  })

  it('换成「回到…以内」时把「每多这么多再触发一次」去掉；换回来不会自己勾上', () => {
    const stairs = when('net', { repeat: true })
    expect(withLine(stairs, 'gain_reach').repeat).toBe(true)
    const back = withLine(stairs, 'loss_back')
    expect(back.repeat).toBe(false)
    expect(ruleProblem({ when: back })).toBeNull()
    expect(withLine(back, 'loss_reach').repeat).toBe(false)
  })

  it('动作的下拉：五项，升和降看 by 的正负', () => {
    expect(thenChoiceOf(then('step', { by: 2 }))).toBe('up')
    expect(thenChoiceOf(then('step', { by: -1 }))).toBe('down')
    expect(THEN_KINDS.filter(kind => kind !== 'step').map(kind => thenChoiceOf(then(kind)))).toEqual(['set', 'base', 'stop'])
    const base = plan({ base: 100_000 })
    const up = then('step', { by: 2 })
    expect(changeThenChoice(up, 'up', base)).toBe(up)
    // 升换成降：档数留着
    expect(changeThenChoice(up, 'down', base)).toEqual({ kind: 'step', by: -2, stake: 0 })
    expect(changeThenChoice(then('step', { by: -3 }), 'up', base)).toEqual({ kind: 'step', by: 3, stake: 0 })
    expect(changeThenChoice(up, 'set', base)).toEqual({ kind: 'set', by: 1, stake: 100_000 })
    expect(changeThenChoice(then('set', { stake: 200_000 }), 'down', base)).toEqual({ kind: 'step', by: -1, stake: 0 })
    expect(changeThenChoice(then('base'), 'up', base)).toEqual({ kind: 'step', by: 1, stake: 0 })
    expect(changeThenChoice(up, 'base', base)).toEqual({ kind: 'base', by: 1, stake: 0 })
    expect(changeThenChoice(up, 'stop', base)).toEqual({ kind: 'stop', by: 1, stake: 0 })
    for (const from of THEN_CHOICES) {
      for (const to of THEN_CHOICES) {
        const changed = changeThenChoice(changeThenChoice(then('base'), from, base), to, base)
        expect(thenChoiceOf(changed)).toBe(to)
        expect(planProblem({ ...base, rules: [rule({ then: changed })] })).toBeNull()
      }
    }
  })

  it('「设成」能选的档：最低档到最高档之间的', () => {
    expect(stakesWithin(plan())).toEqual([10_000, 50_000, 100_000, 200_000])
    expect(stakesWithin(plan({ floor: 100, cap: 1000 }))).toEqual([100, 1000])
    expect(stakesWithin(plan({ floor: 50_000, cap: 50_000 }))).toEqual([50_000])
    expect(stakesWithin(plan({ floor: 200_000, cap: 100 }))).toEqual([])
  })
})

describe('一句话', () => {
  it('看这一只的条件：满 1 只、连续几只、累计几只', () => {
    const three = (kind: ReplayWhenKind, patch: Partial<ReplayWhen> = {}) => [
      whenSentence(when(kind, { ...patch, count: 1 })),
      whenSentence(when(kind, { ...patch, count: 3, streak: true })),
      whenSentence(when(kind, { ...patch, count: 3, streak: false })),
    ]
    expect(three('timeout')).toEqual(['大怪超时', '连续 3 只超时', '累计 3 只超时'])
    expect(three('kill')).toEqual(['打掉大怪', '连续打掉 3 只', '累计打掉 3 只'])
    expect(three('payout', { op: 'gte', value: 300 }))
      .toEqual(['打出至少 300 倍', '连续 3 只打出至少 300 倍', '累计 3 只打出至少 300 倍'])
    expect(three('payout', { op: 'lte', value: 20 }))
      .toEqual(['打出至多 20 倍', '连续 3 只打出至多 20 倍', '累计 3 只打出至多 20 倍'])
    expect(three('loss')).toEqual(['这只亏了', '连续 3 只亏', '累计 3 只亏'])
    expect(three('gain')).toEqual(['这只赚了', '连续 3 只赚', '累计 3 只赚'])
    expect(three('taps', { op: 'gte', value: 150 }))
      .toEqual(['一只实扣至少 150 下', '连续 3 只实扣至少 150 下', '累计 3 只实扣至少 150 下'])
    expect(three('taps', { op: 'lte', value: 1500 }))
      .toEqual(['一只实扣至多 1,500 下', '连续 3 只实扣至多 1,500 下', '累计 3 只实扣至多 1,500 下'])
    // 满 1 只：连续和累计是一回事
    expect(whenSentence(when('timeout', { count: 1, streak: false }))).toBe('大怪超时')
  })

  it('大怪盈亏（次）', () => {
    const says = (patch: Partial<ReplayWhen>) => whenSentence(when('net', { value: 300, ...patch }))
    expect(says({ side: 'loss', mode: 'reach' })).toBe('大怪盈亏亏到 300 次')
    expect(says({ side: 'loss', mode: 'reach', repeat: true })).toBe('大怪盈亏每多亏 300 次')
    expect(says({ side: 'gain', mode: 'reach' })).toBe('大怪盈亏赚到 300 次')
    expect(says({ side: 'gain', mode: 'reach', repeat: true })).toBe('大怪盈亏每多赚 300 次')
    expect(says({ side: 'loss', mode: 'back' })).toBe('大怪盈亏的亏损回到 300 次以内')
    expect(says({ side: 'gain', mode: 'back' })).toBe('大怪盈亏的盈利回落到 300 次以内')
  })

  it('本场盈亏（万）', () => {
    const says = (patch: Partial<ReplayWhen>) => whenSentence(when('pnl', { value: 2000, ...patch }))
    expect(says({ side: 'loss', mode: 'reach' })).toBe('本场亏到 2,000 万')
    expect(says({ side: 'loss', mode: 'reach', repeat: true })).toBe('本场每多亏 2,000 万')
    expect(says({ side: 'gain', mode: 'reach' })).toBe('本场赚到 2,000 万')
    expect(says({ side: 'gain', mode: 'reach', repeat: true })).toBe('本场每多赚 2,000 万')
    expect(says({ side: 'loss', mode: 'back' })).toBe('本场亏损回到 2,000 万以内')
    expect(says({ side: 'gain', mode: 'back' })).toBe('本场盈利回落到 2,000 万以内')
  })

  it('回落和最高点', () => {
    expect(whenSentence(when('drawdown', { value: 3000 }))).toBe('比本场最高点回落 3,000 万')
    expect(whenSentence(when('high'))).toBe('回到本场最高点')
  })

  it('数带千分位，小数照写', () => {
    expect(whenSentence(when('payout', { value: 2.5 }))).toBe('打出至少 2.5 倍')
    expect(whenSentence(when('pnl', { value: 12_345.5 }))).toBe('本场亏到 12,345.5 万')
    expect(whenSentence(when('net', { value: 1_000_000 }))).toBe('大怪盈亏亏到 1,000,000 次')
  })

  it('动作', () => {
    expect(thenSentence(then('step', { by: 1 }))).toBe('升 1 档')
    expect(thenSentence(then('step', { by: -2 }))).toBe('降 2 档')
    expect(thenSentence(then('set', { stake: 200_000 }))).toBe('设成 200,000')
    expect(thenSentence(then('base'))).toBe('回到起始档')
    expect(thenSentence(then('stop'))).toBe('这一场到此为止')
  })

  it('一条规则：条件 → 动作', () => {
    expect(ruleSentence(rule())).toBe('大怪超时 → 升 1 档')
    expect(toReplayPlan(WIRE)!.rules.map(ruleSentence)).toEqual([
      '大怪超时 → 升 1 档',
      '累计打掉 3 只 → 回到起始档',
      '打出至少 300 倍 → 设成 200,000',
      '连续 2 只亏 → 降 2 档',
      '这只赚了 → 降 1 档',
      '累计 2 只实扣至多 150 下 → 升 1 档',
      '大怪盈亏每多亏 300 次 → 升 1 档',
      '本场盈利回落到 2,000.5 万以内 → 回到起始档',
      '比本场最高点回落 3,000 万 → 这一场到此为止',
      '回到本场最高点 → 回到起始档',
    ])
  })
})

describe('有没有没保存的修改', () => {
  it('内容一样就是一样，不看是不是同一个对象', () => {
    const saved = toReplayPlan(WIRE)!
    expect(samePlan(saved, saved)).toBe(true)
    expect(samePlan(saved, toReplayPlan(WIRE))).toBe(true)
    expect(samePlan(saved, { ...saved, rules: saved.rules.map(entry => ({ ...entry, when: { ...entry.when } })) })).toBe(true)
  })

  it('改了哪一处都不一样', () => {
    const saved = toReplayPlan(WIRE)!
    const [first, ...rest] = saved.rules
    expect(samePlan(saved, { ...saved, id: 'p-2' })).toBe(false)
    expect(samePlan(saved, { ...saved, name: '超时升两档' })).toBe(false)
    expect(samePlan(saved, { ...saved, base: 100_000 })).toBe(false)
    expect(samePlan(saved, { ...saved, floor: 1000 })).toBe(false)
    expect(samePlan(saved, { ...saved, cap: 100_000 })).toBe(false)
    expect(samePlan(saved, { ...saved, bankroll: 0 })).toBe(false)
    expect(samePlan(saved, { ...saved, stopGainWan: 1 })).toBe(false)
    expect(samePlan(saved, { ...saved, stopLossWan: 0 })).toBe(false)
    expect(samePlan(saved, { ...saved, stopGainPct: 0 })).toBe(false)
    expect(samePlan(saved, { ...saved, chase: 300 })).toBe(false)
    expect(samePlan(saved, { ...saved, rules: rest })).toBe(false)
    expect(samePlan(saved, { ...saved, rules: [...rest, first] })).toBe(false)
    expect(samePlan(saved, { ...saved, rules: [{ ...first, on: false }, ...rest] })).toBe(false)
    expect(samePlan(saved, { ...saved, rules: [{ ...first, id: 'r0' }, ...rest] })).toBe(false)
    expect(samePlan(saved, { ...saved, rules: [{ ...first, when: { ...first.when, count: 2 } }, ...rest] })).toBe(false)
    expect(samePlan(saved, { ...saved, rules: [{ ...first, then: { ...first.then, by: 2 } }, ...rest] })).toBe(false)
  })

  it('名字首尾的空白、这一种用不上的字段不算修改', () => {
    const saved = plan({ rules: [rule()] })
    expect(samePlan(saved, { ...saved, name: ' 试试 ' })).toBe(true)
    const touched = rule({ when: when('timeout', { value: 999, repeat: true, op: 'lte' }), then: then('step', { stake: 50_000 }) })
    expect(samePlan(saved, { ...saved, rules: [touched] })).toBe(true)
    // 换成别的条件再换回来：和没动过一样
    const roundTrip = rule({ when: changeWhenKind(changeWhenKind(when('timeout'), 'pnl'), 'timeout') })
    expect(samePlan(saved, { ...saved, rules: [roundTrip] })).toBe(true)
  })

  it('不套规则（null）只和不套规则一样', () => {
    expect(samePlan(null, null)).toBe(true)
    expect(samePlan(plan(), null)).toBe(false)
    expect(samePlan(null, plan())).toBe(false)
  })
})

describe('找规则', () => {
  const saved = plan({ rules: [rule({ id: 'a' }), rule({ id: 'b' }), rule({ id: 'c' })] })

  it('规则在方案里是第几条，从 1 起', () => {
    expect(['a', 'b', 'c'].map(id => ruleNumber(saved, id))).toEqual([1, 2, 3])
    expect(findRule(saved, 'b')).toBe(saved.rules[1])
  })

  it('方案里没有它（方案改过了，或者没有方案）就没有', () => {
    expect(ruleNumber(saved, 'gone')).toBeNull()
    expect(findRule(saved, 'gone')).toBeNull()
    expect(ruleNumber(null, 'a')).toBeNull()
    expect(findRule(null, 'a')).toBeNull()
  })
})

describe('常量和标签', () => {
  it('范围和后端的一样', () => {
    expect([MAX_PLANS, MAX_RULES, NAME_MAX, COUNT_MAX, PAYOUT_MAX, TAPS_MAX, NET_MAX, WAN_MAX, STEP_MAX, BANKROLL_MAX])
      .toEqual([20, 20, 40, 50, 5000, 2000, 1_000_000, 10_000_000, 5, 1_000_000])
    expect(ID_PATTERN.source).toBe('^[A-Za-z0-9_-]{1,40}$')
    expect(WHEN_VALUE_RANGES).toEqual({
      payout: [1, 5000], taps: [1, 2000], net: [0, 1_000_000], pnl: [0, 10_000_000], drawdown: [1, 10_000_000],
    })
    expect(WHEN_VALUE_UNITS).toEqual({ payout: '倍', taps: '下', net: '次', pnl: '万', drawdown: '万' })
  })

  it('条件十种，分两组：看这一只、看累计', () => {
    expect(WHEN_KINDS).toHaveLength(10)
    expect(WHEN_GROUPS.map(group => group.label)).toEqual(['看这一只', '看累计'])
    expect(WHEN_GROUPS.flatMap(group => group.kinds)).toEqual(WHEN_KINDS)
    expect(WHEN_GROUPS.map(group => group.kinds.map(kind => WHEN_KIND_LABELS[kind]))).toEqual([
      ['这只超时了', '这只打掉了', '打掉的倍数', '这只亏了', '这只赚了', '这只实扣的下数'],
      ['大怪盈亏（次）', '本场盈亏（万）', '比最高点回落', '回到最高点'],
    ])
  })

  it('别的下拉里的字', () => {
    expect(THEN_CHOICES.map(choice => THEN_CHOICE_LABELS[choice])).toEqual(['升', '降', '设成', '回到起始档', '这一场到此为止'])
    expect(WHEN_LINES.map(line => WHEN_LINE_LABELS[line])).toEqual(['亏到', '赚到', '亏损回到…以内', '盈利回落到…以内'])
    expect(WHEN_OP_LABELS).toEqual({ gte: '至少', lte: '至多' })
    expect(STREAK_LABELS).toEqual({ streak: '连续', total: '累计' })
    expect(REPEAT_LABEL).toBe('每多这么多再触发一次')
  })
})
