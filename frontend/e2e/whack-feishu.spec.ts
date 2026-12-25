import { expect, test } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

test('飞书的事在单独的「来财飞书」页，不在「参数」面板里', async ({ page }) => {
  await page.goto('/?view=whack')
  await expect(page.getByRole('tab', { name: '类别', exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: '通知' })).toHaveCount(0)

  await page.getByRole('button', { name: '来财飞书', exact: true }).click()
  await expect(page).toHaveURL(/view=whack-feishu/)
  for (const name of ['通知', '遥控', '能发的指令', '最近的指令']) {
    await expect(page.getByRole('region', { name, exact: true })).toBeVisible()
  }
})

test('通知：旧后端可以照常改开关，不提交它不认识的阈值，也不显示它没有的开关', async ({ page }) => {
  delete backend.whackNotify.boss_net_threshold
  delete backend.whackNotify.on_reply
  backend.whackRemote = { enabled: true, app_id: 'cli_a1b2c3', app_secret: 's3cret', users: [] }
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '通知', exact: true })
  await expect(card.getByText(/当前后端还不支持大怪盈亏提醒/)).toBeVisible()
  await expect(card.getByLabel('大怪盈亏提醒阈值')).toHaveCount(0)
  await expect(card.getByRole('switch')).toHaveCount(2)
  await expect(card.getByRole('switch', { name: '遥控收到指令时' })).toHaveCount(0)
  // 回话去哪说不准：遥控那里不写
  await expect(page.getByRole('region', { name: '遥控', exact: true }).getByRole('switch', { name: '打开遥控' })).toBeChecked()
  await expect(page.locator('.fs-replies')).toHaveCount(0)
  await card.getByRole('switch', { name: '自动停止点击时' }).click()
  await expect(card.getByText('「自动停止点击时」不发了')).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([{ on_stop: false }])
})

test('通知：单独设置大怪盈亏阈值，保存后生效，填 0 关闭', async ({ page }) => {
  backend.whackNotify = {
    ...backend.whackNotify, feishu_webhook: 'https://open.feishu.cn/open-apis/bot/v2/hook/01234567',
    on_stop: false, on_error: false, on_reply: false,
  }
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '通知', exact: true })
  const threshold = card.getByLabel('大怪盈亏提醒阈值')
  const save = card.getByRole('button', { name: '保存', exact: true })
  const state = card.locator('.fs-pill')
  await expect(threshold).toHaveValue('0')
  for (const value of ['', '-5', '1.5', '1000001']) {
    await threshold.fill(value)
    await expect(threshold).toHaveAttribute('aria-invalid', 'true')
    await expect(save).toBeDisabled()
  }
  await card.getByRole('button', { name: '放弃' }).click()
  await expect(threshold).toHaveValue('0')
  await threshold.fill('120')
  await expect(card.getByText(/±120、±240/)).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([])
  await save.click()
  await expect(state).toContainText('大怪盈亏每 120 次')
  expect(backend.whackNotifyPuts).toEqual([{ boss_net_threshold: 120 }])
  await page.reload()
  await expect(threshold).toHaveValue('120')
  await threshold.fill('0')
  await threshold.press('Enter')
  await expect(state).toHaveText('地址填了，但不会发')
  expect(backend.whackNotifyPuts[1]).toEqual({ boss_net_threshold: 0 })
})

