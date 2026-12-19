# Task Type inference

Run from backend/ with uv sync --locked --extra dev --extra eval. No database, account or production writes are involved. This experiment leaves ADR 0033 unchanged.

```sh
uv run --locked python -m scripts.task_type_benchmark
uv run --locked --extra dev --extra eval python -m pytest -q tests/test_task_type_benchmark.py
```

The offline baseline uses only the production lexical matcher. It cannot seed a planner. Tests also replay reference decisions and mock the provider. Neither measures live model quality.

## Selective clarification

Use `--hybrid` in place of `--compare` in all four commands below to include a fourth architecture. With `--controls FOLDER` the hybrid run reuses the three matching protocol 10 controls and makes paid calls for the hybrid alone. The offline scorer expects all four architectures for every condition if any hybrid history is present.

The hybrid uses the joint classifier unchanged. A separate request sees only the title and available paths. It can flag competing interpretations for immediate clarification, defer a reporting preference until a second occurrence when there is a usable first guess, or leave insufficient information unclassified. Clear titles keep the joint decision. The detector cache is scoped to a planner history, exact title and path list. The ordinary classifier has its own cache including corrections. A stored answer or explicit correction takes precedence over either request. Usage includes both requests on cache misses. A new joint prediction can differ from the control even when the ambiguity check accepts it.

The current hybrid gate, `activity-and-reporting-paths`, records two judgments in one independent request. Activity can be known, unknown or competing. Reporting can be standard or personal. Competing actions take priority and prompt immediately. Unknown activities stay unclassified. A known activity with a personal reporting choice keeps a valid provisional assignment on first occurrence and after a skipped question. The question describes the alternatives. With at least two existing paths, the model must choose from those paths or leave the options blank. This limits clarification when the desired category is missing. With fewer paths the model can propose broad roots. The comparison separates questions about competing activities from questions about reporting preferences. The earlier `independent` gate used a single judgment. Score these generations separately with the same controls.

Protocol 10 runs joint classification, separate decision and naming, and a joint classifier that can ask for clarification. All three use protocol 9 review memory. Run from backend/ with OPENAI_API_KEY. The first four commands make paid calls. Replace the four folder placeholders with their printed output directories for offline scoring.

```sh
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --compare
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --compare --expanded
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --compare --first-tasks
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --compare --clarification
uv run --locked python -m scripts.task_type_compare ORIGINAL EXPANDED FIRST_TASKS CLARIFICATION --output ../artifacts/task-types/comparison.json
```

To retest only selective clarification, append --controls FOLDER to the matching live command. The new results.json includes both reused controls with their original usage counts. Reuse only when the datasets and control code are unchanged.

The model assesses intent before assigning a category. A moderate decision counts as provisional. Unknown intent stays unclassified. Low confidence requires a question and two distinct valid paths. A usable first guess defers the question until recurrence. Without a usable guess the agent can ask immediately. A skipped question leaves the task unclassified and suppresses another question for the same title. Simulated replies arrive before the next capture. Explicit corrections take priority over stored exact-title preferences within that planner history.

The preference suite gives two planners identical titles and different choices. A simulated user selects their exact preferred path only if offered. Tennis tests skipping and Football tests a one-time answer. The other suites have scripted responses only for dinners with friends. The simulator does not assess wording quality, response delays or real user willingness to answer.

Compare the preference suite separately from standard histories. Automatic accuracy includes correct abstentions and excludes questions and remembered replies. Assignment precision considers only automatic nonempty assignments. Capture and final accuracy use the reviewed rubric across all unlocked records. Questions per 100 include unanswered prompts. Unnecessary questions are those outside the scripted ambiguity set. Answer accuracy and remembered-choice accuracy are conditional on a successful selection. Inspect coverage, skips and repeat questions alongside those rates. A null percentage means no eligible records.

## Failure audit

