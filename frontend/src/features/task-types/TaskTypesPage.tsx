import { useWorkouts } from '../workouts/useWorkouts'
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { plannerSync } from '../battle-plan/plannerSync'
import { ContextualHelp } from '../../components/ContextualHelp'
import { Layout } from '../../components/Layout'
import { BattlePlanSidebarFrame } from '../battle-plan/BattlePlanSidebarFrame'
import { RenameTaskTypeSheet } from './RenameTaskTypeSheet'
import { DeleteTaskTypeResolutionModal } from '../../components/DeleteTaskTypeResolutionModal'
import { ApiHttpError, api, type TaskType, type TaskTypeDeletePreview } from '../../lib/api'
import {
  filterTaskTypesByQuery,
  formatTaskTypePathParts,
  pathDepth,
  taskTypePathPrefixes,
} from '../../lib/taskTypePaths'

function apiErrorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiHttpError) return e.detailMessage
  if (e instanceof Error) return e.message
  return fallback
}

/** Same frame as Battle Plan's own pages, since Task Types lives under Battle Plan. */
const BATTLE_PLAN_MAIN = 'w-full px-4 py-6 sm:px-8 lg:px-10'
const field = 'min-h-11 w-full rounded-lg border border-outline-variant/40 bg-surface-container-lowest px-3 text-base placeholder:text-on-surface-variant focus-visible:outline-2 focus-visible:outline-planned sm:text-sm'
const primary = 'inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 rounded-lg bg-accent px-3 text-sm font-medium text-on-accent hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-planned disabled:opacity-40 dark:bg-accent-dark dark:text-on-accent-dark'
const neutral = 'inline-flex min-h-11 items-center justify-center rounded-lg px-3 text-sm hover:bg-surface-container-high focus-visible:outline-2 focus-visible:outline-planned disabled:opacity-40'

type TaskTypeNode = {
  path: string
  type?: TaskType
  children: Map<string, TaskTypeNode>
  tasks: number
  blocks: number
  goals: number
}

function taskTypeTree(types: TaskType[]) {
  const roots = new Map<string, TaskTypeNode>()
  for (const type of [...types].sort((a, b) => a.name.localeCompare(b.name))) {
    let branch = roots
    for (const path of taskTypePathPrefixes(type.name)) {
      let node = branch.get(path)
      if (!node) {
        node = { path, children: new Map(), tasks: 0, blocks: 0, goals: 0 }
        branch.set(path, node)
      }
      if (path === type.name) node.type = type
      node.tasks += type.task_usage_count ?? 0
      node.blocks += type.usage_count ?? 0
      node.goals += type.time_goal_usage_count ?? 0
      branch = node.children
    }
  }
  return roots
}

function visibleRows(branch: Map<string, TaskTypeNode>, visiblePaths: Set<string> | null, collapsed: Set<string>): TaskTypeNode[] {
  return [...branch.values()].flatMap(node => {
    if (visiblePaths && !visiblePaths.has(node.path)) return []
    if (!visiblePaths && collapsed.has(node.path)) return [node]
    return [node, ...visibleRows(node.children, visiblePaths, collapsed)]
  })
}

function TaskTypeActions({ type, busy, onEdit, onDelete }: {
  type: TaskType
  busy: boolean
  onEdit: (mode: 'rename' | 'merge') => void
  onDelete: () => void
}) {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const itemClass = 'block min-h-11 w-full rounded-md px-3 text-left text-sm hover:bg-surface-container-low focus-visible:outline-2 focus-visible:outline-planned'
  function close() {
    button.current?.focus()
    setOpen(false)
  }
  return (
    <div className="relative inline-flex"
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false) }}
      onKeyDown={event => {
        if (open && event.key === 'Escape') {
          event.stopPropagation()
          close()
        }
      }}>
      <button ref={button} type="button" aria-label={`More actions for ${type.name}`} aria-expanded={open}
        aria-controls={open ? `task-type-actions-${type.id}` : undefined} disabled={busy}
        className="grid size-11 place-items-center rounded-md text-on-surface-variant hover:bg-surface-container-high focus-visible:outline-2 focus-visible:outline-planned disabled:opacity-40"
        onClick={() => { button.current?.focus(); setOpen(!open) }}>
        <span className="material-symbols-outlined text-[20px]" aria-hidden="true">more_horiz</span>
      </button>
      {open && (
        <div id={`task-type-actions-${type.id}`} className="absolute top-full right-0 z-10 min-w-36 rounded-lg border border-outline-variant/40 bg-surface-container-lowest p-1 shadow-md">
          <button type="button" className={itemClass} aria-label={`Rename ${type.name}`} onClick={() => { close(); onEdit('rename') }}>Rename</button>
          <button type="button" className={itemClass} aria-label={`Merge ${type.name}`} onClick={() => { close(); onEdit('merge') }}>Merge</button>
          <button type="button" className={`${itemClass} text-error`} aria-label={`Delete ${type.name}`} onClick={() => { close(); onDelete() }}>Delete</button>
        </div>
      )}
    </div>
  )
}

