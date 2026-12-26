import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

async function create(request: APIRequestContext, label: string) {
  const response = await request.post('/api/tasks', { data: { title: label + Date.now() } })
  expect(response.ok()).toBeTruthy()
  return response.json()
}

async function complete(page: Page, id: number) {
  const card = page.locator(`article[data-task-id="${id}"]`)
  await card.getByRole('button', { name: 'Complete Task' }).click()
  const undo = page.getByRole('status', { name: 'Task completion undo' }).getByRole('button', { name: 'Undo' })
  await undo.hover()
  return { card, undo }
}

for (const collection of ['Trash', 'Archive']) {
  test(`Undo refreshes only the open ${collection} list`, async ({ page, request }) => {
    const active = await create(request, 'Active')
    const control = await create(request, collection)
    if (collection === 'Trash') await request.delete('/api/tasks/' + control.id)
    else {
      await request.post('/api/tasks/' + control.id + '/complete')
      await request.post('/api/tasks/archive-completed', { data: { task_ids: [control.id] } })
    }
    await page.goto('/battle-plan')
    const { undo } = await complete(page, active.id)
    await page.getByRole('button', { name: collection, exact: true }).click()
    await expect(page.getByText(control.title, { exact: true })).toBeVisible()
    await undo.click()
    await expect(undo).toBeHidden()
    await expect(page.getByText(control.title, { exact: true })).toBeVisible()
    await expect(page.getByText(active.title, { exact: true })).toHaveCount(0)
    expect((await (await request.get('/api/tasks/' + active.id)).json()).status).toBe('open')
  })
}

test('a lost Undo response can be retried once, then the board shows the saved Task', async ({ page, request }) => {
  const { id } = await create(request, 'Reopen')
  await page.goto('/battle-plan')
  const { card, undo } = await complete(page, id)
  await expect(card.getByRole('button', { name: 'Reopen Task' })).toBeVisible()
  await page.route('**/tasks/' + id + '/undo-completion', async route => {
    expect((await route.fetch()).ok()).toBeTruthy()
    await route.abort()
  }, { times: 1 })
  await undo.click()
  await page.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(card.getByRole('button', { name: 'Complete Task' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0)
  expect((await (await request.get('/api/tasks/' + id)).json()).status).toBe('open')
})

test('an earlier completed list cannot overwrite a later Undo', async ({ page, request }) => {
  const { id } = await create(request, 'Late')
  await page.goto('/battle-plan')
  await expect(page.locator(`article[data-task-id="${id}"]`)).toBeVisible()
  let release!: () => void
  const held = new Promise<void>(resolve => { release = resolve })
  let captured = false
  await page.route('**/api/tasks?state=active', async route => {
    const response = await route.fetch()
    captured = true
    await held
    await route.fulfill({ response })
  }, { times: 1 })
  const { card, undo } = await complete(page, id)
  try {
    await expect.poll(() => captured).toBeTruthy()
    await undo.click()
    await expect(undo).toBeHidden()
  } finally { release() }
  await page.unrouteAll({ behavior: 'wait' })
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  await expect(card.getByRole('button', { name: 'Complete Task' })).toBeVisible()
  expect((await (await request.get('/api/tasks/' + id)).json()).status).toBe('open')
})

test('a second client reopening the Task retires the rejected Undo', async ({ page, request }) => {
  const { id } = await create(request, 'Other client')
  await page.goto('/battle-plan')
  const { card, undo } = await complete(page, id)
  await expect(card.getByRole('button', { name: 'Reopen Task' })).toBeVisible()
  expect((await request.post('/api/tasks/' + id + '/reopen')).ok()).toBeTruthy()
  await undo.click()
  await expect(page.getByText(/Undo unavailable for Other client/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Complete Task' })).toBeVisible()
})
