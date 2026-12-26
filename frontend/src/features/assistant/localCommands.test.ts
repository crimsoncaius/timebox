import { ApiHttpError } from '../../lib/api/client'
import { afterEach, expect, it, vi } from 'vitest'
import { capturedTime, confirmDiscard, editLocal, pendingLocal, reconcileLocal, stage } from './localCommands'

const anchor = {
  owner: 'local',
  timezone: 'UTC',
  cursor: 1,
  provider: 'fixture',
  server_time: new Date().toISOString(),
}
it('shows the reporting date when UTC is still on the previous day', () => {
  const label = capturedTime({
    version: 1,
    anchor: { ...anchor, timezone: 'Asia/Singapore' },
    captured_at: '2026-12-25T19:04:20Z',
  })
  expect(label).toMatch(/26.*Asia\/Singapore/)
  expect(label).not.toContain('25')
})

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('keeps the original journal timestamp when Quick Tracking goes offline', async () => {
  await reconcileLocal(anchor)
  const reference = '2026-12-25T19:04:20.123Z'
  stage({ run_id: 'quick', message: 'Track work' }, true, reference)?.wait(new TypeError())
  expect(pendingLocal()[0].capture).toMatchObject({ captured_at: reference, quick: true })
})

it('survives a restart, preserves identity across edits and waits for the original server', async () => {
  await reconcileLocal(anchor)
  const first = stage({ run_id: 'saved', message: 'Plan tomorrow' })
  expect(pendingLocal()).toEqual([])
  first?.wait(new TypeError())
  const [row] = pendingLocal()
  editLocal(row, 'Add task')
  expect(pendingLocal()[0].capture).toEqual(row.capture)
  const request = vi.fn().mockResolvedValue(new Response(JSON.stringify({ state: 'accepted' })))
  vi.stubGlobal('fetch', request)
  await reconcileLocal({ ...anchor, owner: 'bob' })
  expect(request).not.toHaveBeenCalled()
  await reconcileLocal(anchor)
  expect(JSON.parse(request.mock.calls[0][1].body).body).toEqual({ run_id: 'saved', message: 'Add task' })
  expect(pendingLocal()).toEqual([])
})

it('retains review decisions until an explicit edit, cancellation or sign-out', async () => {
  await reconcileLocal(anchor)
  stage({ run_id: 'a', message: 'Move today' })?.wait(new TypeError())
  const request = vi.fn().mockResolvedValue(new Response(JSON.stringify({ state: 'review', reason: 'Changed' })))
  vi.stubGlobal('fetch', request)
  await reconcileLocal(anchor)
  await reconcileLocal(anchor)
  expect(request).toHaveBeenCalledOnce()
  expect(pendingLocal()[0].reason).toBe('Changed')
  vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  expect(confirmDiscard('local')).toBe(false)
  expect(pendingLocal()).toHaveLength(1)
  expect(confirmDiscard('local')).toBe(true)
  expect(pendingLocal()).toHaveLength(0)
})

it('retains wrapped network failures and outages, and respects explicit rejections', () => {
  const attempt = (run_id: string, error: Error) => stage({ run_id, message: 'List my tasks' })?.wait(error)
  expect(attempt('one', new Error('Cannot reach Timebox.', { cause: new TypeError() }))).toBe(true)
  expect(attempt('two', new ApiHttpError(503, 'Service temporarily unavailable'))).toBe(true)
  expect(attempt('three', new ApiHttpError(409, 'Conversation changed'))).toBe(false)
  expect(pendingLocal().map((row) => row.body.run_id).sort()).toEqual(['one', 'two'])
})
