import { expect, test, type Locator, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'
import { WhackReplayBackend, replayPlan, replaySession } from './whack-replay'

// 「来财复盘」页。样本（whack-replay.ts）是三场：第 12、11 场读到了余额，第 10 场一笔都没读到；每一场都是同样的
// 六只大怪（白熊、龙龟、狮子、牛魔王、火焰鸟、腾蛇），大怪的 id 是 场次 × 100 + 第几只。示例有两个：「超时升一档」
// （起始档 5 万，一条「大怪超时 → 升 1 档」）、「一直用 20 万」（没有规则）。

let backend: FakeBackend
let replay: WhackReplayBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  await backend.install(page)
  // 后装的先接到请求：复盘的接口由它回，别的仍由 FakeBackend 回
  replay = new WhackReplayBackend()
  await replay.install(page)
})

const open = (page: Page) => page.goto('/?view=whack-replay')
const sessionSelect = (page: Page) => page.getByRole('combobox', { name: '对局' })
const scopeButton = (page: Page, name: '这一场' | '全部场次') =>
  page.getByRole('group', { name: '范围' }).getByRole('button', { name, exact: true })
const timeline = (page: Page, sessionId: number) => page.getByRole('img', { name: `第 ${sessionId} 场的时间线` })
/** 「每一只大怪」表里的每一行，按开打的先后。 */
const bossRows = (page: Page) => page.locator('.wr-boss tbody tr')
const bossHeads = (page: Page) => page.locator('.wr-boss').getByRole('columnheader')

const editor = (page: Page) => page.getByRole('region', { name: '倍率方案' })
const planSelect = (page: Page) => editor(page).getByRole('combobox', { name: '方案', exact: true })
const createSelect = (page: Page) => editor(page).getByRole('combobox', { name: '新建方案' })
const saveButton = (page: Page) => editor(page).getByRole('button', { name: '保存方案' })
const result = (page: Page) => page.getByRole('region', { name: '重放结果' })
/** 结果卡的列头：第一个是给读屏读的「这一场的数」，后面是几份数各自的名字。 */
const resultHeads = (page: Page) => result(page).getByRole('columnheader')
const RULED = ['这一场的数', '实际', '只用起始档', '规则下']
const ONLY_ACTUAL = ['这一场的数', '实际']
const shuffle = (page: Page) => page.getByRole('region', { name: '是规则，还是运气' })
const success = (page: Page) => page.locator('.message-success')

/** 照「超时升一档」那个示例新建一个方案，等页面按它重放完。 */
async function createFromExample(page: Page) {
  await createSelect(page).selectOption({ label: '示例：超时升一档' })
  await expect(resultHeads(page)).toHaveText(RULED)
}

/**
 * 压着读方案的回答：从现在起的都先不给。stop：后来的不再压；release：压着的放出去，说的是它们来的那一刻存着的方案。
 */
async function holdPlans(page: Page) {
  let holding = true
  let release = () => {}
  const released = new Promise<void>(resolve => { release = resolve })
  await page.route(url => url.pathname === '/api/whack/replay/plans', async route => {
    if (!holding || route.request().method() !== 'GET') {
      await route.fallback()
      return
    }
    const json = { ok: true, plans: replay.plans, examples: replay.examples }
    await released
    // 开发模式下页面一打开会先发一次又马上取消：那一次没有人收
    await route.fulfill({ json }).catch(() => undefined)
  })
  return { stop: () => { holding = false }, release }
}

async function box(target: Locator) {
  const rect = await target.boundingBox()
  if (!rect) throw new Error('要量的东西不在页面上')
  return rect
}

