import { useState } from 'react'
import { buildMonthGridUTC, formatMonthYearUTC, shiftMonth } from '../history/historyCalendar'
import { Field, WorkoutIcon } from './WorkoutControls'
import { actionLink, button, card, input, listRow, muted, rowMeta, rows, sectionHeading, selectedRow } from './workoutStyles'
import { clockLabel, dayLabel, durationLabel, elapsed, numberLabel, setLabel, workoutsByDate, type Metrics, type Snapshot, type Workout } from './workoutModel'
import { completedSets, dateKey, dayOffset, quickRepeats, recordDate, topSet, weekOf, workoutVolume } from './workoutPresentation'
import { useWorkoutClock } from './useWorkouts'

const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const shortDay = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', timeZone: 'UTC' })
const fullDay = new Intl.DateTimeFormat(undefined, { dateStyle: 'full', timeZone: 'UTC' })
const countLabel = (n: number, noun: string) => n + ' ' + noun + (n === 1 ? '' : 's')

function SessionPreview({ workout, snapshot }: { workout: Workout; snapshot: Snapshot }) {
  const lifts = workout.exercises.filter(lift => lift.metrics.count > 0)
  if (!lifts.length) return null
  const volume = workoutVolume(workout)
  const records = lifts.reduce((total, lift) => total + lift.records.length, 0)
  return <span className="mt-3 block">
    <span className={rowMeta + ' mb-1 flex justify-between font-medium'}><span>Exercise</span><span>Top set</span></span>
    {lifts.slice(0, 3).map(lift => {
      const exercise = snapshot.library[lift.id]
      const best = exercise && topSet(lift.sets, exercise.mode)
      return <span key={lift.id} className="flex justify-between gap-3 py-0.5 tabular-nums">
        <span className="min-w-0 wrap-anywhere"><span className={muted}>{lift.metrics.count} × </span>{exercise?.name ?? lift.id}</span>
        <span className="max-w-[48%] shrink-0 text-right font-medium">{best ? setLabel(best, exercise, true) : '—'}</span>
      </span>
    })}
    {lifts.length > 3 && <span className={rowMeta}>+{lifts.length - 3} more</span>}
    {(volume != null || records > 0) && <span className={rowMeta + ' mt-2 flex flex-wrap items-center gap-x-4'}>
      {volume != null && <span className="inline-flex items-center gap-1"><WorkoutIcon name="fitness_center" />{numberLabel(volume)} {snapshot.settings.unit} volume</span>}
      {records > 0 && <span className="inline-flex items-center gap-1 font-medium text-done dark:text-done-dark"><WorkoutIcon name="trophy" />{countLabel(records, 'record')}</span>}
    </span>}
  </span>
}

function WorkoutList({ workouts, snapshot, selected, open, preview }: {
  workouts: Workout[]; snapshot: Snapshot; selected?: string; open: (id: string) => void; preview?: boolean
}) {
  return <ul className={rows}>
    {workouts.map(workout => <li key={workout.id}>
      <button aria-current={selected === workout.id ? 'true' : undefined} onClick={() => open(workout.id)}
        className={listRow + (selected === workout.id ? selectedRow : '')}>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-3">
            <span className="min-w-0 flex-1">
              <span className="block font-semibold wrap-anywhere">{workout.name}</span>
              <span className={rowMeta}>{recordDate(workout.start, snapshot.timezone)}
                {workout.status === 'detached' && ' · Disconnected'}{workout.partial && ' · Partial'}</span>
            </span>
            <span className="shrink-0 text-right">
              <span className="block font-medium tabular-nums">{durationLabel(workout.duration_seconds)}</span>
              <span className={rowMeta}>{workout.exercises.length ? countLabel(completedSets(workout), 'set') : 'Time only'}</span>
            </span>
            <span className={muted + ' flex'}><WorkoutIcon name="chevron_right" /></span>
          </span>
          {preview && <SessionPreview workout={workout} snapshot={snapshot} />}
        </span>
      </button>
    </li>)}
  </ul>
}

