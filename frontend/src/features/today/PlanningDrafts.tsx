import { useEffect, useRef, useState } from 'react'
import { formatMinuteLabel24, formatTimeRangeGcal12, MINUTES_PER_DAY } from '../../lib/time'
import type { PlanningPlacement } from './planningSession'

const field = 'min-h-10 rounded-lg border border-outline-variant/40 bg-surface px-3 text-sm tabular-nums focus-visible:outline-2 focus-visible:outline-planned'
const primary = 'min-h-10 rounded-lg bg-accent px-3 text-sm font-medium text-on-accent disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark'

function shortDate(date: string) {
  return new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
}

function parseMinute(value: string) {
  const match = /^(\d{1,2}):([0-5]\d)$/.exec(value.trim())
  if (!match) return null
  const minute = Number(match[1]) * 60 + Number(match[2])
  return minute <= MINUTES_PER_DAY ? minute : null
}

export function PlanningTimeEntry({ title, onPlace }: { title: string; onPlace: (minute: number) => void }) {
  return <form className="mb-3 flex flex-wrap items-center gap-2 rounded-xl bg-surface-container-low px-4 py-2 text-sm dark:bg-dark-surface-container-low"
    onSubmit={event => {
      event.preventDefault()
      const minute = parseMinute(String(new FormData(event.currentTarget).get('time')))
      if (minute != null) onPlace(minute)
    }}>
    <p className="min-w-0 flex-1 basis-44"><strong>{title}</strong> is selected. Choose a time in the Planned lane or enter it here.</p>
    <input type="time" name="time" aria-label="Placement time" required className={field} />
    <button type="submit" className={primary}>Place task</button>
  </form>
}

export function PlanningDraftList({ placements, saving, onEdit }: {
  placements: readonly PlanningPlacement[]
  saving: boolean
  onEdit: (placement: PlanningPlacement) => void
}) {
  return <ul aria-label="Planning drafts" className="mb-3 max-h-40 overflow-auto divide-y divide-outline-variant/25 rounded-xl bg-surface-container-low px-3 dark:bg-dark-surface-container-low">
    {[...placements].sort((a, b) => a.date.localeCompare(b.date) || a.start_minute - b.start_minute).map(placement => (
      <li key={placement.task.id}>
        <button type="button" disabled={saving} onClick={() => onEdit(placement)}
          className="flex min-h-11 w-full flex-wrap items-center justify-between gap-x-3 px-2 py-2 text-left text-sm hover:bg-surface-container disabled:opacity-50 dark:hover:bg-dark-surface-container">
          <span className="min-w-0 break-words font-medium">{placement.task.title}</span>
          <span className="text-xs tabular-nums text-on-surface-variant"><time dateTime={placement.date}>{shortDate(placement.date)}</time> · {formatTimeRangeGcal12(placement.start_minute, placement.end_minute)}</span>
        </button>
      </li>
    ))}
  </ul>
}

export function PlanningDraftEditor({ placement, onClose, onApply, onRemove }: {
  placement: PlanningPlacement
  onClose: () => void
  onApply: (start: number, end: number) => string | null
  onRemove: () => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const [start, setStart] = useState(() => formatMinuteLabel24(placement.start_minute))
  const [end, setEnd] = useState(() => placement.end_minute === MINUTES_PER_DAY ? '24:00' : formatMinuteLabel24(placement.end_minute))
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const dialog = dialogRef.current
    const previous = document.activeElement
    dialog?.showModal()
    return () => {
      dialog?.close()
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [])

  return <dialog ref={dialogRef} onCancel={onClose} aria-labelledby="planning-draft-title"
    className="m-auto w-[calc(100%-2rem)] max-w-sm rounded-3xl bg-surface p-6 text-on-surface backdrop:bg-black/50 dark:bg-dark-surface dark:text-dark-on-surface">
    <form onSubmit={event => {
      event.preventDefault()
      const a = parseMinute(start), b = parseMinute(end)
      if (a == null || b == null || a >= b) {
        setError('Enter start and end in HH:mm format, with end after start.')
        return
      }
      const issue = onApply(a, b)
      if (issue) setError(issue)
      else onClose()
    }}>
      <h2 id="planning-draft-title" className="break-words font-headline text-2xl font-light">{placement.task.title}</h2>
      <p className="mt-1 text-sm text-on-surface-variant">Planning draft · <time dateTime={placement.date}>{shortDate(placement.date)}</time></p>
      <div className="mt-4 grid grid-cols-2 gap-3">
        <label className="min-w-0 text-sm">Start<input className={`${field} mt-1 w-full`} value={start} onChange={event => { setStart(event.target.value); setError(null) }} /></label>
        <label className="min-w-0 text-sm">End<input className={`${field} mt-1 w-full`} value={end} onChange={event => { setEnd(event.target.value); setError(null) }} /></label>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-error">{error}</p>}
      <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
        <button type="button" className="mr-auto min-h-10 rounded-lg px-2 text-sm underline" onClick={onRemove}>Remove draft</button>
        <button type="button" className="min-h-10 rounded-lg px-2 text-sm" onClick={onClose}>Cancel</button>
        <button type="submit" className={primary}>Apply times</button>
      </div>
    </form>
  </dialog>
}
