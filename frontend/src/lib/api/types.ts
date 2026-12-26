export type BlockLane = 'planned' | 'actual'

/** Client-only placement before POST /days/.../blocks (draft-first creation). */
export type BlockDraftPlacement = {
  lane: BlockLane
  start_minute: number
  end_minute: number
  task_id?: number | null
  task_type_id?: number | null
}

export interface TaskType {
  id: number
  name: string
  created_at: string
  updated_at: string
  usage_count?: number
  task_usage_count?: number
  active_task_usage_count?: number
  archived_task_usage_count?: number
  trashed_task_usage_count?: number
  recurring_template_usage_count?: number
  time_goal_usage_count?: number
}

export type TimeGoalUnit = 'day' | 'week' | 'month'

export type TimeGoalSettings = {
  task_type_id: number
  unit: TimeGoalUnit
  interval: number
  target_minutes: number
}

export type TimeGoal = TimeGoalSettings & {
  id: number
  task_type: string
  start_date: string
  end_date: string | null
  next_target_minutes: number | null
  next_target_date: string
  period: {
    start: string
    end: string
    target_minutes: number
    duration_seconds: number
    outcome: 'met' | 'missed' | 'in_progress' | 'excused' | 'upcoming'
    blocks: {
      id: number
      task_type: string
      name: string
      start_at: string
      end_at: string | null
      credited_seconds: number
    }[]
  }
  days: Record<string, number>
}

export type TimeGoalsWeek = {
  today: string
  week_start: string
  earliest_week_start: string
  timezone: string
  captured_at: string
  goals: TimeGoal[]
}

export type TaskStatus = 'open' | 'in_progress' | 'blocked' | 'completed'
export type PriorityLevel = 'low' | 'medium' | 'high'
export type TaskCollection = 'active' | 'archived' | 'trash'
export type RecurrenceMode = 'scheduled' | 'quota'
export type RecurrenceStatus = 'active' | 'paused' | 'ended'
export type RecurrenceFrequency = 'daily' | 'weekly' | 'monthly'

export interface Project {
  id: number
  name: string
  created_at: string
  updated_at: string
}

export interface BattleTask {
  id: number
  parent_id: number | null
  parent_title?: string | null
  project_id: number | null
  project: Project | null
  task_type_id: number | null
  task_type: TaskType | null
  /** A path queued with a new Task, before the server assigns its ID. */
  task_type_path?: string
  recurring_template_id?: number | null
  recurring_template_title?: string | null
  occurrence_key?: string | null
  recurrence_kind?: 'scheduled' | 'checklist' | 'quota_parent' | 'quota_session' | null
  quota_period_start?: string | null
  quota_period_end?: string | null
  expected_sessions?: number | null
  session_index?: number | null
  quota_completed?: number | null
  title: string
  description: string
  ready_to_plan?: boolean
  is_blocked?: boolean
  blocking_reason?: string | null
  status: TaskStatus
  completed_at?: string | null
  completion_generation?: number
  version?: number
  urgency: PriorityLevel | null
  importance: PriorityLevel | null
  deadline_date: string | null
  deadline_at: string | null
  reminder_at: string | null
  reminder_delivered_at: string | null
  reminder_skipped_at: string | null
  position: number
  archived_at: string | null
  deleted_at: string | null
  created_at: string
  updated_at: string
  overdue: boolean
  planned_dates?: string[]
  occurrence?: { id: number; recurring_task_series_id: number; occurrence_key: string } | null
  subtasks: Subtask[]
  session_tasks?: BattleTask[]
  outstanding_occurrence_count?: number
}

export interface Subtask {
  id: number
  parent_task_id: number
  title: string
  checked: boolean
  effectively_resolved: boolean
  position: number
  created_at: string
  updated_at: string
}

export interface TaskCompletionResult {
  task: BattleTask
  undo_token: string
  removed_planned_block_ids: number[]
}

export interface BattleTaskList {
  items: BattleTask[]
  timezone: string
  server_now_iso: string
}

export interface DueReminder {
  id: number
  title: string
  deadline_date: string | null
  deadline_at: string | null
  reminder_at: string
}

export type ProjectWrite = {
  name: string
  deadline_at?: string | null
}

export type BattleTaskWrite = {
  title: string
  description?: string
  ready_to_plan?: boolean
  is_blocked?: boolean
  status?: TaskStatus
  project_id?: number | null
  parent_id?: number | null
  task_type_id?: number | null
  task_type_path?: string
  urgency?: PriorityLevel | null
  importance?: PriorityLevel | null
  deadline_date?: string | null
  deadline_at?: string | null
  reminder_at?: string | null
}

export interface TimeBlock {
  google_calendar?: { id: string; url: string | null; calendar_id: string | null; frozen: boolean; move?: 'ready' | 'needs_consent' | 'unavailable' } | null
  start_position?: number | null
  end_position?: number | null
  duration_minutes?: number | null
  start_at?: string | null
  end_at?: string | null
  actual_block_ids?: number[]
  actual_duration_minutes?: number
  id: number
  lane: BlockLane
  task_type_id: number
  task_type: TaskType
  task_id?: number | null
  task?: (Pick<BattleTask, 'id' | 'title' | 'status' | 'task_type_id'> & {
    archived_at?: string | null
    deleted_at?: string | null
  }) | null
  name?: string | null
  note: string | null
  /** Present when this Actual is linked to its source Planned Block. */
  planned_block_id?: number | null
  start_minute: number
  end_minute: number
  created_at: string
  updated_at: string
}

