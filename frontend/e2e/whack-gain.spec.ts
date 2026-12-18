import { expect, test, type Locator, type Page } from '@playwright/test'
import type { WhackBalanceResponseWire, WhackGainRowWire } from '../src/shared/api'
import { FakeBackend } from './fake-backend'
import { WHACK_GAINS } from './whack-stats'

// 「打地鼠统计」的「盈亏」页签，和「余额曲线」下面点击时的倍率。
// 哪一天、「今天」是哪天都按北京时间算：浏览器的时区和时钟定死，不跟着跑测试的机器走。
test.use({ timezoneId: 'Asia/Shanghai' })

/** 页面上的「现在」：2026-12-17（周四）中午。 */
const NOW = new Date('2026-12-17T12:00:00+08:00')

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
  await page.clock.setFixedTime(NOW)
})

/** GET /api/whack/gains 里的一行：`started` 是北京时间「2026-12-16T09:00」，点了 `minutes` 分钟。 */
function gain(id: number, started: string, minutes: number, start: number | null, end: number | null): WhackGainRowWire {
  const from = new Date(`${started}:00+08:00`)
  return {
    session_id: id, started_at: `${started}:00+08:00`, ended_at: new Date(from.getTime() + minutes * 60_000).toISOString(),
    lasted_s: minutes * 60, purged_s: 0, source: 'samples', start, end,
  }
}

/**
 * 五次点击：样本里那一场（第 1 次，12/14，74.5 秒，没读到余额），再加四次读到余额的：
 * 12/15 +50万，12/16 两次 −30万、+10万，12/17（今天）+80万。合计 +110万。
 */
const GAINS: WhackGainRowWire[] = [
  ...WHACK_GAINS,
  gain(2, '2026-12-15T10:00', 30, 1_000_000, 1_500_000),
  gain(3, '2026-12-16T09:00', 60, 1_500_000, 1_200_000),
  gain(4, '2026-12-16T21:00', 30, 1_200_000, 1_300_000),
  gain(5, '2026-12-17T08:00', 60, 2_000_000, 2_800_000),
]

/**
 * 一次点击的余额曲线，带点击时的倍率：先用 100（40 下），再 1,000（60 下），中间 12 下没读到倍率，最后 10,000（60 下）。
 * 第一笔余额在第一下点击之前读到。
 */
function curve(sessionId: number, startedAt: string): WhackBalanceResponseWire {
  return {
    ok: true, session_id: sessionId, started_at: startedAt, ended_at: null, duration_s: 74.5, source: 'samples', samples: 6,
    start: 1_000_000, end: 1_300_000, low: 900_000, high: 1_300_000,
    points: [
      { t: 1, balance: 1_000_000 }, { t: 20, balance: 900_000 }, { t: 40, balance: 1_100_000 },
      { t: 50, balance: 1_200_000 }, { t: 60, balance: 1_250_000 }, { t: 70, balance: 1_300_000 },
    ],
    stake_runs: 4,
    stakes: [
      { t: 1.5, stake: 100, taps: 40 }, { t: 25, stake: 1000, taps: 60 }, { t: 45, stake: null, taps: 12 },
      { t: 55, stake: 10000, taps: 60 },
    ],
    stake_levels: [{ stake: 100, taps: 40 }, { stake: 1000, taps: 60 }, { stake: 10000, taps: 60 }],
  }
}

const tab = (page: Page, name: '余额曲线' | '盈亏') => page.getByRole('tab', { name, exact: true })
/** 「范围」「分成」那一排里的一个按钮。 */
const choice = (page: Page, group: '范围' | '分成', name: string) =>
  page.getByRole('group', { name: group, exact: true }).getByRole('button', { name, exact: true })
/** 一排数里的一格（「盈亏合计」「赚了的」…）：`strong` 是那个数，`small` 是下面那行说明。 */
const fact = (panel: Locator, label: string) =>
  panel.locator('.ws-figure').filter({ has: panel.page().locator('dt', { hasText: new RegExp(`^${label}$`) }) })
