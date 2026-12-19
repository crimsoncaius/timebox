# Share one read-only Task Type resolver across pickers and reviewed proposals

Accepted 2026-12-14. Updated 2026-12-16 to share SubQ Snap 1.3 and the backend `SUBQ_API_KEY` with Ambient routing. [ADR 0036](0036-editable-task-type-inference.md) revises the acceptance boundary for Web and Android creation.

A Block Name can describe an activity without naming its Task Type. For example, “Lift weights” can suggest Workout, but “Write an article about workouts” describes Writing. Use the [same backend resolver](../../backend/app/services/task_type_recommendation.py) for Task Type Recommendations rather than teaching each client or Assistant specialist its own classification rules.

## Decision

Return an existing Task Type ID or no recommendation. Never create a Task Type or write an assignment. Use only the current planner’s active Task Types, excluding `unspecified`. With no input, no eligible candidates or more than 254 candidates, abstain.

1. **Try spelling first for a single input.** Prefer a unique normalized full Task Type Path. For an input without `/`, also allow a leaf similarity of at least 0.83 with a lead of at least 0.10 over the runner-up. Never discard a supplied ancestor to force a leaf match.
2. **Otherwise ask SubQ Snap 1.3 once.** Send the eligible paths and nonblank, separately labelled name, picker query and linked Task name. Multiple inputs go together; an exact match on one cannot override the others. Do not send Supporting Notes, descriptions, Projects or history. Keep credentials on the server.
3. **Abstain when uncertain.** Accept only an eligible choice with provider confidence of at least 0.83. Spelling similarity and provider confidence are separate measures. A no-match answer, low confidence, missing credentials, timeout or invalid response leaves the caller without a suggestion. Keep the reason distinguishable for evaluation.

## Acceptance boundary

- **Task Type picker:** show a suggestion for explicit acceptance through the existing save flow. Ordinary path matching, ranking and manual creation remain independent under [ADR 0007](0007-task-type-path-matching-and-canonicalization.md) and [ADR 0008](0008-one-task-type-picker-for-assignment.md).
- **Day Ambient:** resolve only a new named Planned Block with no linked Task and an omitted Task Type. Preserve the Block Name, explicit IDs, explicit requests to leave it unclassified and [linked Task copying](0005-task-type-copied-then-independent.md). Without a match the Block remains `unspecified`. Show a recommendation for explicit review. [Day actions](0034-day-ambient-actions.md) may save an unclassified Block after a valid no-match result or an explicit user choice. An unavailable classifier or malformed response requires review. [Server confirmation](0027-assistant-planning-proposals-use-server-confirmation.md) revalidates the reviewed change, never reruns classification or substitutes another type.

This decision does not authorize automatic classification of tracking writes, edits or historical records. New callers must provide explicit acceptance or a reviewable proposal before applying a recommendation.

## Evidence and alternatives

Spelling handles clear matches without a network call. SubQ handles paraphrases and competing context at the cost of latency and an external request. Defer embeddings: a nearest neighbor is not necessarily suitable, and an embedding index would add model and catalog maintenance. Reconsider if larger catalogs show recurring misses, excessive latency or cost. Compare against this resolver on wrong assignments as well as missed matches and correct abstentions.

In the initial [Day semantic benchmark](../experiments/assistant-scenarios.md#day-task-type-resolution), DP20–DP23 selected the expected types through live JEV, DP24 returned no match and DP25 bypassed resolution as requested. This was one run with eight eligible types, not evidence of reliability at production scale. Check `resolutions` separately from scenario passes: a direct ID can yield the correct outcome without exercising the resolver.

## Amendment for agent captures

[ADR 0035](0035-agent-task-type-inference.md) governs delegated classification after an authorized agent capture. Omission can authorize reuse or creation of one broad root when no saved path fits, including on a first capture. This replaces pre-confirmation resolution for new named Day Ambient Blocks. The shared picker still requires acceptance and cannot create categories automatically. Linked copying and independent history remain in force.
