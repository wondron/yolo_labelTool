import { expect, test, type Page } from '@playwright/test'
import { FakeBackend, MODEL_PATH, TRAINED } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  backend.classes = ['person']
  backend.addVideo('kitchen', 4)
  for (const index of [0, 1, 2, 3]) backend.frame('kitchen', index).status = 'done'
  await backend.install(page)
})

const panel = (page: Page) => page.getByRole('region', { name: '训练与导出', exact: true })
const status = (page: Page) => page.getByRole('region', { name: '训练与导出进度' })
const modelPath = (page: Page) => page.getByLabel('YOLO26 模型文件（ONNX 格式）')

test('先生成数据集再训练；别的页面上能看到进度和结束；一键导出，再一键用于自动标注', async ({ page }) => {
  backend.trainPaused = true
  await page.goto('/?view=dataset')
  await expect(panel(page)).toContainText('开始训练前会按上面勾选的视频和右侧的划分方式生成数据集')
  await panel(page).getByLabel('训练轮数').fill('3')
  await panel(page).getByRole('button', { name: '生成数据集并训练' }).click()

  await expect(status(page)).toContainText('正在启动训练')
  expect(backend.datasetRequest).toEqual({ video_keys: ['kitchen'], split: 'time', val_ratio: 0.2 })
  // 输出位置固定为 runs/train、同名覆盖，由后端决定：project / name / exist_ok 不再发送
  expect(backend.trainRequests).toEqual([{ data: TRAINED.yaml, epochs: 3, device: '0', model: null, imgsz: 640, batch: null }])
  await expect(panel(page)).toContainText('用刚生成的数据集：训练集 4 张')
  await expect(panel(page).getByLabel('训练轮数')).toBeDisabled()
  backend.stepTrain()
  backend.stepTrain()
  await expect(status(page)).toContainText('第 1 / 3 轮')

  // On another page the top bar and the browser tab tell how far it is
  await page.getByRole('button', { name: '标注工作台' }).click()
  await expect(page.getByRole('button', { name: /^正在训练，第 1\/3 轮/ })).toBeVisible()
  await expect(page).toHaveTitle('训练 1/3 · YOLO26 视频标注')
  await expect(page.getByRole('button', { name: '生成数据集', exact: true }).locator('.nav-running')).toHaveCount(1)
  backend.trainPaused = false
  const notice = page.getByRole('button', { name: /^训练完成/ })
  await expect(notice).toBeVisible({ timeout: 15_000 })
  await expect(page).toHaveTitle('训练完成 · YOLO26 视频标注')
  await notice.click()

  await expect(page).toHaveURL(/view=dataset/)
  await expect(page).toHaveTitle('YOLO26 视频标注')
  await expect(status(page)).toContainText('训练完成')
  await expect(status(page)).toContainText(TRAINED.best)
  await expect(page.getByRole('button', { name: /^训练完成/ })).toHaveCount(0) // seen
  await status(page).getByRole('button', { name: '导出 ONNX' }).click()
  await expect(status(page)).toContainText('导出完成', { timeout: 10_000 })
  expect(backend.exportRequests).toEqual([{ model: TRAINED.best, imgsz: 640, simplify: false }])
  await expect(status(page)).toContainText(TRAINED.onnx)

  await status(page).getByRole('button', { name: '用它自动标注' }).click()
  await expect(page).toHaveURL(/view=auto/)
  await expect(modelPath(page)).toHaveValue(TRAINED.onnx)
  await expect(page.locator('.al-model-ok')).toHaveText('best.onnx · 能识别 3 个类别')
  // Still the one picked after a look elsewhere
  await page.getByRole('button', { name: '类别配置' }).click()
  await page.getByRole('button', { name: '自动标注', exact: true }).click()
  await expect(modelPath(page)).toHaveValue(TRAINED.onnx)
})

