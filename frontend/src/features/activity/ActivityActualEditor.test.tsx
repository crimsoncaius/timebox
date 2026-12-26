import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ActualBlock, DayRead, TaskType } from '../../lib/api'
import { ActivityActualEditor } from './ActivityActualEditor'

const taskTypes: TaskType[] = [
  { id: 1, name: 'alpha', created_at: '', updated_at: '' },
  { id: 3, name: 'unspecified', created_at: '', updated_at: '' },
]

const day: DayRead = {
  id: 1,
  date: '2026-06-01',
  created_at: '',
  updated_at: '',
  time_blocks: [],
  actual_blocks: [],
  meta: { timezone: 'UTC', today: '2026-06-01', server_now_iso: '2026-06-01T12:00:00Z' },
}

function makeActual(overrides: Partial<ActualBlock> = {}): ActualBlock {
  return {
    id: 10,
    lane: 'actual',
    task_type_id: 1,
    task_type: taskTypes[0]!,
    task_id: null,
    name: null,
    note: null,
    start_at: '2026-06-01T08:00:00Z',
    end_at: '2026-06-01T08:30:00Z',
    created_at: '',
    updated_at: '',
    ...overrides,
  } as ActualBlock
}

const noopCreate = vi.fn(async () => taskTypes[0]!)

const props = {
  day,
  taskTypes,
  onClose: vi.fn(),
  onDelete: vi.fn(async () => {}),
  onCreateTaskTypePath: noopCreate,
}

