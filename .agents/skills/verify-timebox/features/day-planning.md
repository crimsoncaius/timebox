# Day planning

Schedule a Ready to Plan task on a day and check that the block links back to that task.

## Sub-features

- `day.plan-click` places a queued task by selecting it and clicking an empty time slot.
- `day.plan-drag` places it by dragging the queue handle onto a slot.

## How to get to it (user POV)

- In Tasks, open a task and change its status to **Active**. Save and open **Day**. Find it under **Ready to Plan**.
- On Day, select the task and click the Planned lane, or drag its handle directly into the lane.

## Driving it with Playwright

Preconditions: an open task in Tasks and an empty Planned slot on the server's `today`. Use a fresh task for each placement path.

- **Queue** — Read the card’s `data-task-id`. Verify that Active tasks appear automatically. Search for a To Do task and confirm its status remains `open` after placement.
- **Click:** go to `/day/<today>` and click the queue button whose exact name is the task title. Click `[data-day-lane="planned"]` in the desired slot. Derive the position from the lane's `data-slot-height` (pixels per 30 minutes, starting at midnight). Scroll the target into view before sending the click.
- **Drag:** use `Drag <task title> to Planned timeline` and the same lane geometry. Capture `[data-testid="planned-placement-preview"]` before releasing. The existing [placement tests](../../../../frontend/e2e/planned-placement.spec.ts) show how to use live bounding boxes for both paths.
- **Proof:** read `GET /api/days/<today>` and find the `time_blocks` row with `lane: planned` and the task ID. Check `start_minute` and `end_minute` against the intended slot. Reload and check the matching `[data-block]` still shows the title and time.

## Editing times in two web tabs

- Open a 09:00 to 10:00 Planned Block in both tabs. Type 08:45 in Start in the first tab. Save 10:30 in End in the second tab, then press Enter in the first. Check that the first tab keeps the draft and asks for review. Read the Day and confirm 09:00 to 10:30 is still saved.
- Choose **Use saved times**, enter 08:45 again and save. Check that End stays at 10:30. Undo and reload to confirm 09:00 to 10:30. The [two-tab test](../../../../frontend/e2e/timebox.spec.ts) covers this sequence.

## Keeping a new web draft while its time changes

- Click an empty slot in either lane, enter a Name and Note, then move the draft and drag both resize handles. The text must stay. In Actual, type a Start and End first. Dragging one edge replaces only that typed time. Create the block, reload and compare the name, note and times. For Actual, start the stack with `ACTIVITY_TRACKING_DEV=True`. The bundled launcher turns it off.
- Hold the `POST /api/days/<date>/blocks` reply, then change Name and Note while **Saving…** shows. Release the reply. The later text must follow as an update to the same Block ID, and **Saved** must wait for it. Repeat by choosing a Task Type instead of **Create block**.
- Fail a save, for example with an Actual time that overlaps another recording. Resize the draft and save again. Check that one block was stored with the latest text and times.

## Correcting an ended Actual Block on web

- With Activity Tracking enabled, open the same 10:15 to 11:15 recording in two tabs. Save 10:45 in End and a new Note in the second tab. Return to the first and verify both values refresh, the duration is 30 minutes and **Save changes** is disabled.
- Start a Block Name draft, change the Note again in the second tab, then save the draft. Reload and read `GET /api/days/<date>`. Check the same `actual_block.id`, both edits and the exact shortened interval.
- Edit the same field in both tabs. Save the second tab first. The first must keep the draft and show the saved value for review. **Use saved values** discards only conflicting edits. **Keep my edits** still requires a separate save. The [browser tests](../../../../frontend/e2e/actual-editor.spec.ts) also exercise a correction arriving during Save.
- Delete the recording in the other tab while a draft is open. Check that the draft stays available to copy and cannot recreate the recording. On a fresh plan, use **Record Actual as planned**, open the recording without changing anything and verify **Undo** still removes it.

- Edit a recording note and cancel navigation to Chronicle by mouse, keyboard and Back. Check the draft survives and can be saved. Repeat with a failed Planned Block save and use **Retry**. Read the saved note after both checks.
- Record the same plan twice. Use the original Undo and check that the Actual disappears and “Already recorded” stays hidden, including after changing dates.

## Overnight blocks on web

- With an isolated UTC fixture, open the second date of a Planned Block spanning 22:30 to 00:45. Check both dates in Block details. Enter 02:00 and 02:45. Both fields should show the open date. Save, read both dates, then Undo and verify the original instants.
- Drag the restored card down an hour. The preview should show 23:30 on the first date through 01:45 on the second. Reload and compare `start_at`, `end_at` and `duration_minutes` on both dates. The projected portions are 30 and 105 minutes.
- With Activity Tracking enabled, move an ended 22:00 to 01:00 recording down 30 minutes from the second date. Check the same three-hour interval in both `actual_blocks[].actual_block` responses. Repeat from the first date with an earlier move. A conflict on the other date must leave the recording unchanged.

## Gotchas

- Read `today` from `/api/health`; the host and application can disagree around midnight.
- If the task is absent from the queue, read back `GET /api/tasks/<id>` and report its readiness and status before attempting placement. Occupied time may move a block to the nearest available slot. Use an empty slot for this recipe.
