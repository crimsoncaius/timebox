import { expect, test } from '@playwright/test'

test('a merge in another tab requires a new review before deleting both goals', async ({ page, context, request }) => {
  const suffix = Date.now()
  async function createTypeWithGoal(name: string, unit: 'week' | 'day') {
    const type = await request.post('/api/task-types', { data: { name: `${name}-${suffix}` } })
    expect(type.ok()).toBe(true)
    const { id, name: path } = await type.json()
    const goal = await request.post('/api/time-goals', { data: {
      task_type_id: id, unit, start_date: '2026-09-21', target_minutes: 60,
    } })
    expect(goal.status()).toBe(201)
    return { id, path, goalId: (await goal.json()).id }
  }
  const notes = await createTypeWithGoal('notes', 'week')
  const writing = await createTypeWithGoal('writing', 'day')
  const goal = (id: number) => request.get(`/api/time-goals/${id}/period?anchor=2026-09-27&week=2026-09-27`)

  await page.goto('/task-types')
  await page.getByRole('button', { name: `More actions for ${notes.path}` }).click()
  await page.getByRole('button', { name: `Delete ${notes.path}` }).click()
  const review = page.getByRole('dialog', { name: 'Remove task type?' })
  const affected = review.getByRole('list', { name: 'Affected Time Goals' }).getByRole('listitem')
  await expect(affected).toHaveText(['1 h per week from 2026-09-21'])

  const other = await context.newPage()
  await other.goto('/task-types')
  await other.getByRole('button', { name: `More actions for ${writing.path}` }).click()
  await other.getByRole('button', { name: `Merge ${writing.path}` }).click()
  const merge = other.getByRole('dialog', { name: 'Merge task types' })
  await merge.getByRole('combobox', { name: 'Task type to keep' }).selectOption(notes.path)
  await merge.getByRole('button', { name: 'Review merge' }).click()
  await merge.getByRole('button', { name: 'Confirm merge' }).click()
  await expect(merge).toBeHidden()
  await expect(affected).toHaveCount(1)

  const approve = review.getByRole('button', { name: /Delete type and goals/ })
  async function confirmDeletion() {
    const response = page.waitForResponse(r => r.request().method() === 'DELETE' &&
      new URL(r.url()).pathname === `/api/task-types/${notes.id}`)
    await approve.click()
    return (await response).status()
  }
  expect(await confirmDeletion()).toBe(412)
  await expect(review.getByRole('alert')).toContainText('Nothing was deleted')
  await expect(affected).toHaveText(['1 h per week from 2026-09-21', '1 h per day from 2026-09-21'])
  await other.reload()
  const row = other.getByRole('rowheader', { name: `Task type ${notes.path}` })
  await expect(row).toBeVisible()
  for (const id of [notes.goalId, writing.goalId]) expect((await goal(id)).status()).toBe(200)

  expect(await confirmDeletion()).toBe(204)
  await expect(review).toBeHidden()
  await other.reload()
  await expect(other.getByRole('heading', { name: 'Task Types', exact: true })).toBeVisible()
  await expect(row).toHaveCount(0)
  for (const id of [notes.goalId, writing.goalId]) expect((await goal(id)).status()).toBe(404)
})