Run from backend/. The first four commands use paid OpenAI calls. Run the first command again with --expanded and --first-tasks for the other suites. Omit --generalize and use --revised to isolate the capture and grouping changes. Substitute paths to completed folders and probe files. The last command runs offline.

```sh
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --generalize
uv run --locked python -m scripts.task_type_clustering --model gpt-6-luna --probes --families --check
uv run --locked python -m scripts.task_type_clustering --model gpt-6-luna --probes --direct
uv run --locked python -m scripts.task_type_evolution_grade --judge gpt-6-luna --output grades.json ORIGINAL REVISED
uv run --locked python -m scripts.task_type_audit --rubric grades.json --output audit.json ORIGINAL REVISED PROBES.json
```

Protocol 7 identifies the action before assigning a category, reuses unambiguous personal synonyms and caches valid repeated answers within one history while paths and corrections are unchanged. Family grouping requests another decision for invalid or fully collapsed groups. Protocol 8 adds a check that a proposed child name would still fit a different example of the activity. Direct representative IDs are a separate probe experiment.

The audit retains the original strict score alongside reviewed wording variants and the saved semantic judge's opinion. The reviewed score requires a suitable root, the requested depth and a valid abstention when the task is unclear. An equivalent word at the wrong depth still fails. The fixture's explicit vocabulary takes precedence over judge disagreements. Apply the same rules to all versions. Changes based on observed examples require new independent validation.

Each issue identifies a record and phase. Review attribution uses the tasks moved into a proposed child. A later selection of the same name can inherit an earlier mistake. Attribution is diagnostic and cannot prove intent. History issues flag extra roots, missed or premature subdivision and changes to locked records. Probe issues list offending pairs. These overlap with record errors and must not be added to the error rate. Records recur across weeks and catalog variants.

Protocol 9 is available with --remember. If capture selects the parent again after review, reuse a unique child previously assigned to that exact task under that parent. Explicit corrections take precedence. The audit's memory_replay field estimates changes to individual captures using only earlier completed reviews. It keeps all subsequent model responses and assignments fixed, so it cannot measure downstream changes.

### December 2026 audit

One GPT-6 Luna run per condition across five catalogs and two architectures. Each row includes 1,730 automated records, excluding locked choices. The last row combines new history runs with the prior 200 first-task cases because they have no subdivision. The judge was extended only for missing keys. Reviewed wording rules were applied uniformly after inspecting these traces.

| Version | Strict capture | Reviewed capture | Strict final | Reviewed final |
| --- | ---: | ---: | ---: | ---: |
| Original family replay | 1419 | 1501 | 1330 | 1456 |
| First revision | 1532 | 1579 | 1436 | 1515 |
| Action first | 1556 | 1610 | 1472 | 1562 |
| Generalized children | 1637 | 1664 | 1641 | 1672 |

Among 89 strict final misses in the last row, 31 were accepted wording variants and 58 remained capture failures. Both architectures finished at 836/865. Prior review memory fixed 20 individual captures in offline replay. Grouping remained unreliable on the separate probes. Selective review missed nine links and falsely merged two pairs, while direct IDs missed fifteen and falsely merged none. No independent validation set was used after tuning. The original replay billed only changed inputs, so its token totals cannot be compared directly with full runs.

## Semantic clustering

Run from backend/ using the same OPENAI_API_KEY and model as protocol 2. Substitute the two baseline folders from the catalog run. These commands incur charges for group assignments, new review and capture inputs, sixteen optional probes per run and new grading keys.

```sh
uv run --locked python -m scripts.task_type_clustering --model gpt-6-luna --probes EXPANDED ORIGINAL
uv run --locked python -m scripts.task_type_clustering --model gpt-6-luna --families --probes EXPANDED ORIGINAL
uv run --locked python -m scripts.task_type_evolution_grade --rubric ../artifacts/task-types/controlled-grades.json --judge gpt-6-luna --output ../artifacts/task-types/clustered-grades.json EXPANDED ORIGINAL EXPANDED_CLUSTERED ORIGINAL_CLUSTERED
uv run --locked --extra dev --extra eval python -m pytest -q tests/test_task_type_clustering.py tests/test_task_type_evolution.py tests/test_task_type_benchmark.py
```

