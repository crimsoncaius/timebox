import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { TimeBlock } from '../lib/api'
import { formatBlockDuration } from '../lib/duration'
import { errorMessage } from '../lib/errors'
import { zonedLocalDateTimeToIso } from '../lib/time'
import { formatBlockMinute, sameBlockTime, sameMinutes, type BlockMinutes, type BlockTimeRange } from './BlockTimeFieldsRange'
import { TransientFeedback } from './TransientFeedback'

type TimeDraft = { base: BlockTimeRange; start: string; end: string }
type TimeUndo = { before: BlockMinutes; after: BlockMinutes }

function parseBlockMinute(text: string): number | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(text.trim())
  if (!match) return null
  const hour = Number(match[1])
  const minute = Number(match[2])
  if (hour === 24 && minute === 0) return 1440
  return hour < 24 && minute < 60 ? hour * 60 + minute : null
}

function canRestoreMinutes(range: BlockTimeRange, day: { date: string; timezone: string } | undefined) {
  if (!range.start_at && !range.end_at) return true
  if (!range.start_at || !range.end_at || !day || range.end_minute <= range.start_minute) return false
  const instant = (minute: number) => {
    const local = new Date(Date.parse(`${day.date}T00:00:00Z`) + minute * 60_000).toISOString().slice(0, 16)
    return Date.parse(zonedLocalDateTimeToIso(local, day.timezone, 'earlier'))
  }
  try {
    return Date.parse(range.start_at) === instant(range.start_minute)
      && Date.parse(range.end_at) === instant(range.end_minute)
  } catch {
    return false
  }
}

export function BlockTimeFields({ block, day, onSave, onDirtyChange }: {
  block: BlockTimeRange & Pick<TimeBlock, 'duration_minutes'>
  day?: { date: string; timezone: string }
  onSave: (patch: BlockMinutes, expected: BlockTimeRange, undo: boolean) => Promise<void>
  onDirtyChange?: (dirty: boolean) => void
}) {
  const messageId = useId()
  const [draft, setDraft] = useState<TimeDraft | null>(null)
  const [undo, setUndo] = useState<TimeUndo | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const pending = useRef(false)
  const start = draft?.start ?? formatBlockMinute(block.start_minute)
  const end = draft?.end ?? formatBlockMinute(block.end_minute)
  const startMinute = parseBlockMinute(start)
  const endMinute = parseBlockMinute(end)
  const range = startMinute != null && endMinute != null && startMinute < endMinute
    ? { start_minute: startMinute, end_minute: endMinute }
    : null
  const changed = draft != null && (!range || !sameMinutes(range, draft.base))
  const stale = changed && !sameBlockTime(draft.base, block)
  const canUndo = undo && !changed && sameMinutes(undo.after, block) && canRestoreMinutes(block, day)
  const message = saving ? null : stale
    ? 'The saved times changed. Use the latest times before editing again.'
    : changed && !range ? 'Enter times as HH:mm, with the end after the start.' : error
  const duration = block.duration_minutes ?? block.end_minute - block.start_minute

  useLayoutEffect(() => { onDirtyChange?.(changed || saving) }, [changed, saving, onDirtyChange])

  const save = async (next: BlockMinutes, expected: BlockTimeRange, reversing: boolean) => {
    if (pending.current) return
    pending.current = true
    setSaving(true)
    setError(null)
    try {
      await onSave(next, expected, reversing)
      setDraft(null)
      setUndo(!reversing && canRestoreMinutes(expected, day)
        ? { before: { start_minute: expected.start_minute, end_minute: expected.end_minute }, after: next }
        : null)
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
    else if (range) void save(range, draft.base, false)
  }

  const update = (edge: 'start' | 'end', value: string) => {
    if (pending.current) return
    setDraft({ base: draft?.base ?? block, start, end, [edge]: value })
    setError(null)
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
      {(['start', 'end'] as const).map(edge => <label key={edge} className="min-w-0 flex-1 text-xs font-medium text-on-surface-variant dark:text-dark-on-surface-variant">
        {edge === 'start' ? 'Start' : 'End'}
        <input
          className="mt-1 min-h-10 w-full rounded-lg border border-outline-variant/60 bg-surface px-2 text-sm tabular-nums text-on-surface dark:border-dark-outline-variant dark:bg-dark-surface dark:text-dark-on-surface"
          value={edge === 'start' ? start : end}
          readOnly={saving}
          aria-invalid={!saving && changed && (!range || stale) || undefined}
          aria-describedby={message ? messageId : undefined}
          onChange={event => update(edge, event.target.value)}
        />
      </label>)}
      <span className="grid min-h-10 shrink-0 place-items-center text-sm font-semibold tabular-nums">{formatBlockDuration(duration)}</span>
    </div>
    {message && <p id={messageId} role="alert" className="text-xs text-error dark:text-error-container">{message}</p>}
    {!saving && changed && (stale || !!error || !range) && <div className="flex flex-wrap gap-3 text-xs">
      {error && !stale && range && <button type="button" className="min-h-8 underline" disabled={saving} onClick={commit}>Retry times</button>}
      <button type="button" className="min-h-8 underline" disabled={saving} onClick={() => {
        setDraft(null)
        setError(null)
      }}>Use saved times</button>
    </div>}
    {canUndo && <TransientFeedback floating title="Times saved" aria-label="Time change undo"
      onDismiss={() => setUndo(null)} disabled={saving}
      action={<button type="button" disabled={saving} onClick={() => void save(undo.before, block, true)}>Undo</button>} />}
  </section>
}
