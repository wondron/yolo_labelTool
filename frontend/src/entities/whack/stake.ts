import type {
  WhackStakeChangeWire, WhackStakeLogWire, WhackStakeMethodWire, WhackStakeOriginWire, WhackStakeRequestWire,
  WhackStakeTapsWire, WhackStakeWhyWire, WhackStakeWire,
} from '../../shared/api'
import { asCount, asFiniteNumber, asOneOf, asText, untrusted } from '../../shared/lib'

/**
 * 倍率: the game's stake as its own controls show it, and 自动倍率, which keeps it low and raises it only while
 * we are alone at the table with a boss up (backend app/services/whack/hud.py)。龙头在场时用打龙头的倍率，
 * 不看桌上有没有别人；自动倍率关着时也是，龙头走了调回它出来之前的倍率。
 */
export type WhackStakeMethod = WhackStakeMethodWire
export type WhackStakeWhy = WhackStakeWhyWire
export type WhackStakeTaps = WhackStakeTapsWire
export type WhackStakeOrigin = WhackStakeOriginWire

/** The stakes the game has, lowest first. */
export const WHACK_STAKES: readonly number[] = [100, 1000, 10000, 50000, 100000, 200000]
export const STAKE_METHODS: readonly WhackStakeMethod[] = ['arrows', 'panel']
export const STAKE_METHOD_LABELS: Readonly<Record<WhackStakeMethod, string>> = { arrows: '点箭头', panel: '面板直选' }
export const STAKE_ORIGIN_LABELS: Readonly<Record<WhackStakeOrigin, string>> = {
  auto: '自动', manual: '手动', restore: '停止后调回',
}
export const STAKE_STATUS_LABELS: Readonly<Record<WhackStakeLog['status'], string>> = {
  done: '切好了', cancelled: '取消了', failed: '没切成',
}

const WHYS: readonly WhackStakeWhy[] = [
  'off', 'misfit', 'idle', 'others', 'unsure', 'quiet', 'boss', 'poor', 'dragon', 'back',
]
const TAPS: readonly WhackStakeTaps[] = ['all', 'bosses', 'nothing']
const ORIGINS: readonly WhackStakeOrigin[] = ['auto', 'manual', 'restore']
const CHANGE_STATES: readonly WhackStakeChange['status'][] = ['waiting', 'running']
const LOG_STATUSES: readonly WhackStakeLog['status'][] = ['done', 'cancelled', 'failed']

/** A change of the stake ordered or under way: no mole is tapped meanwhile. */
export interface WhackStakeChange {
  target: number
  origin: WhackStakeOrigin
  method: WhackStakeMethod
  /** waiting: for the tap under way to be done. */
  status: 'waiting' | 'running'
  /** Taps on the game's controls so far. */
  taps: number
  elapsedS: number
  cancelling: boolean
}

export interface WhackStakeLog {
  target: number
  origin: WhackStakeOrigin
  method: WhackStakeMethod
  /** The panel did not do it: the arrows were used after all. */
  fellBack: boolean
  status: 'done' | 'cancelled' | 'failed'
  error: string | null
  startedAt: string
  elapsedS: number
  taps: number
  /** The stake read when it started, and once it was done (null when it was not). */
  before: number | null
  after: number | null
}

export interface WhackStake {
  /** The digits it reads with are loaded; false: nothing can be read. */
  ready: boolean
  /** 自动倍率 is switched on. */
  auto: boolean
  /** The game's stakes, lowest first. */
  stakes: readonly number[]
  /** The layout of the controls has the panel: it can be used to change the stake. */
  panel: boolean
  /** The size of the picture the controls were measured on; one of another shape cannot be read. */
  layoutWidth: number
  layoutHeight: number
  /** The picture has that shape; null while not connected. */
  fits: boolean | null
  /** The game's stake; null when it cannot be read (or was just changed and not read again). */
  current: number | null
  /** `current` can be gone by: seen in the last two seconds, and the latest frame shows no other. */
  sure: boolean
  /** The latest frame shows a stake: the controls are in sight. */
  seen: boolean
  /** The stake 自动倍率 plays at now; null while it leaves the stake alone. */
  wanted: number | null
  why: WhackStakeWhy
  /** null: 自动倍率 leaves the stake alone, everything is tapped as ever. */
  taps: WhackStakeTaps | null
  /** How many others are at the table; null: not known yet. */
  others: number | null
  /** The stake of whoever sits in each of the other seats; null for an empty one. */
  seats: readonly (number | null)[]
  balance: number | null
  changing: WhackStakeChange | null
  /** Why the latest change failed; gone once one works. */
  error: string | null
  /** Changes done since connecting. */
  changes: number
  /** The latest changes, newest first. */
  log: readonly WhackStakeLog[]
}

