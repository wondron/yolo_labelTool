import { expect, test, type Page } from '@playwright/test'
import { FakeBackend } from './fake-backend'

let backend: FakeBackend

test.beforeEach(async ({ page }) => {
  backend = new FakeBackend()
  backend.classes = ['锅', '锅铲']
  backend.addVideo('kitchen', 5)
  await backend.install(page)
})

/** 打开的是这个视频的这一帧，图片显示出来了，也都保存了。 */
async function settled(page: Page, video: string, index: number) {
  await expect(page).toHaveURL(new RegExp(`video=${video}&frame=${index}(&|$)`))
  await expect(page.locator('.an-canvas-note')).toHaveCount(0)
  await expect(page.locator('.an-save')).toHaveText('已保存')
}

const box = (classId: number) => ({ class_id: classId, x1: 0.1, y1: 0.1, x2: 0.3, y2: 0.3 })
const frameList = (page: Page) => page.getByRole('list', { name: '帧列表' })
const filterButton = (page: Page) => page.getByRole('button', { name: '按类型和视频范围筛选' })
const statusButton = (page: Page, name: string) => page.getByRole('group', { name: '筛选帧' }).getByRole('button', { name: new RegExp(`^${name}`) })

test('按名称搜索：当前视频里没有就换到全部视频，回车打开找到的第一张；粘贴路径也能找', async ({ page }) => {
  backend.addVideo('yard', 4)
  await page.goto('/?video=kitchen&frame=0')
  await settled(page, 'kitchen', 0)
  await page.keyboard.press('/')
  const search = page.getByLabel('搜索图片名称')
  await expect(search).toBeFocused()
  await search.fill('yard_000002')
  await expect(page.locator('.an-empty')).toContainText('没有符合筛选条件的图片')
  await page.getByRole('button', { name: '在全部视频里找' }).click()
  // 列表按视频分段；正在看的帧不符合，也留在它的位置上
  await expect(frameList(page).locator('.an-group-head span')).toHaveText(['yard.mp4', 'kitchen.mp4'])
  await expect(frameList(page).getByRole('button')).toHaveText([/第 2 帧/, /第 0 帧/])
  await search.press('Enter')
  await settled(page, 'yard', 2)
  await expect(page.getByLabel('选择视频')).toHaveValue('yard')
  await expect(search).not.toBeFocused() // 接着就能按快捷键

  await search.fill('D:\\datasets\\kitchen\\images\\kitchen\\kitchen_000003.jpg')
  await search.press('Enter')
  await settled(page, 'kitchen', 3)
  await search.press('Escape')
  await expect(search).toHaveValue('')
  expect(backend.classListReads).toBe(0) // 没按类型筛选，不要类别
})

test('按类型筛选：只列出有这类框的帧（待确认的看模型标的），W / Q 跨视频走；改了类别的帧留在列表里', async ({ page }) => {
  backend.addVideo('yard', 4)
  Object.assign(backend.frame('kitchen', 1), { status: 'done', boxes: [box(1)] })
  backend.suggest('kitchen', 3, 1)
  Object.assign(backend.frame('yard', 0), { status: 'done', boxes: [box(0)] })
  Object.assign(backend.frame('yard', 2), { status: 'done', boxes: [box(1)] })
  await page.goto('/?video=kitchen&frame=0')
  await settled(page, 'kitchen', 0)

  await filterButton(page).click()
  await page.getByRole('group', { name: '视频范围' }).getByRole('button', { name: '全部视频' }).click()
  await page.getByRole('group', { name: '类型' }).getByRole('button', { name: '锅铲' }).click()
  const list = frameList(page)
  await expect(list.locator('.an-group-head span')).toHaveText(['yard.mp4', 'kitchen.mp4'])
  await expect(list.getByRole('button')).toHaveText([/第 2 帧/, /第 0 帧/, /第 1 帧/, /第 3 帧/])
  await expect(statusButton(page, '全部')).toHaveText('全部3')
  await expect(statusButton(page, '待确认')).toHaveText('待确认1')
  expect(backend.classListReads).toBeGreaterThanOrEqual(2)

  await page.keyboard.press('w')
  await settled(page, 'kitchen', 1)
  await page.keyboard.press('w')
  await settled(page, 'kitchen', 3)
  await page.keyboard.press('w')
  await expect(page.locator('.an-notice')).toHaveText('已经是最后一帧（当前筛选下）')
  await page.keyboard.press('q')
  await settled(page, 'kitchen', 1)
  await page.keyboard.press('q')
  await settled(page, 'yard', 2) // 跨回上一个视频

  await page.locator('.an-box').click()
  await page.keyboard.press('1') // 这个框改成「锅」
  await expect.poll(() => backend.frame('yard', 2).boxes.map(entry => entry.class_id)).toEqual([0])
  await expect(statusButton(page, '全部')).toHaveText('全部2')
  await expect(list.getByRole('button')).toHaveText([/第 2 帧/, /第 1 帧/, /第 3 帧/]) // 不符合了，但正在看，还在

  await filterButton(page).click() // 收起：条件写在下面
  const summary = page.locator('.an-filter-summary')
  await expect(summary).toContainText('全部视频 · 锅铲')
  await summary.getByRole('button', { name: '清除' }).click()
  await expect(list.locator('.an-group-head')).toHaveCount(0)
  await expect(list.getByRole('listitem')).toHaveCount(4) // 回到正在看的 yard 的全部帧
})

