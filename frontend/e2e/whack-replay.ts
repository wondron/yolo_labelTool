import type { Page, Route } from '@playwright/test'
import type {
  ReplayAllResponseWire, ReplayAllRowWire, ReplayBossWire, ReplayPlanWire, ReplayPlansBodyWire, ReplayRunAllRequestWire,
  ReplayRunRequestWire, ReplayRunResponseWire, ReplaySessionRowWire, ReplayShuffleRequestWire,
  ReplayShuffleResponseWire, ReplayStopWhyWire, ReplayTotalsWire,
} from '../src/entities/whack-replay/wire'

/** 样本里每一场实际打大怪用的档。 */
const PLAYED = 100_000
/** 样本里每开着一条规则，规则下比只用起始档多出来的金币（好让用例看得出「规则下」和「只用起始档」是两份数）。 */
const PER_RULE = 500_000

/**
 * 每一场都是这六只大怪，按开打的先后。实扣一共 226 下，我们打掉两只（60 倍、200 倍）：大怪盈亏（次）是 +34，
 * 所以用哪一档，这一场大怪上就赚 34 × 那一档（10 万档：+340 万）。
 */
const MOLES: readonly {
  name: string; slot: number; result: ReplayBossWire['result']; ours: boolean; from: number; to: number
  sent: number; paid: number; payout: number | null
}[] = [
  { name: '白熊', slot: -2, result: 'escaped', ours: false, from: 60, to: 90, sent: 40, paid: 38, payout: null },
  { name: '龙龟', slot: -3, result: 'killed', ours: true, from: 300, to: 320, sent: 24, paid: 22, payout: 60 },
  { name: '狮子', slot: -4, result: 'escaped', ours: false, from: 700, to: 760, sent: 80, paid: 76, payout: null },
  { name: '牛魔王', slot: -2, result: 'stolen', ours: false, from: 1200, to: 1230, sent: 30, paid: 30, payout: null },
  { name: '火焰鸟', slot: -3, result: 'uncertain', ours: false, from: 1800, to: 1815, sent: 12, paid: 12, payout: null },
  { name: '腾蛇', slot: -4, result: 'killed', ours: true, from: 2600, to: 2640, sent: 50, paid: 48, payout: 200 },
]

const TAPS = MOLES.reduce((sum, mole) => sum + mole.paid, 0)
const PAYOUTS = MOLES.reduce((sum, mole) => sum + (mole.payout ?? 0), 0)

/** 库里的一场：六只大怪，打了一个小时，本金 5000 万，平时 1000、大怪 10 万档。 */
export function replaySession(id: number, patch: Partial<ReplaySessionRowWire> = {}): ReplaySessionRowWire {
  const day = String(10 + (id % 18)).padStart(2, '0')
  return {
    id, started_at: `2026-12-${day}T20:15:00`, ended_at: `2026-12-${day}T21:15:00`, lasted_s: 3600, bosses: MOLES.length,
    kills: 2, timeouts: 2, start: 50_000_000, end: 50_000_000 + (PAYOUTS - TAPS) * PLAYED, stake_low: 1000,
    stake_boss: PLAYED, ...patch,
  }
}

/** 一个方案：起始档 5 万，一条「大怪超时 → 升 1 档」。 */
export function replayPlan(id: string, name: string, patch: Partial<ReplayPlanWire> = {}): ReplayPlanWire {
  return {
    id, name, base: 50_000, floor: 10_000, cap: 200_000, bankroll: 100, stop_gain_wan: 0, stop_gain_pct: 0,
    stop_loss_wan: 0, chase: 0,
    rules: [{ id: 'r1', on: true, when: { kind: 'timeout', count: 1, streak: true }, then: { kind: 'step', by: 1 } }],
    ...patch,
  }
}

/** 开着的规则有几条。 */
function live(plan: ReplayPlanWire): number {
  return plan.rules.filter(rule => rule.on).length
}

