import { expect, test, type Page } from '@playwright/test'
import { FakeBackend, MODEL_PATH, TRAINED } from './fake-backend'

let backend: FakeBackend

const POT = { class_id: 0, x1: 0.1, y1: 0.2, x2: 0.4, y2: 0.6 }
const SPOON = { class_id: 1, x1: 0.5, y1: 0.2, x2: 0.8, y2: 0.6 }
/** 模型在 kitchen 第 3 帧多找到的那个铲子：按模型改时加进标注的就是它。 */
const ADDED = { class_id: 1, x1: 0.6, y1: 0.65, x2: 0.9, y2: 0.95 }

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
      video_key: 'kitchen', index: 1, score: 0.9,
      differences: [{ kind: 'class', label: POT, found: { ...POT, class_id: 1, confidence: 0.9 }, iou: 0.95 }],
    },
    {
      video_key: 'kitchen', index: 3, score: 1.8,
      differences: [
        { kind: 'missing', label: null, found: { ...ADDED, confidence: 0.8 }, iou: null },
        { kind: 'extra', label: SPOON, found: null, iou: null },
      ],
    },
    {
      video_key: 'second', index: 0, score: 0.7,
      differences: [{ kind: 'shifted', label: POT, found: { ...POT, x2: 0.9, confidence: 0.85 }, iou: 0.3 }],
    },
  ]
  await backend.install(page)
})

const start = (page: Page) => page.getByRole('button', { name: /^(开始检查|重新检查)/ })
const cards = (page: Page) => page.locator('.lc-card')
const names = (page: Page) => page.locator('.lc-card code')
/** 列表上方那一句：对不上的帧里还有多少没处理。 */
const left = (page: Page) => page.locator('.lc-left')

/** 打开质检页，把五帧都检查完：三帧对不上，差得多的在前是 kitchen_000003、kitchen_000001、second_000000。 */
async function checked(page: Page) {
  await page.goto('/?view=check')
  await start(page).click()
  await expect(page.locator('.lc-job')).toContainText('检查完成', { timeout: 15_000 })
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001', 'second_000000'])
}

test('用模型检查已标注的帧：对不上的按差得多少列出来，按种类、类别、视频筛选，放大看，再去标注工作台改', async ({ page }) => {
  await page.goto('/?view=annotate')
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

  // 差得多的在前；每一处后面写着按模型改会怎么改
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001', 'second_000000'])
  await expect(left(page)).toHaveText('3 帧都还没处理')
  await expect(cards(page).first()).toContainText('漏标模型找到「铲子」（置信度 0.80），标注里没有')
  await expect(cards(page).first()).toContainText('多标标注了「铲子」，模型没找到')
  await expect(cards(page).first().locator('.lc-act-apply')).toHaveText(['加上', '删掉'])
  await expect(cards(page).nth(1)).toContainText('类别不同标注是「锅」，模型说是「铲子」（置信度 0.90）')
  await expect(cards(page).nth(1).locator('.lc-act-apply')).toHaveText('改成「铲子」')
  await expect(cards(page).nth(2)).toContainText('没对齐「锅」的框没对齐：重叠只有 0.30')
  await expect(cards(page).nth(2).locator('.lc-act-apply')).toHaveText('用模型的框')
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
  await expect(dialog.locator('.lc-place')).toHaveText('第 1 / 3 帧')
  await expect(dialog.getByRole('button', { name: '上一帧' })).toBeDisabled()
  await dialog.getByRole('button', { name: '下一帧' }).click()
  await expect(dialog.getByRole('heading')).toHaveText('kitchen_000001')
  await expect(dialog).toContainText('标注是「锅」，模型说是「铲子」')
  await dialog.getByRole('button', { name: '去标注工作台改这一帧' }).click()
  await expect(page).toHaveURL(/video=kitchen&frame=1$/)

  // 顶栏的按钮回去：还在刚才那一帧，接着放大看；结果还在（在后端那里）
  await page.getByRole('button', { name: '回到标注质检' }).click()
  await expect(dialog.getByRole('heading')).toHaveText('kitchen_000001')
  await page.keyboard.press('Escape')
  await expect(cards(page)).toHaveCount(3)
  await expect(cards(page).nth(1)).toHaveClass(/lc-card-marked/)
  await expect(start(page)).toHaveText('重新检查（5 帧）')
})

