import { expect, test, type Locator, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'
import { WhackActionsBackend, actionFlow } from './whack-actions'

let actions: WhackActionsBackend

test.beforeEach(async ({ page }) => {
  await new FakeBackend().install(page)
  actions = new WhackActionsBackend()
  await actions.install(page)
})

/** 打开「来财动作」页，等清单读出来。 */
async function open(page: Page) {
  await page.goto('/?view=whack-actions')
  await expect(page.locator('.wka-action').first()).toBeVisible()
}

/** 清单里的一个动作：它那一行，连同列在它下面的触发条件。 */
function action(page: Page, name: string): Locator {
  return page.locator('.wka-action', { has: page.getByRole('button', { name: `执行动作「${name}」`, exact: true }) })
}

async function box(target: Locator) {
  const rect = await target.boundingBox()
  if (!rect) throw new Error('要量的东西不在页面上')
  return rect
}

/** 清单下面的那条提示。 */
const banner = (page: Page) => page.locator('.wka-book > .message-banner')
const picture = (page: Page) => page.locator('.wk-preview-frame img')
const quickButton = (page: Page, name: string) => page.locator('.wk-preview-frame .wk-quick', { hasText: name })
/** 触发条件表单里「执行哪个动作」的下拉框：「就执行」那一组里唯一的下拉框。 */
const boundFlow = (form: Locator) => form.locator('fieldset', { has: form.page().locator('legend', { hasText: '就执行' }) }).locator('select')
const spares = (count: number) => Array.from({ length: count }, (_, index) => actionFlow(`f-spare-${index}`, `备用 ${index + 1}`))

test('两栏一样高、底边对齐；动作再多页面也不滚，清单在自己的面板里滚，画面和「新建动作」一直看得见', async ({ page }) => {
  actions.flows = [...actions.flows, ...spares(20)]
  await open(page)
  await expect(picture(page)).toBeVisible()

  const device = await box(page.locator('.wka-device'))
  const book = await box(page.locator('.wka-book'))
  expect(Math.abs(device.y - book.y), '两栏的顶边').toBeLessThanOrEqual(1)
  expect(Math.abs(device.height - book.height), '两栏的高度').toBeLessThanOrEqual(1)
  // 左栏里画面和「最近执行」两块正好把这一栏填满
  const log = await box(page.getByRole('region', { name: '最近执行的动作' }))
  expect(Math.abs(log.y + log.height - (device.y + device.height)), '最近执行的底边贴着左栏的底边').toBeLessThanOrEqual(1)

  expect(await page.locator('main').evaluate(element => element.scrollHeight - element.clientHeight), '页面本身不滚').toBeLessThanOrEqual(1)
  expect(await page.locator('.wka-scroll').evaluate(element => element.scrollHeight - element.clientHeight), '清单比面板长').toBeGreaterThan(200)

  await expect(action(page, '备用 20')).not.toBeInViewport()
  await action(page, '备用 20').scrollIntoViewIfNeeded()
  await expect(action(page, '备用 20')).toBeInViewport()
  await expect(page.getByRole('button', { name: '新建动作' })).toBeInViewport()
  await expect(picture(page)).toBeInViewport()
  await expect(page.locator('.wka-note'), '图标的说明留在清单底下').toBeInViewport()
})

test('每个动作下面列着它的触发条件；拨一下开关就存，提示出现在清单下面，清单里的行不挪位置', async ({ page }) => {
  await open(page)
  await expect(page.locator('.wka-action')).toHaveCount(3)
  await expect(action(page, '换房间')).toContainText('1 步 · 重新计数 · 只手动执行')
  await expect(action(page, '换房间').locator('.wka-trigger')).toHaveCount(0)
  await expect(action(page, '调倍率').locator('.wka-trigger')).toHaveCount(2)
  // 有触发条件的不写「只手动执行」；条件现在满不满足写在它那一行
  await expect(action(page, '调倍率')).not.toContainText('只手动执行')
  await expect(action(page, '调倍率').locator('.wka-trigger').first()).toContainText('现在满足')
  await expect(action(page, '延时点击').locator('.wka-trigger')).toContainText('看到「钥匙奖励」，持续 0.5 秒')

  const alone = action(page, '调倍率').getByRole('switch', { name: /桌上只有自己/ })
  await expect(alone).not.toBeChecked()
  const before = await box(action(page, '换房间'))
  await alone.click()
  await expect(banner(page)).toContainText('触发条件已启用')
  await expect(alone).toBeChecked()
  expect(actions.saved.triggers.map(trigger => [trigger.id, trigger.enabled])).toEqual([['t-players', true], ['t-key', true], ['t-alone', true]])

  expect((await box(action(page, '换房间'))).y, '提示冒出来后第一行还在原处').toBe(before.y)
  const panel = await box(page.locator('.wka-panel'))
  const note = await box(banner(page))
  const book = await box(page.locator('.wka-book'))
  expect(note.y, '提示在清单的面板下面').toBeGreaterThanOrEqual(panel.y + panel.height)
  expect(note.y + note.height, '提示没有伸到右栏外面').toBeLessThanOrEqual(book.y + book.height + 1)
})

test('「触发条件」页签按先后排着，写着各自执行哪个动作；上移下移就存下新的先后；左右键换页签', async ({ page }) => {
  await open(page)
  const actionsTab = page.getByRole('tab', { name: /动作/ })
  const triggersTab = page.getByRole('tab', { name: /触发条件/ })
  await expect(actionsTab).toHaveAttribute('aria-selected', 'true')
  await triggersTab.click()
  await expect(triggersTab).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('button', { name: '新建触发条件' })).toBeVisible()

  const rows = page.locator('.wka-trigger')
  await expect(rows).toHaveCount(3)
  await expect(rows.nth(0)).toContainText('桌上有别的玩家')
  await expect(rows.nth(0).locator('.wk-trigger-flow')).toHaveText('调倍率')
  await expect(rows.nth(1).locator('.wk-trigger-flow')).toHaveText('延时点击')
  await expect(page.getByRole('button', { name: '第 1 个触发条件上移' })).toBeDisabled()
  await expect(page.getByRole('button', { name: '第 3 个触发条件下移' })).toBeDisabled()

  await page.getByRole('button', { name: '第 1 个触发条件下移' }).click()
  await expect(banner(page)).toContainText('触发条件的先后已保存')
  expect(actions.saved.triggers.map(trigger => trigger.id)).toEqual(['t-key', 't-players', 't-alone'])
  await expect(rows.nth(0)).toContainText('钥匙奖励')

  await triggersTab.press('ArrowLeft')
  await expect(actionsTab).toHaveAttribute('aria-selected', 'true')
  await expect(actionsTab).toBeFocused()
  await expect(page.locator('.wka-action')).toHaveCount(3)
})