/** 一份合计：大怪上都用 stake 这一档，另外多出 extra 金币。 */
function totals(stake: number, extra = 0): ReplayTotalsWire {
  const gain = (PAYOUTS - TAPS) * stake + extra
  return {
    gain, low: Math.min(0, -(MOLES[0].paid * stake)), high: Math.max(0, gain), boss_cost: TAPS * stake,
    boss_reward: PAYOUTS * stake + extra, taps: TAPS, kills: 2, timeouts: 2, net: PAYOUTS - TAPS,
  }
}

/**
 * 「来财复盘」页用的假后端：接 /api/whack/replay/ 下的六个接口，别的仍由 FakeBackend 回。要在 FakeBackend 之后装：
 * 后装的先接到请求。
 *
 * 重放的结果是从请求里的方案算出来的，方案变了结果跟着变：规则下用的档就是方案的起始档；每开着一条规则，规则下
 * 比只用起始档多 50 万；一条规则触发的次数是 6 − 它的「满几只」（关着的是 0）；超时的那两只触发开着的第一条规则。
 */
export class WhackReplayBackend {
  /** 最新的在前。第 10 场一笔余额都没读到。 */
  sessions: ReplaySessionRowWire[] = [
    replaySession(12),
    replaySession(11),
    replaySession(10, { start: null, end: null }),
  ]
  /** 正在打的那一场 */
  running: number | null = null
  plans: ReplayPlanWire[] = []
  examples: ReplayPlanWire[] = [
    replayPlan('ex-timeout', '超时升一档'),
    replayPlan('ex-flat', '一直用 20 万', { base: 200_000, rules: [] }),
  ]
  /** 为真时这几个接口全回 404：还没重启的旧后端 */
  missing = false
  /** 为真时读方案回 500：存方案的文件在，但这一刻读不了 */
  plansBroken = false
  /** 为真时重放一场回 500：对局的记录读不了 */
  runBroken = false
  /** 页面存下来的每一份方案，按先后 */
  readonly puts: ReplayPlansBodyWire[] = []
  /** 页面发来的重放请求，按先后 */
  readonly runs: ReplayRunRequestWire[] = []
  readonly alls: ReplayRunAllRequestWire[] = []
  readonly shuffles: ReplayShuffleRequestWire[] = []

  async install(page: Page): Promise<void> {
    await page.route(url => url.pathname.startsWith('/api/whack/replay/'), route => this.answer(route))
  }

  /** 最后存下来的那一份。 */
  get saved(): ReplayPlansBodyWire {
    const last = this.puts[this.puts.length - 1]
    if (!last) throw new Error('页面还没有保存过方案')
    return last
  }

  /** 最后一次重放请求。 */
  get lastRun(): ReplayRunRequestWire {
    const last = this.runs[this.runs.length - 1]
    if (!last) throw new Error('页面还没有发过重放请求')
    return last
  }

  private async answer(route: Route): Promise<void> {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/whack/replay/', '')
    const method = request.method()
    const fail = (status: number, error: string, detail: string) =>
      route.fulfill({ status, json: { ok: false, error, detail, trace_id: 'test' } })
    if (this.missing) {
      await fail(404, 'NOT_FOUND', 'Not Found')
      return
    }
    if (path === 'sessions' && method === 'GET') {
      await route.fulfill({ json: { ok: true, running: this.running, sessions: this.sessions } })
    } else if (path === 'plans' && method === 'GET' && this.plansBroken) {
      await fail(500, 'STORAGE_ERROR', '读写保存目录失败：Permission denied')
    } else if (path === 'plans') {
      if (method === 'PUT') {
        const body = request.postDataJSON() as ReplayPlansBodyWire
        this.puts.push(body)
        this.plans = body.plans
      }
      await route.fulfill({ json: { ok: true, plans: this.plans, examples: this.examples } })
    } else if (path === 'run' && method === 'POST') {
      const body = request.postDataJSON() as ReplayRunRequestWire
      this.runs.push(body)
      const answer = this.replay(body)
      if (this.runBroken) await fail(500, 'WHACK_REPLAY_FAILED', '读不了对局的记录，过一会儿再试')
      else if (answer) await route.fulfill({ json: answer })
      else await fail(404, 'NOT_FOUND', '没有这一场的记录')
    } else if (path === 'run-all' && method === 'POST') {
      const body = request.postDataJSON() as ReplayRunAllRequestWire
      this.alls.push(body)
      await route.fulfill({ json: this.replayAll(body.plan) })
    } else if (path === 'shuffle' && method === 'POST') {
      const body = request.postDataJSON() as ReplayShuffleRequestWire
      this.shuffles.push(body)
      await route.fulfill({ json: this.shuffled(body) })
    } else {
      await fail(404, 'NOT_FOUND', path)
    }
  }