test('每一处差异直接按模型改，或标明不改，都能撤销；处理过的留在原位，可以只看没处理的', async ({ page }) => {
  await checked(page)
  const [first, second] = [cards(page).nth(0), cards(page).nth(1)]

  // 一帧里的两处一起按模型改：漏标的加上，多标的删掉
  await first.getByRole('button', { name: '全部按模型改' }).click()
  await expect(first.locator('.lc-handled')).toHaveText(['已加上', '已删掉'])
  await expect(first).toContainText('处理过了')
  await expect(first).toHaveClass(/lc-card-done/)
  await expect(left(page)).toHaveText('还有 2 帧没处理（共 3 帧）')
  expect(backend.frame('kitchen', 3).boxes).toEqual([POT, ADDED])
  expect(backend.checkChanges.at(-1)).toEqual({ key: 'kitchen', index: 3, action: 'apply' })

  // 撤销其中一处：删掉的那个框回来了
  await first.getByRole('button', { name: '撤销第 2 处' }).click()
  await expect(left(page)).toHaveText('3 帧都还没处理')
  expect(backend.frame('kitchen', 3).boxes).toEqual([POT, ADDED, SPOON])
  expect(backend.checkChanges.at(-1)).toEqual({ key: 'kitchen', index: 3, action: 'undo', differences: [1] })
  // 这一处标注没错：标明不改，标注不动
  await first.getByRole('button', { name: '不改', exact: true }).click()
  await expect(first.locator('.lc-handled')).toHaveText(['已加上', '没改'])
  await expect(left(page)).toHaveText('还有 2 帧没处理（共 3 帧）')
  expect(backend.frame('kitchen', 3).boxes).toEqual([POT, ADDED, SPOON])

  // 类别不同的改成模型说的，位置不动
  await second.getByRole('button', { name: '改成「铲子」' }).click()
  await expect(second.locator('.lc-handled')).toHaveText('已改成「铲子」')
  await expect(left(page)).toHaveText('还有 1 帧没处理（共 3 帧）')
  expect(backend.frame('kitchen', 1).boxes).toEqual([{ ...POT, class_id: 1 }, SPOON])

  // 处理过的留在原位；可以只看没处理的
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001', 'second_000000'])
  await page.getByLabel('只看没处理的').check()
  await expect(names(page)).toHaveText(['second_000000'])
  // 没对齐的换成模型的框；处理完它还留在这一页上，不会突然跳走
  await cards(page).first().getByRole('button', { name: '用模型的框' }).click()
  await expect(cards(page).first().locator('.lc-handled')).toHaveText('已换成模型的框')
  await expect(left(page)).toHaveText('3 帧都处理过了')
  expect(backend.frame('second', 0).boxes).toEqual([{ ...POT, x2: 0.9 }])
  await expect(names(page)).toHaveText(['second_000000'])

  // 处理到哪儿了记在后端：刷新页面还在
  await page.reload()
  await expect(page.locator('.lc-card-done')).toHaveCount(3)
  await expect(left(page)).toHaveText('3 帧都处理过了')
  await page.getByLabel('只看没处理的').check()
  await expect(page.getByText('对不上的帧都处理过了。去掉「只看没处理的」可以再看它们。')).toBeVisible()
})

