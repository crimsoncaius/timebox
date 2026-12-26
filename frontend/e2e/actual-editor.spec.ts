import { randomUUID } from 'node:crypto'
import { expect, test as base, type APIRequestContext, type Page } from '@playwright/test'
import type { ActivitySnapshot } from '../src/features/activity/activityRepository'
import type { ActualBlock, DayRead } from '../src/lib/api'

const date = '2025-06-18'
const start = date + 'T10:15:00Z'
const end = date + 'T11:15:08.654321Z'
const headers = { 'X-Timebox-Protocol': 'activity-online-v1' }

async function command(request: APIRequestContext, data: object) {
  const { server_at, cursor } = await (await request.get('/api/activity')).json()
  const response = await request.post('/api/activity/commands', { data: {
    operation_id: randomUUID(), device_id: randomUUID(), sequence: 1, base_cursor: cursor,
    action_at: server_at, calibration: { server_at, offset_ms: 0 }, ...data,
  } })
  expect(response.ok(), await response.text()).toBeTruthy()
  const result: ActivitySnapshot = await response.json()
  expect(result.acknowledgement?.outcome).toBe('applied')
  return result
}

const test = base.extend<{ read: () => Promise<ActualBlock | undefined> }>({
  read: async ({ request }, runTest) => {
    const seeded = await command(request, {
      kind: 'add', name: 'Outline', note: 'Original note', effective: { mode: 'range', at: start, end },
    })
    const id = seeded.records.find(r => seeded.provenance?.[r.id] === seeded.acknowledgement?.operation_id)!.id
    async function read() {
      const result = await request.get('/api/days/' + date, { headers })
      expect(result.ok(), await result.text()).toBeTruthy()
      const day: DayRead = await result.json()
      return day.actual_blocks.find(p => p.actual_block.id === id)?.actual_block
    }
    await runTest(read)
    const row = await read()
    if (row) await command(request, { kind: 'delete', target_id: id, effective: { mode: 'range', at: row.start_at, end: row.end_at } })
  },
})

test.use({ timezoneId: 'UTC', viewport: { width: 1440, height: 900 } })

async function open(page: Page, navigate = true) {
  if (navigate) await page.goto('/day/' + date)
  await page.getByRole('button', { name: 'Edit actual block' }).click()
  const form = page.getByRole('form', { name: 'Edit Actual Block' })
  await expect(form.getByRole('textbox', { name: 'Note', exact: true })).toHaveValue('Original note')
  return {
    form, name: form.getByLabel('Block Name (optional)'), note: form.getByRole('textbox', { name: 'Note', exact: true }),
    start: form.getByLabel('Start time'), end: form.getByLabel('End time'), save: form.getByRole('button', { name: 'Save changes' }),
  }
}

test('an open recording follows the other tab, leaves unchanged time alone and saves only the draft', async ({ page, context, read }) => {
  const first = await open(page)
  const other = await open(await context.newPage())
  await other.end.fill('10:45')
  await other.note.fill('Checked references')
  await other.save.click()
  const shortened = { start_at: start, end_at: date + 'T10:45:00Z', note: 'Checked references' }
  await expect.poll(read).toMatchObject(shortened)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(first.end).toHaveValue('10:45')
  await expect(first.note).toHaveValue(shortened.note)
  await expect(first.save).toBeDisabled()
  const writes: string[] = []
  page.on('request', r => { if (r.url().endsWith('/activity/commands')) writes.push(r.postDataJSON().kind) })
  await first.form.evaluate(form => (form as HTMLFormElement).requestSubmit())
  await first.name.fill('Review outline')
  await other.note.fill('Keep these references')
  await other.save.click()
  await expect.poll(read).toMatchObject({ note: 'Keep these references' })
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(first.note).toHaveValue('Keep these references')
  await expect(first.name).toHaveValue('Review outline')
  await first.save.click()
  const combined = { ...shortened, name: 'Review outline', note: 'Keep these references' }
  await expect.poll(read).toMatchObject(combined)
  expect(writes).toEqual(['edit'])
  await page.reload()
  await page.getByRole('button', { name: 'Edit actual block' }).click()
  await expect(first.end).toHaveValue('10:45')
  await expect(first.note).toHaveValue(combined.note)
  await first.note.fill('Final note')
  await first.save.click()
  await expect.poll(read).toMatchObject({ ...combined, note: 'Final note' })
})

test('a note-only save keeps the other tab’s new name and Start, even after a cold reload', async ({ page, context, read }) => {
  const first = await open(page)
  const other = await open(await context.newPage())
  await other.name.fill('Review chapter')
  await other.start.fill('10:00')
  await other.save.click()
  const changed = { start_at: date + 'T10:00:00Z', end_at: end, name: 'Review chapter' }
  await expect.poll(read).toMatchObject(changed)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(first.name).toHaveValue(changed.name)
  await expect(first.start).toHaveValue('10:00')
  await first.note.fill('Revised note')
  await first.save.click()
  await expect.poll(read).toMatchObject({ ...changed, note: 'Revised note' })
  await page.reload()
  await page.getByRole('button', { name: 'Edit actual block' }).click()
  await expect(first.name).toHaveValue(changed.name)
  await expect(first.start).toHaveValue('10:00')
  await expect(first.note).toHaveValue('Revised note')
})