function CalendarDay({ day, count, today, selected, weekday, choose }: {
  day: string; count: number; today: string; selected?: boolean; weekday?: string; choose: (day: string) => void
}) {
  const color = selected ? 'bg-accent text-on-accent dark:bg-accent-dark dark:text-on-accent-dark'
    : count ? 'bg-done-tint text-done dark:bg-done-dark-tint dark:text-done-dark'
    : 'hover:bg-surface-container dark:hover:bg-dark-surface-container-high'
  return <button type="button" disabled={day > today} aria-current={today === day ? 'date' : undefined} aria-pressed={selected}
    aria-label={fullDay.format(new Date(day)) + ', ' + countLabel(count, 'workout')}
    onClick={() => choose(day)}
    className={'flex w-full flex-col items-center justify-center rounded-lg text-sm tabular-nums disabled:opacity-45 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ' +
      (weekday ? 'min-h-16 gap-0.5 ' : 'min-h-10 pt-1 ') + color +
      (today === day ? ' ring-2 ring-inset ring-accent dark:ring-accent-dark' : '')}>
    {weekday && <span className="text-xs">{weekday}</span>}
    <span className={weekday ? 'text-base font-semibold' : 'font-medium'}>{Number(day.slice(-2))}</span>
    <span aria-hidden className={'size-1.5 rounded-full ' + (count ? 'bg-current' : '')} />
  </button>
}

