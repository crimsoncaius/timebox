import { useCallback, useEffect, useMemo, useState } from 'react'
import { ContextualHelp } from '../../components/ContextualHelp'
import { Layout } from '../../components/Layout'
import { BattlePlanSidebarFrame } from '../battle-plan/BattlePlanSidebarFrame'
import { RenameTaskTypeSheet } from './RenameTaskTypeSheet'
import { DeleteTaskTypeResolutionModal } from '../../components/DeleteTaskTypeResolutionModal'
import { ApiHttpError, api, TASK_TYPE_STILL_IN_USE_DETAIL, type TaskType } from '../../lib/api'
import {
  filterTaskTypesByQuery,
  formatTaskTypePathParts,
  groupTaskTypesByRoot,
  pathDepth,
} from '../../lib/taskTypePaths'

function saveStatusClass(saveState: 'idle' | 'saving' | 'saved' | 'error') {
  if (saveState === 'error') return 'text-error'
  if (saveState === 'saving' || saveState === 'saved') return 'text-tertiary'
  return 'text-on-surface-variant'
}

function apiErrorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiHttpError) return e.detailMessage
  if (e instanceof Error) return e.message
  return fallback
}

/** Same frame as Battle Plan's own pages, since Task Types lives under Battle Plan. */
const BATTLE_PLAN_MAIN = 'w-full px-4 py-6 sm:px-8 lg:px-10'

function hasReferences(type: TaskType) {
  return [type.usage_count, type.task_usage_count, type.recurring_template_usage_count, type.time_goal_usage_count]
    .some(count => (count ?? 0) > 0)
}

function needsDeleteResolution(error: unknown) {
  if (!(error instanceof ApiHttpError)) return false
  if (error.status === 422) {
    return error.detailMessage === "Delete or retarget this Task Type's Time Goals before deleting the Task Type"
  }
  return error.status === 409 && [
    TASK_TYPE_STILL_IN_USE_DETAIL,
    'Task type is still used by Battle Plan tasks or recurring templates',
  ].includes(error.detailMessage)
}

