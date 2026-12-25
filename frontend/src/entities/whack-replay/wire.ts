import type { WhackResultWire } from '../../shared/api'

/**
 * 「来财复盘」接口的 JSON（后端 app/api/v1/whack_replay.py、app/schemas/whack_replay.py），路径都在
 * /api/whack/replay/ 下，键全是下划线小写。这里只有类型声明：收到的先过 plan.ts、run.ts 里的 toXxx 再用。
 */

// --- 倍率方案（语义见后端 app/services/whack/stake_rules.py）---

/**
 * 条件的十种。前六种看刚打完的这一只：timeout 超时了、kill 被我们打掉了、payout 打掉的倍数、loss 这只亏了、
 * gain 这只赚了、taps 这只实扣的下数；后四种看累计：net 大怪盈亏（次）、pnl 本场盈亏（万）、
 * drawdown 比本场最高点回落、high 回到本场最高点。
 */
export type ReplayWhenKindWire =
  | 'timeout' | 'kill' | 'payout' | 'loss' | 'gain' | 'taps' | 'net' | 'pnl' | 'drawdown' | 'high'
/** step 升或降几档、set 设成某一档、base 回到起始档、stop 这一场到此为止 */
export type ReplayThenKindWire = 'step' | 'set' | 'base' | 'stop'
/** 至少、至多 */
export type ReplayOpWire = 'gte' | 'lte'
/** 看亏的一边，还是赚的一边 */
export type ReplaySideWire = 'loss' | 'gain'
/** reach：到了那个数；back：回到那个数以内 */
export type ReplayModeWire = 'reach' | 'back'

/** 只带这种条件用得上的字段；别的字段带了后端也不报错，直接忽略。 */
export type ReplayWhenWire = {
  kind: ReplayWhenKindWire
  /** timeout、kill、payout、loss、gain、taps：满几只（1–50），不带是 1 */
  count?: number
  /** 同上：true 要连着，false 累计；不带是 true */
  streak?: boolean
  /** payout、taps；不带是 gte */
  op?: ReplayOpWire
  /** payout 倍数（1–5000）、taps 下数（1–2000）、net 次（0–1,000,000）、pnl 万（0–10,000,000）、drawdown 万（1–10,000,000） */
  value?: number
  /** net、pnl */
  side?: ReplaySideWire
  /** net、pnl */
  mode?: ReplayModeWire
  /** net、pnl：每多这么多再触发一次；只能和 reach 一起用，而且 value 至少是 1。不带是 false */
  repeat?: boolean
}

export type ReplayThenWire = {
  kind: ReplayThenKindWire
  /** step：正数升、负数降，−5…5，不为 0 */
  by?: number
  /** set：六档之一，在最低档和最高档之间 */
  stake?: number
}

export type ReplayRuleWire = {
  /** ^[A-Za-z0-9_-]{1,40}$，一个方案里不重复 */
  id: string
  /** 关着的规则完全跳过，计数也不动 */
  on: boolean
  when: ReplayWhenWire
  then: ReplayThenWire
}

export type ReplayPlanWire = {
  /** ^[A-Za-z0-9_-]{1,40}$ */
  id: string
  /** 去掉首尾空白后 1–40 个字 */
  name: string
  /** 起始档：每场开始时大怪用的倍率，六档之一 */
  base: number
  /** 最低档、最高档：六档之一，floor ≤ base ≤ cap */
  floor: number
  cap: number
  /** 余额至少是倍率的这么多倍才用这一档；0：不管余额。0–1,000,000 */
  bankroll: number
  /** 本场赚到（亏到）这么多万就停；0：不用。0–10,000,000 */
  stop_gain_wan: number
  /** 本场赚到本金的百分之这么多就停（18 是 18%）；0：不用。0–10,000。和 stop_gain_wan 都设了时哪个先到按哪个 */
  stop_gain_pct: number
  stop_loss_wan: number
  /**
   * 追分：离近的那一条「赚了就停」还差的金币，够得上「倍率 × 这个数」的最高一档就用它，只往规则给的档上面加、
   * 不超过最高档；和实时的 stake_chase 是同一个算法。0：不用。0–100,000
   */
  chase: number
  /** 最多 20 条，从上到下依次看 */
  rules: ReplayRuleWire[]
}

/** GET、PUT /api/whack/replay/plans 的回答：已保存的方案，和不能改的示例。 */
export type ReplayPlansResponseWire = {
  ok: true
  plans: ReplayPlanWire[]
  examples: ReplayPlanWire[]
}

/** PUT /api/whack/replay/plans：整份替换，最多 20 个 */
export type ReplayPlansBodyWire = {
  plans: ReplayPlanWire[]
}

// --- 对局 ---