  /** 一场能不能按方案重放：读到了余额的才能（和真后端一样）。 */
  private replayable(session: ReplaySessionRowWire): boolean {
    return session.start !== null && session.bosses > 0
  }

  private replay({ session_id, plan }: ReplayRunRequestWire): ReplayRunResponseWire | null {
    const session = this.sessions.find(entry => entry.id === session_id)
    if (!session) return null
    const blind = session.start === null
    const ruled = plan !== null && this.replayable(session) ? plan : null
    const extra = ruled ? PER_RULE * live(ruled) : 0
    const first = ruled?.rules.find(rule => rule.on) ?? null
    const bosses: ReplayBossWire[] = MOLES.map((mole, index) => ({
      id: session_id * 100 + index + 1, class_name: mole.name, slot: mole.slot, result: mole.result, reason: null,
      ours: mole.ours, t_appear: mole.from - 2, t_first: mole.from, t_last: mole.to, t_decided: mole.to + 1,
      sent: mole.sent, paid: mole.paid, controlled: mole.sent, payout: mole.payout, payout_note: null,
      net: (mole.payout ?? 0) - mole.paid,
      actual: { stake: PLAYED, mixed: false, cost: mole.paid * PLAYED, reward: (mole.payout ?? 0) * PLAYED },
      rule: ruled && { stake: ruled.base, mixed: false, cost: mole.paid * ruled.base, reward: (mole.payout ?? 0) * ruled.base },
      fired: ruled && first && mole.result === 'escaped' ? [first.id] : [],
      stake_after: ruled ? ruled.base : null,
    }))
    // 曲线：开头一个点，每只大怪判定时一个点，结束时一个点
    let actual = 0
    let rule = 0
    const curve: ReplayRunResponseWire['curve'] = blind ? [] : [[0, 0, ruled ? 0 : null]]
    MOLES.forEach((mole, index) => {
      actual += ((mole.payout ?? 0) - mole.paid) * PLAYED
      if (ruled) rule += ((mole.payout ?? 0) - mole.paid) * ruled.base + (index === MOLES.length - 1 ? extra : 0)
      if (!blind) curve.push([mole.to + 1, actual, ruled ? rule : null])
    })
    if (!blind) curve.push([session.lasted_s, actual, ruled ? rule : null])
    const played = totals(PLAYED)
    return {
      ok: true,
      session: {
        id: session.id, started_at: session.started_at, ended_at: session.ended_at, duration_s: session.lasted_s,
        stake_low: session.stake_low, stake_boss: session.stake_boss, start: session.start, end: session.end,
      },
      actual: blind ? { ...played, gain: null, low: null, high: null } : played,
      base: ruled ? totals(ruled.base) : null,
      rule: ruled ? totals(ruled.base, extra) : null,
      diff: ruled ? totals(ruled.base, extra).gain! - played.gain! : null,
      fires: ruled ? ruled.rules.map(entry => ({ rule_id: entry.id, count: entry.on ? Math.max(0, 6 - (entry.when.count ?? 1)) : 0 })) : [],
      stopped: null,
      bosses,
      bonuses: [],
      curve,
      lanes: {
        actual: MOLES.map(mole => [mole.from, mole.to, PLAYED, mole.sent]),
        rule: ruled ? MOLES.map(mole => [mole.from, mole.to, ruled.base, mole.sent]) : null,
      },
      notes: {
        labels: { paid: TAPS, free: 10, unread: 0, na: 0 }, estimated: 0, odd: 0, refigured: 0, uncredited: 0, vaults: 0,
        vaults_scaled: 0, ledger_gap: blind ? null : 0,
      },
    }
  }

