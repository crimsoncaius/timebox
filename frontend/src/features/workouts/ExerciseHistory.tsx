import { useState } from 'react'
import { Field, WorkoutIcon } from './WorkoutControls'
import { actionLink, card, input, listRow, muted, rowMeta, rows, sectionHeading } from './workoutStyles'
import { dayLabel, numberLabel, setLabel, workoutsByDate, type Snapshot, type Workout } from './workoutModel'
import { dateKey, progressMetrics, recordDate, weekOf } from './workoutPresentation'

const measures = {
  max: 'Max load', one_rm: 'Estimated 1RM', atWeight: 'Reps at weight', volume: 'Volume',
  reps: 'Reps', count: 'Sets', frequency: 'Frequency', seconds: 'Duration',
}
type Measure = keyof typeof measures
type ChartPoint = { workout: Workout; value: number; week?: string }

const periods = [
  [1, '1M', '1 month'], [3, '3M', '3 months'], [6, '6M', '6 months'], [12, '1Y', '1 year'], [0, 'All', 'All time'],
] as const

function revealMeasure(button: HTMLButtonElement) {
  button.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
}

function weeklyFrequency(points: ChartPoint[], snapshot: Snapshot) {
  const weeks = new Map<string, ChartPoint>()
  for (const point of points) {
    const week = weekOf(dateKey(point.workout.start, snapshot))
    weeks.set(week, { ...point, week, value: (weeks.get(week)?.value ?? 0) + 1 })
  }
  return [...weeks.values()]
}

