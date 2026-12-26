import { expect, test } from '@playwright/test'

for (const committed of [true, false]) {
  test(`retry after timeout ${committed ? 'after' : 'before'} recurring creation saves one series`, async ({ page, request }) => {
    const title = 'Evening review ' + Date.now()
    const url = '/api/recurring-templates'
    const saved = async () => (await (await request.get(url)).json()).filter((row: { title: string }) => row.title === title)
    await page.goto('/battle-plan?view=recurring')
    await page.getByRole('button', { name: 'New recurring task' }).click()
    const form = page.getByRole('dialog', { name: 'New recurring task' })
    await form.getByLabel('Title', { exact: true }).fill(title)
    await page.route('**/api/recurring-templates', async route => {
      if (committed) expect((await route.fetch()).status()).toBe(201)
      await route.fulfill({ status: 504, json: { detail: 'Gateway timeout' } })
    }, { times: 1 })
    const submit = form.getByRole('button', { name: 'Create recurrence' })
    await submit.click()
    await expect(form.getByText('Gateway timeout')).toBeVisible()
    const original = await saved()
    expect(original).toHaveLength(committed ? 1 : 0)
    await submit.click()
    await expect(form).toBeHidden()
    const rows = await saved()
    expect(rows).toHaveLength(1)
    if (committed) expect(rows[0].id).toBe(original[0].id)
  })
}
