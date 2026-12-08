export type Lane = 'planned' | 'actual' | 'both'
type Snapshot = { snapshot_id: string; reporting_timezone: string; read_at: string }
export type PlanCard = Snapshot & { schema_version: 1; date: string; planned_blocks: {
  start_minute: number; end_minute: number; name: string | null; task_title: string | null; task_type: string
}[] }
export type BlockCard = Snapshot & {
  schema_version: 2; date: string; lane: Lane; task_type: string | null;
  recurring_not_materialized: boolean; actual_unavailable_reason: string | null;
  blocks: {
    id: number; lane: Exclude<Lane, 'both'>; start_at: string; end_at: string; running: boolean;
    duration_minutes: number; minutes_in_date: number; name: string | null; task_title: string | null; task_type: string
  }[]
}
export type TypeTotals = { planned: number; actual: number }
export type TypeCard = Snapshot & {
  schema_version: 3; start: string; end: string; lane: Lane; task_type: string | null;
  weekdays: number[] | null; recurring_not_materialized: boolean;
  types: { task_type: string; planned_seconds: number | null; actual_seconds: number | null }[]
}
export type TaskRow = {
  id: number; title?: string | null; kind: string; availability: string; lifecycle?: string | null;
  project?: { name: string } | null; task_type?: { path: string } | null;
  deadline?: { kind: 'date'; date: string } | { kind: 'instant'; instant: string } | null;
  blocked?: boolean; blocking_reason?: string; ready_to_plan?: boolean | null;
  urgency?: string | null; importance?: string | null; reminder_at?: string | null;
  completed_at?: string | null; completion_local_date?: string | null; planned_dates?: string[];
  planned_dates_complete?: boolean; subtasks_count?: number; subtasks_next_cursor?: string | null;
  subtasks?: { id: number; title: string; checked: boolean; availability: string }[];
  sessions?: TaskRow[]; sessions_next_cursor?: string | null;
  period?: { start: string; end: string } | null; quota?: { completed: number; required: number } | null;
}
export type TaskCard = Snapshot & {
  schema_version: 4; query_at: string | null; matching_count: number | null; count_relation: string;
  next_cursor: string | null; completeness: string; limitations: string[]; rows: TaskRow[]
}
export type AssistantCard = PlanCard | BlockCard | TypeCard | TaskCard

export function readAssistantCard(kind: string, data: Record<string, unknown>): AssistantCard | null {
  if (kind !== 'plan_card' && kind !== 'task_card') return null
  const version = data.schema_version
  const rows = kind === 'task_card' && version === 4 ? data.rows
    : kind === 'plan_card' && version === 1 ? data.planned_blocks
    : kind === 'plan_card' && version === 2 ? data.blocks
    : kind === 'plan_card' && version === 3 ? data.types : null
  if (!Array.isArray(rows) || typeof data.snapshot_id !== 'string' || typeof data.read_at !== 'string'
    || typeof data.reporting_timezone !== 'string') return null
  return data as unknown as AssistantCard
}
