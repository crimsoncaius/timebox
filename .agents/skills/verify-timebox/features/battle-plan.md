# Battle Plan

Create a project and add a task to its To Do column so it stays in the right place when the board reloads.

## Sub-features

- `battle-plan.project-task` checks project and task creation through the board and persisted project membership.
- `battle-plan.readiness` uses Active status to add an existing task to Day's Ready to Plan queue. See [Day planning](day-planning.md).

## How to get to it (user POV)

- Select **Battle Plan** in the main navigation or load `/battle-plan` directly. Create a project using the plus button beside **Projects**. Select the project and use the add control in **To Do**.
- Open a task and change its status to **Active**. A shared task link goes directly to `/battle-plan?task=<task ID>`.

## Driving it with Playwright

Preconditions: the stock empty database, a fresh browser context and a desktop viewport.

- **Project task:** run `.agents/skills/verify-timebox/scripts/with-timebox .agents/skills/verify-timebox/scripts/battle-plan.mjs` from the root. The helper uses the `Battle Plan` link, `New project` button, `Name` field and `Save project` button. It selects `Verification project`, opens `Add To Do task` in the `To Do tasks` region, fills `Task title` in the `New task` form and clicks `Add task`.
- **Proof:** after reload, `Review the weekly plan` still appears in the project's `To Do tasks` region. Read the card's `data-task-id` and compare `GET /api/tasks/<id>` with the saved project's ID from `GET /api/projects`.
- **Existing task:** click the matching `article[data-task-id]` (or open its shared URL) and confirm the `Task details` dialog shows the task's title before selecting `Active` in `Status` and saving.

## Gotchas

- A narrow browser hides the project sidebar behind `Lists & projects`. Use that entry point when verifying the narrow layout.
- Scope selectors to `To Do tasks` or `New task` so similarly named buttons in other columns do not match. Each packaged run starts with a fresh database so the sample names are unique.
