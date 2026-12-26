import { expect, test, type APIRequestContext } from '@playwright/test'

const apiBase = 'http://127.0.0.1:18001'

async function morningPlan(request: APIRequestContext, date: string) {
  const day = `${apiBase}/days/${date}`
  const headers = { 'X-Timebox-Protocol': 'activity-online-v1' }
  const created = await request.post(`${day}/blocks`, {
    headers, data: { name: 'Morning plan', start_minute: 540, end_minute: 600 },
  })
  expect(created.ok(), await created.text()).toBeTruthy()
  const { id } = (await created.json()).time_blocks[0]
  const url = `${day}/blocks/${id}`
  return {
    id, path: `/day/${date}?block=${id}`,
    read: async () => (await (await request.get(day, { headers })).json()).time_blocks[0],
    edit: async (data: Record<string, string>) => {
      const result = await request.patch(url, { headers, data })
      expect(result.ok(), await result.text()).toBeTruthy()
    },
    remove: () => request.delete(url, { headers }),
  }
}

test('an older Planned Block draft requires review before saving over another tab’s times', async ({ page, context, request }) => {
  const { id, path, read, remove } = await morningPlan(request, '2031-06-18')
  try {
    const other = await context.newPage()
    await Promise.all([page.goto(path), other.goto(path)])
    const times = page.getByRole('region', { name: 'Block times' })
    const start = times.getByLabel('Start')
    const end = times.getByLabel('End')
    await start.fill('08:45')
    const otherEnd = other.getByRole('region', { name: 'Block times' }).getByLabel('End')
    await otherEnd.fill('10:30')
    await otherEnd.press('Enter')
    await expect.poll(read).toMatchObject({ id, start_minute: 540, end_minute: 630 })

    await expect(end).toHaveValue('10:00')
    await start.press('Enter')
    await expect(times.getByRole('alert')).toContainText('The saved times changed')
    await expect(start).toHaveValue('08:45')
    expect(await read()).toMatchObject({ id, start_minute: 540, end_minute: 630 })
    await times.getByRole('button', { name: 'Use saved times' }).click()
    await expect(end).toHaveValue('10:30')
    await expect(page.getByRole('alert')).toHaveCount(0)
    await start.fill('08:45')
    await start.press('Enter')
    await expect.poll(read).toMatchObject({ id, start_minute: 525, end_minute: 630 })
    const inspector = page.getByTestId('day-inspector-rail')
    await expect(inspector.getByText('Saved', { exact: true })).toBeVisible()
    await expect(page.getByText('Times saved')).toHaveCount(0)
    await inspector.getByRole('button', { name: 'Undo' }).click()
    await expect.poll(read).toMatchObject({ id, start_minute: 540, end_minute: 630 })
    await page.reload()
    await expect(start).toHaveValue('09:00')
    await expect(end).toHaveValue('10:30')
  } finally {
    await remove()
  }
})

test('narrow Planned Block editor keeps Undo beside Saved and offers it after close', async ({ page, request }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const { id, path, read, remove } = await morningPlan(request, '2025-06-18')
  try {
    await page.goto(path)
    const inspector = page.getByTestId('day-inspector-rail')
    const times = inspector.getByRole('region', { name: 'Block times' })
    const start = times.getByLabel('Start')
    await start.fill('09:30')
    await expect(times.getByText('30m')).toBeVisible()
    await start.press('Enter')
    await expect.poll(read).toMatchObject({ id, start_minute: 570, end_minute: 600 })
    await expect(inspector.getByText('Saved', { exact: true })).toBeVisible()
    await expect(page.getByText('Times saved')).toHaveCount(0)
    for (const name of ['Undo', 'Record Actual as planned', 'Delete']) {
      await inspector.getByRole('button', { name, exact: true }).click({ trial: true })
    }
    await inspector.getByRole('button', { name: 'Close', exact: true }).click()
    await page.getByLabel('Time change undo').getByRole('button', { name: 'Undo' }).click()
    await expect.poll(read).toMatchObject({ id, start_minute: 540, end_minute: 600 })
  } finally {
    await remove()
  }
})

test('a competing exact Start saved during submission survives even within the same minute', async ({ page, request }) => {
  const date = '2031-06-19'
  const { id, path, read, edit, remove } = await morningPlan(request, date)
  const end_at = `${date}T10:00:27.123456Z`
  const latest = { start_at: `${date}T09:00:11.123457Z`, end_at, note: 'Newer Note' }
  try {
    await edit({ start_at: `${date}T09:00:11.123456Z`, end_at })
    await page.goto(path)
    const times = page.getByRole('region', { name: 'Block times' })
    const start = times.getByLabel('Start')
    await start.fill('08:45')
    // Let another client save after any preflight read and before the PATCH lands.
    await page.route(`**/api/days/${date}/blocks/${id}`, async route => {
      await edit(latest)
      await route.continue()
    }, { times: 1 })
    await start.press('Enter')
    await expect(times.getByRole('alert')).toContainText('The saved times changed')
    await expect(start).toHaveValue('08:45')
    expect(await read()).toMatchObject(latest)
    await times.getByRole('button', { name: 'Use saved times' }).click()
    await start.fill('08:45')
    await start.press('Enter')
    await expect.poll(read).toMatchObject({ ...latest, start_at: `${date}T08:45:00Z` })
  } finally {
    await remove()
  }
})