function hasReferences(type: TaskType) {
  return [type.usage_count, type.task_usage_count, type.recurring_template_usage_count, type.time_goal_usage_count]
    .some(count => (count ?? 0) > 0)
}

async function deletionPreview(type: TaskType) {
  if (type.id < 0) throw Error('Wait for this Task Type to sync.')
  const preview = await api.previewTaskTypeDeletion(type.id)
  if (preview.task_type.id !== type.id || preview.task_type.created_at !== type.created_at) {
    throw Error('This Task Type was replaced. Choose a Task Type again.')
  }
  if (!preview.preview_token || preview.goal_summaries.length !== (preview.task_type.time_goal_usage_count ?? 0)) {
    throw Error('Could not verify the affected Time Goals. Refresh and try again.')
  }
  return preview
}

export function TaskTypesPage() {
  const { snapshot: workouts } = useWorkouts()
  const [usage, setTypes] = useState<TaskType[]>([])
  const synced = useSyncExternalStore(plannerSync?.subscribe ?? (() => () => {}), plannerSync?.current ?? (() => undefined))
  const types = useMemo(() => {
    if (!synced?.data) return usage
    const byId = new Map(usage.map(t => [t.id, t]))
    return synced.data.task_types.map(t => ({ ...byId.get(t.id), ...t }))
  }, [usage, synced?.data])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle')
  const [query, setQuery] = useState('')
  const [draftName, setDraftName] = useState<string | null>(null)
  const [collapsed, setCollapsed] = useState(new Set<string>())
  const [editing, setEditing] = useState<{ id: number; observed: string; mode: 'rename' | 'merge' } | null>(null)
  const [renameError, setRenameError] = useState<string | null>(null)
  const [resolveDelete, setResolveDelete] = useState<{ preview: TaskTypeDeletePreview; changed: boolean } | null>(null)
  const [resolveBusy, setResolveBusy] = useState(false)

  const tree = useMemo(() => taskTypeTree(types), [types])
  const visiblePaths = query.trim() ? new Set(filterTaskTypesByQuery(types, query).flatMap(type => taskTypePathPrefixes(type.name))) : null
  const rows = visibleRows(tree, visiblePaths, collapsed)
  const editingType = types.find(type => type.id === (editing && (synced?.ids[editing.id] ?? editing.id)))
  const migrateTargets = useMemo(
    () => (resolveDelete ? types.filter((t) => t.id > 0 && t.id !== resolveDelete.preview.task_type.id) : []),
    [types, resolveDelete],
  )

  const load = useCallback(async () => {
    setLoading(!plannerSync?.current().data)
    setError(null)
    try {
      const rows = await api.taskTypeUsage()
      setTypes(rows)
      return rows
    } catch (e) {
      if (!plannerSync?.current().data) setError(apiErrorMessage(e, 'Failed to load task types'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const addType = async () => {
    const name = draftName?.trim()
    if (!name || saveState === 'saving') return
    setSaveState('saving')
    setError(null)
    try {
      await api.createTaskType({ name })
      if (!plannerSync) await load()
      setDraftName(null)
      setQuery('')
      setCollapsed(previous => {
        const next = new Set(previous)
        taskTypePathPrefixes(name).forEach(path => next.delete(path))
        return next
      })
      setSaveState('saved')
    } catch (e) {
      setSaveState('error')
      setError(apiErrorMessage(e, 'Failed to create task type'))
    }
  }

  const rename = async (id: number, name: string) => {
    setRenameError(null)
    setSaveState('saving')
    setError(null)
    try {
      if (plannerSync) await plannerSync.changeType(name, id, editing?.observed)
      else {
        await api.patchTaskType(id, { name })
        await load()
      }
      setEditing(null)
      setSaveState('saved')
    } catch (e) {
      setSaveState('error')
      setRenameError(apiErrorMessage(e, 'Failed to update task type'))
    }
  }

  const reconcileMerge = async (message: string) => {
    setEditing(null)
    setSaveState('error')
    plannerSync?.retry()
    const saved = await load()
    setError(saved ? message : 'Could not check the merge. Reconnect and reload Task Types to see what was saved.')
  }

  const deleteFailed = async (error: unknown) => {
    setResolveDelete(null)
    plannerSync?.retry()
    await load()
    setSaveState('error')
    setError(apiErrorMessage(error, 'Failed to delete task type'))
  }

  const confirmDelete = async (preview: TaskTypeDeletePreview, targetId?: number) => {
    if (resolveBusy) return
    const type = preview.task_type
    const hasBlocks = (type.usage_count ?? 0) > 0
    const hasGoals = (type.time_goal_usage_count ?? 0) > 0
    setResolveBusy(true)
    setError(null)
    try {
      await api.deleteTaskType(preview, {
        clearTaskReferences: Boolean(type.task_usage_count || type.recurring_template_usage_count),
        cascadeBlocks: hasBlocks && targetId === undefined,
        migrateBlocksTo: hasBlocks ? targetId : undefined,
        deleteGoals: hasGoals && targetId === undefined,
        migrateGoalsTo: hasGoals ? targetId : undefined,
      })
      setResolveDelete(null)
      await load()
      setSaveState('saved')
    } catch (e) {
      if (e instanceof ApiHttpError && e.status === 412) {
        try {
          const refreshed = await deletionPreview(type)
          setResolveDelete({ preview: refreshed, changed: true })
          plannerSync?.retry()
          await load()
        } catch (refreshError) {
          await deleteFailed(refreshError)
        }
      } else await deleteFailed(e)
    } finally {
      setResolveBusy(false)
    }
  }

  const attemptRemove = async (type: TaskType) => {
    if (resolveBusy || saveState === 'saving') return
    setEditing(null)
    setResolveBusy(true)
    setSaveState('idle')
    setError(null)
    try {
      const preview = await deletionPreview(type)
      const changed = preview.task_type.name !== type.name
      if (changed || hasReferences(preview.task_type)) {
        setResolveDelete({ preview, changed })
      } else if (window.confirm(`Permanently delete “${type.name}”? This cannot be undone.`)) {
        await confirmDelete(preview)
      }
    } catch (e) {
      await deleteFailed(e)
    } finally {
      setResolveBusy(false)
    }
  }

  return (
    <Layout mainClassName={BATTLE_PLAN_MAIN}>
      <BattlePlanSidebarFrame>
        <div className="min-w-0 space-y-3">
          <header className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <h1 className="font-headline text-2xl font-medium tracking-tight">Task Types</h1>
              <ContextualHelp title="Task Type Paths">
                <p>Use / to nest a Task Type, such as coding/ai. Missing parent types are created with the path.</p>
                <p>Usage counts include nested types.</p>
              </ContextualHelp>
            </div>
            <div className="flex w-full min-w-0 items-center gap-2 sm:w-auto">
              <input type="search" aria-label="Filter task types" className={field} value={query}
                placeholder="Filter task types…" onChange={event => setQuery(event.target.value)} />
              <button type="button" className={primary} disabled={saveState === 'saving'} onClick={() => setDraftName(query)}>
                <span className="material-symbols-outlined text-[17px]" aria-hidden="true">add</span>Add type
              </button>
            </div>
          </header>

          {draftName !== null && (
            <form aria-label="Add task type" className="flex flex-wrap items-center gap-2 rounded-xl border border-outline-variant/30 bg-surface-container-low p-3"
              onSubmit={event => { event.preventDefault(); void addType() }}>
              <label className="min-w-40 flex-1">
                <span className="sr-only">New task type path</span>
                <input autoFocus className={field} value={draftName} placeholder="New path, e.g. work/engineering"
                  onChange={event => setDraftName(event.target.value)} disabled={saveState === 'saving'} />
              </label>
              <button type="button" className={neutral} disabled={saveState === 'saving'} onClick={() => setDraftName(null)}>Cancel</button>
              <button type="submit" className={primary} disabled={saveState === 'saving' || !draftName.trim()}>Add</button>
            </form>
          )}

          {synced?.conflicts.length ? <a href="/battle-plan">Review saved changes in Tasks</a> : null}
          {error && (
            <div role="alert" className="rounded-lg bg-error-container/20 px-3 py-2.5 text-sm text-error">
              {error}
            </div>
          )}
          <p role="status" className="text-xs text-on-surface-variant empty:hidden">
            {loading ? 'Loading task types…' : saveState === 'saving' ? 'Saving…' : saveState === 'saved' ? 'Saved' : ''}
          </p>

          {types.length === 0 ? (
            !loading && !error && <p className="rounded-xl border border-outline-variant/30 bg-surface-container-lowest p-4 text-sm text-on-surface-variant">
              No Task Types yet. Add one above before adding a Day block.
            </p>
          ) : rows.length === 0 ? (
            <p className="rounded-xl border border-outline-variant/30 bg-surface-container-lowest p-4 text-sm text-on-surface-variant">No matching task types.</p>
          ) : (
            <div className="rounded-xl border border-outline-variant/30 bg-surface-container-lowest">
              <table aria-label="Task Types" className="w-full table-fixed border-collapse text-sm">
                <colgroup>
                  <col />
                  <col span={3} className="w-11 sm:w-20 lg:w-24" />
                  <col className="w-12 sm:w-14" />
                </colgroup>
                <thead className="text-xs text-on-surface-variant">
                  <tr>
                    <th scope="col" className="py-2 pl-3 text-left font-medium sm:pl-4">Name</th>
                    <th scope="col" className="py-2 text-right font-medium">Tasks</th>
                    <th scope="col" className="py-2 text-right font-medium">Blocks</th>
                    <th scope="col" className="py-2 text-right font-medium">Goals</th>
                    <th scope="col"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(({ path, type, children, tasks, blocks, goals }) => {
                    const { leafLabel } = formatTaskTypePathParts(path)
                    const expanded = !collapsed.has(path)
                    return (
                      <tr key={path} className="border-t border-outline-variant/25 hover:bg-surface-container-low/50">
                        <th scope="row" aria-label={`Task type ${path}`} className="py-1 text-left" title={path}>
                          <div className="flex min-w-0 items-center gap-1 pr-1" style={{ paddingInlineStart: 4 + Math.min(pathDepth(path), 4) * 12 }}>
                            {children.size > 0 && !visiblePaths ? (
                              <button type="button" className="grid size-7 shrink-0 place-items-center rounded-md text-on-surface-variant hover:bg-surface-container-high focus-visible:outline-2 focus-visible:outline-planned"
                                aria-label={`${expanded ? 'Collapse' : 'Expand'} ${path}`} aria-expanded={expanded}
                                onClick={() => setCollapsed(previous => {
                                  const next = new Set(previous)
                                  if (next.has(path)) next.delete(path)
                                  else next.add(path)
                                  return next
                                })}>
                                <span className="material-symbols-outlined text-[17px]" aria-hidden="true">{expanded ? 'expand_more' : 'chevron_right'}</span>
                              </button>
                            ) : <span aria-hidden="true" className="w-7 shrink-0" />}
                            <span className={`wrap-anywhere ${children.size ? 'font-semibold' : 'font-normal'}`}>{leafLabel}</span>
                            {type && workouts?.enabled && workouts.settings.task_type_ids.includes(type.id) && <span className="shrink-0 rounded bg-done-tint px-1 text-[10px] font-medium text-done dark:bg-done-dark-tint dark:text-done-dark">Workouts</span>}
                          </div>
                        </th>
                        {[tasks, blocks, goals].map((count, index) => (
                          <td key={index} className="text-right text-xs tabular-nums text-on-surface-variant sm:text-sm">{count || '–'}</td>
                        ))}
                        <td className="pr-0.5 text-right sm:pr-2">
                          {type && type.name !== 'unspecified' && (
                            <TaskTypeActions type={type} busy={loading || resolveBusy || saveState === 'saving'}
                              onEdit={mode => { setEditing({ id: type.id, mode, observed: type.name }); setRenameError(null) }}
                              onDelete={() => void attemptRemove(type)} />
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
        {editing && editingType && <RenameTaskTypeSheet
          key={editing.id}
          type={editingType}
          workoutLinked={workouts?.enabled && workouts.settings.task_type_ids.includes(editingType.id)}
          mode={editing.mode}
          types={types}
          busy={saveState === 'saving'}
          error={renameError}
          onClose={() => setEditing(null)}
          onSave={name => void rename(editing.id, name)}
          onInvalidated={message => void reconcileMerge(message)}
          onMerged={() => { setEditing(null); setSaveState('saved'); void load() }}
        />}
        {resolveDelete && <DeleteTaskTypeResolutionModal
          key={resolveDelete.preview.preview_token}
          preview={resolveDelete.preview}
          changed={resolveDelete.changed}
          migrateTargets={migrateTargets}
          busy={resolveBusy}
          onClose={() => {
            if (!resolveBusy) setResolveDelete(null)
          }}
          onCascade={() => void confirmDelete(resolveDelete.preview)}
          onMigrate={(targetId) => void confirmDelete(resolveDelete.preview, targetId)}
        />}
      </BattlePlanSidebarFrame>
    </Layout>
  )
}
