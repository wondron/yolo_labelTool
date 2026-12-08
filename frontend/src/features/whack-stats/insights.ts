import {
  reasonLabel, signed, trendChange, type WhackClassStats, type WhackResult, type WhackStats,
} from '../../entities/whack'
import { count, decimal, sharePercent } from './format'
import { decidedOf, killRateOf, outcomesOf, overviewOf, type Overview } from './outcome'

/** What an insight is about; the page picks its icon by it. */
export type InsightKind = 'harder' | 'easier' | 'steady' | 'wasted' | 'rarely' | 'stolen' | 'uncertain'

/** bad and good: a change for the worse or the better; warn: worth a look; info: good to know. */
export type InsightTone = 'bad' | 'good' | 'warn' | 'info'

/** Where an insight leads: a tab, narrowed to a type and (in the list of moles) to a result. */
export interface InsightAction {
  label: string
  tab: 'classes' | 'trend' | 'events'
  className: string | null
  result: WhackResult | null
}

/** One thing the records of the range say, in a sentence and the numbers behind it. */
export interface Insight {
  key: string
  kind: InsightKind
  tone: InsightTone
  title: string
  detail: string
  action: InsightAction
  /** The higher, the further up it stands. */
  weight: number
}

/** A rate says nothing with fewer animals than this behind it. */
export const RATE_MIN = 20
/** Taps on animals that timed out are worth a word from this share of all taps on. */
const WASTED_SHARE = 0.15
/** A type is rarely knocked out when less than this of it is. */
const RARELY_KILLED = 0.5
/** 被抢 is worth a word from this share of the decided on. */
const STOLEN_SHARE = 0.05
/** 不确定 is worth a word from this share of all on. */
const UNCERTAIN_SHARE = 0.1
/** How many types a sentence names. */
const NAMED = 3

function named<T>(list: readonly T[], text: (item: T) => string): string {
  return list.slice(0, NAMED).map(text).join('、')
}

/** A type whose latest killed ones took clearly more taps than those before them, or clearly fewer. */
function changed(classes: readonly WhackClassStats[]): Insight[] {
  return classes.flatMap(entry => {
    const forecast = entry.forecast
    if (!forecast || (forecast.trend !== 'up' && forecast.trend !== 'down')) return []
    const harder = forecast.trend === 'up'
    const change = trendChange(forecast)
    const before = forecast.beforeMean
    const told = change !== null && before !== null
    return [{
      key: `trend:${entry.className}`,
      kind: harder ? 'harder' : 'easier',
      tone: harder ? 'bad' : 'good',
      title: `${entry.className}最近变${harder ? '难' : '好'}打了`,
      detail: told
        ? `最近 ${forecast.recent} 只平均 ${decimal(forecast.recentMean)} 下，之前 ${forecast.before} 只平均 `
          + `${decimal(before)} 下（${signed(change)}）`
        : `最近 ${forecast.recent} 只普遍比之前 ${forecast.before} 只要${harder ? '多' : '少'}点几下`,
      action: { label: '看它的变化', tab: 'trend', className: entry.className, result: null },
      // The bigger the change against what it took before, the further up
      weight: 100 + (told && before > 0 ? Math.min(50, (Math.abs(change) / before) * 100) : 0),
    } satisfies Insight]
  })
}

/** No type changed, of those with enough samples to tell. */
function steady(classes: readonly WhackClassStats[]): Insight | null {
  const compared = classes.filter(entry => entry.forecast != null && entry.forecast.trend !== null)
  if (compared.length === 0 || compared.some(entry => entry.forecast?.trend !== 'flat')) return null
  const latest = Math.max(...compared.map(entry => entry.forecast?.recent ?? 0))
  const rest = classes.filter(entry => entry.samples > 0).length - compared.length
  return {
    key: 'steady',
    kind: 'steady',
    tone: 'good',
    title: compared.length === 1 ? `${compared[0].className}要打的下数平稳` : `${compared.length} 类要打的下数都平稳`,
    detail: `各自最近 ${latest} 只和之前的相比，差别都在正常波动之内${rest > 0 ? `；另有 ${rest} 类样本还不够比较` : ''}`,
    action: { label: '看随时间的变化', tab: 'trend', className: null, result: null },
    weight: 20,
  }
}