export function ExerciseHistory({ snapshot, exercise, openWorkout, close }: {
  snapshot: Snapshot; exercise: string; openWorkout: (id: string) => void; close: () => void
}) {
  const lift = snapshot.library[exercise]
  const metrics = progressMetrics(lift.mode)
  const [months, setMonths] = useState(3)
  const [metric, setMetric] = useState<Measure>(metrics[0])
  const [weight, setWeight] = useState('')
  const history = workoutsByDate(snapshot).flatMap(workout => {
    if (workout.status === 'active') return []
    const entry = workout.exercises.find(item => item.id === exercise && item.metrics.count > 0)
    return entry ? [{ workout, entry }] : []
  })
  const lower = new Date(dateKey(new Date().toISOString(), snapshot))
  const localDay = lower.getUTCDate()
  lower.setUTCDate(1)
  lower.setUTCMonth(lower.getUTCMonth() - months)
  const monthEnd = new Date(Date.UTC(lower.getUTCFullYear(), lower.getUTCMonth() + 1, 0)).getUTCDate()
  lower.setUTCDate(Math.min(localDay, monthEnd))
  const dated = history.filter(({ workout }) => !months || dateKey(workout.start, snapshot) >= lower.toISOString().slice(0, 10))
  const weights = [...new Set(dated.flatMap(({ entry }) => Object.keys(entry.metrics.best)))].sort((a, b) => Number(b) - Number(a))
  const selectedWeight = weights.includes(weight) ? weight : weights[0] ?? ''
  const points: ChartPoint[] = dated.flatMap(({ workout, entry }) => {
    const value = metric === 'atWeight' ? entry.metrics.best[selectedWeight] : metric === 'frequency' ? 1 : entry.metrics[metric]
    return value == null ? [] : [{ workout, value: Number(value.toFixed(3)) }]
  }).reverse()
  const chartPoints = metric === 'frequency' ? weeklyFrequency(points, snapshot) : points
  const records = dated.filter(({ entry }) => entry.records.length > 0)

  return <section aria-label="Exercise progress" className="grid min-w-0 gap-4">
    <div className={card + ' grid min-w-0 gap-4'}>
      <div>
        <button className={actionLink + ' mb-2 xl:hidden'} onClick={close}><WorkoutIcon name="arrow_back" />Back to exercises</button>
        <h2 className="font-headline text-xl font-semibold tracking-tight wrap-anywhere">{lift.name}</h2>
        <p className={muted + ' wrap-anywhere'}>{[lift.equipment, lift.muscle].filter(Boolean).join(' · ')}</p>
      </div>
      {!history.length ? <p className={muted + ' py-6'}>Log a working set and finish the workout to see progress here.</p> : <>
        <div className="grid min-w-0 grid-cols-1 gap-2">
          <div role="group" aria-label="Period" className="grid w-full max-w-sm grid-cols-5 rounded-lg bg-surface-container-low p-1 dark:bg-dark-surface-container">
            {periods.map(([range, label, title]) => <button key={range} type="button" title={title}
              aria-pressed={months === range} onClick={() => setMonths(range)}
              className={'min-h-9 rounded-md text-sm tabular-nums focus-visible:outline-2 focus-visible:outline-accent dark:focus-visible:outline-accent-dark ' +
                (months === range ? 'bg-surface-container-lowest font-semibold text-accent dark:bg-dark-surface-container-high dark:text-accent-dark'
                  : 'hover:bg-surface-container dark:hover:bg-dark-surface-container-high')}>
              {label}
            </button>)}
          </div>
          <div role="group" aria-label="Measure" className="flex min-w-0 gap-1.5 overflow-x-auto overscroll-x-contain py-1 [scrollbar-width:thin]">
            {metrics.map(key => <button key={key} type="button" aria-pressed={metric === key}
              onFocus={event => revealMeasure(event.currentTarget)}
              onClick={event => { setMetric(key); revealMeasure(event.currentTarget) }}
              className={'min-h-10 shrink-0 rounded-full border px-3 text-sm font-medium whitespace-nowrap focus-visible:outline-2 -outline-offset-4 focus-visible:outline-accent dark:focus-visible:outline-accent-dark ' +
                (metric === key ? 'border-accent bg-accent-tint text-accent dark:border-accent-dark dark:bg-accent-dark-tint dark:text-accent-dark'
                  : 'border-transparent bg-surface-container-low hover:bg-surface-container dark:bg-dark-surface-container dark:hover:bg-dark-surface-container-high')}>
              {measures[key]}
            </button>)}
          </div>
          {metric === 'atWeight' && !!weights.length && <Field label="Weight"><select className={input + ' w-full max-w-48'} value={selectedWeight} onChange={event => setWeight(event.target.value)}>
            {weights.map(key => <option key={key} value={key}>{key} {snapshot.settings.unit}</option>)}
          </select></Field>}
        </div>
        {!dated.length ? <div className={muted}>No recorded sets in this period. <button className={actionLink} onClick={() => setMonths(0)}>Show all time</button></div>
          : <ExerciseChart key={`${metric}:${months}:${metric === 'atWeight' ? selectedWeight : ''}`} points={chartPoints} metric={metric} timezone={snapshot.timezone}
            unit={snapshot.settings.unit} open={openWorkout} />}
      </>}
    </div>
    {records.length > 0 && <div className={card}>
      <h3 className={sectionHeading}>Records</h3>
      <ul className={rows}>{records.map(({ workout, entry }) => <li key={workout.id}>
        <button className={listRow} onClick={() => openWorkout(workout.id)}>
          <span className="min-w-0 flex-1 font-medium text-done dark:text-done-dark">{entry.records.join(' · ')}{workout.partial && ' · Partial'}</span>
          <span className={rowMeta}>{dayLabel(workout.start, snapshot.timezone)}</span><WorkoutIcon name="chevron_right" />
        </button>
      </li>)}</ul>
    </div>}
    {dated.length > 0 && <div className={card}>
      <h3 className={sectionHeading}>Exercise history</h3>
      <ul className={rows}>{dated.map(({ workout, entry }) => <li key={workout.id}>
        <button className={listRow} onClick={() => openWorkout(workout.id)}>
          <span className="min-w-0 flex-1">
            <span className="block font-semibold wrap-anywhere">{workout.name}{workout.partial && ' · Partial'}</span>
            <span className={rowMeta}>{recordDate(workout.start, snapshot.timezone)}</span>
            <span className="mt-1 flex flex-wrap gap-x-3 gap-y-1 tabular-nums">
              {entry.sets.filter(set => set.done).map(set => <span key={set.id}>
                {setLabel(set, lift)}{set.kind !== 'working' && ' · ' + set.kind}
              </span>)}
            </span>
          </span>
          <WorkoutIcon name="chevron_right" />
        </button>
      </li>)}</ul>
    </div>}
  </section>
}

