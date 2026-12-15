import { expect, test, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'

// 样本（whack-data.ts）：正在点第 73 次，第 68 次有 32 张关键帧（5.3 MB），第 27 次有 411 张（66 MB）

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

const pick = (page: Page, id: number) => page.getByRole('checkbox', { name: `选中第 ${id} 次`, exact: true })
const dropButton = (page: Page) => page.getByRole('button', { name: /^只删关键帧/ })
/** 一次的那一行里「关键帧」那一格。 */
const pictures = (page: Page, id: number) =>
  page.locator('tr', { has: page.getByRole('rowheader', { name: new RegExp(`^第 ${id} 次`) }) }).locator('td').nth(5)

test('只删关键帧：勾选几次，确认后删掉它们的图片，记录留着；点击中也能删，正在进行的那一次选不了', async ({ page }) => {
  await page.goto('/?view=whack-data')
  await expect(pictures(page, 27)).toHaveText('411 张 · 66.0 MB')
  await expect(dropButton(page)).toBeDisabled() // 还没勾选
  await expect(pick(page, 73)).toBeDisabled() // 正在进行

  await pick(page, 27).check()
  await pick(page, 68).check()
  await expect(dropButton(page)).toBeEnabled()
  await expect(dropButton(page)).toHaveText('只删关键帧（443 张）…')
  // 点击中清理记录不行，只删关键帧可以
  await expect(page.getByRole('button', { name: /^清理选中的/ })).toBeDisabled()

  await dropButton(page).click()
  const dialog = page.getByRole('dialog', { name: '只删关键帧' })
  await expect(dialog).toContainText('确定删除第 27、68 次的 443 张关键帧吗？会从硬盘上删掉，腾出 71.3 MB，不进回收站，不能恢复。')
  await expect(dialog).toContainText('记录都留着')
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toHaveCount(0)
  expect(backend.whackKeyframeDeletes).toEqual([]) // 取消了什么也没删

  await dropButton(page).click()
  await dialog.getByRole('button', { name: '删除关键帧' }).click()
  await expect(dialog).toHaveCount(0)
  expect(backend.whackKeyframeDeletes).toEqual([[27, 68]])
  await expect(page.getByText('已删除 443 张关键帧，腾出 71.3 MB；记录都还在。')).toBeVisible()
  await expect(pictures(page, 27)).toHaveText('没有图片')
  await expect(pictures(page, 68)).toHaveText('没有图片')
  await expect(pick(page, 27)).not.toBeChecked() // 勾选清掉了
  await expect(dropButton(page)).toBeDisabled()
  // 记录还在：每一次照样列着
  await expect(page.getByRole('rowheader', { name: /^第 27 次/ })).toBeVisible()
})