test('停止训练要先确认；日志没有颜色码，也不会因为停止而重复', async ({ page }) => {
  backend.trainPaused = true
  await page.goto('/?view=dataset')
  await page.getByRole('button', { name: '生成数据集（4 张）' }).click()
  await expect(panel(page)).toContainText('用刚生成的数据集：训练集 4 张')
  await panel(page).getByRole('button', { name: '开始训练', exact: true }).click()
  backend.stepTrain()
  backend.stepTrain()
  await expect(status(page)).toContainText('第 1 / 100 轮')

  await status(page).getByRole('button', { name: '停止' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('已经训练到第 1 / 100 轮')
  await expect(dialog).toContainText('目前还没有写出权重')
  await dialog.getByRole('button', { name: '继续训练' }).click()
  expect(backend.cancelRequests).toBe(0)
  await status(page).getByRole('button', { name: '停止' }).click()
  await dialog.getByRole('button', { name: '停止训练' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(status(page)).toContainText('正在停止训练')
  expect(backend.cancelRequests).toBe(1)
  backend.trainPaused = false
  await expect(status(page)).toContainText('训练已停止')
  await expect(status(page)).toContainText('还没有写出权重')

  await status(page).getByRole('button', { name: /^日志/ }).click()
  const log = status(page).getByLabel('训练与导出日志')
  await expect(log).toContainText('Ultralytics: starting train')
  const text = (await log.textContent())!
  expect(text).not.toContain('\u001b')
  expect(text.split('\n').filter(line => line.includes('1/100'))).toHaveLength(1)
})

test('训练参数离开页面、刷新后都还在；出错时说原因并展开日志', async ({ page }) => {
  backend.trainFailure = { lines: ['\u001b[31mERROR:\u001b[0m CUDA out of memory'], error: '任务失败：CUDA out of memory' }
  await page.goto('/?view=dataset')
  await panel(page).getByLabel('训练轮数').fill('7')
  await panel(page).getByLabel('设备').fill('cpu')
  await page.getByRole('button', { name: '视频数据' }).click()
  await page.getByRole('button', { name: '生成数据集', exact: true }).click()
  await expect(panel(page).getByLabel('训练轮数')).toHaveValue('7')
  await page.reload()
  await expect(panel(page).getByLabel('设备')).toHaveValue('cpu')
  await panel(page).getByLabel('训练轮数').fill('')
  await expect(panel(page).getByRole('alert')).toHaveText('训练轮数至少为 1')
  await expect(panel(page).getByRole('button', { name: '生成数据集并训练' })).toBeDisabled()
  await panel(page).getByLabel('训练轮数').fill('7')

  await panel(page).getByRole('button', { name: '生成数据集并训练' }).click()
  await expect(status(page)).toContainText('训练出错', { timeout: 10_000 })
  await expect(status(page)).toContainText('任务失败：CUDA out of memory')
  await expect(status(page).getByLabel('训练与导出日志')).toContainText('ERROR: CUDA out of memory')
  expect(backend.trainRequests[0]).toMatchObject({ epochs: 7, device: 'cpu' })
})

test('设为默认模型要先确认，之后用默认模型自动标注', async ({ page }) => {
  backend.exported()
  await page.goto('/?view=dataset')
  await expect(status(page)).toContainText('导出完成')
  await status(page).getByRole('button', { name: '设为默认模型' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText(TRAINED.defaultModel)
  await dialog.getByRole('button', { name: '设为默认模型' }).click()
  await expect(dialog).toHaveCount(0)
  expect(backend.applyRequests).toEqual([{ onnx_path: TRAINED.onnx, update_workspace_model_path: true }])
  await expect(status(page)).toContainText('已设为默认模型 yolo26.onnx，原来的备份为 yolo26.onnx.bak')
  await expect(status(page).getByRole('button', { name: '设为默认模型' })).toHaveCount(0)
  await status(page).getByRole('button', { name: '用它自动标注' }).click()
  await expect(modelPath(page)).toHaveValue(TRAINED.defaultModel)
})

test('自动标注页：刚导出的模型一键换用；读不到模型时指去训练', async ({ page }) => {
  backend.exported()
  await page.goto('/?view=auto')
  await expect(modelPath(page)).toHaveValue(MODEL_PATH)
  await expect(page.getByText('还没有模型？')).toHaveCount(0)
  await page.getByRole('button', { name: /^刚导出的/ }).click()
  await expect(modelPath(page)).toHaveValue(TRAINED.onnx)
  await expect(page.locator('.al-model-ok')).toContainText('best.onnx')
  await expect(page.getByRole('button', { name: /^刚导出的/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^默认/ })).toBeVisible()

  await modelPath(page).fill('D:\\nope.onnx')
  await page.getByRole('button', { name: '读取', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('没有这个模型文件')
  await expect(page.getByText('还没有模型？')).toBeVisible()
  await page.getByRole('button', { name: '去训练' }).click()
  await expect(page).toHaveURL(/view=dataset/)
})
