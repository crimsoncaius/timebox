import { createPortal } from 'react-dom'
import { useEffectEvent, useId, useLayoutEffect, useRef, useState } from 'react'
import { dateAtMinute, instantAtMinute, intervalOnDay, type BlockDay } from '../lib/blockInterval'
import { formatBlockDuration } from '../lib/duration'
import { errorMessage } from '../lib/errors'
import { formatMinuteLabel24 } from '../lib/time'
import {
  blockTimeEdit, formatBlockMinute, matchesInterval, sameBlockTime, sameMinutes,
  type BlockTimePatch, type BlockTimeRange,
} from './BlockTimeFieldsRange'

type TimeDraft = { base: BlockTimeRange; day?: BlockDay; start: string; end: string }
type TimeUndo = { before: BlockTimePatch; after: BlockTimePatch }

function parseBlockMinute(text: string): number | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(text.trim())
  if (!match) return null
  const hour = Number(match[1])
  const minute = Number(match[2])
  if (hour === 24 && minute === 0) return 1440
  return hour < 24 && minute < 60 ? hour * 60 + minute : null
}

function canRestoreMinutes(range: BlockTimeRange, day: BlockDay | undefined) {
  if (!range.start_at && !range.end_at) return true
  if (!range.start_at || !range.end_at || !day || range.end_minute <= range.start_minute) return false
  try {
    return matchesInterval({
      start_at: instantAtMinute(day, range.start_minute),
      end_at: instantAtMinute(day, range.end_minute),
    }, range)
  } catch {
    return false
  }
}

