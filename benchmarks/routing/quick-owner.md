# Quick Assistant Q1 owner contract · v1

Use this rubric to label and grade Quick Assistant requests for local and cloud models. It defines the expected answer for evaluation. The [API routing policy](../../docs/quick-tracking.md#quick-routing) determines when to use each model.

**Which single destination can handle the whole request?** Predict one of the 13 owner codes below. “I read for 20 minutes” records time. “I finished reading” reports a completion. “Reading” alone needs a question.

## What the classifier knows

Use the message as received, origin `quick` and empty references. Do not assume a running timer, a matching Habit, a selected Task, prior conversation or a particular screen. Keep cases with extra context in a separate experiment. Exclude exact [navigation shortcuts](../../backend/app/services/assistant_ambient.py#L123) such as “Open Habits” from Q1 scores. They bypass the model.

Q1 selects a destination. It never chooses a record, approves a save or decides whether a Habit qualifies for immediate execution. The [Quick interpreter](../../backend/app/services/quick_tracking.py#L99) and [Habit checks](../../docs/adr/0039-quick-access-habit-ticks-with-undo.md) handle those decisions.

## How to choose

1. Identify the requested outcome. Respect an explicit destination when it covers the whole request. A mere mention of a page or object does not override the action.
2. If the operation or destination is genuinely unclear, choose `clarify`. If only a detail is missing, choose the known owner. “Move my appointment” belongs to Day even if Day must ask which appointment or when.
3. Choose the narrowest owner that can handle all requested work. “Tick reading and exercise” stays with Habits. “Start reading and tick my reading Habit” requires `internal`. Never drop one part. Clear general or unsupported requests also go to `internal`.
4. Apply the boundaries below. If two owners still cover the same outcome, record a preferred owner and justify any acceptable alternative before viewing predictions.

## Owner vocabulary

Use the readable names when discussing intent and the existing codes in datasets and adapters. This keeps model comparisons independent of label wording.

| Intent | Owner code | Scope | Example |
| --- | --- | --- | --- |
| Activity tracking | `continue` | Start, switch, stop or log one activity, including a past interval | I spent 35 minutes rehearsing |
| Habit tracking | `habits` | Tick, untick or inspect Habit and checklist item completions, streaks or quotas | Tick reading yesterday |
| Day planning | `day` | Inspect a day's schedule, change Planned Blocks or correct existing recordings | Move my 2 pm appointment to noon |
| Task management | `battle_plan` | Capture, organize, complete, prioritize or schedule saved Tasks, Subtasks and Projects | Mark the reading Task done |
| Calendar history | `chronicle` | Find past dates, gaps, plans, recordings or completions | Which days did I read last month? |
| Time analytics | `trends` | Aggregate or compare durations, patterns or planned versus actual time | How many hours did I read last month? |
| Recurring work | `recurring` | Set up or change a series, recurrence, Habit definition or checklist | Make reading a weekday Habit |
| Time Goals | `goals` | Manage duration targets or inspect progress and contributing Blocks | Set a monthly goal of six hours of rowing |
| Task Types | `task_types` | Inspect or edit classification preferences and category paths | Merge the Fiction Task Type into Reading |
| Settings | `settings` | Inspect or change supported app preferences | Change my reporting zone to Madrid |
| Change History | `change_history` | Explain saved changes or failed Quick Tracking attempts | Why did my last recording fail? |
| General Assistant | `internal` | General reasoning, unsupported work or work requiring several owners | Compare my goals with my Habit checkmarks |
| Clarification | `clarify` | No identifiable operation or no way to choose a destination | Do the first one instead |

## Boundary decisions

- **Recording versus completing.** Follow [ADR 0039](../../docs/adr/0039-quick-access-habit-ticks-with-undo.md). “Start reading”, “Stop tracking” and “I read for 30 minutes” go to `continue`. “I meditated” and “Finished reading” go to `habits` as untimed routine completions. An explicit Task completion goes to `battle_plan`. “Reading” and “Done” alone go to `clarify`. A duration in a Habit's name (“Tick my 10-minute meditation Habit”) is not a request to record elapsed time.
- **One recording versus a correction or plan.** “Log cycling from 7 to 8 this morning” goes to `continue`. “Change this morning's cycling recording to 7–8” and “Block 7–8 tomorrow for cycling” go to `day`. “Why did the edit fail?” goes to `change_history` when the message identifies a Timebox change.
- **Task versus calendar.** “Add a Task to buy milk” and “Set a deadline on the milk Task” go to `battle_plan`. Moving a scheduled block goes to `day`. For “Schedule my saved milk Task tomorrow”, prefer `battle_plan` because the target is a saved Task. Accept `day` if the same Task can be scheduled there. This overlap does not extend to creating an unrelated block.
- **Habit versus series versus goal.** “Did I tick reading twice this week?” goes to `habits`. “Change my reading Habit to twice a week” goes to `recurring`. “How close am I to my weekly reading hours goal?” goes to `goals`. A count, multiple Habits or an earlier date may require review but does not change Habit ownership.
- **History versus analysis.** Use `day` for a specific day's timeline, `chronicle` to locate past dates or events, `trends` for aggregate time and `change_history` for the audit trail. Classify by the requested result even when all four mention yesterday.

## Annotation and scoring

Record the exact message, preferred code, any acceptable codes and a short reason for ambiguity or overlap. Use alternatives only when either destination can fulfill the same request. If different readings imply different actions and the rules above do not resolve them, prefer `clarify` alone. Review disputed labels before scoring. Keep paraphrase families together and keep development examples out of the holdout.

Report three results separately against the same labels.

1. **Raw classification.** Count preferred matches and, separately, preferred plus acceptable matches. Report per-owner counts and confusions. Include missing or invalid answers as misses.
2. **Confidence gate.** Report coverage, accepted accuracy and confident errors. A low score is an abstention. Only a model choice of `clarify` predicts a need for clarification.
3. **Effective Q1 route.** For the historical baseline, keep a valid choice at confidence ≥ 0.80 and otherwise route to `continue`. For the default hybrid router, use the [selective fallback replay](quick/local/selective/README.md) with the 0.99 confidence rule. Identify fallback matches separately. Downstream recovery belongs in an end-to-end evaluation.

## Review of the 22 December 2026 S23 baseline

All 32 unique owner messages in the raw-seven experiment fit this rubric with their original preferred labels. Retain them as regression cases. The eight activity requests all concern a single recording. The eight clarification cases lack usable references. The eight Internal requests comprise five general requests and three cross-domain requests. The eight specialist requests each target a different owner.

Only 11 of 13 codes occur. Task Types and Change History are absent. The sole Habit request asks about a flossing streak. No case tests a Habit tick against a similar activity request. These cases cannot establish the production intent distribution or the accuracy of that distinction.