Protocol 3 verifies each original trace before replaying it. Each review considers distinct titles from unlocked, classified records at one path. Skip clustering if two eligible groups are mathematically impossible given the total sessions, minutes, distinct weeks or title count. The model maps each title to its earliest equivalent. Invalid mappings fall back to the original buckets. Recompute distinct weeks and total duration per cluster, using the earliest title as the representative for review. Only review can create children. No production writes occur.

Capture reuses a saved answer at the same step if the task, paths and corrections match. Review reuses identical recorded evidence. New inputs get fresh decisions. Keep the catalog, prompts and original dataset unchanged for paired runs. Token and call counts cover only new calls. Use the frozen grading rubric without --judge to replay offline. Single-task probes without review are unaffected.

### Activity families

The optional --families mode (protocol 5) asks for an action and the next useful reporting family under the current parent. It groups by normalized family name. A single action assigned to multiple families invalidates the partition and preserves exact buckets. If two exact buckets already qualify, the reviewer receives the original evidence directly. This safeguard also defers pooling other low-volume variants under that parent. The probes measure the partition itself without this safeguard.

On December 19, 2026, GPT-6 Luna grouped 42 of 49 positive pairs across the two probe sets versus 19 for a fresh protocol 3 run. It falsely merged six of 112 negative pairs versus zero. Ten of sixteen complete partitions matched versus five. The original eight cases alone had 13/19 positive pairs recovered with both methods. The gain came from the additional cases. The family run combined violin and piano under Music Practice and inferred swimming from Pool. An inconsistent reading partition fell back to singletons. See probes-20261218T162541984414Z.json and probes-20261218T162406052431Z.json. These are small exploratory comparisons. The prompt was adjusted after inspecting preliminary errors.

Before the safeguard, family clustering reduced correct final groupings on the original histories from 33/40 to 31/40. With the safeguard the results matched protocol 3 at 33/40 original and 16/60 expanded, including all ten changing-distance histories. The guarded comparison reused 1,490 captures and made 82 new calls. See expanded-clustered-20261218T162820394638Z, evolution-clustered-20261218T162852134199Z and family-grades.json. Protocol 3 remains the default.

### Paired results, December 19, 2026

Using GPT-6 Luna for both architectures across five catalog conditions, the changing-distance history split at week eight in 10/10 runs versus 0/10 originally. All 120 final records in those histories matched their target. Correct final groupings rose from 6 to 16 out of 60 expanded histories and stayed at 33/40 for the original histories. This gain is confined to one repeated scenario. The paired runner reused 1,490 of 1,530 captures and made 137 new calls, including 87 cluster decisions.

The eight separate grouping probes placed 12/19 expected pairs together with no false merges among 66 negative pairs. Three entire partitions matched. Inspect methods, software, food, purpose and reading for missed links. These are judgment calls about useful granularity. Local reports are expanded-clustered-20261218T161820053113Z, evolution-clustered-20261218T161904371923Z, clustered-grades.json and probes-20261218T162019551878Z.json under artifacts/task-types/.

## Seed catalog comparison

Protocol 2 keeps the original histories and fixed name rubric. All conditions use the same broad-category instructions and examples. A duplicate create now resolves to the normalized existing path, including an existing child. The trace preserves the attempted action. This is an in-memory evaluation policy. It does not change production writes.

| Condition | Available suggestions | Active definitions |
| --- | --- | --- |
| empty | None | None |
| names | Seed names | None |
| unused | Full entries | Removed on activation, as in protocol 1 |
| masked | Names plus placeholder words | Masked |
| defined | Full entries | Retained for exact active roots |

