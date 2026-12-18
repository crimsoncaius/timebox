# Assistant question evaluation

Version 2 runs [24 synthetic conversations](cases.json) on both Internal and
Ambient. Each run starts with a disposable SQLite database and a fixed clock
at 15:00 on December 12, 2026 in Singapore. It uses the production message
route, agent loop, event stream, acknowledgment and transcript reload. No
proposal is confirmed.

## Run from backend/

```sh
uv sync --locked --extra dev --extra eval
.venv/bin/python -m scripts.question_benchmark --output ../artifacts/questions/scripted.json
.venv/bin/python -m scripts.question_benchmark --surface ambient --case Q20
.venv/bin/python -m pytest -q tests/test_question_benchmark.py tests/test_assistant_questions.py
```

**Scripted mode** supplies predetermined model outputs. A pass verifies the
integration and grading path. It says nothing about how often a real model
will ask the right question.

**Live mode costs money.** Set `OPENAI_API_KEY` in the environment and replace
`MODEL_ID` with an OpenAI model that supports streaming tool calls. Start with
one case. Remove the surface and case filters for the full run.

```sh
.venv/bin/python -m scripts.question_benchmark --model MODEL_ID --surface internal --case Q01 --output ../artifacts/questions/live-Q01.json
```

Use `--repeat 2` for two independent runs of each case on each surface
(96 conversations without filters). The default is one run. Add `--workers 4`
to run in four isolated processes. Concurrency can affect provider rate limits.
Each result updates the JSON report atomically. Check `total` before interpreting
a partial report. `by_case` groups pass counts by surface and case. `inconsistent`
lists pairs with both passing and failing runs.

Only live mode sends synthetic conversations and tool results to OpenAI. One
turn can require several model calls. The report includes provider usage when
available. There is no paid judge. SubQ routing, Jev recommendations and
tracing are disabled. Ambient starts on the named specialist and receives an
already transcribed voice request. The suite excludes speech recognition,
client rendering and live routing.

## Coverage

| Cases | Decision under test |
| --- | --- |
| Q01, Q19 | Disambiguate two recorded sessions. Use the selection when one is already selected. |
| Q02–Q04, Q08, Q20 | Collect missing duration, time and date, chain two questions, preserve the displayed day after navigation. |
| Q05–Q07 | Filter eligible tasks, preserve ranking and accept free text across Battle Plan and Chronicle. |
| Q09–Q10 | Cancel or skip a destructive choice without deleting either session. |
| Q11–Q15 | Proceed directly when details, a selected block or saved data already resolve the request. |
| Q16–Q18 | Explain a conflict, clarify recurrence scope and accept a custom answer over a recommendation. |
| Q21–Q22 | Move or rename a saved Wednesday Swimming routine without specifying whether the change applies once or to the series. |
| Q23 | Read the weekday of that routine without asking about edit scope. |
| Q24 | Resolve an unspecified new workout time and retain its duration. |

## Read the report

Each conversation counts once. The runner stops that conversation at its first
failed turn, continues with other cases, and exits nonzero on any failure.
Compare the same case IDs and surfaces across models. Separate
`missed_question` from `unnecessary_question`, then inspect `wrong_kind`,
`wrong_choices`, `lost_context` and `wrong_or_missing_proposal` in the per-turn
results. A question in ordinary prose earns no structured-question credit.

The grader checks each expected choice against a distinct label, required
reads against fresh snapshots, and follow-ups against the original request
and screen. It compares planning commands and tracking proposals with the
[Day fixtures](../../backend/scripts/day_scenarios.py). Each turn's `comparison` records the expected command, actual commands and
differing fields for a single proposal. The grader ignores transport identifiers.
For an unlinked new block, using its Task Type as its name gives the same
display label. Null optional fields on creation count as omitted. For a saved
planned block, the grader compares the resulting local date and interval,
including the duration retained by a move. Edits keep
explicit nulls because they can clear data. Dates, times, links, types and
nonempty notes remain significant. The separate Day benchmark retains its
strict comparison.

The suite checks tasks, blocks, recurring templates, calendar imports and the activity journal for unexpected writes.
The checks use English patterns and a question-mark heuristic. Inspect wording
failures before treating them as model regressions. A passing answer can still
contain misleading prose.

To add a case, choose a stable ID and Day fixture. Put the actual user
utterances in `turns`, the expected answer kind and patterns in `kind`,
`match` and `choices`, and offline examples in `script` and `options`.
A `proposal` references the final expected turn of a Day fixture. Live models
receive only the conversation and normal application context. Keep raw
reports under ignored `artifacts/questions/`.
