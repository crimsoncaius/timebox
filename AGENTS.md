## Agent skills

### Benchmarks

Start with [the benchmark catalog](benchmarks/README.md). Register new suites there and update their entries when commands, datasets or reports move. Check whether a run uses paid providers before launching it.

To inspect agent traces, run `uv run --locked python -m scripts.playground` from `backend/` and open http://127.0.0.1:8765.

### Issue tracker

Issues and specs are tracked in GitHub Issues using the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

State, type, and scope labels are defined in `docs/agents/triage-labels.md`.

### Autonomous mode

The runner starts each autonomous agent as a T3 Code thread. When `TIMEBOX_AGENT_MODE=autonomous` is set or the runner's prompt says you are in autonomous mode, follow `docs/agents/autonomous.md`, even if the environment variable is unset; it replaces the review and merge sections below. The Grok bots' side of the pipeline is `docs/agents/grokbot-intake.md` and `docs/agents/grokbot-review.md`.

### Tool restrictions

Agents never use email or calendar tools, and never delete or share Google Drive files.

### Domain docs

This repo uses the single-context domain-doc layout. See `docs/agents/domain.md`.

### Review launches

After fixing an issue, launch or relaunch the affected application from the updated working tree and leave it running in a reviewable state. The fix is not complete until the launched instance reflects the change.

### Review and merge workflow

After implementation and validation, leave the changes on their branch with the application running for user review, then wait for the user's explicit instruction to merge into `master`. Create a pull request only when the user explicitly requests one, including draft pull requests. An instruction to implement or merge does not authorize creating a pull request.

When the user finishes reviewing, or after their requested merge into `master` succeeds, stop the review's Android emulator and confirm it stopped, following the doc that opened it (below). Do this before the merged worktree is removed; nothing stops the emulator afterwards.

### Android emulator ownership

For Android testing and review in T3 Code, default to the Pixel 9 emulator with the highest installed Android API level. Follow `docs/agents/t3-devices.md` to select, open, install on, and launch it. Other emulators and physical devices require explicit user assignment.

Use the ADB helper in `docs/agents/android-emulators.md` only for instrumentation tests, when the T3 device tools fail, and to recover or release a device the helper reserved.

### Local Android planner development

Default to [Timebox Dev](android/README.md#local-accounts-without-google-353) on the assigned emulator. Use Alice for routine planner checks, Bob to check account isolation, and New User for an empty planner on first sign-in. Use synthetic data only. Check who owns a running Dev server before restarting it: a restart discards the database and sessions.

Use Timebox Review for Google OAuth and callback checks, and the ordinary app for single-user behavior or features unavailable in Dev. Never distribute the Dev APK.

### Android instrumentation baseline

The instrumentation suite does not pass. `docs/agents/android-instrumentation-baseline.md`
records which cases already fail on `master` and which are flaky, so a run can be read
against a known baseline rather than treated as a regression.

### APK distribution

When building or uploading an APK, for daily use or for testing, follow `docs/agents/apk-distribution.md`.
