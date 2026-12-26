import { useEffect, useRef, useState, type ReactNode } from 'react'
import { button, primary, sectionHeading } from './workoutStyles'
import { observed, sameObservation } from './workoutModel'
import { ChangeReview } from './WorkoutReview'
import type { Reviewed } from './workoutStore'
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
  // Freeze the version on screen. A background refresh must not change what Retry approves.
  const [reviewed, setReviewed] = useState<Reviewed | null>(null)
  if (!state || !context) return null
  const { pending, conflict, error } = state
  if (conflict) {
    const row = pending.find(item => item.write.operation_id === conflict.id)
    const { store } = context
    const showLatest = () => {
      const latest = store.getServerSnapshot()
      if (latest) setReviewed({ id: conflict.id, snapshot: latest })
    }
    const latest = store.getServerSnapshot()
    const seen = reviewed?.id === conflict.id ? reviewed : null
    const outdated = row && seen && latest && !sameObservation(observed(seen.snapshot, row.write), observed(latest, row.write))
    const resolve = async (retry: boolean) => {
      if (seen) await store.review(retry, seen)
      setReviewed(null)
    }
    return <div className="rounded-lg bg-warn-surface p-3 text-sm text-warn dark:bg-warn-dark-surface dark:text-warn-dark">
      <p role="alert">{conflict.message} Your change is saved on this device.</p>
      <button className={button} onClick={showLatest}>Review pending change</button>
      {row && seen && <Sheet title="Review pending change" onClose={() => setReviewed(null)}>
        <ChangeReview write={row.write} before={row.before} snapshot={seen.snapshot} />
        {outdated && <p role="alert" className="my-3 text-sm">This entry changed while you were reviewing it. Check the latest version before retrying.</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          {outdated ? <button className={primary} onClick={showLatest}>Show latest version</button>
            : <button className={primary} disabled={!state.snapshot?.enabled && row.write.action !== 'configure'}
              onClick={() => void resolve(true)}>Retry change</button>}
          <button className={button} onClick={() => void resolve(false)}>Discard pending change</button>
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
