import { useEffect, useRef, useState, type ReactNode } from 'react'
import { button, muted, primary, sectionHeading } from './workoutStyles'
import { setLabel } from './workoutModel'
import { useWorkouts } from './useWorkouts'

export function WorkoutIcon({ name }: { name: string }) {
  return <span className="material-symbols-outlined text-[19px]" aria-hidden>{name}</span>
}

export function Sheet({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} aria-label={title} onCancel={onClose}
    className="m-auto w-[min(94vw,36rem)] max-h-[88dvh] overflow-y-auto rounded-2xl border border-outline-variant/40 bg-surface-container-lowest p-4 text-on-surface backdrop:bg-black/45 sm:p-6 dark:border-dark-outline-variant dark:bg-dark-surface-container-low dark:text-dark-on-surface">
    <div className="mb-4 flex items-center justify-between gap-2">
      <h2 className={sectionHeading}>{title}</h2>
      <button type="button" className={button} aria-label="Close" onClick={onClose}><WorkoutIcon name="close" /></button>
    </div>
    {children}
  </dialog>
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="grid min-w-0 gap-1 text-sm font-medium">{label}{children}</label>
}

export function WorkoutSyncStatus() {
  const { state, context } = useWorkouts()
  const [reviewing, setReviewing] = useState(false)
  if (!state || !context) return null
  const { pending, conflict, error } = state
  if (conflict) {
    const change = pending.find(row => row.write.operation_id === conflict.id)?.write
    const { store } = context
    const latest = store.getServerSnapshot()
    const exerciseId = change && 'exercise' in change ? change.exercise : undefined
    const exercise = exerciseId ? latest?.library[exerciseId] : undefined
    const workout = change && 'workout' in change ? latest?.workouts[change.workout] : undefined
    const setChange = change?.action === 'edit' || change?.action === 'delete' ? change : undefined
    const serverSet = setChange && workout?.exercises.find(lift => lift.id === exerciseId)?.sets.find(set => set.id === setChange.set_id)
    return <div className="rounded-lg bg-warn-surface p-3 text-sm text-warn dark:bg-warn-dark-surface dark:text-warn-dark">
      <p role="alert">{conflict.message} Your change is saved on this device.</p>
      <button className={button} onClick={() => setReviewing(true)}>Review pending change</button>
      {reviewing && <Sheet title="Review pending change" onClose={() => setReviewing(false)}>
        <p className={muted}>{change?.action === 'start' && state.snapshot?.current != null
          ? 'Retrying will switch the Current Activity to this workout.' : 'Retry will apply your pending change using the latest saved version.'}</p>
        {setChange && exercise ? <dl className="my-3 grid gap-2 rounded-lg bg-surface-container-low p-3 text-sm dark:bg-dark-surface-container">
          <div><dt className="font-medium">Latest saved set · {exercise.name}</dt><dd>{serverSet ? setLabel(serverSet, exercise) : 'Set removed'}</dd></div>
          <div><dt className="font-medium">Your change</dt><dd>{setChange.action === 'edit' ? setLabel(setChange.sets[0], exercise) : 'Delete set'}</dd></div>
        </dl> : change && <p className="my-3 text-sm">Pending action · {change.action}{workout && ' · ' + workout.name}</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          <button className={primary} disabled={!state.snapshot?.enabled && change?.action !== 'configure'}
            onClick={async () => { await store.review(true); setReviewing(false) }}>Retry change</button>
          <button className={button} onClick={async () => { await store.review(false); setReviewing(false) }}>Discard pending change</button>
        </div>
      </Sheet>}
    </div>
  }
  if (error || pending.length) return <div className="flex flex-wrap items-center gap-2 text-sm">
    {pending.length > 0 && <p role="status">{pending.length + (pending.length === 1 ? ' change pending sync.' : ' changes pending sync.')}</p>}
    {error && <p role="alert">{error}</p>}
    {error && <button className={button} onClick={() => void context.store.refresh()}>Retry sync</button>}
  </div>
  return null
}
