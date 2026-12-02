import { expect, test, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  backend.classes = ['锅', '锅铲']
  backend.addVideo('kitchen', 5)
  await backend.install(page)
})

/** The open frame's picture and boxes are there, and everything is saved. */
async function settled(page: Page, index: number) {
  await expect(page).toHaveURL(new RegExp(`frame=${index}(&|$)`))
  await expect(page.locator('.an-canvas-note')).toHaveCount(0)
  await expect(page.locator('.an-save')).toHaveText('已保存')
}

/** The picture's rectangle on the screen. */
async function picture(page: Page) {
  return (await page.getByAltText('当前帧').boundingBox())!
}

/** Drag between two points given as fractions of the picture. */
async function drag(page: Page, from: [number, number], to: [number, number]) {
  const { x, y, width, height } = await picture(page)
  await page.mouse.move(x + from[0] * width, y + from[1] * height)
  await page.mouse.down()
  await page.mouse.move(x + to[0] * width, y + to[1] * height, { steps: 5 })
  await page.mouse.up()
}

test('画框、改类别、移动、撤销，都按比例坐标自动保存', async ({ page }) => {
  await page.goto('/')
  await settled(page, 0)
  await drag(page, [0.25, 0.25], [0.5, 0.75])
  await settled(page, 0)
  const frame = backend.frame('kitchen', 0)
  expect(frame.status).toBe('done')
  const [box] = frame.boxes
  for (const [name, value] of Object.entries({ x1: 0.25, y1: 0.25, x2: 0.5, y2: 0.75 })) {
    expect(box[name as 'x1'], name).toBeCloseTo(value, 2)
  }
  expect(box.class_id).toBe(0)

  await page.keyboard.press('2') // the new box is selected
  await drag(page, [0.4, 0.5], [0.6, 0.5]) // inside the selected box: move it
  await expect.poll(() => backend.frame('kitchen', 0).boxes.map(entry => [entry.class_id, Math.round(entry.x1 * 100)])).toEqual([[1, 45]])
  await page.keyboard.press('Control+z')
  await page.keyboard.press('Control+z')
  await expect.poll(() => backend.frame('kitchen', 0).boxes.map(entry => entry.class_id)).toEqual([0])
  await page.keyboard.press('Delete')
  await expect.poll(() => backend.frame('kitchen', 0).status).toBe('pending')
})

test('在选中的框里按住 Shift 拖动，画一个新框', async ({ page }) => {
  await page.goto('/')
  await settled(page, 0)
  await drag(page, [0.1, 0.1], [0.9, 0.9])
  await page.keyboard.down('Shift')
  await drag(page, [0.4, 0.4], [0.6, 0.6])
  await page.keyboard.up('Shift')
  await expect.poll(() => backend.frame('kitchen', 0).boxes.length).toBe(2)
  await drag(page, [0.5, 0.5], [0.505, 0.5]) // a tiny slip is a click, not a box
  await page.waitForTimeout(600)
  expect(backend.frame('kitchen', 0).boxes).toHaveLength(2)
})

test('快速连按：换帧后立刻复制上一帧，连按两次无目标只标一帧', async ({ page }) => {
  await page.goto('/')
  await settled(page, 0)
  await drag(page, [0.2, 0.2], [0.4, 0.4])
  await page.keyboard.press('d')
  await page.keyboard.press('c')
  await page.keyboard.press('x') // still on the way: must not skip the frame just annotated
  await expect.poll(() => backend.frame('kitchen', 1).boxes.length).toBe(1)
  expect(backend.frame('kitchen', 1).boxes).toEqual(backend.frame('kitchen', 0).boxes)
  expect(backend.frame('kitchen', 0).status).toBe('done')

  await page.keyboard.press('d')
  await settled(page, 2)
  await page.waitForTimeout(300)
  await page.keyboard.press('n')
  await page.keyboard.press('n')
  await settled(page, 3)
  expect(backend.frame('kitchen', 2)).toMatchObject({ status: 'done', boxes: [] })
  expect(backend.frame('kitchen', 3).status).toBe('pending')
  await page.waitForTimeout(300)
  await page.keyboard.press('x')
  await settled(page, 4)
  expect(backend.frame('kitchen', 3).status).toBe('skipped')
  await expect(page.getByText('已标注 3 · 跳过 1 · 共 5 帧')).toBeVisible()
})

test('别处改过的标注不会被覆盖，重新加载后继续', async ({ page }) => {
  await page.goto('/')
  await settled(page, 0)
  const other = { class_id: 1, x1: 0.1, y1: 0.1, x2: 0.3, y2: 0.3 }
  Object.assign(backend.frame('kitchen', 0), { boxes: [other], status: 'done', version: 7 })
  await drag(page, [0.5, 0.5], [0.8, 0.8])
  await expect(page.getByRole('alert')).toContainText('已被别的窗口或工具修改')
  await page.keyboard.press('d')
  await page.waitForTimeout(300)
  await expect(page).toHaveURL(/frame=0/) // unsaved work is never left behind
  expect(backend.frame('kitchen', 0).boxes).toEqual([other])
  await page.getByRole('button', { name: '放弃我的修改并重新加载' }).click()
  await settled(page, 0)
  await expect(page.locator('.an-box')).toHaveText(/锅铲/)
})

test('后端断开时保留修改，恢复后补存', async ({ page }) => {
  await page.goto('/')
  await settled(page, 0)
  backend.offline = true
  await drag(page, [0.5, 0.5], [0.8, 0.8])
  await expect(page.locator('.an-save')).toHaveText('保存失败')
  backend.offline = false
  await page.locator('.an-main').getByRole('button', { name: '重试' }).click()
  await settled(page, 0)
  expect(backend.frame('kitchen', 0).boxes).toHaveLength(1)
})

test('刷新后回到同一帧；没有类别时提示先添加', async ({ page }) => {
  backend.classes = []
  await page.goto('/?video=kitchen&frame=3')
  await settled(page, 3)
  await page.reload()
  await settled(page, 3)
  await drag(page, [0.2, 0.2], [0.4, 0.4])
  await expect(page.locator('.an-notice')).toHaveText('先在右侧添加类别，再画框')
  await page.getByLabel('新类别名称').fill('砧板')
  await page.getByRole('button', { name: '添加', exact: true }).click()
  await expect(page.getByRole('button', { name: /^砧板/ })).toBeVisible()
  await drag(page, [0.2, 0.2], [0.4, 0.4])
  await expect.poll(() => backend.frame('kitchen', 3).boxes.length).toBe(1)
})