/** A stake or a balance: a whole number above 0. */
function asAmount(value: unknown): number | null {
  const amount = asCount(value)
  return amount !== null && amount > 0 ? amount : null
}

/** One of the game's own stakes, else null. */
export function asGameStake(value: unknown): number | null {
  return typeof value === 'number' && WHACK_STAKES.includes(value) ? value : null
}

function toStakeChange(value: unknown): WhackStakeChange | null {
  const body = untrusted<WhackStakeChangeWire>(value)
  const target = asAmount(body?.target)
  const origin = asOneOf(body?.origin, ORIGINS)
  const method = asOneOf(body?.method, STAKE_METHODS)
  const status = asOneOf(body?.status, CHANGE_STATES)
  const taps = asCount(body?.taps)
  const elapsedS = asFiniteNumber(body?.elapsed_s)
  if (!body || target === null || !origin || !method || !status || taps === null || elapsedS === null) return null
  return { target, origin, method, status, taps, elapsedS, cancelling: body.cancelling === true }
}

function toStakeLog(value: unknown): WhackStakeLog | null {
  const body = untrusted<WhackStakeLogWire>(value)
  const target = asAmount(body?.target)
  const origin = asOneOf(body?.origin, ORIGINS)
  const method = asOneOf(body?.method, STAKE_METHODS)
  const status = asOneOf(body?.status, LOG_STATUSES)
  const startedAt = asText(body?.started_at)
  const elapsedS = asFiniteNumber(body?.elapsed_s)
  const taps = asCount(body?.taps)
  if (!body || target === null || !origin || !method || !status || !startedAt || elapsedS === null || taps === null) {
    return null
  }
  return {
    target, origin, method, status, startedAt, elapsedS, taps,
    fellBack: body.fell_back === true,
    error: asText(body.error),
    before: asAmount(body.before),
    after: asAmount(body.after),
  }
}

/** null when the body is not what the backend sends. */
export function toStake(value: unknown): WhackStake | null {
  const body = untrusted<WhackStakeWire>(value)
  const why = asOneOf(body?.why, WHYS)
  const layoutWidth = asCount(body?.layout_width)
  const layoutHeight = asCount(body?.layout_height)
  const changes = asCount(body?.changes)
  if (
    !body || typeof body.ready !== 'boolean' || typeof body.auto !== 'boolean' || !why || layoutWidth === null
    || layoutHeight === null || changes === null || !Array.isArray(body.stakes) || !Array.isArray(body.seats)
    || !Array.isArray(body.log)
  ) {
    return null
  }
  const stakes: number[] = []
  for (const entry of body.stakes as unknown[]) {
    const stake = asAmount(entry)
    if (stake === null) return null
    stakes.push(stake)
  }
  const seats: (number | null)[] = []
  for (const entry of body.seats as unknown[]) {
    const seat = entry === null ? null : asAmount(entry)
    if (entry !== null && seat === null) return null
    seats.push(seat)
  }
  const log: WhackStakeLog[] = []
  for (const entry of body.log as unknown[]) {
    const line = toStakeLog(entry)
    if (line === null) return null
    log.push(line)
  }
  const changing = body.changing === null || body.changing === undefined ? null : toStakeChange(body.changing)
  if (changing === null && body.changing !== null && body.changing !== undefined) return null
  return {
    ready: body.ready, auto: body.auto, stakes, layoutWidth, layoutHeight, why, seats, changing, changes, log,
    panel: body.panel === true,
    fits: typeof body.fits === 'boolean' ? body.fits : null,
    current: asAmount(body.current),
    sure: body.sure === true,
    seen: body.seen === true,
    wanted: asAmount(body.wanted),
    taps: asOneOf(body.taps, TAPS),
    others: asCount(body.others),
    balance: asCount(body.balance),
    error: asText(body.error),
  }
}

/** The wire body for POST /api/whack/stake; `method` null: the one the settings name. */
export function toStakeBody(stake: number, method: WhackStakeMethod | null): WhackStakeRequestWire {
  return method === null ? { stake } : { stake, method }
}