test('打开「来财复盘」先看最新的一场：时间线、每一只大怪、实际的数；没选方案时不套规则', async ({ page }) => {
  await open(page)
  await expect(page.getByRole('button', { name: '来财复盘', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(sessionSelect(page)).toHaveValue('12')
  await expect(sessionSelect(page).locator('option')).toHaveCount(3)
  await expect(sessionSelect(page).locator('option:checked')).toContainText('第 12 场')
  await expect(sessionSelect(page).locator('option:checked')).toContainText('大怪 6 只')

  await expect(timeline(page, 12)).toBeVisible()
  await expect(bossRows(page)).toHaveCount(6)
  await expect(bossRows(page).locator('td:nth-child(3)')).toHaveText(['白熊', '龙龟', '狮子', '牛魔王', '火焰鸟', '腾蛇'])
  await expect(bossHeads(page).filter({ hasText: '规则下' })).toHaveCount(0)

  await expect(planSelect(page)).toHaveValue('')
  await expect(editor(page)).toContainText('现在只看实际')
  await expect(resultHeads(page)).toHaveText(ONLY_ACTUAL)
  await expect(result(page)).toContainText('现在只有实际的数')
  expect(replay.lastRun).toEqual({ session_id: 12, plan: null })

  // 最新的那一场没有更晚的；更早的一场一场往回走
  const step = page.getByRole('group', { name: '换一场' })
  await expect(step.getByRole('button', { name: '下一场' })).toBeDisabled()
  await step.getByRole('button', { name: '上一场' }).click()
  await expect(sessionSelect(page)).toHaveValue('11')
  await expect(timeline(page, 11)).toBeVisible()
  await expect.poll(() => replay.lastRun).toEqual({ session_id: 11, plan: null })
  await step.getByRole('button', { name: '下一场' }).click()
  await expect(sessionSelect(page)).toHaveValue('12')
})

test('照示例新建一个方案：页面马上按它重放，结果卡三份数并排，表格多出「规则下」「触发」两列', async ({ page }) => {
  await open(page)
  await expect(resultHeads(page)).toHaveText(ONLY_ACTUAL)
  await createFromExample(page)

  await expect(editor(page).getByRole('textbox', { name: '方案名' })).toHaveValue('超时升一档')
  await expect(planSelect(page).locator('option:checked')).toHaveText('超时升一档（没保存）')
  await expect(editor(page).getByRole('combobox', { name: '起始档' })).toHaveValue('50000')
  await expect(editor(page).getByRole('combobox', { name: '第 1 条规则的条件' })).toHaveValue('timeout')
  await expect(editor(page)).toContainText('有没保存的修改')

  // 发去重放的就是这个方案：新的 id，内容照示例
  const sent = replay.lastRun.plan
  expect(sent).toMatchObject({ name: '超时升一档', base: 50_000, rules: [{ when: { kind: 'timeout', count: 1 }, then: { kind: 'step', by: 1 } }] })
  expect(sent?.id).not.toBe('ex-timeout')

  await expect(bossHeads(page).filter({ hasText: '规则下' })).toHaveCount(1)
  await expect(bossHeads(page).filter({ hasText: '触发' })).toHaveCount(1)
  // 超时的两只（白熊、狮子）触发了第 1 条规则
  await expect(bossRows(page).nth(0).locator('.wr-tag')).toHaveCount(1)
  await expect(bossRows(page).nth(1).locator('.wr-tag')).toHaveCount(0)
  await expect(bossRows(page).nth(2).locator('.wr-tag')).toHaveCount(1)
  await expect(editor(page)).toContainText('本场触发 5 次')
  await expect(result(page)).toContainText('重放假定换了倍率以后每一下的结果不变')
})

test('改规则的参数页面跟着重放；方案不合格时写出哪里不对，不重放也不能保存', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  const count = editor(page).getByRole('spinbutton', { name: '第 1 条规则满几只' })

  await count.fill('3')
  await expect.poll(() => replay.lastRun.plan?.rules[0].when.count).toBe(3)
  await expect(editor(page)).toContainText('本场触发 3 次')

  await editor(page).getByRole('combobox', { name: '第 1 条规则的动作' }).selectOption({ label: '回到起始档' })
  await expect.poll(() => replay.lastRun.plan?.rules[0].then.kind).toBe('base')
  await expect(editor(page).getByRole('spinbutton', { name: '第 1 条规则升降的档数' })).toHaveCount(0)

  // 只改名字不用重算：名字不在重放的内容里
  const sent = replay.runs.length
  await editor(page).getByRole('textbox', { name: '方案名' }).fill('超时回起始档')
  await expect(planSelect(page).locator('option:checked')).toHaveText('超时回起始档（没保存）')

  await count.fill('0')
  const problem = '第 1 条规则：满几只要在 1 到 50 之间'
  await expect(editor(page).locator('.wr-plan-foot')).toContainText(problem)
  await expect(saveButton(page)).toBeDisabled()
  await expect(result(page)).toContainText(problem)
  await expect(result(page)).toContainText('改好以后会自动重放；下面是改之前的结果')
  // 等过了「手停下来再算」的那一会儿：一次都没再发
  await page.waitForTimeout(700)
  expect(replay.runs).toHaveLength(sent)

  await count.fill('2')
  await expect(editor(page).locator('.wr-plan-foot')).not.toContainText(problem)
  await expect(saveButton(page)).toBeEnabled()
  await expect.poll(() => replay.lastRun.plan?.rules[0].when.count).toBe(2)
  await expect(result(page)).not.toContainText(problem)
})

test('追分和「赚到本金的百分之几就停」：填了就跟着重放、存得下；没设「赚了就停」时说不会追', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  const chase = editor(page).getByRole('spinbutton', { name: '追分的倍数' })
  const share = editor(page).getByRole('spinbutton', { name: '赚到本金的百分之几就停' })
  await expect(chase).toHaveValue('0')
  await expect(share).toHaveValue('0')
  expect(replay.lastRun.plan).toMatchObject({ stop_gain_pct: 0, chase: 0 })
  await expect(result(page).getByRole('columnheader', { name: '只用起始档' })).not.toHaveAttribute('title', /追分/)

  // 只填追分：没有目标，不会追
  await chase.fill('800')
  await expect.poll(() => replay.lastRun.plan?.chase).toBe(800)
  await expect(editor(page)).toContainText('没设「赚了就停」，不会追')
  await share.fill('18')
  await expect.poll(() => replay.lastRun.plan?.stop_gain_pct).toBe(18)
  await expect(editor(page)).not.toContainText('没设「赚了就停」，不会追')
  await expect(result(page).getByRole('columnheader', { name: '只用起始档' })).toHaveAttribute('title', /追分照加/)

  // 出了范围：写出哪里不对，不重放，也不能保存
  await chase.fill('100001')
  const problem = '追分的倍数要在 0 到 100000 之间'
  await expect(editor(page).locator('.wr-plan-foot')).toContainText(problem)
  await expect(saveButton(page)).toBeDisabled()
  await chase.fill('300')
  await expect(saveButton(page)).toBeEnabled()
  await expect.poll(() => replay.lastRun.plan?.chase).toBe(300)

  await saveButton(page).click()
  await expect(success(page)).toContainText('方案「超时升一档」已保存')
  expect(replay.saved.plans[0]).toMatchObject({ stop_gain_pct: 18, chase: 300 })

  // 「追分怎么算」：点开才看得见
  const how = editor(page).getByText('「只用起始档」那一份也带着追分', { exact: false })
  await expect(how).toBeHidden()
  await editor(page).getByText('追分怎么算', { exact: true }).click()
  await expect(how).toBeVisible()
})

test('保存方案：存到后端，下次打开这一页还用它；放弃修改回到存下来的那一份', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  await saveButton(page).click()
  await expect(success(page)).toContainText('方案「超时升一档」已保存')
  expect(replay.saved.plans).toHaveLength(1)
  const stored = replay.saved.plans[0]
  expect(stored).toMatchObject({ name: '超时升一档', base: 50_000 })
  await expect(planSelect(page)).toHaveValue(stored.id)
  await expect(planSelect(page).locator('option:checked')).toHaveText('超时升一档')
  await expect(saveButton(page)).toBeDisabled()

  // 改了没存：标着「没保存」；放弃修改回到存下来的那一份
  await editor(page).getByRole('combobox', { name: '起始档' }).selectOption('100000')
  await expect(planSelect(page).locator('option:checked')).toHaveText('超时升一档（没保存）')
  await expect.poll(() => replay.lastRun.plan?.base).toBe(100_000)
  await editor(page).getByRole('button', { name: '放弃修改' }).click()
  await expect(editor(page).getByRole('combobox', { name: '起始档' })).toHaveValue('50000')
  await expect.poll(() => replay.lastRun.plan?.base).toBe(50_000)
  expect(replay.puts).toHaveLength(1)

  // 重新打开：还是这个方案，第一次重放就带着它
  const sent = replay.runs.length
  await page.reload()
  await expect(planSelect(page)).toHaveValue(stored.id)
  await expect(resultHeads(page)).toHaveText(RULED)
  expect(replay.runs.length).toBeGreaterThan(sent)
  expect(replay.runs.slice(sent).map(run => run.plan?.id ?? null)).toEqual(replay.runs.slice(sent).map(() => stored.id))
})

