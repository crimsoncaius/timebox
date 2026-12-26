import { useMemo, useState } from 'react'
import { instantMicroseconds } from '../../lib/time'
import { activityTimeValue, type ActivityTimeValue } from './activityTime'

/** Only a field being edited owns a draft. Remember what it showed on the first keystroke. */
export function useActualField<T>(saved: T, same: (a: T, b: T) => boolean = Object.is, revision: T | string = saved, followRevision = false) {
  const [edit, setEdit] = useState<{ base: T | string; value: T; changed: boolean }>()
  const stale = edit && edit.base !== revision
  // A reverted or independently saved draft must not mask a later refresh.
  if (stale && (followRevision || !edit.changed || same(edit.value, saved))) setEdit(undefined)
  return {
    value: edit?.value ?? saved,
    changed: edit?.changed ?? false,
    conflict: Boolean(stale && edit.changed),
    change(value: T) { setEdit({ base: edit?.base ?? revision, value, changed: !same(value, saved) }) },
    reset() { setEdit(undefined) },
    keep() { if (edit) setEdit({ ...edit, base: revision }) },
  }
}

export function useActualTime(instant: string | null | undefined, fallback: string, zone: string, unsaved = false) {
  const saved = useMemo<ActivityTimeValue>(() => instant ? activityTimeValue(instant, zone) : { local: fallback },
    [instant, fallback, zone])
  // Editing back to the displayed minute preserves sub-minute precision. A
  // competing change within that minute still invalidates a different draft.
  const time = instant ? instantMicroseconds(instant) : fallback
  // An unsaved draft only changes underneath when its owner drags that edge on
  // the timeline, so the drag replaces an earlier typed time.
  const field = useActualField(saved, (a, b) => a.local === b.local && a.occurrence === b.occurrence,
    unsaved ? String(time) : zone + '/' + time, unsaved)
  return { ...field, saved, value: field.changed ? field.value : saved }
}
