import { expect, test, type Locator, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

/** 打开「打地鼠」页，参数翻到这一页。 */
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

test('「画面」页：低置信度截图可以按类型不看，按作用分组折叠着；键盘停在上面的数字里时也勾得上', async ({ page }) => {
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
  await expect(head).toContainText('每一类都看')
  await expect(skip.locator('summary')).toHaveText([
    /^小怪（1 类）\s*都没勾$/, /^大怪（1 类）\s*都没勾$/, /^特效和奖励（2 类）\s*都没勾$/, /^不点的（1 类）\s*都没勾$/,
  ])
  await expect(knocked).toBeHidden()
  await effects.locator('summary').click()

  // 键盘停在上面的数字里（它的说明展开着）：按下勾选框时说明不收起，勾选框不会从鼠标底下挪走
  await field(page, '每次点击最多存').focus()
  await expect(page.locator('#wk-param-lowconfMaxFrames-help')).toBeVisible()
  await press(page, skip.locator('label', { hasText: '小怪打掉' }))
  await expect(knocked).toBeChecked()
  await expect(head).toContainText('不看 1 类')
  await expect(effects.locator('summary')).toContainText('勾了 1 类')
  await expect(page.locator('.wk-params-count')).toHaveText('1 项未保存')

  await saveButton(page).click()
  await expect.poll(() => backend.whackConfigPuts).toEqual([{ lowconf_skip_classes: ['小怪打掉'] }])
  // 再翻到这一页：有勾上的那一组先展开着，别的还折着
  await page.getByRole('tab', { name: '点击', exact: true }).click()
  await page.getByRole('tab', { name: '画面', exact: true }).click()
  await expect(knocked).toBeVisible()
  await expect(knocked).toBeChecked()
  await expect(page.getByRole('checkbox', { name: '老鼠' })).toBeHidden()
})

test('「画面」页：现在的模型里没有的类型照样列出来，去掉勾后保存前还能勾回去', async ({ page }) => {
  backend.whackConfig.classes = [{ id: 0, name: '老鼠', role: 'mole', life_ms: 10600 }]
  backend.whackConfig.config.lowconf_skip_classes = ['换了模型才有的']
  await params(page, '画面')
  const head = page.locator('#wk-param-lowconf-skip .wk-reasons-head')
  const gone = page.getByRole('checkbox', { name: '换了模型才有的' })
  await expect(head).toContainText('不看 1 类')
  await expect(gone).toBeChecked()
  await gone.uncheck()
  await expect(head).toContainText('每一类都看')
  await gone.check()
  await expect(head).toContainText('不看 1 类')
  await expect(page.locator('.wk-params-count')).toHaveCount(0)
  await gone.uncheck()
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

test('「通知」页：填钉钉机器人的地址，先发一条测试再保存；地址不对存不了，钉钉不收时写出原因', async ({ page }) => {
  const webhook = 'https://oapi.dingtalk.com/robot/send?access_token=0123456789abcdef0123456789abcdef'
  await page.goto('/?view=whack')
  await page.getByRole('tab', { name: '通知', exact: true }).click()
  const address = page.getByRole('textbox', { name: 'Webhook 地址' })
  const send = page.getByRole('button', { name: '发一条测试' })
  const save = page.getByRole('button', { name: '保存通知设置' })
  await expect(address).toHaveValue('')
  await expect(page.getByText('空着：不发消息。')).toBeVisible()
  await expect(send).toBeDisabled()
  await expect(save).toBeDisabled()

  // 不是钉钉机器人的地址：说哪里不对，发不了也存不了
  await address.fill('https://example.com/hook')
  await expect(page.locator('#wk-notify-webhook-help')).toContainText('地址要以 https://oapi.dingtalk.com/robot/send?access_token= 开头')
  await expect(send).toBeDisabled()
  await expect(save).toBeDisabled()

  // 填对了：不用先保存就能试
  await address.fill(webhook)
  await send.click()
  await expect(page.getByRole('status').filter({ hasText: '测试消息已发出' })).toContainText('收到了记得点「保存」')
  await expect(page.getByText('最近一次：12-18 21:30 测试消息已发出')).toBeVisible()
  expect(backend.whackNotifyTests).toEqual([{ dingtalk_webhook: webhook, dingtalk_secret: '' }])
  expect(backend.whackNotifyPuts).toEqual([])

  // 换到别的页签再回来，填的还在；页签上写着有没保存的
  await page.getByRole('tab', { name: '点击', exact: true }).click()
  await page.getByRole('tab', { name: '通知，1 项未保存' }).click()
  await expect(address).toHaveValue(webhook)

  // 在地址里按回车：保存的是通知，不是参数
  await address.press('Enter')
  await expect(page.getByRole('status').filter({ hasText: '已保存，立即生效' })).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([{ dingtalk_webhook: webhook }])
  expect(backend.whackConfigPuts).toEqual([])
  await expect(save).toBeDisabled()
  await expect(page.getByRole('tab', { name: '通知', exact: true })).toBeVisible()

  // 只改勾选：只发改了的那一项
  await page.getByRole('checkbox', { name: /点击中出错、设备断开时/ }).uncheck()
  await save.click()
  await expect(page.getByRole('status').filter({ hasText: '已保存，立即生效' })).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([{ dingtalk_webhook: webhook }, { on_error: false }])

  // 钉钉不收：原因写在页面上，「最近一次」跟着变
  backend.whackNotifyRefusal = '机器人的安全设置是「自定义关键词」，消息里没有带着它：把关键词设成「打地鼠」'
  await send.click()
  await expect(page.getByRole('alert').filter({ hasText: '发测试消息失败' })).toContainText('把关键词设成「打地鼠」')
  await expect(page.getByText('最近一次：12-18 21:30 测试消息没发出去')).toBeVisible()
})
