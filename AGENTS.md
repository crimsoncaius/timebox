# Working on Timebox

Timebox has a React web app, native Android (Kotlin/Compose) and iOS (Swift/SwiftUI) apps and an MCP connector. They share a FastAPI backend and Postgres.

## Mobile parity

- **Mobile means both Android and iOS.** Implement features, fixes and UI improvements on both platforms in the same change. A report or screenshot from one platform is a starting point for checking both. Honor explicit requests to limit work to one platform.
- Trace the same user action in both apps before editing. Keep behavior, saved results, wording and visual hierarchy aligned. Match layout, typography, colors and spacing while preserving native controls, gestures, safe areas and accessibility.
- Add or update relevant tests for both apps. Verify the same scenario on an Android emulator and an iPhone simulator using equivalent data. For UI changes, compare screenshots side by side.
- Report what changed and what you verified on each platform. If one app already behaves correctly, a platform limitation applies or a check is blocked, explain why and identify any remaining gap.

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

## Android devices and builds

- Check [Windows emulator availability](docs/agents/android-emulators.md#windows-offload) before joining the Mac queue. Prefer available Windows capacity for compatible instrumentation. Use the [Windows Device panel](docs/agents/t3-devices.md#windows-device-panel) for assigned Windows reviews. Keep reviews that need a live panel in the Mac thread local.
- On macOS, join the [shared queue](docs/agents/android-emulators.md#mac-admission) before opening a new emulator. Use `reserve-t3` for T3. Instrumentation queues automatically. Keep one waiting command alive while doing independent work. Never bypass a wait with another device or worktree. Defer standalone Android builds below 25 GiB free.
- Follow the [T3 device workflow](docs/agents/t3-devices.md). For interactive work, default to the Pixel 9 emulator with the highest installed Android API level. Other emulators and physical devices require explicit user assignment.
- Follow [T3 device error handling](docs/agents/t3-devices.md#steps). Use the [isolated emulator helper](docs/agents/android-emulators.md) for instrumentation tests and for recovery or release of its own reservations.
- Default to [Timebox Dev](android/README.md#local-accounts-without-google-353) with synthetic data. Use Alice for routine checks, Bob for account isolation and New User for an empty planner. Check who owns a running Dev server before restarting it. Restarting discards its database and sessions.
- Use Timebox Review for Google OAuth and callbacks, and the ordinary app for single-user behavior or features unavailable in Dev. Follow [APK distribution](docs/agents/apk-distribution.md) when building or uploading an APK. Never distribute Dev.
- The [instrumentation baseline](docs/agents/android-instrumentation-baseline.md) records past failures and flakes. Check its revision and follow-ups. Reproduce uncertain failures on the base revision before calling them pre-existing.

## Review and merge

1. After a fix, launch or relaunch each affected application from the updated working tree. Confirm the running instance reflects the change and leave it ready for review. Use [local launch instructions](README.md#run-locally) for web and API and T3 device tools for [Android](docs/agents/t3-devices.md) and [iPhone](ios/README.md#verification).
2. Leave changes on their branch. Report the review URL or device serial, checks run and any gaps. Create a PR, including a draft, only on explicit request. Wait for explicit instructions to merge into `master`. An implementation or merge request alone never authorizes creating a PR.
3. When the user finishes reviewing or the requested merge succeeds, [stop review emulators and simulators and confirm shutdown](docs/agents/t3-devices.md#lifecycle) before removing the worktree. Only stop devices this chat opened. For a helper reservation, follow the helper's release instructions.

## Keeping the map current

When adding, removing or materially changing a capability, update [FEATURES.md](FEATURES.md) in the same change. Keep platform limits, implementation links and verification steps accurate. Update linked recipes when a workflow changes.