test('指定视频范围：勾选几个视频；正在看的视频不在其中时，跳到范围里的第一张', async ({ page }) => {
  backend.addVideo('yard', 4)
  backend.addVideo('cellar', 2)
  await page.goto('/?video=kitchen&frame=0')
  await settled(page, 'kitchen', 0)
  await filterButton(page).click()
  await page.getByRole('group', { name: '视频范围' }).getByRole('button', { name: '指定视频' }).click()

  const dialog = page.getByRole('dialog', { name: '指定视频范围' })
  const choices = dialog.getByRole('list', { name: '视频' })
  await expect(choices.getByRole('checkbox', { name: /kitchen/ })).toBeChecked() // 从正在看的视频开始
  await dialog.getByLabel('按名称查找视频').fill('a')
  await expect(choices.getByRole('checkbox')).toHaveCount(2) // yard、cellar
  await dialog.getByRole('checkbox', { name: '全选找到的 2 个' }).check()
  await dialog.getByLabel('按名称查找视频').fill('')
  await choices.getByRole('checkbox', { name: /kitchen/ }).uncheck()
  await expect(dialog.getByRole('status')).toHaveText('已选 2 个视频')
  await dialog.getByRole('button', { name: '确定' }).click()
  await expect(dialog).toHaveCount(0)

  await settled(page, 'cellar', 0)
  const list = frameList(page)
  await expect(list.locator('.an-group-head span')).toHaveText(['cellar.mp4', 'yard.mp4'])
  await expect(page.locator('.an-filter-note')).toContainText('已选 2 个视频')
  await list.getByRole('button', { name: /第 3 帧/ }).click()
  await settled(page, 'yard', 3)
  await page.keyboard.press('w')
  await expect(page.locator('.an-notice')).toHaveText('已经是最后一帧') // 不会走进范围外的 kitchen
})

test('全部视频里多选，一起删掉两个视频的图片，正在看的也删了就到列表里的下一张', async ({ page }) => {
  backend.addVideo('yard', 3)
  await page.goto('/?video=kitchen&frame=0')
  await settled(page, 'kitchen', 0)
  await filterButton(page).click()
  await page.getByRole('group', { name: '视频范围' }).getByRole('button', { name: '全部视频' }).click()
  const list = frameList(page)
  await expect(list.locator('.an-group-head span')).toHaveText(['yard.mp4', 'kitchen.mp4'])

  await page.getByRole('button', { name: '选择', exact: true }).click()
  const rows = list.getByRole('checkbox')
  await rows.nth(1).click() // yard 第 1 帧
  await rows.nth(4).click({ modifiers: ['Shift'] }) // 一直到 kitchen 第 1 帧
  await expect(page.locator('.an-pick-count')).toHaveText('已选 4')
  await page.locator('.an-pick-bar').getByRole('button', { name: '删除', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '删除 4 张图片？' })
  await expect(dialog).toContainText('2 个视频里选中的 4 张图片')
  await dialog.getByRole('button', { name: '删除', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  expect(backend.deleteRequests).toEqual([[1, 2], [0, 1]])
  await settled(page, 'kitchen', 2)
  await expect(page.locator('.an-notice')).toHaveText('已删除 4 张图片')
  await expect(rows).toHaveCount(4) // yard 第 0 帧，kitchen 第 2、3、4 帧
})
