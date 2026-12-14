import { expect, test, type Page } from '@playwright/test'
import { FakeBackend, MODEL_PATH, TRAINED } from './fake-backend'

let backend: FakeBackend

const POT = { class_id: 0, x1: 0.1, y1: 0.2, x2: 0.4, y2: 0.6 }
const SPOON = { class_id: 1, x1: 0.5, y1: 0.2, x2: 0.8, y2: 0.6 }

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  backend.classes = ['锅', '铲子']
  backend.addVideo('kitchen', 5)
  backend.addVideo('second', 3)
  // 人标过的帧：kitchen 的 0–3、second 的 0；其余的没标，不比
  for (const index of [0, 1, 2, 3]) Object.assign(backend.frame('kitchen', index), { status: 'done', boxes: [POT, SPOON] })
  Object.assign(backend.frame('second', 0), { status: 'done', boxes: [POT] })
  // 模型和标注对不上的三帧
  backend.checkFindings = [
    {
      video_key: 'kitchen', index: 1, score: 0.9, changed: false,
      differences: [{ kind: 'class', label: POT, found: { ...POT, class_id: 1, confidence: 0.9 }, iou: 0.95 }],
    },
    {
      video_key: 'kitchen', index: 3, score: 1.8, changed: false,
      differences: [
        { kind: 'missing', label: null, found: { class_id: 1, x1: 0.6, y1: 0.65, x2: 0.9, y2: 0.95, confidence: 0.8 }, iou: null },
        { kind: 'extra', label: SPOON, found: null, iou: null },
      ],
    },
    {
      video_key: 'second', index: 0, score: 0.7, changed: true,
      differences: [{ kind: 'shifted', label: POT, found: { ...POT, x2: 0.9, confidence: 0.85 }, iou: 0.3 }],
    },
  ]
  await backend.install(page)
})

const start = (page: Page) => page.getByRole('button', { name: /^(开始检查|重新检查)/ })
const cards = (page: Page) => page.locator('.lc-card')
const names = (page: Page) => page.locator('.lc-card code')

test('用模型检查已标注的帧：对不上的按差得多少列出来，按种类、类别、视频筛选，放大看，再去标注工作台改', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '标注质检', exact: true }).click()
  await expect(page.getByLabel('YOLO26 模型文件（ONNX 格式）')).toHaveValue(MODEL_PATH)
  await expect(start(page)).toHaveText('开始检查（5 帧）')
  await page.getByLabel('重叠阈值').fill('0.6')
  await start(page).click()
  await expect(page.locator('.lc-job')).toContainText('检查完成', { timeout: 15_000 })
  expect(backend.checkRequest).toEqual({ model_path: MODEL_PATH, confidence: 0.25, iou: 0.6, video_keys: ['second', 'kitchen'] })
  await expect(page.locator('.lc-job')).toContainText('比了 5 帧：3 帧和模型对不上（60%）。')

  // 汇总：四种差异各一处；按类别记在标注的那一类上（漏标记在模型说的那一类上）
  const summary = page.getByRole('region', { name: '检查的汇总' })
  await expect(summary.locator('.lc-figure')).toContainText(['5帧', '3帧', '1处', '1处', '1处', '1处'])
  // 列：类别、标注框、漏标、多标、类别不同、没对齐、合计
  await expect(summary.locator('tbody tr').nth(0).locator('th, td')).toHaveText(['锅', '5', '0', '0', '1', '1', '2'])
  await expect(summary.locator('tbody tr').nth(1).locator('th, td')).toHaveText(['铲子', '4', '1', '1', '0', '0', '2'])

  // 差得多的在前；检查之后改过的帧有提醒
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001', 'second_000000'])
  await expect(cards(page).first()).toContainText('漏标模型找到「铲子」（置信度 0.80），标注里没有')
  await expect(cards(page).first()).toContainText('多标标注了「铲子」，模型没找到')
  await expect(cards(page).nth(1)).toContainText('类别不同标注是「锅」，模型说是「铲子」（置信度 0.90）')
  await expect(cards(page).nth(2)).toContainText('没对齐「锅」的框没对齐：重叠只有 0.30')
  await expect(cards(page).nth(2)).toContainText('检查之后这一帧的标注改过了')
  await expect(page.locator('.lc-pager span')).toHaveText('第 1–3 帧，共 3 帧')
  // 图上只画对不上的框：标注的框实线、模型的框虚线，一处差异一个编号
  await expect(cards(page).first().locator('svg rect.lc-box:not(.lc-box-found)')).toHaveCount(1)
  await expect(cards(page).first().locator('svg rect.lc-box-found')).toHaveCount(1)
  await expect(cards(page).first().locator('.lc-tag')).toHaveText(['1', '2'])

  // 只看一种差异
  const kinds = page.getByRole('group', { name: '差异' })
  await kinds.getByRole('button', { name: '多标' }).click()
  await expect(names(page)).toHaveText(['kitchen_000003'])
  await kinds.getByRole('button', { name: '全部' }).click()
  await expect(cards(page)).toHaveCount(3)
  // 点表里的数：只看这一类的这种差异
  await summary.getByTitle('只看「锅」没对齐的帧').click()
  await expect(names(page)).toHaveText(['second_000000'])
  await expect(kinds.getByRole('button', { name: '没对齐' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: '清除筛选' }).click()
  await page.locator('.lc-select', { hasText: '全部视频' }).locator('select').selectOption('kitchen')
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001'])
  await kinds.getByRole('button', { name: '没对齐' }).click()
  await expect(page.getByText('没有符合筛选的帧。')).toBeVisible()
  await page.getByRole('button', { name: '清除筛选' }).click()
  await expect(cards(page)).toHaveCount(3)

  // 放大看，上一帧、下一帧，再去标注工作台改
  await page.getByRole('button', { name: '放大看 kitchen_000003' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('heading')).toHaveText('kitchen_000003')
  await expect(dialog.getByRole('button', { name: '上一帧' })).toBeDisabled()
  await dialog.getByRole('button', { name: '下一帧' }).click()
  await expect(dialog.getByRole('heading')).toHaveText('kitchen_000001')
  await expect(dialog).toContainText('标注是「锅」，模型说是「铲子」')
  await dialog.getByRole('button', { name: '去标注工作台改这一帧' }).click()
  await expect(page).toHaveURL(/video=kitchen&frame=1$/)

  // 回来时结果还在（在后端那里）
  await page.getByRole('button', { name: '标注质检', exact: true }).click()
  await expect(cards(page)).toHaveCount(3)
  await expect(start(page)).toHaveText('重新检查（5 帧）')
})

