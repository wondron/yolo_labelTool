import { expect, test, type Page } from '@playwright/test'
import { FakeBackend, MODEL_PATH } from './fake-backend'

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
  await page.goto('/?view=annotate')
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
  await page.goto('/?view=annotate')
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
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await drag(page, [0.2, 0.2], [0.4, 0.4])
  await page.keyboard.press('w')
  await page.keyboard.press('c')
  await page.keyboard.press('x') // still on the way: must not skip the frame just annotated
  await expect.poll(() => backend.frame('kitchen', 1).boxes.length).toBe(1)
  expect(backend.frame('kitchen', 1).boxes).toEqual(backend.frame('kitchen', 0).boxes)
  expect(backend.frame('kitchen', 0).status).toBe('done')

  await page.keyboard.press('w')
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
  await page.goto('/?view=annotate')
  await settled(page, 0)
  const other = { class_id: 1, x1: 0.1, y1: 0.1, x2: 0.3, y2: 0.3 }
  Object.assign(backend.frame('kitchen', 0), { boxes: [other], status: 'done', version: 7 })
  await drag(page, [0.5, 0.5], [0.8, 0.8])
  await expect(page.getByRole('alert')).toContainText('已被别的窗口或工具修改')
  await page.keyboard.press('w')
  await page.waitForTimeout(300)
  await expect(page).toHaveURL(/frame=0/) // unsaved work is never left behind
  expect(backend.frame('kitchen', 0).boxes).toEqual([other])
  await page.getByRole('button', { name: '放弃我的修改并重新加载' }).click()
  await settled(page, 0)
  await expect(page.locator('.an-box')).toHaveText(/锅铲/)
})

test('后端断开时保留修改，恢复后补存', async ({ page }) => {
  await page.goto('/?view=annotate')
  await settled(page, 0)
  backend.offline = true
  await drag(page, [0.5, 0.5], [0.8, 0.8])
  await expect(page.locator('.an-save')).toHaveText('保存失败')
  backend.offline = false
  await page.locator('.an-main').getByRole('button', { name: '重试' }).click()
  await settled(page, 0)
  expect(backend.frame('kitchen', 0).boxes).toHaveLength(1)
})

test('模型标的框：S 确认，改了就算确认，撤销变回待确认', async ({ page }) => {
  for (const index of [0, 1, 2, 3]) backend.suggest('kitchen', index)
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await expect(page.locator('.an-label')).toHaveText('锅 87%')
  await expect(page.locator('rect.is-suggested')).toHaveCount(1)
  await page.waitForTimeout(300)
  await page.keyboard.press('s')
  await page.keyboard.press('s') // a double press decides one frame only
  await settled(page, 1)
  expect(backend.frame('kitchen', 0).boxes).toEqual([{ class_id: 0, x1: 0.25, y1: 0.25, x2: 0.5, y2: 0.5 }])
  expect(backend.frame('kitchen', 0).status).toBe('done')
  expect(backend.frame('kitchen', 1).status).toBe('suggested')

  await drag(page, [0.6, 0.6], [0.8, 0.8])
  await expect.poll(() => backend.frame('kitchen', 1)).toMatchObject({ status: 'done', boxes: [{ x1: 0.25 }, {}] })
  await expect(page.locator('rect.is-suggested')).toHaveCount(0)
  await expect(page.locator('.an-label')).toHaveText(['锅', '锅'])
  const navigation = page.getByRole('button', { name: '自动标注', exact: true })
  await expect(navigation).toHaveText('自动标注2')
  await page.keyboard.press('Control+z')
  await expect.poll(() => backend.frame('kitchen', 1).status).toBe('suggested')
  expect(backend.frame('kitchen', 1).boxes).toEqual([{ class_id: 0, x1: 0.25, y1: 0.25, x2: 0.5, y2: 0.5, confidence: 0.87 }])
  await expect(page.locator('.an-label')).toHaveText('锅 87%')
  await expect(navigation).toHaveText('自动标注3')
})

