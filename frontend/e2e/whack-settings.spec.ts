import { expect, test, type Locator, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

/** 打开「来财」页，参数翻到这一页。 */
async function params(page: Page, tab: '点击' | '画面') {
  await page.goto('/?view=whack')
  await page.getByRole('tab', { name: tab, exact: true }).click()
  await expect(page.locator('.wk-param').first()).toBeVisible()
}

/** 像人一样点：按下之前看到它在哪就按在哪，按住一小会儿再抬起。 */
async function press(page: Page, target: Locator) {
  await target.scrollIntoViewIfNeeded()
  const box = await target.boundingBox()
  if (!box) throw new Error('要点的东西不在页面上')
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
  await page.waitForTimeout(80)
  await page.mouse.up()
}

const saveButton = (page: Page) => page.getByRole('button', { name: '保存参数' })
/** 一行参数的数字框（改过以后，「改回默认」按钮的名字里也带着这一行的名字，按名字找会找到两个）。 */
const field = (page: Page, name: string) => page.getByRole('spinbutton', { name, exact: true })

test('键盘停在一行里时（它的说明展开着），点下面一行的名字、改回默认、下一节的「规则」都点得上', async ({ page }) => {
  await params(page, '点击')
  const tap = field(page, '两次点击的最短间隔')
  const hole = field(page, '同一个洞两次点击的最短间隔')

  // 按下时键盘离开上一行，它的说明收起：下面的不能因此从鼠标底下挪走。三处各看各的，哪处点空都写出来
  await tap.focus()
  await expect(page.locator('#wk-param-tapIntervalMs-help')).toBeVisible()
  await press(page, page.locator('label[for="wk-param-holeIntervalMs"]'))
  await expect.soft(hole, '点下一行的名字').toBeFocused()

  await hole.fill('500')
  await tap.focus()
  await press(page, page.getByRole('button', { name: '「同一个洞两次点击的最短间隔」改回默认的 350' }))
  await expect.soft(hole, '点下一行的改回默认').toHaveValue('350')

  await field(page, '按下多久再抬起').focus()
  const rules = page.locator('.wk-sec', { has: page.getByRole('heading', { name: '上限', exact: true }) }).locator('details')
  await press(page, rules.locator('summary'))
  await expect.soft(rules, '点下一节的「规则」').toHaveAttribute('open', '')
})

test('「画面」页：两个开关的名字分得清；不确定的画面的原因，常用的四种列着，其余的折叠起来、写着勾了几种', async ({ page }) => {
  await params(page, '画面')
  await expect(page.getByLabel('点击时存截图')).toHaveValue('on')
  await expect(page.getByLabel('点击时放画面')).toHaveValue('on')
  await expect(page.getByLabel('点击时', { exact: true })).toHaveCount(0)

  const reasons = page.locator('#wk-param-uncertain-reasons')
  const more = reasons.locator('details')
  const frameGap = page.getByRole('checkbox', { name: '画面中断' })
  await expect(reasons.getByRole('checkbox')).toHaveCount(4)
  await expect(reasons.getByRole('checkbox', { checked: true })).toHaveCount(4)
  await expect(more.locator('summary')).toHaveText(/^其余 11 种：多半和模型认得准不准无关\s*都没勾$/)
  await expect(frameGap).toBeHidden()

  await more.locator('summary').click()
  await expect(reasons.getByRole('checkbox')).toHaveCount(15)
  await frameGap.check()
  await expect(more.locator('summary')).toContainText('勾了 1 种')
  await expect(reasons).toContainText('勾了 5 / 15 种')
  // 折起来也看得出那里面勾了几种
  await more.locator('summary').click()
  await expect(frameGap).toBeHidden()
  await expect(more.locator('summary')).toContainText('勾了 1 种')

  await saveButton(page).click()
  await expect.poll(() => backend.whackConfigPuts).toEqual([
    { uncertain_reasons: ['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved', 'frame_gap'] },
  ])
  // 其余的里有勾上的：再翻到这一页时先展开着，看得到勾了哪个
  await page.getByRole('tab', { name: '点击', exact: true }).click()
  await page.getByRole('tab', { name: '画面', exact: true }).click()
  await expect(frameGap).toBeVisible()
  await expect(frameGap).toBeChecked()
})

test('「画面」页：低置信度截图只存勾上的类型，默认都勾着、按作用分组折叠着；键盘停在上面的数字里时也点得上', async ({ page }) => {
  backend.whackConfig.classes = [
    { id: 0, name: '老鼠', role: 'mole', life_ms: 10600 },
    { id: 8, name: '白熊', role: 'boss', life_ms: 51300 },
    { id: 15, name: '小怪打掉', role: 'kill_self', life_ms: 0 },
    { id: 31, name: '奖励结算', role: 'bonus', life_ms: 0 },
    { id: 32, name: '白熊龙龟结算', role: 'ignore', life_ms: 0 },
  ]
  await params(page, '画面')
  const skip = page.locator('#wk-param-lowconf-skip')
  const head = skip.locator('.wk-reasons-head')
  const effects = skip.locator('details', { has: page.locator('summary', { hasText: '特效和奖励' }) })
  const knocked = page.getByRole('checkbox', { name: '小怪打掉' })
  await expect(head).toContainText('只存这些类型拿不准的')
  await expect(head).toContainText('每一类都看')
  await expect(skip.locator('summary')).toHaveText([
    /^小怪（1 类）\s*都勾了$/, /^大怪（1 类）\s*都勾了$/, /^特效和奖励（2 类）\s*都勾了$/, /^不点的（1 类）\s*都勾了$/,
  ])
  await expect(knocked).toBeHidden()
  await effects.locator('summary').click()
  await expect(knocked).toBeChecked()

  // 键盘停在上面的数字里（它的说明展开着）：按下勾选框时说明不收起，勾选框不会从鼠标底下挪走
  await field(page, '每次点击最多存').focus()
  await expect(page.locator('#wk-param-lowconfMaxFrames-help')).toBeVisible()
  await press(page, skip.locator('label', { hasText: '小怪打掉' }))
  // 去掉勾的才不存：记下、发出去的是没勾的那些
  await expect(knocked).not.toBeChecked()
  await expect(head).toContainText('只看 4 / 5 类')
  await expect(effects.locator('summary')).toContainText('勾了 1 类')
  await expect(page.locator('.wk-params-count')).toHaveText('1 项未保存')

  await saveButton(page).click()
  await expect.poll(() => backend.whackConfigPuts).toEqual([{ lowconf_skip_classes: ['小怪打掉'] }])
  // 再翻到这一页：有没勾的那一组先展开着，别的还折着
  await page.getByRole('tab', { name: '点击', exact: true }).click()
  await page.getByRole('tab', { name: '画面', exact: true }).click()
  await expect(knocked).toBeVisible()
  await expect(knocked).not.toBeChecked()
  await expect(page.getByRole('checkbox', { name: '奖励结算' })).toBeChecked()
  await expect(page.getByRole('checkbox', { name: '老鼠' })).toBeHidden()
})

test('「画面」页：保存的是不看的类型，页面上它们是没勾的；一类都没勾时写明一张都不会存', async ({ page }) => {
  backend.whackConfig.classes = [
    { id: 0, name: '老鼠', role: 'mole', life_ms: 10600 },
    { id: 8, name: '白熊', role: 'boss', life_ms: 51300 },
  ]
  backend.whackConfig.config.lowconf_skip_classes = ['老鼠']
  await params(page, '画面')
  const skip = page.locator('#wk-param-lowconf-skip')
  const head = skip.locator('.wk-reasons-head')
  const mouse = page.getByRole('checkbox', { name: '老鼠' })
  const bear = page.getByRole('checkbox', { name: '白熊' })
  // 不看的老鼠没勾、它那一组展开着；白熊勾着、那一组折着
  await expect(head).toContainText('只看 1 / 2 类')
  await expect(skip.locator('summary')).toHaveText([/^小怪（1 类）\s*都没勾$/, /^大怪（1 类）\s*都勾了$/])
  await expect(mouse).toBeVisible()
  await expect(mouse).not.toBeChecked()
  await expect(bear).toBeHidden()
  await expect(skip.locator('#wk-param-lowconf-skip-help')).toContainText('勾上的类型')

  await skip.locator('summary', { hasText: '大怪' }).click()
  await expect(bear).toBeChecked()
  await bear.uncheck()
  await expect(head).toContainText('一类都不看')
  await expect(skip.locator('#wk-param-lowconf-skip-help')).toHaveText('一类都没勾：点击时一张低置信度截图都不会存。')

  // 改回默认：每一类都勾上，发出去的是空的
  await page.getByRole('button', { name: '「只存这些类型拿不准的」改回默认：每一类都勾上' }).click()
  await expect(mouse).toBeChecked()
  await expect(bear).toBeChecked()
  await expect(head).toContainText('每一类都看')
  await saveButton(page).click()
  await expect.poll(() => backend.whackConfigPuts).toEqual([{ lowconf_skip_classes: [] }])
})

test('「画面」页：现在的模型里没有、之前没勾的类型照样列出来，勾上后保存前还能去掉', async ({ page }) => {
  backend.whackConfig.classes = [{ id: 0, name: '老鼠', role: 'mole', life_ms: 10600 }]
  backend.whackConfig.config.lowconf_skip_classes = ['换了模型才有的']
  await params(page, '画面')
  const head = page.locator('#wk-param-lowconf-skip .wk-reasons-head')
  const gone = page.getByRole('checkbox', { name: '换了模型才有的' })
  // 现在的模型的每一类都勾着；记着不看的那一类没勾
  await expect(head).toContainText('每一类都看')
  await expect(gone).not.toBeChecked()
  await gone.check()
  await expect(page.locator('.wk-params-count')).toHaveText('1 项未保存')
  await gone.uncheck()
  await expect(page.locator('.wk-params-count')).toHaveCount(0)
  await gone.check()
  await saveButton(page).click()
  await expect.poll(() => backend.whackConfigPuts).toEqual([{ lowconf_skip_classes: [] }])
  await expect(gone).toHaveCount(0)
})

test('保存的请求还没回来时又改的，保存完还在，可以接着保存', async ({ page }) => {
  let release = () => {}
  backend.whackConfigHold = new Promise(resolve => { release = resolve })
  await params(page, '点击')
  const tap = field(page, '两次点击的最短间隔')
  const hole = field(page, '同一个洞两次点击的最短间隔')
  await tap.fill('200')
  await saveButton(page).click()
  await expect.poll(() => backend.whackConfigPuts).toEqual([{ tap_interval_ms: 200 }])

  // 请求还在路上：再改一项
  await hole.fill('400')
  release()
  await expect(page.locator('.wk-params-saved')).toHaveText('已保存，立即生效')
  await expect(page.locator('.wk-params-count')).toHaveText('1 项未保存')
  await expect(hole).toHaveValue('400')
  await expect(tap).toHaveValue('200')

  backend.whackConfigHold = null
  await saveButton(page).click()
  await expect(page.locator('.wk-params-done')).toHaveText('已保存，立即生效')
  expect(backend.whackConfigPuts).toEqual([{ tap_interval_ms: 200 }, { hole_interval_ms: 400 }])
})
