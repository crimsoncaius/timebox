# Match new Google Calendar events to saved Task Types

A newly imported event can appear without anyone opening the Task Type picker. On its first placement as a future Planned Block, let the backend apply an existing Task Type from the planner. This extends [picker matching](0033-shared-task-type-recommendations.md) to imports. It uses the [post-commit queue](0035-agent-task-type-inference.md) without granting calendar events permission to create Task Types.

Respect the planner's remembered choice or skip for that name. Otherwise try local spelling, then the picker's SubQ matcher when configured. Send only the event title and eligible Task Type IDs and paths. Omit the input from recommendation traces. Identical titles in one refresh share a request. Blank titles and the Busy placeholder are ignored.

Provider work runs after commit, outside the calendar transaction. Check the account, catalog, preferences, title, future start, neutral assignment and links again before applying the result. Update the block and occurrence together. Manual changes, including explicitly choosing `unspecified`, take precedence. A note can stay with the block independently.

An uncertain answer, unavailable provider, interrupted job or full queue can leave the block unclassified. No historical sweep or retry runs on resync. Restoring a placement uses the occurrence's saved classification. [Started plans](0021-google-import-preserves-started-plans.md) and Actual Blocks stay independent of import decisions.
