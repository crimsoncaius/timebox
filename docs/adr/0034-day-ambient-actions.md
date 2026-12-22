# Let Day save reversible Assistant changes with Undo

Accepted 2026-12-16.

## Decision

A user asking Day to move a block to a clear time can inspect the result on the timeline and undo it immediately. Asking for the same decision a second time adds friction. Keep the domain validations and make user review depend on the effects of the whole request.

This amends the confirmation rules in ADRs 0014, 0019, 0026, 0027 and 0029 only when Android or iOS sends `ambient_v1`, `day_actions_v1` and `tracking_mode=review_later` from Day and the routing decisions keep ownership on Day. The global **Always confirm changes** setting wins. Routing, Internal handoffs, Quick Assistant, other pages, Web and MCP retain their own policies.

The specialist can call `change_plan`, `change_tasks`, `record_activity` and `change_recording`. These tools stage typed requests. The [Day policy](../../backend/app/services/assistant_day.py) and [live tracking checks](../../backend/app/services/assistant_reviews.py) determine what commits. The model cannot grant itself permission or announce a successful write. Questions and previews call read tools. Missing details or conflicting intervals call for a focused question.

- Save local Planned Block edits, including removal of an unlinked block and scheduling eligible Tasks. A bounded `plan_sequence` runs in order. A rolled-back preview checks each step against the effects of earlier ones. Recheck the complete request under writer admission. Reject imported targets in a sequence.
- Save reversible ordinary Task and Subtask edits as a set. Completion with a reminder, running activity, plan removal or detached recordings needs review. Keep pending creation drafts, description and reminder edits, recurring work and destructive Task actions on the review path.
- Use the journal for eligible live starts, switches and stops, including stated times, gap backfills and edits to unlinked ended recordings. Keep linked recording changes, splits, boundary moves, deletions and ambiguous choices on the review path.
- Keep imported meeting changes and suggested Task Types on the review path. An unavailable or invalid SubQ classification also requires review. A valid no-match may save the named block unclassified. A mixed Task and tracking request cannot save one part automatically. Each independent review retains its own confirmation. Invalid changes with no valid review leave the planner unchanged.

## Direct execution for Day question options

When a Day client also advertises `day_option_actions_v1`, Turn 1 `ask_user` may attach typed action bindings for single-choice buttons (`choices`), editable `time_range` drafts (`draft`), or `time`/`date`/`duration` pickers (`template`). [Day option actions](../../backend/app/services/assistant_day_options.py) dry-run validates fixed choices and link targets before showing the question, keeps the canonical commands private on the persisted turn (`context_inputs["day_option_bindings"]`), and exposes only `direct_actions: true` on the public question payload so clients can announce apply semantics.

On Turn 2, a matching choice tap or picker confirmation executes directly through the same [Day policy](../../backend/app/services/assistant_day.py) and [tracking execution](../../backend/app/services/assistant_tracking_v2.py) paths with zero second LLM turn. **Always confirm changes** and ADR 0034 review gates still hold (yielding a review card instead of an automatic save when required), Undo and Change History work identically, and off-menu replies or stale schedule conflicts fall back to the normal LLM turn.

## Persistence and recovery

A successful change and its run receipt commit together. New Day results reuse the existing `tracking_result` envelope with `action=day`, a message and Undo availability. Live tracking keeps its existing receipt. Android and iOS refresh affected views, collapse the Day assistant prompt on recorded direct options, and can fetch a lost result by run ID. Never resubmit an uncertain write with a fresh run ID.

Migration `053_day_action_undo` stores private inverse data on the Ambient turn. Plan Undo checks the affected blocks, linked Task versions, reporting zone and restored intervals. Task Undo uses the existing guarded inverse, including moving newly created work to Trash. Recording Undo checks journal provenance. A stale inverse fails without overwriting later edits. Repeated Undo returns the saved result.

Run the [Day outcome suite](../experiments/assistant-scenarios.md#day-autonomy), [recovery tests](../../backend/tests/test_day_actions.py), [direct option tests](../../backend/tests/test_day_option_actions.py) and the [Day option-action benchmark](../../benchmarks/day-options/README.md). Scripted cases verify execution and recovery. Language understanding and decision model accuracy require separate live evaluations.
