import { useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { calendarIsoDateInTimeZone } from '../../lib/time'
import { plannerKey } from '../../lib/plannerSession'
import { ExercisePicker } from './ExercisePicker'
import { canRepeat, completedSets, recordDate, workoutVolume } from './workoutPresentation'
import { Field, Sheet, WorkoutIcon } from './WorkoutControls'
import { DeletedWork, ExerciseContents, WorkoutContents } from './WorkoutReview'
import { actionLink, button, card, input, muted, primary, recorded, rowMeta, sectionHeading } from './workoutStyles'
import { clockLabel, dayLabel, elapsed, kinds, previousWork, recordedWork, numberLabel, setInput, setLabel, workoutsByDate,
  type Exercise, type SetInput, type Snapshot, type Unit, type Workout, type WorkoutExercise, type WorkoutSet,
} from './workoutModel'
import { useWorkoutClock, useWorkouts } from './useWorkouts'
import { prepareRestSound } from './restSound'

function blankSet(unit: Unit): SetInput {
  return { weight: null, reps: null, left_reps: null, right_reps: null, seconds: null, unit, kind: 'working', notes: '', done: true }
}

function setMeasurements(entry: SetInput): SetInput {
  return { ...entry, left_reps: entry.left_reps || null, right_reps: entry.right_reps || null }
}

function CountField({ label, value, change, required = true }: {
  label: string; value: number | null; change: (next: number) => void; required?: boolean
}) {
  const max = label === 'Seconds' ? 86400 : 100000
  return <div className="flex items-end gap-1">
    <button type="button" className={button + ' w-10'} aria-label={'Decrease ' + label.toLowerCase()}
      disabled={!value || value <= 1} onClick={() => change((value ?? 1) - 1)}>−</button>
    <Field label={label}><input className={input + ' w-21 px-1 text-center'} type="number" inputMode="numeric"
      min="1" max={max} required={required} value={value || ''} onChange={event => change(Number(event.target.value))} /></Field>
    <button type="button" className={button + ' w-10'} aria-label={'Increase ' + label.toLowerCase()}
      disabled={(value ?? 0) >= max} onClick={() => change((value ?? 0) + 1)}>+</button>
  </div>
}

function SetFields({ value, onChange, exercise, increment, expanded }: {
  value: SetInput; onChange: (set: SetInput) => void; exercise: Exercise; increment: number; expanded?: boolean
}) {
  const split = value.left_reps != null || value.right_reps != null
  const timed = exercise.mode === 'seconds'
  const unloaded = exercise.mode === 'bodyweight' || timed
  const update = (next: Partial<SetInput>) => onChange({ ...value, ...next })
  const stepWeight = (delta: number) => update({ weight: String(Math.max(0, Math.round((Number(value.weight) + delta) * 1000) / 1000)) })

  return <div className="grid gap-2">
    <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
      {!unloaded && <div className="flex min-w-0 items-end gap-1">
        <button type="button" className={button + ' w-10'} aria-label="Decrease weight" onClick={() => stepWeight(-increment)}>−</button>
        <Field label={exercise.mode === 'per hand' ? 'Weight per hand' : exercise.mode === 'assisted' ? 'Assistance' : exercise.mode === 'added' ? 'Added weight' : 'Weight'}>
          <input className={input + ' w-21 px-1 text-center'} type="number" inputMode="decimal" min="0" max="999999.999" step="0.001"
            value={value.weight ?? ''} onChange={event => update({ weight: event.target.value || null })} />
        </Field>
        <button type="button" className={button + ' w-10'} aria-label="Increase weight" onClick={() => stepWeight(increment)}>+</button>
        <select className={input + ' px-2'} aria-label="Set unit" value={value.unit} onChange={event => update({ unit: event.target.value as Unit })}>
          <option value="kg">kg</option><option value="lb">lb</option>
        </select>
      </div>}
      {timed ? <CountField label="Seconds" value={value.seconds} change={seconds => update({ seconds: seconds || null })} />
        : split ? <>
          <CountField label="Left reps" value={value.left_reps} required={!value.right_reps} change={left_reps => update({ left_reps, reps: null })} />
          <CountField label="Right reps" value={value.right_reps} required={!value.left_reps} change={right_reps => update({ right_reps, reps: null })} />
        </> : <CountField label={exercise.mode === 'unilateral' ? 'Reps per side' : 'Reps'} value={value.reps}
          change={reps => update({ reps: reps || null, left_reps: null, right_reps: null })} />}
    </div>
    {exercise.mode === 'unilateral' && <label className="flex w-fit items-center gap-2 text-sm">
      <input type="checkbox" checked={split} onChange={event => {
        if (event.target.checked) update({ reps: null, left_reps: value.reps ?? 0, right_reps: value.reps ?? 0 })
        else update({ reps: value.left_reps ?? value.right_reps, left_reps: null, right_reps: null })
      }} />Separate left and right reps
    </label>}
    {expanded && <>
      <Field label="Set type"><select className={input} value={value.kind} onChange={event => update({ kind: event.target.value as SetInput['kind'] })}>
        {kinds.map(kind => <option key={kind}>{kind}</option>)}
      </select></Field>
      <Field label="Set notes"><textarea className={input} maxLength={2000} rows={2} value={value.notes} onChange={event => update({ notes: event.target.value })} /></Field>
    </>}
  </div>
}

function useSetDraft(draftKey: string) {
  const [draft, setDraft] = useState<SetInput | null>(() => {
    try { const saved = localStorage.getItem(draftKey); return saved ? JSON.parse(saved) : null } catch { return null }
  })
  const latest = useRef(draft)
  function changeDraft(next: SetInput) {
    latest.current = next
    setDraft(next)
    try { localStorage.setItem(draftKey, JSON.stringify(next)) } catch { /* The current tab keeps the draft. */ }
  }
  function clearSubmittedDraft() {
    // Each edit replaces the draft, even when copying a previous set during a save.
    if (latest.current !== draft) return false
    latest.current = null
    setDraft(null)
    try {
      // The editor may have reopened and written a newer draft under the same key.
      if (draft && localStorage.getItem(draftKey) === JSON.stringify(draft)) localStorage.removeItem(draftKey)
    } catch { /* Storage is unavailable. */ }
    return true
  }
  return { draft, changeDraft, clearSubmittedDraft }
}

function DraftSet({ value, exercise, increment, change, confirm }: {
  value: SetInput; exercise: Exercise; increment: number; change: (next: SetInput) => void; confirm: (entry: SetInput) => Promise<boolean>
}) {
  const [expanded, setExpanded] = useState(false)
  const [saving, setSaving] = useState(false)
  return <form aria-label={'Next set for ' + exercise.name} className="grid min-w-0 gap-2"
    onSubmit={async event => {
      event.preventDefault()
      if (saving) return
      setSaving(true)
      try {
        if (await confirm(setMeasurements(value))) setExpanded(false)
      } finally { setSaving(false) }
    }}>
    <div className="flex flex-wrap items-end gap-3">
      <SetFields value={value} onChange={change} exercise={exercise} increment={increment} expanded={expanded} />
      <div className="flex flex-wrap items-center gap-3">
        <button className={recorded} disabled={saving}><WorkoutIcon name="check" />Confirm set</button>
        <button type="button" className={actionLink} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>Type and notes</button>
      </div>
    </div>
  </form>
}

function SetCorrection({ set, exercise, increment, save, remove }: {
  set: WorkoutSet; exercise: Exercise; increment: number; save: (next: SetInput) => Promise<void>; remove: () => Promise<void>
}) {
  const [draft, setDraft] = useState(setInput(set))
  const [saving, setSaving] = useState(false)
  return <form className="grid gap-3" onSubmit={async event => {
    event.preventDefault()
    if (saving) return
    setSaving(true)
    try { await save(setMeasurements(draft)) } finally { setSaving(false) }
  }}>
    <SetFields value={draft} onChange={setDraft} exercise={exercise} increment={increment} expanded />
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.done} onChange={event => setDraft({ ...draft, done: event.target.checked })} />Completed</label>
    <div className="flex justify-between gap-2">
      <button className={button + ' text-error'} type="button" disabled={saving} onClick={() => void remove()}>Delete set</button>
      <button className={primary} disabled={saving}>Save set</button>
    </div>
  </form>
}

