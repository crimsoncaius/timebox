# Working on Timebox

Timebox has a React web app, native Android (Kotlin/Compose) and iOS (Swift/SwiftUI) apps and an MCP connector. They share a FastAPI backend and Postgres.

## Mobile parity

- **Every change affecting mobile behavior, UI or wording must ship on Android and iOS together.** This includes changes through shared APIs, Assistant responses and defaults. “Implement this in the Android app”, an iPhone screenshot, a platform bug report or a device assignment does **not** limit scope. Only an explicit restriction such as “Android only” or “leave iOS unchanged” does.
- Before editing, trace the same action in both apps and identify the implementation and tests for each. Keep saved results, wording, visual hierarchy, typography, colors and spacing aligned while preserving native controls, gestures, safe areas and accessibility.
- Add or update relevant tests. Verify the same scenario on an Android emulator and an iPhone simulator with equivalent data. For UI changes compare screenshots side by side. Report implementation and verification separately for each app, including any gaps. A missing simulator limits verification only.
- A one-sided change requires explicit user scope, evidence that the other app already matches, a genuinely platform-specific capability, or a concrete technical blocker with a follow-up. Time pressure, convenience and an unexamined client are insufficient. Never make token edits to satisfy the check. Do not call a blocked implementation complete.
- Before handoff or merge, run `python3 scripts/check_mobile_parity.py "$(git merge-base HEAD origin/master)"`. The [parity workflow](.github/workflows/mobile-parity.yml) checks native source paths on PRs and pushes to master. Review shared changes and actual behavior manually even when the check passes.
- For an exception include a line such as `Mobile-parity: already-aligned - Android DayAnswer.kt already handles both lanes.` in the commit message or PR body. Use `user-only`, `already-aligned`, `platform-specific` or `blocked` with a concrete explanation of at least four words. For uncommitted work pass the same line via `MOBILE_PARITY_NOTE`. Include the reason and evidence in the handoff.

## Before changing behavior

- Find the user action in the [feature map](FEATURES.md). For shared behavior, check which web, Android, iOS, Assistant and MCP callers depend on the same API, persisted data or side effects.
- Use [CONTEXT.md](CONTEXT.md) for domain terms and read the relevant [architecture decisions](docs/adr/). See [domain conventions](docs/agents/domain.md) and follow [DESIGN.md](DESIGN.md) for UI changes.
- Track issues and specs in GitHub Issues using `gh`. See [issue workflow](docs/agents/issue-tracker.md) and [triage labels](docs/agents/triage-labels.md).
- Never use email or calendar tools. Never delete or share Google Drive files.

## Verification

Choose checks for the changed behavior and affected clients. Run commands from the named directory. See [test setup](README.md#tests) for prerequisites.

| Area | Where to start |
| --- | --- |
| Web | In `frontend/`, run `npm test`, `npm run lint` and `npm run build`. Use `npm run e2e` for browser journeys with SQLite. For isolated Postgres checks, follow [Verify Timebox](.agents/skills/verify-timebox/SKILL.md) and check the saved result through the API. |
| Backend | In `backend/`, run `uv run --extra dev --extra eval python -m pytest`. Append a test path for a focused run. Check affected clients when a contract changes. |
| Android | In `android/`, run `./gradlew testDevUnitTest assembleDev` for Dev or `./gradlew testDebugUnitTest assembleDebug` for the ordinary app. Verify the affected flow on the assigned device. |
| iOS | From the repository root, follow [iPhone verification](ios/README.md#verification). Run `SIMULATOR_ID="<simulator UUID>" ios/verify.sh` on an isolated simulator. Use the account runner for shared data and sync changes. |
| MCP | Follow [connector and authorization tests](plugins/timebox/README.md#local-verification). Check both read-only and write access when permissions change. |
| Assistant | Start with relevant [backend tests](backend/tests/) and client tests. To inspect traces, run `uv run --locked python -m scripts.playground` from `backend/` and open http://127.0.0.1:8765. |

Before running a benchmark, check the [catalog](benchmarks/README.md) for paid providers. Register new suites there and update entries when commands, datasets or reports move.
Never use `gpt-6.3-astra` for tests or benchmarks unless the user explicitly requests it. It is expensive.

## Android devices and builds

- Check [Windows emulator availability](docs/agents/android-emulators.md#windows-offload) before joining the Mac queue. Prefer available Windows capacity for compatible instrumentation. Use the [Windows Device panel](docs/agents/t3-devices.md#windows-device-panel) for Windows reviews. Keep reviews that need a live panel in the Mac thread local.
- On macOS, join the [shared queue](docs/agents/android-emulators.md#mac-admission) before opening a new emulator. Use one `reserve-t3` request with all eligible emulators in preference order. Instrumentation queues automatically. Keep one waiting command alive while doing independent work. Never bypass the queue with a second request or worktree. Defer standalone Android builds below 25 GiB free.
- Follow the [T3 device workflow](docs/agents/t3-devices.md). Use any available compatible emulator without asking to switch API level or model. On macOS, prefer Pixel 9 emulators in descending API order. Honor an explicit device assignment. Physical devices and the design reference `Pixel_9_API_37_9` still require explicit user assignment.
- Follow [T3 device error handling](docs/agents/t3-devices.md#steps). Use the [isolated emulator helper](docs/agents/android-emulators.md) for instrumentation tests and for recovery or release of its own reservations.
- Default to [Timebox Dev](android/README.md#local-accounts-without-google-353) with synthetic data. Use Alice for routine checks, Bob for account isolation and New User for an empty planner. Check who owns a running Dev server before restarting it. Restarting discards its database and sessions.
- Use Timebox Review for Google OAuth and callbacks, and the ordinary app for single-user behavior or features unavailable in Dev. Follow [APK distribution](docs/agents/apk-distribution.md) when building or uploading an APK. Never distribute Dev.
- The [instrumentation baseline](docs/agents/android-instrumentation-baseline.md) records past failures and flakes. Check its revision and follow-ups. Reproduce uncertain failures on the base revision before calling them pre-existing.

## Review and merge

1. After a fix, launch or relaunch each affected application from the updated working tree. Confirm the running instance reflects the change and leave it ready for review. Use [local launch instructions](README.md#run-locally) for web and API and T3 device tools for [Android](docs/agents/t3-devices.md) and [iPhone](ios/README.md#verification).
2. Leave changes on their branch. Report the review URL or device serial, checks run and any gaps. Create a PR, including a draft, only on explicit request. Wait for explicit instructions to merge into `master`. An implementation or merge request alone never authorizes creating a PR.
3. When the user finishes reviewing or the requested merge succeeds, [stop review emulators and simulators and confirm shutdown](docs/agents/t3-devices.md#lifecycle) before removing the worktree. Only stop devices this chat opened. For a helper reservation, follow the helper's release instructions.

## Production configuration reminders

When handling a merge or push, check the full set of incoming changes for new API keys or external services. If any are introduced, remind the user in the handoff to configure them in production. Name the affected service, the environment variable names and any provider setup needed. Never include secret values. If production setup is already verified, report what was confirmed and any remaining steps.

## Keeping the map current

When adding, removing or materially changing a capability, update [FEATURES.md](FEATURES.md) in the same change. Keep platform limits, implementation links and verification steps accurate. Update linked recipes when a workflow changes.
