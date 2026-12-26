import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { api, type DayRead, type TaskType, type TimeBlock } from '../lib/api'
import { TimeBlockInspectorContent } from './TimeBlockInspectorContent'

const taskTypes: TaskType[] = [
  { id: 1, name: 'work', created_at: '', updated_at: '' },
  { id: 2, name: 'break', created_at: '', updated_at: '' },
]

async function noopCreate(path: string): Promise<TaskType> {
  return { id: 99, name: path, created_at: '', updated_at: '' }
}

function makeBlock(overrides: Partial<TimeBlock> = {}): TimeBlock {
  return {
    id: 10,
    lane: 'planned',
    task_type_id: 1,
    task_type: taskTypes[0]!,
    note: null,
    start_minute: 510,
    end_minute: 600,
    created_at: '',
    updated_at: '',
    ...overrides,
  }
}

const emptyDay: DayRead = {
  id: 1,
  date: '2026-06-01',
  created_at: '',
  updated_at: '',
  time_blocks: [],
  actual_blocks: [],
  meta: { timezone: 'UTC', today: '2026-06-01', server_now_iso: '2026-06-01T12:00:00Z' },
}

describe('TimeBlockInspectorContent', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('keeps a failed autosave available for explicit retry and prevents closing while saving', async () => {
    let reject!: (error: Error) => void
    const save = vi.fn().mockImplementationOnce(() => new Promise<void>((_, fail) => { reject = fail })).mockResolvedValue(undefined)
    const busy = vi.fn()
    render(<TimeBlockInspectorContent variant="rail" block={makeBlock()} draft={null} day={emptyDay} taskTypes={taskTypes}
      onClose={vi.fn()} onSave={save} onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} onBusyChange={busy} />)
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'Keep this supporting note' } })
    fireEvent.blur(screen.getByLabelText('Note'))
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled()
    expect(busy).toHaveBeenLastCalledWith(true)
    await act(async () => reject(new Error('Connection lost')))
    expect(screen.getByRole('alert')).toHaveTextContent('Connection lost')
    expect(screen.getByLabelText('Note')).toHaveValue('Keep this supporting note')
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Retry save' })))
    expect(save).toHaveBeenLastCalledWith({ note: 'Keep this supporting note' })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('keeps Retry and blocks recording after another field changes', async () => {
    const save = vi.fn().mockRejectedValueOnce(new Error('Connection lost')).mockResolvedValue(undefined)
    render(<TimeBlockInspectorContent variant="rail" block={makeBlock({ name: 'Old', note: 'Previous' })}
      draft={null} day={emptyDay} taskTypes={taskTypes} onRecordActualAsPlanned={vi.fn()}
      onClose={vi.fn()} onSave={save} onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} />)
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'New note' } })
    fireEvent.blur(screen.getByLabelText('Note'))
    await screen.findByRole('alert')
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'New name' } })
    await act(async () => fireEvent.blur(screen.getByLabelText('Name')))
    const record = screen.getByRole('button', { name: 'Record Actual as planned' })
    expect(record).toBeDisabled()
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Retry save' })))
    expect(save).toHaveBeenLastCalledWith({ name: 'New name', note: 'New note' })
    expect(record).toBeEnabled()
  })

  it('shows the draft duration before blur and hides it for incomplete or invalid times', () => {
    render(<TimeBlockInspectorContent variant="sheet" block={makeBlock({ duration_minutes: 90 })}
      draft={null} day={emptyDay} taskTypes={taskTypes} onClose={vi.fn()} onSave={vi.fn()}
      onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} />)
    const start = screen.getByLabelText('Start')
    fireEvent.change(start, { target: { value: '09:30' } })
    expect(screen.getByText('30m')).toBeVisible()
    for (const value of ['09:', '11:00']) {
      fireEvent.change(start, { target: { value } })
      expect(screen.queryByText(/^[0-9]+(h )?([0-9]+)?m$/)).not.toBeInTheDocument()
    }
    fireEvent.change(start, { target: { value: '09:15' } })
    expect(screen.getByText('45m')).toBeVisible()
  })

  it('shows one editable range in whole minutes', () => {
    render(
      <MemoryRouter>
      <TimeBlockInspectorContent variant="sheet"
        block={makeBlock({ start_at: '2026-06-01T08:30:42Z', end_at: '2026-06-01T10:00:42Z' })}
        draft={null}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={vi.fn()}
        onDelete={vi.fn()}
        onCreateTaskTypePath={noopCreate}
      />
      </MemoryRouter>,
    )
    expect(screen.getByLabelText('Start')).toHaveValue('08:30')
    expect(screen.getByLabelText('End')).toHaveValue('10:00')
    expect(screen.getByText('1h 30m')).toBeInTheDocument()
    expect(screen.queryByText(/:42/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save times' })).not.toBeInTheDocument()
  })

  it.each([
    { date: '2026-05-31', start_minute: 1350, end_minute: 1440, start: '21:30', end: '23:00', duration: '1h 30m' },
    { date: '2026-06-01', start_minute: 0, end_minute: 45, start: '02:00', end: '02:45', duration: '45m' },
  ])('edits the full overnight plan from $date and saves the two typed times on that date', async ({
    date, start_minute, end_minute, start, end, duration,
  }) => {
    const block = makeBlock({ start_minute, end_minute, duration_minutes: 135,
      start_at: '2026-05-31T22:30:00Z', end_at: '2026-06-01T00:45:00Z' })
    const onSave = vi.fn().mockResolvedValue(undefined)
    render(<TimeBlockInspectorContent variant="rail" block={block} draft={null} day={{ ...emptyDay, date }}
      taskTypes={taskTypes} onClose={vi.fn()} onSave={onSave} onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} />)
    const left = screen.getByLabelText('Start')
    const right = screen.getByLabelText('End')
    expect(left).toHaveValue('22:30')
    expect(right).toHaveValue('00:45')
    expect(left).toHaveAccessibleDescription('2026-05-31')
    expect(right).toHaveAccessibleDescription('2026-06-01')
    expect(screen.getByText('2h 15m')).toBeVisible()
    fireEvent.change(left, { target: { value: start } })
    fireEvent.blur(left, { relatedTarget: right })
    fireEvent.change(right, { target: { value: end } })
    expect(onSave).not.toHaveBeenCalled()
    expect(left).toHaveAccessibleDescription(date)
    expect(right).toHaveAccessibleDescription(date)
    expect(screen.getByText(duration)).toBeVisible()
    await act(async () => fireEvent.keyDown(right, { key: 'Enter' }))
    expect(onSave).toHaveBeenCalledExactlyOnceWith({
      start_at: `${date}T${start}:00.000Z`, end_at: `${date}T${end}:00.000Z`,
    })
  })

  it('preserves an overnight shift and its exact Undo in the reporting time zone', async () => {
    const day = { ...emptyDay, meta: { ...emptyDay.meta, timezone: 'Asia/Singapore' } }
    const original = makeBlock({ start_minute: 0, end_minute: 45, duration_minutes: 135,
      start_at: '2026-05-31T14:30:12.123456Z', end_at: '2026-05-31T16:45:12.123456Z' })
    const shifted = { start_at: '2026-05-31T15:00:12.123456Z', end_at: '2026-05-31T17:15:12.123456Z' }
    const edited = { ...original, ...shifted, end_minute: 75 }
    const onSave = vi.fn().mockRejectedValueOnce(new Error('Block overlaps another block')).mockResolvedValue(undefined)
    const props = { variant: 'rail' as const, draft: null, day, taskTypes, onClose: vi.fn(), onSave,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const view = render(<TimeBlockInspectorContent block={original} {...props} />)
    const start = screen.getByLabelText('Start')
    const end = screen.getByLabelText('End')
    fireEvent.change(start, { target: { value: '23:00' } })
    fireEvent.change(end, { target: { value: '01:15' } })
    expect(start).toHaveAccessibleDescription('2026-05-31')
    expect(end).toHaveAccessibleDescription('2026-06-01')
    fireEvent.blur(end)
    expect(await screen.findByRole('alert')).toHaveTextContent('overlaps')
    expect(onSave).toHaveBeenCalledExactlyOnceWith(shifted)
    expect(start).toHaveValue('23:00')
    expect(end).toHaveValue('01:15')
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Retry times' })))
    expect(onSave).toHaveBeenNthCalledWith(2, shifted)
    view.rerender(<TimeBlockInspectorContent block={edited} {...props} />)
    vi.spyOn(api, 'getDay').mockResolvedValue({ ...day, time_blocks: [edited] })
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Undo' })))
    expect(onSave).toHaveBeenNthCalledWith(3, { start_at: original.start_at, end_at: original.end_at })
  })

  it('requires confirmation to move the untouched clock to a different date', async () => {
    const block = makeBlock({ start_minute: 0, end_minute: 45, duration_minutes: 135,
      start_at: '2026-05-31T22:30:00Z', end_at: '2026-06-01T00:45:00Z' })
    const onSave = vi.fn().mockResolvedValue(undefined)
    render(<TimeBlockInspectorContent variant="rail" block={block} draft={null} day={emptyDay}
      taskTypes={taskTypes} onClose={vi.fn()} onSave={onSave} onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} />)
    const end = screen.getByLabelText('End')
    fireEvent.change(end, { target: { value: '22:30' } })
    fireEvent.keyDown(end, { key: 'Enter' })
    expect(screen.getByRole('alert')).toHaveTextContent('two different times')
    fireEvent.change(end, { target: { value: '23:30' } })
    fireEvent.keyDown(end, { key: 'Enter' })
    fireEvent.blur(end)
    expect(onSave).not.toHaveBeenCalled()
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Move Start to 2026-06-01 and save' })))
    expect(onSave).toHaveBeenCalledExactlyOnceWith({
      start_at: '2026-06-01T22:30:00.000Z', end_at: '2026-06-01T23:30:00.000Z',
    })
  })

  it.each([
    ['2026-03-08', '2026-03-08T03:30:00Z', '2026-03-08T05:45:00Z', '02:30', 'does not exist'],
    ['2026-11-01', '2026-11-01T02:30:00Z', '2026-11-01T04:45:00Z', '01:30', 'occurs twice'],
  ])('refuses to guess an overnight end during a clock change on %s', (date, start_at, end_at, value, message) => {
    const day = { ...emptyDay, date, meta: { ...emptyDay.meta, timezone: 'America/New_York' } }
    const block = makeBlock({ start_minute: 0, end_minute: 45, start_at, end_at })
    const onSave = vi.fn()
    render(<TimeBlockInspectorContent variant="rail" block={block} draft={null} day={day}
      taskTypes={taskTypes} onClose={vi.fn()} onSave={onSave} onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} />)
    const end = screen.getByLabelText('End')
    fireEvent.change(end, { target: { value } })
    fireEvent.blur(end)
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent(message)
    expect(end).toHaveValue(value)
  })

  it('saves on Enter once, keeps the pending edit through a layout change, and undoes the saved range', async () => {
    const original = makeBlock()
    const edited = makeBlock({ end_minute: 601 })
    const getDay = vi.spyOn(api, 'getDay').mockResolvedValue({ ...emptyDay, time_blocks: [edited] })
    let finish!: () => void
    const onSave = vi.fn().mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve }))
      .mockResolvedValue(undefined)
    const onBusyChange = vi.fn()
    const onDirtyChange = vi.fn()
    const props = { draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave, onBusyChange, onDirtyChange,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const view = render(<TimeBlockInspectorContent block={original} variant="rail" {...props} />)
    const end = screen.getByLabelText('End')
    fireEvent.change(end, { target: { value: '10:01' } })
    expect(onDirtyChange).toHaveBeenLastCalledWith(true)
    fireEvent.keyDown(end, { key: 'Enter' })
    fireEvent.blur(end)
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ end_minute: 601 })
    expect(onBusyChange).toHaveBeenLastCalledWith(true)
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled()

    view.rerender(<TimeBlockInspectorContent block={edited} variant="sheet" {...props} />)
    expect(screen.getByLabelText('End')).toBe(end)
    expect(end).toHaveValue('10:01')
    await act(async () => finish())
    expect(onBusyChange).toHaveBeenLastCalledWith(false)
    expect(onDirtyChange).toHaveBeenLastCalledWith(false)
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Undo' })))
    expect(getDay).toHaveBeenCalledWith(emptyDay.date)
    expect(onSave).toHaveBeenNthCalledWith(2, { end_minute: 600 })
    view.rerender(<TimeBlockInspectorContent block={original} variant="sheet" {...props} />)
    expect(end).toHaveValue('10:00')
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
  })

  it('keeps an invalid range for correction, then saves a one-minute interval on blur with retry', async () => {
    const onSave = vi.fn().mockRejectedValueOnce(new Error('Block overlaps another block')).mockResolvedValue(undefined)
    const props = { draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const view = render(<TimeBlockInspectorContent block={makeBlock()} variant="rail" {...props} />)
    const start = screen.getByLabelText('Start')
    const end = screen.getByLabelText('End')
    fireEvent.change(start, { target: { value: '09:59' } })
    fireEvent.blur(start, { relatedTarget: end })
    expect(onSave).not.toHaveBeenCalled()
    fireEvent.change(end, { target: { value: '09:58' } })
    fireEvent.blur(end)
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('end after the start')
    fireEvent.change(end, { target: { value: '10:00' } })
    fireEvent.blur(end)
    expect(await screen.findByRole('alert')).toHaveTextContent('overlaps')
    expect(screen.queryByText('Saved')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
    expect(start).toHaveValue('09:59')
    expect(end).toHaveValue('10:00')
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Retry times' })))
    expect(onSave).toHaveBeenCalledTimes(2)
    expect(onSave).toHaveBeenLastCalledWith({ start_minute: 599 })
    view.rerender(<TimeBlockInspectorContent block={makeBlock({ start_minute: 599 })} variant="rail" {...props} />)
    expect(screen.getByText('1m')).toBeInTheDocument()
  })

  it('preserves a time draft through a conflicting refresh and requires re-editing the latest range', () => {
    const onSave = vi.fn()
    const props = { variant: 'rail' as const, draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const view = render(<TimeBlockInspectorContent block={makeBlock()} {...props} />)
    const end = screen.getByLabelText('End')
    fireEvent.change(end, { target: { value: '10:05' } })
    view.rerender(<TimeBlockInspectorContent block={makeBlock({ start_minute: 525 })} {...props} />)
    fireEvent.keyDown(end, { key: 'Enter' })
    expect(onSave).not.toHaveBeenCalled()
    expect(end).toHaveValue('10:05')
    expect(screen.getByRole('alert')).toHaveTextContent('The saved times changed')
    fireEvent.click(screen.getByRole('button', { name: 'Use saved times' }))
    expect(screen.getByLabelText('Start')).toHaveValue('08:45')
    expect(end).toHaveValue('10:00')
  })

  it('keeps a partial Start through a Note refresh and sends only the completed edit', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined)
    const props = { variant: 'rail' as const, draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const original = makeBlock({ start_at: '2026-06-01T08:30:00Z', end_at: '2026-06-01T10:00:42.123456Z' })
    const view = render(<TimeBlockInspectorContent block={original} {...props} />)
    const start = screen.getByLabelText('Start')
    fireEvent.change(start, { target: { value: '08:' } })
    view.rerender(<TimeBlockInspectorContent block={{ ...original, note: 'Newer Note' }} {...props} />)
    fireEvent.keyDown(start, { key: 'Enter' })
    expect(start).toHaveValue('08:')
    expect(screen.getByLabelText('Note')).toHaveValue('Newer Note')
    expect(onSave).not.toHaveBeenCalled()
    fireEvent.change(start, { target: { value: '08:45' } })
    await act(async () => fireEvent.keyDown(start, { key: 'Enter' }))
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ start_minute: 525 })
  })

  it('checks the server before Undo and leaves a newer saved interval in place', async () => {
    const latest = makeBlock({ start_minute: 525, end_minute: 604 })
    vi.spyOn(api, 'getDay').mockResolvedValue({ ...emptyDay, time_blocks: [latest] })
    const onSave = vi.fn().mockResolvedValue(undefined)
    const props = { variant: 'rail' as const, draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const view = render(<TimeBlockInspectorContent block={makeBlock()} {...props} />)
    fireEvent.change(screen.getByLabelText('End'), { target: { value: '10:04' } })
    await act(async () => fireEvent.blur(screen.getByLabelText('End')))
    view.rerender(<TimeBlockInspectorContent block={makeBlock({ end_minute: 604 })} {...props} />)
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Undo' })))
    expect(screen.getByRole('alert')).toHaveTextContent('The saved times changed')
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ end_minute: 604 })
  })

  it('withholds Undo when the previous time cannot be restored by a minute patch', async () => {
    const original = makeBlock({ end_at: '2026-06-01T10:00:42Z', start_at: '2026-06-01T08:30:00Z' })
    const onSave = vi.fn().mockResolvedValue(undefined)
    const props = { variant: 'rail' as const, draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave,
      onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
    const view = render(<TimeBlockInspectorContent block={original} {...props} />)
    fireEvent.change(screen.getByLabelText('End'), { target: { value: '10:05' } })
    await act(async () => fireEvent.blur(screen.getByLabelText('End')))
    view.rerender(<TimeBlockInspectorContent block={{ ...original, end_at: '2026-06-01T10:05:00Z', end_minute: 605 }} {...props} />)
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ end_minute: 605 })
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
  })

  it('waits for a metadata write before starting a time write', async () => {
    let finish!: () => void
    const onSave = vi.fn().mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve }))
      .mockResolvedValue(undefined)
    render(<TimeBlockInspectorContent block={makeBlock()} variant="rail" draft={null} day={emptyDay} taskTypes={taskTypes}
      onClose={vi.fn()} onSave={onSave} onDelete={vi.fn()} onCreateTaskTypePath={noopCreate} />)
    const note = screen.getByLabelText('Note')
    fireEvent.change(note, { target: { value: 'Meeting follow-up' } })
    fireEvent.blur(note)
    const end = screen.getByLabelText('End')
    fireEvent.change(end, { target: { value: '10:15' } })
    fireEvent.blur(end)
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ note: 'Meeting follow-up' })
    await act(async () => finish())
    expect(onSave).toHaveBeenCalledTimes(2)
    expect(onSave).toHaveBeenLastCalledWith({ end_minute: 615 })
  })

  it('offers a primary Start tracking action and disables it for the running block', async () => {
    const onStartTracking = vi.fn().mockResolvedValue(undefined)
    const props = { block: makeBlock(), variant: 'rail' as const, draft: null, day: emptyDay, taskTypes, onClose: vi.fn(),
      onSave: vi.fn(), onDelete: vi.fn(), onCreateTaskTypePath: noopCreate, onStartTracking }
    const view = render(<TimeBlockInspectorContent {...props} />)
    const start = screen.getByRole('button', { name: 'Start tracking' })
    await act(async () => {
      fireEvent.click(start)
      fireEvent.click(start)
    })
    expect(onStartTracking).toHaveBeenCalledTimes(1)
    view.rerender(<TimeBlockInspectorContent {...props} tracking />)
    expect(screen.getByRole('button', { name: 'Tracking this block' })).toBeDisabled()
  })

  describe.each(['rail', 'sheet'] as const)('%s field synchronization', (variant) => {
    it.each(['name', 'note'] as const)('preserves a newer %s draft through late saves and unrelated refreshes', async (field) => {
      const original = makeBlock({ name: 'Original name', note: 'Previously saved note' })
      let finish!: () => void
      const onSave = vi.fn(() => new Promise<void>((resolve) => { finish = resolve }))
      const props = { variant, draft: null, day: emptyDay, taskTypes, onClose: vi.fn(), onSave,
        onDelete: vi.fn(), onCreateTaskTypePath: noopCreate }
      const view = render(<TimeBlockInspectorContent block={original} {...props} />)
      const input = screen.getByLabelText(field === 'name' ? 'Name' : 'Note')
      fireEvent.change(input, { target: { value: 'First edit' } })
      fireEvent.blur(input)
      expect(onSave).toHaveBeenCalledWith({ [field]: 'First edit' })
      fireEvent.focus(input)
      fireEvent.change(input, { target: { value: 'Newer draft still being typed' } })
      view.rerender(<TimeBlockInspectorContent block={{ ...original, [field]: 'First edit' }} {...props} />)
      await act(async () => { finish() })
      expect(input).toHaveValue('Newer draft still being typed')
      view.rerender(<TimeBlockInspectorContent block={{ ...original, task_type_id: 2, name: 'Other saved name' }} {...props} />)
      expect(input).toHaveValue('Newer draft still being typed')
      fireEvent.blur(input)
      expect(onSave).toHaveBeenLastCalledWith({ [field]: 'Newer draft still being typed' })
      await act(async () => { finish() })

      // A different block is a new selection, so the drafts must not carry over.
      // (Switching to the Actual lane now hands off to ActivityActualEditor.)
      view.rerender(<TimeBlockInspectorContent block={{ ...original, id: 11, name: 'Next name', note: 'Next note' }} {...props} />)
      expect(screen.getByLabelText('Name')).toHaveValue('Next name')
      expect(screen.getByLabelText('Note')).toHaveValue('Next note')
    })
  })

  it('auto-saves only task_type_id on task type change, not time fields', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn().mockResolvedValue(undefined)
    render(
      <TimeBlockInspectorContent variant="sheet"
        block={makeBlock({ note: 'old' })}
        draft={null}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={onSave}
        onDelete={vi.fn()}
        onCreateTaskTypePath={noopCreate}
      />,
    )
    await user.click(screen.getByLabelText('Task type'))
    await user.clear(screen.getByLabelText('Task type'))
    await user.click(screen.getByRole('option', { name: /^break$/i }))
    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith({ task_type_id: 2 })
    })
  })

  it('creates a missing task type path from the inspector and saves only task_type_id', async () => {
    const user = userEvent.setup()
    const onCreateTaskTypePath = vi.fn().mockResolvedValue({
      id: 7,
      name: 'coding/personal',
      created_at: '',
      updated_at: '',
    })
    const onSave = vi.fn().mockResolvedValue(undefined)
    render(
      <TimeBlockInspectorContent variant="sheet"
        block={makeBlock()}
        draft={null}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={onSave}
        onDelete={vi.fn()}
        onCreateTaskTypePath={onCreateTaskTypePath}
      />,
    )

    await user.clear(screen.getByLabelText('Task type'))
    await user.type(screen.getByLabelText('Task type'), 'coding/personal')
    await user.click(screen.getByRole('option', { name: /create "coding\/personal"/i }))

    expect(onCreateTaskTypePath).toHaveBeenCalledWith('coding/personal')
    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith({ task_type_id: 7 })
    })
  })

  it('does not let a second responsive inspector overwrite a task type selection', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn().mockResolvedValue(undefined)
    const sharedProps = {
      draft: null,
      day: emptyDay,
      taskTypes,
      onClose: vi.fn(),
      onSave,
      onDelete: vi.fn().mockResolvedValue(undefined),
      onCreateTaskTypePath: noopCreate,
    }
    const { rerender } = render(
      <MemoryRouter>
        <TimeBlockInspectorContent variant="rail" block={makeBlock()} {...sharedProps} />
        <TimeBlockInspectorContent variant="sheet" block={makeBlock()} {...sharedProps} />
      </MemoryRouter>,
    )

    const firstTaskType = screen.getAllByRole('combobox')[0]!
    await user.click(firstTaskType)
    await user.clear(firstTaskType)
    await user.click(screen.getByRole('option', { name: /^break$/i }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ task_type_id: 2 }))

    const updated = makeBlock({ task_type_id: 2, task_type: taskTypes[1]! })
    rerender(
      <MemoryRouter>
        <TimeBlockInspectorContent variant="rail" block={updated} {...sharedProps} />
        <TimeBlockInspectorContent variant="sheet" block={updated} {...sharedProps} />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getAllByRole('combobox')).toHaveLength(2))
    expect(onSave).toHaveBeenCalledTimes(1)
    expect(onSave).not.toHaveBeenCalledWith({ task_type_id: 1 })
  })

  it('draft mode creates the block when a task type is chosen (no Save button)', async () => {
    const user = userEvent.setup()
    const onCreateFromDraft = vi.fn().mockResolvedValue(undefined)
    const draft = { lane: 'planned' as const, start_minute: 480, end_minute: 510 }
    render(
      <TimeBlockInspectorContent variant="sheet"
        block={null}
        draft={draft}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={vi.fn()}
        onCreateFromDraft={onCreateFromDraft}
        onDelete={vi.fn()}
        onCreateTaskTypePath={noopCreate}
      />,
    )
    expect(screen.getByRole('heading', { name: 'New block' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
    expect(onCreateFromDraft).not.toHaveBeenCalled()
    await user.click(screen.getByLabelText('Task type'))
    await user.click(screen.getByRole('option', { name: /^break$/i }))
    await waitFor(() => {
      expect(onCreateFromDraft).toHaveBeenCalledWith({ task_type_id: 2, name: null, note: null })
    })
  })

  it('creates a named taskless Planned Block without choosing a Task Type', async () => {
    const user = userEvent.setup()
    const onCreateFromDraft = vi.fn().mockResolvedValue(undefined)
    render(
      <TimeBlockInspectorContent variant="sheet"
        block={null}
        draft={{ lane: 'planned', start_minute: 480, end_minute: 510 }}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={vi.fn()}
        onCreateFromDraft={onCreateFromDraft}
        onDelete={vi.fn()}
        onCreateTaskTypePath={noopCreate}
      />,
    )

    const name = screen.getByLabelText('Name')
    const taskType = screen.getByLabelText('Task type')
    expect(name.compareDocumentPosition(taskType) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await user.type(name, '  Dinner with Alex  ')
    await user.type(screen.getByLabelText('Note'), 'Bring invitation')
    await user.click(screen.getByRole('button', { name: 'Create block' }))

    expect(onCreateFromDraft).toHaveBeenCalledWith({
      name: 'Dinner with Alex',
      note: 'Bring invitation',
    })
  })

  // The Actual lane moved to ActivityActualEditor; see its own test file.
  it.each(['planned'] as const)(
    'edits and reloads a task-backed %s Block Name without changing its linked context',
    async (lane) => {
      const user = userEvent.setup()
      const onSave = vi.fn().mockResolvedValue(undefined)
      const linked = makeBlock({
        lane,
        task_id: 42,
        task: { id: 42, title: 'Prepare launch', status: 'in_progress', task_type_id: 1 },
        name: 'Outline session',
        note: 'Keep me',
        planned_block_id: null,
      })
      const props = {
        draft: null,
        day: emptyDay,
        taskTypes,
        onClose: vi.fn(),
        onSave,
        onDelete: vi.fn(),
        onCreateTaskTypePath: noopCreate,
      }
      const view = render(
        <MemoryRouter><TimeBlockInspectorContent variant="sheet" block={linked} {...props} /></MemoryRouter>,
      )

      expect(screen.getByText('Prepare launch')).toBeVisible()
      await user.clear(screen.getByLabelText('Name'))
      await user.type(screen.getByLabelText('Name'), '  Review session  ')
      await user.tab()
      await waitFor(() => expect(onSave).toHaveBeenCalledWith({ name: 'Review session' }))
      expect(onSave).not.toHaveBeenCalledWith(expect.objectContaining({ task_type_id: expect.anything() }))

      view.rerender(
        <MemoryRouter><TimeBlockInspectorContent variant="sheet" block={{ ...linked, name: 'Review session' }} {...props} /></MemoryRouter>,
      )
      expect(screen.getByLabelText('Name')).toHaveValue('Review session')
      expect(screen.getByLabelText('Note')).toHaveValue('Keep me')
      expect(screen.getByText('Prepare launch')).toBeVisible()
    },
  )

  it('draft mode hides Delete and Complete', () => {
    render(
      <TimeBlockInspectorContent variant="sheet"
        block={null}
        draft={{ lane: 'planned', start_minute: 480, end_minute: 510 }}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={vi.fn()}
        onCreateFromDraft={vi.fn()}
        onDelete={vi.fn()}
        onRecordActualAsPlanned={vi.fn()}
        onCreateTaskTypePath={noopCreate}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Complete' })).not.toBeInTheDocument()
  })

  it('offers definitive Actual actions without completion bookkeeping', async () => {
    const user = userEvent.setup()
    const onRecordActualAsPlanned = vi.fn().mockResolvedValue(undefined)
    const planned = makeBlock({
      task_id: 42,
      task: { id: 42, title: 'Linked task', status: 'in_progress', task_type_id: 1 },
    })
    render(
      <MemoryRouter>
      <TimeBlockInspectorContent variant="sheet"
        block={planned}
        draft={null}
        day={{ ...emptyDay, time_blocks: [planned] }}
        taskTypes={taskTypes}
        onClose={vi.fn()}
        onSave={vi.fn()}
        onDelete={vi.fn()}
        onRecordActualAsPlanned={onRecordActualAsPlanned}
        onCreateTaskTypePath={noopCreate}
      />
      </MemoryRouter>,
    )

    expect(screen.queryByRole('button', { name: 'Start Work Mode' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Record Actual as planned' }))
    expect(onRecordActualAsPlanned).toHaveBeenCalled()
  })

  it('preserves the time block when permanent deletion is cancelled', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    const onDelete = vi.fn().mockResolvedValue(undefined)
    vi.spyOn(window, 'confirm').mockReturnValue(false)

    render(
      <TimeBlockInspectorContent variant="sheet"
        block={makeBlock()}
        draft={null}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={onClose}
        onSave={vi.fn()}
        onDelete={onDelete}
        onCreateTaskTypePath={noopCreate}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Delete' }))

    expect(window.confirm).toHaveBeenCalledWith(
      'Permanently delete this time block? This cannot be undone.',
    )
    expect(onDelete).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('permanently deletes and closes the time block after confirmation', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    const onDelete = vi.fn().mockResolvedValue(undefined)
    vi.spyOn(window, 'confirm').mockReturnValue(true)

    render(
      <TimeBlockInspectorContent variant="sheet"
        block={makeBlock()}
        draft={null}
        day={emptyDay}
        taskTypes={taskTypes}
        onClose={onClose}
        onSave={vi.fn()}
        onDelete={onDelete}
        onCreateTaskTypePath={noopCreate}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Delete' }))

    expect(window.confirm).toHaveBeenCalledWith(
      'Permanently delete this time block? This cannot be undone.',
    )
    await waitFor(() => expect(onDelete).toHaveBeenCalledTimes(1))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