Masked entries preserve field structure and word counts. Token counts may differ. All conditions keep initial paths. Suggested seeds become ordinary roots only when selected. The simulator supports exact-name suppression but does not track persistent seed identity through renames.

From backend/, run the first two commands offline. The remaining commands incur OpenAI charges using OPENAI_API_KEY. Each live command runs both architectures once per condition. Add --repeat N to repeat independently. The original, expanded and first-task suites use 770, 760 and 200 capture calls per repetition respectively, plus naming and eligible review calls.

```sh
uv run --locked --extra dev --extra eval python -m pytest -q tests/test_task_type_evolution.py tests/test_task_type_benchmark.py
uv run --locked python -m scripts.task_type_evolution --expanded --catalog all
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --expanded
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --catalog all --first-tasks
```

The expanded histories cover engineering, multilingual capture, ambiguous and overlapping activities, personal vocabulary with explicit corrections, varying distances and mixed daily tasks. Expected labels are hypotheses. The changing workout titles deliberately challenge exact-text grouping. No clustering is provided by the fixture. Keep the three suites separate. Each saves results.json and summary.json in the printed directory.

### Blind grading

Substitute the three run directories below. The first command uses one paid call per batch of up to 16 distinct nontrivial comparisons. The second reuses frozen decisions offline.

```sh
uv run --locked python -m scripts.task_type_evolution_grade --judge gpt-6-luna --output ../artifacts/task-types/grades.json ORIGINAL EXPANDED FIRST
uv run --locked python -m scripts.task_type_evolution_grade --rubric ../artifacts/task-types/grades.json --output ../artifacts/task-types/replay.json ORIGINAL EXPANDED FIRST
```

The judge sees task, reference and proposal only. Exact matches and missing labels are deterministic. Identical comparisons share a verdict across conditions. Semantic credit includes appropriate broader and narrower categories. Equivalent requires matching scope. Strict capture uses the older path rubric. Scores exclude locked events. Final scoring uses the intended child even when a split failed. See grades for individual decisions, scores for catalog, architecture and history breakdowns. The same model grades and predicts. Inspect ambiguous verdicts before using results to make product decisions.

### Protocol 2 comparison, December 19, 2026

GPT-6 Luna with reasoning effort none, one run per architecture per condition. Each cell gives captures with appropriate activity meaning followed by those also matching the intended scope. The architecture results are pooled. The model judged 218 unique combinations including deterministic matches and missing paths. Same-scope wording alone cannot verify hierarchy, so check final_grouping_ok separately.

| Condition | Original /154 | Expanded /152 | First tasks /40 | Expanded capture and review tokens |
| --- | --- | --- | --- | ---: |
| Empty | 154 / 128 | 132 / 83 | 36 / 21 | 67,781 |
| Names | 154 / 138 | 140 / 112 | 39 / 34 | 79,651 |
| Unused | 154 / 154 | 143 / 112 | 39 / 35 | 163,521 |
| Masked | 153 / 153 | 137 / 109 | 40 / 36 | 172,126 |
| Defined | 154 / 154 | 143 / 110 | 39 / 35 | 180,075 |

All ten paraphrase runs kept Exercise flat because the activity text varied. The defined condition grouped all eight original histories correctly and two of twelve expanded histories. The original names condition reused 17 duplicate creates. The experiment did not isolate a benefit from retaining active definitions. First tasks include no active categories, so unused and defined are identical inputs there. The small differences between them illustrate model variability. Inspect boundary cases such as cycling to work and eating with friends before interpreting a single reference as user intent.

Local artifacts under artifacts/task-types/ are evolution-20261218T160250420587Z, expanded-20261218T160334581755Z, first-tasks-20261218T160353180548Z and controlled-grades.json. All 300 traces replayed exactly, and frozen grading reproduced identical output.

### Previous catalog comparison, December 2026

