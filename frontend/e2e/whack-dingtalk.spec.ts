import { expect, test } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
})

test('钉钉的事在单独的「打地鼠钉钉」页，不在「参数」面板里', async ({ page }) => {
  await page.goto('/?view=whack')
  await expect(page.getByRole('tab', { name: '类别', exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: '通知' })).toHaveCount(0)

  await page.getByRole('button', { name: '打地鼠钉钉', exact: true }).click()
  await expect(page).toHaveURL(/view=whack-dingtalk/)
  for (const name of ['通知', '遥控', '能发的指令', '最近的指令']) {
    await expect(page.getByRole('region', { name, exact: true })).toBeVisible()
  }
})

test('通知：填钉钉群机器人的地址，先发一条测试再保存；地址不对存不了；开关点了就生效；钉钉不收时写出原因', async ({ page }) => {
  const webhook = 'https://oapi.dingtalk.com/robot/send?access_token=0123456789abcdef0123456789abcdef'
  await page.goto('/?view=whack-dingtalk')
  const card = page.getByRole('region', { name: '通知', exact: true })
  const state = card.locator('.mg-panel-heading .dt-pill')
  const address = card.getByRole('textbox', { name: 'Webhook 地址' })
  const send = card.getByRole('button', { name: '发一条测试' })
  const save = card.getByRole('button', { name: '保存', exact: true })
  await expect(state).toHaveText('没设置')
  await expect(address).toHaveValue('')
  await expect(card.getByText('空着：不发消息。')).toBeVisible()
  // 还没设置：怎么拿到地址的说明是展开着的
  await expect(card.getByText('群设置 → 机器人 → 添加机器人 → 自定义')).toBeVisible()
  await expect(send).toBeDisabled()
  await expect(save).toBeDisabled()

  // 不是钉钉机器人的地址：说哪里不对，发不了也存不了
  await address.fill('https://example.com/hook')
  await expect(card.locator('#dt-notify-webhook-help'))
    .toContainText('地址要以 https://oapi.dingtalk.com/robot/send?access_token= 开头')
  await expect(send).toBeDisabled()
  await expect(save).toBeDisabled()

  // 填对了：不用先保存就能试
  await address.fill(webhook)
  await expect(card.getByText('改了，还没保存')).toBeVisible()
  await send.click()
  await expect(card.getByRole('status').filter({ hasText: '测试消息已发出' })).toContainText('收到了记得点「保存」')
  await expect(card.getByText('最近一次：12-18 21:30 测试消息已发出')).toBeVisible()
  expect(backend.whackNotifyTests).toEqual([{ dingtalk_webhook: webhook, dingtalk_secret: '' }])
  expect(backend.whackNotifyPuts).toEqual([])

  // 在地址里按回车：保存
  await address.press('Enter')
  await expect(card.getByRole('status').filter({ hasText: '已保存，立即生效' })).toBeVisible()
  expect(backend.whackNotifyPuts).toEqual([{ dingtalk_webhook: webhook }])
  await expect(save).toBeDisabled()
  await expect(card.getByText('改了，还没保存')).toBeHidden()
  await expect(state).toHaveText('开着：自动停止、出错或断开时发到群里')

  // 开关点了就生效：只发改了的那一项
  await card.getByRole('switch', { name: '点击中出错、设备断开时' }).uncheck()
  await expect(card.getByRole('status').filter({ hasText: '「点击中出错、设备断开时」不发了' })).toBeVisible()
  expect(backend.whackNotifyPuts[1]).toEqual({ on_error: false })
  await expect(state).toHaveText('开着：自动停止时发到群里')

  // 钉钉不收：原因写在页面上，「最近一次」和卡片上的状态跟着变
  backend.whackNotifyRefusal = '机器人的安全设置是「自定义关键词」，消息里没有带着它：把关键词设成「打地鼠」'
  await send.click()
  await expect(card.getByRole('alert').filter({ hasText: '发测试消息失败' })).toContainText('把关键词设成「打地鼠」')
  await expect(card.getByText('最近一次：12-18 21:30 测试消息没发出去')).toBeVisible()
  await expect(state).toHaveText('最近一次没发出去')
  expect(backend.whackRemotePuts).toEqual([])
})