test('点图钉把快捷按钮放到画面上，再点拿掉；指着清单里的动作画面上它的按钮突出，指着画面上的按钮清单里那一行突出', async ({ page }) => {
  await open(page)
  await expect(page.locator('.wk-preview-frame .wk-quick')).toHaveCount(1)
  const pin = action(page, '延时点击').getByRole('button', { name: '动作「延时点击」的快捷按钮放在画面上' })
  await expect(pin).toHaveAttribute('aria-pressed', 'false')
  await expect(action(page, '换房间').getByRole('button', { name: /快捷按钮放在画面上/ })).toHaveAttribute('aria-pressed', 'true')

  await pin.click()
  await expect(pin).toHaveAttribute('aria-pressed', 'true')
  await expect(quickButton(page, '延时点击')).toBeVisible()
  expect(actions.saved.flows.find(flow => flow.id === 'f-delay')?.button).not.toBeNull()
  // 保存时按钮变灰过一下，指针还在这一行上：画面上它的按钮仍然突出
  await expect(quickButton(page, '延时点击')).toHaveClass(/wk-quick-on/)

  await quickButton(page, '换房间').hover()
  await expect(action(page, '换房间')).toHaveClass(/wka-lit/)
  await expect(quickButton(page, '延时点击')).not.toHaveClass(/wk-quick-on/)

  await pin.click()
  await expect(quickButton(page, '延时点击')).toHaveCount(0)
  expect(actions.saved.flows.find(flow => flow.id === 'f-delay')?.button).toBeNull()
})

