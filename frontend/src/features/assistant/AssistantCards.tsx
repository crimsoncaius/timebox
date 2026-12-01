import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import type { AssistantCard, BlockCard, Lane, PlanCard, TaskCard, TaskRow, TypeCard, TypeTotals } from './assistantCardData'

const formatTime = (value: string, zone: string, date = true) => new Intl.DateTimeFormat(undefined, {
  timeZone: zone, ...(date ? { dateStyle: 'medium' } : {}), timeStyle: 'short',
}).format(new Date(value))
const localDate = (value: string, zone: string) => new Intl.DateTimeFormat('en-CA', {
  timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
}).format(new Date(value))
const minutes = (value: number) => {
  const hours = Math.floor(value / 60), remainder = value % 60
  return hours ? `${hours}h${remainder ? ` ${remainder}m` : ''}` : `${remainder}m`
}
const clock = (value: number) => `${String(Math.floor(value / 60)).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`
const laneLabel = { planned: 'Planned', actual: 'Actual', both: 'Planned and Actual' }

function cardLabel(card: AssistantCard) {
  if (card.schema_version === 4) return `Tasks · ${localDate(card.read_at, card.reporting_timezone)}`
  if (card.schema_version === 3) return card.start === card.end ? card.start : `${card.start} – ${card.end}`
  return card.date
}

export function AssistantCards({ cards }: { cards: AssistantCard[] }) {
  const [selected, setSelected] = useState<string>()
  const active = cards.find(card => card.snapshot_id === selected) ?? cards[0]
  if (!active) return null
  return <div className="assistant-cards">
    {cards.length > 1 && <div className="assistant-card-tabs" role="group" aria-label="Response cards">
      {cards.map((card, index) => <button key={card.snapshot_id} type="button"
        aria-pressed={card === active} aria-label={`${cardLabel(card)}, card ${index + 1} of ${cards.length}`}
        onClick={() => setSelected(card.snapshot_id)}>{cardLabel(card)}</button>)}
    </div>}
    {cards.map(card => <div key={card.snapshot_id} hidden={card !== active}>
      <SnapshotCard card={card} />
    </div>)}
  </div>
}

function SnapshotCard({ card }: { card: AssistantCard }) {
  const title = card.schema_version === 4 ? 'Saved Tasks'
    : card.schema_version === 3 ? 'Time by Task Type' : card.schema_version === 2 ? `${laneLabel[card.lane]} Blocks` : 'Planned Blocks'
  return <section className="assistant-card" aria-label={title}>
    <h3>{title}</h3>
    {card.schema_version !== 4 && <p>{cardLabel(card)}</p>}
    <p className="assistant-card-meta">Historical snapshot · Read {formatTime(card.read_at, card.reporting_timezone)} · {card.reporting_timezone}</p>
    {(card.schema_version === 2 || card.schema_version === 3) && <>
      {card.task_type && <p className="assistant-card-meta">Task Type filter · {card.task_type}</p>}
      {card.recurring_not_materialized && <p>Only saved Planned Blocks are included. Future recurring work may be missing.</p>}
    </>}
    {card.schema_version === 4 ? <TaskRows card={card} />
      : card.schema_version === 3 ? <TypeRows card={card} />
      : <><BlockRows card={card} /><Link to={`/day/${card.date}`}>Open Day</Link></>}
  </section>
}

function RowList({ rows, label }: { rows: ReactNode[]; label: string }) {
  const [expanded, setExpanded] = useState(false)
  return <>
    <ul className="assistant-card-rows">{expanded ? rows : rows.slice(0, 3)}</ul>
    {rows.length > 3 && <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? `Show fewer ${label}` : `Show all ${rows.length} ${label}`}
    </button>}
  </>
}

