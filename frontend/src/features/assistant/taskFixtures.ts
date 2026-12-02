export const ids = {
  proposal: '11111111-1111-4111-8111-111111111111', operation: '22222222-2222-4222-8222-222222222222',
  conversation: '33333333-3333-4333-8333-333333333333', run: '44444444-4444-4444-8444-444444444444',
  undo: '55555555-5555-4555-8555-555555555555', refreshed: '66666666-6666-4666-8666-666666666666', refreshedOp: '77777777-7777-4777-8777-777777777777',
}

/** A complete-now Task Proposal as the server streams it. */
export function taskProposalPayload(overrides: Record<string, unknown> = {}) {
  return {
    run_id: ids.run, sequence: 1, schema_version: 1, revision: 1, proposal_id: ids.proposal, operation_id: ids.operation,
    conversation_id: ids.conversation, originating_run_id: ids.run, created_at: '2026-10-23T12:00:00Z', expires_at: '2099-01-01T00:00:00Z',
    request_anchor: { received_at: '2026-10-23T12:00:00Z', reporting_timezone: 'UTC' },
    operations: [{ op: 'complete_now', target: { id: 9 } }],
    review_targets: [{ target: { id: 9 }, kind: 'ordinary', title: 'File taxes', parent: null, before: { status: 'open' }, after: { status: 'completed' }, transitions: ['complete_now'] }],
    side_effects: { '9': { tracking: 'stop', removed_plans: [], removed_plan_count: 0 } }, references: {}, description_review_available: false,
    parent_ids: [], content_hash: 'a'.repeat(64), status: 'draft', source_completed_at: null, ...overrides,
  }
}

export function taskResult(overrides: Record<string, unknown> = {}) {
  return {
    operation_id: ids.operation, proposal_id: ids.proposal, status: 'applied', status_events: [],
    receipt: { schema_version: 1, operation_id: ids.operation, proposal_id: ids.proposal, committed_at: '2026-10-23T12:01:00Z', outcome: 'applied', created: {},
      changes: [{ target_id: 9, kind: 'ordinary', changed_fields: ['status'], approved_after_values: { status: 'completed' } }],
      effects: { stopped_actual_ids: [4], removed_plan_ids: [], completion_instants: [], detached_actual_links: [], cleared_fields: [] },
      undo: { undo_operation_id: ids.undo, eligible: true } },
    submission: null, undo_result: { operation_id: ids.undo, status: 'available', receipt: null }, ...overrides,
  }
}
