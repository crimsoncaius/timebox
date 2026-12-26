# Quick Access habit ticks with Undo

Quick Access (the Android Quick Settings tile, Digital Assistant gesture, and iOS Control Center / App Shortcut) previously handled only live time tracking and handed Habit ticks off to the full Habits specialist, which ended in a Confirm card (ADR 0028). Outside the app, tapping Confirm defeats the speed of a one-sentence voice check-in ("I meditated").

## Decision

- **Tracking-or-ticking disambiguation rule.** When a Quick Access request could mean either recording time or ticking a Habit:
  - Explicit time-tracking verbs (`"Start reading"`, `"Track gym"`, `"Stop tracking"`, `"Switch to exercise"`) and explicit timed durations (`"I read for 30 minutes"`, `"Did 20 minutes of meditation"`) stay in Quick Tracking (`track`). A timed duration records an Actual Block rather than silently ticking a Habit.
  - Explicit Habit completions without a timed duration (`"I meditated"`, `"Tick exercise"`, `"Finished journaling"`, `"Check off water"`) target the single matching Habit or Checklist Item Habit (`tick` / `untick`).
  - Bare ambiguous activity names (`"Reading."`, scenario HA3) clarify or fall back rather than guessing between tracking and ticking.
- **Scoped amendment to ADR 0028 for Quick Access.** Clients that support Habit Undo UI opt in by sending `quick_habits_v1: true` alongside `ambient_v1: true` on `POST /assistant/quick-tracking`. When enabled—and only when the user allows immediate ambient actions (`allowAmbientTracking`, i.e. **Always confirm changes** is off)—a confident SubQ Snap decision (`confidence >= 0.8` on `intent`, `habit`, `day`, and `count == "one"`) for a **unique** Habit or Checklist Item Habit on **today** saves immediately under exclusive writer admission using `propose_habit_ticks` + `apply_habit_ticks`, returning `action: "habit_tick"` and a `habit_result` receipt with `undo_available: true`.
- **What still requires confirmation.** Backdated ticks (`day != today`, which can reverse a Skipped Task Occurrence), multi-habit or exclusion requests (`"all except meditation"`), multi-session quota counts (`"twice"`, `"3 sessions"`), duplicate or colliding Habit names, low-confidence decisions, and any request when **Always confirm changes** is enabled continue to hand off to the Habits specialist and its Confirm card (ADR 0028). Already-met / unrecordable today requests return a non-mutating `noop` message without starting a chat agent.
- **Guarded, idempotent Undo.** `POST /assistant/quick-tracking/{request_id}/undo` reverses the exact Task, Session Task or Checklist Item change saved under exclusive writer admission. Several sessions can produce the same Habit count. Undo uses the saved Task Completion operation for a tick and restores the original completion for an untick. A recording stopped by completion stays stopped, and the response tells the user.
  - Under the same admission lock, verify the Reporting Day and time zone, the Habit cell, the saved Task version and its linked plans and recordings. A stale change or a legacy receipt without the original target returns HTTP 409.
  - Repeating Undo returns the saved Undo result. Repeating `POST /assistant/quick-tracking` with the same `request_id` replays the original response without applying the command again.

## Considered Options

- **Keep a Confirm card for Quick Access habit ticks.** Rejected: tapping Confirm from an overlay launched outside the app removes the latency benefit over opening Habits and tapping the cell directly.
- **Allow backdated quick ticks with Undo.** Rejected for this slice: a backdated tick can reverse a Skipped Task Occurrence (ADR 0015), so restoring prior skip state requires richer reversal guards than today-only open/met toggles.
- **Silently tick Habits on timed durations (`"I read for 30 minutes"`).** Rejected: Habit credit is distinct from recorded time (CONTEXT.md), and conflating them risks unintended double mutations without explicit consent.

## Consequences

- Both Android and iOS render the saved Habit tick feedback and an Undo button in their Quick Access overlay/sheet, and omit `quick_habits_v1` whenever **Always confirm changes** is enabled.
- Older clients that do not send `quick_habits_v1` keep the prior handoff behavior unchanged.
- Live benchmark evidence on `subq-snap-1.3` ([2026-12-21](../../benchmarks/habit-ticks/results/2026-12-21.json)) measured 0 confident wrong answers across 94 cases (23/23 on Quick Access) at ~390–408 ms p50 before enabling immediate saves.
