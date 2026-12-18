# Timebox benchmarks

Start here to choose a suite. The runners stay beside their runtime dependencies, so existing Python imports, Gradle source sets and historical reports keep working. Commands below run from `backend/` after `uv sync --locked --extra dev` unless a linked guide specifies another directory.

## Agent and Assistant

| Question | Cases and instructions | Runner and costs |
| --- | --- | --- |
| When should Internal and Ambient ask, and do they use the reply correctly? | [Question guide](questions/README.md) · [24 synthetic cases](questions/cases.json) | [question_benchmark](../backend/scripts/question_benchmark.py) replays offline. Explicit `--model` calls paid OpenAI chat. Write reports to `artifacts/questions/`. |
| Where does a request go? Does it need a chat model? | [Routing suite](routing/README.md) · [49 inputs](routing/cases.json) | [routing_benchmark](../backend/scripts/routing_benchmark.py) runs offline by default. `--live` calls SubQ. |
| Can local models decide whether to stay or route? | [Fine-tuning guide and synthetic v1 and v2 cases](routing/finetune/README.md) | [Train](routing/finetune/train.py), [adapt with LoRA](routing/finetune/adapt.py) and [evaluate](routing/finetune/evaluate.py) offline with local weights and a loopback teacher. |
| Does Day execute, ask, review or refuse appropriately and undo the saved change? | [Day outcomes](../docs/experiments/assistant-scenarios.md#day-autonomy) · [cases](../backend/scripts/day_outcomes.py) | `day_ambient --outcomes` runs offline. Adding `--model` can charge for OpenAI chat and SubQ Snap routing and classification. |
| Does Day read the right data, propose the right change and save the right result? | [Day scenarios](../docs/experiments/assistant-scenarios.md#day-ambient-benchmark) · [fixtures](../backend/scripts/day_scenarios.py) | [day_ambient](../backend/scripts/day_ambient.py) supports scripted runs. Live runs can call chat, routing and task type providers. |
| How does the Assistant handle tracking, planning and follow-ups? | [Scenario library and past results](../docs/experiments/assistant-scenarios.md) | [assistant_baseline](../backend/scripts/assistant_baseline.py) uses scripted responses unless a model is specified. |
| How well do decision models choose actions? | [Bounded action selection](../docs/experiments/assistant-scenarios.md#bounded-action-selection) | [assistant_decisions](../backend/scripts/assistant_decisions.py) calls SubQ, Jev or OpenAI. [assistant_hybrid](../backend/scripts/assistant_hybrid.py) replays saved choices offline. |
| Do memory and correction strategies retain the right context? | [Memory, prototype and challenge runs](../docs/experiments/assistant-scenarios.md#continuous-memory-benchmark--december-12-2026) | [assistant_memory](../backend/scripts/assistant_memory.py), [assistant_prototype](../backend/scripts/assistant_prototype.py) and [assistant_challenge](../backend/scripts/assistant_challenge.py) use paid models. |
| Are answers and cards presented correctly? | [Presentation study](../backend/studies/presentation/README.md) · [splits](../backend/studies/presentation/dataset/) · [archived reports](../docs/experiments/assistant-presentation-315/README.md) | [presentation_evaluate](../backend/scripts/presentation_evaluate.py) and [presentation_optimize](../backend/scripts/presentation_optimize.py) support paid experiments. [Dataset tests](../backend/tests/test_presentation_dataset.py) run locally. |

## Voice, integrations and devices

| Suite | Data and instructions | Execution |
| --- | --- | --- |
| Voice recognition and command interpretation | [Recording sheet](../docs/experiments/voice-benchmark.md) · [grader tests](../backend/tests/test_voice_benchmark.py) | [voice_benchmark](../backend/scripts/voice_benchmark.py) scores saved transcripts locally. Upload and interpretation flags send data to paid providers. Keep recordings and transcripts private. |
| MCP agent tasks and tool use | [Harness guide](../docs/specs/mcp-benchmark.md) · [cases and probes](../tests/mcp/benchmark/) · [reports](../docs/experiments/mcp-benchmark/) | [mcp_benchmark](../backend/scripts/mcp_benchmark/) requires isolated Postgres and the benchmark extra. Probe and replay runs avoid paid models. Live hosts and API runs can incur charges. |
| Incremental planner transfer on Android, Chromium and Postgres | [Protocol, replay and measurements](../docs/agents/battle-plan-sync.md#incremental-planner-sync) | Use the existing planner harnesses below with disposable accounts and 500 Tasks, 1,000 Subtasks. Check [title save and first input](../docs/agents/battle-plan-sync.md#title-save-and-first-input). Repeat the [fingerprint and Android save comparison](../docs/agents/battle-plan-sync.md#bounded-edit-history-and-android-saves) and the [selective read and rendering comparison](../docs/agents/battle-plan-sync.md#selective-task-reads-and-large-boards) with [large-board checks](../scripts/verify-planner-large.mjs). No paid services. |
| Web Battle Plan and Day sync | [Measurements and setup](../docs/agents/battle-plan-sync.md#expanded-planner-measurements) | [Chromium harness](../scripts/benchmark-planner-sync.mjs) uses local synthetic Bob, two Dev Vite builds and disposable Postgres. No paid providers. |
| Android Battle Plan and Day startup, gestures, propagation and sync | [Input and large accounts](../docs/agents/battle-plan-sync.md#android-input-and-large-accounts) · [Timing and traffic](../docs/agents/battle-plan-sync.md#android-performance-and-sync-traffic) · [Device workflow](../docs/agents/t3-devices.md) · [reproduction guide](../docs/agents/battle-plan-sync.md#run-the-proof) | [Device tests](../android/app/src/battlePlanBenchmark/java/com/timebox/android/BattlePlanBenchmark.kt) and [second client](../scripts/review-battle-plan.py) use a disposable Dev server and assigned emulator. For [Day startup](../docs/agents/battle-plan-sync.md#measure-day-startup-without-sync), run `bench coldDay` with Alice signed in. No paid providers. |

## Quick checks

```sh
cd backend
.venv/bin/python -m scripts.routing_benchmark
.venv/bin/python -m scripts.question_benchmark --case Q01
.venv/bin/python -m scripts.day_ambient --case DP1
.venv/bin/python -m pytest -q tests/test_routing_benchmark.py tests/test_voice_benchmark.py
```

For an individual trace, launch the [local playground](../backend/README.md#local-agent-playground). A live experiment there can invoke a full model. The routing benchmark stops before chat or tools.

## Adding a suite

Add an entry here with the behavior measured, dataset, runner, setup, offline checks, external calls and report location. Put new synthetic cases and a short guide in `benchmarks/<suite>/`. Keep stable case IDs. Record the model, dataset version, conditions and failed cases with published measurements. Write raw runs to ignored `artifacts/<suite>/` and commit only reviewed, sanitized summaries.
