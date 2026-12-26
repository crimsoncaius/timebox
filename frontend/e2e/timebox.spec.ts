import { expect, test } from '@playwright/test'

const apiBase = 'http://127.0.0.1:18001'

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