test('通知：填飞书群机器人的地址，先发一条测试再保存；地址不对存不了；开关点了就生效；飞书不收时写出原因', async ({ page }) => {
  const webhook = 'https://open.feishu.cn/open-apis/bot/v2/hook/0123abcd-4567-89ab-cdef-0123456789ab'
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '通知', exact: true })
  const state = card.locator('.mg-panel-heading .fs-pill')
  const address = card.getByRole('textbox', { name: 'Webhook 地址' })
  const send = card.getByRole('button', { name: '发一条测试' })
  const save = card.getByRole('button', { name: '保存', exact: true })
  await expect(state).toHaveText('没设置')
  await expect(address).toHaveValue('')
  await expect(card.getByText('空着：不发消息。')).toBeVisible()
  await expect(card.getByText(/本场总结，汇报实际用时、盈亏金额/)).toBeVisible()
  // 还没设置：怎么拿到地址的说明是展开着的
  await expect(card.getByText('群设置 → 群机器人 → 添加机器人 → 自定义机器人')).toBeVisible()
  await expect(card.getByText('关键词填「来财」（每条消息都以【来财】开头）')).toBeVisible()
  await expect(send).toBeDisabled()
  await expect(save).toBeDisabled()

  // 不是飞书机器人的地址：说哪里不对，发不了也存不了
  await address.fill('https://example.com/hook')
  await expect(card.locator('#fs-notify-webhook-help'))
    .toContainText('地址要以 https://open.feishu.cn/open-apis/bot/v2/hook/ 开头')
  await expect(send).toBeDisabled()
  await expect(save).toBeDisabled()

  // 填对了：不用先保存就能试
  await address.fill(webhook)
  await expect(card.getByText('改了，还没保存')).toBeVisible()
  await send.click()
  await expect(card.getByRole('status').filter({ hasText: '测试消息已发出' })).toContainText('收到了记得点「保存」')
  await expect(card.getByText('最近一次：12-18 21:30 测试消息已发出')).toBeVisible()
  expect(backend.whackNotifyTests).toEqual([{ feishu_webhook: webhook, feishu_secret: '' }])
  expect(backend.whackNotifyPuts).toEqual([])

  // 在地址里按回车：保存
  await address.press('Enter')
  await expect(card.getByRole('status').filter({ hasText: '已保存，立即生效' })).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([{ feishu_webhook: webhook }])
  await expect(save).toBeDisabled()
  await expect(card.getByText('改了，还没保存')).toBeHidden()
  await expect(state).toHaveText('开着：自动停止、出错或断开、遥控收到指令时发到群里')

  // 开关点了就生效：只发改了的那一项
  await card.getByRole('switch', { name: '点击中出错、设备断开时' }).uncheck()
  await expect(card.getByRole('status').filter({ hasText: '「点击中出错、设备断开时」不发了' })).toBeVisible()
  expect(backend.whackNotifyPuts[1]).toEqual({ on_error: false })
  await expect(state).toHaveText('开着：自动停止、遥控收到指令时发到群里')

  // 飞书不收：原因写在页面上，「最近一次」和卡片上的状态跟着变
  backend.whackNotifyRefusal = '机器人的安全设置是「自定义关键词」，消息里没有带着它：把关键词设成「来财」'
  await send.click()
  await expect(card.getByRole('alert').filter({ hasText: '发测试消息失败' })).toContainText('把关键词设成「来财」')
  await expect(card.getByText('最近一次：12-18 21:30 测试消息没发出去')).toBeVisible()
  await expect(state).toHaveText('最近一次没发出去')
  expect(backend.whackRemotePuts).toEqual([])
})

