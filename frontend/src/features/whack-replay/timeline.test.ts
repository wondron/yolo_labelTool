import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import {
  blankPlan, blankRule,
  type ReplayBonus, type ReplayBoss, type ReplayCurvePoint, type ReplayLane, type ReplayPlan, type ReplayRun,
  type ReplayTotals,
} from '../../entities/whack-replay'
import { OUTCOME_COLORS } from '../whack-stats'
import { ReadingTip, ReplayTimeline, TimelineFigure } from './Timeline'
import {
  BOSS_EMPTY_TEXT, BOSS_HEIGHT, BOSS_MIN_HEIGHT, BOSS_MIN_WIDTH, BOSS_TITLE, FIRED_COLOR, FIRED_CROWDED_LABEL, FIRED_ROOM,
  GAIN_EMPTY_TEXT, GAIN_HEIGHT, KEYS_HINT, KEY_COLOR, KEY_REACH, LANE, LANE_BAR, LANE_HALF, STAKE_TITLE, STOP_TEXT, ZERO_LABEL,
  bonusLine, bossAt, bossLine, bossMarks, bossSpot, boxesPath, curveAt, curveEnds, curveExtent, curvePaths, diamondsPath,
  dotsPath, firedCrowded, firedText, keepCenter, keepInView, keyAction, laneBoxes, laneTop, markIndexAt, nearestIndex, netPeak, orderBonuses,
  orderBosses, payoutLabel, placeText, readingOf, readingSentence, resultText, revealScroll, spotAt, spreadLabels,
  stakeLabel, stakeRows, stakeTitle, stepBoss, timeScale, timelineFocus, timelineLabel, timelineLayout, timelineLegend,
  timelineLength, timelineModel, tipPlace, tipStyle, whenText, wrapAtDots,
  type BossMark, type TimelineModel,
} from './timelineModel'

const TOTALS: ReplayTotals = {
  gain: 0, bossCost: 0, bossReward: 0, taps: 0, kills: 0, timeouts: 0, low: 0, high: 0, net: 0,
}

/** 一只白熊：第 10 秒开打，点到第 50 秒，第 52 秒判定超时，实扣 141 下。 */
function boss(id: number, patch: Partial<ReplayBoss> = {}): ReplayBoss {
  return {
    id, className: '白熊', slot: -2, result: 'escaped', reason: null, ours: false, tAppear: 8, tFirst: 10, tLast: 50,
    tDecided: 52, sent: 149, paid: 141, controlled: 149, payout: null, payoutNote: null, net: -141,
    actual: { stake: 100_000, mixed: false, cost: 14_100_000, reward: 0 }, rule: null, fired: [], stakeAfter: null,
    ...patch,
  }
}

function bonus(id: number, patch: Partial<ReplayBonus> = {}): ReplayBonus {
  return { id, t: 120, stake: 100_000, payout: 50, reward: 5_000_000, scaled: true, ruleReward: null, ...patch }
}

/** 一场 10 分钟的对局，没有方案，什么都还没有。 */
function run(patch: Partial<ReplayRun> = {}): ReplayRun {
  return {
    session: {
      id: 231, startedAt: '2026-12-24T07:15:57-07:00', endedAt: '2026-12-24T07:25:57-07:00', durationS: 600,
      stakeLow: 1000, stakeBoss: 100_000, start: 208_380_000, end: 206_380_000,
    },
    actual: TOTALS, base: null, rule: null, diff: null, fires: [], stopped: null, bosses: [], bonuses: [], curve: [],
    lanes: { actual: [], rule: null },
    notes: {
      labels: { paid: 0, free: 0, unread: 0, na: 0 }, estimated: 0, odd: 0, refigured: 0, uncredited: 0, vaults: 0,
      vaultsScaled: 0, ledgerGap: null,
    },
    ...patch,
  }
}

/** 方案只有一条规则：这只超时了 → 升 1 档（id 是 r1）。 */
const PLAN: ReplayPlan = { ...blankPlan([]), rules: [blankRule({ rules: [] })] }

const CURVE: readonly ReplayCurvePoint[] = [
  [10, 0, 0], [60, -1_000_000, -500_000], [300, -3_000_000, -1_200_000], [590, -2_000_000, -800_000],
]

/** 三只大怪：超时的白熊（触发了规则）、打出 300 倍的狮子、被抢的龙龟。 */
const BOSSES: readonly ReplayBoss[] = [
  boss(1, {
    rule: { stake: 50_000, mixed: false, cost: 7_050_000, reward: 0 }, fired: ['r1'], stakeAfter: 100_000,
  }),
  boss(2, {
    className: '狮子', result: 'killed', ours: true, tAppear: 98, tFirst: 100, tLast: 130, tDecided: 131, sent: 20,
    paid: 18, controlled: 20, payout: 300, net: 282,
    actual: { stake: 100_000, mixed: false, cost: 1_800_000, reward: 30_000_000 },
    rule: { stake: 100_000, mixed: false, cost: 1_800_000, reward: 30_000_000 }, stakeAfter: 100_000,
  }),
  boss(3, {
    className: '龙龟', result: 'stolen', tAppear: 395, tFirst: 400, tLast: 420, tDecided: 421, sent: 60, paid: 60,
    controlled: 0, net: -60, actual: { stake: 1000, mixed: false, cost: 60_000, reward: 0 },
    rule: { stake: 1000, mixed: false, cost: 60_000, reward: 0 }, stakeAfter: 100_000,
  }),
]

const LANES: readonly ReplayLane[] = [[10, 50, 100_000, 149], [100, 130, 100_000, 20], [400, 420, 1000, 60]]
const RULE_LANES: readonly ReplayLane[] = [[10, 50, 50_000, 149], [100, 130, 100_000, 20], [400, 420, 1000, 60]]

/** 带着方案重放的一场：两条线、三只大怪、一把钥匙、两份倍率段。 */
const RULED = run({
  base: TOTALS, rule: TOTALS, diff: 1_200_000, fires: [{ ruleId: 'r1', count: 1 }], bosses: BOSSES, curve: CURVE,
  bonuses: [bonus(9, { ruleReward: 2_500_000 })], lanes: { actual: LANES, rule: RULE_LANES },
})

/** 同一场，没有方案：只有实际。 */
const PLAIN = run({
  bosses: BOSSES.map(entry => ({ ...entry, rule: null, fired: [], stakeAfter: null })), curve: CURVE.map(([t, actual]) => [t, actual, null]),
  bonuses: [bonus(9)], lanes: { actual: LANES, rule: null },
})

function model(source: ReplayRun, width = 1000, zoom = 1): TimelineModel {
  const built = timelineModel(source, width, zoom)
  if (!built) throw new Error('这个宽度应该画得出来')
  return built
}

/** 一秒一像素。 */
const SECONDS = (t: number) => t
const BAND = { base: 100, half: 30 }

function box(mark: BossMark): [number, number, number, number] {
  return [mark.x, mark.y, mark.width, mark.height]
}

describe('横轴', () => {
  it('画到这一场结束', () => {
    expect(timelineLength(run())).toBe(600)
  })

  it('时长盖不住的也画得下：曲线、大怪的判定、钥匙、倍率段、规则停的时刻', () => {
    expect(timelineLength(run({ curve: [[0, 0, null], [640, 5, null]] }))).toBe(640)
    expect(timelineLength(run({ bosses: [boss(1, { tLast: 700, tDecided: 730 })] }))).toBe(730)
    expect(timelineLength(run({ bosses: [boss(1, { tLast: 760, tDecided: 730 })] }))).toBe(760)
    expect(timelineLength(run({ bonuses: [bonus(1, { t: 801 })] }))).toBe(801)
    expect(timelineLength(run({ lanes: { actual: [[0, 900, 1000, 4]], rule: [[0, 950, 1000, 4]] } }))).toBe(950)
    expect(timelineLength(run({ stopped: { t: 1000, why: 'gain', ruleId: null, bossId: null } }))).toBe(1000)
  })

  it('刚开始、还没有时长的一场至少画 1 秒', () => {
    expect(timelineLength(run({ session: { ...run().session, durationS: 0 } }))).toBe(1)
  })

  it('秒数按比例换成像素', () => {
    const x = timeScale(600, 300)
    expect(x(0)).toBe(0)
    expect(x(150)).toBe(75)
    expect(x(600)).toBe(300)
  })

  it('开始之前的（开局就在场的大怪）和结束以后的夹在两头', () => {
    const x = timeScale(600, 300)
    expect(x(-12.5)).toBe(0)
    expect(x(9999)).toBe(300)
    // 时长是 0 也不会除出怪数
    expect(timeScale(0, 300)(0)).toBe(0)
  })
})

