#!/usr/bin/env node
import { writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const { TIMEBOX_VERIFY_REPO: repo, TIMEBOX_VERIFY_URL: url, TIMEBOX_VERIFY_EVIDENCE: evidence } = process.env
if (!repo || !url || !evidence) throw new Error('Run this journey with with-timebox')

const require = createRequire(join(repo, 'frontend/package.json'))
const { chromium, expect } = require('@playwright/test')
const browser = await chromium.launch()
const context = await browser.newContext({ baseURL: url, viewport: { width: 1440, height: 900 } })
await context.tracing.start({ screenshots: true, snapshots: true, sources: true })

try {
  const page = await context.newPage()
  const projectName = 'Verification project'
  const taskTitle = 'Review the weekly plan'
  await page.goto('/')
  await page.getByRole('link', { name: 'Battle Plan', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'All Tasks', exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'New project' }).click()
  const projectEditor = page.getByRole('dialog', { name: 'New project' })
  await projectEditor.getByLabel('Name').fill(projectName)
  await projectEditor.getByRole('button', { name: 'Save project' }).click()
  const project = page.getByRole('button', { name: projectName, exact: true })
  await project.click()

  const open = page.getByRole('region', { name: 'To Do tasks' })
  await open.getByRole('button', { name: 'Add To Do task' }).click()
  const composer = open.getByRole('form', { name: 'New task' })
  await composer.getByLabel('Task title').fill(taskTitle)
  await page.screenshot({ path: join(evidence, 'task-before-save.png') })
  await composer.getByRole('button', { name: 'Add task', exact: true }).click()
  await expect(open.getByText(taskTitle, { exact: true })).toBeVisible()

  await page.reload()
  await project.click()
  const task = open.locator('article[data-task-id]').filter({ has: page.getByRole('heading', { name: taskTitle, exact: true }) })
  await expect(task).toBeVisible()
  const taskId = await task.getAttribute('data-task-id')
  await page.screenshot({ path: join(evidence, 'task-after-reload.png') })
  await writeFile(join(evidence, 'battle-plan.aria.txt'), await page.locator('main').ariaSnapshot())

  const projects = await context.request.get('/api/projects')
  const storedTaskResponse = await context.request.get(`/api/tasks/${taskId}`)
  await expect(projects).toBeOK()
  await expect(storedTaskResponse).toBeOK()
  const storedProject = (await projects.json()).find(row => row.name === projectName)
  expect(storedProject).toBeDefined()
  const storedTask = await storedTaskResponse.json()
  expect(storedTask).toMatchObject({ title: taskTitle, project_id: storedProject.id, status: 'open' })
  await writeFile(join(evidence, 'stored-task.json'), JSON.stringify({ project: storedProject, task: storedTask }, null, 2) + '\n')
  console.log('PASS: Battle Plan project task persisted after reload and its project and status match the API.')
} finally {
  try {
    await context.tracing.stop({ path: join(evidence, 'battle-plan-trace.zip') })
  } finally {
    await browser.close()
  }
}