test('模型标错了：N 直接改成无目标，X 跳过时不留下没确认的框', async ({ page }) => {
  for (const index of [0, 1, 2]) backend.suggest('kitchen', index)
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await page.waitForTimeout(300)
  await page.keyboard.press('n')
  await settled(page, 1)
  await page.waitForTimeout(300)
  await page.keyboard.press('x')
  await settled(page, 2)
  expect(backend.frame('kitchen', 0)).toMatchObject({ status: 'done', boxes: [] })
  expect(backend.frame('kitchen', 1)).toMatchObject({ status: 'skipped', boxes: [] })
  await expect(page.getByText('已标注 1 · 待确认 1 · 跳过 1 · 共 5 帧')).toBeVisible()
})

test('模型标注这一帧：替换已有的标注，成为待确认；撤销恢复原来的', async ({ page }) => {
  backend.detected = [{ class_id: 1, x1: 0.5, y1: 0.5, x2: 0.75, y2: 0.75, confidence: 0.9 }]
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await drag(page, [0.1, 0.1], [0.3, 0.3])
  await settled(page, 0)
  expect(backend.frame('kitchen', 0).status).toBe('done')

  await page.keyboard.press('a')
  await expect.poll(() => backend.frame('kitchen', 0).status).toBe('suggested')
  expect(backend.frame('kitchen', 0).boxes).toEqual(backend.detected)
  expect(backend.detectRequests).toEqual([{ model_path: MODEL_PATH, confidence: 0.25, class_map: {} }])
  await expect(page.locator('rect.is-suggested')).toHaveCount(1)
  await expect(page.locator('.an-label')).toHaveText('锅铲 90%')
  await expect(page.locator('.an-notice')).toContainText('模型标出 1 个框，替换了原来的标注')

  await page.keyboard.press('Control+z')
  await expect.poll(() => backend.frame('kitchen', 0).status).toBe('done')
  expect(backend.frame('kitchen', 0).boxes).toHaveLength(1)
  expect(backend.frame('kitchen', 0).boxes[0].class_id).toBe(0)

  // Nothing found: the frame is left unannotated
  backend.detected = []
  await page.getByRole('button', { name: '模型标注' }).click()
  await expect.poll(() => backend.frame('kitchen', 0)).toMatchObject({ status: 'pending', boxes: [] })
  await expect(page.locator('.an-notice')).toContainText('模型没有找到目标，已清空这一帧的标注')
})

