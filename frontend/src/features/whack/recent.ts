import { KEY_CLASS, KINDS, type WhackBonus, type WhackKind, type WhackRecent } from '../../entities/whack'

/** 最近判定的一行：一只动物，或一次随机奖励（钥匙）。 */
export type RecentRow =
  | { type: 'mole'; key: string; at: string; entry: WhackRecent }
  | { type: 'bonus'; key: string; at: string; entry: WhackBonus }

/** 不筛选时显示这么多行（页面留着的比这多：小怪、大怪各 30 只，钥匙 30 次，筛选时都能看到）。 */
export const RECENT_SHOWN = 30

/**
 * 最近判定按类型筛选：'' 全部；`kind:small` 全部小怪、`kind:boss` 全部大怪、`kind:bonus` 全部随机奖励；
 * `class:名字` 一个类型。值里写明是哪一种，类型的名字就不会被当成一类。
 */
export type RecentFilter = string

export const ALL_RECENT: RecentFilter = ''
export const BONUS_KIND = 'bonus'
export type RecentKind = WhackKind | typeof BONUS_KIND
export const RECENT_KINDS: readonly RecentKind[] = [...KINDS, BONUS_KIND]
export const RECENT_KIND_LABELS: Record<RecentKind, string> = { small: '小怪', boss: '大怪', bonus: '随机奖励' }

export const kindFilter = (kind: RecentKind): RecentFilter => `kind:${kind}`
export const classFilter = (className: string): RecentFilter => `class:${className}`

/** 一只动物是小怪还是大怪：按它被记在哪（洞还是大怪位置），和统计一样。 */
export function kindOf(entry: WhackRecent): WhackKind {
  return entry.slot < 0 ? 'boss' : 'small'
}

function time(at: string): number {
  const value = Date.parse(at)
  return Number.isNaN(value) ? -Infinity : value
}

/** 动物和随机奖励合成一列，最新的在前（两边本来就是最新的在前）。同一秒的，先列动物。 */
export function recentRows(recent: readonly WhackRecent[], bonuses: readonly WhackBonus[]): RecentRow[] {
  const rows: RecentRow[] = []
  let mole = 0
  let bonus = 0
  while (mole < recent.length || bonus < bonuses.length) {
    const takeMole = bonus >= bonuses.length
      || (mole < recent.length && time(recent[mole].at) >= time(bonuses[bonus].at))
    if (takeMole) {
      const entry = recent[mole]
      rows.push({ type: 'mole', key: entry.id !== null ? `m${entry.id}` : `m-${mole}`, at: entry.at, entry })
      mole += 1
    } else {
      const entry = bonuses[bonus]
      rows.push({ type: 'bonus', key: entry.id !== null ? `b${entry.id}` : `b-${bonus}`, at: entry.at, entry })
      bonus += 1
    }
  }
  return rows
}

function matches(row: RecentRow, filter: RecentFilter): boolean {
  if (filter.startsWith('class:')) return row.entry.className === filter.slice('class:'.length)
  if (filter === kindFilter(BONUS_KIND)) return row.type === 'bonus'
  const kind = KINDS.find(option => filter === kindFilter(option))
  if (kind !== undefined) return row.type === 'mole' && kindOf(row.entry) === kind
  return true
}

/** 要显示的行：不筛选时是最新的 RECENT_SHOWN 行，筛选时是页面留着的里面符合的全部。 */
export function filterRows(rows: readonly RecentRow[], filter: RecentFilter): RecentRow[] {
  if (filter === ALL_RECENT || !isRecentFilter(filter)) return rows.slice(0, RECENT_SHOWN)
  return rows.filter(row => matches(row, filter))
}

/** 下拉框里的一组：一类，和这一类最近出现过的类型（按名字排）。 */
export interface RecentGroup {
  kind: RecentKind
  classes: readonly string[]
}

const byName = (a: string, b: string) => a.localeCompare(b, 'zh-CN')

/**
 * 下拉框的分组：小怪、大怪、随机奖励，各列出最近出现过的类型。随机奖励总有「钥匙奖励」：还没来过也能选上，
 * 来了就看得到。一组没有类型也照样列出（选它的「全部」看得到「还没有」）。
 */
export function recentGroups(recent: readonly WhackRecent[], bonuses: readonly WhackBonus[]): RecentGroup[] {
  const names: Record<RecentKind, Set<string>> = { small: new Set(), boss: new Set(), bonus: new Set([KEY_CLASS]) }
  for (const entry of recent) if (entry.className) names[kindOf(entry)].add(entry.className)
  for (const entry of bonuses) names.bonus.add(entry.className)
  return RECENT_KINDS.map(kind => ({ kind, classes: [...names[kind]].sort(byName) }))
}

/** 一个筛选值是不是认得的：存着的旧值、手改的值不认得时当作不筛选。 */
export function isRecentFilter(value: string): boolean {
  if (value === ALL_RECENT) return true
  if (value.startsWith('class:')) return value.length > 'class:'.length
  return RECENT_KINDS.some(kind => value === kindFilter(kind))
}

/** 选中的类型不在任何一组里（存着的筛选，那一类最近没出现）：下拉框单独列出它，仍显示为选中。 */
export function missingClass(filter: RecentFilter, groups: readonly RecentGroup[]): string | null {
  if (!filter.startsWith('class:')) return null
  const name = filter.slice('class:'.length)
  return groups.some(group => group.classes.includes(name)) ? null : name
}

/** 筛选后一行都没有时说什么。 */
export function emptyNote(filter: RecentFilter): string {
  if (filter === kindFilter(BONUS_KIND) || filter === classFilter(KEY_CLASS)) {
    return '最近没有钥匙奖励。钥匙来了以后列在这里：那时的倍率，以及宝库开出多少（读完结算牌子后补上）。'
  }
  const kind = RECENT_KINDS.find(option => filter === kindFilter(option))
  if (kind !== undefined) return `最近没有判定过的${RECENT_KIND_LABELS[kind]}。`
  return filter.startsWith('class:') ? `最近没有「${filter.slice('class:'.length)}」。` : '最近没有记录。'
}

const FILTER_KEY = 'yolo26-annotation.whack-recent-filter'

/** 上次选的筛选；没有、或认不得时不筛选。 */
export function loadRecentFilter(): RecentFilter {
  try {
    const saved = window.localStorage.getItem(FILTER_KEY)
    return saved !== null && isRecentFilter(saved) ? saved : ALL_RECENT
  } catch {
    return ALL_RECENT
  }
}

export function saveRecentFilter(filter: RecentFilter): void {
  try {
    window.localStorage.setItem(FILTER_KEY, filter)
  } catch {
    // 隐私模式或存储满了：只是记不住
  }
}
