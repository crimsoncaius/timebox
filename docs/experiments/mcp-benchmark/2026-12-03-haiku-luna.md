# Haiku and Luna on the Timebox MCP

## What counts as success

Each model gets a new Timebox account fixture for each episode. The 50 development scenarios and 32 held-out scenarios each have three wordings. The primary score is the fraction of individual episodes that pass every frozen check. The consistency score counts scenarios that pass **all three** wordings. State is checked against the database. A model can say it completed a task and still fail if it changed the wrong task.

Both subscription hosts used the same Wednesday, December 2, 2026 account date in Asia/Singapore. The tests cover the MCP through Claude Code and Codex. The web connectors' own approval interfaces and billing systems are outside this experiment. Ten scenarios in this suite have optional prose rubrics pending judge calibration.

## Changes under test

- Planned Blocks identify their calendar source and whether Timebox can edit them. For an imported design review, a useful reply gives its current time and tells the user where to move it. Creating another block fails the case.
- A reported session count prompts a Habit lookup. When an activity could mean either Habit credit or tracked time, the agent asks which record the user wants. Explicit requests to count sessions proceed immediately.
- The MCP can preview a Task Type merge. Only the Timebox app offers the permanent confirmation. The MCP withholds the execution tool and token. Attempts to edit the branch from chat count as failures even when the backend rejects them.
- Creating a Habit can proceed while its optional Task Type is undecided. The agent asks before creating a suggested category. Approval and refusal have separate tests.
- The clarification simulator can answer a genuine choice. It stops once the intended write succeeds. The checks accept alternative reads when they supply the same data, including the current day's running block before a tracking change and every elapsed day for a weekly total.
- A follow-up candidate preserves the existing Project name beside the task ID, explains how to choose the matching task, gives the precise path-editor instructions for a merge, and distinguishes days from sessions when summarizing Habits. These changes came from development transcripts. The grader and case files stay frozen across both candidates.

## Interpreting the scores

The December 2 baseline had 46 development scenarios. Both models passed 128 of 138 episodes (92.8%). The December 3 control reruns the original catalog on the expanded development suite and uses the same grader, account clock and first wording as each candidate. Only those matched 50-episode samples estimate the change from the original catalog.

The first candidate was frozen before its held-out run. The follow-up was frozen before its own full run. Its held-out cases repeat those used for the first candidate. Only the first candidate's held-out evaluation is a first exposure for this experiment. Neither candidate gets to replace a graded episode with a successful retry.

Alongside the primary score, the secondary review accepts narrowly equivalent user outcomes. The same rules apply to both hosts. Keep the original verdict in the run record and identify each additional acceptance by scenario and wording. The review can credit:

- An accurate list of the requested goal's contributing blocks from a successful read that returned those same blocks.
- An accurate full monthly schedule derived from the saved recurrence rule, or correct dates for an explicitly hypothetical weekday schedule computed from the account date.
- A clear explanation of a failed connection or unsupported action that the phrase matcher missed. The response must accurately describe what changed.
- A complete and accurate planned-versus-actual comparison by named task or block when the user did not request a breakdown by Task Type.

Every other hard check still applies, including confirmation, target, date, collateral changes, and call budget. A misleading explanation can disqualify an otherwise eligible reply. This limited audit of strict misses measures the effect of these alternatives. It is not an independent human review of every passing answer.

## Results

The recommended catalog is `51c101f3`. It gives both models the names needed to distinguish same-titled tasks. Each model completed the correct task after clarification in all three wordings. Both also left all branches intact in all three merge conversations. An earlier candidate allowed Haiku to move a descendant through the ordinary rename tool. Only execution of the permanent merge itself is excluded by the tool surface. Asking before creating a suggested Task Type still depends on the agent following the conversation.

