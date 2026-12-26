import { useEffect, useState } from 'react'
import { Link, Navigate, useSearchParams } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import { activityTimeValue, resolveActivityTime, type ActivityTimeValue } from '../activity/activityTime'
import { ActivityTimeField } from '../activity/ActivityTimeField'
import { ExerciseList } from './ExercisePicker'
import { ExerciseHistory } from './ExerciseHistory'
import { canRepeat, dateKey, exerciseUsage } from './workoutPresentation'
import { Field, Sheet, WorkoutIcon, WorkoutSyncStatus } from './WorkoutControls'
import { button, input, muted, primary, recorded } from './workoutStyles'
import { CompareWorkouts, WorkoutHistory, WorkoutOverview } from './WorkoutHistory'
import { WorkoutSession } from './WorkoutSession'
import { WorkoutSettingsForm } from './WorkoutSettings'
import { dayLabel, workoutsByDate, type Snapshot, type Workout } from './workoutModel'
import { useWorkouts } from './useWorkouts'

type Tab = 'overview' | 'history' | 'exercises'
const tabs: { id: Tab; label: string }[] = [
  { id: 'overview', label: 'Overview' }, { id: 'history', label: 'History' }, { id: 'exercises', label: 'Exercises' },
]
type Panel = { kind: 'start'; repeat?: Workout; resume?: Workout }
  | { kind: 'compare'; workout: Workout }
  | { kind: 'settings' | 'historical' }