test('删除方案要先确认；删掉以后回到不套规则', async ({ page }) => {
  replay.plans = [replayPlan('p-keep', '留着的'), replayPlan('p-gone', '要删的', { base: 200_000 })]
  await open(page)
  await planSelect(page).selectOption('p-gone')
  await expect(resultHeads(page)).toHaveText(RULED)

  await editor(page).getByRole('button', { name: '删除方案' }).click()
  const confirm = editor(page).getByRole('group', { name: '确认删除' })
  await expect(confirm).toContainText('删除「要删的」？')
  // 取消：什么都没动
  await confirm.getByRole('button', { name: '取消' }).click()
  await expect(confirm).toHaveCount(0)
  expect(replay.puts).toHaveLength(0)

  await editor(page).getByRole('button', { name: '删除方案' }).click()
  await confirm.getByRole('button', { name: '删除', exact: true }).click()
  await expect(success(page)).toContainText('方案「要删的」已删除')
  expect(replay.saved.plans.map(plan => plan.id)).toEqual(['p-keep'])
  await expect(planSelect(page)).toHaveValue('')
  await expect(planSelect(page).locator('option')).toHaveText(['不套规则（只看实际）', '留着的'])
  await expect(resultHeads(page)).toHaveText(ONLY_ACTUAL)
})