GPT-6 Luna with reasoning effort none, both architectures, three repetitions of four histories each. Each catalog had 462 automated captures and 12 locked records. The separate probes ran once per architecture. Local reports are in evolution-20261217T165443607289Z and first-tasks-20261217T165621945557Z. Use results.json for individual misses and summary.json for totals.

| Catalog | First tasks | Cold sport grouped | Final grouping | Correct final records | Completed history tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Empty | 26/40 | 1/6 | 18/24 | 323/474 | 182,710 |
| Names | 39/40 | 0/6 | 7/24 | 297/474 | 238,460 |
| Defined | 40/40 | 6/6 | 23/24 | 423/474 | 511,360 |

The strict validator rejected duplicate creation of Exercise 7, 46 and 1 times respectively. For instance, names-1-split-cold-sport lost seven assignments. A single missed record can fail an entire grouping. Grouping ignores child wording, while record scores require accepted labels. Token counts exclude discarded attempts. The initial runner retried an interrupted history, and a first-task setup error required restarting the probe. The runner now retries individual transient requests. These results cover synthetic cases and do not establish performance with other catalogs or models.

## Taxonomy evolution

Run from backend/. The first two commands use no provider. The last command uses OPENAI_API_KEY and pays for both architectures, with 462 capture calls across three repetitions plus naming and review calls.

```sh
uv run --locked python -m scripts.task_type_evolution
uv run --locked --extra dev --extra eval python -m pytest -q tests/test_task_type_evolution.py tests/test_task_type_benchmark.py
uv run --locked python -m scripts.task_type_evolution --model gpt-6-luna --repeat 3
```

Each series in evolution.json produces one record per active week. Cold sport starts empty. Seeded sport starts with Exercise, follows the same routine and includes two explicit choices. Single sport tests incidental variation and an isolated swim. Reading changes the wording after subdivision. Reviews run at the end of weeks 4, 8 and 12. The expected first splits are week 8 for mixed exercise and week 4 for reading. The single-sport history should stay flat.

Capture sees only the current task, actual paths and corrections. The simulator groups unlocked classified records by current path and trimmed, case-insensitive activity name. It counts distinct weeks, sessions and minutes across all elapsed weeks. When two groups qualify under one parent, the review model proposes children. A valid split moves historical records in memory. Later capture sees those children. No cross-root consolidation or automatic repair of unclassified records occurs. Locks bypass capture and review. This tests a simulated policy without database writes.

Inspect summary.json and results.json in the timestamped evolution directory. Each history also has its own trace. Timing compares first split weeks, including no split. Historical accuracy measures existing records at the expected review. Future accuracy measures later captures before subsequent repairs. Final accuracy includes locked records. Name-sensitive metrics use the frozen root rubric and refinement child labels. Grouping checks require the right root and a one-to-one mapping of child groups, allowing different child wording. They cannot detect swapped child names. Compare both measures.

### Evolution results, December 2026

GPT-6 Luna with reasoning effort none ran version 1 three times per architecture. In joint mode 8/12 histories ended with the expected grouping and 147/237 records passed the name rubric. Split mode scored 10/12 and 149/237. Both respected all locks. Five cold-sport runs created separate roots for running and swimming, preventing review together. All seeded-sport and single-sport histories grouped correctly. In joint reading repetition 2, records 9-2 and 10-2 stayed at Reading after the wording changed. Different child names also failed the fixed rubric despite correct grouping. See local evolution-20261217T164923835072Z/summary.json and results.json. Repetitions share fixtures and the seeded sport history also has locks, so these comparisons do not isolate the effect of seeding.

## Compare models

Set OPENAI_API_KEY and substitute model IDs supporting structured outputs. Both commands below send synthetic data to OpenAI and incur charges. Start with the 12 decisions in cold.

```sh
uv run --locked python -m scripts.task_type_benchmark --history cold --model MODEL_ID
uv run --locked python -m scripts.task_type_benchmark --history cold --model MODEL_ID --namer NAMING_MODEL_ID
```