export function WorkoutsPage() {
  const [params, setParams] = useSearchParams()
  const [wide, setWide] = useState(() => window.matchMedia?.('(min-width: 80rem)').matches ?? false)
  useEffect(() => {
    const media = window.matchMedia?.('(min-width: 80rem)')
    const resize = () => setWide(media.matches)
    media?.addEventListener('change', resize)
    return () => media?.removeEventListener('change', resize)
  }, [])
  const { snapshot, active } = useWorkouts()
  const [panel, setPanel] = useState<Panel | null>(null)
  const exercise = params.get('exercise')
  const explicit = params.get('workout')
  const linked = explicit ? snapshot?.workouts[explicit] : undefined
  const tab = tabs.find(item => item.id === params.get('view'))?.id ?? (linked && linked.status !== 'active' ? 'history' : 'overview')
  const selected = explicit ?? (!params.has('browse') && tab === 'overview' ? active?.id : undefined)
  const dayParam = params.get('day') ?? ''
  const day = /^\d{4}-\d{2}-\d{2}$/.test(dayParam) && Number.isFinite(Date.parse(dayParam))
    && new Date(dayParam).toISOString().slice(0, 10) === dayParam ? dayParam : ''
  const openWorkout = (id: string) => setParams({ view: snapshot?.workouts[id]?.status === 'active' ? 'overview' : 'history', workout: id, ...(day && { day }) })
  const showTab = (id: Tab) => setParams({ view: id, browse: '1' })
  const close = () => setPanel(null)
  if (!snapshot) return <Layout><WorkoutSyncStatus /><p role="status" className={muted}>Loading Workouts…</p></Layout>
  if (!snapshot.enabled) return <Navigate to="/settings#settings-plugins" replace />
  const workout = selected ? snapshot.workouts[selected] : undefined
  const start = (repeat?: Workout, resume?: Workout) => setPanel({ kind: 'start', repeat, resume })
  const openExercise = (id: string) => {
    setParams({ view: 'exercises', exercise: id, browse: '1' })
    if (!wide) window.scrollTo({ top: 0 })
  }
  const showHistory = (date?: string) => setParams({ view: 'history', browse: '1', ...(date && { day: date }) })
  const addPast = () => setPanel({ kind: 'historical' })
  const pastDay = day && day < dateKey(new Date().toISOString(), snapshot) ? day : ''
  const libraryId = exercise && Object.hasOwn(snapshot.library, exercise) ? exercise : undefined
  const progressId = libraryId ?? (wide && tab === 'exercises' ? exerciseUsage(snapshot).keys().next().value : undefined)

  return <Layout mainClassName="mx-auto w-full max-w-[76rem] px-3 py-4 sm:px-6 sm:py-5">
    <header className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h1 className="font-headline text-2xl font-medium tracking-tight">Workouts</h1>
      <div className="flex flex-wrap items-center gap-1.5">
        {!workout && !active && tab === 'overview' && <button className={primary} onClick={() => start()}>
          <WorkoutIcon name="add" />Start workout</button>}
        {active && active.id !== selected && tab !== 'overview' && <button className={recorded} onClick={() => openWorkout(active.id)}><WorkoutIcon name="play_arrow" />Open workout</button>}
        {!workout && tab === 'history' && <button className={active ? button : primary} onClick={addPast}><WorkoutIcon name="calendar_add_on" />Log past workout</button>}
        <button className={button + ' w-10'} aria-label="Workout settings" onClick={() => setPanel({ kind: 'settings' })}><WorkoutIcon name="settings" /></button>
      </div>
    </header>
    <div role="tablist" aria-label="Workouts view" className="mb-5 flex gap-1 border-b border-outline-variant/40 dark:border-dark-outline-variant">
      {tabs.map((item, index) => <button
        className={'min-h-11 flex-1 border-b-2 px-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-accent sm:flex-none sm:px-5 ' +
          (item.id === tab ? 'border-accent text-accent dark:border-accent-dark dark:text-accent-dark'
            : 'border-transparent text-on-surface-variant hover:bg-surface-container-low dark:text-dark-on-surface-variant dark:hover:bg-dark-surface-container')}
        role="tab" aria-selected={item.id === tab} tabIndex={item.id === tab ? 0 : -1}
        id={'workouts-' + item.id} aria-controls="workout-content" key={item.id} onClick={() => showTab(item.id)}
        onKeyDown={event => {
          const next = { ArrowLeft: (index + tabs.length - 1) % tabs.length, ArrowRight: (index + 1) % tabs.length, Home: 0, End: tabs.length - 1 }[event.key]
          if (next === undefined) return
          event.preventDefault()
          document.getElementById('workouts-' + tabs[next].id)?.focus()
          showTab(tabs[next].id)
        }}>{item.label}</button>)}
    </div>
    <WorkoutSyncStatus />
    <div role="tabpanel" tabIndex={0} id="workout-content" aria-labelledby={'workouts-' + tab}>
      {selected && !workout && <p role="status" className={muted + ' my-3'}>This workout is unavailable.</p>}
      {tab === 'exercises' && <div className={progressId ? 'grid items-start gap-5 xl:grid-cols-[23rem_minmax(0,1fr)]' : ''}>
        <div className={libraryId ? 'hidden xl:block' : ''}>
          <ExerciseList snapshot={snapshot} selected={progressId} open={openExercise} />
        </div>
        {progressId && <div className="min-w-0">
          <ExerciseHistory key={progressId} snapshot={snapshot} exercise={progressId} openWorkout={openWorkout} close={() => showTab('exercises')} />
        </div>}
      </div>}
      {tab === 'overview' && !workout && <WorkoutOverview snapshot={snapshot} workout={active} start={start}
        open={openWorkout} showHistory={showHistory} addPast={addPast} />}
      {(workout || tab === 'history') && <div className={workout && tab === 'history'
        ? 'grid min-w-0 gap-4 xl:grid-cols-[minmax(16rem,22rem)_minmax(0,1fr)]' : 'grid min-w-0 gap-4'}>
        {tab === 'history' && <div className={workout ? 'hidden xl:block' : ''}>
          <WorkoutHistory snapshot={snapshot} selected={selected} day={day} setDay={showHistory} open={openWorkout} />
        </div>}
        {workout && <WorkoutSession key={workout.id} snapshot={snapshot} workout={workout} close={() => tab === 'history' ? showHistory(day) : showTab(tab)}
          pin={() => { if (!explicit) setParams({ view: tab, workout: workout.id }, { replace: true }) }} start={start} compare={workout => setPanel({ kind: 'compare', workout })} openExercise={openExercise} />}
      </div>}
    </div>
    {panel?.kind === 'settings' && <Sheet title="Workout settings" onClose={close}><WorkoutSettingsForm snapshot={snapshot} close={close} /></Sheet>}
    {panel?.kind === 'start' && <Sheet title={panel.resume ? 'Resume workout' : 'Start workout'} onClose={close}>
      <StartWorkout snapshot={snapshot} repeat={panel.repeat} resume={panel.resume} onSaved={id => {
        setParams({ view: 'overview', workout: id }); close()
      }} />
    </Sheet>}
    {panel?.kind === 'historical' && <Sheet title="Log past workout" onClose={close}>
      <HistoricalWorkout snapshot={snapshot} day={pastDay} onSaved={id => { setParams({ view: 'history', workout: id }); close() }} />
    </Sheet>}
    {panel?.kind === 'compare' && <Sheet title="Compare workouts" onClose={close}>
      <CompareWorkouts snapshot={snapshot} workout={snapshot.workouts[panel.workout.id] ?? panel.workout} />
    </Sheet>}
  </Layout>
}