function NotesForm({ notes, save, label }: { notes: string; save: (notes: string) => Promise<void>; label: string }) {
  const [draft, setDraft] = useState(notes)
  return <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void save(draft) }}>
    <Field label={label}><textarea className={input} value={draft} rows={4} maxLength={2000} onChange={event => setDraft(event.target.value)} /></Field>
    <button className={primary}>Save notes</button>
  </form>
}

function LiftCard({ workout, lift, snapshot, index, startRest, openExercise }: {
  workout: Workout; lift: WorkoutExercise; snapshot: Snapshot; index: number
  startRest: (seconds: number, at?: string) => void; openExercise: (id: string) => void
}) {
  const { context } = useWorkouts()
  const [collapsed, setCollapsed] = useState(false)
  const [panel, setPanel] = useState<'actions' | { removeFrom: Snapshot; lift: WorkoutExercise } | { notesFrom: Snapshot } | WorkoutSet | null>(null)
  const [undo, setUndo] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const { draft, changeDraft, clearSubmittedDraft } = useSetDraft(plannerKey('workouts:draft:' + workout.id + ':' + lift.id))
  const editor = useRef<HTMLDivElement>(null)
  const active = workout.status === 'active'
  const previous = useMemo(() => active ? previousWork(snapshot, workout, lift.id) : [], [active, snapshot, workout, lift.id])
  const exercise = snapshot.library[lift.id]
  if (!context || !exercise) return null
  const { store } = context
  const liftTarget = { workout: workout.id, exercise: lift.id }
  const last = lift.sets.findLast(set => set.done && set.kind === 'working')
  const suggested = active ? last ?? previous.find(set => set.kind === 'working') : undefined
  const suggestion = suggested ? { ...setInput(suggested), notes: '' } : blankSet(snapshot.settings.unit)
  const workingSets = lift.sets.filter(recordedWork)
  const previousById = new Map(workingSets.map((set, position) => [set.id, previous[position]]))
  const next = previous[workingSets.length]
  function copyPrevious(set: WorkoutSet) {
    changeDraft({ ...setInput(set), kind: draft?.kind ?? 'working', notes: draft?.notes ?? '' })
    editor.current?.focus({ preventScroll: true })
    editor.current?.scrollIntoView({ block: 'nearest' })
  }
  const restSeconds = snapshot.settings.rest_overrides[lift.id] ?? snapshot.settings.rest_seconds

  async function log(entry: SetInput) {
    const id = crypto.randomUUID()
    const at = new Date().toISOString()
    if (workout.status === 'active' && snapshot.settings.auto_rest && context?.alerts.sound) prepareRestSound()
    const result = await store.submit({ action: 'log', ...liftTarget, sets: [{ ...entry, id, done: true }] }, at)
    if (!result) return false
    setUndo(id)
    if (workout.status === 'active' && snapshot.settings.auto_rest) startRest(restSeconds, at)
    return true
  }

  async function removeSet(set: WorkoutSet) {
    if (await store.submit({ action: 'delete', ...liftTarget, set_id: set.id, expected_set: set })) {
      setPanel(null)
      setUndo(null)
    }
  }

  const undoSet = lift.sets.find(set => set.id === undo)
  const columnLayout = 'grid items-center gap-x-2 px-2 ' + (previous.length
    ? 'grid-cols-[1.6rem_minmax(0,1fr)_minmax(0,1fr)_2.25rem]'
    : 'grid-cols-[1.6rem_minmax(0,1fr)_2.25rem]')

  return <article className={card + ' min-w-0'} aria-label={exercise.name}>
    <header className="flex items-start justify-between gap-2">
      <div className="min-w-0">
        <h3 className={sectionHeading}><button className="inline-flex items-center gap-1 text-left wrap-anywhere hover:underline"
          aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>{exercise.name}
          <WorkoutIcon name={collapsed ? 'expand_more' : 'expand_less'} /></button></h3>
        <p className={muted}>{lift.metrics.count} {lift.metrics.count === 1 ? 'set' : 'sets'}
          {lift.metrics.volume != null && ' · ' + numberLabel(lift.metrics.volume) + ' ' + snapshot.settings.unit + ' volume'}</p>
      </div>
      <div className="flex items-center gap-1">
        <button className={actionLink + ' w-10'} title="Exercise history" aria-label="Exercise history" onClick={() => openExercise(lift.id)}><WorkoutIcon name="monitoring" /></button>
        <button className={button + ' w-10'} aria-label={'Actions for ' + exercise.name} onClick={() => setPanel('actions')}><WorkoutIcon name="more_horiz" /></button>
      </div>
    </header>
    {!collapsed && <>
      {lift.notes && <p className={muted + ' my-2 whitespace-pre-wrap wrap-anywhere'}>{lift.notes}</p>}
      {!!lift.records.length && <p className="mt-2 flex items-center gap-1 text-sm font-medium text-done dark:text-done-dark"><WorkoutIcon name="trophy" />{lift.records.join(' · ')}</p>}
      {lift.sets.length > 0 && <>
        <div className={columnLayout + ' ' + rowMeta + ' mt-3 font-medium'}>
          <span>Set</span>{previous.length > 0 && <span>Previous</span>}<span>Recorded</span>
        </div>
        <ol className="mt-1 grid gap-1">
          {lift.sets.map((set, row) => {
            const prior = previousById.get(set.id)
            return <li key={set.id} className={columnLayout + ' rounded-lg text-sm tabular-nums ' +
              (set.done ? 'bg-done-tint dark:bg-done-dark-tint' : 'bg-surface-container-low dark:bg-dark-surface-container')}>
              <span className="font-medium">{row + 1}</span>
              {previous.length > 0 && (prior
                ? <button className={actionLink + ' justify-start text-left'} onClick={() => copyPrevious(prior)}>
                    <span className="sr-only">Copy previous set {row + 1} </span>{setLabel(prior, exercise, true)}</button>
                : <span className={muted}>—</span>)}
              <button className="flex min-h-10 items-center gap-1 py-1 text-left font-medium hover:underline" type="button"
                aria-label={'Edit set ' + (row + 1)} aria-describedby={'set-' + set.id} onClick={() => setPanel(set)}>
                <span id={'set-' + set.id} className="wrap-anywhere">{!set.done && 'Unconfirmed · '}{setLabel(set, exercise, true)}</span>
                <span className="hidden text-done sm:inline dark:text-done-dark"><WorkoutIcon name="edit" /></span>
              </button>
              <button className={actionLink + ' w-9'} type="button" aria-label={'Duplicate set ' + (row + 1)} onClick={() => void log(setInput(set))}><WorkoutIcon name="content_copy" /></button>
              {(set.kind !== 'working' || set.notes) && <span className={rowMeta + ' col-span-full pb-1 wrap-anywhere'}>{set.kind}{set.notes && ' · ' + set.notes}</span>}
            </li>
          })}
        </ol>
      </>}
      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3">
        {next && <button className={actionLink} onClick={() => copyPrevious(next)} title="Copy to next set">
          Previous set {workingSets.length + 1} · {setLabel(next, exercise)}<WorkoutIcon name="south" /></button>}
        {active && <button className={actionLink} onClick={() => startRest(restSeconds)}><WorkoutIcon name="timer" />Start rest</button>}
        {!active && <button className={actionLink} aria-expanded={adding} onClick={() => setAdding(!adding)}>
          <WorkoutIcon name={adding ? 'close' : 'add'} />{adding ? 'Cancel' : 'Add set'}</button>}
        {undoSet && <button className={actionLink} onClick={() => void removeSet(undoSet)}><WorkoutIcon name="undo" />Undo set</button>}
      </div>
      {(active || adding) && <div ref={editor} tabIndex={-1} className="scroll-my-44 rounded-lg border-t border-outline-variant/40 pt-2 focus-visible:outline-accent dark:border-dark-outline-variant">
        <DraftSet value={draft ?? suggestion} change={changeDraft} exercise={exercise} increment={snapshot.settings.increment}
          confirm={async entry => {
            if (!await log(entry) || !clearSubmittedDraft()) return false
            setAdding(false)
            return true
          }} />
      </div>}
    </>}
    {panel === 'actions' && <Sheet title={exercise.name} onClose={() => setPanel(null)}>
      <div className="grid gap-2">
        <button className={button} onClick={() => setPanel({ notesFrom: snapshot })}>Exercise notes</button>
        {[-1, 1].map(delta => <button key={delta} className={button}
          disabled={index + delta < 0 || index + delta >= workout.exercises.length}
          onClick={async () => { if (await store.submit({ action: 'move', ...liftTarget, position: index + delta })) setPanel(null) }}>
          <WorkoutIcon name={delta < 0 ? 'arrow_upward' : 'arrow_downward'} />Move {delta < 0 ? 'up' : 'down'}
        </button>)}
        <button className={button + ' text-error'} onClick={() => setPanel({ removeFrom: snapshot, lift })}>Remove exercise</button>
      </div>
    </Sheet>}
    {panel && typeof panel === 'object' && 'notesFrom' in panel && <Sheet title={'Notes · ' + exercise.name} onClose={() => setPanel(null)}>
      <NotesForm label="Exercise notes" notes={lift.notes} save={async notes => {
        if (await store.submit({ action: 'update', ...liftTarget, notes }, undefined, panel.notesFrom)) setPanel(null)
      }} />
    </Sheet>}
    {panel && typeof panel === 'object' && 'removeFrom' in panel && <Sheet title={'Remove ' + exercise.name + '?'} onClose={() => setPanel(null)}>
      <p className={muted}>This removes its sets and notes from this workout.</p>
      <DeletedWork><ExerciseContents lift={panel.lift} snapshot={panel.removeFrom} /></DeletedWork>
      <button className={button + ' text-error'} onClick={async () => { if (await store.submit({ action: 'remove', ...liftTarget }, undefined, panel.removeFrom)) setPanel(null) }}>Remove exercise</button>
    </Sheet>}
    {panel && typeof panel === 'object' && 'id' in panel && <Sheet title={'Edit set · ' + exercise.name} onClose={() => setPanel(null)}>
      <SetCorrection set={panel} exercise={exercise} increment={snapshot.settings.increment} save={async entry => {
        if (await store.submit({ action: 'edit', ...liftTarget, set_id: panel.id, sets: [entry], expected_set: panel })) setPanel(null)
      }} remove={() => removeSet(panel)} />
    </Sheet>}
  </article>
}