/** Taps that fell on animals nobody knocked out. */
function wasted(classes: readonly WhackClassStats[], overview: Overview): Insight | null {
  const split = overview.tapSplit
  if (!split || overview.taps === 0 || overview.decided < RATE_MIN) return null
  const share = split.escaped / overview.taps
  if (share < WASTED_SHARE) return null
  const lost = (entry: WhackClassStats) => entry.tapSplit?.escaped ?? 0
  const worst = classes.filter(entry => lost(entry) > 0).sort((a, b) => lost(b) - lost(a))
  return {
    key: 'wasted',
    kind: 'wasted',
    tone: 'warn',
    title: `${sharePercent(share)} 的点击落在最后超时的动物上`,
    detail: `共 ${count(split.escaped)} 下没换来打掉，最多的是${named(worst, entry => `${entry.className} ${count(lost(entry))} 下`)}`,
    action: { label: '看超时的那些', tab: 'events', className: null, result: 'escaped' },
    weight: 60 + share * 100,
  }
}

/** Types of which less than half is knocked out, the least first. */
function rarely(classes: readonly WhackClassStats[]): Insight | null {
  const rated = classes.flatMap(entry => {
    const counts = outcomesOf(entry)
    const rate = killRateOf(counts)
    return rate !== null && decidedOf(counts) >= RATE_MIN && rate < RARELY_KILLED ? [{ entry, counts, rate }] : []
  }).sort((a, b) => a.rate - b.rate)
  if (rated.length === 0) return null
  const first = rated[0].entry.className
  const names = named(rated, item => item.entry.className)
  return {
    key: 'rarely',
    kind: 'rarely',
    tone: 'warn',
    title: `${names}${rated.length > NAMED ? ` 等 ${rated.length} 类` : ''}不到一半被打掉`,
    detail: named(rated, item => {
      const decided = decidedOf(item.counts)
      // What mostly became of the rest
      const rest = item.counts.escaped >= item.counts.stolen
        ? `超时 ${sharePercent(item.counts.escaped / decided)}` : `被抢 ${sharePercent(item.counts.stolen / decided)}`
      return `${item.entry.className}打掉 ${sharePercent(item.rate)}（${rest}）`
    }),
    action: { label: `看${first}`, tab: 'classes', className: first, result: null },
    weight: 55 + (RARELY_KILLED - rated[0].rate) * 100,
  }
}

function stolen(classes: readonly WhackClassStats[], overview: Overview): Insight | null {
  if (overview.decided < RATE_MIN) return null
  const share = overview.outcomes.stolen / overview.decided
  if (share < STOLEN_SHARE) return null
  const worst = classes.filter(entry => entry.killOther > 0).sort((a, b) => b.killOther - a.killOther)
  return {
    key: 'stolen',
    kind: 'stolen',
    tone: 'warn',
    title: `${sharePercent(share)} 被别人抢了`,
    detail: `共 ${count(overview.outcomes.stolen)} 只，最多的是${named(worst, entry => `${entry.className} ${count(entry.killOther)} 只`)}`,
    action: { label: '看被抢的那些', tab: 'events', className: null, result: 'stolen' },
    weight: 50 + share * 200,
  }
}

function uncertain(stats: WhackStats, overview: Overview): Insight | null {
  if (overview.moles < RATE_MIN) return null
  const share = overview.outcomes.uncertain / overview.moles
  if (share < UNCERTAIN_SHARE) return null
  const top = stats.reasons.reduce<{ reason: string; count: number } | null>(
    (most, entry) => most === null || entry.count > most.count ? entry : most, null)
  return {
    key: 'uncertain',
    kind: 'uncertain',
    tone: 'info',
    title: `${sharePercent(share)} 判断不了，没计入统计`,
    detail: `共 ${count(overview.outcomes.uncertain)} 只`
      + (top ? `，最多的原因：${reasonLabel(top.reason)}（${count(top.count)} 只）` : ''),
    action: { label: '看不确定的那些', tab: 'events', className: null, result: 'uncertain' },
    weight: 40 + share * 100,
  }
}

/**
 * What stands out in the range, the most pressing first: a type that got harder or easier to knock out,
 * taps that went to animals that timed out, types rarely knocked out, a lot of 被抢 or 不确定. Each says
 * what it is in a sentence, gives the numbers behind it and leads to where they can be looked at.
 */
export function insightsOf(stats: WhackStats): Insight[] {
  const overview = overviewOf(stats)
  const found = [
    ...changed(stats.classes), steady(stats.classes), wasted(stats.classes, overview), rarely(stats.classes),
    stolen(stats.classes, overview), uncertain(stats, overview),
  ]
  return found.filter((insight): insight is Insight => insight !== null).sort((a, b) => b.weight - a.weight)
}
