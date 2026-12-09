# Day planning

Schedule a Ready to Plan task on a day and check that the block links back to that task.

## Sub-features

- `day.plan-click` places a queued task by selecting it and clicking an empty time slot.
- `day.plan-drag` places it by dragging the queue handle onto a slot.

## How to get to it (user POV)

- In Battle Plan, use **Plan** on a task card or open the card and choose **Add to Ready to Plan**. Open **Day** from the main navigation, a Chronicle date, or a dated link, then choose the task in **Ready to Plan**.
- On Day, select the task and click the Planned lane, or drag its handle directly into the lane.

## Driving it with Playwright

Preconditions: an open task in Battle Plan and an empty Planned slot on the server's `today`. Use a fresh task for each placement path.

- **Queue:** use `Add <task title> to Ready to Plan` on the card and wait for `Remove <task title> from Ready to Plan`. From the `Task details` dialog, use `Add to Ready to Plan` and wait for `Ready to Plan`. Read the task ID from the card's `data-task-id`.
- **Click:** go to `/day/<today>` and click the queue button whose exact name is the task title. Click `[data-day-lane="planned"]` in the desired slot. Derive the position from the lane's `data-slot-height` (pixels per 30 minutes, starting at midnight). Scroll the target into view before sending the click.
- **Drag:** use `Drag <task title> to Planned timeline` and the same lane geometry. Capture `[data-testid="planned-placement-preview"]` before releasing. The existing [placement tests](../../../../frontend/e2e/planned-placement.spec.ts) show how to use live bounding boxes for both paths.
- **Proof:** read `GET /api/days/<today>` and find the `time_blocks` row with `lane: planned` and the task ID. Check `start_minute` and `end_minute` against the intended slot. Reload and check the matching `[data-block]` still shows the title and time.

## Gotchas

- Read `today` from `/api/health`; the host and application can disagree around midnight.
- If the task is absent from the queue, read back `GET /api/tasks/<id>` and report its readiness and status before attempting placement. Occupied time may move a block to the nearest available slot. Use an empty slot for this recipe.