test('遥控：照着四步来——填应用的凭据、打开、连上、去飞书那边订阅消息再允许自己；没连上能重新连接；回话没发出去会提醒；能移除人、能关掉', async ({ page }) => {
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '遥控', exact: true })
  const state = card.locator('.mg-panel-heading .fs-pill')
  const turn = card.getByRole('switch', { name: '打开遥控' })
  const steps = card.locator('.fs-step')
  const link = card.locator('.fs-link')
  await expect(state).toHaveText('没设置')
  await expect(card.getByText('做到第 1 步，一共 4 步')).toBeVisible()
  await expect(steps).toHaveCount(4)
  await expect(steps.nth(0)).toHaveAttribute('aria-current', 'step')
  await expect(steps.nth(0)).toContainText('创建企业自建应用')
  await expect(link).toBeHidden()

  // 没填凭据：开不了，说了先填什么；填得不对也说
  await expect(turn).toBeDisabled()
  await expect(card.getByText('先填上面的 App ID 和 App Secret。')).toBeVisible()
  await card.getByRole('textbox', { name: 'App ID' }).fill('cli app')
  await expect(card.locator('#fs-remote-id-help')).toHaveText('App ID 是一串字母和数字，中间没有空格')

  // 填好了、没点保存就打开：凭据跟着一起存。飞书不让连：写出原因，停在第 3 步
  backend.whackRemoteRefusal = '飞书不认这组 App ID 和 App Secret'
  await card.getByRole('textbox', { name: 'App ID' }).fill(' cli_a1b2c3 ')
  await card.getByRole('textbox', { name: 'App Secret' }).fill('s3cret')
  await expect(card.getByText('上面改的会一起保存')).toBeVisible()
  await turn.check()
  await expect(card.getByRole('status').filter({ hasText: '已打开，正在连飞书' })).toBeVisible()
  expect(backend.whackRemotePuts).toEqual([{ enabled: true, app_id: 'cli_a1b2c3', app_secret: 's3cret' }])
  expect(backend.whackNotifyPuts).toEqual([])
  await expect(state).toHaveText('没连上飞书')
  await expect(link).toContainText('没连上：飞书不认这组 App ID 和 App Secret')
  await expect(card.getByText('做到第 3 步，一共 4 步')).toBeVisible()
  await expect(steps.nth(2)).toContainText('点「重新连接」')
  await expect(card.getByRole('button', { name: '保存', exact: true })).toBeHidden()

  // 在飞书那边改好了：重新连接
  await link.getByRole('button', { name: '重新连接' }).click()
  await expect(link).toContainText('连着飞书，可以发指令了（12-18 22:40 起）')
  expect(backend.whackRemoteReconnects).toBe(1)
  await expect(state).toHaveText('连着，但还没有允许任何人')
  await expect(steps.nth(3)).toHaveAttribute('aria-current', 'step')
  // 第四步在飞书那边做：订阅消息（要这边先连着）、开权限、发布
  await expect(steps.nth(3)).toContainText('订阅方式选「使用长连接接收事件」')
  await expect(steps.nth(3)).toContainText('im:message:send_as_bot')

  // 有人给机器人发了消息：页面自己读到，写出他是谁；点了「允许」才进名单
  backend.whackRemotePending = { id: 'ou_boss', name: '老板', at: '2026-12-18T22:31:00' }
  const pending = card.locator('.fs-pending')
  await expect(pending).toContainText('老板（ou_boss） 12-18 22:31 给机器人发了消息，还没被允许', { timeout: 10_000 })
  await expect(state).toHaveText('有人等着被允许')
  await pending.getByRole('button', { name: '允许', exact: true }).click()
  await expect(card.getByRole('status').filter({ hasText: '已允许：老板 发的指令会照做' })).toBeVisible()
  expect(backend.whackRemotePuts[1]).toEqual({ users: [{ id: 'ou_boss', name: '老板' }] })
  await expect(card.locator('.fs-users li')).toHaveText(['老板ou_boss移除'])
  await expect(pending).toBeHidden()
  await expect(state).toHaveText('连着飞书，可以发指令')

  // 四步都做完了：步骤自己收起来，还能点开再看
  await expect(card.getByText('四步都做完了')).toBeVisible()
  await expect(steps).toHaveCount(0)
  await card.getByRole('button', { name: /设置步骤/ }).click()
  await expect(steps).toHaveCount(4)
  await expect(steps.nth(0)).toContainText('飞书开放平台')

  // 指令照做了、回话没发出去（多半是应用没有发消息的权限）：页面自己读到，写出原因；之后回成了就不提了
  const unsent = card.locator('.fs-unsent')
  await expect(unsent).toBeHidden()
  backend.whackRemoteUnsent = { at: '2026-12-18T22:45:00', error: '应用没有发消息的权限：到飞书开放平台的应用里「权限管理」开通' }
  await expect(unsent).toHaveText(
    '12-18 22:45 有一句回话没发出去（指令照做了，只是飞书里看不到回答）：应用没有发消息的权限：到飞书开放平台的应用里「权限管理」开通',
    { timeout: 10_000 })
  await expect(state).toHaveText('指令收得到，但回话发不出去')
  backend.whackRemoteUnsent = null
  await expect(unsent).toBeHidden({ timeout: 10_000 })
  await expect(state).toHaveText('连着飞书，可以发指令')

  // 移除：名单空了
  await card.getByRole('button', { name: '移除 老板（ou_boss）' }).click()
  await expect(card.getByRole('status').filter({ hasText: '已移除：老板 发的指令不再做' })).toBeVisible()
  expect(backend.whackRemotePuts[2]).toEqual({ users: [] })
  await expect(card.getByText('还没有允许任何人：谁发的指令都不做')).toBeVisible()

  // 关掉：只关，不动别的
  await turn.uncheck()
  await expect(card.getByRole('status').filter({ hasText: '已关掉：不连飞书，不收指令' })).toBeVisible()
  expect(backend.whackRemotePuts[3]).toEqual({ enabled: false })
  await expect(link).toBeHidden()
  await expect(state).toHaveText('关着')
})