test('遥控：照着四步来——填应用的凭据、打开、连上、允许自己；没连上能重新连接；能移除人、能关掉', async ({ page }) => {
  await page.goto('/?view=whack-dingtalk')
  const card = page.getByRole('region', { name: '遥控', exact: true })
  const state = card.locator('.mg-panel-heading .dt-pill')
  const turn = card.getByRole('switch', { name: '打开遥控' })
  const steps = card.locator('.dt-step')
  const link = card.locator('.dt-link')
  await expect(state).toHaveText('没设置')
  await expect(card.getByText('做到第 1 步，一共 4 步')).toBeVisible()
  await expect(steps).toHaveCount(4)
  await expect(steps.nth(0)).toHaveAttribute('aria-current', 'step')
  await expect(steps.nth(0)).toContainText('消息接收模式选「Stream 模式」')
  await expect(link).toBeHidden()

  // 没填凭据：开不了，说了先填什么；填得不对也说
  await expect(turn).toBeDisabled()
  await expect(card.getByText('先填上面的 Client ID 和 Client Secret。')).toBeVisible()
  await card.getByRole('textbox', { name: 'Client ID' }).fill('ding app')
  await expect(card.locator('#dt-remote-id-help')).toHaveText('Client ID 是一串字母和数字，中间没有空格')

  // 填好了、没点保存就打开：凭据跟着一起存。钉钉不让连：写出原因，停在第 3 步
  backend.whackRemoteRefusal = '钉钉不认这组 Client ID 和 Client Secret'
  await card.getByRole('textbox', { name: 'Client ID' }).fill(' dingapp123 ')
  await card.getByRole('textbox', { name: 'Client Secret' }).fill('s3cret')
  await expect(card.getByText('上面改的会一起保存')).toBeVisible()
  await turn.check()
  await expect(card.getByRole('status').filter({ hasText: '已打开，正在连钉钉' })).toBeVisible()
  expect(backend.whackRemotePuts).toEqual([{ enabled: true, client_id: 'dingapp123', client_secret: 's3cret' }])
  expect(backend.whackNotifyPuts).toEqual([])
  await expect(state).toHaveText('没连上钉钉')
  await expect(link).toContainText('没连上：钉钉不认这组 Client ID 和 Client Secret')
  await expect(card.getByText('做到第 3 步，一共 4 步')).toBeVisible()
  await expect(steps.nth(2)).toContainText('点「重新连接」')
  await expect(card.getByRole('button', { name: '保存', exact: true })).toBeHidden()

  // 在钉钉那边改好了：重新连接
  await link.getByRole('button', { name: '重新连接' }).click()
  await expect(link).toContainText('连着钉钉，可以发指令了（12-18 22:40 起）')
  expect(backend.whackRemoteReconnects).toBe(1)
  await expect(state).toHaveText('连着，但还没有允许任何人')
  await expect(steps.nth(3)).toHaveAttribute('aria-current', 'step')

  // 有人给机器人发了消息：页面自己读到，写出他是谁；点了「允许」才进名单
  backend.whackRemotePending = { id: 'manager42', name: '老板', at: '2026-12-18T22:31:00' }
  const pending = card.locator('.dt-pending')
  await expect(pending).toContainText('老板（manager42） 12-18 22:31 给机器人发了消息，还没被允许', { timeout: 10_000 })
  await expect(state).toHaveText('有人等着被允许')
  await pending.getByRole('button', { name: '允许', exact: true }).click()
  await expect(card.getByRole('status').filter({ hasText: '已允许：老板 发的指令会照做' })).toBeVisible()
  expect(backend.whackRemotePuts[1]).toEqual({ users: [{ id: 'manager42', name: '老板' }] })
  await expect(card.locator('.dt-users li')).toHaveText(['老板manager42移除'])
  await expect(pending).toBeHidden()
  await expect(state).toHaveText('连着钉钉，可以发指令')

  // 四步都做完了：步骤自己收起来，还能点开再看
  await expect(card.getByText('四步都做完了')).toBeVisible()
  await expect(steps).toHaveCount(0)
  await card.getByRole('button', { name: /设置步骤/ }).click()
  await expect(steps).toHaveCount(4)
  await expect(steps.nth(0)).toContainText('钉钉开放平台')

  // 移除：名单空了
  await card.getByRole('button', { name: '移除 老板（manager42）' }).click()
  await expect(card.getByRole('status').filter({ hasText: '已移除：老板 发的指令不再做' })).toBeVisible()
  expect(backend.whackRemotePuts[2]).toEqual({ users: [] })
  await expect(card.getByText('还没有允许任何人：谁发的指令都不做')).toBeVisible()

  // 关掉：只关，不动别的
  await turn.uncheck()
  await expect(card.getByRole('status').filter({ hasText: '已关掉：不连钉钉，不收指令' })).toBeVisible()
  expect(backend.whackRemotePuts[3]).toEqual({ enabled: false })
  await expect(link).toBeHidden()
  await expect(state).toHaveText('关着')
})

test('指令：指令表照后端给的画；「试一句」只看会被认成什么，不保存也不执行；最近收到的指令自己刷出来', async ({ page }) => {
  backend.whackFlows = [
    { id: 'f1', name: '换房间', steps: [], leaves_board: true, frame_width: null, frame_height: null, button: null },
  ]
  backend.whackRemote = {
    enabled: true, client_id: 'dingapp123', client_secret: 's3cret', users: [{ id: 'manager42', name: '老板' }],
  }
  backend.whackRemoteLink = { state: 'connected', error: null, since: '2026-12-18T22:30:00' }
  await page.goto('/?view=whack-dingtalk')
  const commands = page.getByRole('region', { name: '能发的指令', exact: true })
  await expect(commands.locator('.dt-count')).toHaveText('6 种')
  await expect(commands.locator('.dt-commands tbody th')).toHaveText(['查看', '点击', '动作', '倍率'])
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
  await expect(recent.getByText('还没有收到过指令。在钉钉里给机器人发一句「状态」试试。')).toBeVisible()
  backend.whackRemoteRecent = [
    { at: '2026-12-18T22:32:00', name: '老板', text: '开始', reply: '开始点击了。' },
    { at: '2026-12-18T22:31:30', name: '老板', text: '状态', reply: '设备连着，没在点击' },
  ]
  const heard = recent.locator('.dt-recent li')
  await expect(heard).toHaveCount(2, { timeout: 10_000 })
  await expect(heard.first()).toHaveText('老板12-18 22:32开始开始点击了。')
  await expect(heard.last()).toContainText('设备连着，没在点击')
})

test('指令：还没有存着的动作时，说去哪里建', async ({ page }) => {
  await page.goto('/?view=whack-dingtalk')
  const commands = page.getByRole('region', { name: '能发的指令', exact: true })
  await expect(commands.getByText('还没有存着的动作')).toBeVisible()
  await expect(commands.getByRole('button', { name: '打地鼠动作' })).toBeVisible()
  // 遥控没开：最近的指令那一块说明什么时候会有
  await expect(page.getByRole('region', { name: '最近的指令', exact: true }))
    .toContainText('遥控打开并连上以后，收到的会列在这里')
})