const gainPanel = (page: Page) => page.locator('.ws-gain')
const balancePanel = (page: Page) => page.locator('.ws-balance')
/** 「盈亏」表格里的每一行，最新的在上。 */
const rows = (page: Page) => page.locator('.ws-gain-table tbody tr')
/** 图上的读数：指针移上去或按方向键时出来。 */
const tip = (panel: Locator) => panel.locator('.ws-chart-tip')
/** 页面上「记录」那个下拉框。 */
const sessionSelect = (page: Page) => page.locator('.ws-toolbar select')

/** 打开统计页的「盈亏」页签。 */
async function openGain(page: Page) {
  await page.goto('/?view=whack-stats')
  await tab(page, '盈亏').click()
  await expect(gainPanel(page)).toHaveAttribute('aria-busy', 'false')
}

test('「盈亏」一开始算全部记录：合计的几个数，按天的表格最新的在上', async ({ page }) => {
  backend.whackGains = GAINS
  await openGain(page)
  const panel = gainPanel(page)
  await expect(choice(page, '范围', '全部')).toHaveAttribute('aria-pressed', 'true')
  await expect(choice(page, '分成', '按天')).toHaveAttribute('aria-pressed', 'true')
  await expect(panel.locator('.ws-gain-range')).toHaveText('12/14 至 12/17')

  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('+110万')
  await expect(fact(panel, '盈亏合计').locator('small')).toHaveText('5 次点击，1 次没读到余额')
  await expect(fact(panel, '赚了的').locator('strong')).toHaveText('+140万')
  await expect(fact(panel, '赚了的').locator('small')).toHaveText('3 次 · 占 75%')
  await expect(fact(panel, '亏了的').locator('strong')).toHaveText('−30万')
  await expect(fact(panel, '亏了的').locator('small')).toHaveText('1 次 · 占 25%')
  await expect(fact(panel, '赚得最多的一次').locator('strong')).toHaveText('+80万')
  await expect(fact(panel, '赚得最多的一次').locator('small')).toHaveText('第 5 次 · 12/17 08:00')
  await expect(fact(panel, '亏得最多的一次').locator('strong')).toHaveText('−30万')
  await expect(fact(panel, '亏得最多的一次').locator('small')).toHaveText('第 3 次 · 12/16 09:00')
  // 一共点了 3 小时零 74.5 秒；每小时多少只按读到余额的那 3 小时算
  await expect(fact(panel, '点了多久').locator('.ws-figure-value')).toHaveText('3.0小时')
  await expect(fact(panel, '点了多久').locator('small')).toHaveText('平均每小时 +36.67万')

  await expect(rows(page).locator('th')).toHaveText(['12/17 周四', '12/16 周三', '12/15 周二', '12/14 周一'])
  await expect(rows(page).locator('td:nth-child(2)')).toHaveText(['1 次', '2 次', '1 次', '1 次1 次没读到余额'])
  await expect(rows(page).locator('td:nth-child(3)')).toHaveText(['1 小时', '1 小时 30 分钟', '30 分钟', '1 分钟'])
  await expect(rows(page).locator('td:nth-child(4)')).toHaveText(['+80万', '−20万', '+50万', '—'])
  await expect(rows(page).locator('td:nth-child(5)')).toHaveText(['+110万', '+30万', '+50万', '0'])
  await expect(panel.locator('.ws-trend-hint')).toContainText('有 1 次没读到余额，不计入盈亏。')
})