test('放大看着用键盘一帧一帧处理：A 按模型改、S 不改，做完就到下一帧', async ({ page }) => {
  await checked(page)
  await page.getByRole('button', { name: '放大看 kitchen_000003' }).click()
  const dialog = page.getByRole('dialog')
  const title = dialog.getByRole('heading')
  await expect(title).toHaveText('kitchen_000003')

  await page.keyboard.press('a')
  await expect(title).toHaveText('kitchen_000001')
  expect(backend.frame('kitchen', 3).boxes).toEqual([POT, ADDED])
  await page.keyboard.press('s')
  await expect(title).toHaveText('second_000000')
  expect(backend.frame('kitchen', 1).boxes).toEqual([POT, SPOON]) // 不改：标注没动

  // 回头看：处理过的写着怎么处理的，可以撤销了重来
  await page.keyboard.press('ArrowLeft')
  await expect(title).toHaveText('kitchen_000001')
  await expect(dialog.locator('.lc-handled')).toHaveText('没改')
  await dialog.getByRole('button', { name: '撤销第 1 处' }).click()
  await expect(dialog.locator('.lc-act-apply')).toHaveText('改成「铲子」')
  await page.keyboard.press('a')
  await expect(title).toHaveText('second_000000')
  expect(backend.frame('kitchen', 1).boxes).toEqual([{ ...POT, class_id: 1 }, SPOON])

  // 最后一帧：处理完留在这一帧上
  await page.keyboard.press('s')
  await expect(dialog.locator('.lc-handled')).toHaveText('没改')
  await expect(title).toHaveText('second_000000')
  await expect(dialog.getByRole('button', { name: '下一帧' })).toBeDisabled()
  await page.keyboard.press('Escape')
  await expect(left(page)).toHaveText('3 帧都处理过了')
  await expect(page.locator('.lc-card-done')).toHaveCount(3)
  expect(backend.checkChanges.map(({ index, action }) => [index, action]))
    .toEqual([[3, 'apply'], [1, 'keep'], [1, 'undo'], [1, 'apply'], [0, 'keep']])
})

test('去标注工作台改一帧再回来：筛选和位置都还在，改好了的不用重新检查就看得出来', async ({ page }) => {
  await checked(page)
  const video = page.locator('.lc-select', { hasText: '全部视频' }).locator('select')
  await video.selectOption('kitchen')
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001'])

  // 多标的那个框，自己去删
  await cards(page).first().getByRole('button', { name: '去标注工作台改这一帧' }).click()
  await expect(page).toHaveURL(/video=kitchen&frame=3$/)
  await expect(page.locator('.an-label')).toHaveText(['锅', '铲子'])
  const { x, y, width, height } = (await page.getByAltText('当前帧').boundingBox())!
  await page.mouse.click(x + 0.65 * width, y + 0.4 * height)
  await page.keyboard.press('Delete')
  await expect.poll(() => backend.frame('kitchen', 3).boxes).toEqual([POT])
  await page.getByRole('button', { name: '回到标注质检' }).click()

  // 还是只看 kitchen 的；刚才那一帧描了边，删掉的那一处不再列，剩下的还在
  await expect(video).toHaveValue('kitchen')
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001'])
  await expect(cards(page).first()).toHaveClass(/lc-card-marked/)
  await expect(cards(page).first().locator('.lc-diffs li')).toHaveText([/^1漏标/])
  await expect(left(page)).toHaveText('3 帧都还没处理')
  await expect(page.getByRole('button', { name: '回到标注质检' })).toHaveCount(0)

  // 剩下的一处在这里按模型改。标注工作台还开着这一帧：回去看到的是改过的，接着改也存得上
  await cards(page).first().getByRole('button', { name: '加上' }).click()
  await expect(cards(page).first()).toContainText('处理过了')
  await expect(left(page)).toHaveText('还有 2 帧没处理（共 3 帧）')
  await page.getByRole('button', { name: '标注工作台', exact: true }).click()
  await expect(page.locator('.an-label')).toHaveText(['锅', '铲子'])
  await page.mouse.click(x + 0.75 * width, y + 0.8 * height)
  await page.keyboard.press('1')
  await expect.poll(() => backend.frame('kitchen', 3).boxes).toEqual([POT, { ...ADDED, class_id: 0 }])
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.locator('.an-save')).toHaveText('已保存')
})