test('没保存的修改换到别的方案、去别的页都还在，下拉里标着是哪几个；重新打开网页才没有', async ({ page }) => {
  replay.plans = [replayPlan('p-a', '甲'), replayPlan('p-b', '乙', { base: 200_000 })]
  await open(page)
  const options = planSelect(page).locator('option')
  const base = editor(page).getByRole('combobox', { name: '起始档' })
  const name = editor(page).getByRole('textbox', { name: '方案名' })
  await planSelect(page).selectOption('p-a')
  await base.selectOption('100000')
  await expect(options).toHaveText(['不套规则（只看实际）', '甲（没保存）', '乙'])

  await planSelect(page).selectOption('p-b')
  await expect(base).toHaveValue('200000')
  await expect(options).toHaveText(['不套规则（只看实际）', '甲（没保存）', '乙'])
  // 一个字一个字地打：名字末尾的空格留得住
  await name.press('End')
  await name.pressSequentially(' 改')
  await expect(name).toHaveValue('乙 改')
  await expect(options).toHaveText(['不套规则（只看实际）', '甲（没保存）', '乙 改（没保存）'])

  await page.getByRole('button', { name: '来财', exact: true }).click()
  await expect(editor(page)).toHaveCount(0)
  await page.getByRole('button', { name: '来财复盘', exact: true }).click()
  await expect(planSelect(page)).toHaveValue('p-b')
  await expect(name).toHaveValue('乙 改')
  await planSelect(page).selectOption('p-a')
  await expect(base).toHaveValue('100000')
  await expect.poll(() => replay.lastRun.plan).toMatchObject({ id: 'p-a', base: 100_000 })
  expect(replay.puts).toHaveLength(0)

  await page.reload()
  await expect(planSelect(page)).toHaveValue('p-a')
  await expect(options).toHaveText(['不套规则（只看实际）', '甲', '乙'])
  await expect(base).toHaveValue('50000')
})

test('保存是在后端现在存着的那一份上改：别的标签页刚存过的方案不会被冲掉', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  // 这一页打开以后，别的标签页存了一个
  replay.plans = [replayPlan('p-other', '别处存的')]
  await saveButton(page).click()
  await expect(success(page)).toContainText('方案「超时升一档」已保存')
  expect(replay.saved.plans.map(plan => plan.name)).toEqual(['别处存的', '超时升一档'])
  await expect(planSelect(page).locator('option')).toHaveText(['不套规则（只看实际）', '别处存的', '超时升一档'])
})

test('保存到一半就去了别的页：照样存完，回来看到的就是存好的', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  const plans = await holdPlans(page)
  const asked = page.waitForRequest(request => new URL(request.url()).pathname === '/api/whack/replay/plans')
  await saveButton(page).click()
  await asked
  await page.getByRole('button', { name: '来财', exact: true }).click()
  await expect(editor(page)).toHaveCount(0)
  expect(replay.puts).toHaveLength(0)

  plans.stop()
  plans.release()
  await expect.poll(() => replay.puts.length).toBe(1)
  expect(replay.saved.plans.map(plan => plan.name)).toEqual(['超时升一档'])
  await page.getByRole('button', { name: '来财复盘', exact: true }).click()
  await expect(planSelect(page).locator('option:checked')).toHaveText('超时升一档')
  await expect(saveButton(page)).toBeDisabled()
})

test('打开时读方案的回答来得比保存还晚：说的是保存之前的，不要它', async ({ page }) => {
  const plans = await holdPlans(page)
  await open(page)
  await createSelect(page).selectOption({ label: '空白方案' })
  plans.stop()
  await saveButton(page).click()
  await expect(success(page)).toContainText('方案「新方案」已保存')

  const late = page.waitForResponse(response => new URL(response.url()).pathname === '/api/whack/replay/plans')
  plans.release()
  await late
  await expect(resultHeads(page)).toHaveText(RULED)
  await expect(planSelect(page).locator('option')).toHaveText(['不套规则（只看实际）', '新方案'])
  await expect(planSelect(page)).toHaveValue(replay.saved.plans[0].id)
})

test('已保存的方案没读出来：说一声，实际的数照样看；这时存不了，不会把原来的冲掉；再读一次就都有了', async ({ page }) => {
  replay.plans = [replayPlan('p-old', '原来的')]
  replay.plansBroken = true
  await open(page)
  const unread = editor(page).locator('.wr-plan-unread')
  await expect(unread).toContainText('已保存的方案没读出来，下拉里没有它们。')
  await expect(page.getByRole('alert')).toContainText('读取方案失败：读写保存目录失败：Permission denied')
  await expect(bossRows(page)).toHaveCount(6)

  // 新建的照样能用，只是存不了
  await createSelect(page).selectOption({ label: '空白方案' })
  await expect(resultHeads(page)).toHaveText(RULED)
  await saveButton(page).click()
  await expect(page.getByRole('alert')).toContainText('保存方案失败：读写保存目录失败：Permission denied')
  expect(replay.puts).toHaveLength(0)
  await expect(planSelect(page).locator('option:checked')).toHaveText('新方案（没保存）')

  replay.plansBroken = false
  await unread.getByRole('button', { name: '再读一次' }).click()
  await expect(unread).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(planSelect(page).locator('option')).toHaveText(['不套规则（只看实际）', '原来的', '新方案（没保存）'])
  await saveButton(page).click()
  await expect(success(page)).toContainText('方案「新方案」已保存')
  expect(replay.saved.plans.map(plan => plan.name)).toEqual(['原来的', '新方案'])
})

