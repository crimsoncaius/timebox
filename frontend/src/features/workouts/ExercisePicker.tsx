import { useEffect, useMemo, useRef, useState } from 'react'
import { Field, Sheet, WorkoutIcon } from './WorkoutControls'
import { actionLink, button, card, input, listRow, muted, primary, rowMeta, rows, sectionHeading, selectedRow } from './workoutStyles'
import { canRepeat, exerciseUsage } from './workoutPresentation'
import { dayLabel, modes, workoutsByDate, type Exercise, type Snapshot, type Workout } from './workoutModel'
import { useWorkouts } from './useWorkouts'

export function ExercisePicker({ snapshot, workout, open, close, current }: {
  snapshot: Snapshot; workout?: Workout; current?: string; open?: (id: string) => void; close?: () => void
}) {
  const { context } = useWorkouts()
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('name')
  const [equipment, setEquipment] = useState('')
  const [muscle, setMuscle] = useState('')
  const [selected, setSelected] = useState<string[]>([])
  const [creating, setCreating] = useState(false)
  const [saving, setSaving] = useState(false)
  const [filterOpen, setFilterOpen] = useState(false)
  const filterCount = Number(Boolean(equipment)) + Number(Boolean(muscle))
  const usage = useMemo(() => exerciseUsage(snapshot), [snapshot])
  const pressed = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    if (!current && pressed.current) {
      pressed.current.focus({ preventScroll: true })
      pressed.current.scrollIntoView({ block: 'nearest' })
      pressed.current = null
    }
  }, [current])
  function clearFilters() {
    setEquipment('')
    setMuscle('')
    setOrder('name')
    setQuery('')
  }
  const added = new Set(workout?.exercises.map(lift => lift.id))
  const all = Object.entries(snapshot.library)
  const matched = all.filter(([id, exercise]) => !added.has(id)
    && (!equipment || exercise.equipment === equipment)
    && (!muscle || exercise.muscle === muscle)
    && (order === 'name' || usage.has(id))
    && [exercise.name, ...exercise.aliases].some(value => value.toLowerCase().includes(query.trim().toLowerCase())))
  const byName = (a: [string, Exercise], b: [string, Exercise]) => a[1].name.localeCompare(b[1].name)
  matched.sort((a, b) => {
    if (order === 'recent') return Date.parse(usage.get(b[0])!.latest) - Date.parse(usage.get(a[0])!.latest) || byName(a, b)
    if (order === 'frequent') return usage.get(b[0])!.sessions - usage.get(a[0])!.sessions || byName(a, b)
    return byName(a, b)
  })
  const previous = workout && workoutsByDate(snapshot).find(item => item.id !== workout.id && canRepeat(item)
    && Date.parse(item.start) < Date.parse(workout.start) && item.name.toLocaleLowerCase() === workout.name.toLocaleLowerCase())
  const suggested = previous?.exercises.filter(lift => lift.metrics.count > 0)
    .map(lift => lift.id).filter(id => !added.has(id) && snapshot.library[id]) ?? []
  const toggle = (id: string) => setSelected(rows => rows.includes(id) ? rows.filter(row => row !== id) : [...rows, id])

  async function add() {
    if (!context || !workout || saving) return
    setSaving(true)
    try {
      if (await context.store.submit({ action: 'add', workout: workout.id, exercises: selected })) close?.()
    } finally { setSaving(false) }
  }

  return <div className="grid gap-3">
    {!workout && <div className="flex flex-wrap items-center justify-between gap-1">
      <h2 className={sectionHeading}>Library <span className={muted}>({matched.length})</span></h2>
      <button className={actionLink} onClick={() => setCreating(true)}><WorkoutIcon name="add" />Create exercise</button>
    </div>}
    <div className="flex items-center gap-2">
      <label className="relative min-w-0 flex-1">
        <span className={muted + ' pointer-events-none absolute inset-y-0 left-3 flex items-center'}><WorkoutIcon name="search" /></span>
        <input className={input + ' w-full pl-10'} type="search" aria-label="Search exercises" placeholder="Search exercises" value={query} onChange={event => setQuery(event.target.value)} />
      </label>
      <button type="button" className={filterCount ? primary : button} aria-expanded={filterOpen} onClick={() => setFilterOpen(!filterOpen)}>
        <WorkoutIcon name="tune" />Filters{filterCount > 0 && ' (' + filterCount + ')'}
      </button>
    </div>
    <div role="group" aria-label="Exercise usage" className="grid grid-cols-3 rounded-lg bg-surface-container-low p-1 dark:bg-dark-surface-container">
      {[['name', 'All'], ['recent', 'Recent'], ['frequent', 'Frequent']].map(([key, label]) =>
        <button key={key} aria-pressed={order === key} onClick={() => setOrder(key)}
          className={'min-h-9 rounded-md text-sm focus-visible:outline-2 focus-visible:outline-accent ' + (order === key
            ? 'bg-surface-container-lowest font-semibold text-accent dark:bg-dark-surface-container-high dark:text-accent-dark' : '')}>
          {label}
        </button>)}
    </div>
    {filterOpen && <div className="grid grid-cols-2 gap-2">
      <select className={input} aria-label="Equipment" value={equipment} onChange={event => setEquipment(event.target.value)}>
        <option value="">All equipment</option>{[...new Set(all.map(([, exercise]) => exercise.equipment))].filter(Boolean).sort().map(value => <option key={value}>{value}</option>)}
      </select>
      <select className={input} aria-label="Muscle" value={muscle} onChange={event => setMuscle(event.target.value)}>
        <option value="">All muscles</option>{[...new Set(all.map(([, exercise]) => exercise.muscle))].filter(Boolean).sort().map(value => <option key={value}>{value}</option>)}
      </select>
      {filterCount > 0 && <button className={actionLink + ' col-span-2 justify-self-end'} onClick={() => { setEquipment(''); setMuscle('') }}>Clear filters</button>}
    </div>}
    {suggested.length > 0 && <div className={card}><h3 className="mb-2 text-sm font-semibold">From your last {workout?.name}</h3>
      <div className="flex flex-wrap gap-2">{suggested.map(id => <button className={button} aria-pressed={selected.includes(id)} key={id}
        onClick={() => toggle(id)}>{snapshot.library[id].name}</button>)}</div>
    </div>}
    {!matched.length && <div className="py-4 text-center">
      <p className={muted}>{!query && !filterCount && order !== 'name' ? 'No exercises logged yet.' : 'No matching exercises.'}</p>
      {(!!query || !!filterCount || order !== 'name') && <button className={actionLink} onClick={clearFilters}>Show all exercises</button>}
    </div>}
    <ul className={workout ? 'grid max-h-[35dvh] gap-1 overflow-y-auto' : rows + (current ? ' xl:max-h-[max(20rem,calc(100dvh-25rem))] xl:overflow-y-auto' : ' sm:grid sm:grid-cols-2 sm:gap-x-5 xl:grid-cols-3')}>
      {matched.map(([id, exercise]) => <li key={id}>
        {workout ? <label className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg p-2 hover:bg-surface-container-low dark:hover:bg-dark-surface-container">
          <input type="checkbox" checked={selected.includes(id)} onChange={() => toggle(id)} />
          <span className="min-w-0"><span className="block text-sm font-medium">{exercise.name}</span><span className={muted}>{exercise.equipment} · {exercise.mode}</span></span>
        </label> : <button className={listRow + ' scroll-my-24' + (current === id ? selectedRow : '')}
          aria-current={current === id || undefined} onClick={event => { pressed.current = event.currentTarget; open?.(id) }}>
          <span className="min-w-0 flex-1 wrap-anywhere"><span className="block font-semibold">{exercise.name}</span>
            <span className={rowMeta}>{[exercise.equipment, exercise.muscle].filter(Boolean).join(' · ')}</span>
            {usage.has(id) && order !== 'frequent' && <span className={rowMeta + ' block'}>Last used {dayLabel(usage.get(id)!.latest, snapshot.timezone)}</span>}
          </span>
          {order === 'frequent' && <span className={rowMeta}>{usage.get(id)!.sessions} {usage.get(id)!.sessions === 1 ? 'session' : 'sessions'}</span>}
          <span className={muted + ' flex'}><WorkoutIcon name="chevron_right" /></span>
        </button>}
      </li>)}
    </ul>
    {workout && <div className="flex flex-wrap justify-between gap-2">
      <button className={button} onClick={() => setCreating(true)}>Create exercise</button>
      <button className={primary} disabled={!selected.length || saving} onClick={() => void add()}>
        Add {selected.length || ''} {selected.length === 1 ? 'exercise' : 'exercises'}
      </button>
    </div>}
    {creating && <Sheet title="Create exercise" onClose={() => setCreating(false)}>
      <CreateExercise onCreate={id => {
        setCreating(false)
        if (workout) {
          setSelected(previous => [...previous, id])
          clearFilters()
        } else open?.(id)
      }} />
    </Sheet>}
  </div>
}