describe('布局', () => {
  const full = { width: 1000, zoom: 1, left: 60, right: 100, curve: true, bosses: true, rows: 3 }

  it('从上到下：盈亏、每只大怪、倍率、横轴，中间留着写标题的空', () => {
    const layout = timelineLayout(full)
    expect(layout.gain).toEqual({ top: 20, bottom: 20 + GAIN_HEIGHT })
    expect(layout.boss).toEqual({ top: 222, bottom: 222 + BOSS_HEIGHT, base: 250, half: 26 })
    expect(layout.stake).toEqual({ top: 304, bottom: 304 + 3 * LANE })
    expect(layout.axisY).toBe(350)
    expect(layout.height).toBe(392)
  })

  it('没读到余额、没有大怪时那一块缩成一条，没有倍率就没有那几行', () => {
    const layout = timelineLayout({ ...full, curve: false, bosses: false, rows: 0 })
    expect(layout.gain).toEqual({ top: 20, bottom: 46 })
    expect(layout.boss).toEqual({ top: 72, bottom: 88, base: 80, half: 6 })
    expect(layout.stake).toBeNull()
    expect(layout.axisY).toBe(92)
    expect(layout.height).toBe(134)
  })

  it('图的宽是容器的几倍，左边的轴和右边的字在里面', () => {
    expect(timelineLayout(full)).toMatchObject({ total: 1000, left: 60, right: 100, plotWidth: 840 })
    expect(timelineLayout({ ...full, zoom: 4 })).toMatchObject({ total: 4000, plotWidth: 3840 })
    expect(timelineLayout({ ...full, width: 723.6, zoom: 2 }).total).toBe(1447)
  })

  it('放大倍数不像话的当 1，太大的封顶', () => {
    for (const zoom of [0, -2, 0.5, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(timelineLayout({ ...full, zoom }).total).toBe(1000)
    }
    expect(timelineLayout({ ...full, zoom: 1000 }).total).toBe(32_000)
  })

  it('容器比两边的字还窄时绘图区也不会是负的', () => {
    expect(timelineLayout({ ...full, width: 120 }).plotWidth).toBe(1)
  })
})

describe('盈亏的两条线', () => {
  const x = (t: number) => t * 2
  const y = (value: number) => 100 - value

  it('纵轴盖住实际和规则下的最低最高', () => {
    expect(curveExtent(CURVE)).toEqual({ low: -3_000_000, high: 0 })
    expect(curveExtent([[0, -5, 9], [1, 3, -8]])).toEqual({ low: -8, high: 9 })
    // 规则下没有数的点不算
    expect(curveExtent([[0, -5, null], [1, 3, null]])).toEqual({ low: -5, high: 3 })
    expect(curveExtent([])).toBeNull()
  })

  it('实际的线是阶梯：每个点的数保持到下一个点，最后一个保持到这一场结束', () => {
    const curve: ReplayCurvePoint[] = [[1, 0, null], [5, -10, null], [9, 20, null], [12, 30, null]]
    expect(curvePaths(curve, x, y, 20).actual).toBe('M2.0,100.0H10.0V110.0H18.0V80.0H24.0V70.0H40.0')
  })

  it('数没变的点不单写一笔', () => {
    const curve: ReplayCurvePoint[] = [[1, 0, null], [5, -10, null], [8, -10, null], [9, 20, null]]
    expect(curvePaths(curve, x, y, 9).actual).toBe('M2.0,100.0H10.0V110.0H18.0V80.0')
    // 一直没变：一条横线
    expect(curvePaths([[1, 0, null], [5, 0, null], [8, 0, null]], x, y, 10).actual).toBe('M2.0,100.0H20.0')
  })

  it('同一时刻的两个点直着跳过去', () => {
    expect(curvePaths([[0, 0, null], [0, 5, null]], x, y, 10).actual).toBe('M0.0,100.0V95.0H20.0')
  })

  it('规则下的线在没有数的地方结束，不往后延', () => {
    const curve: ReplayCurvePoint[] = [[1, 0, 0], [5, -10, -5], [8, -10, -5], [9, 20, null], [12, 30, null]]
    const paths = curvePaths(curve, x, y, 20)
    expect(paths.rule).toBe('M2.0,100.0H10.0V105.0H16.0')
    expect(paths.actual).toBe('M2.0,100.0H10.0V110.0H18.0V80.0H24.0V70.0H40.0')
  })

  it('规则没停时规则下的线也保持到这一场结束', () => {
    expect(curvePaths([[1, 0, 0], [5, -10, -5]], x, y, 20).rule).toBe('M2.0,100.0H10.0V105.0H40.0')
  })

  it('没有方案（规则下一个数都没有）就没有那条线；断过又有数的重新起笔', () => {
    expect(curvePaths([[1, 0, null], [5, -10, null]], x, y, 20).rule).toBe('')
    expect(curvePaths([[0, 0, 1], [2, 0, null], [4, 0, 3], [6, 0, 3]], x, y, 10).rule).toBe('M0.0,99.0M8.0,97.0H20.0')
    expect(curvePaths([], x, y, 20)).toEqual({ actual: '', rule: '' })
  })

  it('两条线各停在哪儿', () => {
    const stopped: ReplayCurvePoint[] = [[1, 0, 0], [5, -10, -5], [8, -10, -5], [9, 20, null], [12, 30, null]]
    expect(curveEnds(stopped, 20)).toEqual({ actual: { t: 20, value: 30 }, rule: { t: 8, value: -5 } })
    expect(curveEnds([[1, 0, 0], [5, -10, -5]], 20)).toEqual({ actual: { t: 20, value: -10 }, rule: { t: 20, value: -5 } })
    expect(curveEnds([[1, 0, null], [5, -10, null]], 20)).toEqual({ actual: { t: 20, value: -10 }, rule: null })
    expect(curveEnds([], 20)).toEqual({ actual: null, rule: null })
    // 最后一个点比说的结束时刻还晚：以点为准
    expect(curveEnds([[1, 0, 2], [25, 7, 3]], 20)).toEqual({ actual: { t: 25, value: 7 }, rule: { t: 25, value: 3 } })
  })

  it('取某一刻的盈亏：那时或之前最近的点', () => {
    expect(curveAt(CURVE, 60)).toEqual([60, -1_000_000, -500_000])
    expect(curveAt(CURVE, 299.9)).toEqual([60, -1_000_000, -500_000])
    expect(curveAt(CURVE, 300)).toEqual([300, -3_000_000, -1_200_000])
    expect(curveAt(CURVE, 99_999)).toEqual([590, -2_000_000, -800_000])
  })

  it('比第一个点还早（还没读到余额）、或者没有点时没有读数', () => {
    expect(curveAt(CURVE, 9.9)).toBeNull()
    expect(curveAt([], 5)).toBeNull()
  })

  it('同一时刻有两个点时取后一个（规则停的那一刻加的点）', () => {
    expect(curveAt([[1, 0, 0], [5, -3, -1], [5, -3, -9], [8, 2, null]], 5)).toEqual([5, -3, -9])
  })

  it('线末端的两行字隔得开就各待各的', () => {
    expect(spreadLabels([50, 100], 15, 0, 200)).toEqual([50, 100])
    expect(spreadLabels([], 15, 0, 200)).toEqual([])
    expect(spreadLabels([70], 15, 0, 200)).toEqual([70])
  })

  it('挤在一起时上下各让一半，顺序不变', () => {
    expect(spreadLabels([100, 104], 15, 0, 200)).toEqual([94.5, 109.5])
    expect(spreadLabels([104, 100], 15, 0, 200)).toEqual([109.5, 94.5])
    expect(spreadLabels([10, 12, 14], 10, 0, 100)).toEqual([2, 12, 22])
  })

  it('两条线停在同一个数上时前面的（实际）在上', () => {
    expect(spreadLabels([100, 100], 15, 0, 200)).toEqual([92.5, 107.5])
  })

  it('错开以后不出上下沿', () => {
    expect(spreadLabels([198, 199], 15, 0, 200)).toEqual([185, 200])
    expect(spreadLabels([1, 2], 15, 4, 200)).toEqual([4, 19])
    // 实在排不开：从上沿排起
    expect(spreadLabels([5, 5, 5], 10, 0, 15)).toEqual([0, 10, 20])
  })
})

describe('每只大怪的矩形', () => {
  const three = [
    boss(1),
    boss(2, { tFirst: 100, tLast: 101, tDecided: 103, net: 282, result: 'killed' }),
    boss(3, { tFirst: 200, tLast: 230, tDecided: 231, net: 0, result: 'uncertain' }),
  ]

  it('后端没排好时按第一下点击的先后排，排好的原样给回去', () => {
    expect(orderBosses(three)).toBe(three)
    const mixed = [three[2], three[0], three[1]]
    expect(orderBosses(mixed).map(entry => entry.id)).toEqual([1, 2, 3])
    expect(mixed.map(entry => entry.id)).toEqual([3, 1, 2])
    // 同时开打的按 id
    expect(orderBosses([boss(9), boss(4)]).map(entry => entry.id)).toEqual([4, 9])
    expect(orderBosses([])).toEqual([])
  })

  it('横向从第一下点击到最后一下', () => {
    const [first] = bossMarks(three, SECONDS, BAND)
    expect([first.x, first.width]).toEqual([10, 40])
  })

  it('点得再短也有 3 像素宽', () => {
    const marks = bossMarks(three, SECONDS, BAND)
    expect([marks[1].x, marks[1].width]).toEqual([100, BOSS_MIN_WIDTH])
    expect(bossMarks([boss(1, { tFirst: 7, tLast: 7 })], SECONDS, BAND)[0].width).toBe(BOSS_MIN_WIDTH)
  })

  it('向上是赚，向下是亏，高度按盈亏（次）的大小：最大的占满半个带高', () => {
    const marks = bossMarks(three, SECONDS, BAND)
    // 亏 141 次：从基线往下，282 次的一半高
    expect(box(marks[0])).toEqual([10, 100, 40, 15])
    // 赚 282 次，这一场里最大：从基线往上顶满
    expect(box(marks[1])).toEqual([100, 70, 3, 30])
    expect(marks.map(mark => mark.result)).toEqual(['escaped', 'killed', 'uncertain'])
    expect(marks.map(mark => mark.id)).toEqual([1, 2, 3])
  })

  it('不赚不亏的是压在基线上的一道，再小的盈亏也有 2 像素高', () => {
    const marks = bossMarks(three, SECONDS, BAND)
    expect(box(marks[2])).toEqual([200, 99, 30, BOSS_MIN_HEIGHT])
    const tiny = bossMarks([boss(1, { net: 1000 }), boss(2, { tFirst: 100, tLast: 130, net: -1 })], SECONDS, BAND)
    expect([tiny[1].y, tiny[1].height]).toEqual([100, BOSS_MIN_HEIGHT])
  })

  it('只有一只时它占满半个带高；全都不赚不亏时都是一道', () => {
    expect(box(bossMarks([boss(1)], SECONDS, BAND)[0])).toEqual([10, 100, 40, 30])
    expect(box(bossMarks([boss(1, { net: 12 })], SECONDS, BAND)[0])).toEqual([10, 70, 40, 30])
    expect(box(bossMarks([boss(1, { net: 0 })], SECONDS, BAND)[0])).toEqual([10, 99, 40, 2])
    expect(bossMarks([], SECONDS, BAND)).toEqual([])
  })

  it('最大的盈亏是多少', () => {
    expect(netPeak(three)).toBe(282)
    expect(netPeak([boss(1, { net: -300 }), boss(2, { net: 120 })])).toBe(300)
    expect(netPeak([])).toBe(0)
  })

  it('相邻两只之间留 2 像素的缝：前一只的右沿让出来', () => {
    const marks = bossMarks([boss(1), boss(2, { tFirst: 51, tLast: 80 })], SECONDS, BAND)
    expect([marks[0].x, marks[0].width]).toEqual([10, 39])
    expect([marks[1].x, marks[1].width]).toEqual([51, 29])
  })

  it('挤得留不出 2 像素就留 1 像素，再挤也保住 3 像素', () => {
    const tight = bossMarks([boss(1), boss(2, { tFirst: 14.5, tLast: 80 })], SECONDS, BAND)
    expect([tight[0].x, tight[0].width]).toEqual([10, 3.5])
    const tighter = bossMarks([boss(1), boss(2, { tFirst: 13.5, tLast: 80 })], SECONDS, BAND)
    expect([tighter[0].x, tighter[0].width]).toEqual([10, BOSS_MIN_WIDTH])
    // 前一只保住了 3 像素，后一只往后让半个像素：缝还是 1 像素
    expect([tighter[1].x, tighter[1].width]).toEqual([14, 66])
  })

  it('两只同时在场时先开打的那只画成最窄的一条，后一只接在它后面', () => {
    // 库里相邻两只最近只隔 0.08 秒：放大多少倍这两只都分不开
    const marks = bossMarks([boss(1, { tLast: 60 }), boss(2, { tFirst: 10.08, tLast: 60 })], SECONDS, BAND)
    expect([marks[0].x, marks[0].width]).toEqual([10, BOSS_MIN_WIDTH])
    // 后一只不从它开打的那个像素起（那样会把前一只整个盖住）：从前一只后面 1 像素处起，右沿还是它的最后一下
    expect([marks[1].x, marks[1].width]).toEqual([14, 46])
  })

  it('三只同时在场时一只接一只', () => {
    const marks = bossMarks([
      boss(1, { tLast: 60 }), boss(2, { tFirst: 10.05, tLast: 60 }), boss(3, { tFirst: 10.1, tLast: 60 }),
    ], SECONDS, BAND)
    expect(marks.map(mark => [mark.x, mark.width])).toEqual([[10, 3], [14, 3], [18, 42]])
  })

  it('后一只自己也只有最窄的那点宽、匀不出地方时才压着前一只', () => {
    // 后一只点到第 12 秒就完了：往后挪就出了它被点的那段时间
    const marks = bossMarks([boss(1, { tLast: 60 }), boss(2, { tFirst: 10.08, tLast: 12 })], SECONDS, BAND)
    expect([marks[0].x, marks[0].width]).toEqual([10, BOSS_MIN_WIDTH])
    expect([marks[1].x, marks[1].width]).toEqual([10.1, BOSS_MIN_WIDTH])
    // 压着的时候也不排到前一只的左边：指针是从左到右找的
    const packed = bossMarks(Array.from({ length: 40 }, (_, index) => boss(index, { tFirst: 10 + index * 0.4, tLast: 11 + index * 0.4 })), SECONDS, BAND)
    for (let index = 1; index < packed.length; index += 1) {
      expect(packed[index].x).toBeGreaterThanOrEqual(packed[index - 1].x)
      expect(packed[index].width).toBeGreaterThanOrEqual(BOSS_MIN_WIDTH)
    }
  })

  it('前一只点得久、后一只在它中间开打：前一只让到后一只之前，后一只不动', () => {
    const marks = bossMarks([boss(1, { tLast: 60 }), boss(2, { tFirst: 40, tLast: 50 })], SECONDS, BAND)
    expect(marks.map(mark => [mark.x, mark.width])).toEqual([[10, 28], [40, 10]])
  })

  it('出现的时刻是负的（开局就在场）不影响：矩形从第一下点击起', () => {
    const [mark] = bossMarks([boss(1, { tAppear: -12.4, tFirst: 3, tLast: 30 })], timeScale(600, 600), BAND)
    expect([mark.x, mark.width]).toEqual([3, 27])
    // 连第一下都记成了负的也夹在 0 上，照样看得见
    const [early] = bossMarks([boss(1, { tAppear: -9, tFirst: -2, tLast: -1 })], timeScale(600, 600), BAND)
    expect([early.x, early.width]).toEqual([0, BOSS_MIN_WIDTH])
  })

  it('触发了规则的在基线的另一侧画一个小圆点，不压着矩形', () => {
    const marks = bossMarks([
      boss(1, { fired: ['r1'] }), boss(2, { tFirst: 100, tLast: 130, net: 282, fired: ['r1', 'r2'] }),
      boss(3, { tFirst: 200, tLast: 230, net: 0, fired: ['r1'] }), boss(4, { tFirst: 300, tLast: 330 }),
    ], SECONDS, BAND)
    // 亏的矩形在基线下面，圆点在上面；赚的反过来
    expect(marks[0].dot).toEqual({ cx: 30, cy: 95.5 })
    expect(marks[1].dot).toEqual({ cx: 115, cy: 104.5 })
    expect(marks[2].dot).toEqual({ cx: 215, cy: 95.5 })
    expect(marks[3].dot).toBeNull()
  })
})

describe('指针指着哪只大怪', () => {
  const marks = bossMarks([
    boss(1), boss(2, { tFirst: 100, tLast: 101, net: 282 }), boss(3, { tFirst: 200, tLast: 230, net: 0 }),
  ], SECONDS, BAND)

  it('指针在矩形上', () => {
    expect(markIndexAt(marks, 30)).toBe(0)
    expect(markIndexAt(marks, 10)).toBe(0)
    expect(markIndexAt(marks, 50)).toBe(0)
    expect(markIndexAt(marks, 101)).toBe(1)
    expect(markIndexAt(marks, 75)).toBe(-1)
    expect(markIndexAt([], 75, 3)).toBe(-1)
  })

  it('离矩形不到几像素也算：3 像素宽的不用瞄得那么准', () => {
    expect(markIndexAt(marks, 105, 3)).toBe(1)
    expect(markIndexAt(marks, 98, 3)).toBe(1)
    expect(markIndexAt(marks, 107, 3)).toBe(-1)
    expect(markIndexAt(marks, 105)).toBe(-1)
  })

  it('两个矩形都盖着时取画在上面的后一个；都只是挨着时取近的', () => {
    // 后一只匀不出地方（它自己也只有最窄的那点宽）时才压着前一只：10–13 和 11–14
    const stacked = bossMarks([boss(1, { tLast: 60 }), boss(2, { tFirst: 11, tLast: 12 })], SECONDS, BAND)
    expect(stacked.map(mark => [mark.x, mark.width])).toEqual([[10, 3], [11, 3]])
    expect(markIndexAt(stacked, 12)).toBe(1)
    expect(markIndexAt(stacked, 10.5)).toBe(0)
    const apart = bossMarks([boss(1, { tLast: 11 }), boss(2, { tFirst: 20, tLast: 21 })], SECONDS, BAND)
    expect(markIndexAt(apart, 16, 5)).toBe(0)
    expect(markIndexAt(apart, 17, 5)).toBe(1)
  })

  const bosses = [
    boss(1), boss(2, { tFirst: 100, tLast: 101, tDecided: 130 }), boss(3, { tFirst: 200, tLast: 230, tDecided: 231 }),
  ]

  it('按时间找：从第一下点击到最后一下或判定（取晚的那个）', () => {
    expect(bossAt(bosses, 30)?.id).toBe(1)
    expect(bossAt(bosses, 10)?.id).toBe(1)
    expect(bossAt(bosses, 51)?.id).toBe(1)
    expect(bossAt(bosses, 53)).toBeNull()
    // 最后一下以后等了 29 秒才判定
    expect(bossAt(bosses, 120)?.id).toBe(2)
    expect(bossAt(bosses, 9.9)).toBeNull()
    expect(bossAt(bosses, 9999)).toBeNull()
    expect(bossAt([], 30)).toBeNull()
  })

  it('两头可以放宽几秒', () => {
    expect(bossAt(bosses, 60, 10)?.id).toBe(1)
    expect(bossAt(bosses, 95, 10)?.id).toBe(2)
    expect(bossAt(bosses, 70, 10)).toBeNull()
  })

  it('同时有两只时取中点离得近的', () => {
    const both = [boss(1, { tLast: 60, tDecided: 62 }), boss(2, { tFirst: 40, tLast: 50, tDecided: 52 })]
    expect(bossAt(both, 45)?.id).toBe(2)
    expect(bossAt(both, 20)?.id).toBe(1)
    // 后一只已经判定了，前一只还在
    expect(bossAt(both, 55)?.id).toBe(1)
  })

  it('方向键：上一只、下一只，到头停住', () => {
    expect(stepBoss(bosses, 1, 1)).toBe(2)
    expect(stepBoss(bosses, 2, -1)).toBe(1)
    expect(stepBoss(bosses, 3, 1)).toBe(3)
    expect(stepBoss(bosses, 1, -1)).toBe(1)
  })

  it('没选中时往后是第一只，往前是最后一只；选中的不在这一场里也一样', () => {
    expect(stepBoss(bosses, null, 1)).toBe(1)
    expect(stepBoss(bosses, null, -1)).toBe(3)
    expect(stepBoss(bosses, 99, 1)).toBe(1)
    expect(stepBoss(bosses, 99, -1)).toBe(3)
  })

  it('只有一只就一直是它，一只都没有就没得选', () => {
    expect(stepBoss([boss(7)], null, 1)).toBe(7)
    expect(stepBoss([boss(7)], 7, 1)).toBe(7)
    expect(stepBoss([boss(7)], 7, -1)).toBe(7)
    expect(stepBoss([], null, 1)).toBeNull()
    expect(stepBoss([], 5, -1)).toBeNull()
  })
})

describe('钥匙和小图形', () => {
  it('钥匙按出现的先后', () => {
    const sorted = [bonus(1, { t: 5 }), bonus(2, { t: 9 })]
    expect(orderBonuses(sorted)).toBe(sorted)
    expect(orderBonuses([bonus(2, { t: 9 }), bonus(1, { t: 5 })]).map(entry => entry.id)).toEqual([1, 2])
  })

  it('指针挨着哪把钥匙：几像素以内最近的', () => {
    expect(nearestIndex([10, 50, 60], 14, 6)).toBe(0)
    expect(nearestIndex([10, 50, 60], 56, 6)).toBe(2)
    expect(nearestIndex([10, 50, 60], 54, 6)).toBe(1)
    expect(nearestIndex([10, 50, 60], 30, 6)).toBe(-1)
    expect(nearestIndex([], 30, 6)).toBe(-1)
  })

  it('菱形、圆点、矩形各拼成一条路径', () => {
    expect(diamondsPath([{ cx: 10, cy: 20 }], 4.5)).toBe('M10,15.5l4.5,4.5l-4.5,4.5l-4.5,-4.5Z')
    expect(dotsPath([{ cx: 10, cy: 20 }], 2)).toBe('M8,20a2,2 0 1,0 4,0a2,2 0 1,0 -4,0Z')
    expect(boxesPath([{ x: 1, y: 2, width: 3, height: 4 }, { x: 10.26, y: 2, width: 1, height: 4 }]))
      .toBe('M1,2h3v4h-3ZM10.3,2h1v4h-1Z')
    expect(diamondsPath([], 4.5)).toBe('')
    expect(dotsPath([], 2)).toBe('')
    expect(boxesPath([])).toBe('')
  })
})

describe('倍率的行和段', () => {
  it('行是实际和规则下用过的档合起来，从低到高', () => {
    expect(stakeRows({ actual: LANES, rule: RULE_LANES })).toEqual([1000, 50_000, 100_000])
    expect(stakeRows({ actual: LANES, rule: null })).toEqual([1000, 100_000])
    expect(stakeRows({ actual: [], rule: null })).toEqual([])
  })

  it('最高的一档在最上面', () => {
    expect(laneTop(2, 3, 372)).toBe(374)
    expect(laneTop(1, 3, 372)).toBe(374 + LANE)
    expect(laneTop(0, 3, 372)).toBe(374 + 2 * LANE)
  })

  it('每段画在它那一档的那一行里，从第一下到最后一下', () => {
    expect(laneBoxes(LANES, [1000, 100_000], SECONDS, 100, 'whole')).toEqual([
      { x: 10, y: 102, width: 40, height: LANE_BAR },
      { x: 100, y: 102, width: 30, height: LANE_BAR },
      { x: 400, y: 102 + LANE, width: 20, height: LANE_BAR },
    ])
  })

  it('有方案时一行分两半：上半实际，下半规则下', () => {
    const stakes = [1000, 50_000, 100_000]
    expect(laneBoxes(LANES, stakes, SECONDS, 100, 'upper')[0]).toEqual({ x: 10, y: 102, width: 40, height: LANE_HALF })
    // 规则下的第一段用的是 50,000：中间那一行的下半
    expect(laneBoxes(RULE_LANES, stakes, SECONDS, 100, 'lower')[0])
      .toEqual({ x: 10, y: 102 + LANE + LANE_BAR - LANE_HALF, width: 40, height: LANE_HALF })
  })

  it('再短的一段也有 1 像素宽', () => {
    expect(laneBoxes([[40, 40.2, 1000, 1]], [1000], SECONDS, 100, 'whole')).toEqual([{ x: 40, y: 102, width: 1, height: LANE_BAR }])
  })

  it('同一行里像素上连着的几段并成一个，隔开的不并', () => {
    expect(laneBoxes([[10, 30, 1000, 9], [30, 60, 1000, 5]], [1000], SECONDS, 100, 'whole'))
      .toEqual([{ x: 10, y: 102, width: 50, height: LANE_BAR }])
    expect(laneBoxes([[10, 30, 1000, 9], [31, 60, 1000, 5]], [1000], SECONDS, 100, 'whole')).toHaveLength(2)
    // 缩得很小时一串短段挤成一条
    const dense: ReplayLane[] = Array.from({ length: 50 }, (_, index) => [index * 2, index * 2 + 1, 1000, 3])
    expect(laneBoxes(dense, [1000], timeScale(100, 20), 100, 'whole')).toHaveLength(1)
    // 中间换过档再换回来：两行各一截，不会并过头
    expect(laneBoxes([[0, 10, 1000, 3], [10, 20, 100_000, 3], [20, 30, 1000, 3]], [1000, 100_000], SECONDS, 100, 'whole'))
      .toHaveLength(3)
  })

  it('没排好的先按时间排；档不在行里的不画', () => {
    const boxes = laneBoxes([[30.5, 60, 1000, 5], [10, 30, 1000, 9]], [1000], SECONDS, 100, 'whole')
    expect(boxes.map(entry => entry.x)).toEqual([10, 30.5])
    expect(laneBoxes([[10, 30, 777, 9]], [1000], SECONDS, 100, 'whole')).toEqual([])
  })
})

describe('整张图', () => {
  it('容器的宽还没量到时先不画', () => {
    expect(timelineModel(RULED, 0, 1)).toBeNull()
    expect(timelineModel(RULED, Number.NaN, 1)).toBeNull()
  })

  it('左边的轴放得下最宽的刻度，右边放得下线末端的字，剩下的是绘图区', () => {
    const { layout } = model(RULED)
    // 最宽的刻度是「100,000」（7 个字符 × 6.6 像素），线末端最宽的是「规则下 −80万」
    expect(layout.left).toBe(57)
    expect(layout.right).toBe(104)
    expect(layout.total).toBe(1000)
    expect(layout.plotWidth).toBe(1000 - 57 - 104)
    expect(model(RULED).length).toBe(600)
  })

  it('盈亏的纵轴带着 0，0 那一格写「本金」', () => {
    const { gain } = model(RULED)
    expect(gain?.ticks.map(tick => tick.label)).toEqual(['−300万', '−200万', '−100万', ZERO_LABEL])
    expect(gain?.ticks.map(tick => tick.base)).toEqual([false, false, false, true])
    // 本金在最上面（这一场一直在亏），最低的一格在这一块的下沿
    expect(gain?.ticks.at(-1)?.y).toBe(20)
    expect(gain?.ticks[0].y).toBe(20 + GAIN_HEIGHT)
    expect(gain?.y(-1_500_000)).toBe(20 + GAIN_HEIGHT / 2)
  })

  it('有方案：两条线，线的末端各标名字和数', () => {
    const built = model(RULED)
    expect(built.ruled).toBe(true)
    expect(built.gain?.actual.startsWith('M')).toBe(true)
    expect(built.gain?.rule.startsWith('M')).toBe(true)
    expect(built.gain?.ends.map(end => end.text)).toEqual(['实际 −200万', '规则下 −80万'])
    expect(built.gain?.ends.map(end => end.color)).toEqual(['#257de0', '#f47230'])
    // 两条线都画到这一场结束：圆点在绘图区的右沿
    expect(built.gain?.ends.map(end => end.x)).toEqual([built.layout.plotWidth, built.layout.plotWidth])
    expect(built.settled).toBe(-800_000)
  })

  it('没有方案：只有实际的线和它的字，倍率整行画实际', () => {
    const built = model(PLAIN)
    expect(built.ruled).toBe(false)
    expect(built.gain?.rule).toBe('')
    expect(built.gain?.ends.map(end => end.text)).toEqual(['实际 −200万'])
    expect(built.settled).toBeNull()
    expect(built.laneRule).toBe('')
    expect(built.rows.map(row => row.label)).toEqual(['100,000', '1,000'])
    expect(built.firedPath).toBe('')
    expect(built.stop).toBeNull()
    // 整行的高
    expect(built.laneActual).toContain(`v${LANE_BAR}`)
  })

  it('两条线停得很近时两行字上下错开，各自还在这一块里', () => {
    const close = run({
      ...RULED, curve: [[10, 0, 0], [590, -2_000_000, -1_990_000]],
    })
    const ends = model(close).gain?.ends ?? []
    expect(ends).toHaveLength(2)
    expect(Math.abs(ends[0].y - ends[1].y)).toBeLessThan(15)
    // 规则下的线（−199万）停在实际的线（−200万）上面一点：字也是规则下的在上，和线的上下一致
    expect(ends[1].y).toBeLessThan(ends[0].y)
    expect(ends[0].labelY - ends[1].labelY).toBeGreaterThanOrEqual(15)
    for (const end of ends) {
      expect(end.labelY).toBeGreaterThanOrEqual(20)
      expect(end.labelY).toBeLessThanOrEqual(20 + GAIN_HEIGHT)
    }
    // 隔得开的不动
    const apart = model(RULED).gain?.ends ?? []
    expect(apart.map(end => end.labelY)).toEqual(apart.map(end => end.y))
  })

  it('每只大怪一个矩形，纵轴标着最大的盈亏（次）', () => {
    const built = model(RULED)
    expect(built.marks.map(mark => mark.id)).toEqual([1, 2, 3])
    expect(built.index.get(3)).toBe(2)
    expect(built.bossTicks).toEqual([
      { y: 224, label: '+282', base: false }, { y: 250, label: '0', base: true }, { y: 276, label: '−282', base: false },
    ])
    // 只有第一只触发了规则；一把钥匙画在基线上
    expect(built.firedPath.match(/M/g)).toHaveLength(1)
    expect(built.keysPath.match(/M/g)).toHaveLength(1)
    expect(built.keyXs).toEqual([Math.round(built.x(120) * 10) / 10])
  })

  it('触发了规则的圆点挤得画不开时一个都不画，放大以后再画', () => {
    // 100 只，6 秒一只，每只都触发了规则
    const crowd = Array.from({ length: 100 }, (_, index) => boss(index + 1, {
      tAppear: index * 6, tFirst: index * 6 + 1, tLast: index * 6 + 4, tDecided: index * 6 + 5, fired: ['r1'],
    }))
    const source = run({ ...RULED, bosses: crowd })
    const tight = model(source)
    expect(firedCrowded(100, tight.layout.plotWidth)).toBe(true)
    expect(tight.firedHidden).toBe(true)
    expect(tight.firedPath).toBe('')
    // 矩形照画，一只不少
    expect(tight.marks).toHaveLength(100)
    const wide = model(source, 1000, 2)
    expect(wide.firedHidden).toBe(false)
    expect(wide.firedPath.match(/M/g)).toHaveLength(100)
    // 三只里只有一只触发了规则：画得开
    expect(model(RULED).firedHidden).toBe(false)
    // 没有方案：没有圆点，也谈不上挤
    expect(model(PLAIN).firedHidden).toBe(false)
  })

  it('圆点平均每个不到 9 像素的地方就算挤', () => {
    expect(FIRED_ROOM).toBe(9)
    expect(firedCrowded(100, 900)).toBe(false)
    expect(firedCrowded(100, 899)).toBe(true)
    expect(firedCrowded(0, 0)).toBe(false)
  })

  it('倍率的行从高到低排，有方案时实际、规则下各一份', () => {
    const built = model(RULED)
    expect(built.rows.map(row => row.label)).toEqual(['100,000', '50,000', '1,000'])
    expect(built.rows.map(row => row.y)).toEqual([306, 306 + LANE, 306 + 2 * LANE])
    expect(built.laneActual).toContain(`v${LANE_HALF}`)
    expect(built.laneRule).toContain(`v${LANE_HALF}`)
    expect(built.laneActual).not.toBe(built.laneRule)
  })

  it('横轴：十分钟的一场按分钟标，最左的刻度往里让', () => {
    const built = model(RULED)
    expect(built.caption).toBe('开始后（分钟）')
    expect(built.ticks.map(tick => tick.label)).toEqual(['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10'])
    expect(built.ticks[0].x).toBe(0)
    expect(built.ticks[0].labelX).toBeGreaterThan(0)
    expect(built.ticks.at(-1)?.x).toBe(built.layout.plotWidth)
    // 不到两分钟的按秒
    expect(model(run({ session: { ...run().session, durationS: 90 } })).caption).toBe('开始后（秒）')
  })

  it('规则提前停了：竖线在停的时刻，规则下的线到那儿为止', () => {
    const stopped = run({
      ...RULED,
      curve: [[10, 0, 0], [60, -1_000_000, -500_000], [300, -3_000_000, -1_200_000], [450, -2_500_000, null], [590, -2_000_000, null]],
      stopped: { t: 300, why: 'rule', ruleId: 'r1', bossId: 2 },
    })
    const built = model(stopped)
    expect(built.stop).toEqual({ x: Math.round(built.x(300) * 10) / 10, left: false })
    expect(built.settled).toBe(-1_200_000)
    const [actual, rule] = built.gain?.ends ?? []
    expect(actual.x).toBe(built.layout.plotWidth)
    expect(rule.x).toBe(built.stop?.x)
    expect(rule.text).toBe('规则下 −120万')
    expect(STOP_TEXT).toBe('规则在这里停')
  })

  it('停在最后面时「规则在这里停」写到线的左边，不出图', () => {
    const late = run({ ...RULED, stopped: { t: 599, why: 'loss', ruleId: null, bossId: null } })
    expect(model(late, 300).stop?.left).toBe(true)
    const early = run({ ...RULED, stopped: { t: 2, why: 'broke', ruleId: null, bossId: null } })
    expect(model(early, 300).stop?.left).toBe(false)
    // 以绘图区的右沿为界，不是整张图的：再往右那一栏是留给线末端那两行字的。1000 宽时绘图区 839，
    // 第 560 秒在 783，「规则在这里停」要 82：过了右沿，写到左边
    const wide = model(run({ ...RULED, stopped: { t: 560, why: 'loss', ruleId: null, bossId: null } }))
    const stopX = Math.round(wide.x(560) * 10) / 10
    expect(wide.stop).toEqual({ x: stopX, left: true })
    expect(stopX + 82).toBeGreaterThan(wide.layout.plotWidth)
    expect(stopX + 82).toBeLessThan(wide.layout.plotWidth + wide.layout.right)
    // 没读到余额（右边没有那两行字）时也一样
    expect(model(run({ ...late, curve: [] }), 300).stop?.left).toBe(true)
    expect(model(run({ ...early, curve: [] }), 300).stop?.left).toBe(false)
  })

  it('没有方案的结果里就算带着停的时刻也不画那条线', () => {
    expect(model(run({ ...PLAIN, stopped: { t: 300, why: 'rule', ruleId: 'r1', bossId: 2 } })).stop).toBeNull()
  })

  it('没读到余额（曲线是空的）：盈亏那一块缩成一条，大怪和倍率照画', () => {
    const built = model(run({ ...RULED, curve: [] }))
    expect(built.gain).toBeNull()
    expect(built.settled).toBeNull()
    expect(built.layout.gain).toEqual({ top: 20, bottom: 46 })
    expect(built.layout.right).toBe(16)
    expect(built.marks).toHaveLength(3)
    expect(built.rows).toHaveLength(3)
  })

  it('一只大怪都没有：没有矩形、没有刻度、没有倍率的行，曲线和横轴照画', () => {
    const built = model(run({ curve: CURVE.map(([t, actual]) => [t, actual, null]) }))
    expect(built.marks).toEqual([])
    expect(built.bossTicks).toEqual([])
    expect(built.rows).toEqual([])
    expect(built.layout.stake).toBeNull()
    expect(built.laneActual).toBe('')
    expect(built.gain?.actual.startsWith('M')).toBe(true)
    expect(built.ticks.length).toBeGreaterThan(1)
    // 什么都没有的一场也画得出一根轴
    const empty = model(run())
    expect(empty.gain).toBeNull()
    expect(empty.layout.height).toBe(134)
    expect(empty.ticks.length).toBeGreaterThan(1)
  })

  it('只有一只大怪：它占满半个带高，纵轴标的就是它的盈亏', () => {
    const built = model(run({ bosses: [BOSSES[0]], lanes: { actual: [LANES[0]], rule: null } }))
    expect(built.marks).toHaveLength(1)
    expect(built.marks[0].height).toBe(BOSS_HEIGHT / 2 - 2)
    expect(built.bossTicks.map(tick => tick.label)).toEqual(['+141', '0', '−141'])
    expect(built.rows.map(row => row.label)).toEqual(['100,000'])
  })

  it('大怪都不赚不亏时纵轴只标 0', () => {
    const flat = [boss(1, { net: 0 }), boss(2, { tFirst: 100, tLast: 130, net: 0.2 })]
    const built = model(run({ bosses: flat, curve: CURVE.map(([t, actual]) => [t, actual, null]) }))
    expect(built.bossTicks).toEqual([{ y: 250, label: '0', base: true }])
    // 这一场没读到余额时盈亏那一块缩成一条，下面的基线跟着往上挪
    const bare = model(run({ bosses: flat }))
    expect(bare.layout.boss.base).toBe(100)
    expect(bare.bossTicks).toEqual([{ y: 100, label: '0', base: true }])
  })

  it('本金上下都到过：0 那一格在中间', () => {
    const built = model(run({ curve: [[0, 0, null], [100, 4_000_000, null], [300, -6_000_000, null]] }))
    const labels = built.gain?.ticks.map(tick => tick.label) ?? []
    expect(labels).toContain(ZERO_LABEL)
    expect(labels[0]).toBe('−600万')
    expect(labels.at(-1)).toBe('+400万')
  })

  it('余额一直没动的一场也画得出来', () => {
    const built = model(run({ curve: [[5, 0, null], [300, 0, null]] }))
    expect(built.gain?.ticks.map(tick => tick.label)).toEqual([ZERO_LABEL, '+1'])
    expect(built.gain?.ends.map(end => end.text)).toEqual(['实际 0'])
  })

  it('放大：图变宽，绘图区跟着变宽，刻度变密，左右两边的宽不变', () => {
    const one = model(RULED, 1000, 1)
    const eight = model(RULED, 1000, 8)
    expect(eight.layout.total).toBe(8000)
    expect(eight.layout.left).toBe(one.layout.left)
    expect(eight.layout.right).toBe(one.layout.right)
    expect(eight.layout.plotWidth).toBe(8000 - 57 - 104)
    expect(eight.layout.height).toBe(one.layout.height)
    expect(eight.marks[0].width).toBeGreaterThan(one.marks[0].width * 7)
    // 一分钟一格，放大以后还是一分钟一格（再细就是秒了），但字不再挤
    expect(eight.ticks.length).toBeGreaterThanOrEqual(one.ticks.length)
  })

  it('后端没排好的大怪和钥匙先排好', () => {
    const built = model(run({
      ...RULED, bosses: [BOSSES[2], BOSSES[0], BOSSES[1]], bonuses: [bonus(8, { t: 300 }), bonus(9, { t: 120 })],
    }))
    expect(built.bosses.map(entry => entry.id)).toEqual([1, 2, 3])
    expect(built.marks.map(mark => mark.id)).toEqual([1, 2, 3])
    expect(built.bonuses.map(entry => entry.id)).toEqual([9, 8])
    expect(built.keyXs[0]).toBeLessThan(built.keyXs[1])
  })
})

/** 最大的那种场次：332 只大怪（有的压着下一只），1200 个曲线点，实际和规则下各 332 段倍率。 */
function bigRun(): ReplayRun {
  const bosses: ReplayBoss[] = []
  const actual: ReplayLane[] = []
  const rule: ReplayLane[] = []
  const stakes = [10_000, 50_000, 100_000, 200_000]
  let t = 5
  for (let index = 0; index < 332; index += 1) {
    const span = 2 + ((index * 7) % 48)
    const killed = index % 4 !== 0
    const payout = killed ? 60 + ((index * 37) % 400) : null
    const paid = 20 + ((index * 13) % 180)
    bosses.push(boss(1000 + index, {
      tAppear: t - 2, tFirst: t, tLast: t + span, tDecided: t + span + 2, result: killed ? 'killed' : 'escaped',
      ours: killed, payout, paid, sent: paid + 5, net: (payout ?? 0) - paid,
      rule: { stake: stakes[index % 4], mixed: false, cost: paid * stakes[index % 4], reward: 0 },
      fired: index % 3 === 0 ? ['r1'] : [], stakeAfter: stakes[(index + 1) % 4],
    }))
    actual.push([t, t + span, 100_000, paid + 5])
    rule.push([t, t + span, stakes[index % 4], paid + 5])
    // 每三只里有一只还没点完，下一只就来了
    t += index % 3 === 0 ? span / 2 : span + 15
  }
  const curve: ReplayCurvePoint[] = []
  let gain = 0
  let ruled = 0
  for (let index = 0; index < 1200; index += 1) {
    gain += (((index * 7919) % 2001) - 1000) * 1000
    ruled += (((index * 104_729) % 2001) - 1000) * 500
    curve.push([(index * t) / 1200, gain, ruled])
  }
  return run({
    session: { ...run().session, durationS: t + 30 }, base: TOTALS, rule: TOTALS, diff: 0, bosses, curve,
    bonuses: Array.from({ length: 19 }, (_, index) => bonus(index, { t: 60 + index * (t / 20), ruleReward: 1 })),
    lanes: { actual, rule },
  })
}

describe('最大的场次', () => {
  const big = bigRun()

  it('332 只大怪、1200 个点都排得出来', () => {
    const built = model(big, 1000, 1)
    expect(built.marks).toHaveLength(332)
    expect(built.index.size).toBe(332)
    expect(built.keyXs).toHaveLength(19)
    expect(built.rows).toHaveLength(4)
    // 每只都有至少 3 像素宽、2 像素高，都在绘图区里（最后几只最多伸出最小的那点宽）
    for (const mark of built.marks) {
      expect(mark.width).toBeGreaterThanOrEqual(BOSS_MIN_WIDTH)
      expect(mark.height).toBeGreaterThanOrEqual(BOSS_MIN_HEIGHT)
      expect(mark.x).toBeGreaterThanOrEqual(0)
      expect(mark.x).toBeLessThanOrEqual(built.layout.plotWidth)
      expect(mark.y).toBeGreaterThanOrEqual(built.layout.boss.top)
      expect(mark.y + mark.height).toBeLessThanOrEqual(built.layout.boss.bottom)
    }
    // 矩形从左到右排着：指针按这个顺序找
    for (let index = 1; index < built.marks.length; index += 1) {
      expect(built.marks[index].x).toBeGreaterThanOrEqual(built.marks[index - 1].x)
    }
  })

  it('放大到 8 倍时相邻的矩形不再压着', () => {
    const built = model(big, 1000, 8)
    let overlapping = 0
    for (let index = 1; index < built.marks.length; index += 1) {
      const before = built.marks[index - 1]
      if (before.x + before.width > built.marks[index].x) overlapping += 1
    }
    expect(overlapping).toBe(0)
  })

  it('路径的长度和点数是一个量级：不会越画越多', () => {
    const built = model(big, 1000, 8)
    // 一个点最多一段「H…V…」
    expect(built.gain?.actual.length).toBeLessThan(1200 * 20)
    expect(built.gain?.rule.length).toBeLessThan(1200 * 20)
    // 缩到 1 倍时挤在一起的倍率段并成了一条一条的，比一段一个矩形少
    const small = model(big, 1000, 1)
    expect(small.laneActual.match(/M/g)?.length ?? 0).toBeLessThan(332)
  })

  it('排一遍、读一万次指针的读数都很快', () => {
    const started = performance.now()
    const built = model(big, 1000, 8)
    const building = performance.now() - started
    const reading = performance.now()
    let found = 0
    for (let px = 0; px < 10_000; px += 1) {
      const spot = spotAt(built, (px * built.layout.plotWidth) / 10_000)
      if (readingOf(big, PLAN, built.settled, spot).boss) found += 1
    }
    const pointing = performance.now() - reading
    expect(found).toBeGreaterThan(1000)
    // 实测排一遍几毫秒、读一次几微秒；这里留了几十倍的余地，只为挡住退化成平方的写法
    expect(building).toBeLessThan(250)
    expect(pointing).toBeLessThan(2000)
  })
})

describe('指针在图上的位置', () => {
  const built = model(RULED)
  const at = (t: number) => built.x(t)

  it('指针在矩形上：那一刻的时间和那只大怪', () => {
    const spot = spotAt(built, at(30))
    expect(spot.t).toBeCloseTo(30, 6)
    expect(spot.boss?.id).toBe(1)
    expect(spot.bonus).toBeNull()
  })

  it('最后一下以后、判定之前也算在打这只', () => {
    // 第一只点到第 50 秒，第 52 秒判定；矩形只画到第 50 秒
    expect(spotAt(built, at(51.5)).boss?.id).toBe(1)
  })

  it('两只之间的空当里没有大怪', () => {
    expect(spotAt(built, at(250)).boss).toBeNull()
    expect(spotAt(built, at(250)).t).toBeCloseTo(250, 6)
  })

  it('挨着钥匙时读得到钥匙', () => {
    expect(spotAt(built, at(120)).bonus?.id).toBe(9)
    expect(spotAt(built, at(120) + KEY_REACH - 1).bonus?.id).toBe(9)
    expect(spotAt(built, at(120) + KEY_REACH + 2).bonus).toBeNull()
  })

  it('两只同时在场时，指针在谁的矩形上就是谁', () => {
    const both = model(run({
      bosses: [boss(1, { tLast: 60, tDecided: 62 }), boss(2, { tFirst: 10.08, tLast: 60, tDecided: 61 })],
    }))
    // 第一只让成了 3 像素的一条，后面整段都是第二只的矩形
    expect(spotAt(both, both.marks[0].x + 1).boss?.id).toBe(1)
    expect(spotAt(both, both.x(20)).boss?.id).toBe(2)
    expect(spotAt(both, both.x(55)).boss?.id).toBe(2)
  })

  it('指针出了绘图区也夹回来', () => {
    expect(spotAt(built, -50).t).toBe(0)
    expect(spotAt(built, 99_999).t).toBe(600)
  })

  it('选中的那只看得见就不滚；看不见就滚到中间', () => {
    // 容器 1000 宽，轴 60 宽：看得见的是绘图区的 scrollLeft 到 scrollLeft + 940
    expect(revealScroll(100, 130, 0, 1000, 60, 8000)).toBeNull()
    expect(revealScroll(2000, 2030, 0, 1000, 60, 8000)).toBe(2015 - 470)
    // 滚过头了，它在左边被轴盖着
    expect(revealScroll(100, 130, 300, 1000, 60, 8000)).toBe(0)
    // 只露出半只也算看不见
    expect(revealScroll(930, 960, 0, 1000, 60, 8000)).toBe(945 - 470)
  })

  it('滚不出图的两头；比容器还宽的矩形左沿看得见就行', () => {
    expect(revealScroll(7900, 7930, 0, 1000, 60, 8000)).toBe(7000)
    expect(revealScroll(10, 12, 500, 1000, 60, 8000)).toBe(0)
    expect(revealScroll(100, 3000, 50, 1000, 60, 8000)).toBeNull()
    expect(revealScroll(100, 3000, 500, 1000, 60, 8000)).toBe(1080)
  })

  it('放大以后看得见的那一截中间还是原来的时刻', () => {
    // 1 倍时没滚，中间是绘图区的 470 / 840；放大到 2 倍（绘图区 1840）以后中间还是那个比例
    const next = keepCenter(0, 1000, 60, 840, 1840)
    expect((next + 470) / 1840).toBeCloseTo(470 / 840, 2)
    // 缩回去
    expect(keepCenter(next, 1000, 60, 1840, 840)).toBe(0)
    expect(keepCenter(300, 1000, 60, 0, 840)).toBe(0)
  })

  it('选中的那只原来看得见：放大、缩小以后它还在原处', () => {
    // 1 倍（绘图区 840）时它在 20% 处，离看得见的那一截左沿 168；放大到 8 倍（绘图区 7840）以后还是离左沿 168
    const next = keepInView(0, 1000, 60, 840, 7840, 0.2)
    expect(next).toBe(0.2 * 7840 - 168)
    // 再缩回去：1 倍没得滚
    expect(keepInView(next, 1000, 60, 7840, 840, 0.2)).toBe(0)
    // 2 倍滚到一半时选中的在视口里 300 处：换到 4 倍还在 300 处
    expect(keepInView(500, 1000, 60, 1840, 3840, 800 / 1840)).toBe(Math.round((800 / 1840) * 3840 - 300))
  })

  it('没有选中的、或者选中的那只原来就不在看得见的那一截里：保持中间的时刻', () => {
    expect(keepInView(0, 1000, 60, 840, 1840, null)).toBe(keepCenter(0, 1000, 60, 840, 1840))
    // 选中的在 20% 处，可现在滚到了后半段：不去追它
    expect(keepInView(4000, 1000, 60, 7840, 3840, 0.2)).toBe(keepCenter(4000, 1000, 60, 7840, 3840))
    // 它在看得见的那一截右边外面
    expect(keepInView(0, 1000, 60, 7840, 3840, 0.9)).toBe(keepCenter(0, 1000, 60, 7840, 3840))
    expect(keepInView(300, 1000, 60, 0, 840, 0.2)).toBe(0)
  })

  it('读数框跟着它指的那一处走：算上左边的轴和图滚了多少，过了 55% 翻到左边', () => {
    expect(tipPlace(100, 0, 60, 1000)).toEqual({ at: 160, flipped: false })
    expect(tipPlace(600, 0, 60, 1000)).toEqual({ at: 660, flipped: true })
    // 图滚了 1500：绘图区的第 2000 个像素在容器的 560 处
    expect(tipPlace(2000, 1500, 60, 1000)).toEqual({ at: 560, flipped: true })
    expect(tipPlace(1900, 1500, 60, 1000)).toEqual({ at: 460, flipped: false })
  })

  it('指的那一处滚出了看得见的那一截时读数框贴着边，不跑出去', () => {
    // 滚到了轴的后面
    expect(tipPlace(100, 500, 60, 1000)).toEqual({ at: 60, flipped: false })
    // 还在右边没滚到
    expect(tipPlace(5000, 0, 60, 1000)).toEqual({ at: 1000, flipped: true })
    // 容器比轴还窄也不出怪数
    expect(tipPlace(10, 0, 60, 40)).toEqual({ at: 60, flipped: true })
  })

  it('读数框在竖线右边时定左沿，翻到左边时定右沿，都离竖线 14 像素', () => {
    expect(tipStyle(160, false, 1000)).toEqual({ left: 174 })
    // 翻过去：右沿在竖线左边 14 像素，就是离容器右边 1000 − 660 + 14
    expect(tipStyle(660, true, 1000)).toEqual({ right: 354 })
    expect(tipStyle(1000, true, 1000)).toEqual({ right: 14 })
    expect(tipStyle(1200, true, 1000)).toEqual({ right: 14 })
  })
})

describe('读数读的是哪儿', () => {
  const built = model(RULED)
  const idle = { hover: null, typing: false, selected: null }

  it('指针在图上：竖线在指针那儿，两条线在那一刻各点一个圆点', () => {
    const focus = timelineFocus(built, RULED.curve, { ...idle, hover: 350 })
    expect(focus?.px).toBe(350)
    expect(focus?.spot.t).toBeCloseTo((350 / built.layout.plotWidth) * 600, 6)
    // 第 250 秒前后：两只之间的空当，用的是第 60 秒的那个点（实际 −100万、规则下 −50万）
    expect(focus?.spot.boss).toBeNull()
    expect(focus?.at).toBe(-1)
    expect(focus?.actualY).toBe(78.7)
    expect(focus?.ruleY).toBe(49.3)
  })

  it('指针在大怪上：是第几只', () => {
    const focus = timelineFocus(built, RULED.curve, { ...idle, hover: Math.round(built.x(110)) })
    expect(focus?.spot.boss?.id).toBe(2)
    expect(focus?.at).toBe(1)
  })

  it('那时还没读到第一笔余额：有竖线，没有圆点', () => {
    const focus = timelineFocus(built, RULED.curve, { ...idle, hover: 5 })
    expect(focus).toMatchObject({ px: 5, at: -1, actualY: null, ruleY: null })
  })

  it('指针出了绘图区也夹回来', () => {
    expect(timelineFocus(built, RULED.curve, { ...idle, hover: -20 })?.px).toBe(0)
    expect(timelineFocus(built, RULED.curve, { ...idle, hover: 99_999 })?.px).toBe(built.layout.plotWidth)
  })

  it('指针不在图上、也没在用键盘：没有读数', () => {
    expect(timelineFocus(built, RULED.curve, idle)).toBeNull()
    // 选中了一只（在表格里点的）但不是用键盘在图上选的：图上只有描边，不弹读数框
    expect(timelineFocus(built, RULED.curve, { ...idle, selected: 2 })).toBeNull()
  })

  it('用键盘选中的那只：读它开打的那一刻', () => {
    const focus = timelineFocus(built, RULED.curve, { hover: null, typing: true, selected: 2 })
    expect(focus?.spot).toEqual({ t: 100, boss: BOSSES[1], bonus: null })
    expect(focus?.at).toBe(1)
    expect(focus?.px).toBe(Math.round(built.x(100) * 10) / 10)
    expect(focus?.px).toBe(built.marks[1].x)
    expect(focus?.actualY).toBe(78.7)
    expect(focus?.ruleY).toBe(49.3)
  })

  it('在用键盘但没有选中的、或者选中的不在这一场里：没有读数', () => {
    expect(timelineFocus(built, RULED.curve, { hover: null, typing: true, selected: null })).toBeNull()
    expect(timelineFocus(built, RULED.curve, { hover: null, typing: true, selected: 99 })).toBeNull()
  })

  it('指针回到图上就读指针的', () => {
    const focus = timelineFocus(built, RULED.curve, { hover: Math.round(built.x(30)), typing: true, selected: 2 })
    expect(focus?.spot.boss?.id).toBe(1)
    expect(focus?.px).toBe(Math.round(built.x(30)))
  })

  it('矩形让给了前一只、画得晚了几个像素时，竖线还在它开打的那一刻', () => {
    const source = run({
      bosses: [boss(1, { tLast: 60, tDecided: 62 }), boss(2, { tFirst: 10.08, tLast: 60, tDecided: 61 })],
    })
    const both = model(source)
    const focus = timelineFocus(both, source.curve, { hover: null, typing: true, selected: 2 })
    expect(focus?.spot.t).toBe(10.08)
    expect(focus?.px).toBe(Math.round(both.x(10.08) * 10) / 10)
    expect(both.marks[1].x).toBeCloseTo(both.marks[0].x + BOSS_MIN_WIDTH + 1, 6)
    expect(focus?.px ?? Infinity).toBeLessThan(both.marks[1].x)
  })

  it('没有方案：只有实际的圆点', () => {
    const plain = model(PLAIN)
    const focus = timelineFocus(plain, PLAIN.curve, { ...idle, hover: Math.round(plain.x(250)) })
    expect(focus?.actualY).toBe(78.7)
    expect(focus?.ruleY).toBeNull()
  })

  it('规则已经停了以后：规则下没有圆点（那条线到停的时候为止）', () => {
    const source = run({
      ...RULED,
      curve: [[10, 0, 0], [60, -1_000_000, -500_000], [300, -3_000_000, -1_200_000], [450, -2_500_000, null], [590, -2_000_000, null]],
      stopped: { t: 300, why: 'rule', ruleId: 'r1', bossId: 2 },
    })
    const stopped = model(source)
    const after = timelineFocus(stopped, source.curve, { ...idle, hover: Math.round(stopped.x(500)) })
    expect(after?.actualY).toBe(166.7)
    expect(after?.ruleY).toBeNull()
    const before = timelineFocus(stopped, source.curve, { ...idle, hover: Math.round(stopped.x(200)) })
    expect(before?.ruleY).toBe(49.3)
  })

  it('这一场没读到余额：没有圆点，大怪照样读得到', () => {
    const source = run({ ...RULED, curve: [] })
    const bare = model(source)
    const focus = timelineFocus(bare, source.curve, { ...idle, hover: Math.round(bare.x(30)) })
    expect(focus).toMatchObject({ at: 0, actualY: null, ruleY: null })
    expect(focus?.spot.boss?.id).toBe(1)
  })
})

describe('键盘', () => {
  const bosses = [
    boss(1), boss(2, { tFirst: 100, tLast: 101, tDecided: 130 }), boss(3, { tFirst: 200, tLast: 230, tDecided: 231 }),
  ]

  it('左右方向键选上一只、下一只，到头停住', () => {
    expect(keyAction('ArrowRight', bosses, 1)).toEqual({ kind: 'select', id: 2 })
    expect(keyAction('ArrowLeft', bosses, 2)).toEqual({ kind: 'select', id: 1 })
    expect(keyAction('ArrowRight', bosses, 3)).toEqual({ kind: 'select', id: 3 })
    expect(keyAction('ArrowLeft', bosses, 1)).toEqual({ kind: 'select', id: 1 })
  })

  it('没有选中时往后是第一只，往前是最后一只', () => {
    expect(keyAction('ArrowRight', bosses, null)).toEqual({ kind: 'select', id: 1 })
    expect(keyAction('ArrowLeft', bosses, null)).toEqual({ kind: 'select', id: 3 })
  })

  it('Home、End 到第一只、最后一只', () => {
    expect(keyAction('Home', bosses, 2)).toEqual({ kind: 'select', id: 1 })
    expect(keyAction('End', bosses, null)).toEqual({ kind: 'select', id: 3 })
  })

  it('回车看选中那只的每一下；没有选中的、选中的不在这一场里就不管', () => {
    expect(keyAction('Enter', bosses, 2)).toEqual({ kind: 'open', id: 2 })
    expect(keyAction('Enter', bosses, null)).toBeNull()
    expect(keyAction('Enter', bosses, 99)).toBeNull()
  })

  it('Esc 取消选中；没有选中的就不管', () => {
    expect(keyAction('Escape', bosses, 2)).toEqual({ kind: 'clear' })
    // 选中的不在这一场里（刚换了一场）也取消掉
    expect(keyAction('Escape', bosses, 99)).toEqual({ kind: 'clear' })
    expect(keyAction('Escape', bosses, null)).toBeNull()
  })

  it('别的键不归图管；一只大怪都没有时方向键也不管', () => {
    for (const key of ['a', ' ', 'Tab', 'ArrowUp', 'ArrowDown', 'PageDown']) expect(keyAction(key, bosses, 2)).toBeNull()
    for (const key of ['ArrowRight', 'ArrowLeft', 'Home', 'End', 'Enter']) expect(keyAction(key, [], null)).toBeNull()
  })

  it('选中的那只在图上的位置：它开打的那一刻，开局就在场的夹在 0 上', () => {
    expect(bossSpot(bosses[1])).toEqual({ t: 100, boss: bosses[1], bonus: null })
    const early = boss(4, { tAppear: -9, tFirst: -2, tLast: 3 })
    expect(bossSpot(early)).toEqual({ t: 0, boss: early, bonus: null })
  })

  it('第几只，共几只', () => {
    expect(placeText(0, 3)).toBe('第 1 只，共 3 只')
    expect(placeText(1233, 1234)).toBe('第 1,234 只，共 1,234 只')
  })
})

describe('图例和标题', () => {
  it('带着方案：两条线、四种结果、钥匙、触发了规则，记号的形状和图上画的一样', () => {
    const legend = timelineLegend(true)
    expect(legend.map(entry => entry.label)).toEqual(['实际', '规则下', '打掉', '超时', '被抢', '不确定', '钥匙', '触发了规则'])
    expect(legend.map(entry => entry.shape)).toEqual(['line', 'line', 'block', 'block', 'block', 'block', 'diamond', 'dot'])
    expect(legend.map(entry => entry.color)).toEqual([
      '#257de0', '#f47230', OUTCOME_COLORS.killed, OUTCOME_COLORS.escaped, OUTCOME_COLORS.stolen, OUTCOME_COLORS.uncertain,
      KEY_COLOR, FIRED_COLOR,
    ])
    expect(new Set(legend.map(entry => entry.key)).size).toBe(legend.length)
  })

  it('没有方案：没有「规则下」和「触发了规则」，别的照旧', () => {
    expect(timelineLegend(false).map(entry => entry.label)).toEqual(['实际', '打掉', '超时', '被抢', '不确定', '钥匙'])
    // 没有方案就没有圆点，太密不太密都一样
    expect(timelineLegend(false, true)).toEqual(timelineLegend(false))
  })

  it('圆点太密没画的时候图例照实写：没画，放大能看到', () => {
    const legend = timelineLegend(true, true)
    expect(legend.at(-1)).toEqual({ key: 'fired', shape: 'dot', color: FIRED_COLOR, label: '触发了规则（太密了没画，放大能看到）' })
    expect(legend.slice(0, -1)).toEqual(timelineLegend(true).slice(0, -1))
    expect(FIRED_CROWDED_LABEL).toBe('触发了规则（太密了没画，放大能看到）')
  })

  it('倍率那几行的标题：有方案时说清楚上半、下半各是谁', () => {
    expect(stakeTitle(false)).toBe('大怪上用的倍率')
    expect(stakeTitle(true)).toBe('大怪上用的倍率：每行上半是实际，下半是规则下')
    expect(STAKE_TITLE).toBe('大怪上用的倍率')
    expect(BOSS_TITLE).toBe('每只大怪的盈亏（次）：向上是赚，向下是亏')
  })
})

describe('画出来的样子（静态渲染：没有浏览器，宽度是直接给的，指针不在图上）', () => {
  const nothing = () => undefined
  type FigureProps = Parameters<typeof TimelineFigure>[0]
  const figure = (source: ReplayRun, props: Partial<FigureProps> = {}) => renderToStaticMarkup(createElement(TimelineFigure, {
    run: source, plan: source.rule ? PLAN : null, selected: null, zoom: 1, onSelect: nothing, onOpen: nothing, width: 1000,
    ...props,
  }))
  /** 一段字在里面出现了几次。 */
  const times = (markup: string, piece: string) => markup.split(piece).length - 1
  /** 图本身的那一截：前面是图例那一行（里面也有小记号的 SVG），不算在图里。 */
  const chartOf = (markup: string) => markup.slice(markup.indexOf('<div class="ws-chart wr-tl"'))
  /** 画了几只大怪的矩形；那一组都没画出来为 −1。 */
  const bossRects = (markup: string) => {
    const group = /<g class="wr-tl-bosses">(.*?)<\/g>/.exec(markup)
    return group ? times(group[1], '<rect') : -1
  }
  /** 图上不该有画到负数上去的、算不出来的。 */
  const sound = (markup: string) => {
    expect(markup).not.toMatch(/\s(?:x|y|x1|x2|y1|y2|cx|cy|width|height)="-/)
    expect(markup).not.toContain('NaN')
    expect(markup).not.toContain('undefined')
    expect(markup).not.toContain('Infinity')
  }
  const STOPPED = run({
    ...RULED,
    curve: [[10, 0, 0], [60, -1_000_000, -500_000], [300, -3_000_000, -1_200_000], [450, -2_500_000, null], [590, -2_000_000, null]],
    stopped: { t: 300, why: 'rule', ruleId: 'r1', bossId: 2 },
  })

  it('有方案：两条线、三只大怪、两份倍率，线末端的字和每一块的标题都在', () => {
    const markup = figure(RULED)
    sound(markup)
    expect(markup).toContain('role="img"')
    expect(markup).toContain('tabindex="0"')
    expect(markup).toContain(`aria-label="${timelineLabel(231)}"`)
    expect(times(markup, 'class="ws-chart-line"')).toBe(2)
    expect(bossRects(markup)).toBe(3)
    for (const text of [
      ZERO_LABEL, '实际 −200万', '规则下 −80万', BOSS_TITLE, '大怪上用的倍率：每行上半是实际，下半是规则下', '100,000',
      '50,000', '1,000', '+282', '−282', '开始后（分钟）',
    ]) expect(markup).toContain(text)
    // 触发了规则的圆点、钥匙的菱形各一条路径；三行倍率各一条底
    expect(times(markup, 'class="wr-tl-mark"')).toBe(2)
    expect(times(markup, 'class="ws-stake-track"')).toBe(3)
    // 没有选中的、指针不在图上：没有描边、没有竖线、没有读数框；两条线都画到了右沿，末端不用再点圆点
    for (const absent of ['wr-tl-picked', 'wr-tl-pointed', 'ws-chart-cross', 'ws-chart-tip', 'ws-chart-dot', STOP_TEXT]) {
      expect(markup).not.toContain(absent)
    }
  })

  it('操作说明挂在图上，读数那一句在图的外面等着', () => {
    const markup = figure(RULED)
    const hint = /aria-describedby="([^"]+)"/.exec(markup)
    expect(hint).not.toBeNull()
    expect(markup).toContain(`<p id="${hint?.[1]}" class="sr-only">${KEYS_HINT}</p>`)
    expect(markup.endsWith('<span class="sr-only" aria-live="polite"></span>')).toBe(true)
    // 画图的两个 SVG 都不给读屏：读屏听的是名字、操作说明和读数那一句
    expect(times(chartOf(markup), '<svg')).toBe(2)
    expect(times(chartOf(markup), 'aria-hidden="true"')).toBe(2)
  })

  it('图例在图上面的一行；圆点太密没画时图例照实写', () => {
    /** 图前面的那一截：图例。 */
    const legendOf = (markup: string) => markup.slice(0, markup.indexOf('<div class="ws-chart wr-tl"'))
    const legend = legendOf(figure(RULED))
    expect(legend.startsWith('<ul class="ws-legend wr-tl-legend" aria-label="时间线图例">')).toBe(true)
    expect(legend.endsWith('</ul>')).toBe(true)
    expect(times(legend, '<li')).toBe(8)
    expect(legend).toContain('触发了规则</li>')
    // 没有方案：没有「规则下」「触发了规则」那两项
    expect(times(legendOf(figure(PLAIN)), '<li')).toBe(6)
    // 最大的一场（332 只里 111 只触发了规则）不放大：圆点画不开，图例说没画；放大到 8 倍就画了
    expect(figure(bigRun())).toContain(`${FIRED_CROWDED_LABEL}</li>`)
    expect(figure(bigRun(), { zoom: 8 })).not.toContain(FIRED_CROWDED_LABEL)
  })

  it('没有方案：只有实际，图上一个字都不提规则', () => {
    const markup = figure(PLAIN)
    sound(markup)
    expect(times(markup, 'class="ws-chart-line"')).toBe(1)
    expect(bossRects(markup)).toBe(3)
    expect(markup).toContain('实际 −200万')
    expect(markup).toContain(STAKE_TITLE)
    expect(markup).not.toContain('规则')
    // 只有钥匙的菱形
    expect(times(markup, 'class="wr-tl-mark"')).toBe(1)
    // 选着方案但结果里没有规则下（新的结果还没回来）：照结果画
    expect(figure(PLAIN, { plan: PLAN })).toBe(markup)
  })

  it('规则提前停了：三块里各一截虚线，「规则在这里停」，规则下的线停的地方点一个圆点', () => {
    const markup = figure(STOPPED)
    sound(markup)
    expect(markup).toContain(STOP_TEXT)
    expect(times(markup, 'class="ws-chart-ref"')).toBe(3)
    expect(markup).toContain('规则下 −120万')
    expect(times(markup, 'class="ws-chart-dot"')).toBe(1)
  })

  it('只有一只大怪', () => {
    const markup = figure(run({ bosses: [PLAIN.bosses[0]], curve: PLAIN.curve, lanes: { actual: [LANES[0]], rule: null } }))
    sound(markup)
    expect(bossRects(markup)).toBe(1)
    for (const text of ['+141', '−141', BOSS_TITLE, STAKE_TITLE, '100,000']) expect(markup).toContain(text)
    expect(times(markup, 'class="ws-stake-track"')).toBe(1)
  })

  it('一只大怪都没有：那一块只写一句话，没有倍率的行，曲线照画', () => {
    const markup = figure(run({ curve: PLAIN.curve }))
    sound(markup)
    expect(bossRects(markup)).toBe(0)
    expect(markup).toContain(BOSS_EMPTY_TEXT)
    expect(markup).not.toContain(BOSS_TITLE)
    expect(markup).not.toContain(STAKE_TITLE)
    expect(markup).not.toContain('ws-stake-track')
    expect(times(markup, 'class="ws-chart-line"')).toBe(1)
    // 什么都没有的一场：两句话，一根横轴
    const empty = figure(run())
    sound(empty)
    for (const text of [GAIN_EMPTY_TEXT, BOSS_EMPTY_TEXT, '开始后（分钟）']) expect(empty).toContain(text)
    expect(empty).not.toContain('class="ws-chart-line"')
  })

  it('没读到余额（曲线是空的）：盈亏那一块只写一句话，大怪和倍率照画', () => {
    const markup = figure(run({ ...RULED, curve: [] }))
    sound(markup)
    expect(markup).toContain(GAIN_EMPTY_TEXT)
    for (const absent of ['class="ws-chart-line"', 'ws-chart-end', ZERO_LABEL]) expect(markup).not.toContain(absent)
    expect(bossRects(markup)).toBe(3)
    expect(times(markup, 'class="ws-stake-track"')).toBe(3)
    // 没读到余额而规则提前停了：那条虚线照画
    expect(figure(run({ ...STOPPED, curve: [] }))).toContain(STOP_TEXT)
  })

  it('开局就在场的大怪（出现、甚至第一下都记成了负的）：矩形夹在 0 上，不画到图外面去', () => {
    const markup = figure(run({
      ...PLAIN,
      bosses: [
        boss(1, { tAppear: -8.89, tFirst: 0.01, tLast: 30, tDecided: 31 }),
        boss(2, { tAppear: -9, tFirst: -2, tLast: -1, tDecided: 0.5 }),
      ],
    }))
    sound(markup)
    expect(bossRects(markup)).toBe(2)
  })

  it('最大的一场放大到 8 倍：332 个矩形，别的都并成了几条路径', () => {
    const big = bigRun()
    const markup = figure(big, { zoom: 8 })
    sound(markup)
    expect(bossRects(markup)).toBe(332)
    expect(times(markup, 'class="ws-stake-track"')).toBe(4)
    // 两条线、两份倍率、触发了规则的圆点、钥匙：一共六条路径，不跟着大怪的只数涨
    expect(times(chartOf(markup), '<path')).toBe(6)
    // 不放大时圆点画不开，少一条
    expect(times(chartOf(figure(big)), '<path')).toBe(5)
    expect(markup).toContain(`width="${8000 - model(big, 1000, 8).layout.left}"`)
    // 1 倍也画得出来
    expect(bossRects(figure(big))).toBe(332)
  })

  it('选中的那只：那一块里一条浅色的底，矩形外面一圈描边', () => {
    const markup = figure(RULED, { selected: 2 })
    expect(times(markup, 'class="wr-tl-picked"')).toBe(1)
    expect(times(markup, 'class="wr-tl-picked-band"')).toBe(1)
    // 没在用键盘：只有描边，不弹读数框
    expect(markup).not.toContain('ws-chart-tip')
    // 选中的不在这一场里（刚换了一场）：不画
    expect(figure(RULED, { selected: 99 })).not.toContain('wr-tl-picked')
  })

  it('宽度还没量到：先只有图例和图的名字，不画图', () => {
    const whole = (source: ReplayRun) => renderToStaticMarkup(createElement(ReplayTimeline, {
      run: source, plan: source.rule ? PLAN : null, selected: 2, zoom: 4, onSelect: nothing, onOpen: nothing,
    }))
    const markup = whole(RULED)
    expect(markup).toContain('aria-label="时间线图例"')
    for (const label of ['实际', '规则下', '打掉', '超时', '被抢', '不确定', '钥匙', '触发了规则']) {
      expect(markup).toContain(`${label}</li>`)
    }
    expect(markup).toContain(`aria-label="${timelineLabel(231)}"`)
    for (const absent of ['wr-tl-scroll', 'wr-tl-axis', 'wr-tl-picked']) expect(markup).not.toContain(absent)
    // 没有方案：图例里也不提规则
    expect(whole(PLAIN)).not.toContain('规则')
    expect(times(whole(PLAIN), '</li>')).toBe(6)
  })

  it('读数框：时刻、两条线的数、那只大怪在两种打法下的档和盈亏、触发的规则、钥匙', () => {
    const reading = readingOf(RULED, PLAN, -800_000, { t: 30, boss: BOSSES[0], bonus: RULED.bonuses[0] })
    const tip = (flipped: boolean) => renderToStaticMarkup(createElement(ReadingTip, {
      reading, place: '第 1 只，共 3 只', at: 160, top: 20, flipped, span: 1000,
    }))
    const markup = tip(false)
    // 大怪、钥匙那一行里是不折行的空格（只折在「 · 」后面）：换回普通空格再对
    const text = markup.replace(/\u00a0/g, ' ')
    for (const piece of [
      '开始后 0:30', '第 1 只，共 3 只', '白熊 · 超时 · 实扣 141 下 · −141 次', '实际倍率 100,000',
      '这只 <strong>−1410万</strong>', '规则下倍率 50,000', '这只 <strong>−705万</strong>',
      '触发了第 1 条：大怪超时 → 升 1 档', '这只之后用 100,000', '钥匙 · 50 倍 · 实际 +500万 · 规则下 +250万',
    ]) expect(text).toContain(piece)
    expect(markup).toContain('白熊\u00a0· 超时\u00a0· 实扣\u00a0141\u00a0下\u00a0· −141\u00a0次')
    // 在竖线右边：定左沿；翻到左边：定右沿（不是定了左沿再往回挪）
    expect(markup).toContain('style="left:174px;top:20px"')
    expect(markup).not.toContain('wr-tl-tip-left')
    expect(tip(true)).toContain('wr-tl-tip-left')
    expect(tip(true)).toContain('style="right:854px;top:20px"')
    // 颜色只在前面的小记号上：两条线各一小段、结果的小方块、钥匙的菱形
    expect(times(markup, 'style="background:')).toBe(3)
    expect(markup).toContain(`fill="${KEY_COLOR}"`)
  })

  it('读数框：规则下没打、照实际的直接写那两个字；那里没有大怪就只有时刻和盈亏', () => {
    const tip = (spot: Parameters<typeof readingOf>[3], place = '') => renderToStaticMarkup(createElement(ReadingTip, {
      reading: readingOf(RULED, PLAN, -800_000, spot), place, at: 0, top: 20, flipped: false, span: 1000,
    }))
    expect(tip({ t: 410, boss: BOSSES[2], bonus: null })).toContain('<span>规则下</span><strong>照实际</strong>')
    expect(tip({ t: 30, boss: { ...BOSSES[0], rule: null, fired: [] }, bonus: null }))
      .toContain('<span>规则下</span><strong>没打</strong>')
    const bare = tip({ t: 100, boss: null, bonus: null })
    expect(bare).toContain('<strong>−100万</strong>')
    expect(bare).toContain('<strong>−50万</strong>')
    expect(bare).not.toContain('wr-tl-tip-part')
    expect(tip({ t: 3, boss: null, bonus: null })).toContain('这时候还没读到余额')
  })
})

