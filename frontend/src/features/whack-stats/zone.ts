/**
 * 日子按哪个时区分、时刻按哪个时区写。「盈亏」页签用：「今天」是哪天、一次点击算在哪一天，都看它。
 *
 * 'local'：跟着这台电脑（浏览器的时区；它有夏令时的话，冬天、夏天各按当时的算）。
 * 一个整数：比 UTC 快几个小时，全年不变；东边是正的，西边是负的（西七区是 −7）。
 */
export type Zone = 'local' | number

/** 能选的固定时区：西十二区到东十四区，从西往东。 */
export const ZONE_HOURS: readonly number[] = Array.from({ length: 27 }, (_, index) => index - 12)

/** 从存着的内容读回来：不是 'local'、也不是能选的那些整点时区时，跟着这台电脑。 */
export function toZone(value: unknown): Zone {
  return typeof value === 'number' && ZONE_HOURS.includes(value) ? value : 'local'
}

/** 一个时刻在某个时区里是几月几号、周几、几点几分。 */
export interface ZonedTime {
  year: number
  /** 1 到 12。 */
  month: number
  day: number
  /** 0 是周日。 */
  weekday: number
  hours: number
  minutes: number
}

const HOUR_MS = 3_600_000

export function zonedTime(date: Date, zone: Zone): ZonedTime {
  if (zone === 'local') {
    return {
      year: date.getFullYear(), month: date.getMonth() + 1, day: date.getDate(), weekday: date.getDay(),
      hours: date.getHours(), minutes: date.getMinutes(),
    }
  }
  // 固定的时区：把时刻往东挪这么多，再按 UTC 读
  const moved = new Date(date.getTime() + zone * HOUR_MS)
  return {
    year: moved.getUTCFullYear(), month: moved.getUTCMonth() + 1, day: moved.getUTCDate(), weekday: moved.getUTCDay(),
    hours: moved.getUTCHours(), minutes: moved.getUTCMinutes(),
  }
}

/**
 * 这个时区里某一天的零点是哪个时刻。`day` 可以超出这个月（0、32、负数）：按日历往前、往后数，
 * 所以「往后一天」不受夏令时那一天长短的影响。
 */
export function zonedMidnight(year: number, month: number, day: number, zone: Zone): Date {
  if (zone === 'local') return new Date(year, month - 1, day)
  return new Date(Date.UTC(year, month - 1, day) - zone * HOUR_MS)
}

const NUMERALS = ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二', '十三', '十四']

/** 「西七区」「东八区」「零时区」。 */
export function zoneName(hours: number): string {
  if (hours === 0) return '零时区'
  return `${hours < 0 ? '西' : '东'}${NUMERALS[Math.abs(hours)]}区`
}

/** 比 UTC 快多少分钟写成「UTC−7」「UTC+8」「UTC」；不是整点的「UTC+5:30」。减号是真正的减号。 */
export function utcText(minutes: number): string {
  if (minutes === 0) return 'UTC'
  const size = Math.abs(minutes)
  const rest = size % 60
  return `UTC${minutes < 0 ? '−' : '+'}${Math.floor(size / 60)}${rest > 0 ? `:${String(rest).padStart(2, '0')}` : ''}`
}

/** 下拉里的一项：「西七区（UTC−7）」。 */
export function zoneLabel(hours: number): string {
  return `${zoneName(hours)}（${utcText(hours * 60)}）`
}

/** 这台电脑在这个时刻比 UTC 快多少分钟（西边是负的）。 */
export function localOffset(at: Date): number {
  return 0 - at.getTimezoneOffset()
}

/**
 * 这台电脑在这一年里用过的那些「比 UTC 快多少分钟」，从小到大。没有夏令时的只有一个；有夏令时的是两个，
 * 大的那个是夏令时（钟拨快了）。看的是每个月 1 号：夏令时一用就是几个月，漏不掉。
 */
export function localOffsets(year: number): number[] {
  const seen = new Set<number>()
  for (let month = 0; month < 12; month += 1) seen.add(localOffset(new Date(year, month, 1)))
  return [...seen].sort((first, second) => first - second)
}

/** 比 UTC 快这么多分钟的是哪个时区：能选的那些整点时区写「西七区」，别的写「UTC+5:30」。 */
export function offsetName(minutes: number): string {
  return ZONE_HOURS.includes(minutes / 60) ? zoneName(minutes / 60) : utcText(minutes)
}

/** 接在汉字后面的时区叫法：「UTC+5:30」前面空一格，「西七区」不用。 */
function after(name: string): string {
  return name.startsWith('UTC') ? ` ${name}` : name
}

/** 这台电脑现在比 UTC 快 `minutes` 分钟：「现在是西七区」「现在是 UTC+5:30」。 */
export function nowZoneText(minutes: number): string {
  return `现在是${after(offsetName(minutes))}`
}

/** 「1 小时」「5 小时 30 分钟」「30 分钟」。 */
function lengthText(minutes: number): string {
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return [hours > 0 ? `${hours} 小时` : '', rest > 0 ? `${rest} 分钟` : ''].filter(Boolean).join(' ')
}

/**
 * 日期和时刻是按哪个时区写的，说给人听（一句话，不带句号）。`localMinutes` 是这台电脑现在比 UTC 快多少分钟，
 * `yearMinutes` 是它这一年里用过的那些（`localOffsets`）。
 *
 * 跟着这台电脑的：说它现在是哪个时区；它有夏令时的话，也说另外那几个月是哪个时区（那时的记录按那时的分）。
 * 固定的时区：说它比电脑现在的时间快还是慢多少。
 */
export function zoneNote(zone: Zone, localMinutes: number, yearMinutes: readonly number[] = []): string {
  if (zone === 'local') {
    const others = yearMinutes.filter(minutes => minutes !== localMinutes)
    if (others.length === 0) return `日期和时刻按这台电脑的时间写（${nowZoneText(localMinutes)}）`
    const names = after(others.map(offsetName).join('、'))
    // 夏令时把钟拨快：比 UTC 快得多的那个是夏令时
    const seasons = others.some(minutes => minutes > localMinutes)
      ? `${nowZoneText(localMinutes)}，夏令时的那几个月是${names}`
      : `现在是夏令时的${after(offsetName(localMinutes))}，其余的月份是${names}`
    return `日期和时刻按这台电脑的时间写（${seasons}，那时的记录按那时的时区分）`
  }
  const ahead = zone * 60 - localMinutes
  if (ahead === 0) return `日期和时刻全年都按${zoneLabel(zone)}写，和这台电脑现在的时间一样`
  return `日期和时刻全年都按${zoneLabel(zone)}写，比这台电脑现在的时间${ahead > 0 ? '快' : '慢'} ${lengthText(Math.abs(ahead))}；`
    + '别的页签和上面的「记录」仍按这台电脑的时间'
}