function CreateExercise({ onCreate }: { onCreate: (id: string) => void }) {
  const { context } = useWorkouts()
  const [exercise, setExercise] = useState<Exercise>({ name: '', equipment: '', muscle: '', aliases: [], mode: 'total' })
  const [saving, setSaving] = useState(false)
  return <form className="grid gap-3" onSubmit={async event => {
    event.preventDefault()
    if (!context || saving) return
    setSaving(true)
    try {
      const id = await context.store.submit({ action: 'create', custom: {
        ...exercise, name: exercise.name.trim(), equipment: exercise.equipment.trim(), muscle: exercise.muscle.trim(),
        aliases: exercise.aliases.map(value => value.trim()).filter(Boolean),
      } })
      if (id) onCreate(id)
    } finally { setSaving(false) }
  }}>
    <Field label="Exercise name"><input className={input} required maxLength={100} value={exercise.name} onChange={event => setExercise({ ...exercise, name: event.target.value })} /></Field>
    <Field label="Equipment"><input className={input} required maxLength={80} value={exercise.equipment} onChange={event => setExercise({ ...exercise, equipment: event.target.value })} /></Field>
    <Field label="Muscle"><input className={input} maxLength={80} value={exercise.muscle} onChange={event => setExercise({ ...exercise, muscle: event.target.value })} /></Field>
    <Field label="Aliases (comma separated)"><input className={input} value={exercise.aliases.join(',')} onChange={event => setExercise({ ...exercise, aliases: event.target.value.split(',') })} /></Field>
    <Field label="Measurement"><select className={input} value={exercise.mode} onChange={event => setExercise({ ...exercise, mode: event.target.value as Exercise['mode'] })}>
      {modes.map(mode => <option key={mode} value={mode}>{mode}</option>)}
    </select></Field>
    <button className={primary} disabled={saving || !exercise.name.trim() || !exercise.equipment.trim()}>Create exercise</button>
  </form>
}

export function ExerciseList({ snapshot, open, selected }: { snapshot: Snapshot; open: (id: string) => void; selected?: string }) {
  return <section aria-label="Exercise library" className={card + ' min-w-0'}>
    <ExercisePicker snapshot={snapshot} open={open} current={selected} />
  </section>
}
