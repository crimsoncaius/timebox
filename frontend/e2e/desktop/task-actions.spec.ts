import { expect, test } from '@playwright/test'

test('Cancel discards the Task even when the icon font is unavailable', async ({ page, request }) => {
  const title = `Discard this draft ${Date.now()}`
  await page.route('https://fonts.googleapis.com/**', route => route.abort())
  await page.goto('/battle-plan')
  await page.getByRole('button', { name: 'Add To Do task' }).click()
  const form = page.getByRole('form', { name: 'New task' })
  await form.getByLabel('Task title').fill(title)
  await form.getByLabel('Task description').fill('Discard this too')
  const cancel = await form.getByRole('button', { name: 'Cancel' }).boundingBox()
  if (!cancel) throw new Error('Cancel is missing')
  await page.mouse.click(cancel.x + cancel.width / 2, cancel.y + cancel.height / 2)
  await expect(form).toBeHidden()
  await page.reload()
  await expect(page.getByRole('button', { name: 'Add To Do task' })).toBeVisible()
  const tasks = await request.get('/api/tasks')
  expect((await tasks.json()).items).not.toContainEqual(expect.objectContaining({ title }))
})

test('completed cards keep Reopen available to the keyboard on Board and List', async ({ page, request }) => {
  const title = `Review task ${Date.now()}`
  const created = await request.post('/api/tasks', { data: { title } })
  expect(created.ok()).toBeTruthy()
  const { id } = await created.json()
  try {
    await page.goto('/battle-plan')
    const card = page.locator(`article[data-task-id="${id}"]`)
    for (const view of ['Board', 'List']) {
      await page.getByRole('button', { name: view, exact: true }).click()
      await card.getByRole('button', { name: 'Complete Task' }).click()
      const reopen = card.getByRole('button', { name: 'Reopen Task' })
      await expect(reopen).toBeEnabled()
      await reopen.press('Enter')
      await expect(card.getByRole('button', { name: 'Complete Task' })).toBeEnabled()
      await page.reload()
      await expect(card.getByRole('button', { name: 'Complete Task' })).toBeEnabled()
      expect((await (await request.get(`/api/tasks/${id}`)).json()).status).toBe('open')
    }
  } finally {
    await request.delete(`/api/tasks/${id}`)
    await request.delete(`/api/tasks/${id}/permanent`)
  }
})
