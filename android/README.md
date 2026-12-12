# Timebox for Android

Native Kotlin + Jetpack Compose client for the Timebox API, built from the
`Timebox Android.dc.html` design. It is a separate surface from the web frontend:
both talk to the same FastAPI backend, and neither shares code with the other.

## What is here

| Screen | Notes |
| --- | --- |
| **Day** | Dual-lane planned/actual timeline on the 30-minute grid, hour gutter, now line, tap-to-create, long-press then drag to move, grooves to resize, bottom sheet to edit. |
| **Battle Plan** | Projects and admin tasks, subtasks, filters, deadlines, reminders, Ready to Plan, archive/trash, and task detail editing. |
| **Recurring** | Scheduled and quota-based templates with preview, create/edit, pause, resume, end, and delete flows. |
| **Chronicle** | Month grid through the current reporting month; dates with Planned Blocks, Actual Blocks, or Task Completion show activity. Any cell opens that date in Day. |
| **Types** | Slash-path task types grouped by root, with usage counts and delete. |
| **Settings** | Day-window steppers, full-24h toggle, dark theme, and the server address / API key for this device. |

The earlier Day Review screen has been removed. Reporting is expected to be redesigned,
and the old screen may not return; the read-only day-summary endpoint remains available
as a possible reporting primitive.

Deliberately **not** built (out of scope for this pass): the onboarding carousel,
the quick-log FAB timer, and the lock-screen glance widget.

## Prerequisites

- Android Studio (Ladybug or newer) with the Android SDK
- JDK 17+ — Android Studio's bundled JBR works
- A running Timebox backend (see the root [README](../README.md))

## First build

The Gradle wrapper JAR is not committed, so use Android Studio for the first sync:

1. **File → Open** and select the `android/` directory.
2. Studio will offer to generate the Gradle wrapper and download the distribution
   pinned in `gradle/wrapper/gradle-wrapper.properties` (Gradle 8.11.1). Accept.
3. Let it create `local.properties` pointing at your SDK, then **Sync Now**.

The build targets `compileSdk`/`targetSdk` 34 and `minSdk` 26.