test('检查进行中列出已经比出来的，停止后留着；别的页面上也看得到进度', async ({ page }) => {
  await page.goto('/?view=check')
  await page.locator('.lc-videos li', { hasText: 'second' }).getByRole('checkbox').uncheck()
  await expect(start(page)).toHaveText('开始检查（4 帧）')
  backend.checkHoldAt = 2
  await start(page).click()
  await expect(page.locator('.lc-job')).toContainText('已比 2 / 4 帧，1 帧和模型对不上。')
  // 进行中不能改设置
  await expect(page.getByLabel('YOLO26 模型文件（ONNX 格式）')).toBeDisabled()
  await expect(page.getByRole('button', { name: '正在检查…' })).toBeDisabled()
  await expect(names(page)).toHaveText(['kitchen_000001'])
  // 换到别的页面：顶栏有进度，点它回来
  await page.getByRole('button', { name: '视频数据' }).click()
  await page.getByRole('button', { name: '正在做标注质检，已比 2 / 4 帧，查看' }).click()
  await expect(page.locator('.lc-job')).toContainText('已比 2 / 4 帧')

  await page.getByRole('button', { name: '停止' }).click()
  await expect(page.locator('.lc-job')).toContainText('检查已停止')
  await expect(page.locator('.lc-job')).toContainText('比了 2 / 4 帧：1 帧和模型对不上（50%）。')
  await expect(names(page)).toHaveText(['kitchen_000001'])
  expect(backend.checkRequest?.video_keys).toEqual(['kitchen'])
  // 没再动勾选：默认还是上次检查的那个视频
  await expect(page.locator('.lc-videos li', { hasText: 'second' }).getByRole('checkbox')).not.toBeChecked()
  await expect(start(page)).toHaveText('重新检查（4 帧）')
})

test('模型文件不存在时说明原因；刚导出的模型一键换用；自动标注在跑时先不让开始', async ({ page }) => {
  backend.exported()
  await page.goto('/?view=check')
  const path = page.getByLabel('YOLO26 模型文件（ONNX 格式）')
  await path.fill('D:\\nope.onnx')
  await start(page).click()
  await expect(page.getByRole('alert')).toHaveText('开始标注质检失败：没有这个模型文件：D:\\nope.onnx')
  expect(backend.checkJob).toBeNull()

  await page.getByRole('button', { name: /^刚导出的/ }).click()
  await expect(path).toHaveValue(TRAINED.onnx)
  // 换上的那个不再列在「换用」里
  await expect(page.getByRole('button', { name: /^刚导出的/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^自动标注用的/ })).toBeVisible()
  await path.fill('')
  await expect(start(page)).toBeDisabled()
  await expect(page.getByText('先填模型文件的路径')).toBeVisible()
  await page.getByRole('button', { name: /^刚导出的/ }).click()
  await expect(start(page)).toBeEnabled()

  // 自动标注在用显卡：说明原因，按钮点不了
  backend.job = { status: 'running', device: 'CPU', video_keys: ['kitchen'], total: 1, done: 0, labelled: 0, boxes: 0, error: null }
  backend.paused = true
  await page.reload()
  await expect(page.getByText('自动标注正在进行：等它完成或先停止，再来检查。')).toBeVisible()
  await expect(start(page)).toBeDisabled()
})