test('a conflicting draft stays visible until the saved name is reviewed', async ({ page, context, read }) => {
  const first = await open(page)
  const other = await open(await context.newPage())
  await first.name.fill('My draft')
  await first.note.fill('Keep my independent note')
  await other.name.fill('Published outline')
  await other.save.click()
  await expect.poll(read).toMatchObject({ name: 'Published outline' })
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(first.form.getByRole('alert')).toContainText('Published outline')
  await expect(first.name).toHaveValue('My draft')
  await expect(first.save).toBeDisabled()
  await first.name.press('Enter')
  await first.form.getByRole('button', { name: 'Use saved values' }).click()
  await expect(first.name).toHaveValue('Published outline')
  await expect(first.note).toHaveValue('Keep my independent note')
  await first.save.click()
  await expect.poll(read).toMatchObject({
    start_at: start, end_at: end, name: 'Published outline', note: 'Keep my independent note',
  })
})

test('a correction made while Save is in flight cannot be overwritten by that save', async ({ page, request, read }) => {
  const first = await open(page)
  const original = (await read())!
  const savedEnd = date + 'T11:15:08.654322Z'
  await first.end.fill('10:45')
  await page.route('**/api/activity/commands', async route => {
    await command(request, { kind: 'edit', target_id: original.id, note: 'Changed during save',
      effective: { mode: 'range', at: start, end: savedEnd } })
    await route.continue()
  }, { times: 1 })
  await first.save.click()
  await expect(first.form.getByRole('alert')).toContainText('End')
  await expect(first.end).toHaveValue('10:45')
  await expect(first.note).toHaveValue('Changed during save')
  expect(await read()).toMatchObject({ end_at: savedEnd, note: 'Changed during save' })
  await first.form.getByRole('button', { name: 'Keep my edits' }).click()
  await first.save.click()
  await expect.poll(read).toMatchObject({ end_at: date + 'T10:45:00Z', note: 'Changed during save' })
})

test('a second tab waiting for the shared journal lock must review a conflicting save', async ({ page, context, read }) => {
  const first = await open(page)
  const other = await open(await context.newPage())
  await first.name.fill('First save')
  await other.name.fill('Second draft')
  await page.route('**/api/activity/commands', async route => {
    // Hold the first response until the other editor has also submitted.
    try {
      await other.save.click()
      await expect(other.form.getByText('Saving recorded time…', { exact: true })).toBeVisible()
    } finally { await route.continue() }
  }, { times: 1 })
  await first.save.click()
  await expect(other.form.getByRole('alert')).toContainText('First save')
  await expect(other.name).toHaveValue('Second draft')
  await expect(other.save).toBeDisabled()
  expect(await read()).toMatchObject({ name: 'First save', note: 'Original note', start_at: start, end_at: end })
})

test('deletion in another tab leaves an unsaved draft available to copy without recreating time', async ({ page, context, read }) => {
  const first = await open(page)
  const second = await context.newPage()
  const other = await open(second)
  await first.note.fill('Keep this draft for reference')
  second.once('dialog', dialog => dialog.accept())
  await other.form.getByRole('button', { name: 'Delete' }).click()
  await expect.poll(read).toBeUndefined()
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  const panel = page.getByRole('complementary', { name: 'Block details' })
  await expect(panel.getByRole('alert')).toContainText('no longer on this Day')
  await expect(panel.getByText('Keep this draft for reference')).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Save changes' })).toHaveCount(0)
  page.once('dialog', dialog => dialog.accept())
  await panel.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(panel.getByRole('alert')).toHaveCount(0)
  expect(await read()).toBeUndefined()
})