/** GET /api/whack/replay/sessions 里的一行 */
export type ReplaySessionRowWire = {
  id: number
  started_at: string
  /** 还在打（或者后端在它进行中停了）时为 null */
  ended_at: string | null
  lasted_s: number
  /** 六类大怪里点过的 / 我们打掉的 / 超时的 */
  bosses: number
  kills: number
  timeouts: number
  /** 余额的第一笔（本金）和最后一笔；没有余额时两个都是 null */
  start: number | null
  end: number | null
  /** 那一场开始时的设置：平时的倍率、打大怪的倍率；没有为 null */
  stake_low: number | null
  stake_boss: number | null
}

/** GET /api/whack/replay/sessions：最新的在前 */
export type ReplaySessionsResponseWire = {
  ok: true
  /** 正在打的那一场的 id；没在打为 null */
  running: number | null
  sessions: ReplaySessionRowWire[]
}

// --- 重放一场 ---

/** POST /api/whack/replay/run；plan 为 null：只看实际 */
export type ReplayRunRequestWire = {
  session_id: number
  plan: ReplayPlanWire | null
}

/** 全部场次的合计里一份的数（实际 / 只用起始档 / 规则下各一份） */
export type ReplaySumWire = {
  /** 本场盈亏（金币）；没有余额时为 null */
  gain: number | null
  /** 六类大怪上扣的钱、我们打掉的六类大怪拿回的钱；规则停了以后的不算 */
  boss_cost: number
  boss_reward: number
  /** 六类大怪上扣了钱的下数 */
  taps: number
  /** 我们打掉的只数、超时的只数 */
  kills: number
  timeouts: number
}

/** 一场的合计：实际 / 只用起始档 / 规则下各一份 */
export type ReplayTotalsWire = ReplaySumWire & {
  /** 曲线的最低点、最高点（相对本金，含 0）；没有余额时为 null */
  low: number | null
  high: number | null
  /** 大怪盈亏（次）= 每只的「倍数 − 实扣下数」之和 */
  net: number
}

/** rule 有规则说了到此为止、gain 赚到了设的数、loss 再点一下就亏到设的数、broke 余额不够点一下 */
export type ReplayStopWhyWire = 'rule' | 'gain' | 'loss' | 'broke'

/** 规则提前停了 */
export type ReplayStopWire = {
  /** 开始后的秒 */
  t: number
  why: ReplayStopWhyWire
  /** why 是 rule：是哪条规则 */
  rule_id: string | null
  /** 是在哪只大怪判定时停的；别的停法为 null */
  boss_id: number | null
}

export type ReplayFireWire = {
  rule_id: string
  count: number
}

/** 一只大怪在一种打法下的账 */
export type ReplayBossLedgerWire = {
  /** 这只的点击里用得最多的档（一样多取高的） */
  stake: number
  /** 用了不止一档 */
  mixed: boolean
  /** 扣的钱、拿回的钱（金币） */
  cost: number
  reward: number
}

/** estimated：奖励没读到，按同类的平均倍数补的；odd：倍数不是整数；refigured：倍数按打掉那一下的档重算过 */
export type ReplayPayoutNoteWire = 'estimated' | 'odd' | 'refigured'

export type ReplayBossWire = {
  id: number
  class_name: string
  slot: number
  result: WhackResultWire
  /** 不确定的原因（库里的 reason） */
  reason: string | null
  /** 我们打掉的（result 是 uncertain 时也可能为 true） */
  ours: boolean
  /** 开始后的秒：出现、第一下点击、最后一下点击、判定 */
  t_appear: number
  t_first: number
  t_last: number
  t_decided: number
  /** 发出的下数 */
  sent: number
  /** 算扣了钱的下数 */
  paid: number
  /** 发出的下数里受规则管的（0：这只全照实际） */
  controlled: number
  /** 倍数；不是我们打掉的为 null */
  payout: number | null
  payout_note: ReplayPayoutNoteWire | null
  /** 这只的盈亏（次） */
  net: number
  actual: ReplayBossLedgerWire
  /** 规则下的（不受控的点击照实际档）；没有方案、或者它的点击全在规则停了以后为 null */
  rule: ReplayBossLedgerWire | null
  /** 这只判定时触发的规则 id，按执行顺序 */
  fired: string[]
  /** 判定后规则要用的档；没有方案或规则已经停了为 null */
  stake_after: number | null
}

/** 一把钥匙（宝库） */
export type ReplayBonusWire = {
  id: number
  /** 开始后的秒 */
  t: number
  stake: number
  payout: number
  reward: number
  /** 随规则的档缩放 */
  scaled: boolean
  /** 规则下的奖励：不缩放的等于 reward；没有方案或规则已经停了为 null */
  rule_reward: number | null
}

/** [开始后的秒, 实际盈亏, 规则下盈亏]；没有方案、或者规则停了以后第三项为 null */
export type ReplayCurvePointWire = [number, number, number | null]

/** 连着用同一档点大怪的一段：[第一下, 最后一下, 档, 发出的下数] */
export type ReplayLaneWire = [number, number, number, number]

