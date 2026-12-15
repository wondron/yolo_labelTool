import { expect, test, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'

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