test('遥控的回话：通知填了地址就由群机器人发到群里，遥控那里写着；「遥控收到指令时」关掉就回在对话里', async ({ page }) => {
  backend.whackNotify = {
    ...backend.whackNotify, feishu_webhook: 'https://open.feishu.cn/open-apis/bot/v2/hook/0123abcd-4567-89ab-cdef-0123456789ab',
  }
  backend.whackRemote = {
    enabled: true, app_id: 'cli_a1b2c3', app_secret: 's3cret', users: [{ id: 'ou_boss', name: '老板' }],
  }
  backend.whackRemoteLink = { state: 'connected', error: null, since: '2026-12-18T22:30:00' }
  await page.goto('/?view=whack-feishu')
  const notify = page.getByRole('region', { name: '通知', exact: true })
  const remote = page.getByRole('region', { name: '遥控', exact: true })
  const state = notify.locator('.mg-panel-heading .fs-pill')
  const toggle = notify.getByRole('switch', { name: '遥控收到指令时' })
  const where = remote.locator('.fs-replies')
  await expect(toggle).toBeChecked()
  await expect(notify.getByText(/第一行写着回的是哪一句；开始、停止、改设置这类指令，后面接着现在的情况/)).toBeVisible()
  await expect(state).toHaveText('开着：自动停止、出错或断开、遥控收到指令时发到群里')
  await expect(where).toHaveText('回话由「通知」的群机器人发到群里，第一行写着回的是哪一句；不在和机器人的对话里回。')
  await expect(page.locator('.mg-toolbar-summary')).toContainText('遥控的回话也由发通知的群机器人发到群里')
  await remote.getByRole('button', { name: /设置步骤/ }).click()
  await expect(remote.locator('.fs-step').nth(3)).toContainText('第一次它会回「还没有允许你」（回在「通知」的群里）')

  // 群机器人发出了一句回话：遥控开着，页面自己读到通知的「最近一次」
  backend.whackNotifyLast = { at: '2026-12-25T10:05:00', kind: 'reply', ok: true }
  await expect(notify.getByText('最近一次：12-25 10:05 遥控的回话已发出')).toBeVisible({ timeout: 10_000 })

  // 关掉：回在和机器人的对话里
  await toggle.uncheck()
  await expect(notify.getByRole('status').filter({ hasText: '遥控的回话不发到群里了，回在和机器人的对话里' })).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([{ on_reply: false }])
  await expect(where).toHaveText('回话回在和机器人的对话里。想发到群里：在「通知」里填群机器人的地址，打开「遥控收到指令时」。')
  await expect(state).toHaveText('开着：自动停止、出错或断开时发到群里')
  await expect(page.locator('.mg-toolbar-summary')).toContainText('两边各用一个飞书机器人，各管各的。')
  await toggle.check()
  await expect(notify.getByRole('status').filter({ hasText: '遥控的回话会发到这个群里了' })).toBeVisible()
  expect(backend.whackNotifyPuts[1]).toEqual({ on_reply: true })
  await expect(where).toHaveText(/^回话由「通知」的群机器人发到群里/)
  expect(backend.whackRemotePuts).toEqual([])
})

