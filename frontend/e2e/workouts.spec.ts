import { expect, test, type Page } from '@playwright/test'

const workoutPath = '/api/activity/workouts'

async function startPush(page: Page) {
  await page.getByRole('button', { name: 'Start workout', exact: true }).click()
  const start = page.getByRole('dialog', { name: 'Start workout' })
  await start.getByRole('button', { name: 'Push', exact: true }).click()
  await start.getByRole('button', { name: 'Start workout', exact: true }).click()
  if (await start.getByRole('button', { name: 'Switch and start workout' }).isVisible()) {
    await start.getByRole('button', { name: 'Switch and start workout' }).click()
  }
  await expect(page.getByRole('heading', { name: 'Push', exact: true })).toBeVisible()
}

async function finish(page: Page) {
  await page.getByRole('button', { name: 'Finish workout', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Workout summary' })).toBeVisible()
  await page.getByRole('dialog', { name: 'Workout summary' }).getByRole('button', { name: 'Save workout details' }).click()
  await expect(page.getByRole('dialog', { name: 'Workout summary' })).toHaveCount(0)
  await expect.poll(async () => (await (await page.request.get(workoutPath)).json()).current).toBeNull()
}

test('Workouts keeps training sets across reloads, syncs offline changes, and updates comparisons after external edits', async ({ page }) => {
  test.skip(!process.env.WORKOUTS_REVIEW_URL, 'Requires an isolated synthetic planner')
  await page.goto(new URL('/settings#settings-plugins', process.env.WORKOUTS_REVIEW_URL!).href)
  const plugins = page.getByRole('region', { name: 'Plugins' })
  await plugins.getByRole('button', { name: 'Enable', exact: true }).click()
  await page.getByRole('dialog', { name: 'Enable Workouts' }).getByRole('button', { name: 'Enable Workouts' }).click()
  await page.getByRole('link', { name: 'Workouts', exact: true }).click()
  await startPush(page)
  await page.getByRole('button', { name: 'Add exercise', exact: true }).click()
  const add = page.getByRole('dialog', { name: 'Add exercises' })
  await add.getByRole('searchbox', { name: 'Search exercises' }).fill('flat bench')
  await add.getByRole('checkbox', { name: /Barbell bench press/ }).check()
  await add.getByRole('searchbox', { name: 'Search exercises' }).fill('db press')
  await add.getByRole('checkbox', { name: /Dumbbell shoulder press/ }).check()
  await add.getByRole('button', { name: 'Add 2 exercises' }).click()

  const bench = page.getByRole('article', { name: 'Barbell bench press' })
  const press = page.getByRole('article', { name: 'Dumbbell shoulder press' })
  const draftBench = bench.getByRole('form', { name: 'Next set for Barbell bench press' })
  const draftPress = press.getByRole('form', { name: 'Next set for Dumbbell shoulder press' })
  async function log(draft: typeof draftBench, weight: string, reps: string, label = 'Weight') {
    await draft.getByRole('spinbutton', { name: label, exact: true }).fill(weight)
    await draft.getByRole('spinbutton', { name: 'Reps', exact: true }).fill(reps)
    await draft.getByRole('button', { name: 'Confirm set', exact: true }).click()
  }
  await log(draftBench, '70', '10')
  await log(draftPress, '20', '10', 'Weight per hand')
  await log(draftBench, '70', '9')
  await expect(bench.getByText('2 sets · 1330 kg volume')).toBeVisible()
  await expect(page.getByText('1730 kg', { exact: true })).toBeVisible()
  await expect.poll(async () => {
    const view = await (await page.request.get(workoutPath)).json()
    return Object.values(view.workouts).length
  }).toBe(1)
  await page.route('**/api/activity/workouts', route => route.abort())
  await log(draftBench, '70', '8')
  await log(draftPress, '20', '9', 'Weight per hand')
  await expect(page.getByText(/changes pending sync/)).toBeVisible()
  await page.reload()
  await expect(bench.getByRole('button', { name: 'Edit set 3' })).toBeVisible()
  await expect(press.getByRole('button', { name: 'Edit set 2' })).toBeVisible()
  await expect(draftBench.getByRole('spinbutton', { name: 'Reps', exact: true })).toHaveValue('8')
  await page.unroute('**/api/activity/workouts')
  await page.getByRole('button', { name: 'Retry sync' }).click()
  await expect(page.getByText(/pending sync/)).toHaveCount(0)
  await finish(page)

  await expect(draftBench).toHaveCount(0)
  await expect(bench.getByRole('button', { name: 'Add set' })).toBeVisible()
  await page.getByRole('button', { name: 'Repeat workout', exact: true }).click()
  await page.getByRole('dialog', { name: 'Start workout' }).getByRole('button', { name: 'Close' }).click()
  await page.getByRole('tab', { name: 'Overview' }).click()
  await page.getByRole('button', { name: /Repeat Push/ }).click()
  await page.getByRole('dialog', { name: 'Start workout' }).getByRole('button', { name: 'Start workout', exact: true }).click()
  await expect(draftBench.getByRole('spinbutton', { name: 'Weight', exact: true })).toHaveValue('70')
  await expect(draftBench.getByRole('spinbutton', { name: 'Reps', exact: true })).toHaveValue('10')
  await expect(bench.getByText(/Previous set 1 · 70 kg × 10 reps/)).toBeVisible()
  await draftBench.getByRole('button', { name: 'Confirm set', exact: true }).click()
  await draftBench.getByRole('button', { name: 'Increase reps' }).click()
  await expect(draftBench.getByRole('spinbutton', { name: 'Reps' })).toHaveValue('11')
  await bench.getByRole('button', { name: /Previous set 2/ }).click()
  await expect(draftBench.getByRole('spinbutton', { name: 'Reps' })).toHaveValue('9')
  await expect(bench.getByRole('button', { name: 'Edit set 2' })).toHaveCount(0)
  await bench.getByRole('button', { name: /Copy previous set 1/ }).click()
  await expect(draftBench.getByRole('spinbutton', { name: 'Reps' })).toHaveValue('10')
  await log(draftBench, '70', '10')
  await log(draftBench, '70', '9')
  await finish(page)

  await page.getByRole('button', { name: 'Compare workouts' }).click()
  const compare = page.getByRole('dialog', { name: 'Compare workouts' })
  const benchResult = compare.getByRole('heading', { name: 'Barbell bench press' }).locator('..')
  await expect(benchResult.getByRole('row', { name: /Reps 27 29 \+2/ })).toBeVisible()
  await expect(benchResult.getByRole('row', { name: /Volume 1890 kg 2030 kg \+140 kg/ })).toBeVisible()

  const view = await (await page.request.get(workoutPath)).json()
  const earlier = Object.values(view.workouts as Record<string, {
    id: string; start: string; exercises: { id: string; sets: { id: string; completed: string; reps: number }[] }[]
  }>).sort((a, b) => Date.parse(a.start) - Date.parse(b.start))[0]
  const previous = earlier.exercises.find(item => item.id === 'bench')!.sets[1]
  const { id, completed, ...replacement } = previous
  expect(completed).toBeTruthy()
  const correction = await page.request.post(workoutPath, { data: {
    action: 'edit', operation_id: crypto.randomUUID(), revision: view.revision, workout: earlier.id,
    exercise: 'bench', set_id: id, expected_set: previous, sets: [{ ...replacement, reps: 10 }],
  } })
  expect(correction.ok(), await correction.text()).toBeTruthy()
  await expect(benchResult.getByRole('row', { name: /Reps 28 29 \+1/ })).toBeVisible()
  await expect(benchResult.getByRole('row', { name: /Volume 1960 kg 2030 kg \+70 kg/ })).toBeVisible()
  await compare.getByRole('button', { name: 'Close', exact: true }).click()

  await page.getByRole('tab', { name: 'Overview' }).click()
  await expect(page.getByRole('button', { name: /Barbell bench press.*2030 kg/ })).toBeVisible()
  await page.getByRole('tab', { name: 'History' }).click()
  const calendar = page.getByRole('region', { name: 'Workout calendar' })
  await calendar.getByRole('button', { name: /[1-9] workouts?/ }).last().click()
  await page.getByRole('button', { name: /Push.*sets/ }).first().click()
  await page.getByRole('button', { name: 'Back to workouts' }).click()
  await expect(calendar.getByRole('button', { pressed: true })).toHaveCount(1)
  await page.getByRole('button', { name: 'Show all', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'All workouts (2)' })).toBeVisible()

  await page.getByRole('tab', { name: 'Exercises' }).click()
  await page.getByRole('button', { name: 'Frequent' }).click()
  const library = page.getByRole('region', { name: 'Exercise library' })
  await expect(library.getByRole('button', { name: /Dumbbell shoulder press.*1 session/ })).toBeVisible()
  await library.getByRole('button', { name: /Barbell bench press.*2 sessions/ }).click()
  await page.getByRole('button', { name: 'Volume', exact: true }).click()
  await expect(page.getByText('+70 kg vs previous')).toBeVisible()
  const chart = page.getByRole('group', { name: 'Volume by workout' })
  await expect(chart.getByRole('button', { pressed: true })).toHaveAccessibleName(/2030 kg/)
  await chart.getByRole('button', { pressed: true }).press('ArrowLeft')
  await expect(chart.getByRole('button', { pressed: true })).toHaveAccessibleName(/1960 kg/)
  await expect(page.getByText('+70 kg vs previous')).toHaveCount(0)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: 'Back to exercises' }).click()
  await expect(library.getByRole('button', { name: 'Frequent', pressed: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