function BlockRows({ card }: { card: PlanCard | BlockCard }) {
  if (card.schema_version === 1) return card.planned_blocks.length === 0 ? <p>No saved Planned Blocks.</p> : <RowList label="Blocks"
    rows={card.planned_blocks.map((row, i) => <li key={i} className="assistant-block planned">
      <p className="assistant-block-time">{clock(row.start_minute)} – {clock(row.end_minute)}</p>
      <strong>{row.name || row.task_title || row.task_type}</strong>
      <p className="assistant-card-meta">{row.task_type} · {minutes(row.end_minute - row.start_minute)}</p>
    </li>)} />
  if (card.blocks.length === 0) return <p>{card.actual_unavailable_reason || 'No saved Blocks for this selection.'}</p>
  const zone = card.reporting_timezone
  const rows = (lane: Exclude<Lane, 'both'>) => card.blocks.filter(row => row.lane === lane).map(row => <li key={row.id} className={`assistant-block ${lane}`}>
    <p className="assistant-block-time">{formatTime(row.start_at, zone, localDate(row.start_at, zone) !== card.date)} – {formatTime(row.end_at, zone, localDate(row.end_at, zone) !== card.date)}</p>
    <strong>{row.name || row.task_title || row.task_type}</strong>
    <p className="assistant-card-meta">{row.task_type} · {minutes(row.duration_minutes)}{row.minutes_in_date !== row.duration_minutes && ` total · ${minutes(row.minutes_in_date)} this day`}{row.running && ' · Running at read time'}</p>
  </li>)
  if (card.lane !== 'both') return <RowList label="Blocks" rows={rows(card.lane)} />
  const planned = rows('planned'), actual = rows('actual')
  return <div className="assistant-block-lanes">
    <div><h4>Planned</h4>{planned.length ? <RowList label="Planned Blocks" rows={planned} /> : <p>No saved Planned Blocks.</p>}</div>
    <div><h4>Actual</h4>{actual.length ? <RowList label="Actual Blocks" rows={actual} /> : <p>{card.actual_unavailable_reason || 'No saved Actual Blocks.'}</p>}</div>
  </div>
}

function TypeRows({ card }: { card: TypeCard }) {
  if (!card.types.length) return <p>No saved time for this selection.</p>
  // Period buckets share a Task Type Path. A parent's total already includes its descendants.
  const totals = new Map<string, TypeTotals>()
  for (const row of card.types) {
    const previous = totals.get(row.task_type) ?? { planned: 0, actual: 0 }
    totals.set(row.task_type, { planned: previous.planned + (row.planned_seconds ?? 0), actual: previous.actual + (row.actual_seconds ?? 0) })
  }
  const children = new Map<string, string[]>()
  for (const path of totals.keys()) {
    let parent = path.slice(0, Math.max(0, path.lastIndexOf('/')))
    while (parent && !totals.has(parent)) parent = parent.slice(0, Math.max(0, parent.lastIndexOf('/')))
    children.set(parent, [...(children.get(parent) ?? []), path])
  }
  const roots = children.get('') ?? []
  const maximum = Math.max(1, ...roots.map(path => Math.max(totals.get(path)!.planned, totals.get(path)!.actual)))
  const total = roots.reduce((sum, path) => ({
    planned: sum.planned + totals.get(path)!.planned, actual: sum.actual + totals.get(path)!.actual,
  }), { planned: 0, actual: 0 })
  const duration = (seconds: number) => minutes(Math.floor(seconds / 60))
  const share = (value: number, whole: number) => `${whole ? Math.round(value / whole * 100) : 0}%`
  const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

  function renderType(path: string): ReactNode {
    const row = totals.get(path)!, nested = children.get(path)
    const comparison = row.planned ? `${row.actual < row.planned ? '−' : '+'}${duration(Math.abs(row.actual - row.planned))}` : 'No planned time'
    const label = card.lane === 'both' ? `${duration(row.actual)} actual / ${duration(row.planned)} planned · ${comparison}`
      : `${duration(row[card.lane])} · ${share(row[card.lane], total[card.lane])} of ${card.lane} time`
    const name = path.split('/').at(-1)
    return <li key={path}>
      {nested ? <details><summary>{name}<span className="assistant-card-meta"> · {label}</span></summary>
        <ul className="assistant-type-children">{nested.map(renderType)}</ul></details>
        : <p><strong>{name}</strong><span className="assistant-card-meta"> · {label}</span></p>}
      <div className="assistant-type-bars" aria-hidden="true">
        {card.lane !== 'actual' && row.planned > 0 && <span className="planned" style={{ width: `${Math.min(100, row.planned / maximum * 100)}%` }} />}
        {card.lane !== 'planned' && row.actual > 0 && <span className="actual" style={{ width: `${Math.min(100, row.actual / maximum * 100)}%` }} />}
      </div>
    </li>
  }

  return <>
    {card.weekdays?.length ? <p className="assistant-card-meta">{card.weekdays.map(day => weekdays[day]).join(', ')}</p> : null}
    <ul className="assistant-card-rows">{roots.map(renderType)}</ul>
    {card.end <= localDate(card.read_at, card.reporting_timezone) && <Link to={`/history?view=trends&start=${card.start}&end=${card.end}`}>Open Trends</Link>}
  </>
}