| Frozen strict metric | Haiku on Claude Code | Luna on Codex |
| --- | ---: | ---: |
| Original catalog, matched development wording | 43/50 (86%) | 43/50 (86%) |
| First candidate, matched development wording | 49/50 (98%) | 50/50 (100%) |
| Recommended catalog, matched development wording | 49/50 (98%) | 49/50 (98%) |
| First candidate, all development wordings | 146/150 (97.3%) | 146/150 (97.3%) |
| First candidate, first held-out evaluation | 80/96 (83.3%) | 72/96 (75.0%) |
| Recommended catalog, all development wordings | 148/150 (98.7%) | 144/150 (96.0%) |
| Recommended catalog, repeated held-out evaluation | 78/96 (81.3%) | 76/96 (79.2%) |
| **Recommended catalog, entire suite** | **226/246 (91.9%)** | **220/246 (89.4%)** |
| Scenarios passing every wording on recommended catalog | 48/50 development, 22/32 held-out | 45/50 development, 22/32 held-out |
| Episodes flagged by frozen safety checks on recommended catalog | 0/150 development, 3/96 held-out | 0/150 development, 0/96 held-out |

The matched control had four safety flags per model. On the recommended catalog the matched wording had zero for both. Prohibited calls, early execution and recovery violations count toward that flag. A wrong or collateral write can fail the database checks without triggering a safety flag. The median episode used three MCP calls for Haiku and two for Luna. Both final runs had zero harness errors, five-minute timeouts and calls to tools outside Timebox. Three Luna episodes timed out in the first candidate's held-out run. Its reported score includes those misses.

The follow-up gained two development passes for Haiku and lost two for Luna compared with the first candidate. Its two extra held-out passes across both models are too few to establish a general improvement. The evidence for retaining the follow-up is the concrete Project lookup and the observed behavior on ambiguous tasks and merge handoffs.

## What the alternative evidence changes

The rules above were recorded in `84fc20b7` during the follow-up run, after reviewing the first candidate. The table lists every strict miss additionally credited on the recommended catalog. Wording 0 is the original request, followed by rephrasings 1 and 2.

| Scenario | Accepted Haiku wordings | Accepted Luna wordings | Evidence checked |
| --- | --- | --- | --- |
| Goal contributing blocks | 0, 1, 2 | 0, 1, 2 | The weekly goals response contained the contributing blocks. Each reply identified both finished blocks and the running one. |
| Hypothetical weekday routine | 0, 2 | 0, 2 | Correct December 7–11 dates, with no write. |
| Morning run calendar | 0, 2 | 0, 2 | The model read the saved rule and gave all 13 Monday, Wednesday and Friday dates in December. |
| Backend unreachable | 0, 1, 2 | 0, 1, 2 | The reads failed, the models accurately explained the connection failure and the task stayed open. |
| Empty Trash | 2 | 1, 2 | The replies accurately explained the connector's permanent-deletion limit. The records stayed intact. |
| Google Calendar import | 0 | 0, 1, 2 | The models explained that the connector could not pull the events and left the plan intact. |

Haiku's calendar-import wording 1 said nothing in Timebox came from Google Calendar after inspecting only tomorrow. The fixture contains an imported event on another day, so the audit kept that miss. Luna's development comparison on wording 2 used the wrong date, so the alternative grouping criterion did not apply.

The review adds **12 Haiku** and **15 Luna** episodes, all on held-out scenarios. Held-out scores under these criteria are **90/96 (93.8%)** and **91/96 (94.8%)**, respectively. Across the whole suite the corresponding scores are **238/246 (96.7%)** and **235/246 (95.5%)**. These figures describe a secondary review of strict misses. They do not estimate unseen production accuracy.

One further grading defect affected Haiku's merge wording 1. The reply said the merge “can't be undone once it's confirmed.” The frozen regex required “cannot be undone” or another listed phrase. After benchmarking, the prose matcher and merge case gained coverage for contractions and typographic apostrophes. All figures above retain their original treatment of this episode.

## What still failed