export function BlockTimeFields({ block, day, onSave, onDirtyChange, undoSlot, onTimeUndo }: {
  block: BlockTimeRange
  undoSlot?: HTMLElement | null
  onTimeUndo?: (before: BlockTimePatch | null) => void
  day?: BlockDay
  onSave: (patch: BlockTimePatch, expected: BlockTimeRange, undo: boolean) => Promise<void>
  onDirtyChange?: (dirty: boolean) => void
}) {
  const messageId = useId()
  const [draft, setDraft] = useState<TimeDraft | null>(null)
  const [undo, setUndo] = useState<TimeUndo | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const pending = useRef(false)
  const base = draft?.base ?? block
  const sourceDay = draft?.day ?? day
  const whole = sourceDay && intervalOnDay(sourceDay, base)
  const savedStart = whole?.clipped ? formatMinuteLabel24(whole.start) : formatBlockMinute(base.start_minute)
  const savedEnd = whole?.clipped ? formatMinuteLabel24(whole.end) : formatBlockMinute(base.end_minute)
  const start = draft?.start ?? savedStart
  const end = draft?.end ?? savedEnd
  const startMinute = parseBlockMinute(start)
  const endMinute = parseBlockMinute(end)
  const changed = draft != null && (startMinute !== parseBlockMinute(savedStart) || endMinute !== parseBlockMinute(savedEnd))
  const stale = changed && (!sameBlockTime(base, block) || sourceDay?.date !== day?.date || sourceDay?.timezone !== day?.timezone)
  const edit = changed && !stale ? blockTimeEdit(base, whole, startMinute, endMinute) : null
  const range = edit?.range
  const confirm = edit?.confirm
  const dates = edit?.dates ?? (whole?.clipped ? {
    start: dateAtMinute(whole.day.date, whole.start), end: dateAtMinute(whole.day.date, whole.end),
  } : null)
  const duration = changed ? edit?.duration : block.duration_minutes ?? block.end_minute - block.start_minute
  const canUndo = undo && !changed && ('start_at' in undo.after
    ? matchesInterval(undo.after, block) : sameMinutes(undo.after, block) && canRestoreMinutes(block, day))
  const message = saving ? null : stale
    ? 'The saved times changed. Use the latest times before editing again.'
    : edit?.error ?? error

  useLayoutEffect(() => { onDirtyChange?.(changed || saving) }, [changed, saving, onDirtyChange])

  const publishUndo = useEffectEvent((before: BlockTimePatch | null) => onTimeUndo?.(before))
  useLayoutEffect(() => {
    if (undo) publishUndo(canUndo ? undo.before : null)
  }, [canUndo, undo])

  const save = async (next: BlockTimePatch, expected: BlockTimeRange, reversing: boolean) => {
    if (pending.current) return
    pending.current = true
    setSaving(true)
    setError(null)
    try {
      await onSave(next, expected, reversing)
      setDraft(null)
      const before = whole?.clipped ? whole.interval : canRestoreMinutes(expected, day)
        ? { start_minute: expected.start_minute, end_minute: expected.end_minute } : null
      if (reversing) onTimeUndo?.(null)
      setUndo(!reversing && before ? { before, after: next } : null)
    } catch (cause) {
      setError(errorMessage(cause, reversing ? 'Could not undo the time change' : 'Could not save times'))
    } finally {
      pending.current = false
      setSaving(false)
    }
  }

  const commit = () => {
    if (pending.current || !draft || stale) return
    if (!changed) setDraft(null)
    else if (range && !confirm) void save(range, draft.base, false)
  }

  const update = (edge: 'start' | 'end', value: string) => {
    if (pending.current) return
    setDraft({ base, day: sourceDay, start, end, [edge]: value })
    setError(null)
    if (undo) onTimeUndo?.(null)
    setUndo(null)
  }

  return <section className="grid gap-1.5" aria-label="Block times" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) commit()
  }} onKeyDown={event => {
    if (event.key === 'Enter' && event.target instanceof HTMLInputElement && !event.nativeEvent.isComposing) {
      event.preventDefault()
      commit()
    }
  }}>
    <div className="flex items-end gap-2">
      {(['start', 'end'] as const).map(edge => <div key={edge} className="min-w-0 flex-1 text-xs font-medium text-on-surface-variant dark:text-dark-on-surface-variant">
        <label htmlFor={`${messageId}-${edge}`}>{edge === 'start' ? 'Start' : 'End'}</label>
        {dates && <span id={`${messageId}-${edge}-date`} className="block tabular-nums">{dates[edge]}</span>}
        <input
          id={`${messageId}-${edge}`}
          className="mt-1 min-h-10 w-full rounded-lg border border-outline-variant/60 bg-surface px-2 text-sm tabular-nums text-on-surface dark:border-dark-outline-variant dark:bg-dark-surface dark:text-dark-on-surface"
          value={edge === 'start' ? start : end}
          readOnly={saving}
          aria-invalid={!saving && changed && (!range || stale) || undefined}
          aria-describedby={[dates && `${messageId}-${edge}-date`, message && messageId].filter(Boolean).join(' ') || undefined}
          onChange={event => update(edge, event.target.value)}
        />
      </div>)}
      <span className="grid min-h-10 shrink-0 place-items-center text-sm font-semibold tabular-nums">{duration == null ? '—' : formatBlockDuration(duration)}</span>
    </div>
    {message && <p id={messageId} role="alert" className="text-xs text-error dark:text-error-container">{message}</p>}
    {!saving && changed && (stale || !!error || !range || confirm) && <div className="flex flex-wrap gap-3 text-xs">
      {confirm && range && <button type="button" className="min-h-8 underline"
        onClick={() => void save(range, base, false)}>Move {confirm} to {sourceDay?.date} and save</button>}
      {error && !stale && range && !confirm && <button type="button" className="min-h-8 underline" disabled={saving} onClick={commit}>Retry times</button>}
      <button type="button" className="min-h-8 underline" disabled={saving} onClick={() => {
        setDraft(null)
        setError(null)
      }}>Use saved times</button>
    </div>}
    {canUndo && undoSlot && createPortal(
      <button type="button" className="min-h-11 px-1 text-sm font-medium underline underline-offset-4"
        disabled={saving} onClick={() => void save(undo.before, block, true)}>Undo</button>, undoSlot)}
  </section>
}
