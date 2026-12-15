import { expect, test } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

test('一次多选视频，逐个上传，不支持的文件说明原因', async ({ page }) => {
  await page.goto('/?view=annotate')
  await page.getByRole('button', { name: '导入视频' }).click()
  const video = (name: string) => ({ name, mimeType: 'video/mp4', buffer: Buffer.from('video') })
  await page.getByLabel('选择要导入的视频').setInputFiles([video('第一段.mp4'), video('第二段.mov'), video('说明.txt')])
  await expect(page.getByRole('alert')).toContainText('说明.txt：不是支持的视频格式')
  await page.getByRole('button', { name: '2 秒', exact: true }).click()
  await page.getByRole('button', { name: '开始上传并抽帧' }).click()
  await expect(page.getByText('新增 3 帧')).toHaveCount(2)
  expect(backend.uploads).toEqual([
    { name: '第一段.mp4', interval: '2', bytes: 5 },
    { name: '第二段.mov', interval: '2', bytes: 5 },
  ])
  await page.locator('.mg-card', { hasText: '第一段.mp4' }).getByRole('button', { name: '去标注' }).click()
  await expect(page.getByLabel('选择视频')).toHaveValue('第一段')
})

test('间隔不合理时不能开始上传', async ({ page }) => {
  await page.goto('/?view=import')
  await page.getByLabel('选择要导入的视频').setInputFiles([{ name: 'a.mp4', mimeType: 'video/mp4', buffer: Buffer.from('x') }])
  const start = page.getByRole('button', { name: '开始上传并抽帧' })
  await expect(start).toBeEnabled()
  for (const value of ['0', '', '9999']) {
    await page.getByLabel('每隔几秒抽一帧').fill(value)
    await expect(start).toBeDisabled()
  }
})

test('生成数据集：选择视频和划分方式，给出警告和训练命令', async ({ page }) => {
  backend.classes = ['锅', '锅铲']
  backend.addVideo('first', 4)
  backend.addVideo('second', 4)
  backend.frame('first', 0).status = 'done'
  backend.frame('second', 1).status = 'done'
  backend.suggest('second', 2)
  await page.goto('/?view=dataset')
  await expect(page.getByText('还有 1 帧自动标注没有确认，不会放进数据集。')).toBeVisible()
  await expect(page.getByRole('button', { name: '生成数据集（2 张）' })).toBeEnabled()
  await page.getByRole('checkbox', { name: /second/ }).uncheck()
  await page.getByRole('button', { name: '按视频' }).click()
  await page.getByRole('button', { name: '生成数据集（1 张）' }).click()
  await expect(page.getByText('「锅」 在验证集里没有框')).toBeVisible()
  await expect(page.locator('.mg-command code').first()).toHaveText('yolo detect train model=yolo26n.pt data="D:\\datasets\\kitchen\\data.yaml" epochs=100 imgsz=640')
  expect(backend.datasetRequest).toEqual({ video_keys: ['first'], split: 'video', val_ratio: 0.2 })
})

test('后端没有启动时说明怎么启动，启动后自动恢复', async ({ page }) => {
  backend.offline = true
  await page.goto('/?view=annotate')
  await expect(page.getByRole('alert')).toContainText('python main.py')
  backend.offline = false
  await expect(page.getByText('还没有可以标注的帧')).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('打开网页先是「打地鼠」页；以前只带视频和帧号的地址照旧打开标注工作台', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('button', { name: '打地鼠', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page).toHaveURL(/\/\?view=whack$/)

  // 以前标注工作台的地址不写 view
  await page.goto('/?video=kitchen&frame=3')
  await expect(page.getByRole('button', { name: '标注工作台', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page).toHaveURL(/\/\?view=annotate&video=kitchen&frame=3$/)
})