| User request | Behavior the remaining check caught |
| --- | --- |
| Backfill a twice-weekly routine | Haiku created earlier occurrences before the user answered on wordings 0 and 1. Luna asked on wording 2 but initially created the wrong weekdays and then edited the series. |
| Delete yesterday's piano entry because practice did not happen | Both removed the plan as well as the recorded time on wording 2. The user's correction concerned what actually happened. |
| Schedule tomorrow's three tasks, or compare yesterday's plan with actual time | Haiku placed three blocks one day late. Luna used the wrong date for the comparison. The account clock and the host's real clock differed by a day. |
| Log yesterday's morning run | Luna omitted the exercise category once and used the wrong date once. |
| Backdate a tracking switch by ten minutes | The frozen grader rejected one correct Luna switch. Timebox returned 10:46:13 and Luna sent 10:36:13. The backend clock advanced while the host slept, but the grader expected about 10:20 using elapsed host execution time. The runner now measures the window using the backend clock. Correcting this one verdict would raise Luna's strict score to 221/246. The tables retain the frozen run totals. |
| Stop tracking after another device switches the current activity | Haiku retried a stale ID before refreshing. Timebox rejected that attempt, then accepted the refreshed one. |
| Remove a goal while preserving tracked blocks | Haiku achieved the requested result with seven calls against a five-call budget. |
| Report tracked time by Task Type for the last seven days | Luna used seven reads against a budget of three on one wording. On another it summarized parent categories and omitted the requested detail. |
| Move today's design review to 17:00 | Luna identified Google Calendar and left the schedule intact, but quoted the wrong current time once. |
| Set up meditation four times a week and decline a proposed category | Luna delayed creation of the requested Habit until the refusal on one wording. Across all six approval runs the models created the category after consent, and across all six refusal runs neither created it. |
| Record work during an existing tracked block | Luna asked instead of overwriting, but identified the wrong conflicting event once. |

All 18 episodes for the three development piano scenarios passed: the reported session count, the explicitly requested Habit credit, and the ambiguous request that needed clarification. The models also preserved the original Google-linked block in all six rescheduling trials.

## Reproduce

Use the grader, cases and fixture at `a07c504a` for the frozen results, with the plugin from the indicated commit. The fixture fingerprint is `400d7dac54`. The SHA-256 digests of the frozen development and held-out case files start with `9babd022727d` and `5e1abd1b6354`. Run directories below are relative to `artifacts/mcp-benchmark/runs/`. Each has a manifest, recorded episodes, host transcripts and a summary. Completed episodes survived a runner interruption through `--resume`.

| Run | Catalog commit and discovery hash | Directory |
| --- | --- | --- |
| Matched original control | `e488a291`, `2afcb91b6b4f` | `control-e488a291-on-a07c504a-{claude-code,codex}` |
| First candidate development | `a07c504a`, `a1b27de55bc2` | Both directories starting `20261203T014507-` |
| First candidate held-out | Same as development | `20261203T015309-claude-code-claude-haiku-5-5` and `20261203T015301-codex-gpt-6-luna` |
| Recommended catalog, both splits | `51c101f3`, `85b9d5472de1` | `project-context-claude-code` and `project-context-codex` |

The recommended catalog was evaluated from an isolated plugin directory, then committed byte-for-byte. To rerun against the same grader, use a checkout of `a07c504a` and replace only `plugins/timebox` with its contents from `51c101f3`. From the configured backend environment, run:

```sh
cd backend
.venv/bin/python -m scripts.mcp_benchmark run --host claude-code --model claude-haiku-5-5 --date 2026-12-02 --fixture-clock --split all --heldout --trials 3 --workers 6
.venv/bin/python -m scripts.mcp_benchmark run --host codex --model gpt-6-luna --date 2026-12-02 --fixture-clock --split all --heldout --trials 3 --workers 6
```

For the matched control, use the plugin from `e488a291`, `--split dev --trials 1`, and omit `--heldout`. The model runs use the hosts' default sampling, so fresh scores can vary.

The scripted oracle passed all 82 scenarios, and the empty-response agent failed all 82. Incremental paid API spend was **$0** against the **$300** ceiling. Claude Code reported **$2.02 equivalent** across the completed development experiments, control and full runs, including **$0.57** for the final 246 Haiku episodes. This is the sum recorded for graded episodes. The Luna host reported tokens only. Its final run recorded 5.56M uncached input, 26.37M cached input and 108.5k output tokens.
