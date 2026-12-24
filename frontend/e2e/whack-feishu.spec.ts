import { expect, test } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

const BOSS = { id: 'ou_boss', name: '老板' }

/** 机器人设置好了、连着、允许了老板：通知靠它发。 */
function robotOn(): void {
  backend.whackRemote = { enabled: true, app_id: 'cli_a1b2c3', app_secret: 's3cret', users: [BOSS] }
  backend.whackRemoteLink = { state: 'connected', error: null, since: '2026-12-18T22:30:00' }
}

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
  for (const name of ['机器人', '通知', '能发的指令', '最近的指令']) {
    await expect(page.getByRole('region', { name, exact: true })).toBeVisible()
  }
})

test('通知：页面上只看不改——每一项写着现在怎么样、在飞书里说哪一句改它；在飞书里改了，页面自己跟着变', async ({ page }) => {
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '通知', exact: true })
  const state = card.locator('.mg-panel-heading .fs-pill')
  const facts = card.locator('.fs-fact')
  const send = card.getByRole('button', { name: '发一条测试通知' })
  const why = card.locator('#fs-notify-blocked')

  // 通知由机器人发：机器人还没设置，先说它
  await expect(state).toHaveText('机器人没开')
  await expect(facts.locator('dt')).toHaveText(['发到哪里', '通知', '大怪盈亏提醒', '自动停止点击时', '点击中出错、设备断开时'])
  await expect(facts.nth(0).locator('strong')).toHaveText('还没定')
  await expect(send).toBeDisabled()
  await expect(why).toHaveText('机器人没开着：先在「机器人」里填好凭据、打开它。')
  // 没有可以填、可以拨的设置：只有「发一条测试通知」
  await expect(card.getByRole('textbox')).toHaveCount(0)
  await expect(card.getByRole('switch')).toHaveCount(0)
  await expect(card.getByRole('button')).toHaveCount(1)
  await expect(card.getByText(/Webhook/)).toHaveCount(0)

  // 机器人开着、连上了，还没有人给它发过指令：通知还没有去处
  robotOn()
  await page.reload()
  await expect(state).toHaveText('还没定发到哪里')
  await expect(facts.nth(0)).toContainText('允许的人给机器人发的第一条指令在哪个会话里，就发到哪个会话')
  await expect(why).toHaveText('还没定发到哪个会话：先在飞书里给机器人发一句话。')
  await expect(send).toBeDisabled()

  // 老板在飞书里给机器人发了一句：那个会话成了通知的会话。页面自己读到
  backend.whackNotify = { enabled: true, chat: { group: false, by: '老板' }, on_stop: true, on_error: true, boss_net_threshold: 0 }
  await expect(facts.nth(0).locator('strong')).toHaveText('和「老板」的单聊', { timeout: 10_000 })
  await expect(state).toHaveText('开着：发到单聊')
  await expect(facts.nth(0)).toContainText('要换一个会话：在那个会话里对机器人说「通知 开」。')
  await expect(facts.nth(1)).toContainText('开着')
  await expect(facts.nth(1)).toContainText('全都不要了，说「通知 关」。')
  await expect(facts.nth(2).locator('strong')).toHaveText('关着')
  await expect(facts.nth(2)).toContainText('要打开，说「盈亏提醒 300」（数字自己定）。')
  await expect(facts.nth(3).locator('strong')).toHaveText('发一条本场总结')
  await expect(facts.nth(3)).toContainText('实际用时、盈亏金额、起止余额、点击数和停止原因')
  await expect(facts.nth(3)).toContainText('不要了，说「停止通知 关」。')
  await expect(facts.nth(4)).toContainText('不要了，说「出错通知 关」。')
  await expect(why).toHaveCount(0)
  await expect(send).toBeEnabled()

  // 在飞书里说了「盈亏提醒 120」「出错通知 关」：页面跟着变，每一项后面换成改回去的那句话
  backend.whackNotify = { ...backend.whackNotify, on_error: false, boss_net_threshold: 120 }
  await expect(facts.nth(2).locator('strong')).toHaveText('每多赚或多亏 120 提醒一次', { timeout: 10_000 })
  await expect(facts.nth(2)).toContainText('±120、±240')
  await expect(facts.nth(2)).toContainText('不要了说「盈亏提醒 关」。')
  await expect(facts.nth(4).locator('strong')).toHaveText('不发')
  await expect(facts.nth(4)).toContainText('要打开，说「出错通知 开」。')
  await expect(facts.nth(4)).toHaveClass(/fs-fact-off/)

  // 哪种都不要了：开着也不会发，说出来
  backend.whackNotify = { ...backend.whackNotify, on_stop: false, boss_net_threshold: 0 }
  await expect(state).toHaveText('开着，但哪种都不发', { timeout: 10_000 })

  // 说了「通知 关」：什么都不发，测试通知也发不了
  backend.whackNotify = { ...backend.whackNotify, enabled: false }
  await expect(state).toHaveText('关着', { timeout: 10_000 })
  await expect(facts.nth(1).locator('strong')).toHaveText('关着：什么都不发')
  await expect(facts.nth(1)).toContainText('要打开，在要收通知的会话里说「通知 开」。')
  await expect(why).toHaveText('通知关着：先在飞书里对机器人说「通知 开」。')
  await expect(send).toBeDisabled()

  // 页面一样都没改
  expect(backend.whackRemotePuts).toEqual([])
  expect(backend.whackNotifyTests).toBe(0)
})

