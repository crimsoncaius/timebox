import { createRequire } from 'node:module'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const browser = await chromium.launch()
const context = await browser.newContext({ baseURL: 'http://127.0.0.1:' + (process.env.TIMEBOX_DEV_WEB_PORT ?? '15179'), viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
const name = 'Lifecycle ' + Date.now()
page.setDefaultTimeout(8000)
page.on('pageerror', (e) => console.error(e.message))
let paused = false
let dropped = false
try {
  await page.goto('/dev-sync.html')
  await page.getByText('Bob').click()
  await page.getByRole('heading', { name: 'Update reading list', exact: true }).waitFor()
  const token = await page.evaluate(
    () => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token,
  )
  const headers = { Authorization: 'Bearer ' + token }
  const get = async (path) => (await context.request.get('/api/' + path, { headers })).json()
  const archived = async () => (await get('tasks?state=archived')).items.filter(t => t.title === name)
  // Only use a synthetic fixture with an empty Completed column.
  expect((await get('tasks?state=active')).items.some(t => t.status === 'completed')).toBe(false)
  await page.route('**/sync/battle-plan/commands', async route => {
    if (paused) return route.fulfill({ status: 503 })
    if (!dropped && route.request().postDataJSON().kind === 'archive') {
      await route.fetch()
      dropped = true
      return route.fulfill({ status: 504 })
    }
    return route.continue()
  })
  paused = true
  const open = page.getByRole('region', { name: 'Open tasks' })
  await open.getByRole('button', { name: 'Add Open task' }).click()
  await open.getByLabel('Task title').fill(name)
  await open.getByRole('button', { name: 'Add task', exact: true }).click()
  const heading = page.getByRole('heading', { name, exact: true })
  await heading.click()
  page.once('dialog', dialog => dialog.accept())
  await page.getByRole('button', { name: 'Move to Trash' }).click()
  await expect(heading).toHaveCount(0)
  await page.getByRole('status', { name: 'Trash undo' }).getByRole('button', { name: 'Undo' }).click()
  await expect(heading).toBeVisible()
  await heading.locator('xpath=ancestor::article').getByRole('button', { name: 'Complete Task' }).click()
  await page.locator('summary[aria-label="Display"]').click()
  await page.getByRole('button', { name: 'Archive completed (1)' }).click()
  await expect(heading).toHaveCount(0)
  await page.reload()
  await page.getByRole('heading', { name: 'Update reading list', exact: true }).waitFor()
  await expect(heading).toHaveCount(0)
  expect(await archived()).toHaveLength(0)
  paused = false
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect.poll(async () => (await archived()).length, { timeout: 20000 }).toBe(1)
  await expect.poll(() => dropped).toBe(true)
  await expect.poll(async () => page.evaluate(async () => {
    const { plannerSync } = await import(performance.getEntriesByType('resource').find(r => r.name.includes('/battle-plan/plannerSync.ts')).name)
    return plannerSync.current().edits.length
  }), { timeout: 15000 }).toBe(0)
  expect((await get('tasks?state=trash')).items.some(t => t.title === name)).toBe(false)
  console.log('PASS offline create, Trash, Undo, completion, archive, reload, lost reply and reconciliation')
} finally {
  await browser.close()
}
