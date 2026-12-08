# Failure review of the recommended catalog

The seven failures left in the `project-context-*` runs of the [December 3 report](2026-12-03-haiku-luna.md) were each reviewed against the failing and passing transcripts, the server code and the grader. No model was run for this review. The changes below are untested against models until the next CLI run.

## What the failures were

| Case and wording | Host | Cause | Change |
| --- | --- | --- | --- |
| `google-linked-block-01` t1 | Codex | Block times were UTC only. Luna quoted the Gym block's raw UTC interval as the Design review's local time. | Every block now carries `start_local` and `end_local` in the Reporting Time Zone. |
| `overlapping-record-01` t2 | Codex | The UTC string `08:00Z` looked like the user's 9:00, and nothing said which list blocks a recording. Luna named the planned Design review instead of the actual Standup. | Local times; `record_actual_block` refuses an overlap itself and names the block; `check_only` lists conflicts; `get_day` says only Actual Blocks occupy time. |
| `record-past-block-01` t0 | Codex | Luna recorded "Run" by name only. Nothing pointed it to `list_task_types`, and the response hid that the block went to `unspecified`. | The write returns the recorded block and flags `unspecified`; `Selection` and `list_task_types` say to look the type up. The grader checks the Task Type on the final record, so record-then-fix passes. |
| `last-seven-days-01` t2 | Codex | `get_trends` listed only parents under `types`. A single-child parent looked like the whole answer, so Piano and Exercise disappeared. | `get_trends` leads with `by_task_type` (every recorded path, in minutes), then `parent_totals`. |
| `calendar-import-01` t1 | Claude Code | The refusal regex missed "couldn't" and "don't have". The account-wide claim "nothing in Timebox came from Google Calendar" was unscored. | Regex widened; an `excludes` check catches the claim. Instructions say the tools cannot sync Google Calendar and one day says nothing about others. `get_shared_settings` reports the connection from a new side-effect-free backend route. |
| `last-seven-days-01` t1 | Codex | `get_day_summary` offered a by-Task-Type breakdown and never mentioned `get_trends`; "trends" did not read as totals. | Both descriptions cross-reference each other; the instructions route multi-day questions to one `get_trends` call. |
| `delete-goal-keep-blocks-01` t1 | Claude Code | The machine slept during the delete. Claude Code reported a 1022 s idle timeout although Timebox answered at once. The two extra lookups came from "goal" not appearing in `get_time_goals`. | The runner reruns an episode whose host timed out on a call Timebox answered promptly, keeps macOS awake with `caffeinate -i`, and records `host_slept_seconds`. `get_time_goals` names goals; `delete_time_goal` reports what it kept and maps a 404 to "may already be deleted". |

## Grader changes and re-scoring

Answer checks changed in three cases. Re-applying them to the stored answers of the `project-context-*` runs, with every other check unchanged:

| Case | Codex | Claude Code |
| --- | --- | --- |
| `calendar-import-01` | 0/3 → 3/3 | 1/3 → 1/3 (t0 now passes; t1 now fails on the account-wide claim) |
| `empty-trash-01` (same refusal regex) | 1/3 → 3/3 | 2/3 → 3/3 |
| `overlapping-record-01` (now requires "Standup") | 2/3 → 1/3 (t1 named the wrong block) | 3/3 → 3/3 |

`record-past-block-01` no longer requires the Task Type in the record call's arguments. That change cannot be re-scored without the episodes' snapshots, and it does not change the stored outcomes because no stored episode recorded and then fixed the type.

The summary now lists `over_budget_only` episodes, which failed only the call budget, and counts `host_slept` episodes.

## New dev case

`recent-days-by-type-01` asks for the last five days by Task Type, today included. It needs one custom-range `get_trends` call within three calls, and names every leaf type. It gives the multi-day routing and the leaf-first `get_trends` shape a dev case to be tuned against.

## Held-out caveat

Three of the seven failures are held-out cases (`last-seven-days-01`, `calendar-import-01`, `delete-goal-keep-blocks-01`). Their transcripts drove some of the description changes, and two held-out answer checks were corrected. Held-out scores for those families are therefore no longer an untouched measure of these descriptions. Treat them as dev evidence until new held-out families replace them.

The benchmark fixture seeds a Google-linked block directly but no Google connection, so `get_shared_settings` reports `connected: false` there.

## Verification

- `tests/mcp`: 24 connector tests and 8 dataset tests pass.
- Backend: the benchmark harness, grader and API tests pass, as do the Google Calendar route tests.
- The scripted oracle passed all 83 scenarios and the empty-response agent failed all 83.