describe('读数怎么写', () => {
  it('整张图的名字', () => {
    expect(timelineLabel(231)).toBe('第 231 场的时间线：盈亏、每只大怪的结果、用过的倍率')
  })

  it('时刻：开始后多久，括号里是钟点', () => {
    const started = new Date(2026, 11, 24, 20, 3, 8).toISOString()
    expect(whenText(started, 754)).toBe('开始后 12:34（20:15:42）')
    expect(whenText(started, 3725.4)).toBe('开始后 1:02:05（21:05:13）')
    expect(whenText('不是时间', 754)).toBe('开始后 12:34')
    expect(whenText('不是时间', -3)).toBe('开始后 0:00')
  })

  it('结果的叫法', () => {
    expect(resultText({ result: 'killed', ours: true })).toBe('打掉')
    expect(resultText({ result: 'escaped', ours: false })).toBe('超时')
    expect(resultText({ result: 'stolen', ours: false })).toBe('被抢')
    expect(resultText({ result: 'uncertain', ours: false })).toBe('不确定')
    expect(resultText({ result: 'uncertain', ours: true })).toBe('不确定（算我们打掉）')
  })

  it('倍数：补的写「约」，可能记错的带问号', () => {
    expect(payoutLabel({ payout: 300, payoutNote: null })).toBe('300 倍')
    expect(payoutLabel({ payout: 1250, payoutNote: 'refigured' })).toBe('1,250 倍')
    expect(payoutLabel({ payout: 85, payoutNote: 'estimated' })).toBe('约 85 倍')
    expect(payoutLabel({ payout: 123.5, payoutNote: 'odd' })).toBe('123.5? 倍')
    expect(payoutLabel({ payout: null, payoutNote: null })).toBeNull()
  })

  it('一只大怪，一行', () => {
    expect(bossLine(BOSSES[0])).toBe('白熊 · 超时 · 实扣 141 下 · −141 次')
    expect(bossLine(BOSSES[1])).toBe('狮子 · 打掉 · 300 倍 · 实扣 18 下 · +282 次')
    expect(bossLine(boss(4, { result: 'uncertain', ours: true, payout: 85, payoutNote: 'estimated', paid: 1234, net: -1149 })))
      .toBe('白熊 · 不确定（算我们打掉） · 约 85 倍 · 实扣 1,234 下 · −1,149 次')
    expect(bossLine(boss(5, { className: '', paid: 0, net: 0 }))).toBe('大怪 · 超时 · 实扣 0 下 · 0 次')
  })

  it('读数框里的一行只折在「 · 」后面：每一小段里的空格换成不折行的', () => {
    expect(wrapAtDots('白熊 · 超时 · 实扣 141 下 · −141 次')).toBe('白熊\u00a0· 超时\u00a0· 实扣\u00a0141\u00a0下\u00a0· −141\u00a0次')
    expect(wrapAtDots('钥匙 · 50 倍 · 实际 +500万 · 规则下没有（已经停了）'))
      .toBe('钥匙\u00a0· 50\u00a0倍\u00a0· 实际\u00a0+500万\u00a0· 规则下没有（已经停了）')
    expect(wrapAtDots('大怪')).toBe('大怪')
    // 换回普通空格就是原来那一行
    expect(wrapAtDots(bossLine(BOSSES[1])).replace(/\u00a0/g, ' ')).toBe(bossLine(BOSSES[1]))
  })

  it('用的档：不止一档的加「等」', () => {
    expect(stakeLabel({ stake: 100_000, mixed: false })).toBe('100,000')
    expect(stakeLabel({ stake: 50_000, mixed: true })).toBe('50,000 等')
  })

  it('触发的规则按它在方案里的序号和句子写', () => {
    expect(firedText(PLAN, 'r1')).toBe('第 1 条：大怪超时 → 升 1 档')
    const second: ReplayPlan = { ...PLAN, rules: [{ ...PLAN.rules[0], id: 'r0' }, PLAN.rules[0]] }
    expect(firedText(second, 'r1')).toBe('第 2 条：大怪超时 → 升 1 档')
  })

  it('方案改过、里面已经没有那条规则时照实说', () => {
    expect(firedText(PLAN, 'r9')).toBe('方案里已经没有的一条规则')
    expect(firedText(null, 'r1')).toBe('方案里已经没有的一条规则')
  })

  it('钥匙：随规则缩放的两个数都写', () => {
    expect(bonusLine(bonus(1), false)).toBe('钥匙 · 50 倍 · +500万')
    expect(bonusLine(bonus(1, { scaled: false, ruleReward: 5_000_000 }), true)).toBe('钥匙 · 50 倍 · +500万')
    expect(bonusLine(bonus(1, { ruleReward: 2_500_000 }), true)).toBe('钥匙 · 50 倍 · 实际 +500万 · 规则下 +250万')
    expect(bonusLine(bonus(1, { ruleReward: null }), true)).toBe('钥匙 · 50 倍 · 实际 +500万 · 规则下没有（已经停了）')
    expect(bonusLine(bonus(1, { payout: 1234.5, ruleReward: 2_500_000 }), false)).toBe('钥匙 · 1,234.5 倍 · +500万')
  })

  const settled = -800_000

  it('有方案：那一刻两条线的数，和那只大怪在两种打法下的档和盈亏', () => {
    const reading = readingOf(RULED, PLAN, settled, { t: 30, boss: BOSSES[0], bonus: null })
    expect(reading.when.startsWith('开始后 0:30')).toBe(true)
    // 第 30 秒用的是第 10 秒的那个点
    expect(reading.gains).toEqual([
      { key: 'actual', label: '实际', color: '#257de0', value: '0', note: '' },
      { key: 'rule', label: '规则下', color: '#f47230', value: '0', note: '' },
    ])
    expect(reading.gainNote).toBeNull()
    expect(reading.boss).toEqual({
      result: 'escaped',
      line: '白熊 · 超时 · 实扣 141 下 · −141 次',
      // 金币照 moneyText 的写法（页面别处都是它）：万以上不带千分位，「−1410万」
      sides: [
        { key: 'actual', label: '实际', stake: '100,000', gain: '−1410万' },
        { key: 'rule', label: '规则下', stake: '50,000', gain: '−705万' },
      ],
      fired: ['第 1 条：大怪超时 → 升 1 档'],
      after: '100,000',
    })
    expect(reading.bonus).toBeNull()
  })

  it('盈亏带正负号，取那时或之前最近的点', () => {
    const reading = readingOf(RULED, PLAN, settled, { t: 100, boss: null, bonus: null })
    expect(reading.gains.map(line => line.value)).toEqual(['−100万', '−50万'])
    expect(reading.boss).toBeNull()
    const won = readingOf(run({ curve: [[0, 0, null], [5, 12_345_678, null]] }), null, null, { t: 9, boss: null, bonus: null })
    expect(won.gains.map(line => line.value)).toEqual(['+1234.57万'])
  })

  it('没有方案：只有实际的一行，大怪也只有实际的', () => {
    const reading = readingOf(PLAIN, null, null, { t: 110, boss: PLAIN.bosses[1], bonus: PLAIN.bonuses[0] })
    expect(reading.gains).toEqual([{ key: 'actual', label: '实际', color: '#257de0', value: '−100万', note: '' }])
    expect(reading.boss?.line).toBe('狮子 · 打掉 · 300 倍 · 实扣 18 下 · +282 次')
    expect(reading.boss?.sides).toEqual([{ key: 'actual', label: '实际', stake: '100,000', gain: '+2820万' }])
    expect(reading.boss?.fired).toEqual([])
    expect(reading.boss?.after).toBeNull()
    expect(reading.bonus).toBe('钥匙 · 50 倍 · +500万')
  })

  it('规则下没打的写「没打」，全照实际的写「照实际」', () => {
    const skipped = readingOf(RULED, PLAN, settled, { t: 30, boss: { ...BOSSES[0], rule: null, fired: [] }, bonus: null })
    expect(skipped.boss?.sides[1]).toEqual({ key: 'rule', label: '规则下', stake: null, gain: '没打' })
    const same = readingOf(RULED, PLAN, settled, { t: 410, boss: BOSSES[2], bonus: null })
    expect(same.boss?.sides).toEqual([
      { key: 'actual', label: '实际', stake: '1,000', gain: '−6万' },
      { key: 'rule', label: '规则下', stake: null, gain: '照实际' },
    ])
    // 没触发规则的不写之后用哪一档
    expect(same.boss?.after).toBeNull()
  })

  it('规则提前停了以后：规则下的数就是停的时候的数，写明已经停了', () => {
    const stopped = run({
      ...RULED,
      curve: [[10, 0, 0], [300, -3_000_000, -1_200_000], [450, -2_500_000, null]],
      stopped: { t: 300, why: 'gain', ruleId: null, bossId: null },
    })
    const after = readingOf(stopped, PLAN, -1_200_000, { t: 500, boss: null, bonus: null })
    expect(after.gains).toEqual([
      { key: 'actual', label: '实际', color: '#257de0', value: '−250万', note: '' },
      { key: 'rule', label: '规则下', color: '#f47230', value: '−120万', note: '已经停了' },
    ])
    const before = readingOf(stopped, PLAN, -1_200_000, { t: 299, boss: null, bonus: null })
    expect(before.gains[1]).toMatchObject({ value: '0', note: '' })
  })

  it('那时还没读到第一笔余额，就说还没读到', () => {
    const reading = readingOf(RULED, PLAN, settled, { t: 3, boss: null, bonus: null })
    expect(reading.gains).toEqual([])
    expect(reading.gainNote).toBe('这时候还没读到余额')
  })

  it('这一场根本没读到余额：读数里不写盈亏，大怪照写', () => {
    const reading = readingOf(run({ ...RULED, curve: [] }), PLAN, null, { t: 30, boss: BOSSES[0], bonus: null })
    expect(reading.gains).toEqual([])
    expect(reading.gainNote).toBeNull()
    expect(reading.boss?.sides).toHaveLength(2)
  })

  it('方案已经改过：对不上的规则不乱写', () => {
    const reading = readingOf(RULED, { rules: [] }, settled, { t: 30, boss: BOSSES[0], bonus: null })
    expect(reading.boss?.fired).toEqual(['方案里已经没有的一条规则'])
  })

  it('连成一句给读屏', () => {
    const started = new Date(2026, 11, 24, 20, 3, 8).toISOString()
    const source = run({ ...RULED, session: { ...RULED.session, startedAt: started } })
    const reading = readingOf(source, PLAN, settled, { t: 30, boss: BOSSES[0], bonus: source.bonuses[0] })
    expect(readingSentence(reading, '第 1 只，共 3 只')).toBe(
      '第 1 只，共 3 只。开始后 0:30（20:03:38）：实际 0，规则下 0。白熊 · 超时 · 实扣 141 下 · −141 次。'
      + '实际倍率 100,000，这只 −1410万；规则下倍率 50,000，这只 −705万。触发了第 1 条：大怪超时 → 升 1 档。'
      + '这只之后用 100,000。钥匙 · 50 倍 · 实际 +500万 · 规则下 +250万',
    )
    const plain = readingOf(run({ session: { ...run().session, startedAt: '不是时间' } }), null, null, { t: 75, boss: null, bonus: null })
    expect(readingSentence(plain)).toBe('开始后 1:15')
    const early = readingOf({ ...RULED, session: { ...RULED.session, startedAt: '不是时间' } }, PLAN, settled, { t: 3, boss: null, bonus: null })
    expect(readingSentence(early)).toBe('开始后 0:03：这时候还没读到余额')
    const skipped = readingOf({ ...RULED, session: { ...RULED.session, startedAt: '不是时间' } }, PLAN, settled, {
      t: 410, boss: BOSSES[2], bonus: null,
    })
    expect(readingSentence(skipped)).toBe(
      '开始后 6:50：实际 −300万，规则下 −120万。龙龟 · 被抢 · 实扣 60 下 · −60 次。实际倍率 1,000，这只 −6万；规则下照实际',
    )
  })
})