function WorkoutDetails({ workout, save }: {
  workout: Workout; save: (details: { name?: string; notes?: string; partial?: boolean }) => Promise<void>
}) {
  const [original] = useState(workout)
  const [name, setName] = useState(original.name)
  const [notes, setNotes] = useState(original.notes)
  const [partial, setPartial] = useState(original.partial)
  return <form className="grid gap-3" onSubmit={event => {
    event.preventDefault()
    void save({ ...(name.trim() !== original.name && { name: name.trim() }),
      ...(notes !== original.notes && { notes }), ...(partial !== original.partial && { partial }) })
  }}>
    <Field label="Workout name"><input className={input} required maxLength={100} value={name} onChange={event => setName(event.target.value)} /></Field>
    <Field label="Workout notes"><textarea className={input} maxLength={2000} rows={3} value={notes} onChange={event => setNotes(event.target.value)} /></Field>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={partial} onChange={event => setPartial(event.target.checked)} />Partial workout</label>
    <button className={primary} disabled={!name.trim()}>Save workout details</button>
  </form>
}

export function WorkoutSession({ snapshot, workout, close, pin, start, compare, openExercise }: {
  snapshot: Snapshot; workout: Workout; close: () => void; pin: () => void; start: (repeat?: Workout, resume?: Workout) => void
  compare: (workout: Workout) => void; openExercise: (id: string) => void
}) {
  const { context } = useWorkouts()
  const now = useWorkoutClock()
  const [panel, setPanel] = useState<'add' | 'actions' | 'details' | { discardFrom: Snapshot; workout: Workout } | 'recover' | null>(null)
  const [summary, setSummary] = useState(false)
  const [detailsFrom, setDetailsFrom] = useState(snapshot)
  const [busy, setBusy] = useState(false)
  const [attach, setAttach] = useState('')
  if (!context) return null
  const { store, rest, setRest, alerts } = context
  const active = workout.status === 'active'
  const restEnd = rest?.workout === workout.id ? rest.end : null
  const remaining = restEnd === null ? null : Math.max(0, Math.ceil((restEnd - now) / 1000))
  const linkedDay = (id: number, start: string) => '/day/' + calendarIsoDateInTimeZone(new Date(start), snapshot.timezone) + '?lane=actual&block=' + id
  const latestInterval = workout.intervals.find(interval => interval.id === workout.activity)
  const other = workoutsByDate(snapshot).find(item => item.status === 'active' && item.id !== workout.id)
  const attachable = workoutsByDate(snapshot).filter(item => item.id !== workout.id && item.status === 'finished' && item.activity != null
    && item.intervals.length === 1 && !item.exercises.length)
  const elapsedSeconds = elapsed(workout, now)
  const startRest = (seconds: number, at?: string) => {
    if (alerts.sound) prepareRestSound()
    setRest({ workout: workout.id, end: (at ? Date.parse(at) : Date.now()) + seconds * 1000 })
  }

  async function finish() {
    if (busy) return
    setBusy(true)
    pin()
    try {
      if (await store.submit({ action: 'finish', workout: workout.id })) {
        setRest(null)
        setDetailsFrom(snapshot)
        setSummary(true)
      }
    } finally { setBusy(false) }
  }

  return <section aria-label="Workout details" className="grid min-w-0 content-start gap-3">
    <header className={'z-30 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-xl border border-outline-variant/40 bg-surface px-4 py-2 dark:border-dark-outline-variant dark:bg-dark-background ' + (active ? 'sticky top-(--app-header-height)' : 'relative')}>
      <div className="min-w-0 grow">
        <button className={actionLink} onClick={close}><WorkoutIcon name="arrow_back" />Back to workouts</button>
        <h2 className="wrap-anywhere font-headline text-2xl font-medium tracking-tight">{workout.name}</h2>
        <p className={rowMeta}>{recordDate(workout.start, snapshot.timezone)} · {active ? 'Active' : workout.status === 'detached' ? 'Disconnected' : 'Finished'}
          {workout.partial && ' · Partial'}{!workout.exercises.length && !active && ' · Time only'}</p>
      </div>
      <WorkoutSummary workout={workout} unit={snapshot.settings.unit} seconds={elapsedSeconds} />
      <button className={button + ' w-10 max-sm:absolute max-sm:top-2 max-sm:right-3'} aria-label="Workout actions" onClick={() => setPanel('actions')}><WorkoutIcon name="more_horiz" /></button>
    </header>
    {workout.notes && <p className={card + ' whitespace-pre-wrap text-sm wrap-anywhere'}>{workout.notes}</p>}
    {!active && <div className="flex flex-wrap items-center gap-2">
      {!other && canRepeat(workout) && <button className={primary} onClick={() => start(workout)}><WorkoutIcon name="repeat" />Repeat workout</button>}
      <button className={button} onClick={() => compare(workout)}>Compare workouts</button>
      {workout.resumable && <button className={primary} onClick={() => other ? setPanel('recover') : start(undefined, workout)}>Resume interrupted workout</button>}
      {workout.status === 'detached' && <button className={primary} onClick={() => setPanel('recover')}>Reconnect recorded time</button>}
    </div>}
    {panel === 'actions' && <Sheet title="Workout actions" onClose={() => setPanel(null)}>
      <div className="grid gap-2">
        <button className={button} onClick={() => { setDetailsFrom(snapshot); setPanel('details') }}>Edit workout details</button>
        {workout.activity != null && <Link className={button} to={linkedDay(workout.activity, latestInterval?.start ?? workout.start)}>Open linked Day</Link>}
        <button className={button + ' text-error'} onClick={() => setPanel({ discardFrom: snapshot, workout })}>Discard workout</button>
      </div>
    </Sheet>}
    {workout.intervals.length > 1 && <details className={card}><summary>Recorded intervals</summary>
      <ul className="mt-2 grid gap-2 text-sm">{workout.intervals.map((interval, index) => <li key={index}>
        {interval.id >= 0 ? <Link className="underline" to={linkedDay(interval.id, interval.start)}>
          {dayLabel(interval.start, snapshot.timezone)} · {clockLabel(elapsed({ ...workout, intervals: [interval] }, now))}
        </Link> : dayLabel(interval.start, snapshot.timezone)}
      </li>)}</ul>
    </details>}
    {!workout.exercises.length && <p className={card + ' ' + muted}>{active ? 'Add an exercise to begin logging sets.' : 'No exercises were recorded.'}</p>}
    {workout.exercises.length > 0 && <div className={'grid min-w-0 items-start gap-3 ' + (active ? 'grid-cols-[repeat(auto-fit,minmax(min(100%,31rem),1fr))]' : '')}>
      {workout.exercises.map((lift, index) => <LiftCard key={lift.id} workout={workout} lift={lift} snapshot={snapshot} index={index} startRest={startRest} openExercise={openExercise} />)}
    </div>}
    <footer className={(active ? 'sticky bottom-19 z-30 lg:bottom-0 ' : '') + 'flex flex-wrap items-center justify-between gap-2 rounded-xl border border-outline-variant/40 bg-surface p-2 dark:border-dark-outline-variant dark:bg-dark-background'}>
      <button className={primary + ' max-sm:px-2'} onClick={() => setPanel('add')}><WorkoutIcon name="add" />Add exercise</button>
      {active && <>
        <div className={'flex flex-wrap items-center gap-1 ' + (remaining !== null ? 'max-sm:order-first max-sm:w-full max-sm:justify-center' : '')} aria-label="Rest timer">
          {remaining === null ? <button className={button + ' max-sm:px-2'} aria-label="Rest timer" onClick={() => startRest(snapshot.settings.rest_seconds)}>
            <span>Rest<span className="max-sm:hidden"> timer</span></span></button> : <>
            <span className="px-1 text-sm font-semibold tabular-nums" aria-label="Rest time remaining">{remaining ? clockLabel(remaining) : 'Rest complete'}</span>
            <button className={button + ' px-2'} aria-label="Subtract 15 seconds" onClick={() => setRest({ workout: workout.id, end: Math.max(Date.now(), restEnd! - 15000) })}>−15</button>
            <button className={button + ' px-2'} aria-label="Add 15 seconds" onClick={() => setRest({ workout: workout.id, end: Math.max(Date.now(), restEnd!) + 15000 })}>+15</button>
            <button className={button} onClick={() => setRest(null)}>Skip rest</button>
          </>}
        </div>
        <button className={recorded + ' max-sm:px-2'} aria-label="Finish workout" disabled={busy} onClick={() => void finish()}>
          <span>Finish<span className="max-sm:hidden"> workout</span></span></button>
      </>}
    </footer>
    {panel === 'add' && <Sheet title="Add exercises" onClose={() => setPanel(null)}>
      <ExercisePicker snapshot={snapshot} workout={workout} close={() => setPanel(null)} />
    </Sheet>}
    {(panel === 'details' || summary) && <Sheet title={summary ? 'Workout summary' : 'Edit workout details'} onClose={() => { setPanel(null); setSummary(false) }}>
      {summary && <WorkoutSummary workout={workout} unit={snapshot.settings.unit} />}
      <WorkoutDetails workout={workout} save={async details => {
        if (!Object.keys(details).length || await store.submit({ action: 'update', workout: workout.id, ...details }, undefined, detailsFrom)) { setPanel(null); setSummary(false) }
      }} />
    </Sheet>}
    {panel && typeof panel === 'object' && <Sheet title="Discard workout?" onClose={() => setPanel(null)}>
      <p className={muted}>Its exercises, sets, and notes will be deleted. Choose what happens to its recorded time.</p>
      <DeletedWork><WorkoutContents workout={panel.workout} snapshot={panel.discardFrom} /></DeletedWork>
      <div className="flex flex-wrap gap-2">
        {[false, true].map(deleteTime => <button className={button + ' text-error'} key={String(deleteTime)} onClick={async () => {
          if (await store.submit({ action: 'discard', workout: workout.id, delete_time: deleteTime }, undefined, panel.discardFrom)) {
            if (rest?.workout === workout.id) setRest(null)
            close()
          }
        }}>{deleteTime ? 'Discard and delete time' : 'Discard and keep time'}</button>)}
      </div>
    </Sheet>}
    {panel === 'recover' && <Sheet title={other && workout.status !== 'detached' ? 'Merge interrupted workout' : 'Reconnect recorded time'} onClose={() => setPanel(null)}>
      {other && workout.status !== 'detached' ? <div className="grid gap-3">
        <p className={muted}>Merge this workout with the active {other.name}?</p>
        <button className={primary} onClick={async () => {
          if (await store.submit({ action: 'merge', workout: workout.id, other: other.id })) setPanel(null)
        }}>Merge workouts</button>
      </div> : <div className="grid gap-3">
        <Field label="Attach recorded time"><select className={input} value={attach} onChange={event => setAttach(event.target.value)}>
          <option value="">Choose a recorded session</option>
          {attachable.map(item => <option value={item.activity ?? ''} key={item.id}>{item.name} · {recordDate(item.intervals[0].start, snapshot.timezone)}</option>)}
        </select></Field>
        <button className={primary} disabled={!attach} onClick={async () => {
          if (await store.submit({ action: 'relink', workout: workout.id, attach: Number(attach) })) setPanel(null)
        }}>Attach to workout</button>
        <button className={button} onClick={async () => {
          if (await store.submit({ action: 'relink', workout: workout.id, restore_type: true })) setPanel(null)
        }}>Restore linked Task Type</button>
      </div>}
    </Sheet>}
  </section>
}

function WorkoutSummary({ workout, unit, seconds = workout.duration_seconds }: { workout: Workout; unit: Unit; seconds?: number }) {
  const volume = workoutVolume(workout)
  return <dl className="my-2 grid min-w-0 grow grid-cols-[1fr_1.3fr_0.65fr] divide-x divide-outline-variant/40 text-center text-base font-semibold tabular-nums sm:max-w-md sm:text-xl dark:divide-dark-outline-variant">
    <div><dt className={rowMeta}>Duration</dt><dd aria-label="Workout elapsed time" className="text-done dark:text-done-dark">{clockLabel(seconds)}</dd></div>
    <div><dt className={rowMeta}>Volume</dt><dd className="wrap-anywhere">{volume == null ? '—' : numberLabel(volume) + ' ' + unit}</dd></div>
    <div><dt className={rowMeta}>Sets</dt><dd>{completedSets(workout)}</dd></div>
  </dl>
}