export type ReplayLanesWire = {
  actual: ReplayLaneWire[]
  /** 没有方案为 null */
  rule: ReplayLaneWire[] | null
}

/** 六类大怪上的点击，各种结论的下数：对上了扣款 / 没扣 / 看不出 / 分不清的档 */
export type ReplayLabelsWire = {
  paid: number
  free: number
  unread: number
  na: number
}

/** 这一场是怎么算出来的 */
export type ReplayNotesWire = {
  labels: ReplayLabelsWire
  /** 奖励没读到、按同类平均补的只数 */
  estimated: number
  /** 倍数不是整数的只数 */
  odd: number
  /** 倍数按打掉那一下的档重算过的只数 */
  refigured: number
  /** 在余额里没找到进账的只数 */
  uncredited: number
  /** 这一场的钥匙数，和其中随规则缩放的 */
  vaults: number
  vaults_scaled: number
  /** 余额首尾差 −（六类大怪按实际档算的账 + 记下的钥匙奖励）；没有余额为 null */
  ledger_gap: number | null
}

export type ReplayRunSessionWire = {
  id: number
  started_at: string
  ended_at: string | null
  duration_s: number
  /** 那一场开始时的设置；没有为 null */
  stake_low: number | null
  stake_boss: number | null
  /** 本金和最后一笔余额；没读到为 null */
  start: number | null
  end: number | null
}

/** POST /api/whack/replay/run 的回答 */
export type ReplayRunResponseWire = {
  ok: true
  session: ReplayRunSessionWire
  actual: ReplayTotalsWire
  /** 只用起始档、规则下；没有方案为 null */
  base: ReplayTotalsWire | null
  rule: ReplayTotalsWire | null
  /** 规则下 − 实际（金币）；没有方案或算不出为 null */
  diff: number | null
  /** 方案里每条规则一项，顺序同方案；没有方案为 [] */
  fires: ReplayFireWire[]
  stopped: ReplayStopWire | null
  /** 按第一下点击的时刻排 */
  bosses: ReplayBossWire[]
  bonuses: ReplayBonusWire[]
  /** 最多 1200 个点 */
  curve: ReplayCurvePointWire[]
  lanes: ReplayLanesWire
  notes: ReplayNotesWire
}

// --- 全部场次 ---

/** POST /api/whack/replay/run-all：必须有方案 */
export type ReplayRunAllRequestWire = {
  plan: ReplayPlanWire
}

export type ReplayAllRowWire = {
  id: number
  started_at: string
  lasted_s: number
  bosses: number
  /** 实际盈亏、只用起始档、规则下；没有余额为 null */
  actual: number | null
  base: number | null
  rule: number | null
  /** 规则下 − 只用起始档；有一边是 null 则 null */
  edge: number | null
  /** 规则下六类大怪上扣了钱的下数 */
  taps: number
  /** 规则触发的总次数 */
  fired: number
  /** 规则提前停的原因 */
  stopped: ReplayStopWhyWire | null
}

/** running：正在打的那一场；empty：重放不了（没有独自打大怪的点击，或者一笔余额都没读到） */
export type ReplaySkipWhyWire = 'running' | 'empty'

export type ReplaySkippedWire = {
  id: number
  why: ReplaySkipWhyWire
}

/** POST /api/whack/replay/run-all 的回答 */
export type ReplayAllResponseWire = {
  ok: true
  /** id 从小到大 */
  sessions: ReplayAllRowWire[]
  /** 各场相加（gain 只加不是 null 的） */
  total: {
    sessions: number
    actual: ReplaySumWire
    base: ReplaySumWire
    rule: ReplaySumWire
  }
  /** edge 大于 0 / 小于 0 / 等于 0（或没有）的场次数 */
  better: number
  worse: number
  same: number
  fires: ReplayFireWire[]
  skipped: ReplaySkippedWire[]
  took_ms: number
}

// --- 打乱顺序对照 ---

/** POST /api/whack/replay/shuffle；session_id 为 null：全部场次 */
export type ReplayShuffleRequestWire = {
  plan: ReplayPlanWire
  session_id: number | null
  /** 1–2000 */
  times: number
  /** 0–2³¹−1 */
  seed: number
}

export type ReplayBinWire = {
  from: number
  to: number
  count: number
}

/** POST /api/whack/replay/shuffle 的回答；金币的数都是「规则下 − 只用起始档」，按只算的账 */
export type ReplayShuffleResponseWire = {
  ok: true
  session_id: number | null
  times: number
  seed: number
  /** 涉及的场次数、大怪只数 */
  sessions: number
  bosses: number
  /** 真实顺序 */
  real: number
  /** 打乱以后的：平均、标准差、5% / 50% / 95% 分位、最低、最高 */
  mean: number
  sd: number
  p5: number
  p50: number
  p95: number
  low: number
  high: number
  /** 真实顺序排在打乱结果里的百分位，0–100 */
  rank: number
  /** 至多 24 格 */
  bins: ReplayBinWire[]
}