test('模型标注这一帧失败时说明原因，标注不变', async ({ page }) => {
  backend.detectFailure = { status: 404, code: 'MODEL_NOT_FOUND', detail: `没有这个模型文件：${MODEL_PATH}` }
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await page.keyboard.press('a')
  await expect(page.getByRole('alert')).toContainText(`没有这个模型文件：${MODEL_PATH}`)
  expect(backend.detectRequests).toHaveLength(1)
  expect(backend.frame('kitchen', 0).status).toBe('pending')
  await expect(page.locator('.an-save')).toHaveText('已保存')
  // Gone once another frame is opened
  await page.keyboard.press('w')
  await settled(page, 1)
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('正在看的帧被模型标出来时自动显示；人正在改的不受影响', async ({ page }) => {
  backend.job = { status: 'running', device: 'GPU', video_keys: ['kitchen'], total: 5, done: 0, labelled: 0, boxes: 0, error: null }
  backend.paused = true
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await expect(page.getByText('已标注 0 · 共 5 帧，正在自动标注')).toBeVisible()
  await expect(page.getByRole('button', { name: /^待确认/ })).toHaveCount(0)
  backend.suggest('kitchen', 0)
  await expect(page.locator('rect.is-suggested')).toHaveCount(1)
  await expect(page.getByRole('button', { name: /^待确认/ })).toHaveText('待确认1')
  await expect(page.locator('.an-notice')).toContainText('等你确认')

  await page.getByRole('button', { name: '下一帧' }).click()
  await settled(page, 1)
  const { x, y, width, height } = await picture(page)
  await page.mouse.move(x + 0.6 * width, y + 0.6 * height)
  await page.mouse.down()
  await page.mouse.move(x + 0.7 * width, y + 0.7 * height, { steps: 3 })
  backend.suggest('kitchen', 1) // while a box is being drawn
  await expect(page.getByRole('button', { name: /^待确认/ })).toHaveText('待确认2')
  await page.mouse.move(x + 0.8 * width, y + 0.8 * height, { steps: 3 })
  await page.mouse.up()
  await expect.poll(() => backend.frame('kitchen', 1).status).toBe('done')
  expect(backend.frame('kitchen', 1).boxes).toHaveLength(1)
  expect(backend.frame('kitchen', 1).boxes[0].x2).toBeCloseTo(0.8, 2)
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

test('删除图片：删掉当前帧就到下一张，多选时按住 Shift 选一段一起删', async ({ page }) => {
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await drag(page, [0.25, 0.25], [0.5, 0.75]) // a change not saved yet goes with the frame
  await page.getByRole('button', { name: '删除当前图片', exact: true }).click()
  const one = page.getByRole('dialog', { name: '删除这张图片？' })
  await one.getByRole('button', { name: '删除', exact: true }).click()
  await expect(one).toHaveCount(0)
  await settled(page, 1)
  expect(backend.deleteRequests).toEqual([[0]])
  expect(backend.frames.get('kitchen')!.has(0)).toBe(false)
  await expect(page.locator('.an-notice')).toHaveText('已删除 1 张图片')

  const list = page.getByRole('list', { name: '帧列表' })
  await expect(list.getByRole('listitem')).toHaveCount(4)
  await page.getByRole('button', { name: '选择', exact: true }).click()
  await list.getByRole('checkbox', { name: /第 2 帧/ }).click()
  await list.getByRole('checkbox', { name: /第 4 帧/ }).click({ modifiers: ['Shift'] })
  await expect(page.locator('.an-pick-count')).toHaveText('已选 3')
  await page.locator('.an-pick-bar').getByRole('button', { name: '删除', exact: true }).click()
  const many = page.getByRole('dialog', { name: '删除 3 张图片？' })
  await many.getByRole('button', { name: '删除', exact: true }).click()
  await expect(many).toHaveCount(0)
  expect(backend.deleteRequests).toEqual([[0], [2, 3, 4]])
  await expect(list.getByRole('checkbox')).toHaveCount(1) // still picking, with nothing picked
  await expect(page.locator('.an-pick-count')).toHaveText('已选 0')
  await settled(page, 1) // the open frame was not one of them
  await expect(page.locator('.an-video small')).toContainText('共 1 帧')
})

test('Shift+Delete 不弹框直接删掉当前帧；连按两下、按住不放都只删一张', async ({ page }) => {
  await page.goto('/?view=annotate')
  await settled(page, 0)
  await drag(page, [0.25, 0.25], [0.5, 0.75]) // 还没保存的框跟着这一帧一起不要
  await page.waitForTimeout(300)
  await page.keyboard.press('Shift+Delete')
  await page.keyboard.press('Shift+Delete') // 第二下：下一张还没看清，不删
  await settled(page, 1)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(backend.deleteRequests).toEqual([[0]])
  expect(backend.frames.get('kitchen')!.has(0)).toBe(false)
  await expect(page.locator('.an-notice')).toHaveText('已删除 1 张图片')

  await page.waitForTimeout(300)
  await page.keyboard.down('Shift')
  await page.keyboard.down('Delete')
  await settled(page, 2)
  await page.waitForTimeout(300)
  await page.keyboard.down('Delete') // 还按着：按键重复，不再删
  await page.keyboard.up('Delete')
  await page.keyboard.up('Shift')
  await page.waitForTimeout(300)
  expect(backend.deleteRequests).toEqual([[0], [1]])
  await settled(page, 2)
  await expect(page.locator('.an-video small')).toContainText('共 3 帧')
})