Once the wrapper exists you can also build from PowerShell at the repository root. The launcher discovers a compatible JDK (including Android Studio's bundled JBR) and selects it only for the Gradle process:

```powershell
.\scripts\android-gradle.ps1 assembleDebug
```

On macOS or Linux, set `JAVA_HOME` to JDK 17+ and run `./gradlew assembleDebug` from this directory.

## Local accounts without Google (#353)

Use **Timebox Dev** on an Android emulator to work on the planner without a
browser or Supabase project. It installs beside Timebox and Timebox Review.

1. Start Docker. From `backend/`, run `.venv/bin/python -m scripts.dev_accounts`
   and leave it running. The script starts a fresh PostgreSQL container and
   serves only `127.0.0.1:18054`. Anyone with local access can use these test
   accounts. Use synthetic data only and do not expose the port.
2. From `android/`, run `./gradlew testDevUnitTest assembleDev`. In Android
   Studio, select the `dev` build variant. The APK is `app/build/outputs/apk/dev/app-dev.apk`.
3. Follow the [T3 install steps](../docs/agents/t3-devices.md#steps) with
   `com.timebox.android.issue353.dev`. Launch with
   `<agent-device> open com.timebox.android.issue353.dev --relaunch`.
   The app always connects to `http://10.0.2.2:18054/` on the emulator host.
4. Choose **Alice** for three tasks and a planned block, **Bob** for a separate
   reading list task, or **New User** for an empty planner on first sign-in.
   Use **Settings → Sign out** to switch. Reopening the app restores the same
   account while the server is running.

Stop the server with Ctrl+C to discard the database and sessions. The next
run creates new account IDs, so earlier on-device drafts won't reappear.
Dev replaces the identity provider only. It still checks invitations and
account status, rotates session tokens and uses PostgreSQL row security.
Use Timebox Review for the Google browser handoff and callback.

## Google sign-in review (#353)

The ordinary app still uses the server and API key settings below. To test accounts, use
**Timebox Review** (`com.timebox.android.issue353`) on an assigned Android emulator.
It installs beside the ordinary app. It cannot connect to a production planner.

1. Start the [disposable planner](../scripts/auth-proof/README.md#integrated-planner-review-346349-352)
   with `.venv/bin/python -m scripts.review_accounts` from `backend/`. Keep it running
   for the entire review. Restarting the server creates new local account IDs, so
   earlier drafts will no longer match.
2. In another terminal, also from `backend/`, run `.venv/bin/python -m scripts.build_review_android`
   with JDK 17 and the Android SDK configured. It reads the disposable project's
   publishable key through the Supabase CLI, runs the debug unit tests, builds the APK
   and prints its path, size and SHA-256.
3. Follow the [T3 install and launch steps](../docs/agents/t3-devices.md#steps) with
   `com.timebox.android.issue353`. Launch with `--activity com.timebox.android.MainActivity`.
   Reinstalling retains any existing review session.
   The API is fixed at `http://10.0.2.2:18053/`, the emulator alias for the host.
4. Select **Sign in with Google** and choose an invited test account in the browser.
   The [test provider](../scripts/auth-proof/android/README.md#configure-a-test-provider)
   must allow `com.timebox.authproof://oauth/callback/*`. If the standalone proof is
   installed too, choose **Timebox Review** for the callback.

### Check account isolation

- Decline access in the browser. Check that the app offers a fresh sign-in instead
  of waiting for the browser. A callback from the earlier
  attempt, a callback older than ten minutes or a replay must not open Day.
- Sign in as A. Change the theme, save a Battle Plan task and leave a second task
  as a draft. Relaunch the app, not the server. Check that Day still has navigation
  and that opening Battle Plan shows A's draft.
- Rotate with unsaved text in a task field. Check the screen and text survive.
  If connectivity drops at token expiry, restore it and tap **Retry**. Check that
  the same account's editor reopens without losing the text.
- Sign out in Settings. Relaunch and open `timebox://day` while signed out. Both
  paths must show sign-in. Sign in as B. The theme should remain, but neither A's
  task nor A's draft should appear. Sign back in as A to recover the draft.
- On a cold start without connectivity, check that the planner stays closed.
  Restore connectivity and retry. A refused account must not open Day.

Record only outcomes and redacted screenshots. Never capture the Google account
chooser, callback URLs, authorization headers or tokens. The private callback scheme
and emulator HTTP endpoint are for this review only. They are not a verified HTTPS
App Link or a distribution configuration. Assistant, Calendar, quick tracking and
background reminders are unavailable in this build.

## UI regression tests

The instrumentation suite covers interaction, accessibility, persistence, and
platform behavior. Screenshot-only fixtures and duplicate cosmetic checks have
been removed; theme contrast checks remain in `VisualAccessibilityTest`, and
`ThemeCompositionTest` checks the actual Compose content-color provider.
Run device tests through the [managed emulator helper](../docs/agents/android-emulators.md).

## Pointing the app at your API

Debug builds default to `http://10.0.2.2:8001/`, which is the emulator's alias for
the host machine — run the backend on the registered Timebox API port `8001` and it
connects with no setup.

For a physical device or another host, open **Settings → Server** in the app and set
the address (for example `http://192.168.1.20:8001`). The value is stored in
DataStore per device.

Cleartext HTTP is permitted only for `localhost`, `127.0.0.1`, `10.0.2.2` and
`192.168.*` — see `res/xml/network_security_config.xml`. Anything else must be
HTTPS.

## API key

The backend leaves the API open unless `API_KEY` is set. When you do set it, every
application request—including days, settings, task types, projects, tasks, reminders,
and recurring templates—must carry a matching `X-API-Key` header; `/health` stays open.

```bash
API_KEY=some-long-random-string
```

Put the same value in **Settings → Server → API key** in the app. Without a key the
API returns 401; with a wrong key, 403. The web frontend does not send the header,
so setting `API_KEY` will lock it out — leave it unset while you are relying on the
browser UI.

## Backend endpoints this client adds

- `GET /days/{date}/preview` — renderable blocks and window settings for the live
  adjacent-page swipe. Missing dates stay read-only, so peeking and snapping back does
  not save an empty Day row.
- `GET /days/{date}/summary` — planned/actual totals plus per-task-type minutes for
  future reporting. Read-only, like `GET /days/{date}`.
- `GET /task-types` now includes `usage_count` per row, for the Types screen.
- `GET /days/chronicle?month=YYYY-MM` returns dates with plans, recorded activity, or
  Task Completion in that month. Missing and empty Day rows do not appear.
- `/projects`, `/tasks`, and `/reminders` provide the Battle Plan, Ready to Plan, and
  notification workflows.
- `/recurring-templates` provides preview and lifecycle operations for scheduled and
  quota-based recurring work.

## Typography

The design's Manrope headlines and Inter body text are bundled as the official Google
Fonts variable builds under `app/src/main/res/font`. Their SIL Open Font License texts
are kept in `app/src/main/res/raw`. Weight resolution lives in
[`ui/theme/Type.kt`](app/src/main/java/com/timebox/android/ui/theme/Type.kt).

The in-app component gallery is available at **Settings → Appearance → Theme preview**.
It provides a data-free reference for the surface ladder, typography, fields, chips,
primary and disabled actions, and compact empty states in either theme.

Icons come from `material-icons-extended` rather than the design's Material Symbols
webfont; the glyph names map one-to-one.

## Known behaviours worth knowing

- **Switch activity shows the surrounding day.** Its timeline puts Planned Blocks
  on the left and recorded Actual Blocks on the right. Tap or drag to choose the
  switch point, use nearby plan boundaries, or browse earlier/later context.
  Selections stay between the Current Activity's start and now; the preview does
  not change recorded time until Switch activity is confirmed. The accepted design
  was prototype A, preserved on `codex/switch-context-prototype` at `8c0d86a`.
- **Most timeline movement is armed by a long press.** Touch and stylus users hold a
  movable Planned Block or Planning Draft until the haptic, then drag to move it.
  Ready to Plan cards drag into the timeline immediately without a haptic; early
  vertical movement still scrolls the task rail. Existing Planned and Actual Block
  resize grooves drag immediately.
  Existing Block movement and resizing apply five-minute deltas without normalizing
  saved times. New Block placement uses the nearest five-minute mark, while the
  new blocks default to 30 minutes; saved blocks support one-minute durations. Pinch zoom spans 0.5–12×; short blocks hide text below 22dp and resize grooves below 64dp. Exact times remain editable in block details.
  Movement before the haptic remains available to timeline scrolling and day
  swiping; mouse dragging remains immediate.
- **Notes save on dismiss.** Choosing a task type and dragging save immediately; the
  note field writes when the sheet closes, to avoid a request per keystroke.
- **The type picker can create types.** Typing a path that does not exist offers a
  create row; committing it writes the leaf plus any missing ancestors server-side and
  assigns it in the same gesture, so a new type never means leaving the sheet. Ranking
  and canonicalization live in
  [`data/TaskTypePaths.kt`](app/src/main/java/com/timebox/android/data/TaskTypePaths.kt)
  and are unit-tested; note they deliberately rank differently from the web frontend's
  `taskTypePaths.ts`, which scores by segment alignment.
- **The picker's field autofocuses only for new blocks.** Editing an existing block
  keeps the keyboard down so Mark complete and delete stay reachable.
- **Online only.** The Day screen keeps only its current and adjacent pages in memory
  for swiping; there is no persistent/offline cache. Reads show a retry on failure.
- **Reminder delivery needs notification permission.** The app checks due reminders in
  the background and acknowledges notifications after successful delivery.
- **Overlaps are rejected by the server.** Dragging a block onto another in the same
  lane returns 422 and the timeline snaps back with a message.

## Logging past time

Tap unused time in the Actual lane to open **Log time**. The sheet shows start/end
clock and date pickers, the elapsed duration in the Reporting Time Zone, and the
same search-or-create Task Type picker used by Planned Blocks. Block Name and Note
are under optional details. Selecting a type updates the draft; **Log** saves the
Actual Block. Creating a new Task Type saves that reusable type immediately, as in
the Planned Block picker. Recording time does not complete a Battle Plan Task.

The accepted creation design is variant A with typed Task Type suggestions. Its
throwaway source is preserved on `codex/log-time-prototype` at `bec3f15`; only the
native implementation is included here. This implements the creation portion of
issue #163; the existing recorded-block detail flow remains separate.

The Chronicle Calendar uses fixed-height date boxes and a single dot for recorded time. Plans and Task Completion alone do not add a dot. The accepted visual study is A on `codex/chronicle-calendar-prototype` at `f00fed6d`, with the existing production boxes retained.

## Quick tracking from the lock screen

The default Digital Assistant gesture and **Track activity** Quick Settings tile
open capture over the phone's lock screen. Grant microphone permission once while
unlocked; without it, locked capture offers typing. Closing capture leaves the
phone locked. Opening the full application still requires unlocking.

To check entry behavior on an owned Android 36 emulator, install the debug APK,
grant microphone permission, select Timebox as the assistant, add its tile, and
configure a test PIN with immediate locking. Set a long screen timeout so it does
not sleep during assertions. Run `python scripts/check-locked-quick-tracking.py TOKEN`
from the repository root. The check invokes a one-second power-button hold and
the actual tile, verifies capture is visible while keyguard stays secure, and
submits no commands. All device operations use the reservation helper.
