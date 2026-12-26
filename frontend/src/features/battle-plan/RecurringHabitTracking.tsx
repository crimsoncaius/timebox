import { useRef, useState } from 'react'
import { api, type RecurringTemplate, type RecurringTemplateWrite } from '../../lib/api'
import { errorMessage } from '../../lib/errors'
import { scheduledChecklistItems } from './battlePlanState'

export function RecurringHabitTracking({ template, onSaved }: {
  template: RecurringTemplate
  onSaved: (template: RecurringTemplate) => void
}) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const savingRef = useRef(false)
  const items = scheduledChecklistItems(template)
  const tracked = items.filter((item) => item.track_as_habit).map((item) => item.id)

  async function save(body: Pick<RecurringTemplateWrite, 'track_as_habit' | 'habit_checklist_item_ids'>) {
    if (savingRef.current) return
    savingRef.current = true
    setSaving(true)
    setError(null)
    try {
      onSaved(await api.patchRecurringTemplate(template.id, body))
    } catch (cause) {
      setError(errorMessage(cause, 'Could not update habit tracking. Try again.'))
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  return (
    <fieldset disabled={saving} aria-busy={saving} className="mt-8">
      <legend className="font-headline text-lg font-light">Habit tracking</legend>
      <label className="mt-2 flex min-h-11 w-fit cursor-pointer items-center gap-2 text-sm">
        <input type="checkbox" checked={template.track_as_habit ?? false} onChange={(event) => void save({ track_as_habit: event.target.checked })} />
        Track as habit
      </label>
      {items.length > 0 && (
        <div className="rounded-xl bg-surface-container-low px-3 py-2 dark:bg-dark-surface-container-low">
          <p className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">
            {tracked.length} of {items.length} checklist items tracked
          </p>
          {items.map((item) => (
            <label key={item.id} className="flex min-h-11 w-fit cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" checked={item.track_as_habit ?? false} onChange={(event) => void save({
                habit_checklist_item_ids: event.target.checked ? [...tracked, item.id] : tracked.filter((id) => id !== item.id),
              })} />
              {item.title}
            </label>
          ))}
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-error dark:text-error-container">{error}</p>}
    </fieldset>
  )
}
