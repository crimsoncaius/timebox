# Timebox verification map

Use this map to identify the affected entry points, then drive each relevant path and check the saved result. Start with the empty, migrated UTC database described in [Verify Timebox](../SKILL.md). Create named fixtures through the real UI unless they are unrelated preconditions. The Playwright recipes use the desktop layout at 1440 × 900. Use `$TIMEBOX_VERIFY_URL/api/health` to get the application's `today` for date-sensitive checks.

| Feature | What to verify |
| --- | --- |
| [Battle Plan](battle-plan.md) | Create and persist a project task, including its placement in the correct project and status column. |
| [Day planning](day-planning.md) | Place a Ready to Plan task in the Planned lane and check the saved range and task link. |
| [Chronicle](chronicle.md) | Find a day with a plan, open it from the calendar, and match the date and plan. |
| [Recurring](recurring.md) | Create a daily series, check upcoming dates, and verify pause and resume. |
| [Task Types](task-types.md) | Create a nested category and check that its full path and parent persist. |

Capture the action, visible result, and read-back under the run's evidence directory. Name the entry point you tried when reporting a failure. If a precondition cannot be created or loaded, report that path as blocked with the failed step.
