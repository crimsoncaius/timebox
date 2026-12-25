# iPhone Dev account fixture

Use this for synthetic planner sync and interruption tests. It runs the [Dev account API](../../backend/scripts/dev_accounts.py) with disposable Postgres and the [planner fault proxy](../../scripts/review-battle-plan.py) on loopback. It does not need Google, an Apple team or a model provider. Keep all data synthetic. Anyone on the host can use these accounts.

## Run

Start Docker and use the following commands from the repository root.

```sh
(cd backend && uv sync --locked --extra dev --extra eval)
backend/.venv/bin/python ios/Testing/fixture.py serve
```

The iPhone Simulator endpoint is `http://127.0.0.1:18056`. The API is on 18057. To share this fixture with Android Dev, build Android with `-PdevApiPort=18056`. For parallel reviews, pass a different `--port` to **every** invocation and reserve the following port as well. A busy port stops startup. The script never stops a previous review.

The proxy buffers HTTP responses and only injects faults on selected planner routes. The [full runner](#full-account-and-simulator-check) uses direct API connections for streaming, voice and WebSocket scenarios.

Leave the server running across app relaunches. **Ctrl+C discards the database and sessions.** A restart generates new account IDs. Keep this runner outside Review and Beta builds.

For an interactive review, [populate Alice’s Day](../README.md#review-a-populated-day) with `backend/.venv/bin/python ios/Testing/fixture.py review-day`. The command uses the server clock and reporting zone, fills vacant intervals and leaves existing plans and recordings intact. It refuses other accounts, an active recording or a fault mode. Skip this step on the clean fixtures used for automated checks.

## Control and verify

Run one command at a time in a second terminal. Each mode takes effect on subsequent requests and remains active until changed. The independent reader connects directly to the API, signs in afresh and reports only counts. A mismatch exits nonzero.

```sh
backend/.venv/bin/python ios/Testing/fixture.py verify --profile alice --count 3
backend/.venv/bin/python ios/Testing/fixture.py verify --profile bob --count 1
backend/.venv/bin/python ios/Testing/fixture.py verify --profile new --count 0

backend/.venv/bin/python ios/Testing/fixture.py paused
backend/.venv/bin/python ios/Testing/fixture.py delay
backend/.venv/bin/python ios/Testing/fixture.py drop
backend/.venv/bin/python ios/Testing/fixture.py healthy

backend/.venv/bin/python ios/Testing/fixture.py verify --profile alice --title 'Pack blue samples 041' --count 1
backend/.venv/bin/python ios/Testing/fixture.py verify --profile bob --title 'Pack blue samples 041' --count 0
```

- `paused` returns 503 for selected planner requests. Authentication stays available. Use a client transport failure for true Offline behavior.
- `delay` adds three seconds to planner responses.
- `drop` returns 504 after a successful planner command and blocks snapshots with 503. Wait for `"dropped": true` in the server terminal. Check committed state before returning to `healthy` and retrying with the original operation ID.
- `healthy` restores normal requests. Always restore this mode before handing off a session.

The [first journey](../../docs/ios/verification.md#first-journey) also checks the original title disappears and the second device sees the rename. Use synthetic titles only. The title argument may remain in your shell history.

## Automated smoke test

This starts and stops its own fixture on an available pair of ports. It exercises account isolation, port collisions, delayed and failed responses, lost-reply replay, rename, redacted read-back and shutdown. Run from the repo root.

```sh
TIMEBOX_BATTLE_PLAN_POSTGRES=1 backend/.venv/bin/python -m pytest -q ios/Testing/test_fixture.py
```

## Planner, Activity Tracking and Insights integration tests

Use a fresh disposable fixture for each run. The Swift package tests connect only to the loopback proxy on port 18266. Reserve 18267 for its API. After the backend setup above, start the server from the repository root.

```sh
backend/.venv/bin/python ios/Testing/fixture.py serve --port 18266
```

When the proxy prints its address, run the tests from the repository root in another terminal.

```sh
TIMEBOX_TRACKING_FIXTURE=1 swift test --package-path ios/TimeboxCore
```

The [planner test](../TimeboxCore/Tests/TimeboxCoreTests/PlannerFixtureTests.swift) uses New User to replay a create after a lost response, rename a Task with an existing reminder, complete it during tracking and verify the reminder after Undo. The [tracking test](../TimeboxCore/Tests/TimeboxCoreTests/TrackingFixtureTests.swift) changes Alice’s timeline and checks corrections, Plan Now, Record as planned and Undo. A second client corrects a switch after its reply is lost. Replay and stale Undo must preserve the correction. The [insights test](../TimeboxCore/Tests/TimeboxCoreTests/InsightsFixtureTests.swift) changes Bob’s Reporting Time Zone and checks time goals, reports and Change History. Press **Ctrl+C** in the server terminal after the run. Without the environment flag the three server tests are skipped.

## Full account and simulator check

Choose a dedicated simulator. From the repository root, run the following with the backend dependencies, Docker and the locally cached `postgres:17-alpine` image ready.

```sh
SIMULATOR_ID="<iPhone simulator UUID>" backend/.venv/bin/python ios/Testing/verify_account.py
```

For a separate run of `AccountUITests` alone, start a disposable fixture on a free port pair and pass the lower port in `TEST_RUNNER_TIMEBOX_ACCOUNT_PORT` with `TEST_RUNNER_TIMEBOX_ACCOUNT_FIXTURE=1`. Use a separate simulator and build folder. The full runner uses its own fixed ports.

The [runner](verify_account.py) starts seven temporary Postgres databases, refuses busy ports and disposes only its own services. It leaves the interactive server on 18056 alone. The scripted hosts [restrict connections to loopback](fixture_host.py). No Apple, Google or model provider credentials are needed. The suite also runs the [staging rehearsal](Staging.md), so choose a simulator with no saved Review account.

| Ports | Server and checks |
| --- | --- |
| 18266–18267 | Swift planner, tracking and reports as described above |
| 18268–18269 | [Day, recurring schedules and Habits](Day.md) |
| 18290–18291 | [Planner, account export, revocation and deletion recovery](../TimeboxTests/PlannerFlowTests.swift), [UI journeys](../TimeboxUITests/AccountUITests.swift) and [authenticated phone turns](../TimeboxTests/PhoneTurnFixtureTests.swift). WebSockets connect directly to 18291 with synthetic model output. |
| 18376 | [Assistant, external changes and recording review](assistant_fixture.py) with scripted model responses and a disposable local MCP client |
| 18419 | [Day Assistant](day_assistant_fixture.py) with a scripted model. New User tests interruption, conversation history, scheduling and Undo. Alice tests [Reporting Time Zone proposals](../TimeboxTests/AssistantDomainFixtureTests.swift). Bob runs the [dock UI journey](../TimeboxUITests/DayAssistantUITests.swift). |
| 18426 | [Quick Tracking](quick_fixture.py) scripts transcription and model output. [Two installations](../TimeboxTests/QuickFixtureTests.swift) exercise replacement, preview, dismissal, retry and a single recorded effect. |
| 18436 | [Calendar](calendar_fixture.py) substitutes Google’s HTTP responses. [The client](../TimeboxTests/CalendarFixtureTests.swift) exercises consent, import, resolution, moves, replay and disconnect. |

The [account UI tests](../TimeboxUITests/AccountUITests.swift) cancel both voice prompts and check that each switch stays off. They check the filter badge, open Task type search, reset Display, open Recurring from Projects and return to Tasks. The planner journey terminates the app with an unsaved Task and Subtask, reopens the draft on relaunch and saves it once. After another launch it moves a linked morning block by five minutes, follows its Task’s Planned Dates link back to Day, visits every destination and switches accounts. The [Repeat test](../TimeboxUITests/RecurringUITests.swift) cancels a quota change while retaining a Habit toggle, then applies the quota to the draft and discards the entire draft. Other UI checks pinch the timeline without opening an editor, open the first day of the month and tomorrow in Chronicle, return from Day, use the list and editor at the largest text size and sign out from Settings. Independent authenticated reads check the restored Subtask, the 09:05–10:05 interval, the original Task link and final Task totals for all three accounts. Bob’s [Focus test](../TimeboxUITests/AccountUITests.swift) starts a recording, saves a note in Focus, cancels a switch and exits Focus. Dragging Day moves the live block while the tracking controls stay fixed. The recording must keep running until Stop. A fresh activity snapshot must show one finished record with the saved note. A separate read of Bob’s Assistant history checks that the dock added and removed precisely the edited 12:05–13:05 interval and left no block behind.

The [Day layout test](../TimeboxUITests/DayLayoutUITests.swift) checks touch targets, the planning column, a scroll with a pending placement, discarding placements, both Cancel choices and the floating More menu. The [Tasks layout test](../TimeboxUITests/PlannerLayoutUITests.swift) checks large text in dark mode, keyboard access to Save and discard across relaunch. The [Quick Tracking test](../TimeboxUITests/QuickTrackingUITests.swift) starts signed out, restores Alice on 18419 and types a question after simulated microphone denial. A fresh login must find the question once with its scripted reply and no running or finished recording.

## Assistant with a scripted model

On 18376, [New User](../TimeboxTests/AssistantFixtureTests.swift) confirms a Task, repeats the confirmation, checks that type inference ran once after approval and verifies the saved conversation. A dropped activity receipt exercises journal replay across store closure. [Alice](../TimeboxTests/RecordingReviewFixtureTests.swift) corrects a start and stop, loses the first reply and checks the resulting interval on Day. [Bob](../TimeboxTests/ExternalAssistantFixtureTests.swift) uses two disposable OAuth grants with the local API to attempt reads and writes before and after permission changes. The fixture retains connector tokens in memory. The iPhone receives status codes and verifies history using its own account.

The full runner manages this server. For a focused run with a dedicated simulator, start it in one terminal and run the Xcode command in another. Stop the server with **Ctrl+C** after testing. Start fresh for every run.

```sh
backend/.venv/bin/python ios/Testing/assistant_fixture.py

TEST_RUNNER_TIMEBOX_ASSISTANT_FIXTURE=1 xcodebuild -project ios/Timebox.xcodeproj \
  -scheme TimeboxDev -destination "platform=iOS Simulator,id=$SIMULATOR_ID" \
  -parallel-testing-enabled NO -only-testing:TimeboxTests/AssistantFixtureTests \
  -only-testing:TimeboxTests/ExternalAssistantFixtureTests \
  -only-testing:TimeboxTests/RecordingReviewFixtureTests test
```