test('方案还没改好时换一场：先看到这一场实际的数，改好以后再按它重放', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  const count = editor(page).getByRole('spinbutton', { name: '第 1 条规则满几只' })
  await count.fill('0')
  await expect(result(page)).toContainText('改好以后会自动重放；下面是改之前的结果')

  await sessionSelect(page).selectOption('11')
  await expect(timeline(page, 11)).toBeVisible()
  await expect(resultHeads(page)).toHaveText(ONLY_ACTUAL)
  await expect(result(page)).toContainText('改好以后会自动重放；下面先只列实际的数')
  await expect(bossHeads(page).filter({ hasText: '规则下' })).toHaveCount(0)
  expect(replay.lastRun).toEqual({ session_id: 11, plan: null })

  await count.fill('2')
  await expect(resultHeads(page)).toHaveText(RULED)
  expect(replay.lastRun).toMatchObject({ session_id: 11, plan: { rules: [{ when: { count: 2 } }] } })
})

test('改了方案以后重放没成：旧的结果留着，写明是改之前的；点「刷新」再试', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  const stale = result(page).locator('.wr-result-stale')
  await expect(stale).toHaveCount(0)

  replay.runBroken = true
  await editor(page).getByRole('combobox', { name: '起始档' }).selectOption('100000')
  await expect(stale).toHaveText('这次重放没成，下面是改之前的结果。点「刷新」再试一次。')
  await expect(page.getByRole('alert')).toContainText('重放失败：读不了对局的记录，过一会儿再试')
  await expect(resultHeads(page)).toHaveText(RULED)

  replay.runBroken = false
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(stale).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(replay.lastRun).toMatchObject({ session_id: 12, plan: { base: 100_000 } })
})

