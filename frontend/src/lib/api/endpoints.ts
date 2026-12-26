import { fetchJson, fetchVoid } from './client'
import { multiUser } from '../plannerSession'
import type {
  BattleTask,
  BattleTaskList,
  BattleTaskWrite,
  ActualBlock,
  PlannedRecordingResult,
  DayListItem,
  DayRead,
  ChronicleMonth,
  DueReminder,
  HealthResponse,
  Project,
  ProjectWrite,
  RecurrencePreview,
  RecurrenceRuleWrite,
  RecurrenceStatus,
  RecurringTemplate,
  RecurringTemplateWrite,
  TaskCollection,
  TaskCompletionResult,
  TaskStatus,
  TaskType,
  TaskTypeDeletePreview,
  TaskTypeMergePreview,
  TimeBlockPatch,
  TimeGoal,
  TimeGoalSettings,
  TimeGoalsWeek,
  Subtask,
} from './types'

async function accountPlanner() {
  return multiUser ? (await import('../../features/battle-plan/plannerSync')).plannerSync : undefined
}

export const api = {
  recommendTaskType: (context: { automatic?: boolean; name?: string; picker_query?: string; linked_task_name?: string }, signal?: AbortSignal) => fetchJson<{ task_type_id: number | null; confidence: number | null; reason: string; new_path?: string | null; alternatives?: number[] }>('/task-types/recommendation', { method: 'POST', body: JSON.stringify(context), signal }),
  trends: (query: URLSearchParams, signal?: AbortSignal) => fetchJson<import('./trends').TrendsReport>(`/trends?${query}`, { signal }),
  health: () => fetchJson<HealthResponse>(multiUser ? '/planner/health' : '/health'),

  getDay: (date: string) => fetchJson<DayRead>(`/days/${date}`),
  chronicleMonth: (month?: string) => fetchJson<ChronicleMonth>(`/days/chronicle${month ? `?month=${month}` : ''}`),

  listTimeGoals: (week?: string, signal?: AbortSignal) =>
    fetchJson<TimeGoalsWeek>(`/time-goals${week ? `?${new URLSearchParams({ week })}` : ''}`, { signal }),
  getTimeGoalPeriod: (id: number, anchor: string, week: string, signal?: AbortSignal) =>
    fetchJson<TimeGoal>(`/time-goals/${id}/period?${new URLSearchParams({ anchor, week })}`, { signal }),
  createTimeGoal: (body: TimeGoalSettings & { start_date: string }) =>
    fetchJson<TimeGoal>('/time-goals', { method: 'POST', body: JSON.stringify(body) }),
  changeTimeGoalTarget: (id: number, target_minutes: number) =>
    fetchVoid(`/time-goals/${id}/target`, { method: 'PATCH', body: JSON.stringify({ target_minutes }) }),
  replaceTimeGoal: (id: number, body: TimeGoalSettings) =>
    fetchJson<TimeGoal>(`/time-goals/${id}/replace`, { method: 'POST', body: JSON.stringify(body) }),
  deleteTimeGoal: (id: number) => fetchVoid(`/time-goals/${id}`, { method: 'DELETE' }),

  previewTaskTypeMerge: (id: number, targetId: number) => fetchJson<TaskTypeMergePreview>(`/task-types/${id}/merge-preview`, { method: 'POST', body: JSON.stringify({ target_id: targetId }) }),
  mergeTaskType: (preview: TaskTypeMergePreview) => fetchJson<TaskTypeMergePreview>(`/task-types/${preview.source_id}/merge`, { method: 'POST', body: JSON.stringify({ target_id: preview.target_id, preview_token: preview.preview_token }) }),
  listTaskTypes: async () => (await accountPlanner())?.current().data?.task_types ?? fetchJson<TaskType[]>('/task-types'),
  taskTypeUsage: () => fetchJson<TaskType[]>('/task-types'),

  createTaskType: async (body: { name: string }) =>
    (await accountPlanner())?.changeType(body.name) ??
    fetchJson<TaskType>('/task-types', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  patchTaskType: async (id: number, body: Partial<{ name: string }>) =>
    (body.name == null ? undefined : (await accountPlanner())?.changeType(body.name, id)) ??
    fetchJson<TaskType>(`/task-types/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),

  previewTaskTypeDeletion: (id: number) =>
    fetchJson<TaskTypeDeletePreview>(`/task-types/${id}/delete-preview`, { cache: 'no-store' }),

  deleteTaskType: (
    preview: TaskTypeDeletePreview,
    opts?: {
      cascadeBlocks?: boolean
      migrateBlocksTo?: number
      clearTaskReferences?: boolean
      migrateGoalsTo?: number
      deleteGoals?: boolean
    },
  ) => {
    const params = new URLSearchParams({ preview_token: preview.preview_token })
    if (opts?.cascadeBlocks) params.set('cascade_blocks', 'true')
    if (opts?.migrateBlocksTo != null) params.set('migrate_blocks_to', String(opts.migrateBlocksTo))
    if (opts?.clearTaskReferences) params.set('clear_task_references', 'true')
    if (opts?.migrateGoalsTo != null) params.set('migrate_goals_to', String(opts.migrateGoalsTo))
    if (opts?.deleteGoals) params.set('delete_goals', 'true')
    return fetchVoid(`/task-types/${preview.task_type.id}?${params}`, {
      method: 'DELETE',
    })
  },

  createBlock: (
    date: string,
    body: {
      lane: 'planned'
      task_type_id?: number
      task_type_path?: string
      task_id?: number | null
      name?: string | null
      note?: string | null
      start_minute: number
      end_minute: number
    },
  ) =>
    fetchJson<DayRead>(`/days/${date}/blocks`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  patchBlock: (
    date: string,
    blockId: number,
    body: TimeBlockPatch & { expected_times?: { timezone: string; start_at: string; end_at: string } },
  ) =>
    fetchJson<DayRead>(`/days/${date}/blocks/${blockId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),

  deleteBlock: (date: string, blockId: number) =>
    fetchJson<DayRead>(`/days/${date}/blocks/${blockId}`, {
      method: 'DELETE',
    }),

  recordActualAsPlanned: (plannedBlockId: number, body?: { until: string; fingerprint: string }) =>
    fetchJson<PlannedRecordingResult>(`/planned-blocks/${plannedBlockId}/record-actual-as-planned`, {
      method: 'POST',
      ...(body ? { body: JSON.stringify(body) } : {}),
    }),

  undoRecordActualAsPlanned: (plannedBlockId: number, undoToken: string) =>
    fetchVoid(`/planned-blocks/${plannedBlockId}/undo-record-actual-as-planned`, {
      method: 'POST', body: JSON.stringify({ undo_token: undoToken }),
    }),

  getActiveActualBlock: () => fetchJson<ActualBlock | null>('/actual-blocks/active'),
  getActualBlock: (id: number) => fetchJson<ActualBlock>(`/actual-blocks/${id}`),
  startActualBlock: (body: { task_type_id?: number; task_id?: number | null; name?: string | null; note?: string | null; planned_block_id?: number | null; start_at?: string }) =>
    fetchJson<ActualBlock>('/actual-blocks/start', { method: 'POST', body: JSON.stringify(body) }),
  createActualBlock: (body: { task_type_id?: number; task_id?: number | null; name?: string | null; note?: string | null; planned_block_id?: number | null; start_at: string; end_at: string }) =>
    fetchJson<ActualBlock>('/actual-blocks', { method: 'POST', body: JSON.stringify(body) }),
  finishActualBlock: (id: number) => fetchJson<ActualBlock>(`/actual-blocks/${id}/finish`, { method: 'POST' }),
  patchActualBlock: (id: number, body: Partial<{ task_type_id: number; task_id: number | null; name: string | null; note: string | null; start_at: string; end_at: string }>) =>
    fetchJson<ActualBlock>(`/actual-blocks/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteActualBlock: (id: number) => fetchVoid(`/actual-blocks/${id}`, { method: 'DELETE' }),

  listDays: (limit = 60) => fetchJson<DayListItem[]>(`/days?limit=${limit}`),

  listProjects: () => fetchJson<Project[]>('/projects'),

  reorderProjects: (projectIds: number[]) =>
    fetchJson<Project[]>('/projects/reorder', { method: 'POST', body: JSON.stringify({ project_ids: projectIds }) }),

  createProject: (body: ProjectWrite) =>
    fetchJson<Project>('/projects', { method: 'POST', body: JSON.stringify(body) }),

  patchProject: (id: number, body: Partial<ProjectWrite>) =>
    fetchJson<Project>(`/projects/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteProject: (id: number) => fetchVoid(`/projects/${id}`, { method: 'DELETE' }),

  listBattleTasks: (state: TaskCollection = 'active', planningDate?: string) => {
    const params = new URLSearchParams({ state })
    if (planningDate) params.set('planning_date', planningDate)
    return fetchJson<BattleTaskList>(`/tasks?${params.toString()}`)
  },

  createBattleTask: (body: BattleTaskWrite) =>
    fetchJson<BattleTask>('/tasks', { method: 'POST', body: JSON.stringify(body) }),

  patchBattleTask: (id: number, body: Partial<BattleTaskWrite>) =>
    fetchJson<BattleTask>(`/tasks/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  completeBattleTask: (id: number) =>
    fetchJson<TaskCompletionResult>(`/tasks/${id}/complete`, {
      method: 'POST',
    }),

  /** With the title the person saw, a Subtask renamed since then returns 409 unchanged. */
  checkSubtask: (id: number, expectedTitle?: string) => fetchJson<Subtask>(`/subtasks/${id}/check`, {
    method: 'POST', ...(expectedTitle == null ? {} : { body: JSON.stringify({ expected_title: expectedTitle }) }),
  }),
  uncheckSubtask: (id: number, expectedTitle?: string) => fetchJson<Subtask>(`/subtasks/${id}/uncheck`, {
    method: 'POST', ...(expectedTitle == null ? {} : { body: JSON.stringify({ expected_title: expectedTitle }) }),
  }),

  reopenBattleTask: (id: number) =>
    fetchJson<BattleTask>(`/tasks/${id}/reopen`, { method: 'POST' }),

  undoBattleTaskCompletion: (id: number, undoToken: string) =>
    fetchJson<BattleTask>(`/tasks/${id}/undo-completion`, {
      method: 'POST',
      body: JSON.stringify({ undo_token: undoToken }),
    }),

  reorderBattleTasks: (
    placements: Array<{ task_id: number; status: TaskStatus; position: number }>,
  ) =>
    fetchVoid('/tasks/reorder', {
      method: 'POST',
      body: JSON.stringify({ placements }),
    }),

  archiveBattleTasks: (taskIds: number[]) =>
    fetchVoid('/tasks/archive-completed', {
      method: 'POST',
      body: JSON.stringify({ task_ids: taskIds }),
    }),

  unarchiveBattleTask: (id: number) =>
    fetchVoid(`/tasks/${id}/unarchive`, { method: 'POST' }),

  trashBattleTask: (id: number) =>
    fetchJson<BattleTask>(`/tasks/${id}`, { method: 'DELETE' }),

  restoreBattleTask: (id: number) =>
    fetchVoid(`/tasks/${id}/restore`, { method: 'POST' }),

  permanentlyDeleteBattleTask: (id: number) =>
    fetchVoid(`/tasks/${id}/permanent`, { method: 'DELETE' }),

  dueReminders: () => fetchJson<DueReminder[]>('/reminders/due'),

  claimReminder: (id: number, reminderAt: string) =>
    fetchJson<{ token: string }>(`/reminders/${id}/claim`, {
      method: 'POST', body: JSON.stringify({ reminder_at: reminderAt }),
    }),

  acknowledgeReminder: (id: number, reminderAt: string, token: string) =>
    fetchVoid(`/reminders/${id}/delivered`, {
      method: 'POST', body: JSON.stringify({ reminder_at: reminderAt, token }),
    }),

  releaseReminder: (id: number, reminderAt: string, token: string) =>
    fetchVoid(`/reminders/${id}/release`, {
      method: 'POST', body: JSON.stringify({ reminder_at: reminderAt, token }),
    }),

  previewRecurrence: (body: RecurrenceRuleWrite) =>
    fetchJson<RecurrencePreview>('/recurring-templates/preview', {
      method: 'POST', body: JSON.stringify(body),
    }),

  listRecurringTemplates: (status: RecurrenceStatus = 'active') =>
    fetchJson<RecurringTemplate[]>(`/recurring-templates?status=${status}`),

  getRecurringTemplate: (id: number) =>
    fetchJson<RecurringTemplate>(`/recurring-templates/${id}`),

  createRecurringTemplate: (body: RecurringTemplateWrite & { creation_id: string }) =>
    fetchJson<RecurringTemplate>('/recurring-templates', {
      method: 'POST', body: JSON.stringify(body),
    }),

  patchRecurringTemplate: (id: number, body: Partial<RecurringTemplateWrite>) =>
    fetchJson<RecurringTemplate>(`/recurring-templates/${id}`, {
      method: 'PATCH', body: JSON.stringify(body),
    }),

  pauseRecurringTemplate: (id: number) =>
    fetchJson<RecurringTemplate>(`/recurring-templates/${id}/pause`, { method: 'POST' }),

  resumeRecurringTemplate: (id: number) =>
    fetchJson<RecurringTemplate>(`/recurring-templates/${id}/resume`, { method: 'POST' }),

  endRecurringTemplate: (id: number) =>
    fetchJson<RecurringTemplate>(`/recurring-templates/${id}/end`, { method: 'POST' }),

}