// --- what the page says ---

/** 200,000 */
export function stakeText(amount: number): string {
  return amount.toLocaleString('zh-CN')
}

/** The stake that can be gone by right now; null while the game's controls cannot be read. */
export function stakeInPlay(stake: WhackStake): number | null {
  return stake.sure ? stake.current : null
}

/** Who else is at the table, in a few words. */
export function tableText(stake: WhackStake): string {
  if (stake.others === null) return '还不确定'
  if (stake.others === 0) return '只有自己'
  const theirs = stake.seats.filter((seat): seat is number => seat !== null).map(stakeText)
  return `另有 ${stake.others} 人${theirs.length > 0 ? `（倍率 ${theirs.join('、')}）` : ''}`
}

export function stakeChangingText(change: WhackStakeChange): string {
  const target = stakeText(change.target)
  const who = change.origin === 'auto' ? '自动倍率' : change.origin === 'manual' ? '手动' : '停止后调回'
  if (change.cancelling) return `正在取消把倍率调到 ${target}…`
  if (change.status === 'waiting') return `等正在进行的那次点击做完，就把倍率调到 ${target}（${who}）。`
  return `正在把倍率调到 ${target}（${who}，${STAKE_METHOD_LABELS[change.method]}）：点了 ${change.taps} 下，`
    + `已用 ${change.elapsedS.toFixed(1)} 秒。这期间不点地鼠。`
}

/** How a change went, in one line. */
export function stakeLogText(entry: WhackStakeLog): string {
  const target = stakeText(entry.target)
  const head = entry.origin === 'restore' ? `停止后调回 ${target}` : `${STAKE_ORIGIN_LABELS[entry.origin]}调到 ${target}`
  if (entry.status === 'done') {
    if (entry.taps === 0) return `${head}，本来就是这一档，没有点。`
    const moved = entry.before !== null && entry.after !== null ? `${stakeText(entry.before)} → ${stakeText(entry.after)}，` : ''
    const fellBack = entry.fellBack ? '；面板没切成，改用了箭头' : ''
    return `${head}，切好了（${moved}点了 ${entry.taps} 下，用时 ${entry.elapsedS.toFixed(1)} 秒${fellBack}）。`
  }
  const why = entry.error ? `：${entry.error}` : ''
  return `${head}，${STAKE_STATUS_LABELS[entry.status]}${why}（点了 ${entry.taps} 下）。`
}

/** idle: nothing is done about the stake; ok: as it should be; busy: being changed; warn: look at it; bad: it does not work. */
export type StakeTone = 'idle' | 'ok' | 'busy' | 'warn' | 'bad'

export interface StakeSummary {
  tone: StakeTone
  text: string
}

const WHY_TEXT: Readonly<Record<'others' | 'unsure' | 'quiet' | 'boss' | 'dragon' | 'back', string>> = {
  others: '桌上有别的玩家',
  unsure: '还不确定桌上有没有别的玩家',
  quiet: '只有自己，没有大怪',
  boss: '只有自己，有大怪在场',
  // 不看桌上有没有别人：龙头按它自己的倍率打
  dragon: '龙头在场',
  // 只在自动倍率关着时：调回龙头出来之前游戏里的那一档
  back: '龙头走了，调回原来的倍率',
}

/**
 * What is being done about the stake and why, or why nothing is. With 自动倍率 off the stake is nobody's
 * business but the player's, so the line says what a tap costs: a stake left high is an expensive thing to forget.
 * 例外是龙头：自动倍率关着时，龙头在场、和龙头走了调回原来倍率的那一会儿，照自动倍率的样子说。
 */