test('换范围：今天、昨天、近 7 天各算各的；选过的范围刷新页面后还在', async ({ page }) => {
  backend.whackGains = GAINS
  await openGain(page)
  const panel = gainPanel(page)
  const total = fact(panel, '盈亏合计')

  await choice(page, '范围', '今天').click()
  await expect(panel.locator('.ws-gain-range')).toHaveText('12/17')
  await expect(total.locator('strong')).toHaveText('+80万')
  await expect(total.locator('small')).toHaveText('1 次点击')
  await expect(rows(page).locator('th')).toHaveText(['12/17 周四'])

  await choice(page, '范围', '昨天').click()
  await expect(panel.locator('.ws-gain-range')).toHaveText('12/16')
  await expect(total.locator('strong')).toHaveText('−20万')
  await expect(total.locator('small')).toHaveText('2 次点击')
  await expect(fact(panel, '赚了的').locator('small')).toHaveText('1 次 · 占 50%')

  await choice(page, '范围', '近 7 天').click()
  await expect(panel.locator('.ws-gain-range')).toHaveText('12/11 至 12/17')
  await expect(total.locator('strong')).toHaveText('+110万')

  await choice(page, '范围', '昨天').click()
  await choice(page, '分成', '按次').click()
  await page.reload()
  await expect(tab(page, '盈亏')).toHaveAttribute('aria-selected', 'true')
  await expect(choice(page, '范围', '昨天')).toHaveAttribute('aria-pressed', 'true')
  await expect(choice(page, '分成', '按次')).toHaveAttribute('aria-pressed', 'true')
  await expect(rows(page).locator('th')).toHaveText(['第 4 次', '第 3 次'])
})

test('自选日期：先填成现在看着的范围，改了就按改的算；范围里没有点击时说明', async ({ page }) => {
  backend.whackGains = GAINS
  await openGain(page)
  const panel = gainPanel(page)
  const from = panel.getByLabel('从', { exact: true })
  const to = panel.getByLabel('到', { exact: true })

  // 从「全部」换到「自选」：两个日期是有记录的第一天和今天
  await choice(page, '范围', '自选').click()
  await expect(from).toHaveValue('2026-12-14')
  await expect(to).toHaveValue('2026-12-17')
  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('+110万')

  await from.fill('2026-12-15')
  await to.fill('2026-12-16')
  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('+30万')
  await expect(fact(panel, '盈亏合计').locator('small')).toHaveText('3 次点击')
  await expect(rows(page).locator('th')).toHaveText(['12/16 周三', '12/15 周二'])

  // 两头写反了也认
  await from.fill('2026-12-16')
  await to.fill('2026-12-15')
  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('+30万')

  await from.fill('2026-11-01')
  await to.fill('2026-11-30')
  await expect(panel.locator('.ws-trend-empty')).toHaveText('这个范围里没有点击的记录：换一个范围，或者选「全部」。')
  await expect(panel.locator('.ws-figure')).toHaveCount(0)
})

test('「只看这一天」列出那一天的每一次；「看余额曲线」把「记录」选成那一次', async ({ page }) => {
  backend.whackGains = GAINS
  backend.whackBalances.set(4, curve(4, '2026-12-16T21:00:00+08:00'))
  await openGain(page)
  const panel = gainPanel(page)

  await rows(page).filter({ hasText: '12/16 周三' }).getByRole('button', { name: '只看这一天' }).click()
  await expect(choice(page, '范围', '自选')).toHaveAttribute('aria-pressed', 'true')
  await expect(choice(page, '分成', '按次')).toHaveAttribute('aria-pressed', 'true')
  await expect(panel.getByLabel('从', { exact: true })).toHaveValue('2026-12-16')
  await expect(panel.getByLabel('到', { exact: true })).toHaveValue('2026-12-16')
  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('−20万')

  await expect(rows(page).locator('th')).toHaveText(['第 4 次', '第 3 次'])
  await expect(rows(page).locator('td:nth-child(2)')).toHaveText(['12/16 21:00', '12/16 09:00'])
  await expect(rows(page).locator('td:nth-child(3)')).toHaveText(['30 分钟', '1 小时'])
  await expect(rows(page).locator('td:nth-child(4)')).toHaveText(['120万', '150万'])
  await expect(rows(page).locator('td:nth-child(5)')).toHaveText(['130万', '120万'])
  await expect(rows(page).locator('td:nth-child(6)')).toHaveText(['+10万比本金 +8.3%', '−30万比本金 −20.0%'])
  await expect(rows(page).locator('td:nth-child(7)')).toHaveText(['−20万', '−30万'])

  await rows(page).filter({ hasText: '第 4 次' }).getByRole('button', { name: '看余额曲线' }).click()
  await expect(tab(page, '余额曲线')).toHaveAttribute('aria-selected', 'true')
  await expect(tab(page, '余额曲线')).toBeFocused()
  // 「记录」里本来只有第 1 次：第 4 次单给它一项
  await expect(sessionSelect(page)).toHaveValue('4')
  await expect(sessionSelect(page).locator('option:checked')).toHaveText('第 4 次')
  await expect(fact(balancePanel(page), '本金').locator('strong')).toHaveText('100万')
  await expect(fact(balancePanel(page), '盈亏').locator('strong')).toHaveText('+30万')

  // 回到「盈亏」：范围还是那一天，不跟着「记录」变；表格里把那一次标出来
  await tab(page, '盈亏').click()
  await expect(panel.locator('.ws-balance-scope')).toHaveText(
    '「记录」选的是第 4 次：这一页按上面的范围把每一次点击的盈亏加起来，不只算那一次；表格里标出来的那一行是它。')
  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('−20万')
  await expect(rows(page).filter({ hasText: '第 4 次' })).toHaveClass(/ws-gain-picked/)
  await expect(rows(page).filter({ hasText: '第 3 次' })).not.toHaveClass(/ws-gain-picked/)
})

