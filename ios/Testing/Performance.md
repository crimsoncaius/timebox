# Offline iPhone planner performance

[PlannerPerformanceTests](../TimeboxTests/PlannerPerformanceTests.swift) measures the local portions of [Q21](../../docs/ios/verification.md#scenario-matrix). Run it alone on an idle iPhone simulator. The account fixture handles admission in memory. The test creates a random storage partition with a new Keychain key and removes that partition when it finishes. It requires no API, network or provider account.

## Run from the repository root

Use the isolated iPhone simulator UUID assigned through T3. Set `SIMULATOR_ID` in the shell and use the TimeboxDev scheme. The compile flag enables the benchmark only for this build.

```sh
set -o pipefail
: "${SIMULATOR_ID:?Set SIMULATOR_ID to the assigned iPhone simulator UUID}"
results="$PWD/artifacts/ios/Performance"
mkdir -p "$results"
run="$results/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir "$run"
git rev-parse HEAD > "$run/revision.txt"
git status --short >> "$run/revision.txt"
xcodebuild -version > "$run/xcode.txt"
xcodebuild -project ios/Timebox.xcodeproj -scheme TimeboxDev \
  -destination "platform=iOS Simulator,id=$SIMULATOR_ID" \
  -derivedDataPath "$results/DerivedData" -resultBundlePath "$run/Planner.xcresult" \
  -parallel-testing-enabled NO -only-testing:TimeboxTests/PlannerPerformanceTests \
  'OTHER_SWIFT_FLAGS=$(inherited) -D TIMEBOX_PLANNER_PERFORMANCE' \
  test 2>&1 | tee "$run/run.log"
sed -n 's/^.*TIMEBOX_PERF \({.*}\)$/\1/p' "$run/run.log" > "$run/samples.jsonl"
cat "$run/samples.jsonl"
```

Check for a passing XCTest and six JSON records. The first records the simulator model, OS, app build, configuration and fixture size. Each remaining record contains the case name, sample count, nearest-rank p50 and p95 in milliseconds and all 50 elapsed times in microseconds. Keep failed runs and record the exact device, host, Xcode version, source changes and other workload when sharing measurements. Retain raw logs and result bundles under the ignored artifacts directory.

## Cases

The fixed `offline-planner-v1` fixture contains 500 Tasks, two Subtasks per Task, ten Projects and five Task Types. It includes open, active and completed Tasks. Day and recurring lists are empty. Every iteration resets the confirmed snapshot and outbox, changes a different Task title, then reopens the same partition with exactly one saved edit. The first iteration is included. Each interval uses a monotonic clock on the main actor. Assertions, fixture construction, scheduler yields and teardown fall outside the intervals.

| Case | Timed work |
| --- | --- |
| `snapshotPersistence` | Encode the full snapshot and an empty journal, seal both values, and commit one SQLite transaction on an open store. |
| `durableSave` | Run the production Task title edit through outbox persistence and publication of the updated planner. The queued sync worker is cancelled before it can run. |
| `projection` | Replay the saved edit over the confirmed snapshot, including Project and Task Type references. |
| `filterSort` | Filter the projection by urgency, importance, Task Type branch, To Do status and Subtask text, then sort by position. |
| `restoreAfterAdmission` | Reopen account storage, retrieve the key, read and decode both encrypted values, and initialize the production planner with its pending edit. |

The test verifies the expected filter order, changed title and surviving operation ID. Compare p95 with the proposed [planner budgets](../../docs/agents/battle-plan-sync.md#latency-budgets-december-19-2026). Durable save and filtering each target under 100 ms. Restore after admission targets under 500 ms. Snapshot persistence and projection are diagnostic timings. Thresholds do not fail this measurement run.

Each restore reopens the store in the same process with potentially warm file caches. Cold app launch, frame delivery, typing, Day gestures, scrolling, memory, server propagation and physical-device measurements require separate Q21 checks.