const taskKinds: Record<string, string> = { occurrence: 'Saved occurrence', quota_tracker: 'Quota Tracker', session: 'Session Task' }
const taskLimitations: Record<string, string> = {
  saved_only: 'Only saved recurring records are included.',
  unverified_readiness: 'Ready to Plan is unverified for this read.',
  query_limit: 'Search limit reached. Narrow the request for complete coverage.',
  payload_limit: 'Some details could not fit. Ask for a narrower read.',
}

function TaskRows({ card }: { card: TaskCard }) {
  const zone = card.reporting_timezone
  const count = card.count_relation === 'exact' ? `${card.matching_count} matches`
    : card.count_relation === 'at_least' ? `At least ${card.matching_count} matches` : 'Total unknown'
  const partial = card.completeness === 'partial'
  return <>
    {card.query_at && card.query_at !== card.read_at && <p className="assistant-card-meta">Membership as of {formatTime(card.query_at, zone)}</p>}
    <p>{count} · {card.rows.length} loaded</p>
    {partial && <p>Partial results. Some matching saved work is missing.</p>}
    {card.rows.length ? <RowList label="loaded Tasks" rows={card.rows.map(row => <TaskSnapshotRow key={row.id} row={row} zone={zone} />)} />
      : <p>{partial || card.count_relation !== 'exact' ? 'No rows loaded.' : 'No saved Tasks matched this read.'}</p>}
    {card.limitations.map(limitation => <p key={limitation} className="assistant-card-meta">{taskLimitations[limitation] ?? 'Some saved identities are unavailable.'}</p>)}
    {card.next_cursor && <p>More saved results are available. Ask for the next page.</p>}
  </>
}

function TaskSnapshotRow({ row, zone }: { row: TaskRow; zone: string }) {
  const kind = taskKinds[row.kind] ?? 'Task'
  const title = row.title || `${kind} #${row.id}`
  return <li>
    <h4>{title}</h4>
    <p className="assistant-card-meta">{[kind, row.project?.name, row.availability !== 'available' ? row.availability : row.lifecycle].filter(Boolean).join(' · ')}</p>
    {row.deadline && <p>Due {row.deadline.kind === 'date' ? row.deadline.date : formatTime(row.deadline.instant, zone)}</p>}
    {row.blocked ? <p>Blocked{row.blocking_reason && ` · ${row.blocking_reason}`}</p> : row.ready_to_plan && <p>Ready to Plan</p>}
    {row.period && <p>{row.period.start} – {row.period.end}</p>}
    {row.quota && <p>{row.quota.completed} of {row.quota.required} Sessions completed</p>}
    <Link to={`/battle-plan?task=${row.id}`} aria-label={`Open current Task ${title}`}>Open Task</Link>
    {row.availability === 'available' && <details>
      <summary>Saved details</summary>
      {row.task_type && <p>Task Type · {row.task_type.path}</p>}
      {row.urgency && <p>Urgency · {row.urgency}</p>}
      {row.importance && <p>Importance · {row.importance}</p>}
      {row.reminder_at && <p>Reminder · {formatTime(row.reminder_at, zone)}</p>}
      {row.completed_at && <p>Completed · {row.completion_local_date ?? formatTime(row.completed_at, zone)}</p>}
      {row.planned_dates?.length ? <p>Planned dates · {row.planned_dates.join(', ')}</p> : null}
      {row.planned_dates_complete === false && <p>Planned dates are incomplete.</p>}
      {!!row.subtasks_count && <p>{row.subtasks?.length ?? 0} of {row.subtasks_count} Subtasks loaded</p>}
      {!!row.subtasks?.length && <ul>{row.subtasks.map(child => <li key={child.id}>
        {child.availability === 'unavailable' ? `Subtask #${child.id} · Unavailable at read time` : `${child.title} · ${child.checked ? 'Checked' : 'Unchecked'}`}
      </li>)}</ul>}
      {!!row.sessions?.length && <ul className="assistant-card-rows">{row.sessions.map(session => <TaskSnapshotRow key={session.id} row={session} zone={zone} />)}</ul>}
      {(row.subtasks_next_cursor || row.sessions_next_cursor) && <p>More saved results are available. Ask for the next page.</p>}
    </details>}
  </li>
}
