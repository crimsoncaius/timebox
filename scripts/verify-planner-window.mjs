import { createRequire } from 'node:module'
import { mkdir } from 'node:fs/promises'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const browser = await chromium.launch()
const context = await browser.newContext({ baseURL: 'http://127.0.0.1:' + (process.env.TIMEBOX_DEV_WEB_PORT ?? '15179'), viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
const name = 'Window ' + Date.now()
const evidence = 'artifacts/sync369/web'
await mkdir(evidence, { recursive: true })
page.setDefaultTimeout(8000)
page.on('pageerror', (e) => console.error(e.message))
let paused = false
let dropped = false
try {
  await page.goto('/dev-sync.html')
  await page.getByText('Alice').click()
  await page.getByRole('heading', { name: 'Draft weekly plan', exact: true }).waitFor()
  const token = await page.evaluate(
    () => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token,
  )
  const headers = { Authorization: 'Bearer ' + token }
  const get = async (path) => (await context.request.get('/api/' + path, { headers })).json()
  const project = await context.request.post('/api/projects', { headers, data: { name } })
  const projectId = (await project.json()).id
  await context.route('**/sync/battle-plan/**', async (route) => {
    if (paused) return route.fulfill({ status: 503 })
    if (
      !dropped &&
      route.request().url().endsWith('/commands') &&
      route.request().postDataJSON().kind === 'block_create'
    ) {
      dropped = true
      await route.fetch()
      return route.fulfill({ status: 504 })
    }
    return route.continue()
  })
  expect(project.ok()).toBe(true)
  expect(projectId).toBeGreaterThan(0)
  await page.reload()
  await expect(page.locator('body')).toContainText(name)
  paused = true
  const open = page.getByRole('region', { name: 'Open tasks' })
  await open.getByRole('button', { name: 'Add Open task' }).click()
  await open.getByLabel('Task title').fill(name)
  await open.getByRole('button', { name: 'Add task', exact: true }).click()
  await page.getByRole('heading', { name, exact: true }).click()
  await page.getByRole('button', { name: 'Add to Ready to Plan', exact: true }).click()
  await page.getByRole('button', { name: 'Ready to Plan', exact: true }).waitFor()
  await page.getByLabel('New subtask title').fill('Passport')
  await page.getByLabel('New subtask title').press('Enter')
  await page.getByLabel('Check subtask Passport', { exact: true }).click()
  await page.getByLabel('Uncheck subtask Passport', { exact: true }).waitFor()
  await page.getByLabel('Description', { exact: true }).fill('Travel list')
  await page.getByLabel('Location', { exact: true }).selectOption(String(projectId))
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await page.getByLabel('Description', { exact: true }).waitFor({ state: 'hidden' })
  const { date, start } = await page.evaluate(async (name) => {
    const { plannerSync: sync } = await import(
      performance.getEntriesByType('resource').find((r) => r.name.includes('/battle-plan/plannerSync.ts')).name
    )
    const view = sync.current().data
    const task = view.tasks.items.find((t) => t.title === name)
    if (!task.subtasks[0].checked || task.description !== 'Travel list' || task.project.name !== name)
      throw Error('Detail did not project')
    const day = view.days[3]
    const date = day.date
    let start = 480
    while (day.time_blocks.some((b) => b.start_minute < start + 40 && b.end_minute > start)) start += 60
    return { date, start }
  }, name)
  await page.goto('/day/' + date)
  const ready = page.getByRole('button', { name, exact: true })
  await ready.click()
  await expect(ready).toHaveAttribute('aria-pressed', 'true')
  const slot = page.locator('[data-day-lane="planned"] > div').nth(start / 30)
  await slot.evaluate((node) => node.scrollIntoView({ block: 'center' }))
  const rect = await slot.boundingBox()
  await page.mouse.click(rect.x + rect.width / 2, rect.y + rect.height / 2)
  await page.locator('[data-block-id^="-"]').first().waitFor()
  await page.evaluate(
    async ({ date, start }) => {
      const { plannerSync: sync } = await import(
        performance.getEntriesByType('resource').find((r) => r.name.includes('/battle-plan/plannerSync.ts')).name
      )
      const block = sync.day(date).time_blocks.find((b) => b.start_minute === start)
      await sync.block(date, block.id, { end_minute: start + 40 }, () => {
        throw Error('Unexpected online write')
      })
    },
    { date, start },
  )
  await page.reload()
  await page.locator('[data-block-id^="-"]').first().waitFor()
  await page.screenshot({ path: evidence + '/window-paused.png' })
  expect((await get('tasks?state=active')).items.some((t) => t.title === name)).toBe(false)
  paused = false
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect
    .poll(async () => (await get('days/' + date)).time_blocks.find((b) => b.start_minute === start)?.end_minute, {
      timeout: 20000,
    })
    .toBe(start + 40)
  const saved = (await get('tasks?state=active')).items.filter((t) => t.title === name)
  expect(saved).toMatchObject([
    {
      description: 'Travel list',
      project_id: projectId,
      ready_to_plan: false,
      subtasks: [{ title: 'Passport', checked: true }],
    },
  ])
  expect(dropped).toBe(true)
  await page.goto('/battle-plan')
  const card = page.locator(`article[data-task-id="${saved[0].id}"]`)
  // Distant cards mount actions when scrolled into view.
  await card.scrollIntoViewIfNeeded()
  await card.getByRole('button', { name: 'Complete Task' }).click()
  const notice = page.getByRole('status', { name: 'Task completion undo' })
  await expect(notice).toBeVisible()
  await expect
    .poll(async () => (await get('days/' + date)).time_blocks.some((b) => b.task_id === saved[0].id))
    .toBe(false)
  await notice.getByRole('button', { name: 'Undo' }).click()
  await expect
    .poll(async () =>
      (await get('days/' + date)).time_blocks
        .filter((b) => b.task_id === saved[0].id)
        .map((b) => [b.start_minute, b.end_minute]),
    )
    .toEqual([[start, start + 40]])
  await card.scrollIntoViewIfNeeded()
  await expect(card.getByRole('button', { name: 'Complete Task' })).toBeVisible()
  console.log('PASS', name, date, start, saved[0].id)
} catch (error) {
  console.error((await page.locator('body').innerText()).slice(-900))
  throw error
} finally {
  await browser.close()
}