test('在画面上点一下快捷按钮，清单滚到那个动作并闪一下，不保存；拖动它，松手就存下新位置', async ({ page }) => {
  // 换房间排在最后：一开始在清单里看不见
  actions.flows = [...spares(20), ...actions.flows]
  await open(page)
  await expect(action(page, '换房间')).not.toBeInViewport()

  await quickButton(page, '换房间').click()
  await expect(action(page, '换房间')).toBeInViewport()
  await expect(action(page, '换房间')).toHaveClass(/wka-flash/)
  expect(actions.puts, '只点一下不保存').toHaveLength(0)

  const from = await box(quickButton(page, '换房间'))
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(from.x + from.width / 2 - 200, from.y + from.height / 2 + 150, { steps: 6 })
  await page.mouse.up()
  await expect.poll(() => actions.puts.length).toBe(1)
  const moved = actions.saved.flows.find(flow => flow.id === 'f-room')?.button
  expect(moved?.x, '往左拖了').toBeLessThan(0.8)
  expect(moved?.y, '往下拖了').toBeGreaterThan(0.3)
})

test('点动作行尾的闪电：新建触发条件的表单里已经选好这个动作，画面还在，「保存」在面板底下；存了就列在这个动作下面', async ({ page }) => {
  await open(page)
  await action(page, '换房间').getByRole('button', { name: '给动作「换房间」加触发条件' }).click()
  const form = page.getByRole('region', { name: '新建触发条件' })
  await expect(boundFlow(form)).toHaveValue('f-room')
  await expect(picture(page)).toBeInViewport()

  const save = form.getByRole('button', { name: '保存触发条件' })
  await expect(save).toBeInViewport()
  // 默认的条件是「看到类别」，还没选类别：不能存，为什么写在「保存」旁边
  await expect(save).toBeDisabled()
  await expect(form.locator('.wka-foot .wk-flow-problem')).toBeVisible()
  await form.getByLabel('第 1 个条件看什么').selectOption('alone')
  await expect(form.locator('.wka-foot .wk-flow-problem')).toHaveCount(0)
  await save.click()

  await expect(banner(page)).toContainText('触发条件已保存')
  const added = action(page, '换房间').locator('.wka-trigger')
  await expect(added).toHaveCount(1)
  await expect(added).toContainText('桌上只有自己')
  await expect(added).toHaveClass(/wka-flash/)
  await expect(action(page, '换房间')).not.toContainText('只手动执行')
  expect(actions.saved.triggers).toHaveLength(4)
  expect(actions.saved.triggers[3].flow_id).toBe('f-room')
})

test('新建动作：存了就回到清单，新的一行闪一下，提示里可以接着给它加触发条件；复制出来的名字带「副本」，不带快捷按钮', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: '新建动作' }).click()
  const form = page.getByRole('region', { name: '新建动作' })
  await form.getByPlaceholder('如：换房间、升一档').fill('回大厅')
  // 还没有步骤：不能存
  await expect(form.getByRole('button', { name: '保存动作' })).toBeDisabled()
  await form.getByRole('button', { name: '返回键', exact: true }).click()
  await form.getByRole('button', { name: '保存动作' }).click()

  await expect(action(page, '回大厅')).toHaveClass(/wka-flash/)
  await expect(action(page, '回大厅')).toContainText('1 步 · 只手动执行')
  expect(actions.saved.flows.map(flow => flow.name)).toEqual(['换房间', '延时点击', '调倍率', '回大厅'])
  await expect(banner(page)).toContainText('动作「回大厅」已保存')

  await banner(page).getByRole('button', { name: '给它加触发条件' }).click()
  await expect(boundFlow(page.getByRole('region', { name: '新建触发条件' }))).toHaveValue(actions.saved.flows[3].id)
  await page.getByRole('button', { name: '不建了' }).click()

  await action(page, '换房间').getByRole('button', { name: '复制动作「换房间」' }).click()
  const copy = page.getByRole('region', { name: '新建动作' })
  await expect(copy.getByPlaceholder('如：换房间、升一档')).toHaveValue('换房间 副本')
  await expect(copy.getByLabel('在实时画面上放一个快捷按钮')).not.toBeChecked()
  await copy.getByRole('button', { name: '不建了' }).click()
  await expect(page.locator('.wka-action')).toHaveCount(4)
  expect(actions.puts, '放弃的不保存').toHaveLength(1)
})

