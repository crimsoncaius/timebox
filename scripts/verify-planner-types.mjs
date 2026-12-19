// Run against the disposable Dev account stack. Exercise persisted provisional IDs.
import { createRequire } from 'node:module'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const browser = await chromium.launch()
const baseURL = 'http://127.0.0.1:' + (process.env.TIMEBOX_DEV_WEB_PORT ?? '15179')
const context = await browser.newContext({ baseURL })
const page = await context.newPage()
const errors = []
page.on('pageerror', error => errors.push(error.message))
const root = 'paths' + Date.now()
const renamed = root + 'new'
const row = name => page.getByRole('button', { name: 'More actions for ' + name, exact: true })
const commands = '**/sync/battle-plan/commands'
try {
  await page.goto('/dev-sync.html')
  await page.getByText('Alice').click()
  await page.getByRole('heading', { name: 'Draft weekly plan', exact: true }).waitFor()
  const token = await page.evaluate(
    () => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token,
  )
  const get = async path => {
    const response = await context.request.get('/api/' + path, { headers: { Authorization: 'Bearer ' + token } })
    expect(response.ok()).toBeTruthy()
    return response.json()
  }
  await page.route(commands, route => route.fulfill({ status: 503 }))
  await page.goto('/task-types')
  await page.getByRole('button', { name: 'Add type' }).click()
  await page.getByLabel('New task type path').fill(root + '/planning')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(row(root + '/planning')).toBeVisible()
  await row(root).click()
  await page.getByRole('button', { name: 'Rename ' + root, exact: true }).click()
  await page.getByLabel('Task type path', { exact: true }).fill(renamed)
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(row(renamed + '/planning')).toBeVisible()
  await page.evaluate(async name => {
    const { plannerSync } = await import(
      performance.getEntriesByType('resource').find(r => r.name.includes('/battle-plan/plannerSync.ts')).name
    )
    const type = plannerSync.current().data.task_types.find(t => t.name === name + '/planning')
    if (!(type.id < 0)) throw Error('Expected a local path')
    await plannerSync.action({ kind: 'create', values: { title: name, task_type_id: type.id } }, name)
  }, renamed)
  await page.reload()
  await expect(row(renamed + '/planning')).toBeVisible()
  expect((await get('task-types')).some(t => t.name.startsWith(root))).toBe(false)
  await page.unroute(commands)
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect.poll(async () => (await get('tasks?state=active')).items.find(t => t.title === renamed)?.task_type?.name,
    { timeout: 15000 }).toBe(renamed + '/planning')
  const paths = (await get('task-types')).filter(t => t.name.startsWith(root))
  expect(paths.map(t => t.name)).toEqual([renamed, renamed + '/planning'])
  expect(errors).toEqual([])
  console.log('PASS nested Task Type create, branch rename, dependent Task, reload and API reconciliation')
} finally {
  await browser.close()
}
