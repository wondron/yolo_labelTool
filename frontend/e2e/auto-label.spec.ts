import { expect, test, type Page } from '@playwright/test'
import { FakeBackend, MODEL_PATH } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  backend.classes = ['锅', 'Person']
  backend.addVideo('kitchen', 5)
  await backend.install(page)
})

const start = (page: Page) => page.getByRole('button', { name: /^开始自动标注/ })
const row = (page: Page, name: string) => page.locator('.al-videos li', { hasText: name })

test('读取模型、对应类别、标注，然后逐帧确认', async ({ page }) => {
  backend.addVideo('second', 3)
  Object.assign(backend.frame('kitchen', 4), { status: 'done' })
  await page.goto('/?view=annotate')
  await page.getByRole('button', { name: '自动标注' }).click()
  await expect(page.getByText('能识别 3 个类别')).toBeVisible()
  await expect(page.locator('.al-name')).toHaveText('person') // the same name as the class Person
  await page.getByLabel('模型的哪些类别标成锅').selectOption('cup')
  await page.getByLabel('模型的哪些类别标成锅').selectOption('bottle')
  await page.getByRole('button', { name: '不再把模型的 person 标成Person' }).click()
  await page.getByLabel('置信度').fill('0.4')
  await expect(start(page)).toHaveText('开始自动标注（7 帧）')
  await row(page, 'second').getByRole('checkbox').uncheck()
  await start(page).click()
  await expect(page.getByText('自动标注完成')).toBeVisible({ timeout: 15_000 })
  expect(backend.autoLabelRequest).toEqual({
    model_path: MODEL_PATH, confidence: 0.4, video_keys: ['kitchen'], class_map: { cup: 0, bottle: 0 },
  })
  await expect(page.getByText('处理了 4 帧：4 帧标出 4 个框，等你确认')).toBeVisible()
  await expect(row(page, 'kitchen')).toContainText('未标 0 · 待确认 4')
  await expect(page.getByRole('button', { name: '自动标注', exact: true })).toContainText('4')

  await page.locator('.al-job').getByRole('button', { name: '去检查' }).click()
  const navigation = page.getByRole('button', { name: '自动标注', exact: true })
  await expect(page.locator('rect.is-suggested')).toHaveCount(1)
  const reads = backend.frameListReads
  for (const index of [0, 1, 2, 3]) {
    await expect(page).toHaveURL(new RegExp(`video=kitchen&frame=${index}$`))
    await expect(page.locator('rect.is-suggested')).toHaveCount(1)
    await page.waitForTimeout(300)
    await page.keyboard.press('s')
    await expect(navigation).toHaveText(index < 3 ? `自动标注${3 - index}` : '自动标注') // what is left, at once
  }
  await expect(page.locator('.an-notice')).toHaveText('已经是最后一帧（当前筛选下）')
  await expect(page.getByText('已标注 5 · 共 5 帧')).toBeVisible()
  expect([0, 1, 2, 3].map(index => backend.frame('kitchen', index).status)).toEqual(Array(4).fill('done'))
  expect(backend.frameListReads).toBe(reads)
  await navigation.click()
  await expect(page.getByText('处理了 4 帧：4 帧标出 4 个框。')).toBeVisible() // nothing waits any more
})

test('模型文件不存在时说明原因，换一个路径后继续；没有类别时从模型里加', async ({ page }) => {
  backend.classes = []
  await page.goto('/?view=auto')
  const path = page.getByLabel('YOLO26 模型文件（ONNX 格式）')
  await expect(path).toHaveValue(MODEL_PATH)
  await path.fill('D:\\nope.onnx')
  await expect(start(page)).toBeDisabled()
  await expect(page.getByText('先读取模型')).toBeVisible()
  await page.getByRole('button', { name: '读取', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveText('读取模型失败：没有这个模型文件：D:\\nope.onnx')
  await path.fill(MODEL_PATH)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.getByRole('button', { name: '读取', exact: true }).click()
  await expect(page.getByText('先在「类别对应」里选择要标的类别')).toBeVisible()
  await page.getByLabel('把模型的类别加为新类别').selectOption('bottle')
  await expect(page.locator('.al-name')).toHaveText('bottle')
  expect(backend.classes).toEqual(['bottle'])
  await expect(start(page)).toBeEnabled()
})

test('停止后已标的保留；再次开始会提示待确认的要重新标', async ({ page }) => {
  await page.goto('/?view=auto')
  await start(page).click()
  await expect(page.getByText(/^已处理 1 \/ 5 帧/)).toBeVisible()
  backend.paused = true
  await expect(start(page)).toHaveCount(0)
  await expect(row(page, 'kitchen').getByRole('checkbox')).toBeDisabled()
  await expect(row(page, 'kitchen').getByRole('button', { name: '全部确认' })).toBeDisabled()
  await page.getByRole('button', { name: '停止' }).click()
  await expect(page.getByText('自动标注已停止')).toBeVisible()
  await expect(start(page)).toHaveText('开始自动标注（5 帧）')
  await expect(page.getByText(/^其中 \d 帧待确认的会重新标$/)).toBeVisible()
})

test('全部确认和清除都先问一下', async ({ page }) => {
  backend.addVideo('second', 3)
  for (const index of [0, 1]) { backend.suggest('kitchen', index); backend.suggest('second', index) }
  await page.goto('/?view=auto')
  await row(page, 'kitchen').getByRole('button', { name: '全部确认' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('还有 2 帧是模型标的、没有人看过')
  await dialog.getByRole('button', { name: '取消' }).click()
  expect(backend.frame('kitchen', 0).status).toBe('suggested')
  await row(page, 'kitchen').getByRole('button', { name: '全部确认' }).click()
  await dialog.getByRole('button', { name: '全部确认' }).click()
  await expect(dialog).toHaveCount(0)
  expect(backend.frame('kitchen', 1).status).toBe('done')
  await expect(row(page, 'kitchen')).not.toContainText('待确认')
  await row(page, 'second').getByRole('button', { name: '清除' }).click()
  await dialog.getByRole('button', { name: '清除', exact: true }).click()
  await expect(row(page, 'second')).toContainText('未标 3')
  expect(backend.frame('second', 0)).toMatchObject({ status: 'pending', boxes: [] })
})