test('saving Done in an older Task dialog preserves another tab’s edits through Undo', async ({ page, context, request }) => {
  const created = await request.post(`${apiBase}/tasks`, {
    data: { title: 'Pack documents', description: 'Original packing list', task_type_id: null },
  })
  expect(created.ok()).toBeTruthy()
  const { id } = await created.json()
  const path = `/battle-plan?task=${id}`
  const taskUrl = `${apiBase}/tasks/${id}`
  const updated = { title: 'Pack shipping documents', description: 'Add customs forms and stamps' }
  try {
    await page.goto(path)
    await page.getByLabel('Status', { exact: true }).selectOption('completed')

    const other = await context.newPage()
    await other.goto(path)
    await other.getByLabel('Title', { exact: true }).fill(updated.title)
    await other.getByLabel('Description', { exact: true }).fill(updated.description)
    await other.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(other.getByRole('dialog', { name: 'Task details' })).toBeHidden()
    expect(await (await request.get(taskUrl)).json()).toMatchObject({ ...updated, status: 'open' })

    await page.getByRole('button', { name: 'Save', exact: true }).click()
    const notice = page.getByRole('status', { name: 'Task completion undo' })
    await notice.hover()
    expect(await (await request.get(taskUrl)).json()).toMatchObject({ ...updated, status: 'completed' })
    await notice.getByRole('button', { name: 'Undo' }).click()
    await expect(notice).toBeHidden()

    await page.goto(path)
    await expect(page.getByLabel('Status', { exact: true })).toHaveValue('open')
    await expect(page.getByLabel('Title', { exact: true })).toHaveValue(updated.title)
    await expect(page.getByLabel('Description', { exact: true })).toHaveValue(updated.description)
  } finally {
    await request.delete(taskUrl)
  }
})

test('Tasks creates a dated project task, persists subtask progress, trashes, and restores it', async ({ page, request }) => {
  const base = apiBase
  const uniq = `${Date.now()}-${Math.floor(Math.random() * 1e9)}`
  const projectName = `Atlas ${uniq}`
  const taskTitle = `Launch brief ${uniq}`

  const projectResponse = await request.post(`${base}/projects`, {
    data: { name: projectName },
  })
  expect(projectResponse.ok()).toBeTruthy()

  await page.goto('/battle-plan')
  await page.getByRole('button', { name: projectName, exact: true }).click()
  const open = page.getByRole('region', { name: 'To Do tasks' })
  await open.getByRole('button', { name: 'Add To Do task' }).click()
  const composer = open.getByRole('form', { name: 'New task' })
  await composer.getByLabel('Task title').fill(taskTitle)
  await composer.getByLabel('Task description').fill('Prepare the launch review')
  await composer.getByRole('button', { name: 'Urgency' }).click()
  await composer.getByRole('menuitemradio', { name: 'High' }).click()
  await composer.getByRole('button', { name: 'Impact' }).click()
  await composer.getByRole('menuitemradio', { name: 'Medium' }).click()
  await composer.getByRole('button', { name: 'Due' }).click()
  await composer.getByRole('menuitemradio', { name: 'Today' }).click()
  await composer.getByRole('button', { name: 'Add task', exact: true }).click()

  await expect(page.getByText(taskTitle, { exact: true })).toBeVisible()
  await expect(open.getByText('Today', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: `Add a subtask to ${taskTitle}` }).click()
  await page.getByLabel(`New subtask for ${taskTitle}`).fill('Review sources')
  await page.getByLabel(`Add subtask to ${taskTitle}`).click()
  await expect(page.getByText('Review sources', { exact: true })).toBeVisible()
  await page.getByLabel('Check subtask Review sources').click()
  await expect(page.getByRole('button', { name: `1 of 1 subtasks completed for ${taskTitle}` })).toBeVisible()

  await page.reload()
  await expect(page.getByRole('button', { name: `1 of 1 subtasks completed for ${taskTitle}` })).toBeVisible()

  const taskCard = page.locator('article[data-task-id]').filter({ hasText: taskTitle }).first()
  await taskCard.click()
  page.once('dialog', (dialog) => void dialog.accept())
  await page.getByRole('button', { name: 'Move to Trash' }).click()
  await expect(page.getByText('Moved to Trash')).toBeVisible()
  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(page.getByText(taskTitle, { exact: true })).toBeVisible()
})