test('这一场没读出来：左栏写着怎么办，再试一次就好', async ({ page }) => {
  replay.runBroken = true
  await open(page)
  await expect(page.getByRole('heading', { name: '这一场没读出来' })).toBeVisible()
  await expect(page.getByRole('alert')).toContainText('重放失败：读不了对局的记录，过一会儿再试')
  replay.runBroken = false
  await page.locator('.wr-waiting').getByRole('button', { name: '再试一次' }).click()
  await expect(bossRows(page)).toHaveCount(6)
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('表格里选一只，时间线上跟着标出来；在时间线上按方向键换一只，回车看它的每一下', async ({ page }) => {
  await open(page)
  await expect(bossRows(page)).toHaveCount(6)
  await expect(page.locator('.wr-tl-picked')).toHaveCount(0)

  await bossRows(page).nth(1).locator('td').nth(2).click()
  await expect(bossRows(page).nth(1)).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('.wr-tl-picked')).toHaveCount(1)

  await timeline(page, 12).focus()
  await page.keyboard.press('ArrowRight')
  await expect(bossRows(page).nth(2)).toHaveAttribute('aria-selected', 'true')
  await expect(bossRows(page).nth(1)).toHaveAttribute('aria-selected', 'false')
  await expect(page.locator('.wr-tl-picked')).toHaveCount(1)

  // 第 12 场的第 3 只是 1203
  const asked = page.waitForRequest(request => new URL(request.url()).pathname === '/api/whack/events/1203')
  await page.keyboard.press('Enter')
  await asked
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  // 看完回来还选着那一只
  await expect(bossRows(page).nth(2)).toHaveAttribute('aria-selected', 'true')

  // 行尾的「每一下」也能打开，Esc 取消选中
  await bossRows(page).nth(4).getByRole('button', { name: '第 5 只火焰鸟的每一下' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(bossRows(page).nth(4)).toHaveAttribute('aria-selected', 'true')
  await timeline(page, 12).focus()
  await page.keyboard.press('Escape')
  await expect(page.locator('.wr-boss tbody tr[aria-selected="true"]')).toHaveCount(0)
})

test('全部场次：点了按钮才重放；没读到余额的一场不算；点一场回去看它', async ({ page }) => {
  await open(page)
  await expect(bossRows(page)).toHaveCount(6)
  await scopeButton(page, '全部场次').click()
  const all = page.locator('.wr-all')
  const runAll = all.getByRole('button', { name: '重放全部场次' })
  // 没有方案：没有可重放的
  await expect(runAll).toBeDisabled()
  await expect(all).toContainText('先在右边选一个方案')

  await createSelect(page).selectOption({ label: '示例：超时升一档' })
  await expect(runAll).toBeEnabled()
  expect(replay.alls).toHaveLength(0)
  await runAll.click()

  const rows = all.locator('.wr-all-table tbody tr')
  await expect(rows).toHaveCount(2)
  await expect(rows.locator('th')).toHaveText(['第 12 场', '第 11 场'])
  await expect(all).toContainText('没算：重放不了的 1 场。')
  await expect(all).toContainText('用了 1.2 秒')
  expect(replay.alls).toHaveLength(1)
  expect(replay.alls[0].plan).toMatchObject({ name: '超时升一档', base: 50_000 })

  // 方案改过以后旧结果留着，标成改之前的
  await editor(page).getByRole('combobox', { name: '起始档' }).selectOption('100000')
  await expect(all.getByRole('status')).toHaveText('方案改过了，下面是改之前的结果')
  expect(replay.alls).toHaveLength(1)

  await rows.filter({ hasText: '第 11 场' }).click()
  await expect(sessionSelect(page)).toHaveValue('11')
  await expect(scopeButton(page, '这一场')).toHaveAttribute('aria-pressed', 'true')
  await expect(timeline(page, 11)).toBeVisible()
  await expect.poll(() => replay.lastRun).toMatchObject({ session_id: 11, plan: { base: 100_000 } })
})

/** 「全部场次」上面一排数字里叫 label 的那一个：大的数在 strong 里，下面一行小字在 small 里。 */
const allFact = (page: Page, label: string) =>
  page.locator('.wr-all .ws-figure').filter({ has: page.locator('dt').getByText(label, { exact: true }) })

test('全部场次：比实际好的 / 差的、止盈、止损各占几成；方案改过以后说的还是算的时候的止盈', async ({ page }) => {
  await open(page)
  await scopeButton(page, '全部场次').click()
  const all = page.locator('.wr-all')
  const runAll = all.getByRole('button', { name: '重放全部场次' })
  await createSelect(page).selectOption({ label: '示例：超时升一档' })
  await runAll.click()

  // 起始档 5 万：第 11、12 场规则下 220 万、120 万，实际都是 340 万
  const versus = allFact(page, '比实际好的 / 差的')
  await expect(versus.locator('strong')).toHaveText('0 / 2')
  await expect(versus.locator('small')).toHaveText('规则下 − 实际：−340万')
  // 示例没设止盈止损
  await expect(allFact(page, '止盈').locator('strong')).toHaveText('—')
  await expect(allFact(page, '止盈').locator('small')).toHaveText('方案没设赚到多少就停')
  await expect(allFact(page, '止损').locator('small')).toHaveText('方案没设亏到多少就停')

  await editor(page).getByRole('spinbutton', { name: '赚到多少万就停' }).fill('100')
  await editor(page).getByRole('spinbutton', { name: '亏到多少万就停' }).fill('200')
  await expect(all.getByRole('status')).toHaveText('方案改过了，下面是改之前的结果')
  await runAll.click()
  await expect(all.getByRole('status')).toHaveCount(0)
  expect(replay.alls[1].plan).toMatchObject({ stop_gain_wan: 100, stop_loss_wan: 200 })
  // 假后端：单数的第 11 场止盈，双数的第 12 场止损
  await expect(allFact(page, '止盈').locator('strong')).toHaveText('50.0%')
  await expect(allFact(page, '止盈').locator('small')).toHaveText('1 场赚到 100 万停了')
  await expect(allFact(page, '止损').locator('strong')).toHaveText('50.0%')
  await expect(allFact(page, '止损').locator('small')).toHaveText('1 场亏到 200 万停了')
  await expect(allFact(page, '止盈')).toHaveAttribute('title', '按这个方案重放的 2 场里：止盈 1 场，止损 1 场')
  const rows = all.locator('.wr-all-table tbody tr')
  await expect(rows.filter({ hasText: '第 11 场' })).toContainText('止盈')
  await expect(rows.filter({ hasText: '第 12 场' })).toContainText('止损')

  // 改了止盈、还没重放：结果是改之前的，说的也还是那时的 100 万
  await editor(page).getByRole('spinbutton', { name: '赚到多少万就停' }).fill('300')
  await expect(all.getByRole('status')).toHaveText('方案改过了，下面是改之前的结果')
  await expect(allFact(page, '止盈').locator('small')).toHaveText('1 场赚到 100 万停了')
  expect(replay.alls).toHaveLength(2)
})

test('全部场次：方案没有开着的规则时说清楚规则带来的为什么都是 0，不画每一场的柱', async ({ page }) => {
  await open(page)
  await scopeButton(page, '全部场次').click()
  const all = page.locator('.wr-all')
  await createSelect(page).selectOption({ label: '示例：一直用 20 万' })
  await all.getByRole('button', { name: '重放全部场次' }).click()

  await expect(allFact(page, '规则带来的').locator('strong')).toHaveText('0')
  await expect(allFact(page, '规则带来的').locator('small')).toHaveText('方案里没有开着的规则')
  await expect(allFact(page, '规则好的 / 差的').locator('strong')).toHaveText('0 / 0')
  await expect(allFact(page, '规则好的 / 差的').locator('small')).toHaveText('没有规则可比，2 场都一样')
  // 20 万档：每一场规则下 680 万，比实际的 340 万多赚
  await expect(allFact(page, '比实际好的 / 差的').locator('strong')).toHaveText('2 / 0')
  await expect(allFact(page, '比实际好的 / 差的').locator('small')).toHaveText('规则下 − 实际：+680万')
  await expect(all.locator('.wr-edge-plot')).toContainText('方案里没有开着的规则：每一场规则下都和只用起始档一样，没有柱可画。')
  await expect(all.getByRole('group', { name: /^每一场规则比只用起始档多赚的/ })).toHaveCount(0)
  // 表格照样在，点一行照样去看那一场
  await expect(all.locator('.wr-all-table tbody tr')).toHaveCount(2)
})

test('打乱对照：点了才算，说真实顺序排在第几位；再打乱一次换一个种子；方案改过以后标成改之前的', async ({ page }) => {
  await open(page)
  const card = shuffle(page)
  const run = card.getByRole('button', { name: '打乱 200 次对照', exact: true })
  // 没有方案：没有规则可对照
  await expect(run).toBeDisabled()

  await createFromExample(page)
  await expect(run).toBeEnabled()
  await run.click()
  await expect(card.locator('.wr-shuffle-verdict')).toHaveText('排在第 62 位（满分 100），和打乱以后分不出来：这个差是运气。')
  await expect(card.locator('.wr-shuffle-scope')).toHaveText('第 12 场：6 只大怪')
  await expect(card.getByRole('img', { name: /^打乱 200 次的结果/ })).toBeVisible()
  expect(replay.shuffles).toHaveLength(1)
  expect(replay.shuffles[0]).toMatchObject({ session_id: 12, times: 200, seed: 1, plan: { base: 50_000 } })

  await card.getByRole('button', { name: '再打乱一次' }).click()
  await expect(card.locator('.wr-shuffle-verdict')).toContainText('排在第 74 位')
  expect(replay.shuffles[1]).toMatchObject({ session_id: 12, times: 200, seed: 2 })

  // 改了方案：手上的是改之前的，按钮回到「打乱 200 次对照」，再点从头来
  await editor(page).getByRole('spinbutton', { name: '第 1 条规则满几只' }).fill('2')
  await expect(card.locator('.wr-shuffle-stale')).toHaveText('方案或对局改过了，这是改之前的结果')
  await run.click()
  await expect(card.locator('.wr-shuffle-stale')).toHaveCount(0)
  expect(replay.shuffles[2]).toMatchObject({ session_id: 12, seed: 1, plan: { rules: [{ when: { count: 2 } }] } })

  // 全部场次：每一场在自己里面打乱，不带场次
  await scopeButton(page, '全部场次').click()
  await expect(card.locator('.wr-shuffle-stale')).toHaveText('这是第 12 场的结果，全部场次的还没算')
  await card.getByRole('button', { name: '全部场次打乱 200 次对照' }).click()
  await expect(card.locator('.wr-shuffle-scope')).toHaveText('全部场次：2 场，12 只大怪，每一场在自己里面打乱')
  expect(replay.shuffles[3]).toMatchObject({ session_id: null, times: 200, seed: 1 })
})

test('一笔余额都没读到的那一场给了方案也只有实际的数，并说明为什么', async ({ page }) => {
  await open(page)
  await createFromExample(page)
  await sessionSelect(page).selectOption('10')
  await expect(timeline(page, 10)).toBeVisible()
  await expect.poll(() => replay.lastRun).toMatchObject({ session_id: 10, plan: { base: 50_000 } })
  await expect(result(page)).toContainText('这一场一笔余额都没读到，没法按方案重放')
  await expect(resultHeads(page)).toHaveText(ONLY_ACTUAL)
  await expect(bossRows(page)).toHaveCount(6)
  await expect(bossHeads(page).filter({ hasText: '规则下' })).toHaveCount(0)
})

test('正在打的那一场：下拉里注明还在打，工具条说只有已经判定的大怪；全部场次不算它', async ({ page }) => {
  replay.running = 12
  replay.sessions = [replaySession(12, { ended_at: null }), replaySession(11), replaySession(10, { start: null, end: null })]
  await open(page)
  await expect(sessionSelect(page).locator('option:checked')).toContainText('（还在打）')
  const note = page.locator('.wr-toolbar .mg-toolbar-summary')
  await expect(note).toHaveText('这一场还在打，只有已经判定的大怪')

  await createFromExample(page)
  await scopeButton(page, '全部场次').click()
  await expect(note).toHaveText('正在打的第 12 场不算在全部场次里')
  const all = page.locator('.wr-all')
  await all.getByRole('button', { name: '重放全部场次' }).click()
  await expect(all.locator('.wr-all-table tbody tr th')).toHaveText(['第 11 场'])
  await expect(all).toContainText('没算：正在打的第 12 场；重放不了的 1 场。')
})

test('后端还没重启（没有复盘的接口）时说明怎么办，重启以后再试一次就好', async ({ page }) => {
  replay.missing = true
  await open(page)
  await expect(page.getByRole('heading', { name: '后端还没有复盘的接口' })).toBeVisible()
  await expect(page.getByText('重启后端以后再打开这一页。')).toBeVisible()
  // 这不是出错：不弹红色的提示
  await expect(page.getByRole('alert')).toHaveCount(0)

  replay.missing = false
  await page.getByRole('button', { name: '再试一次' }).click()
  await expect(sessionSelect(page)).toHaveValue('12')
  await expect(bossRows(page)).toHaveCount(6)
  await expect(createSelect(page).locator('option')).toHaveText(['新建…', '空白方案', '示例：超时升一档', '示例：一直用 20 万'])
})

test('还没有保存的对局时请人先去打一场', async ({ page }) => {
  replay.sessions = []
  await open(page)
  await expect(page.getByRole('heading', { name: '还没有保存的对局' })).toBeVisible()
  await page.getByRole('button', { name: '去来财' }).click()
  await expect(page).toHaveURL(/\/\?view=whack$/)
  await expect(page.getByRole('button', { name: '来财', exact: true })).toHaveAttribute('aria-current', 'page')
})

/** 规则多到「倍率方案」比右栏还高的一个方案。 */
const LONG_PLAN = replayPlan('p-long', '很多条规则', {
  rules: Array.from({ length: 8 }, (_, index) => ({
    id: `r${index + 1}`, on: true, when: { kind: 'timeout' as const, count: index + 1, streak: true },
    then: { kind: 'step' as const, by: 1 },
  })),
})

/** 打开页面，选上那个很长的方案，等它重放完。 */
async function openLongPlan(page: Page) {
  replay.plans = [LONG_PLAN]
  await open(page)
  await planSelect(page).selectOption('p-long')
  await expect(resultHeads(page)).toHaveText(RULED)
}

const addRule = (page: Page) => editor(page).getByRole('button', { name: '加一条规则' })
const pageOverflow = (page: Page) => page.locator('main').evaluate(element => element.scrollHeight - element.clientHeight)

test('两栏一样高，各自在里面滚，页面本身不滚：改方案的时候图一直看得见', async ({ page }) => {
  await openLongPlan(page)
  const main = await box(page.locator('.wr-main'))
  const side = await box(page.locator('.wr-side'))
  expect(Math.abs(main.y - side.y), '两栏顶边对齐').toBeLessThanOrEqual(1)
  expect(Math.abs(main.height - side.height), '两栏一样高').toBeLessThanOrEqual(1)
  expect(side.x, '方案在右边').toBeGreaterThanOrEqual(main.x + main.width)
  expect(main.y + main.height, '两栏在窗口里面').toBeLessThanOrEqual(900)
  expect(await pageOverflow(page), '页面本身不滚').toBeLessThanOrEqual(1)
  expect(await page.locator('.wr-side').evaluate(element => element.scrollHeight - element.clientHeight), '右栏比窗口长，在自己里面滚').toBeGreaterThan(200)

  // 方案比右栏长：最后的「加一条规则」在下面看不见，「保存方案」那一条粘在右栏的底边上
  await expect(addRule(page)).not.toBeInViewport()
  await expect(saveButton(page)).toBeInViewport()
  const foot = await box(editor(page).locator('.wr-plan-foot'))
  expect(Math.abs(foot.y + foot.height - (side.y + side.height)), '底下那一条贴着右栏的底边').toBeLessThanOrEqual(2)

  // 右栏滚到底去看打乱对照：左边的时间线还在原处
  await shuffle(page).scrollIntoViewIfNeeded()
  await expect(shuffle(page).getByRole('button', { name: '打乱 200 次对照', exact: true })).toBeInViewport()
  await expect(timeline(page, 12)).toBeInViewport()
  expect(await pageOverflow(page), '页面还是不滚').toBeLessThanOrEqual(1)
})

test('窗口窄的时候排成一栏，跟着页面滚；「保存方案」粘在窗口底边', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 700 })
  await openLongPlan(page)
  const main = await box(page.locator('.wr-main'))
  const side = await box(page.locator('.wr-side'))
  expect(Math.abs(main.x - side.x), '两块左边对齐').toBeLessThanOrEqual(1)
  expect(side.y, '方案排在这一场的下面').toBeGreaterThanOrEqual(main.y + main.height)
  expect(await pageOverflow(page), '页面自己滚').toBeGreaterThan(200)

  // 方案比窗口长：「保存方案」不用滚到最底下也看得见，贴着窗口的底边
  await editor(page).getByRole('textbox', { name: '方案名' }).scrollIntoViewIfNeeded()
  await expect(addRule(page)).not.toBeInViewport()
  await expect(saveButton(page)).toBeInViewport()
  const foot = await box(editor(page).locator('.wr-plan-foot'))
  expect(Math.abs(foot.y + foot.height - 700), '底下那一条贴着窗口的底边').toBeLessThanOrEqual(2)
})
