import {
  KINDS, RESULTS, RESULT_LABELS, type WhackClassStats, type WhackKind, type WhackResult, type WhackStats,
} from '../../entities/whack'
import { count, sharePercent } from './format'

/** How many moles ended each way. */
export type OutcomeCounts = Readonly<Record<WhackResult, number>>

export const NO_OUTCOMES: OutcomeCounts = { killed: 0, stolen: 0, escaped: 0, uncertain: 0 }

/**
 * The results' colours, in the order a bar draws them. 打掉 and 被抢 were validated as a pair (CVD ΔE 15.5
 * protan, normal vision 30.5); 超时 and 不确定 are neutral on purpose (nobody got it; not known), and every
 * pair that touches in a bar clears CVD ΔE 13. 被抢, 超时 and 不确定 are under 3:1 on white, so a bar never
 * stands alone: a legend or the numbers next to it name every part.
 */
export const OUTCOME_COLORS: Record<WhackResult, string> = {
  killed: '#237a4f',
  stolen: '#f39150',
  escaped: '#8c97a8',
  uncertain: '#d9dee5',
}

/** Text printed inside a block: white on the dark green, near-black on the light fills. */
export const OUTCOME_INK: Record<WhackResult, string> = {
  killed: '#ffffff',
  stolen: '#161a1d',
  escaped: '#161a1d',
  uncertain: '#161a1d',
}

/** A type's moles by result. Records from before 被抢 was told apart have no effect role: they count as 打掉. */
export function outcomesOf(entry: WhackClassStats): OutcomeCounts {
  return {
    killed: Math.max(0, entry.killed - entry.killOther),
    stolen: entry.killOther,
    escaped: entry.escaped,
    uncertain: entry.uncertain,
  }
}

export function addOutcomes(list: readonly OutcomeCounts[]): OutcomeCounts {
  const total: Record<WhackResult, number> = { ...NO_OUTCOMES }
  for (const counts of list) for (const result of RESULTS) total[result] += counts[result]
  return total
}

/** All that showed up, whatever became of them. */
export function molesOf(counts: OutcomeCounts): number {
  return RESULTS.reduce((sum, result) => sum + counts[result], 0)
}

/** One part of a bar. */
export interface Segment {
  result: WhackResult
  count: number
  /** Of all that showed up. */
  share: number
}

/** The parts of a bar, in drawing order; a result nobody ended in draws nothing. */
export function segmentsOf(counts: OutcomeCounts): Segment[] {
  const total = molesOf(counts)
  if (total === 0) return []
  return RESULTS.filter(result => counts[result] > 0)
    .map(result => ({ result, count: counts[result], share: counts[result] / total }))
}

/** The 小怪 or the 大怪 among the types, with what they add up to. */
export interface ClassGroup {
  kind: WhackKind
  /** In the backend's order: most samples first. */
  classes: readonly WhackClassStats[]
  outcomes: OutcomeCounts
  moles: number
  taps: number
}

/** 小怪 first, then 大怪; a kind no type belongs to is left out. */
export function groupsOf(classes: readonly WhackClassStats[]): ClassGroup[] {
  return KINDS.flatMap(kind => {
    const members = classes.filter(entry => entry.kind === kind)
    if (members.length === 0) return []
    const outcomes = addOutcomes(members.map(outcomesOf))
    return [{
      kind, classes: members, outcomes, moles: molesOf(outcomes),
      taps: members.reduce((sum, entry) => sum + entry.taps, 0),
    }]
  })
}

/** The ones a result is known of: all but the uncertain. */
export function decidedOf(counts: OutcomeCounts): number {
  return counts.killed + counts.stolen + counts.escaped
}

/** 打掉 among the ones a result is known of; null when there are none. */
export function killRateOf(counts: OutcomeCounts): number | null {
  const decided = decidedOf(counts)
  return decided > 0 ? counts.killed / decided : null
}

/** What the top of the page sums up, for the range picked. */
export interface Overview {
  outcomes: OutcomeCounts
  moles: number
  /** All but the uncertain ones. */
  decided: number
  /** 打掉 among the decided; null: none decided. */
  killRate: number | null
  taps: number
  /** Taps on the 大怪. */
  bossTaps: number
  /** The taps by what became of the animal they fell on; null: the backend did not say. */
  tapSplit: OutcomeCounts | null
  /** Taps it took, all in all, to knock one out; null: none knocked out. */
  tapsPerKill: number | null
  /** Killed ones counted for 打掉要几下 (by the effect filter). */
  samples: number
  /** Sessions with records; null: the backend did not say. */
  sessions: number | null
  /** How long tapping went on; null: the backend did not say. */
  seconds: number | null
  /** 打掉 per minute of tapping; null: no time known. */
  killsPerMinute: number | null
  /** From first seen to the first tap, the median in ms. */
  firstTapMs: number | null
}

export function overviewOf(stats: WhackStats): Overview {
  const outcomes = addOutcomes(stats.classes.map(outcomesOf))
  const taps = stats.classes.reduce((sum, entry) => sum + entry.taps, 0)
  const splits = stats.classes.flatMap(entry => entry.tapSplit ? [entry.tapSplit] : [])
  const seconds = stats.summary?.seconds ?? null
  return {
    outcomes,
    moles: molesOf(outcomes),
    decided: decidedOf(outcomes),
    killRate: killRateOf(outcomes),
    taps,
    bossTaps: stats.classes.reduce((sum, entry) => sum + (entry.kind === 'boss' ? entry.taps : 0), 0),
    tapSplit: splits.length === stats.classes.length ? addOutcomes(splits) : null,
    tapsPerKill: outcomes.killed > 0 ? taps / outcomes.killed : null,
    samples: stats.totalSamples,
    sessions: stats.summary?.sessions ?? null,
    seconds,
    killsPerMinute: seconds !== null && seconds > 0 ? outcomes.killed / (seconds / 60) : null,
    firstTapMs: stats.summary?.firstTapMs ?? null,
  }
}

/** Every part with its number and share: what a bar says to a screen reader. */
export function outcomeSummary(counts: OutcomeCounts): string {
  const parts = segmentsOf(counts)
  if (parts.length === 0) return '没有'
  return parts.map(part => `${RESULT_LABELS[part.result]} ${count(part.count)} 只（${sharePercent(part.share)}）`).join('，')
}