test('指令：指令表照后端给的画；「试一句」只看会被认成什么，不保存也不执行；最近收到的指令自己刷出来', async ({ page }) => {
  backend.whackFlows = [
    { id: 'f1', name: '换房间', steps: [], leaves_board: true, frame_width: null, frame_height: null, button: null },
  ]
  backend.whackRemote = {
    enabled: true, app_id: 'cli_a1b2c3', app_secret: 's3cret', users: [{ id: 'ou_boss', name: '老板' }],
  }
  backend.whackRemoteLink = { state: 'connected', error: null, since: '2026-12-18T22:30:00' }
  await page.goto('/?view=whack-feishu')
  const commands = page.getByRole('region', { name: '能发的指令', exact: true })
  await expect(commands.locator('.fs-count')).toHaveText('6 种')
  await expect(commands.locator('.fs-commands tbody th')).toHaveText(['查看', '点击', '动作', '倍率'])
  await expect(commands.getByRole('row', { name: /倍率 5万/ })).toContainText('把游戏里的倍率调到这一档')

  // 自己打一句：不认得的说不认得
  const box = commands.getByRole('textbox', { name: '试一句' })
  const look = commands.getByRole('button', { name: '看它会做什么' })
  const answer = commands.getByRole('status')
  await expect(look).toBeDisabled()
  await box.fill('跳个舞')
  await box.press('Enter')
  await expect(answer).toHaveText('「跳个舞」认不出：没看懂这一句')

  // 表里的一句、存着的动作，点一下就填进去试
  await commands.getByRole('button', { name: '倍率 5万' }).click()
  await expect(box).toHaveValue('倍率 5万')
  await expect(answer).toHaveText('「倍率 5万」会：把游戏里的倍率调到这一档')
  await commands.getByRole('list', { name: '存着的动作' }).getByRole('button', { name: '换房间' }).click()
  await expect(answer).toHaveText('「换房间」会：执行动作「换房间」')
  expect(backend.whackRemoteTries).toEqual(['跳个舞', '倍率 5万', '换房间'])
  expect(backend.whackRemotePuts).toEqual([])

  // 最近的指令：开着遥控时页面自己读
  const recent = page.getByRole('region', { name: '最近的指令', exact: true })
  await expect(recent.getByText('还没有收到过指令。在飞书里给机器人发一句「状态」试试。')).toBeVisible()
  backend.whackRemoteRecent = [
    { at: '2026-12-18T22:32:00', name: '老板', text: '开始', reply: '开始点击了。' },
    { at: '2026-12-18T22:31:30', name: '老板', text: '状态', reply: '设备连着，没在点击' },
  ]
  const heard = recent.locator('.fs-recent li')
  await expect(heard).toHaveCount(2, { timeout: 10_000 })
  await expect(heard.first()).toHaveText('老板12-18 22:32开始开始点击了。')
  await expect(heard.last()).toContainText('设备连着，没在点击')
})

test('指令：还没有存着的动作时，说去哪里建', async ({ page }) => {
  await page.goto('/?view=whack-feishu')
  const commands = page.getByRole('region', { name: '能发的指令', exact: true })
  await expect(commands.getByText('还没有存着的动作')).toBeVisible()
  await expect(commands.getByRole('button', { name: '来财动作' })).toBeVisible()
  // 遥控没开：最近的指令那一块说明什么时候会有
  await expect(page.getByRole('region', { name: '最近的指令', exact: true }))
    .toContainText('遥控打开并连上以后，收到的会列在这里')
})