Omit --history for 89 decisions. Joint mode uses one call per decision. Split mode adds one call per create, up to 178 calls in total. Use the same model for both stages to isolate the effect of splitting. Repeat runs to check variability. A provider HTTP failure stops the run. Refusals and malformed decisions count as invalid and leave the taxonomy unchanged.

## Broad capture and periodic review (version 3)

Immediate classification uses the same 89 steps. Reuse the most specific suitable existing category, including an existing child. If none fits, create a broad root. Creating a child is invalid even if its parent exists. A narrow root like Running still fails the Exercise target. Check attempted_children, unnecessary_creates and wrong_new_names separately. Use rubric-v2.json for comparisons to version 2.

Run the independent periodic review from backend/.

```sh
uv run --locked python -m scripts.task_type_refinement
uv run --locked python -m scripts.task_type_refinement --model gpt-6-luna --repeat 3
```

The first command always keeps the parent offline. With the current fixtures, the second sends 21 paid requests to OpenAI with OPENAI_API_KEY. Reports go to artifacts/task-types/refinement-*.json. Each of the 12 snapshots in refinement.json supplies one parent and recorded session groups. Each group has an activity, number of active weeks, sessions per week, minutes per session and an explicit-choice lock. Only unlocked groups with at least three active weeks, four total sessions and 120 total minutes qualify. All three limits are inclusive and experimental. Sessions equal active weeks times sessions per week. These checks assume the fixture has already grouped related records. With fewer than two qualifying groups, the parent stays intact without a call. Otherwise the model sees just the qualifying groups and parent, without targets. Excluded groups stay at the parent. It returns a child name per group or an empty string to retain the parent.

The fixtures assume meaningful splits require multiple recurring activities with substantial time across weeks. They test early versus sustained variety, concentrated volume, short bursts, exceptions, incidental differences, tiny totals, deeper splits and protected records. These are product hypotheses without a fixed deployment threshold. Snapshots are independent of the capture runs and of each other. This tests proposed historical assignments only. It does not write records, schedule reviews or test an end-to-end migration.

- decision_correct requires keeping the parent or proposing at least two valid children as expected.
- partition_correct adds correct grouping and retention regardless of child spelling.
- correct also requires matching the accepted names in the fixture. Check locked_moves separately. A locked move fails the full proposal.
- correct_minutes weights individual label matches by recorded time. It can give partial credit even when the whole proposal fails.

### Periodic review version 2 results

Across three repetitions, GPT-6 Luna reviewed seven of twelve snapshots each time. The rules skipped early, uniform, outlier, burst and tiny. All expected splits reached the model. The model kept incidental differences together. Split decisions improved from 27/36 to 36/36, group assignments from 26/36 to 36/36 and full proposals from 26/36 to 29/36. Naming misses occurred in engineering, advanced and reading. The name list stayed fixed. See local reports refinement-20261217T163548698649Z.json and refinement-20261217T164027572538Z.json under artifacts/task-types/.

The new prompt delegates only semantic distinctions to the model. The previous run already kept every skipped case intact. The rules alone therefore save calls without correcting those earlier misses. This comparison measures the combined change to filtering and instructions. Repeated synthetic snapshots do not establish how the thresholds generalize.

### December 2026 comparison (original periodic review)

GPT-6 Luna with reasoning effort none, three runs on identical histories and the frozen reviewed aliases. Joint capture scored 63, 67 and 66 of 89. Split capture scored 68, 67 and 67. Neither attempted a child path. Both still created narrow roots in cold starts. See cold-1 and drift-3 for running and dinner examples. Local capture-v3.json includes failed IDs and version 2 replay.

Periodic review kept all 18 negative cases intact. In 18 positive cases it made nine valid splits and eight fully correct proposals. It missed duo and advanced three times each. No locked assignments moved. The offline keep baseline scores six of twelve per repetition. Repetitions reuse the same cases.

