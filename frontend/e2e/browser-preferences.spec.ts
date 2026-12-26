import { randomUUID } from 'node:crypto'
import { expect, test, type APIRequestContext, type BrowserContext, type Page } from '@playwright/test'

test.use({ timezoneId: 'UTC', viewport: { width: 1440, height: 900 } })

const settings = '/settings#settings-focus'
const wake = (page: Page) => page.getByRole('checkbox', { name: 'Keep display awake in Focus' })
const checkIns = (page: Page) => page.getByRole('checkbox', { name: 'Inactivity check-ins' })
const delay = (page: Page) => page.getByRole('combobox', { name: 'Check in after' })

/** Record since well before any threshold, so only the observation gates a question. */
async function record(request: APIRequestContext) {
  const { server_at, cursor } = await (await request.get('/api/activity')).json()
  const at = new Date(Date.parse(server_at) - 3600000).toISOString()
  const response = await request.post('/api/activity/commands', { data: {
    operation_id: randomUUID(), device_id: randomUUID(), sequence: 1, base_cursor: cursor, action_at: server_at,
    calibration: { server_at, offset_ms: 0 }, kind: 'start', name: 'Synthetic reading', target_id: null, effective: { mode: 'instant', at },
  } })
  expect(response.ok(), await response.text()).toBeTruthy()
  return (await response.json()).current
}

async function stop(request: APIRequestContext) {
  const { server_at, cursor, current } = await (await request.get('/api/activity')).json()
  if (!current) return
  const response = await request.post('/api/activity/commands', { data: {
    operation_id: randomUUID(), device_id: randomUUID(), sequence: 1, base_cursor: cursor, action_at: server_at,
    calibration: { server_at, offset_ms: 0 }, kind: 'stop', target_id: current.id, effective: { mode: 'instant', at: server_at },
  } })
  expect(response.ok(), await response.text()).toBeTruthy()
}

/** Controlled native readings. `bump` also moves this page's clocks without waiting. */
async function device(context: BrowserContext, state: 'active' | 'idle') {
  await context.addInitScript(userState => {
    const calls = { starts: 0, notifications: [] as string[], offset: 0 }
    const now = performance.now.bind(performance), wall = Date.now.bind(Date)
    performance.now = () => now() + calls.offset
    Date.now = () => wall() + calls.offset
    class Detector extends EventTarget {
      userState: string | null = null
      screenState: string | null = null
      static requestPermission = async () => 'granted'
      async start() { calls.starts++; this.userState = userState; this.screenState = 'unlocked' }
    }
    const query = navigator.permissions.query.bind(navigator.permissions)
    navigator.permissions.query = async descriptor => String(descriptor.name) === 'idle-detection'
      ? Object.assign(new EventTarget(), { state: 'granted' }) as PermissionStatus : query(descriptor)
    Object.defineProperty(Notification, 'permission', { get: () => 'granted' })
    ServiceWorkerRegistration.prototype.showNotification = async function (title) {
      if (!this.active) throw new TypeError('No active registration')
      calls.notifications.push(title)
    }
    Object.assign(window, { IdleDetector: Detector, deviceCalls: calls })
  }, state)
}
type Calls = { starts: number; notifications: string[]; offset: number }
const calls = (page: Page) => page.evaluate(() => (window as unknown as { deviceCalls: Calls }).deviceCalls)

function events(page: Page) {
  const sent: string[] = []
  page.on('request', request => {
    if (request.method() !== 'POST' || !request.url().endsWith('/activity/commands')) return
    const event = request.postDataJSON().check_in
    if (event) sent.push(event.action)
  })
  return sent
}

test.afterEach(async ({ request }) => { await stop(request) })

for (const saved of [false, true]) {
  test(`canceling Plan mode in an older tab keeps the display setting ${saved ? 'on' : 'off'}`, async ({ page, context }) => {
    const other = await context.newPage()
    await other.goto(settings)
    if (saved) await wake(other).press('Space')
    await expect(wake(other)).toBeChecked({ checked: !saved })
    await page.goto('/')
    await expect(page.getByRole('button', { name: 'Plan mode', exact: true })).toBeEnabled()
    await wake(other).press('Space')
    await other.reload()
    await expect(wake(other)).toBeChecked({ checked: saved })
    await page.getByRole('button', { name: 'Plan mode', exact: true }).click()
    await page.getByRole('button', { name: 'Cancel planning' }).click()
    await other.reload()
    await expect(wake(other)).toBeChecked({ checked: saved })
  })
}

for (const width of [1440, 390]) {
  test(`editing shortcuts in an older tab keeps one saved elsewhere at ${width}px`, async ({ page, context }) => {
    const edit = async (tab: Page, change: string) => {
      if (width < 1024) await tab.getByRole('button', { name: 'Open navigation' }).click()
      await tab.getByRole('button', { name: 'Edit shortcuts' }).click()
      await tab.getByRole('button', { name: change, exact: true }).click()
      await tab.getByRole('button', { name: 'Save shortcuts' }).click()
      await expect(tab.getByRole('dialog', { name: 'Edit shortcuts' })).toHaveCount(0)
    }
    const saved = (tab: Page) => tab.evaluate(() => JSON.parse(localStorage.getItem('timebox.shortcuts.v1') ?? 'null'))
    const other = await context.newPage()
    for (const tab of [page, other]) await tab.setViewportSize({ width, height: 900 })
    await page.goto('/settings')
    await other.goto('/habits')
    await edit(other, 'Add Habits')
    await other.reload()
    await edit(page, 'Remove Chronicle')
    await page.reload()
    await expect(page.getByRole('button', { name: 'Ask Assistant' })).toBeVisible()
    expect(await saved(page)).toEqual(['/', '/battle-plan', '/assistant', '/habits'])
  })
}

