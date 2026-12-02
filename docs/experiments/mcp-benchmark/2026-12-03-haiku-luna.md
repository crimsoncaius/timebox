# Haiku and Luna on the Timebox MCP

## What counts as success

Each model gets a new Timebox account fixture for each episode. The 50 development scenarios and 32 held-out scenarios each have three wordings. The primary score is the fraction of individual episodes that pass every frozen check. The consistency score counts scenarios that pass **all three** wordings. State is checked against the database. A model can say it completed a task and still fail if it changed the wrong task.

Both subscription hosts used the same Wednesday, December 2, 2026 account date in Asia/Singapore. The tests cover the MCP through Claude Code and Codex. The web connectors' own approval interfaces and billing systems are outside this experiment. Seven optional prose rubrics still await judge calibration.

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