export function stakeSummary(stake: WhackStake, connected: boolean, tapping: boolean): StakeSummary {
  if (!connected) return { tone: 'idle', text: '连接设备后，这里显示游戏里的倍率、余额，还有桌上有没有别的玩家。' }
  if (!stake.ready) {
    return {
      tone: 'bad',
      text: `读倍率用的数字模板没有加载，读不了倍率${stake.auto ? '，自动倍率没有生效' : ''}。请查看后端日志。`,
    }
  }
  if (stake.fits === false) {
    return {
      tone: 'bad',
      text: `倍率控件的位置是在 ${stake.layoutWidth}×${stake.layoutHeight} 的画面上量的，和现在的画面比例不同，读不了倍率`
        + `${stake.auto ? '：自动倍率没有生效，点击照常进行' : ''}。`
        + '要用的话，把在现在这种画面上量的位置写进数据目录的 hud.json，再重启后端。',
    }
  }
  if (stake.changing) return { tone: 'busy', text: stakeChangingText(stake.changing) }
  if (stake.fits === null) return { tone: 'idle', text: '正在等设备画面…' }
  const have = stakeInPlay(stake)
  // 自动倍率关着也管龙头：在场时调到打龙头的倍率，走了调回它出来之前的
  const dragonOnly = !stake.auto && tapping && stake.wanted !== null && (stake.why === 'dragon' || stake.why === 'back')
  if (!stake.auto && !dragonOnly) {
    const lowest = stake.stakes[0] ?? WHACK_STAKES[0]
    const now = have !== null ? ` ${stakeText(have)} ` : ''
    return {
      tone: have !== null && have > lowest ? 'warn' : 'idle',
      text: `自动倍率没开，倍率不会被改动（龙头在场时除外）：${tapping ? '' : '开始点击后'}每一下都按游戏里现在的倍率${now}算`
        + `${have === null ? '（现在读不出是多少）' : ''}。`,
    }
  }
  if (!tapping || stake.wanted === null || stake.why === 'off' || stake.why === 'idle' || stake.why === 'misfit') {
    return { tone: 'idle', text: '自动倍率已开：开始点击后生效。' }
  }
  const why = stake.why === 'poor'
    ? `只有自己，有大怪在场，但${stake.balance === null ? '读不出余额' : '余额不够用更高的倍率'}`
    : WHY_TEXT[stake.why]
  const wanted = stakeText(stake.wanted)
  let doing: string
  let tone: StakeTone = 'ok'
  if (stake.why === 'back') {
    // 调回去的这一会儿点什么不归它管
    const now = have === null ? '读不出游戏里现在的倍率，' : have === stake.wanted ? '' : `游戏里现在是 ${stakeText(have)}，`
    doing = `${now}都点`
  } else if (have === null) {
    doing = '读不出游戏里现在的倍率，先不点'
    tone = 'warn'
  } else if (stake.taps === 'nothing') {
    doing = `游戏里现在是 ${stakeText(have)}，调下来之前先不点`
    tone = 'warn'
  } else {
    const now = have === stake.wanted ? '' : `游戏里现在是 ${stakeText(have)}，`
    doing = `${now}${stake.taps === 'bosses' ? '只点大怪' : '都点'}`
  }
  const failed = stake.error ? `上一次没切成：${stake.error}；过一会儿再试。` : ''
  const head = dragonOnly ? '自动倍率没开，只管龙头。' : ''
  return { tone: failed ? 'bad' : tone, text: `${head}${why}：倍率用 ${wanted}。${doing}。${failed}` }
}

/** Why the stake cannot be changed by hand now; undefined when it can. */
export function stakeChangeBlocked(
  stake: WhackStake,
  { connected, tapping, flowName }: {
    connected: boolean
    tapping: boolean
    /** The flow ordered or running, if any. */
    flowName: string | null
  },
): string | undefined {
  if (!connected) return '先连接设备'
  if (!stake.ready) return '读倍率用的数字模板没有加载'
  if (stake.fits === null) return '还没有收到画面'
  if (stake.fits === false) return '画面和倍率控件的布局比例不同，读不了倍率'
  if (tapping) return '点击进行中不能手动切换，先停止'
  if (flowName !== null) return `动作「${flowName}」正在执行，等它结束`
  if (stake.changing) return '正在切换倍率，等它结束'
  return undefined
}

/**
 * The stake a change by hand starts out at: the neighbour of the one the game shows, a step up from the lowest
 * and a step down from any other, so that trying the controls out twice ends where it began, and as low as can
 * be. While a change is under way: the neighbour of where it is going. The lowest while the stake is not known.
 */
export function stakeToTry(stake: WhackStake): number {
  const stakes = stake.stakes.length > 0 ? stake.stakes : WHACK_STAKES
  const from = stake.current ?? stake.changing?.target ?? null
  const index = from === null ? -1 : stakes.indexOf(from)
  if (index < 0) return stakes[0]
  return index === 0 ? stakes[Math.min(1, stakes.length - 1)] : stakes[index - 1]
}
