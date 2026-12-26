import { expect, test } from '@playwright/test'

test('starting a timed plan through Focus keeps its Undo in Focus and after exit', async ({ page, request }) => {
  const activity = async () => (await request.get('/api/activity')).json()
  const state = await activity()
  // Stay clear of midnight in the server's UTC reporting zone.
  const start = new Date(Date.parse(state.server_at) + 5 * 60_000)
  test.skip(start.getUTCHours() === 23 || start.getUTCHours() === 0 && start.getUTCMinutes() < 10, 'Needs one reporting day')
  const day = start.toISOString().slice(0, 10)
  if (state.current) test.skip(true, 'Needs tracking to be stopped')
  const name = `Replaced ${Date.now()}`
  const kind = await (await request.post('/api/task-types', { data: { name } })).json()
  const minute = start.getUTCHours() * 60 + start.getUTCMinutes()
  // This suite shares a synthetic database. Clear the slot that this test replaces.
  for (const plan of state.plans) {
    if (Date.parse(plan.start_at) < start.getTime() + 15 * 60_000 && Date.parse(plan.end_at) > start.getTime() - 6 * 60_000) {
      await request.delete(`/api/days/${plan.start_at.slice(0, 10)}/blocks/${plan.id}`)
    }
  }
  const created = await request.post(`/api/days/${day}/blocks`, {
    data: { lane: 'planned', task_type_id: kind.id, name, note: 'Keep this note', start_minute: minute, end_minute: minute + 5 },
  })
  expect(created.ok(), await created.text()).toBe(true)
  const before = await activity()

  const begin = async () => {
    await page.goto(`/day/${day}`)
    const focus = page.getByRole('button', { name: 'Focus', exact: true })
    if (!await focus.isVisible()) {
      await page.getByRole('button', { name: 'View', exact: true }).click()
      const tracking = page.getByRole('switch', { name: 'Activity Tracking' })
      if (await tracking.getAttribute('aria-checked') === 'false') await tracking.click()
      await page.keyboard.press('Escape')
    }
    await focus.click()
    const editor = page.getByRole('dialog', { name: 'Start tracking' })
    await editor.getByLabel('Block Name').fill('Deep work')
    await editor.getByRole('button', { name: '15 min' }).click()
    await editor.getByRole('button', { name: 'Start', exact: true }).click()
    await page.getByRole('button', { name: 'Replace this time' }).click()
    await expect(page.getByRole('main', { name: 'Focus' })).toBeVisible()
  }
  const undo = async () => {
    await page.getByRole('status', { name: 'Plan changed' }).getByRole('button', { name: 'Undo' }).click()
    await expect.poll(async () => (await activity()).current).toBeNull()
    const after = await activity()
    expect(after.plans).toEqual(before.plans)
    expect(after.records).toEqual(before.records)
  }

  await begin()
  await undo()
  await expect(page.getByRole('main', { name: 'Focus' })).toBeHidden()
  await begin()
  await page.getByRole('button', { name: 'Exit Focus' }).click()
  await undo()
  const restored = before.plans.find((plan: { name: string }) => plan.name === name)
  expect((await request.delete(`/api/days/${day}/blocks/${restored.id}`)).ok()).toBe(true)
})