function ExerciseChart({ points, metric, timezone, unit, open }: {
  points: ChartPoint[]; metric: Measure; timezone: string; unit: string; open: (id: string) => void
}) {
  const [selectedId, setSelectedId] = useState('')
  const index = points.findIndex(point => point.workout.id === selectedId)
  const selectedIndex = index < 0 ? points.length - 1 : index
  const selected = points[selectedIndex]
  if (!selected) return <p className={muted}>No values for {measures[metric].toLowerCase()} in this period.</p>
  const previous = points[selectedIndex - 1]
  const change = previous ? Number((selected.value - previous.value).toFixed(3)) : null
  const peak = Math.max(...points.map(point => point.value), 1)
  const line = metric === 'max' || metric === 'one_rm' || metric === 'atWeight'
  const format = (value: number) => {
    const suffix = metric === 'seconds' ? 's' : metric === 'frequency' ? 'workout' : metric === 'count' ? 'set'
      : metric === 'atWeight' || metric === 'reps' ? 'rep' : unit
    return value + ' ' + suffix + (Math.abs(value) !== 1 && ['rep', 'set', 'workout'].includes(suffix) ? 's' : '')
  }
  const pointDate = (p: ChartPoint) => p.week ? 'Week of ' + dayLabel(p.week, 'UTC') : dayLabel(p.workout.start, timezone)
  const x = (index: number) => points.length === 1 ? 50 : line ? 5 + index * 90 / (points.length - 1) : (index + .5) * 100 / points.length
  const y = (p: ChartPoint) => 100 - p.value / peak * 100
  return <figure className="min-w-0">
    <figcaption aria-live="polite" className="mb-3 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2">
      <strong className="font-headline text-xl font-semibold wrap-anywhere tabular-nums text-done dark:text-done-dark">{format(selected.value)}</strong>
      <button className={actionLink} onClick={() => open(selected.workout.id)}>Open workout<WorkoutIcon name="arrow_forward" /></button>
      <div className={rowMeta + ' col-span-2 flex flex-wrap gap-x-3'}>
        <span>{pointDate(selected)}</span>
        {change !== null && <span className="font-medium text-on-surface dark:text-dark-on-surface">
          {change === 0 ? 'No change' : (change > 0 ? '+' : '') + format(change) + ' vs previous'}
        </span>}
      </div>
    </figcaption>
    <div className="flex items-stretch gap-3 pt-2">
      <div className={rowMeta + ' -my-2 flex flex-col items-end justify-between'}>
        <span>{numberLabel(peak)}</span><span>{numberLabel(peak / 2)}</span><span>0</span>
      </div>
      <div role="group" aria-label={measures[metric] + ' by workout'} className="relative h-36 flex-1 border-y border-outline-variant/40 text-done sm:h-44 dark:border-dark-outline-variant dark:text-done-dark">
        <div className="absolute inset-x-0 top-1/2 border-t border-dashed border-outline-variant/40 dark:border-dark-outline-variant" />
        <svg aria-hidden viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible">
          {line && points.length > 1 && <polyline points={points.map((p, i) => x(i) + ',' + y(p)).join(' ')} fill="none" stroke="currentColor" vectorEffect="non-scaling-stroke" strokeWidth="2" />}
        </svg>
        {points.map((p, i) => {
          const left = i ? (x(i) + x(i - 1)) / 2 : 0
          const right = i + 1 < points.length ? (x(i) + x(i + 1)) / 2 : 100
          return <button key={p.workout.id} type="button" className="group absolute inset-y-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-accent"
            style={{ left: left + '%', width: right - left + '%' }}
            aria-label={pointDate(p) + ', ' + format(p.value) + ' · ' + p.workout.name}
            aria-pressed={selected === p} tabIndex={selected === p ? 0 : -1} onClick={() => setSelectedId(p.workout.id)}
            onKeyDown={event => {
              const next = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: points.length - 1 }[event.key]
              if (next === undefined || !points[next]) return
              event.preventDefault()
              setSelectedId(points[next].workout.id)
              event.currentTarget.parentElement?.querySelectorAll('button')[next].focus()
            }}>
            <span aria-hidden className={'absolute -translate-x-1/2 bg-current ' +
              (line ? 'size-2.5 -translate-y-1/2 rounded-full' : 'bottom-0 w-3/5 max-w-20 rounded-t-sm') +
              (p === selected ? ' ring-2 ring-accent ring-offset-2 dark:ring-accent-dark dark:ring-offset-dark-surface' : ' opacity-70 group-hover:opacity-100')}
              style={{ left: (x(i) - left) * 100 / (right - left) + '%', top: y(p) + '%' }} />
          </button>
        })}
      </div>
    </div>
    <div className={rowMeta + ' mt-2 flex justify-between gap-2 pl-5'}>
      <span>{pointDate(points[0])}</span>{points.length > 1 && <span>{pointDate(points[points.length - 1])}</span>}
    </div>
  </figure>
}
