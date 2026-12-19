# Task Types

Create a category path and verify that Timebox stores the hierarchy.

## Sub-features

- `task-types.create-path` creates a nested type and its missing ancestor.
- `task-types.filter` finds a saved type by entering a matching name in the composer.

## How to get to it (user POV)

- From the Battle Plan sidebar, select **Task Types**, or open `/task-types` directly. Use **Search or add (e.g. work)** to find or create a path.

## Android outline

Open **Task Types** from the navigation shelf. Add `coding/ai/tools` and `coding/android`. Tap **ai** to hide **tools**, then close and reopen **coding**. **ai** should stay closed and **android** should remain visible. Search for `tools` and check the full path. Clear the search and confirm **ai** is still closed.

## Driving it with Playwright

Preconditions: neither `verification` nor `verification/planning` exists. Use a fresh database.

- **Create:** fill the textbox labeled `Filter saved types or enter a new task type name` with `Verification/Planning`. Click the exact `Add` button in the `Task type` region. Check for `Task type verification/planning` in the saved list.
- **Filter:** enter `verification/planning` in the same field and confirm the exact child row remains available. Clear the field and reload.
- **Proof:** compare the reloaded saved list with `GET /api/task-types`. The API includes the rows named `verification` and `verification/planning`.

## Gotchas

- Path names are lowercase on save. Confirm the full path with the row's accessible name or API because the visible child label can omit the ancestor.

## Automatic selection

Create a type named reading. Enter Reading in a new Task, recurring series, unlinked plan or tracking form and pause. Verify the editable field shows reading with the inferred indicator. Change the name, choose a different type, then rename again. The choice should persist without the indicator. Repeat with Clear. Save immediately after typing and verify the stored type through the API. Stage a new path, cancel, and check that neither the path nor its parents appear in the catalog. Repeat and save to verify the hierarchy. Use mocked provider responses for ambiguous and proposed paths in the field tests.