export function WorkoutOverview({ snapshot, workout, start, open, showHistory, addPast }: {
  snapshot: Snapshot; workout?: Workout; start: (repeat?: Workout, resume?: Workout) => void; open: (id: string) => void
  showHistory: (day?: string) => void; addPast: () => void
}) {
  const now = useWorkoutClock()
  const today = dateKey(new Date(now).toISOString(), snapshot)
  const weekStart = weekOf(today)
  const days = weekdays.map((_, offset) => dayOffset(weekStart, offset))
  const workouts = workoutsByDate(snapshot)
  const thisWeek = workouts.filter(item => {
    const start = Date.parse(item.start)
    return Math.abs(now - start) < 8 * 86400000 && days.includes(dateKey(item.start, snapshot))
  })
  const recent = workouts.filter(item => item.status !== 'active')
  const repeats = workout ? [] : quickRepeats(recent)
  const interrupted = recent.find(item => item.resumable)
  const records = recent.flatMap(item => item.exercises.filter(lift => lift.records.length)
    .map(lift => ({ item, lift }))).slice(0, 5)
  const counts = new Map<string, number>()
  for (const session of thisWeek) {
    const day = dateKey(session.start, snapshot)
    counts.set(day, (counts.get(day) ?? 0) + 1)
  }
  const seconds = thisWeek.reduce((sum, item) => sum + elapsed(item, now), 0)
  const sets = thisWeek.reduce((sum, item) => sum + completedSets(item), 0)

  return <div className="grid gap-5">
    {workout ? <button className="flex w-full items-center gap-3 rounded-xl bg-done-tint px-4 py-3 text-left text-done dark:bg-done-dark-tint dark:text-done-dark"
      onClick={() => open(workout.id)}>
      <WorkoutIcon name="play_arrow" /><span className="min-w-0 flex-1 font-semibold wrap-anywhere">Open {workout.name}</span>
      <span className="text-sm tabular-nums">{clockLabel(elapsed(workout, now))} · {countLabel(completedSets(workout), 'set')}</span>
      <WorkoutIcon name="chevron_right" />
    </button> : interrupted && <button className={button + ' justify-self-start'} onClick={() => start(undefined, interrupted)}>
      <WorkoutIcon name="play_arrow" />Resume {interrupted.name}</button>}
    <section className={card + ' grid items-center gap-4 sm:p-5 xl:grid-cols-[1fr_1.12fr] xl:gap-10'}>
      <div>
        <div className="mb-4 flex items-center justify-between gap-2">
          <h2 className={sectionHeading}>This week</h2>
          <span className={rowMeta}>{shortDay.formatRange(new Date(days[0]), new Date(days[6]))}</span>
        </div>
        <dl className="grid grid-cols-[1fr_1.4fr_1fr] divide-x divide-outline-variant/35 dark:divide-dark-outline-variant">
          {[['Sessions', thisWeek.length], ['Duration', durationLabel(seconds)], ['Sets', sets]].map(([label, value]) =>
            <div key={label} className="flex flex-col-reverse items-center gap-1">
              <dt className={rowMeta}>{label}</dt>
              <dd className="font-headline text-xl font-semibold tracking-tight tabular-nums sm:text-3xl">{value}</dd>
            </div>)}
        </dl>
      </div>
      <div className="grid grid-cols-7 gap-1 sm:gap-2">
        {days.map((day, i) => <CalendarDay key={day} day={day} today={today} weekday={weekdays[i]}
          count={counts.get(day) ?? 0} choose={showHistory} />)}
      </div>
    </section>
    {repeats.length > 0 && <section aria-label="Quick repeat" className="min-w-0">
      <h2 className={sectionHeading + ' mb-2'}>Quick repeat</h2>
      <div className="grid gap-2 md:grid-cols-[repeat(auto-fit,minmax(min(100%,16rem),1fr))]">
        {repeats.map(item => {
          const names = item.exercises.map(lift => snapshot.library[lift.id]?.name ?? lift.id)
          return <button key={item.id} onClick={() => start(item)} aria-label={'Repeat ' + item.name + ' · ' + names.join(', ')}
            className={card + ' flex min-w-0 items-center gap-3 text-left hover:border-accent focus-visible:outline-2 focus-visible:outline-accent dark:hover:border-accent-dark'}>
            <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent-tint text-accent dark:bg-accent-dark-tint dark:text-accent-dark"><WorkoutIcon name="repeat" /></span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-semibold">{item.name}</span>
              <span className={rowMeta + ' flex gap-1'}><span className="line-clamp-2 wrap-anywhere">{names.slice(0, 2).join(' · ')}</span>
                {names.length > 2 && <span>+{names.length - 2}</span>}</span>
            </span>
            {repeats.length === 1 && <span className={rowMeta + ' hidden sm:block'}>Last performed {dayLabel(item.start, snapshot.timezone)}</span>}
            <span className="flex text-accent dark:text-accent-dark"><WorkoutIcon name="chevron_right" /></span>
          </button>
        })}
      </div>
    </section>}
    {!recent.length && !workout && <section className={card + ' py-10 text-center'}>
      <h2 className={sectionHeading}>Your first workout</h2>
      <p className={muted + ' mt-1'}>Start a session to track your sets, or log a workout you’ve already finished.</p>
      <button className={actionLink + ' mt-2'} onClick={addPast}><WorkoutIcon name="history" />Log past workout</button>
    </section>}
    {recent.length > 0 && <div className={'grid items-start gap-5 ' + (records.length ? 'lg:grid-cols-[1.25fr_1fr]' : '')}>
      <section className={card + ' pt-2'}>
        <div className="flex items-center justify-between gap-2"><h2 className={sectionHeading}>Recent workouts</h2>
          <button className={actionLink} onClick={() => showHistory()}>All history<WorkoutIcon name="arrow_forward" /></button></div>
        <WorkoutList workouts={recent.slice(0, 5)} snapshot={snapshot} open={open} />
      </section>
      {records.length > 0 && <section className={card + ' pt-2'}>
        <h2 className={sectionHeading + ' flex min-h-10 items-center'}>Recent records</h2>
        <ul className={rows}>{records.map(({ item, lift }) =>
          <li key={item.id + lift.id}><button className={listRow} onClick={() => open(item.id)}>
            <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-done-tint text-done dark:bg-done-dark-tint dark:text-done-dark"><WorkoutIcon name="trophy" /></span>
            <span className="min-w-0 flex-1 wrap-anywhere"><span className="block font-semibold">{snapshot.library[lift.id]?.name ?? lift.id}</span>
              <span className="block text-sm text-done dark:text-done-dark">{lift.records.join(' · ')}</span></span>
            <span className={rowMeta}>{shortDay.format(new Date(dateKey(item.start, snapshot)))}</span>
            <span className={muted + ' flex'}><WorkoutIcon name="chevron_right" /></span>
          </button></li>)}</ul>
      </section>}
    </div>}
  </div>
}