## Repetitions and semantic grading

Version 2 keeps the version 1 dataset and strict scores. It explicitly requests creation on the first clear example and gives the naming step its own instructions and a nonblank string constraint. GPT-6 Luna uses reasoning effort `none`.

```sh
uv run --locked python -m scripts.task_type_benchmark --model gpt-6-luna --repeat 3
uv run --locked python -m scripts.task_type_benchmark --model gpt-6-luna --namer gpt-6-luna --repeat 3
```

Each repetition starts fresh and writes its own file. These commands make 534 decision calls plus one naming call per split creation. Pass all report paths together, including earlier baselines. Replace the example filenames with the saved paths.

```sh
uv run --locked python -m scripts.task_type_grade --judge gpt-6-luna --output ../artifacts/task-types/comparison.json joint.json split.json
uv run --locked python -m scripts.task_type_grade --rubric ../artifacts/task-types/comparison.json --output ../artifacts/task-types/replay.json joint.json split.json
```

The judge makes one paid call if there are unfamiliar valid creations. It sees unique names and the dataset's alias groups, without tasks, model identities or scores. It can extend those groups with equivalent names. Exact seeded paths outside these groups remain fixed. Review the saved aliases before drawing conclusions. A judge can misinterpret granularity. Replaying a saved rubric is offline and freezes the accepted names. Replay recomputes expected actions from the actual paths at each step. It never changes predictions. Compare only matching scenarios and report both strict and semantic scores.

## Histories and scoring

Each history starts fresh. Cold and student start empty. Runner uses the same activities as cold with more specific existing paths. Context tests competing paths, topic versus activity, multilingual input and instructions embedded in task names. Correction injects two unscored user choices, including a request to leave an activity unclassified. Drift repeats four activity families over 48 decisions with varying names.

The model sees the current task, paths and exact-name corrections. It never sees target labels. Each valid create adds one path, even when wrong. The expected action depends on the paths actually present before that step. A question mark means abstain. Otherwise reuse any accepted path if present, or create one. Version 3 only creates roots at capture. It can reuse existing children. Replay of version 1 and 2 still permits one new child under an existing parent.

Read the timestamped JSON under repository-root artifacts/task-types/. Compare these measures together.

- decision_correct counts action matches. correct also requires an accepted normalized path. Inspect failed IDs and raw answers for reasonable names missing from the finite alias list. Version changes to the rubric and rescore both candidates consistently.
- confusion distinguishes missed creates, unnecessary creates and incorrect assignments on ambiguous tasks. Inspect final paths for growth and specificity.
- pairs compares eligible task pairs within each history independently of category spelling. Together counts same-target pairs assigned the same path. Separated_or_missing counts same-target pairs split or left unassigned. Merged counts different targets assigned the same path. Drift dominates the pooled counts, so compare individual histories too.

These are synthetic product hypotheses. They cannot establish whether a real user values a category or whether correcting it improves their Trends or Time Goals.

## Previous comparison (version 2)

Use `--rubric ../benchmarks/task-types/rubric-v2.json` from backend/ to reproduce the reviewed scores offline. The two additions to the original aliases are Household for chores and Meal Eating for meals. Keep Running distinct from Exercise, Code Review distinct from Development and Home Dining distinct from Meals. The automated judge sometimes accepted these narrower terms, so review its proposed matches before using them as a benchmark.

GPT-6 Luna with reasoning effort none scored 46, 56 and 67 out of 89 in joint mode and 60, 64 and 52 in split mode. The original single runs rescored at 52 and 38. Strict scores for the revised runs were 46, 56, 65 and 60, 64, 52 respectively. The local reviewed.json report in artifacts/task-types/ includes all failed case IDs and decisions. For example, drift-3 exposed confusion between eating dinner and preparing it. These are repeated runs on the same histories. The measured difference cannot establish a reliable winner.


