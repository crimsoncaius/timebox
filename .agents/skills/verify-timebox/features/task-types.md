# Task Types

Create a category path and verify that Timebox stores the hierarchy.

## Sub-features

- `task-types.create-path` creates a nested type and its missing ancestor.
- `task-types.filter` finds a saved type by entering a matching name in the composer.

## How to get to it (user POV)

- From the Battle Plan sidebar, select **Task Types**, or open `/task-types` directly. Use **Search or add (e.g. work)** to find or create a path.

## Driving it with Playwright

Preconditions: neither `verification` nor `verification/planning` exists. Use a fresh database.

- **Create:** fill the textbox labeled `Filter saved types or enter a new task type name` with `Verification/Planning`. Click the exact `Add` button in the `Task type` region. Check for `Task type verification/planning` in the saved list.
- **Filter:** enter `verification/planning` in the same field and confirm the exact child row remains available. Clear the field and reload.
- **Proof:** compare the reloaded saved list with `GET /api/task-types`. The API includes the rows named `verification` and `verification/planning`.

## Gotchas

- Path names are lowercase on save. Confirm the full path with the row's accessible name or API because the visible child label can omit the ancestor.