export function WorkoutHistory({ snapshot, selected, day, setDay, open }: {
  snapshot: Snapshot; selected?: string; day: string; setDay: (day: string) => void; open: (id: string) => void
}) {
  const today = dateKey(new Date().toISOString(), snapshot)
  const [month, setMonth] = useState(() => (day || (selected && snapshot.workouts[selected] ? dateKey(snapshot.workouts[selected].start, snapshot) : today)).slice(0, 7))
  const [year, monthNumber] = (day || month).slice(0, 7).split('-').map(Number)
  const workouts = workoutsByDate(snapshot).filter(workout => workout.status !== 'active')
  const group = new Map<string, Workout[]>()
  for (const item of workouts) {
    const key = dateKey(item.start, snapshot)
    if (!group.has(key)) group.set(key, [])
    group.get(key)!.push(item)
  }
  const visible = day ? group.get(day) ?? [] : workouts
  const grid = buildMonthGridUTC(year, monthNumber)
  while (!grid[grid.length - 7].inMonth) grid.splice(-7)
  function move(delta: number) {
    const next = shiftMonth(year, monthNumber, delta)
    setMonth(next.year + '-' + String(next.month).padStart(2, '0'))
    setDay('')
  }

  return <div className={'grid min-w-0 items-start gap-4 ' + (selected ? '' : 'md:grid-cols-[minmax(19rem,22rem)_minmax(0,1fr)]')}>
    <section aria-label="Workout calendar" className={card + ' p-3'}>
      <div className="mb-3 flex items-center justify-between gap-2">
        <button className={button + ' px-2'} aria-label="Previous month" onClick={() => move(-1)}><WorkoutIcon name="chevron_left" /></button>
        <h2 className="font-headline text-base font-semibold">{formatMonthYearUTC(year, monthNumber)}</h2>
        <button className={button + ' px-2'} disabled={(day || month).slice(0, 7) >= today.slice(0, 7)} aria-label="Next month" onClick={() => move(1)}><WorkoutIcon name="chevron_right" /></button>
      </div>
      <div className="grid grid-cols-7 gap-1">
        {weekdays.map(label => <span className={rowMeta + ' pb-1 text-center'} aria-hidden key={label}>{label}</span>)}
        {grid.map(({ iso, inMonth, dayOfMonth }) => inMonth
          ? <CalendarDay key={iso} day={iso} today={today} selected={iso === day}
            count={group.get(iso)?.length ?? 0} choose={() => setDay(day === iso ? '' : iso)} />
          : <span key={iso} aria-hidden className="grid min-h-10 place-content-center text-sm tabular-nums opacity-35">{dayOfMonth}</span>)}
      </div>
    </section>
    <section className={card + ' min-w-0'}>
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-1">
        <h2 className={sectionHeading}>{day ? dayLabel(day, 'UTC') : 'All workouts'} <span className={muted}>({visible.length})</span></h2>
        {day && <button className={actionLink} onClick={() => setDay('')}>Show all</button>}
      </div>
      {visible.length ? <WorkoutList workouts={visible} snapshot={snapshot} open={open} selected={selected} preview={!selected} />
        : <p className={muted + ' py-5'}>{day ? 'No workouts recorded on this day.' : 'No finished workouts yet.'}</p>}
    </section>
  </div>
}

const signed = (value: number) => (value > 0 ? '+' : '') + numberLabel(value)

const comparedMetrics: { key: 'count' | 'reps' | 'seconds' | 'max' | 'volume' | 'one_rm'; label: string; weighted?: boolean }[] = [
  { key: 'count', label: 'Sets' }, { key: 'reps', label: 'Reps' }, { key: 'seconds', label: 'Seconds' },
  { key: 'max', label: 'Max weight', weighted: true }, { key: 'volume', label: 'Volume', weighted: true }, { key: 'one_rm', label: 'Estimated 1RM', weighted: true },
]