test('submitting an unchanged recording leaves Record Actual as planned Undo available', async ({ page, request }) => {
  const url = '/api/days/' + date
  const created = await request.post(url + '/blocks', {
    headers, data: { name: 'Proofread', start_minute: 615, end_minute: 675 },
  })
  expect(created.ok(), await created.text()).toBeTruthy()
  const { id } = (await created.json()).planned_blocks.find((block: { name: string }) => block.name === 'Proofread')
  try {
    await page.goto('/day/' + date)
    await page.getByRole('button', { name: 'Edit planned block' }).click()
    const record = page.getByRole('button', { name: 'Record Actual as planned' })
    await record.click()
    await expect(page.getByRole('button', { name: 'Undo', exact: true })).toBeVisible()
    await record.click()
    await expect(record).toBeEnabled()
    await page.getByRole('button', { name: 'Edit actual block' }).click()
    const form = page.getByRole('form', { name: 'Edit Actual Block' })
    await expect(form.getByRole('button', { name: 'Save changes' })).toBeDisabled()
    await form.evaluate(form => (form as HTMLFormElement).requestSubmit())
    await page.getByRole('button', { name: 'Undo', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Edit actual block' })).toHaveCount(0)
    const saved: DayRead = await (await request.get(url, { headers })).json()
    expect(saved.actual_blocks).toEqual([])
    await expect(page.getByText('Already recorded')).toHaveCount(0)
    expect(saved.time_blocks).toContainEqual(expect.objectContaining({ id, name: 'Proofread' }))
  } finally {
    await request.delete(url + '/blocks/' + id, { headers })
  }
})

test('canceling Chronicle navigation preserves a recording draft on click, Enter and Back', async ({ page, read }) => {
  await page.goto('/day/2025-06-17')
  await page.getByRole('button', { name: 'Next day' }).click()
  const editor = await open(page, false)
  const note = 'First line\nSecond line'
  await editor.note.fill(note)
  const chronicle = page.getByRole('link', { name: 'Chronicle', exact: true })
  const prompts: string[] = []
  page.on('dialog', async dialog => {
    prompts.push(dialog.message())
    await dialog.dismiss()
  })
  await chronicle.click()
  await expect(editor.note).toHaveValue(note)
  await chronicle.press('Enter')
  await expect(editor.note).toHaveValue(note)
  await page.goBack()
  await expect.poll(() => prompts.length).toBe(3)
  await expect(page).toHaveURL(new RegExp('/day/' + date + '$'))
  await expect(editor.note).toHaveValue(note)
  await editor.save.click()
  await expect.poll(read).toMatchObject({ note })
  await chronicle.click()
  await expect(page).toHaveURL(/\/history$/)
  expect(prompts).toEqual(Array(3).fill('Discard unsaved changes?'))
})

test('canceling navigation keeps a failed plan save available for Retry', async ({ page, request }) => {
  const url = '/api/days/' + date
  const created = await request.post(url + '/blocks', {
    headers, data: { name: 'Proofread', start_minute: 615, end_minute: 675 },
  })
  const { id } = (await created.json()).planned_blocks.find((b: { name: string }) => b.name === 'Proofread')
  try {
    await page.goto('/day/' + date + '?block=' + id)
    const note = page.locator('#block-note')
    await page.route('**' + url + '/blocks/' + id, route => route.abort(), { times: 1 })
    await note.fill('Retry the plan')
    await note.blur()
    const retry = page.getByRole('button', { name: 'Retry save' })
    await expect(retry).toBeVisible()
    page.once('dialog', dialog => dialog.dismiss())
    await page.getByRole('link', { name: 'Chronicle', exact: true }).click()
    await expect(note).toHaveValue('Retry the plan')
    await retry.click()
    await expect.poll(async () => {
      const day: DayRead = await (await request.get(url, { headers })).json()
      return day.planned_blocks?.find(b => b.id === id)?.note
    }).toBe('Retry the plan')
  } finally {
    await request.delete(url + '/blocks/' + id, { headers })
  }
})

base('an overnight plan opens the selected recording from either date', async ({ page, request }) => {
  const first = '2025-06-11', second = '2025-06-12'
  const url = '/api/days/' + first + '/blocks'
  const created = await request.post(url, { headers, data: {
    name: 'Overnight reading', start_minute: 1320, end_minute: 1380,
  } })
  expect(created.ok(), await created.text()).toBeTruthy()
  const plan = (await created.json()).planned_blocks[0]
  const extended = await request.patch(url + '/' + plan.id, { headers, data: {
    start_at: first + 'T22:00:00Z', end_at: second + 'T01:00:00Z',
  } })
  expect(extended.ok(), await extended.text()).toBeTruthy()
  const recordings = []
  try {
    for (const [day, hour] of [[first, '22'], [second, '00']]) {
      const result = await command(request, {
        kind: 'add', name: 'Reading', note: day, planned_block_id: plan.id, task_type_id: plan.task_type_id,
        effective: { mode: 'range', at: day + 'T' + hour + ':10:00Z', end: day + 'T' + hour + ':40:00Z' },
      })
      recordings.push(result.records.find(r => r.note === day)!)
    }
    for (const from of [first, second]) {
      for (const target of [first, second]) {
        await page.goto('/day/' + from)
        await page.getByRole('button', { name: 'Edit planned block' }).click()
        const link = page.getByRole('button', { name: new RegExp('Open Actual.*' + target) })
        await link.click()
        const form = page.getByRole('form', { name: 'Edit Actual Block' })
        await expect(form.getByRole('textbox', { name: 'Note', exact: true })).toHaveValue(target)
        expect(new URL(page.url()).pathname).toBe('/day/' + target)
      }
    }
  } finally {
    for (const row of recordings) await command(request, {
      kind: 'delete', target_id: row.id, effective: { mode: 'range', at: row.start_at, end: row.end_at },
    })
    await request.delete(url + '/' + plan.id, { headers })
  }
})
