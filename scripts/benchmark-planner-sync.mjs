// Run only against the two local Dev account Vite instances in battle-plan-sync.md.
import { createRequire } from 'node:module'
import { mkdir, writeFile } from 'node:fs/promises'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const [build = 'candidate', profile = 'healthy', count = '50'] = process.argv.slice(2)
const full = process.env.TIMEBOX_FULL_SNAPSHOTS === '1'
const baseURL = 'http://127.0.0.1:' + (build === 'baseline' ? 15180 : 15181)
const browser = await chromium.launch()
const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
const result = { build, profile, full, browser: browser.version(), samples: {}, requests: {}, errors: [] }
const record = (key, ms) => (result.samples[key] ??= []).push(ms)
const title = 'Update reading list'
if (
  !['candidate', 'baseline'].includes(build) ||
  !['healthy', 'paused', 'delay'].includes(profile) ||
  !Number.isInteger(+count) ||
  +count < 1
)
  throw Error('Expected build, profile and positive sample count')
let phase = 'setup',
  mode = 'healthy'
page.on('pageerror', (e) => result.errors.push(e.message))
page.on('response', (r) => {
  if (!new URL(r.url()).pathname.startsWith('/api/')) return
  const snapshot = new URL(r.url()).pathname.endsWith('/sync/battle-plan/snapshot')
  const stats = (result.requests[phase] ??= { responses: 0, bytes: 0, errors: 0 })
  stats.responses++
  if (!r.ok()) stats.errors++
  r.body()
    .then((body) => {
      stats.bytes += body.length
      if (snapshot && r.ok()) {
        const reply = JSON.parse(body)
        const kind = reply.delta ? 'delta' : reply.tasks ? 'fullWindow' : 'unchanged'
        stats[kind] = (stats[kind] ?? 0) + 1
        if (kind === 'fullWindow' && new URL(r.request().url()).searchParams.has('base')) {
          stats.fullWithBase = (stats.fullWithBase ?? 0) + 1
        }
      }
    })
    .catch(() => {})
})
try {
  // Exercise the same candidate with the previous full-window protocol.
  if (full) await page.route('**/sync/battle-plan/snapshot*', route => {
    const url = new URL(route.request().url())
    url.search = ''
    return route.continue({ url: url.href })
  })
  await page.goto('/dev-sync.html')
  await page.getByText('Bob').click()
  await page.waitForFunction((t) => [...document.querySelectorAll('h3')].some((h) => h.textContent === t), title, {
    timeout: 10000,
  })
  const token = await page.evaluate(
    () => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token,
  )
  const headers = { Authorization: 'Bearer ' + token }
  const tasks = async () => (await (await context.request.get('/api/tasks?state=active', { headers })).json()).items
  const rows = await tasks()
  const id = rows.find((t) => t.title === title).id
  for (let i = rows.length; i < 18; i++) {
    const r = await context.request.post('/api/tasks', { headers, data: { title: 'Benchmark ' + i } })
    if (!r.ok()) throw Error('Seeding failed ' + r.status())
  }
  result.tasks = (await tasks()).length
  await page.reload()
  await page.getByRole('heading', { name: title, exact: true }).waitFor()
  await page.getByRole('heading', { name: 'Benchmark 17', exact: true }).waitFor({ timeout: 6000 })
  await page.route('**/api/sync/battle-plan/**', async (route) => {
    if (mode === 'paused') return route.fulfill({ status: 503 })
    if (mode === 'delay') {
      const response = await route.fetch()
      await new Promise((r) => setTimeout(r, 3000))
      return route.fulfill({ response })
    }
    return route.fallback()
  })
  mode = profile
  phase = 'idle'
  await page.waitForTimeout(+count === 50 ? 15000 : 100)
  phase = 'active'
  const measure = async (key, value) => {
    const ms = await page.evaluate(
      async ({ key, value }) => {
        const el = (s) => document.querySelector(s)
        const label = (s) => el('[aria-label="' + s + '"]')
        const row = (s) => [...document.querySelectorAll('h3')].find((h) => h.textContent === s)
        const timeline = () => el('[data-testid="day-timeline"]')?.closest('[data-planner-date]')?.dataset.plannerDate
        const date = timeline()
        const input = (e, v) => {
          Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value').set.call(e, v)
          e.dispatchEvent(new Event('input', { bubbles: true }))
        }
        const start = performance.now()
        let done
        switch (key) {
          case 'filter':
            input(label('Filter tasks'), value)
            done = () => !!row('Benchmark 17') === !value && row('Update reading list')
            break
          case 'detail':
            row(value).click()
            done = () => label('Title')?.value === value
            break
          case 'input':
            input(label('Title'), value)
            done = () =>
              label('Title')?.value === value &&
              [...document.querySelectorAll('button')].some((b) => b.textContent === 'Save' && !b.disabled)
            break
          case 'save':
            ;[...document.querySelectorAll('button')].find((b) => b.textContent === 'Save' && !b.disabled).click()
            done = () => !label('Title') && row(value)
            break
          case 'day':
            label('Day').click()
            done = () => timeline() && location.pathname.endsWith(timeline())
            break
          case 'switch':
            label(value).click()
            done = () => timeline() !== date && timeline() && location.pathname.endsWith(timeline())
            break
          case 'return':
            label('Battle Plan').click()
            done = () => row('Update reading list')
            break
        }
        do {
          await new Promise(requestAnimationFrame)
          if (performance.now() - start > 6000) throw Error(key + ' timed out')
        } while (!done())
        await new Promise(requestAnimationFrame)
        return performance.now() - start
      },
      { key, value },
    )
    record(key, ms)
  }
  const cdp = await context.newCDPSession(page)
  for (let i = 0; i < +count; i++) {
    await cdp.send('Page.setWebLifecycleState', { state: 'frozen' })
    const resume = performance.now()
    await cdp.send('Page.setWebLifecycleState', { state: 'active' })
    await page.waitForFunction((t) => [...document.querySelectorAll('h3')].some((h) => h.textContent === t), title)
    record('resume', performance.now() - resume)
    await measure('filter', 'reading')
    await measure('filter', '')
    const other = title + ' revised'
    for (const [from, to] of [
      [title, other],
      [other, title],
    ]) {
      await measure('detail', from)
      await measure('input', to)
      await measure('save', to)
    }
    await measure('day')
    await measure('switch', 'Next day')
    await measure('switch', 'Previous day')
    await measure('return')
  }
  if (build === 'candidate') {
    phase = 'resize'
    const resize = await page.evaluate(async (count) => {
      const { plannerSync: sync } = await import(
        performance.getEntriesByType('resource').find((r) => r.name.includes('/battle-plan/plannerSync.ts')).name
      )
      const { date, time_blocks } = sync.current().data.days[4]
      let start = 420
      while (time_blocks.some((b) => b.start_minute < start + 40 && b.end_minute > start)) start += 60
      if (start > 1380) throw Error('No free interval')
      const fallback = () => {
        throw Error('Unexpected online block write')
      }
      const block = () => sync.day(date).time_blocks.find((b) => b.start_minute === start)
      await sync.block(date, undefined, { start_minute: start, end_minute: start + 30 }, fallback)
      const timings = []
      try {
        for (let i = 0; i < count; i++) {
          const end = start + (i % 2 ? 30 : 35)
          const before = performance.now()
          await sync.block(date, block().id, { end_minute: end }, fallback)
          if (block().end_minute !== end) throw Error('Missing projected resize')
          timings.push(performance.now() - before)
        }
      } finally {
        await sync.block(date, block().id, null, fallback)
      }
      return { timings, date, start }
    }, +count)
    result.samples.resizeProjection = resize.timings
    result.interval = { date: resize.date, start: resize.start }
  }
  phase = 'drain'
  mode = 'healthy'
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  if (build === 'candidate')
    await expect
      .poll(
        () =>
          page.evaluate(async () => {
            const { plannerSync } = await import(
              performance.getEntriesByType('resource').find((r) => r.name.includes('/battle-plan/plannerSync.ts')).name
            )
            return plannerSync.current().edits.length
          }),
        { timeout: 90000 },
      )
      .toBe(0)
  expect((await tasks()).find((t) => t.id === id).title).toBe(title)
  if (result.interval) {
    const day = await (await context.request.get('/api/days/' + result.interval.date, { headers })).json()
    expect(day.time_blocks.some((b) => b.start_minute === result.interval.start)).toBe(false)
  }
  if (profile === 'healthy') {
    phase = 'propagation'
    if (build === 'candidate')
      for (let i = 0; i < +count; i++) {
        const next = i === +count - 1 ? title : title + ' remote ' + i
        const start = performance.now()
        const r = await context.request.patch('/api/tasks/' + id, { headers, data: { title: next } })
        if (!r.ok()) throw Error('PATCH ' + r.status())
        await page.waitForFunction((t) => [...document.querySelectorAll('h3')].some((h) => h.textContent === t), next, {
          timeout: 16000,
        })
        record('propagation', performance.now() - start)
      }
  }
  mode = profile
  phase = 'startup'
  for (let i = 0; i < +count; i++) {
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForFunction((t) => [...document.querySelectorAll('h3')].some((h) => h.textContent === t), title, {
      timeout: 10000,
    })
    const [launch, restore] = await page.evaluate(() => {
      const now = performance.now()
      return [
        now,
        now - performance.getEntriesByType('resource').find((r) => r.name.endsWith('/api/auth/session')).responseEnd,
      ]
    })
    record('launch', launch)
    record('restore', restore)
  }
} catch (error) {
  result.errors.push(error.message)
  throw error
} finally {
  await browser.close()
  const directory = process.env.TIMEBOX_DELTA_BENCH === '1' ? 'artifacts/android-delta' : 'artifacts/planner-perf'
  await mkdir(directory, { recursive: true })
  await writeFile(directory + '/web-' + (full ? 'full' : build) + '-' + profile + '.json', JSON.stringify(result, null, 2))
  for (const [key, list] of Object.entries(result.samples)) {
    list.sort((a, b) => a - b)
    console.log(key, list.length, ...[0.5, 0.95].map((p) => list[Math.ceil(p * list.length) - 1].toFixed(1)))
  }
}