export function CompareWorkouts({ snapshot, workout }: { snapshot: Snapshot; workout: Workout }) {
  const others = workoutsByDate(snapshot).filter(other => other.id !== workout.id)
  const [selected, setSelected] = useState(() => (others.find(other => other.name === workout.name) ?? others[0])?.id ?? '')
  const other = snapshot.workouts[selected]
  const [filter, setFilter] = useState('')
  const left = other && Date.parse(other.start) < Date.parse(workout.start) ? other : workout
  const right = other && left.id === other.id ? workout : other
  const shared = left.exercises.filter(entry => right?.exercises.some(row => row.id === entry.id))
  const onlyLeft = left.exercises.filter(entry => !right?.exercises.some(row => row.id === entry.id))
  const onlyRight = right?.exercises.filter(entry => !left.exercises.some(row => row.id === entry.id)) ?? []
  function measureLabel(value: number | null, unit: string) {
    return value === null ? '—' : numberLabel(value) + unit
  }

  return <div className="grid gap-3">
    {!others.length ? <p className={muted}>Record another workout to compare sessions.</p> : <>
      <Field label="Compare with"><select className={input} value={selected} onChange={event => { setSelected(event.target.value); setFilter('') }}>
        {others.map(item => <option value={item.id} key={item.id}>{item.name} · {recordDate(item.start, snapshot.timezone)}{item.partial ? ' · Partial' : ''}</option>)}
      </select></Field>
      {shared.length > 1 && <Field label="Compare exercise"><select className={input} value={filter} onChange={event => setFilter(event.target.value)}>
        <option value="">All matching exercises</option>
        {shared.map(entry => <option key={entry.id} value={entry.id}>{snapshot.library[entry.id]?.name ?? entry.id}</option>)}
      </select></Field>}
      {right && <div className="grid gap-2">
        <div className="grid grid-cols-2 gap-2 text-sm">
          {[left, right].map(item => <div key={item.id} className={card}><strong>{item.name}</strong><p className={muted}>{recordDate(item.start, snapshot.timezone)}{item.partial && ' · Partial'}</p>
            <p>{durationLabel(item.duration_seconds)} · {countLabel(completedSets(item), 'set')}</p></div>)}
        </div>
        <p className={muted}>Session change · {signed(right.duration_seconds - left.duration_seconds)} s · {signed(completedSets(right) - completedSets(left))} sets</p>
      </div>}
      {shared.filter(entry => !filter || filter === entry.id).map(entry => {
        const a = entry.metrics
        const b = right.exercises.find(row => row.id === entry.id)!.metrics
        return <section key={entry.id} className={card}>
          <h3 className={sectionHeading + ' mb-2'}>{snapshot.library[entry.id]?.name ?? entry.id}</h3>
          <table className="w-full text-left text-sm tabular-nums">
            <thead><tr className="text-xs"><th scope="col">Metric</th><th scope="col">Earlier</th><th scope="col">Later</th><th scope="col">Change</th></tr></thead>
            <tbody>{comparedMetrics.filter(item => a[item.key] || b[item.key]).map(({ key, label, weighted }) => {
              const earlier: Metrics[typeof key] = a[key]
              const later = b[key]
              const delta = earlier === null || later === null ? null : later - earlier
              const unit = weighted ? ' ' + snapshot.settings.unit : ''
              return <tr className="border-t border-outline-variant/25" key={key}>
                <th scope="row" className="py-1 font-medium">{label}</th><td>{measureLabel(earlier, unit)}</td><td>{measureLabel(later, unit)}</td>
                <td>{delta !== null && delta > 0 ? '+' : ''}{measureLabel(delta, unit)}</td>
              </tr>
            })}</tbody>
          </table>
        </section>
      })}
      {([['Only in earlier workout', onlyLeft], ['Only in later workout', onlyRight]] as const).filter(([, items]) => items.length).map(([label, items]) => <section className={card} key={label}>
        <h3 className="mb-2 text-sm font-semibold">{label}</h3>
        <ul className={muted}>{items.map(entry => <li key={entry.id}>{snapshot.library[entry.id]?.name ?? entry.id} · {entry.metrics.count} sets</li>)}</ul>
      </section>)}
    </>}
  </div>
}
