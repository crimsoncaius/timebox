# Delegate classification of new agent captures to Timebox

## Decision

An authorized MCP write or an applied native Assistant proposal may delegate classification of a newly named Task, Recurring Task Series, standalone Planned Block or Actual Block. This includes a new backfill. A draft, preview, read or failed write grants no authority. The Assistant still requires its normal confirmation or an eligible Review Later authorization. A current write grant and active account are required for hosted MCP.

| Input | Creation | Update |
| --- | --- | --- |
| Omitted | Copy a linked source, otherwise infer from a descriptive name | Keep the saved classification |
| Existing ID | Use the selected category | Apply the requested change |
| Explicit null | Leave unclassified | Clear the classification |

Tasks and series use null. Blocks use the reserved `unspecified` identity. An adopted plan retains its own Task Type. A Task link copies the current classification once, including an unclassified value. Inference never follows that link in either direction. Series propagation uses normal eligibility and override rules. Earlier Blocks stay independent under [ADR 0005](0005-task-type-copied-then-independent.md).

This supersedes the Day Ambient resolution step and narrowly amends the acceptance boundary in [ADR 0033](0033-shared-task-type-recommendations.md). Picker recommendations still require explicit acceptance. Agent omission delegates one best-effort decision after saving. No inferred ID is inserted into a draft or substituted for a reviewed ID. Tracking proposals carry the neutral ID for existing clients and record delegation separately. Confirmation must match the saved proposal. Quick Tracking, direct manual entry, imports, manual taxonomy management and historical reclassification remain outside this decision.

## Execution and limits

The [worker](../../backend/app/services/task_type_inference.py) runs after the outer commit. An in-process queue admits up to 64 outstanding jobs with three workers. Overload, restart, invalid outputs, missing credentials and timeouts can leave a capture unclassified. No periodic retry or historical sweep runs. The provider receives only the name and active category IDs and paths, up to 254, using the configured OpenAI Assistant model and key. The provider only proposes a decision. Timebox validates and applies it. No notes, descriptions, projects or history are included.

The first judgment distinguishes unknown or competing actions from a known activity with a personal reporting choice. Unknown actions remain unclassified. Competing actions can offer two choices immediately without assigning either. With fewer than two saved paths, these choices may include proposed roots. Otherwise both must be existing paths. A usable personal choice is provisional and questions wait for repetition. Skipping suppresses further questions. Remembering a choice requires an explicit answer and affects only future matching names in that planner, ignoring case and whitespace. Renamed or unavailable choices fail closed. To change an existing entry, use its ordinary edit flow.

## Creating a Task Type

Following the [hybrid evaluation](../../benchmarks/task-types/), omission on an eligible capture authorizes Timebox to create one broad, reusable English root if the action is clear and no saved category fits. Prefer the most specific suitable saved path, including the user's synonyms, then a fitting parent. The starter names are suggestions. A new planner starts empty. For example, "Swim 1 km" can create `exercise` and "Lift weights" can reuse it. A family outside the suggestions can also qualify. Never generate children, one-off labels or the reserved `unspecified` category.

Standard decisions require high confidence. A personal reporting choice can also use moderate confidence. Low confidence leaves the capture unclassified. An offered root alone creates nothing. An explicit answer can create the selected root and save a future preference together. Passing null for both the ID and `new_root` skips the question. Explicit taxonomy management still requires separate authorization.

Recheck the proposed path under writer admission to reuse a concurrently created root. Commit creation with the assignment or the selected preference. If the capture became stale or assignment fails, leave no unused root. Neither creation nor a saved preference reclassifies earlier records.

Before applying, recheck the planner, catalog, answer, original identity, name and eligibility under writer admission. A later explicit clear cancels pending work even if already neutral. Never change a plan that has gained linked Actual Blocks. Only the untouched latest tracking operation can be refined. Its replay data, Undo guard, materialized Block and cursor change atomically. The submitted envelope remains intact. Record automatic changes in Change History. A late result can be discarded even for an unrelated tracking command.

## Verification

Run the [capture tests](../../backend/tests/test_agent_inference.py) with the connector and authorization suites. Use a synthetic planner and a mocked provider. Verify a later edit wins, a repeated question can be answered, and replay or Undo preserves the intended tracking timeline.
