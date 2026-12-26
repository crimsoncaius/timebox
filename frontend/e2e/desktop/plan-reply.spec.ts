import { expect, test } from '@playwright/test'

for (const offline of [false, true]) {
  test(`a lost Plan response reconciles both days ${offline ? 'after reconnecting' : 'immediately'}`, async ({ page, request }) => {
    const dates = ['2031-03-04', '2031-03-05']
    const tasks = await Promise.all(dates.map(async date => {
      const response = await request.post('/api/tasks', {
        data: { title: 'Plan ' + date + ' ' + Date.now(), status: 'in_progress', ready_to_plan: true },
      })
      expect(response.ok()).toBeTruthy()
      return response.json()
    }))
    await page.goto('/day/' + dates[0])
    await page.getByRole('button', { name: 'Plan mode', exact: true }).click()
    for (const [i, task] of tasks.entries()) {
      if (i) await page.getByRole('button', { name: 'Next day' }).click()
      await page.getByRole('button', { name: task.title, exact: true }).click()
      await page.getByLabel('Placement time').fill(offline ? '11:00' : '09:00')
      await page.getByRole('button', { name: 'Place task' }).click()
    }
    let writes = 0
    let disconnected = false
    await page.route('**/api/days/*', async route => {
      if (route.request().url().endsWith('/plan')) {
        writes++
        expect((await route.fetch()).ok()).toBe(true)
        disconnected = offline
        await route.abort()
      } else if (disconnected) await route.abort()
      else await route.continue()
    })
    await page.getByRole('button', { name: 'Save plan' }).click()
    if (offline) {
      const check = page.getByRole('button', { name: 'Check save' })
      await expect(check).toBeVisible()
      disconnected = false
      await check.click()
    }
    await expect(page.getByRole('list', { name: 'Planning drafts' })).toHaveCount(0)
    expect(writes).toBe(1)
    for (const [i, date] of dates.entries()) {
      const day = await (await request.get('/api/days/' + date)).json()
      expect(day.planned_blocks.filter((block: { task_id: number }) => block.task_id === tasks[i].id))
        .toEqual([expect.objectContaining({ start_minute: offline ? 660 : 540, end_minute: offline ? 690 : 570 })])
    }
  })
}