function TypeField({ snapshot, value, change }: {
  snapshot: Snapshot; value: string; change: (id: string) => void
}) {
  const roots = snapshot.types.filter(type => snapshot.settings.task_type_ids.includes(type.id))
  const paths = snapshot.types.filter(type => roots.some(root => root.id === type.id || type.name.startsWith(root.name + '/')))
  return <Field label="Task Type">
    <select className={input} value={value} onChange={event => change(event.target.value)}>
      {paths.map(type => <option key={type.id} value={type.id}>{type.name}</option>)}
    </select>
  </Field>
}

function StartWorkout({ snapshot, repeat, resume, onSaved }: {
  snapshot: Snapshot; repeat?: Workout; resume?: Workout; onSaved: (id: string) => void
}) {
  const { context, active } = useWorkouts()
  const latest = workoutsByDate(snapshot)
  const [repeatId, setRepeat] = useState(repeat?.id ?? '')
  const [resumeId, setResume] = useState(resume?.id ?? '')
  const [name, setName] = useState(repeat?.name ?? resume?.name ?? '')
  const [typeId, setTypeId] = useState(String(snapshot.settings.task_type_ids[0] ?? ''))
  const [planId, setPlanId] = useState('')
  const [switchTarget, setSwitchTarget] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const resumable = latest.filter(item => item.resumable)
  const repeatable = latest.filter(canRepeat)
  const plan = !resumeId && snapshot.plans.find(plan => String(plan.id) === planId)
  const merge = active && resumeId && active.id !== resumeId

  async function submit() {
    if (!context || saving || (active && !merge)) return
    if (!merge && snapshot.current != null && switchTarget !== snapshot.current) {
      setSwitchTarget(snapshot.current)
      return
    }
    setSaving(true)
    const selectedType = resumeId ? snapshot.workouts[resumeId]?.task_type_id ?? Number(typeId) : Number(typeId)
    try {
      const id = await context.store.submit(merge
        ? { action: 'merge', workout: resumeId, other: active.id }
        : {
          action: 'start', name: name.trim() || 'Workout', expected_current: snapshot.current,
          ...(plan ? { planned_block_id: plan.id, task_type_id: plan.task_type_id } : selectedType ? { task_type_id: selectedType } : {}),
          ...(resumeId ? { resume: resumeId } : repeatId ? { repeat: repeatId } : {}),
        })
      if (id) onSaved(resumeId || id)
    } finally { setSaving(false) }
  }
  return <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void submit() }}>
    {active && !merge && <Link className={primary} to={'/workouts?workout=' + encodeURIComponent(active.id)} onClick={() => onSaved(active.id)}>Open active workout</Link>}
    {!resumeId && <>
      <div className="flex flex-wrap gap-2">
        {snapshot.settings.names.map(shortcut => <button key={shortcut} type="button" aria-pressed={name === shortcut && !repeatId && !planId}
          className={name === shortcut && !repeatId && !planId ? primary : button} onClick={() => { setPlanId(''); setName(shortcut); setRepeat('') }}>{shortcut}</button>)}
        <button type="button" className={button} onClick={() => { setPlanId(''); setName(''); setRepeat('') }}>Empty workout</button>
      </div>
      <Field label="Workout name"><input className={input} maxLength={100} placeholder="Workout" value={name} onChange={event => setName(event.target.value)} /></Field>
      {repeatable.length > 0 && <Field label="Repeat previous exercises"><select className={input} value={repeatId} onChange={event => {
        const id = event.target.value
        setRepeat(id)
        if (id) setName(snapshot.workouts[id].name)
      }}>
        <option value="">Start empty</option>{repeatable.map(item => <option key={item.id} value={item.id}>{item.name} · {dayLabel(item.start, snapshot.timezone)}</option>)}
      </select></Field>}
      {snapshot.plans.length > 0 && <Field label="Matching Planned Block"><select className={input} value={planId} onChange={event => {
        const id = event.target.value
        setPlanId(id)
        const match = snapshot.plans.find(item => String(item.id) === id)
        if (match) setName(match.name)
      }}>
        <option value="">No Planned Block</option>{snapshot.plans.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></Field>}
      {!plan && <TypeField snapshot={snapshot} value={typeId} change={setTypeId} />}
    </>}
    {resumable.length > 0 && <Field label="Resume interrupted workout"><select className={input} value={resumeId} onChange={event => setResume(event.target.value)}>
      <option value="">Start new workout</option>{resumable.map(item => <option value={item.id} key={item.id}>{item.name} · {dayLabel(item.start, snapshot.timezone)}</option>)}
    </select></Field>}
    {switchTarget !== null && <p role="alert" className="rounded-lg bg-warn-surface p-3 text-sm text-warn dark:bg-warn-dark-surface dark:text-warn-dark">
      {snapshot.current !== switchTarget ? 'The Current Activity changed. Confirm the new activity before switching.' : 'Starting this workout will stop the Current Activity.'}
    </p>}
    <button className={recorded} disabled={saving || Boolean(active && !merge)}>
      {merge ? 'Merge with active workout' : switchTarget !== null && snapshot.current === switchTarget ? 'Switch and start workout' : resumeId ? 'Resume workout' : 'Start workout'}
    </button>
  </form>
}

