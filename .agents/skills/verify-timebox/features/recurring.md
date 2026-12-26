# Recurring

Create a recurring task series and verify that the saved schedule can be paused and resumed.

## Sub-features

- `recurring.daily-series` creates a daily series and checks its upcoming schedule.
- `recurring.pause-resume` moves the series between the Active and Paused views.

## How to get to it (user POV)

- From **Tasks**, choose **Recurring** in the sidebar or open `/battle-plan?view=recurring`. Select **New recurring task** to create a series, or use the controls beside an existing series.

## Driving it with Playwright

Preconditions: a fresh database and a loaded application date. Keep the default start date for a rule with no backfill.

- **Create:** click `New recurring task`. In the dialog of the same name, use the `On a schedule` radio, fill `Title` with `Verification daily series`, click the `Daily` preset, and click `Create recurrence`. Select the resulting `Verification daily series` button and look for `Next five` in the `Recurring task series Verification daily series` dialog.
- **Pause and resume:** close the details with `Close recurring details`. In the `article` containing the exact title button, click `Pause`, then click the `Paused` filter and find the series. Click `Resume` from that row, select `Active`, reload, and find the series again.
- **Proof:** check `GET /api/recurring-templates?status=paused` after pausing and `GET /api/recurring-templates?status=active` after resuming. Compare the same template ID and its `upcoming` dates with what the UI shows.
- To check **Checklist Items and quotas**, start a new daily series with today’s date. Choose `Ready to Plan`, enable `Track as habit` and enter two titles in `Checklist (one title per line)`. Check that `Times per period` is disabled with an explanation. Save, reload and compare the series’ `checklist_items` with the `subtasks` on its first Task Occurrence via `GET /api/tasks/{id}`. In a second draft, enter and then clear the checklist. Choose `Times per period` and verify the saved quota has no Checklist Items.
- To check **Subtasks added to one Task Occurrence**, add and check a Subtask on today's Task, then change only the series' `Importance`. Compare `GET /api/tasks/{id}` before and after. The added Subtask keeps its title and check. Repeat with the Task completed.
- To check **Checklist Items with equal titles**, track a daily series with two `Read` lines, check a different day for each in Habits and rename only the first line. Both `checklist_items` IDs and their Met days stay in place.

## Gotchas

- The create button remains disabled until Timebox knows today's date. If date loading fails, capture the error and `Retry date` state.
- A start date in the past can prompt for backfill. Capture the confirmation behavior separately when testing that path.