test('通知：「发一条测试通知」由机器人发到定好的会话；飞书不收时写出原因，「最近一次」和卡片上的状态跟着变', async ({ page }) => {
  robotOn()
  backend.whackNotify = { enabled: true, chat: { group: true, by: '老板' }, on_stop: true, on_error: true, boss_net_threshold: 300 }
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '通知', exact: true })
  const state = card.locator('.mg-panel-heading .fs-pill')
  const send = card.getByRole('button', { name: '发一条测试通知' })
  await expect(state).toHaveText('开着：发到群里')
  await expect(card.locator('.fs-fact').nth(0).locator('strong')).toHaveText('「老板」定的一个群')
  await expect(card.locator('.fs-last')).toHaveCount(0)

  await send.click()
  await expect(card.getByRole('status').filter({ hasText: '测试通知发出去了' })).toBeVisible()
  await expect(card.getByText('最近一次：12-18 21:30 测试消息已发出')).toBeVisible()
  await expect(state).toHaveText('开着：发到群里')
  expect(backend.whackNotifyTests).toBe(1)

  // 飞书不收（机器人被移出了那个群）：原因写在页面上
  backend.whackNotifyRefusal = '机器人不在那个群里了：把它重新拉进群'
  await send.click()
  await expect(card.getByRole('alert').filter({ hasText: '发测试通知失败' })).toContainText('把它重新拉进群')
  await expect(card.getByText('最近一次：12-18 21:30 测试消息没发出去：机器人不在那个群里了')).toBeVisible()
  await expect(state).toHaveText('最近一次没发出去')
  expect(backend.whackNotifyTests).toBe(2)

  // 之后在飞书里把机器人拉回了群、说了一句「测试通知」：「最近一次」说的是那一条了，页面上那一下的失败不再留着
  backend.whackNotified = { at: '2026-12-18T21:31:00', kind: 'test', ok: true, error: null }
  await expect(card.getByText('最近一次：12-18 21:31 测试消息已发出')).toBeVisible({ timeout: 10_000 })
  await expect(card.getByRole('alert')).toHaveCount(0)
  await expect(state).toHaveText('开着：发到群里')
  expect(backend.whackRemotePuts).toEqual([])
})

test('通知：后端还是通知另外配置的那一版（状态里没有通知这一块）时说重启后端，机器人照常能用', async ({ page }) => {
  backend.whackNotify = null
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '通知', exact: true })
  await expect(card.locator('.mg-panel-heading .fs-pill')).toHaveText('没读到')
  await expect(card.getByText('没读到通知的设置：后端可能还是旧的，结束本次点击后重启后端，再刷新页面。')).toBeVisible()
  await expect(card.locator('.fs-fact')).toHaveCount(0)
  await expect(card.getByRole('button')).toHaveCount(0)
  await expect(page.getByRole('region', { name: '机器人', exact: true }).getByRole('switch', { name: '打开机器人' }))
    .toBeVisible()
})

