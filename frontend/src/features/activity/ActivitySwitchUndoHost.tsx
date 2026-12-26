import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { UndoNotice } from '../../components/UndoNotice'
import { TransientFeedback } from '../../components/TransientFeedback'
import { useUndoNotice } from '../../components/useUndoNotice'
import { ActivitySwitchDialog } from './ActivitySwitchDialog'
import type { TaskType } from '../../lib/api'
import { errorMessage } from '../../lib/errors'
import { getActivityRepository, type ActivitySwitchUndo } from './activityRepository'

export function ActivitySwitchUndoHost() {
  const repository = getActivityRepository()
  const location = useLocation()
  const { notice, offer, dismiss } = useUndoNotice()
  const [error, setError] = useState('')
  const [quick, setQuick] = useState<ActivitySwitchUndo>()
  const [editing, setEditing] = useState(false)
  const planChange = useRef(false)
  useEffect(() => repository.subscribeSwitch(change => {
    planChange.current = !!change.planChange
    setEditing(false)
    setQuick(change.quickType ? change : undefined)
    offer({
      kind: 'switch', targetId: 0,
      title: change.quickLabel ? 'Quick Tracking' : change.planChange ? 'plan change' : 'activity switch',
      label: change.quickLabel ?? `${change.planChange ? 'Planned' : 'Switched to'} ${change.name}`,
      ariaLabel: change.quickLabel ? 'Quick Tracking saved' : change.planChange ? 'Plan changed' : 'Activity switched',
      undo: () => repository.undoSwitch(change.operationId),
    })
  }), [repository, offer])
  useEffect(() => repository.subscribeUndoRejected(setError), [repository])
  useEffect(() => { dismiss() }, [location.key, dismiss])
  useEffect(() => {
    // Starting Focus with a duration saves the plan first, then opens Focus.
    // That Undo covers the whole change, so it keeps its interval there and on exit.
    const close = () => { if (!planChange.current) dismiss() }
    window.addEventListener('timebox:focus-open', close)
    window.addEventListener('timebox:focus-close', close)
    return () => {
      window.removeEventListener('timebox:focus-open', close)
      window.removeEventListener('timebox:focus-close', close)
    }
  }, [dismiss])
  return <>{notice && <UndoNotice key={notice.id} notice={notice} paused={editing}
    edit={quick?.quickType && { label: quick.quickType.name === 'unspecified' ? 'Add type' : 'Change type', open: () => setEditing(true) }}
    onDismiss={dismiss} onFailure={setError} />}
    {notice && quick?.quickType && editing && <QuickTypePicker selected={quick.quickType}
      types={repository.state.snapshot?.task_types ?? []} close={() => setEditing(false)}
      save={async type => {
        await repository.changeQuickType(quick.operationId, type)
        dismiss(notice.id)
      }} />}
    {error && <TransientFeedback floating error title={error} onDismiss={() => setError('')} />}</>
}

function QuickTypePicker({ selected, types, close, save }: {
  selected: TaskType; types: TaskType[]; close: () => void; save: (type: TaskType) => Promise<void>
}) {
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const label = (type: TaskType) => type.name === 'unspecified' ? 'No Task Type' : type.name
  return <ActivitySwitchDialog open title={selected.name === 'unspecified' ? 'Add type' : 'Change type'}
    onClose={() => { if (!busy) close() }}>
    <input autoFocus type="search" aria-label="Search Task Types" placeholder="Search Task Types"
      value={search} onChange={event => setSearch(event.target.value)}
      className="mb-3 min-h-11 w-full rounded-lg border border-outline-variant bg-transparent px-3" />
    {error && <p role="alert">{error}</p>}
    {types.filter(type => label(type).toLowerCase().includes(search.trim().toLowerCase())).map(type =>
      <button key={type.id} type="button" disabled={busy || type.id === selected.id}
        className="block min-h-11 w-full rounded-lg px-3 text-left hover:bg-surface-container disabled:opacity-60"
        onClick={async () => {
          setBusy(true)
          try { await save(type) }
          catch (cause) { setError(errorMessage(cause, 'Check the activity in Day.')); setBusy(false) }
        }}>{label(type)}{type.id === selected.id && ' ✓'}</button>)}
  </ActivitySwitchDialog>
}
