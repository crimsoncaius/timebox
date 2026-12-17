// Shared IndexedDB, concurrent admissions, one temporarily unavailable resource.
import { createRequire } from 'node:module'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const browser = await chromium.launch()
const context = await browser.newContext({ baseURL: 'http://127.0.0.1:' + (process.env.TIMEBOX_DEV_WEB_PORT ?? '15179') })
const prefix = 'Concurrent ' + Date.now()
const [first, second] = await Promise.all([context.newPage(), context.newPage()])
const heading = (tab, title) => tab.getByRole('heading', { name: title, exact: true })
const blocked = prefix + ' A'
const independent = prefix + ' B'
let unavailable = true
let retries = 0
try {
  await first.goto('/dev-sync.html')
  await first.getByText('Alice').click()
  await heading(first, 'Draft weekly plan').waitFor()
  // A retained account can open Today without a fresh health response.
  await second.route('**/api/planner/health', (route) => route.fulfill({ status: 503 }))
  await second.goto('/battle-plan')
  await heading(second, 'Draft weekly plan').waitFor()
  const day = second.getByRole('link', { name: 'Day', exact: true })
  await expect(day).toHaveAttribute('href', /^\/day\/\d{4}-\d{2}-\d{2}$/)
  await day.click()
  await expect(second.getByTestId('day-timeline')).toBeVisible()
  await second.getByRole('link', { name: 'Battle Plan', exact: true }).click()
  await heading(second, 'Draft weekly plan').waitFor()
  const token = await first.evaluate(
    () => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token,
  )
  const tasks = async () => {
    const reply = await context.request.get('/api/tasks?state=active', {
      headers: { Authorization: 'Bearer ' + token },
    })
    return (await reply.json()).items
      .filter((task) => task.title.startsWith(prefix))
      .map((task) => task.title)
      .sort()
  }
  await context.route('**/sync/battle-plan/commands', (route) => {
    if (unavailable && route.request().postDataJSON().title === blocked) {
      retries++
      return route.fulfill({ status: 503 })
    }
    return route.continue()
  })
  const enqueue = (tab, title, expected) =>
    tab.evaluate(
      async ({ title, expected }) => {
        const { plannerSync } = await import(
          performance.getEntriesByType('resource').find((r) => r.name.includes('/battle-plan/plannerSync.ts')).name
        )
        const task = expected && plannerSync.current().data.tasks.items.find((t) => t.title.startsWith(expected))
        if (expected && !task) throw Error('Missing local task')
        try {
          await plannerSync.enqueue(title, task, expected)
          return true
        } catch (error) {
          if (!error.message.includes('title changed')) throw error
          return false
        }
      },
      { title, expected },
    )
  expect(await Promise.all([enqueue(first, blocked), enqueue(second, independent)])).toEqual([true, true])
  await Promise.all([first, second].map((tab) => heading(tab, blocked).waitFor()))
  const edits = await Promise.all([enqueue(first, blocked + '1', blocked), enqueue(second, blocked + '2', blocked)])
  expect(edits.filter(Boolean)).toHaveLength(1)
  const final = blocked + (edits[0] ? '1' : '2')
  await expect.poll(tasks, { timeout: 12000 }).toEqual([independent])
  expect(retries).toBeGreaterThan(0)
  await Promise.all([first, second].map((tab) => heading(tab, final).waitFor()))
  unavailable = false
  await Promise.all([first, second].map((tab) => tab.evaluate(() => window.dispatchEvent(new Event('online')))))
  await expect.poll(tasks, { timeout: 15000 }).toEqual([final, independent])
  await Promise.all([first, second].map((tab) => tab.reload()))
  for (const tab of [first, second]) {
    await expect(heading(tab, final)).toBeVisible()
    await expect(heading(tab, independent)).toBeVisible()
  }
  console.log('PASS concurrent creates, stale rename, independent delivery and reload')
} finally {
  await browser.close()
}
