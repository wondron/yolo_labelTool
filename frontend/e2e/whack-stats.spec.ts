import { expect, test, type Page } from '@playwright/test'
import type { WhackEventWire } from '../src/shared/api'
import { FakeBackend } from './fake-backend'
import { WHACK_EVENTS } from './whack-stats'

// 样本（whack-stats.ts）是一场 23 只：大怪 5 只（白熊 3、狮子 2），小怪 18 只（老鼠 10、鼹鼠 7、小狗 1），不确定的 3 只

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

const tab = (page: Page, name: '每类要打几下' | '每一只') => page.getByRole('tab', { name, exact: true })
/** 「每一只」的类型下拉框：值是 kind:大类、class:类型，全部类型是空的。 */
const typeSelect = (page: Page) => page.locator('.ws-filters select')
/** 「每一只」列出来的每一只的类型，从上到下（最新的在上面）。 */
const listed = (page: Page) => page.locator('.ws-events tbody tr td:nth-child(4)')
/** 列表最近一次读记录时的条件。 */
const lastQuery = () => backend.whackEventQueries.at(-1)
/** 「每类要打几下」里一类的那一行：点它展开、再点收起，展开时它就是选中的类型。 */
const classRow = (page: Page, name: string) => page.locator('tr.ws-row', { has: page.locator('.ws-name', { hasText: name }) })

const BOSSES = ['白熊', '狮子', '白熊', '狮子', '白熊']

test('「每一只」一开始列全部大怪；全部类型、全部小怪照样能选', async ({ page }) => {
  await page.goto('/?view=whack-stats')
  await tab(page, '每一只').click()
  await expect(typeSelect(page)).toHaveValue('kind:boss')
  await expect(typeSelect(page).locator('option:checked')).toHaveText('全部大怪')
  await expect(listed(page)).toHaveText(BOSSES)
  expect(lastQuery()?.get('kind')).toBe('boss')

  await typeSelect(page).selectOption({ label: '全部类型' })
  await expect(listed(page)).toHaveCount(23)
  expect(lastQuery()?.has('kind')).toBe(false)

  await typeSelect(page).selectOption({ label: '全部小怪' })
  await expect(listed(page)).toHaveCount(18)
  expect(lastQuery()?.get('kind')).toBe('small')
})

test('在「每类要打几下」里展开一类时「每一只」只列它，收起以后回到这里原来选的', async ({ page }) => {
  await page.goto('/?view=whack-stats')
  const mouse = classRow(page, '老鼠')

  /** 展开老鼠看「每一只」，再收起它回来看。 */
  async function openAndClose(after: { value: string; count: number }) {
    await tab(page, '每类要打几下').click()
    await mouse.click()
    await expect(mouse).toHaveAttribute('aria-expanded', 'true')
    await tab(page, '每一只').click()
    await expect(typeSelect(page)).toHaveValue('class:老鼠')
    await expect(listed(page)).toHaveCount(10)
    await expect(listed(page).filter({ hasNotText: '老鼠' })).toHaveCount(0)

    await tab(page, '每类要打几下').click()
    await mouse.click()
    await expect(mouse).toHaveAttribute('aria-expanded', 'false')
    await tab(page, '每一只').click()
    await expect(typeSelect(page)).toHaveValue(after.value)
    await expect(listed(page)).toHaveCount(after.count)
  }

  // 没在「每一只」里选过：回到一开始的全部大怪
  await openAndClose({ value: 'kind:boss', count: BOSSES.length })
  // 在这里选过全部类型：回到全部类型
  await typeSelect(page).selectOption({ label: '全部类型' })
  await openAndClose({ value: '', count: 23 })
})

/** 又判定的一只老鼠（我们打掉的）：id 比样本里的都大，点了几下就是它的 id，拿来认是哪一只。 */
const mouse = (id: number): WhackEventWire => ({ ...WHACK_EVENTS[0], id, clicks: id })
/** 「每一只」列出来的每一只点了几下，从上到下。 */
const clicksListed = (page: Page) => page.locator('.ws-events tbody tr td:nth-child(6)')
/** from、from − 1 … to，写成页面上的字。 */
const numbers = (from: number, to: number) => Array.from({ length: from - to + 1 }, (_, index) => String(from - index))
const showMore = (page: Page) => page.getByRole('button', { name: '再看 50 只' })
const refresh = (page: Page) => page.locator('.ws-toolbar').getByRole('button', { name: '刷新' }).click()

test('点过「再看」以后刷新：往下列出来的都还在，新判定的接在最上面', async ({ page }) => {
  // 样本之后又打掉了 120 只老鼠（id 24–143）：全部小怪 138 只，分三页
  backend.whackEvents.push(...Array.from({ length: 120 }, (_, index) => mouse(24 + index)))
  await page.goto('/?view=whack-stats')
  await tab(page, '每一只').click()
  await typeSelect(page).selectOption({ label: '全部小怪' })
  await expect(clicksListed(page)).toHaveText(numbers(143, 94))

  // 没点过「再看」：刷新后照旧只列最新的一页
  backend.whackEvents.push(mouse(144))
  await refresh(page)
  await expect(clicksListed(page)).toHaveText(numbers(144, 95))

  await showMore(page).click()
  await expect(clicksListed(page)).toHaveText(numbers(144, 45))

  // 点过以后：刷新时又判定了两只，接在最上面，下面的一只不少
  backend.whackEvents.push(mouse(145), mouse(146))
  await refresh(page)
  await expect(clicksListed(page)).toHaveText(numbers(146, 45))
  // 刷新只重读最上面一页（和新判定的），往下列着的不用再读
  expect(lastQuery()?.has('before_id')).toBe(false)
  expect(lastQuery()?.get('limit')).toBe('50')

  // 「再看」接着从原来最下面那只往下：老鼠读到 24，再往下是样本里的 18 只小怪，列到底了
  await showMore(page).click()
  await expect(clicksListed(page)).toHaveCount(102 + 21 + 18)
  await expect(clicksListed(page).nth(122)).toHaveText('24')
  expect(lastQuery()?.get('before_id')).toBe('45')
  await expect(showMore(page)).toHaveCount(0)
})

test('从「发现」去看不确定的那些：它数的是所有类型，列表也列所有类型', async ({ page }) => {
  await page.goto('/?view=whack-stats')
  await page.getByRole('button', { name: /：看不确定的那些$/ }).click()
  await expect(tab(page, '每一只')).toHaveAttribute('aria-selected', 'true')
  await expect(typeSelect(page)).toHaveValue('')
  await expect(page.locator('.ws-filters').getByRole('button', { name: '不确定', exact: true }))
    .toHaveAttribute('aria-pressed', 'true')
  await expect(listed(page)).toHaveText(['狮子', '鼹鼠', '鼹鼠'])
  expect(lastQuery()?.has('kind')).toBe(false)
  expect(lastQuery()?.get('outcome')).toBe('uncertain')
})
