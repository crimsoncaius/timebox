# Task Types

Create a category path and verify that Timebox stores the hierarchy.

## Sub-features

- `task-types.create-path` creates a nested type and its missing ancestor.
- `task-types.filter` finds a saved type by entering a matching name in the filter.
- `task-types.delete` requires fresh approval when the reviewed type or its goals change.

## How to get to it (user POV)

- From the Tasks sidebar, select **Task Types**, or open `/task-types` directly. Use **Filter task types** to search and **Add type** to create a path.

## Android outline

Open **Task Types** from the navigation shelf. Add `coding/ai/tools` and `coding/android`. Tap **ai** to hide **tools**, then close and reopen **coding**. **ai** should stay closed and **android** should remain visible. Search for `tools` and check the full path. Clear the search and confirm **ai** is still closed.

## Driving it with Playwright

Preconditions: neither `verification` nor `verification/planning` exists. Use a fresh database.

- **Create:** select **Add type**, enter `Verification/Planning` in **New task type path** and choose **Add**. Check for `Task type verification/planning` in the saved list.
- **Filter:** enter `verification/planning` in **Filter task types** and confirm the exact child row remains available. Clear the field and reload.
- **Proof:** compare the reloaded saved list with `GET /api/task-types`. The API includes the rows named `verification` and `verification/planning`.

## Permanent deletion

On disposable data, give `notes` a weekly Time Goal and `writing` a daily one. Open **Delete notes**. Leave the review showing one goal open and merge `writing` into `notes` in another tab. Confirm the original deletion. The updated review must show both goals and their target histories. Check that both period reads still succeed after a reload. Only a fresh confirmation may remove them. See the [two-tab test](../../../../frontend/e2e/task-type-deletion.spec.ts).

Repeat on Android and iPhone with an edit to a goal target while deletion is open. Check the new target and the reset choices. Cancel and confirm the goal still exists.

## Gotchas

- Path names are lowercase on save. Confirm the full path with the row's accessible name or API because the visible child label can omit the ancestor.

## Automatic selection

Create a type named reading. Enter Reading in a new Task, recurring series, unlinked plan or tracking form and pause. Verify the editable field shows reading with the inferred indicator. Change the name, choose a different type, then rename again. The choice should persist without the indicator. Repeat with Clear. Save immediately after typing and verify the stored type through the API. Stage a new path, cancel, and check that neither the path nor its parents appear in the catalog. Repeat and save to verify the hierarchy. Use mocked provider responses for ambiguous and proposed paths in the field tests.

Open New Task twice with the same name, with previews that propose different types. Cancel the second draft and save the first. It should keep the type it showed.

On mobile, choose a Project and a Task Type in a New Task draft and delete them from another client. The draft should show Unavailable, keep its text and ask for a replacement on Add. Then open an Unset Task, choose Unset and save. A pending classification should not fill it.

## Planned work with Activity Tracking

Give a Task Type a future Planned Block and no recorded time. Move its blocks to another type during deletion, then reload Day and check the same plan has the new type. Repeat on a fresh type with permanent removal. A separate running recording must stay unchanged. A type with recorded time must still reject both operations.