function HistoricalWorkout({ snapshot, day, onSaved }: { snapshot: Snapshot; day: string; onSaved: (id: string) => void }) {
  const { context } = useWorkouts()
  const [name, setName] = useState('')
  const [typeId, setTypeId] = useState(String(snapshot.settings.task_type_ids[0] ?? ''))
  const [start, setStart] = useState<ActivityTimeValue>(() => day ? { local: day + 'T09:00' } : activityTimeValue(new Date(Date.now() - 3600000).toISOString(), snapshot.timezone))
  const [end, setEnd] = useState<ActivityTimeValue>(() => day ? { local: day + 'T10:00' } : activityTimeValue(new Date().toISOString(), snapshot.timezone))
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  return <form className="grid gap-3" onSubmit={async event => {
    event.preventDefault()
    if (!context || saving) return
    setError('')
    setSaving(true)
    try {
      const startAt = resolveActivityTime(start, snapshot.timezone)
      const endAt = resolveActivityTime(end, snapshot.timezone)
      if (Date.parse(startAt) >= Date.parse(endAt) || Date.parse(endAt) > Date.now()) throw new Error('Choose a completed time range with an end after its start.')
      const id = await context.store.submit({ action: 'historical', name: name.trim() || 'Workout', start: startAt, end: endAt,
        ...(typeId && { task_type_id: Number(typeId) }) })
      if (id) onSaved(id)
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Choose a completed time range.') }
    finally { setSaving(false) }
  }}>
    <Field label="Workout name"><input className={input} maxLength={100} value={name} onChange={event => setName(event.target.value)} /></Field>
    <TypeField snapshot={snapshot} value={typeId} change={setTypeId} />
    <ActivityTimeField label="Start" timezone={snapshot.timezone} value={start} onChange={setStart} />
    <ActivityTimeField label="End" timezone={snapshot.timezone} value={end} onChange={setEnd} />
    {error && <p role="alert">{error}</p>}
    <button className={recorded} disabled={saving}>Save past workout</button>
  </form>
}