test('盈亏的图：方向键逐格读数，指针移上去也读', async ({ page }) => {
  backend.whackGains = GAINS
  await openGain(page)
  const panel = gainPanel(page)
  const chart = panel.locator('.ws-gain-chart')
  await expect(chart).toHaveAttribute('aria-label', '每一天的盈亏，共 4 格，累计 +110万。用左右方向键逐格查看')
  // 赚的三天、亏的一天各一根柱子；没读到余额的那一天空着
  await expect(chart.locator('path.ws-gain-bar')).toHaveCount(3)
  await expect(chart.locator('.ws-chart-end')).toHaveText('累计 +110万')

  await chart.focus()
  await page.keyboard.press('ArrowLeft')
  await expect(tip(panel).locator('.ws-tip-head')).toHaveText('12/17 周四')
  await expect(tip(panel).locator('.ws-balance-tip-row')).toHaveText(['盈亏+80万', '累计+110万'])
  await expect(tip(panel).locator('.ws-gain-tip-note')).toHaveText('1 次点击 · 点了 1 小时')

  await page.keyboard.press('ArrowLeft')
  await expect(tip(panel).locator('.ws-tip-head')).toHaveText('12/16 周三')
  await expect(tip(panel).locator('.ws-balance-tip-row')).toHaveText(['盈亏−20万', '累计+30万'])
  await expect(tip(panel).locator('.ws-gain-tip-note')).toHaveText('2 次点击 · 点了 1 小时 30 分钟')

  await page.keyboard.press('Home')
  await expect(tip(panel).locator('.ws-tip-head')).toHaveText('12/14 周一')
  await expect(tip(panel).locator('.ws-balance-tip-row')).toHaveText(['盈亏没读到余额', '累计0'])

  await page.keyboard.press('Escape')
  await expect(tip(panel)).toHaveCount(0)

  // 按次：读数里多一行本金和最后一笔
  await choice(page, '分成', '按次').click()
  await expect(chart).toHaveAttribute('aria-label', '每一次点击的盈亏，共 5 格，累计 +110万。用左右方向键逐格查看')
  const hit = chart.locator('.ws-chart-hit')
  const box = await hit.boundingBox()
  if (!box) throw new Error('图没有画出来')
  // 五格里的第三格：第 3 次
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5)
  await expect(tip(panel).locator('.ws-tip-head')).toHaveText('第 3 次 · 12/16 09:00')
  await expect(tip(panel).locator('.ws-balance-tip-row')).toHaveText(['盈亏−30万', '累计+20万', '本金 → 最后150万 → 120万'])
  await expect(tip(panel).locator('.ws-gain-tip-note')).toHaveText('点了 1 小时')
})

