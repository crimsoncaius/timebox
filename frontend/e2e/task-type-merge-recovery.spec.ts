import { expect, test } from '@playwright/test'

for (const lostReply of [true, false]) {
  test(lostReply ? 'reconcile a committed merge after a lost reply' : 'retire a merge review after the destination disappears', async ({ page, request }) => {
    const suffix = Date.now()
    const create = async (label: string) => {
      const response = await request.post('/api/task-types', { data: { name: label + suffix } })
      expect(response.ok()).toBe(true)
      return response.json()
    }
    const source = await create('home')
    const target = await create('household')
    const other = await create('life')
    const task = await (await request.post('/api/tasks', { data: { title: 'Dishes', task_type_id: source.id } })).json()
    await page.goto('/task-types')
    await page.getByRole('button', { name: 'More actions for ' + source.name }).click()
    await page.getByRole('button', { name: 'Merge ' + source.name }).click()
    const review = page.getByRole('dialog', { name: 'Merge task types' })
    await review.getByRole('combobox').selectOption(target.name)
    await review.getByRole('button', { name: 'Review merge' }).click()
    const confirm = review.getByRole('button', { name: 'Confirm merge' })
    await expect(confirm).toBeVisible()
    if (lostReply) {
      await page.route('**/task-types/' + source.id + '/merge', async route => {
        expect((await route.fetch()).ok()).toBe(true)
        await route.abort('failed')
      })
    } else {
      const url = '/api/task-types/' + target.id + '/merge'
      const data = { target_id: other.id }
      const { preview_token } = await (await request.post(url + '-preview', { data })).json()
      expect((await request.post(url, { data: { ...data, preview_token } })).ok()).toBe(true)
    }
    await confirm.click()
    await expect(review).toBeHidden()
    await expect(page.getByRole('button', { name: 'More actions for ' + (lostReply ? source : target).name })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'More actions for ' + (lostReply ? target : source).name })).toBeVisible()
    const saved = (await (await request.get('/api/tasks')).json()).items.find((row: { id: number }) => row.id === task.id)
    expect(saved.task_type_id).toBe(lostReply ? target.id : source.id)
  })
}
