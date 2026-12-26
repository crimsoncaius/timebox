import { expect, test } from '@playwright/test'

test.use({ timezoneId: 'UTC' })

const record = {
  id: 7, name: 'Workout', task_type_id: 2, task_type: { name: 'gym' },
  start_at: '2025-06-18T11:15:00Z', end_at: '2025-06-18T11:45:00Z',
}
const row = {
  id: 1, revision: 'saved', record, reviewed: false, correction_available: true, outcome: 'applied',
  receipt: { question: 'Gym from 11:15 to 11:45', action: 'add', record },
}

test('repeated Escape keeps an edited correction and a lost reply keeps its exact retry', async ({ page }) => {
  const sent: string[] = []
  await page.route('**/api/assistant/reviews**', async route => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ json: { items: [row], next_before: null, timezone: 'UTC', task_types: [{ id: 2, name: 'gym' }] } })
    }
    sent.push(route.request().postData()!)
    return sent.length === 1 ? route.abort() : route.fulfill({ json: { ...row, reviewed: true } })
  })
  await page.goto('/assistant?view=review')
  await page.getByRole('button', { name: 'Correct' }).click()
  const name = page.getByLabel('Name')
  await name.fill('Weights')
  // Chromium may skip the cancelable event for an Escape without fresh interaction.
  for (let press = 0; press < 5; press++) {
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog', { name: press % 2 ? 'Correct activity' : 'Discard correction?' })).toBeVisible()
  }
  await page.getByRole('button', { name: 'Keep editing' }).click()
  await expect(name).toHaveValue('Weights')

  await page.getByRole('button', { name: 'Save correction' }).click()
  await expect(name).toBeDisabled()
  await page.getByRole('button', { name: 'Retry save' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(sent).toHaveLength(2)
  expect(sent[1]).toBe(sent[0])
})