test('机器人：换了一个应用，原来定的通知会话不再用——保存完说要重新定，通知那张卡片跟着变', async ({ page }) => {
  robotOn()
  backend.whackNotify = { enabled: true, chat: { group: false, by: '老板' }, on_stop: true, on_error: true, boss_net_threshold: 0 }
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '机器人', exact: true })
  const notify = page.getByRole('region', { name: '通知', exact: true })
  const where = notify.locator('.fs-fact').nth(0).locator('strong')
  await expect(where).toHaveText('和「老板」的单聊')

  // 只换 App Secret（还是那个应用）：通知的会话留着
  await card.getByRole('textbox', { name: 'App Secret' }).fill('n3wsecret')
  await card.getByRole('button', { name: '保存', exact: true }).click()
  const saved = card.getByRole('status').filter({ hasText: '已保存，正在用新的凭据连飞书' })
  await expect(saved).toBeVisible()
  await expect(saved).not.toContainText('重新定')
  await expect(where).toHaveText('和「老板」的单聊')

  // 换了 App ID：是另一个机器人了，原来的会话它发不进去
  await card.getByRole('textbox', { name: 'App ID' }).fill('cli_z9y8x7')
  await card.getByRole('button', { name: '保存', exact: true }).click()
  await expect(saved).toContainText('换了一个应用，通知发到哪里要重新定：给新的机器人发一句话')
  expect(backend.whackRemotePuts).toEqual([{ app_secret: 'n3wsecret' }, { app_id: 'cli_z9y8x7' }])
  await expect(where).toHaveText('还没定')
  await expect(notify.locator('.mg-panel-heading .fs-pill')).toHaveText('还没定发到哪里')
})

test('机器人：照着四步来——填应用的凭据、打开、连上、去飞书那边订阅消息再允许自己；没连上能重新连接；回话没发出去会提醒；能移除人、能关掉', async ({ page }) => {
  await page.goto('/?view=whack-feishu')
  const card = page.getByRole('region', { name: '机器人', exact: true })
  const state = card.locator('.mg-panel-heading .fs-pill')
  const turn = card.getByRole('switch', { name: '打开机器人' })
  const steps = card.locator('.fs-step')
  const link = card.locator('.fs-link')
  await expect(state).toHaveText('没设置')
  await expect(card.getByText('做到第 1 步，一共 4 步')).toBeVisible()
  await expect(steps).toHaveCount(4)
  await expect(steps.nth(0)).toHaveAttribute('aria-current', 'step')
  await expect(steps.nth(0)).toContainText('创建企业自建应用')
  await expect(steps.nth(1)).toContainText('打开机器人')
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
  // 允许了自己以后再发一句，那个会话就是收通知的地方
  await expect(steps.nth(3)).toContainText('允许以后再发一句，这个会话就成了收通知的地方')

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
  await expect(card.getByRole('status').filter({ hasText: '已关掉：不连飞书，不收指令，也不发通知' })).toBeVisible()
  expect(backend.whackRemotePuts[3]).toEqual({ enabled: false })
  await expect(link).toBeHidden()
  await expect(state).toHaveText('关着')
})

test('指令：指令表照后端给的画；「试一句」只看会被认成什么，不保存也不执行；最近收到的指令自己刷出来', async ({ page }) => {
  backend.whackFlows = [
    { id: 'f1', name: '换房间', steps: [], leaves_board: true, frame_width: null, frame_height: null, button: null },
  ]
  robotOn()
  await page.goto('/?view=whack-feishu')
  const commands = page.getByRole('region', { name: '能发的指令', exact: true })
  await expect(commands.locator('.fs-count')).toHaveText('8 种')
  await expect(commands.locator('.fs-commands tbody th')).toHaveText(['查看', '点击', '动作', '倍率', '通知'])
  await expect(commands.getByRole('row', { name: /倍率 5万/ })).toContainText('把游戏里的倍率调到这一档')
  // 改通知的那几句也在表里：通知的设置是对机器人说出来的
  await expect(commands.getByRole('row', { name: /盈亏提醒 300/ })).toContainText('大怪盈亏每多赚或多亏 300 提醒一次')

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

  // 最近的指令：机器人开着时页面自己读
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
  // 机器人没开：最近的指令那一块说明什么时候会有
  await expect(page.getByRole('region', { name: '最近的指令', exact: true }))
    .toContainText('机器人打开并连上以后，收到的会列在这里')
})