test('在标注工作台把一帧改好了、或跳过了：回来时写明，没有可处理的', async ({ page }) => {
  await checked(page)
  // 类别标错的那一帧，在标注工作台把类别改对
  await cards(page).nth(1).getByRole('button', { name: '去标注工作台改这一帧' }).click()
  await expect(page.locator('.an-label')).toHaveText(['锅', '铲子'])
  const { x, y, width, height } = (await page.getByAltText('当前帧').boundingBox())!
  await page.mouse.click(x + 0.25 * width, y + 0.4 * height)
  await page.keyboard.press('2')
  await expect.poll(() => backend.frame('kitchen', 1).boxes.map(box => box.class_id)).toEqual([1, 1])
  await page.getByRole('button', { name: '回到标注质检' }).click()
  await expect(cards(page).nth(1)).toContainText('这一帧的标注改过了，现在和模型对得上。')
  await expect(cards(page).nth(1)).toHaveClass(/lc-card-done/)
  await expect(left(page)).toHaveText('还有 2 帧没处理（共 3 帧）')

  // 另一帧跳过了：不再是已标注的帧
  await cards(page).nth(2).getByRole('button', { name: '去标注工作台改这一帧' }).click()
  await expect(page).toHaveURL(/video=second&frame=0$/)
  await expect(page.locator('.an-label')).toHaveText(['锅'])
  await page.waitForTimeout(300) // 刚换到这一帧时按的键不算：要看够一会儿
  await page.keyboard.press('x')
  await expect.poll(() => backend.frame('second', 0).status).toBe('skipped')
  await page.getByRole('button', { name: '回到标注质检' }).click()
  await expect(cards(page).nth(2)).toContainText('这一帧已经删掉、跳过，或标注读不出来了：这里没有可处理的。')
  await expect(cards(page).nth(2).getByRole('button', { name: '去标注工作台改这一帧' })).toHaveCount(0)
  await expect(left(page)).toHaveText('还有 1 帧没处理（共 3 帧）')
})

test('只看没处理的时放大看着一路按 S：翻到下一页不漏帧', async ({ page }) => {
  // 26 帧对不上，一页 24 帧
  backend.addVideo('many', 30)
  for (let index = 0; index < 30; index += 1) Object.assign(backend.frame('many', index), { status: 'done', boxes: [POT] })
  backend.checkFindings = Array.from({ length: 26 }, (_, index) => ({
    video_key: 'many', index, score: 1 - index / 100, differences: [{ kind: 'extra' as const, label: POT, found: null, iou: null }],
  }))
  backend.checkStride = 40
  await page.goto('/?view=check')
  await start(page).click()
  await expect(page.locator('.lc-job')).toContainText('检查完成', { timeout: 15_000 })
  await expect(left(page)).toHaveText('26 帧都还没处理')
  await page.getByLabel('只看没处理的').check()
  await expect(page.locator('.lc-pager span')).toHaveText('第 1–24 帧，共 26 帧')

  await page.getByRole('button', { name: '放大看 many_000000' }).click()
  const dialog = page.getByRole('dialog')
  for (let index = 0; index < 26; index += 1) {
    // 第 24 帧处理完，这一页的都不在「没处理的」里了：接着的是剩下两帧里的第一帧，不是第二帧
    await expect(dialog.getByRole('heading')).toHaveText(`many_${String(index).padStart(6, '0')}`)
    await page.keyboard.press('s')
  }
  await expect(dialog.locator('.lc-handled')).toHaveText('没改')
  await expect(left(page)).toHaveText('26 帧都处理过了')
  expect(backend.checkChanges.map(change => change.index)).toEqual(Array.from({ length: 26 }, (_, index) => index))
})

test('检查还在进行、只看没处理的时：放大看着的那一帧处理完不再列了，还能接着换帧', async ({ page }) => {
  await page.goto('/?view=check')
  await page.locator('.lc-videos li', { hasText: 'second' }).getByRole('checkbox').uncheck()
  backend.checkHoldAt = 4 // kitchen 的四帧都比过了，检查还没结束：列表每几秒重读一次
  await start(page).click()
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001'])
  await page.getByLabel('只看没处理的').check()
  await expect(names(page)).toHaveText(['kitchen_000003', 'kitchen_000001'])
  await page.getByRole('button', { name: '放大看 kitchen_000001' }).click()
  const dialog = page.getByRole('dialog')
  const title = dialog.getByRole('heading')
  await expect(dialog.locator('.lc-place')).toHaveText('第 2 / 2 帧')
  await page.keyboard.press('s') // 最后一帧：处理完留在这一帧上
  await expect(dialog.locator('.lc-handled')).toHaveText('没改')
  // 列表重读以后它不再列了：还显示着它，上一帧走得通
  await expect(dialog.locator('.lc-place')).toHaveCount(0, { timeout: 10_000 })
  await expect(title).toHaveText('kitchen_000001')
  await expect(dialog.getByRole('button', { name: '下一帧' })).toBeDisabled()
  await dialog.getByRole('button', { name: '上一帧' }).click()
  await expect(title).toHaveText('kitchen_000003')
  await expect(dialog.locator('.lc-place')).toHaveText('第 1 / 1 帧')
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
