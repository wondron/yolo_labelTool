import { describe, expect, it } from 'vitest'
import {
  ZONE_HOURS, localOffset, localOffsets, nowZoneText, offsetName, toZone, utcText, zoneLabel, zoneName, zoneNote,
  zonedMidnight, zonedTime,
} from './zone'

describe('一个时刻在某个时区里是几号几点', () => {
  /** UTC 12/17（周四）06:30。 */
  const moment = new Date('2026-12-17T06:30:00Z')

  it('固定的时区：往东是加，往西是减', () => {
    expect(zonedTime(moment, -7)).toEqual({ year: 2026, month: 12, day: 16, weekday: 3, hours: 23, minutes: 30 })
    expect(zonedTime(moment, -6)).toEqual({ year: 2026, month: 12, day: 17, weekday: 4, hours: 0, minutes: 30 })
    expect(zonedTime(moment, 0)).toEqual({ year: 2026, month: 12, day: 17, weekday: 4, hours: 6, minutes: 30 })
    expect(zonedTime(moment, 8)).toEqual({ year: 2026, month: 12, day: 17, weekday: 4, hours: 14, minutes: 30 })
  })

  it('跨月、跨年', () => {
    expect(zonedTime(new Date('2027-01-01T03:00:00Z'), -7)).toMatchObject({ year: 2026, month: 12, day: 31, hours: 20 })
    expect(zonedTime(new Date('2026-12-31T20:00:00Z'), 8)).toMatchObject({ year: 2027, month: 1, day: 1, hours: 4 })
    // 闰年的 2 月 29 日
    expect(zonedTime(new Date('2028-03-01T05:00:00Z'), -6)).toMatchObject({ year: 2028, month: 2, day: 29, hours: 23 })
    // 最西和最东差 26 个小时：同一个时刻隔着两天
    const noon = new Date('2026-12-17T11:00:00Z')
    expect([zonedTime(noon, -12).day, zonedTime(noon, 14).day]).toEqual([16, 18])
  })

  it('跟着这台电脑：就是这台电脑上的几号几点', () => {
    const local = new Date(2026, 11, 17, 9, 5)
    expect(zonedTime(local, 'local')).toEqual({ year: 2026, month: 12, day: 17, weekday: 4, hours: 9, minutes: 5 })
  })
})

describe('某个时区里一天的零点', () => {
  it('固定的时区', () => {
    expect(zonedMidnight(2026, 12, 17, -7).toISOString()).toBe('2026-12-17T07:00:00.000Z')
    expect(zonedMidnight(2026, 12, 17, -6).toISOString()).toBe('2026-12-17T06:00:00.000Z')
    expect(zonedMidnight(2026, 12, 17, 8).toISOString()).toBe('2026-12-16T16:00:00.000Z')
  })

  it('日子超出这个月时按日历往前、往后数', () => {
    expect(zonedMidnight(2026, 12, 32, 8).toISOString()).toBe('2026-12-31T16:00:00.000Z')
    expect(zonedMidnight(2027, 1, 0, -7).toISOString()).toBe('2026-12-31T07:00:00.000Z')
    expect(zonedMidnight(2026, 12, 17 - 29, -7).toISOString()).toBe('2026-11-18T07:00:00.000Z')
  })

  it('跟着这台电脑：这台电脑上那一天的零点', () => {
    expect(zonedMidnight(2026, 12, 17, 'local').getTime()).toBe(new Date(2026, 11, 17).getTime())
    expect(zonedMidnight(2026, 12, 32, 'local').getTime()).toBe(new Date(2027, 0, 1).getTime())
  })

  it('零点再读回去还是那一天的零点', () => {
    for (const zone of ZONE_HOURS) {
      expect(zonedTime(zonedMidnight(2026, 3, 8, zone), zone)).toMatchObject({ year: 2026, month: 3, day: 8, hours: 0, minutes: 0 })
    }
  })
})

describe('时区的叫法', () => {
  it('能选的是西十二区到东十四区', () => {
    expect(ZONE_HOURS).toHaveLength(27)
    expect([ZONE_HOURS[0], ZONE_HOURS[26]]).toEqual([-12, 14])
    expect(ZONE_HOURS.map(zoneName).filter((name, index, all) => all.indexOf(name) !== index)).toEqual([])
  })

  it('西边、东边、零时区', () => {
    expect([-12, -10, -7, -6, -1].map(zoneName)).toEqual(['西十二区', '西十区', '西七区', '西六区', '西一区'])
    expect([1, 8, 11, 14].map(zoneName)).toEqual(['东一区', '东八区', '东十一区', '东十四区'])
    expect(zoneName(0)).toBe('零时区')
  })

  it('离 UTC 多远：减号是真正的减号，不是整点的带上分钟', () => {
    expect([-420, -360, 0, 480].map(utcText)).toEqual(['UTC−7', 'UTC−6', 'UTC', 'UTC+8'])
    expect([330, -210, 765].map(utcText)).toEqual(['UTC+5:30', 'UTC−3:30', 'UTC+12:45'])
  })

  it('下拉里的一项', () => {
    expect([-7, -6, 0, 8].map(zoneLabel)).toEqual(['西七区（UTC−7）', '西六区（UTC−6）', '零时区（UTC）', '东八区（UTC+8）'])
  })

  it('这台电脑是哪个时区：整点的按区叫，别的写离 UTC 多远', () => {
    expect([-420, -360, 0, 480, 840].map(offsetName)).toEqual(['西七区', '西六区', '零时区', '东八区', '东十四区'])
    expect([330, 345, -900].map(offsetName)).toEqual(['UTC+5:30', 'UTC+5:45', 'UTC−15'])
    const winter = new Date(2026, 11, 17)
    expect(localOffset(winter)).toBe(0 - winter.getTimezoneOffset())
  })
})