test('范围里的点击都没读到余额时不画图，说明为什么', async ({ page }) => {
  // 假后端一开始只有样本里那一场，它没有余额
  await openGain(page)
  const panel = gainPanel(page)
  await expect(fact(panel, '盈亏合计').locator('strong')).toHaveText('—')
  await expect(fact(panel, '盈亏合计').locator('small')).toHaveText('1 次点击，1 次没读到余额')
  await expect(panel.locator('.ws-trend-empty'))
    .toHaveText('这个范围里的点击都没读到余额（画面左下角的金币数没认出来），算不出盈亏。')
  await expect(panel.locator('.ws-gain-chart')).toHaveCount(0)
  await expect(rows(page).locator('th')).toHaveText(['12/14 周一'])

  // 一条记录也没有
  backend.whackGains = []
  await page.locator('.ws-toolbar').getByRole('button', { name: '刷新' }).click()
  await expect(panel.locator('.ws-trend-empty')).toHaveText('还没有点击的记录。')
})

test('余额曲线下面画着点击时的倍率：一档一行，读数和表格里也有', async ({ page }) => {
  backend.whackBalances.set(1, curve(1, '2026-12-14T02:36:17-07:00'))
  await page.goto('/?view=whack-stats')
  await tab(page, '余额曲线').click()
  const panel = balancePanel(page)
  const chart = panel.locator('.ws-chart')
  await expect(chart).toHaveAttribute('aria-label', /下面是点击时的倍率，用过 100、1,000、10,000。/)
  await expect(chart.locator('.ws-chart-caption').first()).toHaveText('点击时的倍率')
  // 用过的三档各一行；画出来的三截是读到倍率的那三段，没读到的那一段空着
  await expect(chart.locator('.ws-stake-track')).toHaveCount(3)
  await expect(chart.locator('rect[fill="#00b894"]')).toHaveCount(3)
  for (const text of ['100', '1,000', '10,000', '40 下', '60 下']) {
    await expect(chart.locator('text.ws-chart-tick', { hasText: new RegExp(`^${text}$`) }).first()).toBeVisible()
  }

  // 逐笔读数：第一笔在第一下点击之前，后面依次是 100、1,000、没读到、10,000
  await chart.focus()
  const stake = tip(panel).locator('.ws-balance-tip-row').nth(2)
  await page.keyboard.press('Home')
  await expect(tip(panel).locator('.ws-tip-head')).toHaveText('17:36:18 · 开始后 0:01')
  await expect(stake).toHaveText('倍率还没开始点')
  for (const expected of ['倍率100', '倍率1,000', '倍率没读到', '倍率10,000', '倍率10,000']) {
    await page.keyboard.press('ArrowRight')
    await expect(stake).toHaveText(expected)
  }
  await expect(tip(panel).locator('.ws-tip-head')).toHaveText('17:37:27 · 开始后 1:10')

  await panel.getByRole('button', { name: '看表格' }).click()
  await expect(panel.locator('.mg-table thead th')).toHaveText(['时刻', '开始后', '余额', '比本金', '倍率'])
  await expect(panel.locator('.mg-table tbody td:nth-child(5)')).toHaveText(['—', '100', '1,000', '—', '10,000', '10,000'])
  await expect(panel.locator('.ws-trend-hint'))
    .toContainText('这一次各档一共点了：100：40 下（25%）；1,000：60 下（38%）；10,000：60 下（38%）。')
})

test('这一次的点击没有记倍率时：只画余额，说明一句', async ({ page }) => {
  const old = curve(1, '2026-12-14T02:36:17-07:00')
  backend.whackBalances.set(1, { ...old, stake_runs: 1, stakes: [{ t: 1.5, stake: null, taps: 172 }], stake_levels: [] })
  await page.goto('/?view=whack-stats')
  await tab(page, '余额曲线').click()
  const panel = balancePanel(page)
  const chart = panel.locator('.ws-chart')
  await expect(chart.locator('.ws-chart-line')).toHaveCount(1)
  await expect(chart.locator('.ws-stake-track')).toHaveCount(0)
  await expect(panel.locator('.ws-trend-hint')).toContainText('这一次的点击没有记倍率。')

  await chart.focus()
  await page.keyboard.press('End')
  await expect(tip(panel).locator('.ws-balance-tip-row')).toHaveText(['余额130万', '比本金+30万+30.0%'])

  await panel.getByRole('button', { name: '看表格' }).click()
  await expect(panel.locator('.mg-table thead th')).toHaveText(['时刻', '开始后', '余额', '比本金'])
})