export function TaskTypesPage() {
  const [types, setTypes] = useState<TaskType[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle')
  const [newName, setNewName] = useState('')
  const [editingId, setEditingId] = useState<number | null>(null)
  const [renameError, setRenameError] = useState<string | null>(null)
  const [resolveDelete, setResolveDelete] = useState<TaskType | null>(null)
  const [resolveBusy, setResolveBusy] = useState(false)

  const visibleTypes = useMemo(() => filterTaskTypesByQuery(types, newName), [types, newName])

  const grouped = useMemo(() => groupTaskTypesByRoot(visibleTypes), [visibleTypes])

  const migrateTargets = useMemo(
    () => (resolveDelete ? types.filter((t) => t.id !== resolveDelete.id) : []),
    [types, resolveDelete],
  )

  const displayRows = useMemo(() => {
    let stripe = 0
    return grouped.map((g) => ({
      root: g.root,
      rows: g.items.map((t) => ({ t, stripeIndex: stripe++ })),
    }))
  }, [grouped])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const rows = await api.listTaskTypes()
      setTypes(rows)
      return rows
    } catch (e) {
      setError(apiErrorMessage(e, 'Failed to load task types'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const addType = async () => {
    const name = newName.trim()
    if (!name) return
    setSaveState('saving')
    setError(null)
    try {
      await api.createTaskType({ name })
      await load()
      setNewName('')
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
      await api.patchTaskType(id, { name })
      await load()
      setEditingId(null)
      setSaveState('saved')
    } catch (e) {
      setSaveState('error')
      setRenameError(apiErrorMessage(e, 'Failed to update task type'))
    }
  }

  const reloadDeleteResolution = async (error: unknown, id: number) => {
    if (!needsDeleteResolution(error)) return false
    const refreshedTypes = await load()
    const current = refreshedTypes?.find(type => type.id === id)
    if (!current || !hasReferences(current)) return false
    setResolveDelete(current)
    setSaveState('idle')
    return true
  }

  const attemptRemove = async (id: number) => {
    const selected = types.find((t) => t.id === id)
    if (!selected || saveState === 'saving') return
    if (hasReferences(selected)) {
      setEditingId((cur) => (cur === id ? null : cur))
      setResolveDelete(selected)
      setSaveState('idle')
      return
    }
    if (!window.confirm(`Permanently delete “${selected.name}”? This cannot be undone.`)) return
    setEditingId((cur) => (cur === id ? null : cur))
    setSaveState('saving')
    setError(null)
    try {
      await api.deleteTaskType(id)
      await load()
      setSaveState('saved')
    } catch (e) {
      if (await reloadDeleteResolution(e, id)) return
      setSaveState('error')
      setError(apiErrorMessage(e, 'Failed to delete task type'))
    }
  }

  const confirmResolvedDelete = async (targetId?: number) => {
    if (!resolveDelete || resolveBusy) return
    const hasBlocks = (resolveDelete.usage_count ?? 0) > 0
    const hasGoals = (resolveDelete.time_goal_usage_count ?? 0) > 0
    setResolveBusy(true)
    setError(null)
    try {
      await api.deleteTaskType(resolveDelete.id, {
        clearTaskReferences: true,
        cascadeBlocks: hasBlocks && targetId === undefined,
        migrateBlocksTo: hasBlocks ? targetId : undefined,
        deleteGoals: hasGoals && targetId === undefined,
        migrateGoalsTo: hasGoals ? targetId : undefined,
      })
      setResolveDelete(null)
      await load()
      setSaveState('saved')
    } catch (e) {
      if (await reloadDeleteResolution(e, resolveDelete.id)) return
      setResolveDelete(null)
      setSaveState('error')
      setError(apiErrorMessage(e, 'Failed to delete task type'))
    } finally {
      setResolveBusy(false)
    }
  }

  const startEdit = (t: TaskType) => {
    setEditingId(t.id)
    setRenameError(null)
  }

  if (loading && types.length === 0) {
    return (
      <Layout mainClassName={BATTLE_PLAN_MAIN}>
        <BattlePlanSidebarFrame>
          <p className="font-body text-on-surface-variant">Loading…</p>
        </BattlePlanSidebarFrame>
      </Layout>
    )
  }

  return (
    <Layout mainClassName={BATTLE_PLAN_MAIN}>
      <BattlePlanSidebarFrame>
      <div className="flex flex-col gap-12 lg:flex-row lg:items-start lg:gap-16 xl:gap-24">
        {/* Left: editorial intro — intentional asymmetry */}
        <section className="min-w-0 shrink-0 lg:max-w-md lg:pt-4">
          <div className="space-y-5">
            <div className="flex items-center gap-2">
              <h1 className="font-headline text-[2.75rem] font-extralight leading-none tracking-tighter text-on-surface">Task Types</h1>
              <ContextualHelp title="Task Type Paths">
                <p>Task Types classify Tasks and Blocks. Use / to nest a Task Type Path, such as coding/ai.</p>
                <p>Creating a nested path also creates any missing parent Task Types.</p>
              </ContextualHelp>
            </div>
          </div>
          <div
            className="mt-10 inline-flex items-center gap-2 rounded-full border border-outline-variant/15 bg-surface-container-low/90 px-3 py-1.5 text-xs font-medium backdrop-blur-sm dark:border-dark-outline-variant dark:bg-dark-surface-container/50"
            aria-live="polite"
          >
            <span
              className={[
                'h-1.5 w-1.5 shrink-0 rounded-full',
                saveState === 'saving' && 'animate-pulse bg-tertiary',
                saveState === 'saved' && 'bg-tertiary',
                saveState === 'error' && 'bg-error',
                saveState === 'idle' && 'bg-outline-variant/50',
              ]
                .filter(Boolean)
                .join(' ')}
              aria-hidden
            />
            <span className={['font-label tracking-tight', saveStatusClass(saveState)].join(' ')}>
              {saveState === 'saving' && 'Saving…'}
              {saveState === 'saved' && 'Saved'}
              {saveState === 'error' && 'Save failed'}
              {saveState === 'idle' && 'Up to date'}
            </span>
          </div>
        </section>

        {/* Right: workspace — composer + list (tonal layering, no box borders) */}
        <div className="min-w-0 flex-1 space-y-10">
          {error && (
            <div
              className="rounded-2xl bg-error-container/25 px-4 py-3 text-sm text-on-error-container outline-1 outline-error/20 dark:bg-error-container/15 dark:outline-error/30"
              role="alert"
            >
              {error}
            </div>
          )}

          {/* Composer: glass lift + gradient CTA */}
          <section
            className="rounded-2xl bg-surface-container-lowest/85 p-5 shadow-[0_0_40px_rgba(45,52,53,0.04)] backdrop-blur-xl dark:bg-dark-surface-container-lowest/85 dark:shadow-[0_0_40px_rgba(0,0,0,0.25)]"
            aria-labelledby="task-types-composer-heading"
          >
            <h2
              id="task-types-composer-heading"
              className="mb-3 font-headline text-sm font-normal tracking-tight text-on-surface-variant"
            >
              Task type
            </h2>
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:gap-4">
              <label className="min-w-0 flex-1">
                <span className="sr-only">Filter saved types or enter a new task type name</span>
                <input
                  className="w-full rounded-xl bg-surface-container-low/80 px-4 py-3 font-body text-base font-light text-on-surface shadow-inner shadow-black/3 outline-none transition-[background-color,box-shadow] placeholder:text-on-surface-variant focus-visible:bg-surface-container-high/90 focus-visible:ring-1 focus-visible:ring-primary/20 dark:bg-dark-surface-container/60 dark:text-dark-on-surface dark:shadow-black/20 dark:focus-visible:bg-dark-surface-container-high/80"
                  value={newName}
                  placeholder="Search or add (e.g. work)"
                  onChange={(e) => setNewName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void addType()
                  }}
                />
              </label>
              <button
                type="button"
                className="shrink-0 rounded-md bg-linear-to-br from-primary to-primary-dim px-5 py-3 font-headline text-sm font-light tracking-tight text-on-primary shadow-none transition-opacity hover:opacity-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary/40 dark:from-primary/90 dark:to-primary-dim/90"
                onClick={() => void addType()}
              >
                Add
              </button>
            </div>
          </section>

          {/* Saved list: grouped by root segment, breadcrumb display, edit on demand */}
          <section aria-labelledby="task-types-saved-heading">
            <h2
              id="task-types-saved-heading"
              className="mb-4 font-headline text-sm font-normal tracking-tight text-on-surface-variant"
            >
              Saved types
            </h2>
            {types.length === 0 ? (
              <p className="font-body text-sm font-light leading-relaxed text-on-surface-variant">
                No Task Types yet. Add one above before adding a Day block.
              </p>
            ) : visibleTypes.length === 0 ? (
              <p className="font-body text-sm font-light leading-relaxed text-on-surface-variant">
                No matching task types.
              </p>
            ) : (
              <div className="space-y-8">
                {displayRows.map(({ root, rows }) => (
                  <div key={root} className="space-y-2">
                    <h3 className="font-headline text-xs font-normal uppercase tracking-[0.2em] text-on-surface-variant">
                      {root}
                    </h3>
                    <ul className="space-y-2">
                      {rows.map(({ t, stripeIndex }) => {
                        const parts = formatTaskTypePathParts(t.name)
                        const depth = pathDepth(t.name)
                        const indentPx = 8 + depth * 14
                        return (
                          <li
                            key={t.id}
                            className={[
                              'flex flex-wrap items-center gap-2 rounded-xl px-2 py-1 transition-colors sm:gap-3',
                              stripeIndex % 2 === 0 ? 'bg-transparent' : 'bg-surface-container-low/50 dark:bg-dark-surface-container/35',
                            ].join(' ')}
                          >
                              <div
                                className="min-w-0 flex-1 py-2 font-body text-base font-light"
                                style={{ paddingLeft: indentPx }}
                                aria-label={`Task type ${t.name}`}
                              >
                                <span className="text-on-surface">
                                  {parts.ancestorsLabel ? (
                                    <>
                                      <span className="text-on-surface-variant">{parts.ancestorsLabel} / </span>
                                      <span>{parts.leafLabel}</span>
                                    </>
                                  ) : (
                                    <span>{parts.leafLabel}</span>
                                  )}
                                </span>
                              </div>
                            {t.name !== 'unspecified' && (
                              <button
                                type="button"
                                className="shrink-0 rounded-md border border-outline-variant/15 bg-transparent px-3 py-2 font-label text-xs uppercase tracking-wider text-on-surface-variant transition-colors hover:bg-surface-container-high focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary/30 dark:border-dark-outline-variant dark:text-dark-on-surface-variant dark:hover:bg-dark-surface-container-high"
                                aria-label={`Rename ${t.name}`}
                                onClick={() => startEdit(t)}
                              >
                                Rename
                              </button>
                            )}
                            {t.name !== 'unspecified' && (
                            <button
                              type="button"
                              className="shrink-0 rounded-md border border-outline-variant/15 bg-transparent p-2 text-error transition-colors hover:bg-error-container/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-error/30 dark:border-dark-outline-variant dark:hover:bg-error-container/10"
                              aria-label={`Delete ${t.name}`}
                              title={`Delete ${t.name}`}
                              onClick={() => void attemptRemove(t.id)}
                            >
                              <span className="material-symbols-outlined text-[20px]" aria-hidden>
                                delete
                              </span>
                            </button>)}
                          </li>
                        )
                      })}
                    </ul>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
      {types.find(t => t.id === editingId) && <RenameTaskTypeSheet
        key={editingId}
        type={types.find(t => t.id === editingId)!}
        types={types}
        busy={saveState === 'saving'}
        error={renameError}
        onClose={() => setEditingId(null)}
        onSave={(name) => void rename(editingId!, name)}
        onMerged={() => { setEditingId(null); setSaveState('saved'); void load() }}
      />}
      {resolveDelete && <DeleteTaskTypeResolutionModal
        key={resolveDelete.id}
        taskType={resolveDelete}
        migrateTargets={migrateTargets}
        busy={resolveBusy}
        onClose={() => {
          if (!resolveBusy) setResolveDelete(null)
        }}
        onCascade={() => void confirmResolvedDelete()}
        onMigrate={(targetId) => void confirmResolvedDelete(targetId)}
      />}
      </BattlePlanSidebarFrame>
    </Layout>
  )
}