  private replayAll(plan: ReplayPlanWire): ReplayAllResponseWire {
    const extra = PER_RULE * live(plan)
    const counted = this.sessions.filter(session => this.replayable(session) && session.id !== this.running)
    const gains = plan.stop_gain_wan > 0 || plan.stop_gain_pct > 0
    const rows: ReplayAllRowWire[] = counted
      .map(session => {
        // 单数的场次规则多赚，双数的少赚
        const edge = session.id % 2 ? extra : -extra
        const base = totals(plan.base).gain!
        // 设了「赚了就停」：单数的场次止盈；设了「亏了就停」：双数的场次止损
        const stopped: ReplayStopWhyWire | null = session.id % 2 ? (gains ? 'gain' : null)
          : plan.stop_loss_wan > 0 ? 'loss' : null
        return {
          id: session.id, started_at: session.started_at, lasted_s: session.lasted_s, bosses: session.bosses,
          actual: totals(PLAYED).gain, base, rule: base + edge, edge, taps: TAPS, fired: 2 * live(plan), stopped,
        }
      })
      .sort((one, other) => one.id - other.id)
    const sum = (gains: (number | null)[]) => gains.reduce<number>((total, gain) => total + (gain ?? 0), 0)
    const part = (gain: number, stake: number) => ({
      gain, boss_cost: TAPS * stake * rows.length, boss_reward: PAYOUTS * stake * rows.length, taps: TAPS * rows.length,
      kills: 2 * rows.length, timeouts: 2 * rows.length,
    })
    return {
      ok: true,
      sessions: rows,
      total: {
        sessions: rows.length,
        actual: part(sum(rows.map(row => row.actual)), PLAYED),
        base: part(sum(rows.map(row => row.base)), plan.base),
        rule: part(sum(rows.map(row => row.rule)), plan.base),
      },
      better: rows.filter(row => (row.edge ?? 0) > 0).length,
      worse: rows.filter(row => (row.edge ?? 0) < 0).length,
      same: rows.filter(row => !row.edge).length,
      fires: plan.rules.map(rule => ({ rule_id: rule.id, count: rule.on ? 2 * rows.length : 0 })),
      skipped: this.sessions
        .filter(session => !counted.includes(session))
        .map(session => ({ id: session.id, why: session.id === this.running ? 'running' as const : 'empty' as const })),
      took_ms: 1234,
    }
  }

  /** 打乱的结果是定死的一个分布（−250 万到 +260 万）；真实顺序排第几跟着种子走：1 是第 62 位，2 是第 74 位。 */
  private shuffled({ plan, session_id, times, seed }: ReplayShuffleRequestWire): ReplayShuffleResponseWire {
    const counted = this.sessions.filter(session => this.replayable(session) && session.id !== this.running)
    const counts = [12, 38, 70, 52, 28]
    return {
      ok: true, session_id, times, seed, sessions: session_id === null ? counted.length : 1,
      bosses: MOLES.length * (session_id === null ? counted.length : 1),
      real: PER_RULE * live(plan), mean: 20_000, sd: 1_000_000, p5: -1_800_000, p50: 0, p95: 1_800_000, low: -2_500_000,
      high: 2_600_000, rank: 50 + ((seed * 12) % 40),
      bins: counts.map((count, index) => ({ from: -2_500_000 + index * 1_020_000, to: -2_500_000 + (index + 1) * 1_020_000, count })),
    }
  }
}