test('check-in settings follow another tab and changing the delay keeps the saved off choice', async ({ page, context }) => {
  await page.goto(settings)
  await expect(checkIns(page)).toBeChecked()
  const other = await context.newPage()
  await other.goto(settings)
  await checkIns(other).press('Space')
  await expect(checkIns(other)).not.toBeChecked()
  await other.reload()
  await expect(checkIns(other)).not.toBeChecked()
  await expect(checkIns(page)).not.toBeChecked()
  await expect(delay(page)).toBeDisabled()
  await checkIns(page).press('Space')
  await delay(page).selectOption('45')
  await expect(delay(other)).toHaveValue('45')
  await expect(checkIns(other)).toBeChecked()
})

test('an older tab stops sampling the device once check-ins are off', async ({ page, context, request }) => {
  test.setTimeout(90000)
  await record(request)
  await device(context, 'active')
  const sent = events(page)
  await page.goto(settings)
  // The first sample can precede the first activity read, so allow one more interval.
  await expect.poll(() => sent.length, { timeout: 20000 }).toBeGreaterThan(0)
  const other = await context.newPage()
  await other.goto(settings)
  await checkIns(other).press('Space')
  await expect(checkIns(other)).not.toBeChecked()
  await other.reload()
  await expect(checkIns(other)).not.toBeChecked()
  const starts = (await calls(page)).starts, before = sent.length
  const cursor = (await (await request.get('/api/activity')).json()).check_in.active_at
  await page.waitForTimeout(31000)
  expect((await calls(page)).starts).toBe(starts)
  expect(sent).toHaveLength(before)
  const after = await (await request.get('/api/activity')).json()
  expect(after.check_in.active_at).toBe(cursor)
  expect(after.current.name).toBe('Synthetic reading')
})

test('late health replies cannot move the Day shortcut back after saving a time zone', async ({ page, request }) => {
  const original = (await (await request.get('/api/activity')).json()).reporting_timezone
  const today = (zone: string) => new Intl.DateTimeFormat('en-CA', { timeZone: zone }).format(new Date())
  // One of these always has a different date from UTC.
  const zone = today('Pacific/Kiritimati') !== today('UTC') ? 'Pacific/Kiritimati' : 'Pacific/Pago_Pago'
  let release!: () => void
  const held = new Promise<void>(resolve => { release = resolve })
  let delivered = 0
  try {
    await request.put('/api/activity/reporting-timezone', { data: { timezone: 'UTC' } })
    await page.route('**/api/health', async route => {
      const response = await route.fetch()
      await held
      await route.fulfill({ response })
      delivered++
    })
    await page.goto('/settings')
    const input = page.getByRole('combobox', { name: 'Reporting Time Zone' })
    await expect(input).toHaveValue('UTC')
    await input.fill(zone)
    await page.getByRole('button', { name: 'Save time zone' }).click()
    const day = page.getByRole('link', { name: 'Day', exact: true })
    await expect(day).toHaveAttribute('href', `/day/${today(zone)}`)
    release()
    await expect.poll(() => delivered).toBeGreaterThan(0)
    await page.waitForTimeout(300)
    await expect(day).toHaveAttribute('href', `/day/${today(zone)}`)
    await day.click()
    await expect(page).toHaveURL(new RegExp(`/day/${today(zone)}$`))
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await request.put('/api/activity/reporting-timezone', { data: { timezone: original } })
  }
})

test('an ordinary build attempts one notification for a fresh check-in and keeps recording', async ({ page, context, request }) => {
  test.setTimeout(90000)
  const current = await record(request)
  await device(context, 'idle')
  const sent = events(page)
  await page.goto(settings)
  await delay(page).selectOption('15')
  await expect(delay(page)).toHaveValue('15')
  // Each step stays inside the continuous-execution limit and re-anchors to the server clock.
  for (let step = 0; step < 25 && !sent.includes('candidate'); step++) {
    const refreshed = page.waitForResponse(response => response.url().endsWith('/api/activity') && response.request().method() === 'GET')
    await page.evaluate(() => {
      (window as unknown as { deviceCalls: Calls }).deviceCalls.offset += 40000
      window.dispatchEvent(new Event('online'))
    })
    await refreshed
    await page.waitForTimeout(50)
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await page.waitForTimeout(50)
  }
  await expect.poll(() => sent).toContain('candidate')
  await expect.poll(async () => (await calls(page)).notifications).toEqual(['Still doing this?'])
  expect(sent.filter(action => action === 'delivery')).toHaveLength(1)
  const saved = await (await request.get('/api/activity')).json()
  expect(saved.check_in.question.delivery).toBeTruthy()
  expect(saved.current).toMatchObject({ id: current.id, start_at: current.start_at, end_at: null })
  // Ordinary builds must never serve a cached application shell.
  expect(await page.evaluate(() => caches.keys())).toEqual([])
})