describe('存着的时区', () => {
  it('能选的整点时区照样读回来', () => {
    expect([toZone(-7), toZone(-6), toZone(0), toZone(8), toZone(-12), toZone(14)]).toEqual([-7, -6, 0, 8, -12, 14])
  })

  it('别的都当作跟着这台电脑', () => {
    for (const odd of ['local', -13, 15, 5.5, '-7', null, undefined, Number.NaN, {}]) expect(toZone(odd)).toBe('local')
  })
})

describe('日期和时刻按哪个时区写的，说给人听', () => {
  it('跟着这台电脑：说它现在是哪个时区', () => {
    expect(zoneNote('local', -420)).toBe('日期和时刻按这台电脑的时间写（现在是西七区）')
    expect(zoneNote('local', -360)).toBe('日期和时刻按这台电脑的时间写（现在是西六区）')
    expect(zoneNote('local', 330)).toBe('日期和时刻按这台电脑的时间写（现在是 UTC+5:30）')
    expect([nowZoneText(480), nowZoneText(0), nowZoneText(-210)]).toEqual(['现在是东八区', '现在是零时区', '现在是 UTC−3:30'])
  })

  it('跟着这台电脑，它有夏令时：另外那几个月是哪个时区也说出来', () => {
    // 美国山地时间：冬天西七区，夏令时西六区
    expect(zoneNote('local', -420, [-420, -360]))
      .toBe('日期和时刻按这台电脑的时间写（现在是西七区，夏令时的那几个月是西六区，那时的记录按那时的时区分）')
    expect(zoneNote('local', -360, [-420, -360]))
      .toBe('日期和时刻按这台电脑的时间写（现在是夏令时的西六区，其余的月份是西七区，那时的记录按那时的时区分）')
    // 一年到头一个时区的：和不给一样
    expect(zoneNote('local', 480, [480])).toBe('日期和时刻按这台电脑的时间写（现在是东八区）')
    // 不是整点的：豪勋爵岛冬天 UTC+10:30，夏令时东十一区
    expect(zoneNote('local', 630, [630, 660]))
      .toBe('日期和时刻按这台电脑的时间写（现在是 UTC+10:30，夏令时的那几个月是东十一区，那时的记录按那时的时区分）')
    expect(zoneNote('local', 660, [630, 660]))
      .toBe('日期和时刻按这台电脑的时间写（现在是夏令时的东十一区，其余的月份是 UTC+10:30，那时的记录按那时的时区分）')
  })

  it('固定的时区：全年都按它，比这台电脑现在快还是慢多少', () => {
    const rest = '；别的页签和上面的「记录」仍按这台电脑的时间'
    expect(zoneNote(-6, -420)).toBe(`日期和时刻全年都按西六区（UTC−6）写，比这台电脑现在的时间快 1 小时${rest}`)
    expect(zoneNote(-7, 480)).toBe(`日期和时刻全年都按西七区（UTC−7）写，比这台电脑现在的时间慢 15 小时${rest}`)
    expect(zoneNote(8, 330)).toBe(`日期和时刻全年都按东八区（UTC+8）写，比这台电脑现在的时间快 2 小时 30 分钟${rest}`)
    expect(zoneNote(6, 345)).toBe(`日期和时刻全年都按东六区（UTC+6）写，比这台电脑现在的时间快 15 分钟${rest}`)
    // 电脑有没有夏令时都一样说
    expect(zoneNote(-6, -420, [-420, -360])).toBe(zoneNote(-6, -420))
  })

  it('固定的时区正好是这台电脑现在的时区', () => {
    expect(zoneNote(-7, -420)).toBe('日期和时刻全年都按西七区（UTC−7）写，和这台电脑现在的时间一样')
    expect(zoneNote(-7, -420, [-420, -360])).toBe('日期和时刻全年都按西七区（UTC−7）写，和这台电脑现在的时间一样')
  })
})

describe('这台电脑一年里用过的时区', () => {
  it('从小到大，现在用的那个在里面', () => {
    const all = localOffsets(2026)
    expect(all.length).toBeGreaterThanOrEqual(1)
    expect(all).toEqual([...all].sort((first, second) => first - second))
    expect(all).toContain(localOffset(new Date(2026, 0, 1)))
    expect(all).toContain(localOffset(new Date(2026, 6, 1)))
  })
})
