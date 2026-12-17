import { createRequire } from 'node:module'
import assert from 'node:assert/strict'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const browser = await chromium.launch()
const context = await browser.newContext({ baseURL: 'http://127.0.0.1:15181', viewport: { width:1440, height:900 } })
const page = await context.newPage()
const errors = []
page.on('pageerror', e => errors.push(e.message))
try {
  await page.goto('/dev-sync.html')
  await page.getByText('Bob').click()
  const cards = page.locator('article[data-task-id]')
  await expect(cards).toHaveCount(500, {timeout:12000})
  // Hold one valid delta while a second tab commits the same revision.
  // The stale tab must probe the new base before considering a full repair.
  const other = await context.newPage()
  const synced = other.waitForResponse(r => r.url().includes('/sync/battle-plan/snapshot'))
  await other.goto('/battle-plan')
  await synced
  const token = await page.evaluate(
    () => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token,
  )
  const titleBefore = 'Update reading list'
  const task = page.getByRole('heading', { name: titleBefore, exact: true })
  const id = await task.locator('xpath=ancestor::article').getAttribute('data-task-id')
  const rename = async title => {
    const response = await context.request.patch('/api/tasks/' + id, {
      headers: { Authorization: 'Bearer ' + token }, data: { title },
    })
    expect(response.ok()).toBeTruthy()
  }
  const probes = []
  let held = false
  let release
  const gate = new Promise(resolve => { release = resolve })
  const pattern = '**/sync/battle-plan/snapshot*'
  await page.route(pattern, async route => {
    const base = new URL(route.request().url()).searchParams.get('base')
    const reply = await route.fetch()
    const data = await reply.json()
    if (held) probes.push({ base, full: !!data.tasks && !data.delta })
    if (!held && data.delta) {
      held = true
      await gate
    }
    await route.fulfill({ response: reply })
  })
  await other.route(pattern, async route => {
    await expect.poll(() => held).toBeTruthy()
    await route.continue()
  })
  const changed = titleBefore + ' race'
  try {
    await rename(changed)
    await expect.poll(() => held).toBeTruthy()
    await expect(other.getByRole('heading', { name: changed, exact: true })).toBeVisible()
    release()
    await expect.poll(() => probes.length).toBeGreaterThan(0)
    assert(probes[0].base && !probes[0].full)
  } finally {
    release()
    await page.unroute(pattern)
    await other.unrouteAll({ behavior: 'ignoreErrors' })
    await other.close()
    await rename(titleBefore)
  }
  await expect(task).toBeVisible()
  console.log('PASS overlapping tab reads reused the committed window')
  // Start from an existing root so no create or other action can force full replay.
  const peer = await context.newPage()
  await peer.goto('/battle-plan')
  const queued = titleBefore + ' queued'
  const titleField = tab => tab.getByRole('textbox', { name: 'Title', exact: true })
  const save = tab => tab.getByRole('button', { name: 'Save', exact: true }).click()
  const command = '**/sync/battle-plan/commands'
  const readTitle = async () => {
    const response = await context.request.get('/api/tasks?state=active', {
      headers: { Authorization: 'Bearer ' + token },
    })
    assert(response.ok())
    return (await response.json()).items.find(row => row.id === Number(id)).title
  }
  await context.route(command, route => route.fulfill({ status: 503 }))
  try {
    await peer.getByRole('heading', { name: titleBefore, exact: true }).click()
    await titleField(peer).fill('Keep my draft')
    await task.click()
    await titleField(page).fill(queued)
    await save(page)
    await expect(page.getByRole('heading', { name: queued, exact: true })).toBeVisible()
    await expect(peer.getByRole('heading', { name: queued, exact: true })).toBeAttached()
    await save(peer)
    await expect(peer.getByRole('alert').filter({ hasText: 'Your draft is kept' })).toBeVisible()
    await expect(titleField(peer)).toHaveValue('Keep my draft')
    await peer.close()
    await page.reload()
    await expect(page.getByRole('heading', { name: queued, exact: true })).toBeVisible()
    assert.equal(await readTitle(), titleBefore)
  } finally {
    await context.unroute(command)
  }
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect.poll(readTitle, { timeout: 15000 }).toBe(queued)
  await rename(titleBefore)
  await expect(task).toBeVisible()
  console.log('PASS title-only replay, stale draft, offline reload and server confirmation')
  const count = await page.locator('article [aria-label="Complete Task"]').count()
  console.log('initial mounted controls',count)
  assert(count < 100)
  await page.getByRole('button', {name:'List',exact:true}).click()
  const last = cards.last()
  const title = await last.locator('h3').textContent()
  await last.scrollIntoViewIfNeeded()
  await expect(last.getByLabel('Complete Task',{exact:true})).toBeVisible()
  await last.getByRole('button',{name:/subtasks completed/}).click()
  const field = last.getByPlaceholder('Add a subtask')
  await field.fill('Preserved draft')
  await cards.first().scrollIntoViewIfNeeded()
  await last.scrollIntoViewIfNeeded()
  await expect(field).toHaveValue('Preserved draft')
  const middle = cards.nth(250)
  await middle.focus()
  await expect(middle.getByLabel('Complete Task',{exact:true})).toBeVisible()
  await page.keyboard.press('Space')
  await expect(middle).toHaveAttribute('data-dragging','true')
  await page.keyboard.press('Escape')
  await expect(middle).not.toHaveAttribute('data-dragging','true')
  await page.getByRole('button', {name:'Board',exact:true}).click()
  await last.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByLabel('Title',{exact:true})).toHaveValue(title)
  assert.deepEqual(errors,[])
  console.log('PASS', title, 'scroll, draft, keyboard drag cancellation, Enter')
} finally { await browser.close() }