test('删除动作前在那一行下面再问一句，写明连带删几个触发条件：焦点先在「取消」上，取消不删，确认才删', async ({ page }) => {
  await open(page)
  const remove = action(page, '调倍率').getByRole('button', { name: '删除动作「调倍率」' })
  const confirm = page.getByRole('group', { name: '确认删除' })
  await remove.click()
  await expect(confirm).toContainText('删除「调倍率」和绑定它的 2 个触发条件？')
  await expect(confirm.getByRole('button', { name: '取消' })).toBeFocused()
  await confirm.getByRole('button', { name: '取消' }).click()
  await expect(confirm).toHaveCount(0)
  expect(actions.puts).toHaveLength(0)

  await remove.click()
  await confirm.getByRole('button', { name: '删除', exact: true }).click()
  await expect(page.locator('.wka-action')).toHaveCount(2)
  await expect(banner(page)).toContainText('已删除动作「调倍率」和绑定它的 2 个触发条件')
  expect(actions.saved.flows.map(flow => flow.id)).toEqual(['f-room', 'f-delay'])
  expect(actions.saved.triggers.map(trigger => trigger.id)).toEqual(['t-key'])
})

test('行首的圆钮现在就执行这个动作；最近执行的记录列在画面下面', async ({ page }) => {
  actions.runs = [{
    flow_id: 'f-delay', name: '延时点击', trigger: 'auto', trigger_id: 't-key', status: 'done', error: null,
    started_at: '2026-12-24T10:00:00', elapsed_s: 4.3, steps_done: 1, steps: 1,
  }]
  await open(page)
  const log = page.getByRole('region', { name: '最近执行的动作' })
  await expect(log.getByRole('row')).toHaveCount(2)
  await expect(log.getByRole('row').nth(1)).toContainText('延时点击')
  // 自动执行的写着是哪个触发条件
  await expect(log.getByRole('row').nth(1)).toContainText('看到「钥匙奖励」，持续 0.5 秒')

  await page.getByRole('button', { name: '执行动作「延时点击」' }).click()
  await expect.poll(() => actions.ordered).toEqual(['f-delay'])
})

test('没有连接设备：动作和触发条件照样能看能改，执行钮不能点；画面的位置写着去哪里连接', async ({ page }) => {
  actions.connected = false
  await open(page)
  await expect(page.locator('.wka-conn')).toHaveText('未连接')
  await expect(page.getByRole('button', { name: '执行动作「延时点击」' })).toBeDisabled()
  await expect(action(page, '调倍率').getByRole('switch').first()).toBeEnabled()
  await expect(action(page, '调倍率').getByRole('button', { name: '编辑动作「调倍率」' })).toBeEnabled()
  // 没有画面也占着画面的位置：两栏还是一样高
  const device = await box(page.locator('.wka-device'))
  const book = await box(page.locator('.wka-book'))
  expect(Math.abs(device.height - book.height)).toBeLessThanOrEqual(1)

  await page.getByRole('button', { name: '去「来财」页连接' }).click()
  await expect(page).toHaveURL(/[?&]view=whack(&|$)/)
})

test('窗口窄的时候排成一栏，跟着页面滚；编辑时「保存」粘在窗口底边', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 700 })
  actions.flows = [...actions.flows, ...spares(6)]
  await open(page)
  const device = await box(page.locator('.wka-device'))
  const book = await box(page.locator('.wka-book'))
  expect(Math.abs(device.x - book.x), '两块左边对齐').toBeLessThanOrEqual(1)
  expect(book.y, '清单排在设备下面').toBeGreaterThanOrEqual(device.y + device.height)
  expect(await page.locator('main').evaluate(element => element.scrollHeight - element.clientHeight), '页面自己滚').toBeGreaterThan(200)

  await action(page, '调倍率').getByRole('button', { name: '给动作「调倍率」加触发条件' }).click()
  const form = page.getByRole('region', { name: '新建触发条件' })
  await form.scrollIntoViewIfNeeded()
  // 表单比窗口长：「保存」不用滚到最底下也看得见
  expect((await box(form)).height).toBeGreaterThan(700)
  await expect(form.getByRole('button', { name: '保存触发条件' })).toBeInViewport()
})