/** An interval edit uses either Day minutes or both exact instants. */
export type TimeBlockPatch = Partial<Pick<TimeBlock,
  'task_type_id' | 'task_id' | 'name' | 'note' | 'start_minute' | 'end_minute' | 'start_at' | 'end_at'>>

export interface ActualBlock {
  id: number
  task_type_id: number
  task_type: TaskType
  task_id: number | null
  task: TimeBlock['task']
  name?: string | null
  note: string | null
  planned_block_id: number | null
  start_at: string
  end_at: string | null
  created_at: string
  updated_at: string
}

export interface ActualBlockDayProjection {
  actual_block: ActualBlock
  date: string
  start_minute: number
  end_minute: number
  duration_minutes: number
  duration_seconds?: number
  day_length_minutes?: number
}

export interface DayMeta {
  timezone: string
  today: string
  server_now_iso: string
}

export interface DayRead {
  id: number | null
  date: string
  created_at: string | null
  updated_at: string | null
  time_blocks: TimeBlock[]
  planned_blocks?: Array<{
    id: number
    day_id: number
    task_type_id: number
    task_id: number | null
    name: string | null
    note: string | null
    start_minute: number
    end_minute: number
    actual_block_id: number | null
    actual_block_ids?: number[]
    actual_duration_minutes?: number
    created_at: string
    updated_at: string
  }>
  actual_blocks: ActualBlockDayProjection[]
  planned_minutes?: number
  actual_minutes?: number
  meta: DayMeta
}

export interface DayListItem {
  id: number
  date: string
  updated_at: string
  block_count?: number
  actual_blocks?: ActualBlockDayProjection[]
}

export interface ChronicleDay {
  date: string
  planned_count: number
  planned_minutes?: number
  actual_count: number
  has_completion: boolean
  actual_blocks: ActualBlockDayProjection[]
}

export interface ChronicleMonth {
  month: string
  today: string
  days: ChronicleDay[]
}

export interface HealthResponse {
  status: string
  today: string
  timezone: string
}

export type RecurrenceWindow = { key: string; start: string; end: string }
export type RecurringPreplanningSlot = {
  id: number
  key: string
  position: number
  weekday: number | null
  start_minute: number
  end_minute: number
}
export type RecurringPreplanningUnavailableSlot = {
  task_id?: number
  task_title?: string
  reason?: 'planned_block_overlap'
  can_add_to_ready?: boolean
  date: string
  slot_key: string
  start_minute: number
  end_minute: number
}
export type RecurringPreplanningSchedule = {
  slots: RecurringPreplanningSlot[]
  unavailable_slots?: RecurringPreplanningUnavailableSlot[]
}

export interface RecurringTemplate {
  id: number
  title: string
  description: string
  task_type_id: number | null
  task_type: TaskType | null
  mode: RecurrenceMode
  status: RecurrenceStatus
  frequency: RecurrenceFrequency
  interval: number
  weekdays: number[]
  month_day: number | null
  quota_count: number | null
  start_date: string
  end_date: string | null
  cycle_limit: number | null
  keep_unfinished_overdue?: boolean
  track_as_habit?: boolean
  preplanning_mode?: 'none' | 'ready_to_plan' | 'planned_time'
  preplanning_schedule?: RecurringPreplanningSchedule | null
  urgency: PriorityLevel | null
  importance: PriorityLevel | null
  paused_at: string | null
  ended_at: string | null
  created_at: string
  updated_at: string
  checklist_items: Array<{ id: number; title: string; position: number; track_as_habit?: boolean }>
  upcoming: RecurrenceWindow[]
  current_tasks: Array<{ id: number; title: string; deadline_date: string | null; overdue: boolean }>
  cadence: string
  next_occurrence: string | null
}

export type RecurrenceRuleWrite = {
  mode: RecurrenceMode
  frequency: RecurrenceFrequency
  interval: number
  weekdays?: number[]
  month_day?: number | null
  quota_count?: number | null
  start_date: string
  end_date?: string | null
  cycle_limit?: number | null
}

export type RecurringTemplateWrite = RecurrenceRuleWrite & {
  title: string
  description?: string
  task_type_id?: number | null
  task_type_path?: string
  urgency?: PriorityLevel | null
  importance?: PriorityLevel | null
  checklist_titles?: string[]
  confirm_backfill?: boolean
  keep_unfinished_overdue?: boolean
  track_as_habit?: boolean
  habit_checklist_item_ids?: number[]
  track_checklist_item_id?: number
  preplanning_mode?: 'none' | 'ready_to_plan' | 'planned_time'
  preplanning_schedule?: {
    slots: Array<{
      key?: string
      weekday: number | null
      start_minute: number
      end_minute: number
    }>
  } | null
}

export type RecurrencePreview = {
  upcoming: RecurrenceWindow[]
  past_cycles: number
  past_tasks: number
}

export type TaskTypeDeletePreview = {
  task_type: TaskType
  goal_summaries: string[]
  preview_token: string
}

export interface PlannedRecordingResult {
  status: 'recorded' | 'already_recorded' | 'confirmation_required'
  start_at: string
  end_at: string
  fingerprint: string
  stale: boolean
  conflicts: ActualBlock[]
  replacement: { name: string | null; note: string | null; task_type_id: number; task_id: number | null }
  actual_block: ActualBlock | null
  undo_token: string | null
}

export type TaskTypeMergePreview = {
  source_id: number; source_name: string; target_id: number; target_name: string; preview_token: string
  changes: { source_id: number; source_name: string; target_name: string; action: 'combine' | 'move' }[]
  task_count: number; completed_task_count: number; archived_task_count: number; trashed_task_count: number
  planned_block_count: number; actual_block_count: number; recurring_series_count: number
  time_goal_count?: number
}