describe('ActivityActualEditor', () => {
  it('never saves an untouched or reverted draft, including exact times and whitespace', () => {
    const actual = makeActual({ name: 'Walk', note: '  Keep this spacing  ', end_at: '2026-06-01T08:30:39.123456Z' })
    const onSave = vi.fn()
    const onDirtyChange = vi.fn()
    const view = (row: ActualBlock) => <ActivityActualEditor actual={row} draft={null} onSave={onSave} onDirtyChange={onDirtyChange} {...props} />
    const { rerender } = render(view(actual))
    const save = screen.getByRole('button', { name: 'Save changes' })
    expect(save).toBeDisabled()
    fireEvent.submit(screen.getByRole('form'))
    fireEvent.change(screen.getByLabelText('End time'), { target: { value: '09:15' } })
    expect(save).toBeEnabled()
    fireEvent.change(screen.getByLabelText('End time'), { target: { value: '08:30' } })
    fireEvent.change(screen.getByLabelText('Block Name (optional)'), { target: { value: 'Walk  ' } })
    expect(save).toBeDisabled()
    expect(onDirtyChange).toHaveBeenLastCalledWith(false)
    fireEvent.submit(screen.getByRole('form'))
    rerender(view({ ...actual, name: 'Run', end_at: '2026-06-01T08:45:00.000001Z' }))
    expect(screen.getByLabelText('End time')).toHaveValue('08:45')
    expect(screen.getByLabelText('Block Name (optional)')).toHaveValue('Run')
    expect(screen.getByLabelText('Note')).toHaveValue('  Keep this spacing  ')
    expect(onSave).not.toHaveBeenCalled()
  })

  it('follows every untouched field while editing a note, including a type created in another tab', async () => {
    const onSave = vi.fn()
    const actual = makeActual({ name: 'Walk', note: 'Route' })
    const view = (row: ActualBlock) => <ActivityActualEditor actual={row} draft={null} onSave={onSave} {...props} />
    const { rerender } = render(view(actual))
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: '' } })
    rerender(view({ ...actual, name: 'Hike', task_type_id: 4, task_type: { ...taskTypes[0], id: 4, name: 'Trail' },
      start_at: '2026-05-31T23:45:12.345678Z', end_at: '2026-06-01T09:15:16.765432Z' }))
    expect(screen.getByLabelText('Start date')).toHaveValue('2026-05-31')
    expect(screen.getByLabelText('Start time')).toHaveValue('23:45')
    expect(screen.getByLabelText('End time')).toHaveValue('09:15')
    expect(screen.getByLabelText('Block Name (optional)')).toHaveValue('Hike')
    expect(screen.getByRole('combobox', { name: 'Task Type' })).toHaveValue('Trail')
    expect(screen.getByLabelText('Note')).toHaveValue('')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ note: null })
  })

  it('requires fresh review after a second change to the same field and releases a converged draft', async () => {
    const onSave = vi.fn()
    const view = (note: string) => <ActivityActualEditor actual={makeActual({ note })} draft={null} onSave={onSave} {...props} />
    const { rerender } = render(view('First'))
    const note = screen.getByLabelText('Note')
    const save = screen.getByRole('button', { name: 'Save changes' })
    fireEvent.change(note, { target: { value: 'My draft' } })
    rerender(view('Second'))
    expect(note).toHaveValue('My draft')
    expect(screen.getByRole('alert')).toHaveTextContent('Second')
    fireEvent.submit(screen.getByRole('form'))
    expect(onSave).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Keep my edits' }))
    expect(save).toBeEnabled()
    rerender(view('Third'))
    expect(screen.getByRole('alert')).toHaveTextContent('Third')
    expect(save).toBeDisabled()
    rerender(view('My draft'))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(save).toBeDisabled()
    rerender(view('Fourth'))
    expect(note).toHaveValue('Fourth')
    expect(onSave).not.toHaveBeenCalled()
  })

  it('preserves an unsaved note when recording help opens and closes without saving', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async () => {})
    render(<ActivityActualEditor actual={makeActual()} draft={null} onSave={onSave} {...props} />)
    await user.type(screen.getByLabelText('Note'), 'Keep this draft')
    expect(screen.queryByText('Recording time does not change Task Completion.')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Help: Recording time' }))
    expect(screen.getByRole('dialog', { name: 'Recording time' })).toBeInTheDocument()
    fireEvent(screen.getByRole('dialog', { name: 'Recording time' }), new Event('cancel', { cancelable: true }))
    expect(screen.getByLabelText('Note')).toHaveValue('Keep this draft')
    expect(onSave).not.toHaveBeenCalled()
  })

  it('creates a named standalone Actual Block from a draft without choosing a Task Type', async () => {
    const user = userEvent.setup()
    const onCreate = vi.fn(async () => {})
    render(
      <ActivityActualEditor
        draft={{ lane: 'actual', start_minute: 480, end_minute: 510 }}
        onSave={vi.fn(async () => {})}
        onCreate={onCreate}
        {...props}
      />,
    )

    await user.type(screen.getByLabelText('Block Name (optional)'), '  Walk   home  ')
    await user.type(screen.getByLabelText('Note'), 'Took the river path')
    await user.click(screen.getByRole('button', { name: 'Create block' }))

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Walk   home', note: 'Took the river path' }),
    ))
  })

  it('retains a prefilled gap’s exact boundaries when creating an Actual Block', async () => {
    const user = userEvent.setup()
    const onCreate = vi.fn(async () => {})
    const start = '2026-06-01T08:00:12.123456Z'
    const end = '2026-06-01T08:30:34.654321Z'
    render(<ActivityActualEditor draft={{ lane: 'actual', start_minute: 480, end_minute: 510, start_at: start, end_at: end }} onCreate={onCreate} {...props} />)
    expect(screen.getByLabelText('Start time')).toHaveValue('08:00')
    expect(screen.getByLabelText('End time')).toHaveValue('08:30')
    await user.click(screen.getByRole('button', { name: 'Create block' }))
    expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({ start_at: start, end_at: end }))
  })

  it('replaces only the typed time whose draft edge was dragged', () => {
    const view = (start_minute: number, end_minute: number, timezone = 'UTC') => <ActivityActualEditor
      {...props} day={{ ...day, meta: { ...day.meta, timezone } }} draft={{ lane: 'actual', start_minute, end_minute }} />
    const { rerender } = render(view(600, 630))
    const start = screen.getByLabelText('Start time')
    const end = screen.getByLabelText('End time')
    fireEvent.change(start, { target: { value: '10:05' } })
    fireEvent.change(end, { target: { value: '10:45' } })
    rerender(view(600, 630, 'Asia/Singapore'))
    expect(start).toHaveValue('10:05')
    expect(end).toHaveValue('10:45')
    rerender(view(600, 660, 'Asia/Singapore'))
    expect(start).toHaveValue('10:05')
    expect(end).toHaveValue('11:00')
    rerender(view(615, 675, 'Asia/Singapore'))
    expect(start).toHaveValue('10:15')
    expect(end).toHaveValue('11:15')
  })

  it('saves a Block Name and keeps the existing Note', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async () => {})
    const actual = makeActual({ note: 'Keep me' })
    render(
      <ActivityActualEditor
        actual={actual}
        draft={null}
        onSave={onSave}
        {...props}
      />,
    )

    expect(screen.getByLabelText('Note')).toHaveValue('Keep me')
    await user.type(screen.getByLabelText('Block Name (optional)'), '  Evening walk  ')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ name: 'Evening walk' }))
    expect(screen.getByLabelText('Note')).toHaveValue('Keep me')
  })

  it('clears a Block Name back to null', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async () => {})
    render(
      <ActivityActualEditor
        actual={makeActual({ name: 'Evening walk' })}
        draft={null}
        onSave={onSave}
        {...props}
      />,
    )

    await user.clear(screen.getByLabelText('Block Name (optional)'))
    await user.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(
      expect.objectContaining({ name: null }),
    ))
  })

  it('shows the linked Task without letting the edit touch Task Completion', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async () => {})
    render(
      <ActivityActualEditor
        actual={makeActual({
          task_id: 42,
          task: { id: 42, title: 'Prepare launch', status: 'in_progress', task_type_id: 1 },
          name: 'Outline session',
          note: 'Keep me',
        } as Partial<ActualBlock>)}
        draft={null}
        onSave={onSave}
        {...props}
      />,
    )

    expect(screen.getByText(/Prepare launch/)).toBeVisible()
    await user.clear(screen.getByLabelText('Block Name (optional)'))
    await user.type(screen.getByLabelText('Block Name (optional)'), 'Review session')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ name: 'Review session' }))
    expect(screen.getByLabelText('Note')).toHaveValue('Keep me')
    expect(screen.getByText(/Prepare launch/)).toBeVisible()
  })

  it('renders without a draft when the selected Actual is already gone', () => {
    render(
      <ActivityActualEditor draft={null} onSave={vi.fn(async () => {})} {...props} />,
    )
    expect(screen.getByRole('form', { name: 'Add Actual Block' })).toBeInTheDocument()
  })
})
