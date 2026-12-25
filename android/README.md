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
| **Settings** | Account controls, reporting time zone, Calendar, Quick Tracking and dark theme. Only legacy debug has manual server settings. |

The earlier Day Review screen has been removed. Reporting is expected to be redesigned,
and the old screen may not return; the read-only day-summary endpoint remains available
as a possible reporting primitive.

Deliberately **not** built (out of scope for this pass): the onboarding carousel,
the quick-log FAB timer, and the lock-screen glance widget.

## Prerequisites

- Android Studio (Ladybug or newer) with the Android SDK
- JDK 17+ — Android Studio's bundled JBR works
- A running Timebox backend (see the root [README](../README.md))
- Python 3 and `uv` on PATH for [phone routing](../backend/quick_owner/README.md). Gradle prepares the validated assets before building.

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

## Configured account builds (#343, #350, #353, #354, #358)

For the daily app, follow [APK distribution](../docs/agents/apk-distribution.md)
to build and sign the production account release. The debug examples below
cannot update an installed production release.

To build against an isolated HTTPS deployment, supply all four `account` properties.
From `android/` with JDK 17, replace these non-working example values with the
staging API origin (including the final slash), 20-character Supabase project ref,
**publishable** key and verified callback hostname:

```sh
./gradlew testDebugUnitTest assembleDebug -PreviewApplicationIdSuffix=.issue353 \
  -PaccountApiBaseUrl=https://api.example.com/ \
  -PaccountSupabaseProject=abcdefghijklmnopqrst \
  -PaccountSupabasePublishableKey=sb_publishable_test \
  -PaccountCallbackHost=app.example.com
```

Never put secrets, service-role credentials or shared API keys in a build.
These settings apply to debug and release; the Gradle release variant is disabled
without them. Do not mix them with emulator review endpoint overrides. Use the
[APK review rules](../docs/agents/apk-distribution.md) for branch builds. The
example uses the same package as the emulator-only Google review below; installing
one replaces the other. Dev stays local and must never be distributed.

Before testing the real browser round trip:

1. Serve `https://<callback-host>/.well-known/assetlinks.json` with the App Link
   association for the exact installed application ID (including any review suffix)
   and signing certificate SHA-256. Never authorize a debug certificate on production.
2. Allow `https://<callback-host>/callback/*` in the same Supabase project's
   redirect list. Keep callback paths and query strings out of logs and analytics.
3. Verify Android lists the host as verified for that package, then test an invited
   staging identity. A matching one-time path and PKCE exchange are required; a
   browser returning to a web page instead of the app is not a successful check.

Planner, Calendar, Assistant and Quick Tracking use the active account's bearer,
not the Supabase publishable key or a saved server key. Sign-out removes the
credential and closes the account's in-memory state. Android Keystore protects
the browser attempt and refresh credential. Encrypted drafts, pending operations
and Quick Tracking failures are partitioned by deployment and account. The theme
and Day visibility stay on the device; the reporting time zone belongs to the planner.

## ChatGPT on this phone

With the updated account backend, use **Settings → ChatGPT plan** to connect directly from this installation. [Setup, server requirements and verification](../docs/assistant.md#use-a-chatgpt-plan-on-an-android-account). The single-user debug build instead uses the computer’s connection.

## Local accounts without Google (#353)

Dev and configured account builds use [local planner sync](../docs/agents/battle-plan-sync.md) by default. Use `-PbattlePlanWrites=false` for drain-only review. For an online baseline with no pending work use `-PbattlePlanSync=false` on Dev or `-PaccountBattlePlanSync=false` on account builds. Single-user builds are unchanged.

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

To test Google login against a disposable local planner, use
**Timebox Review** (`com.timebox.android.issue353`) on an emulator selected through the
[T3 device workflow](../docs/agents/t3-devices.md#emulators).
It installs beside the ordinary app. It cannot connect to a production planner.

1. Start the [disposable planner](../scripts/auth-proof/README.md#integrated-planner-review-346349-352)
   with `.venv/bin/python -m scripts.review_accounts` from `backend/`. Keep it running
   for the entire review. Restarting the server creates new local account IDs, so
   earlier drafts will no longer match.
2. In another terminal, also from `backend/`, run `.venv/bin/python -m scripts.build_review_android`
   with JDK 17 and the Android SDK configured. It reads the disposable project's
   publishable key through the Supabase CLI, runs the debug unit tests, builds the APK
   and prints its path, size and SHA-256. To test verified HTTPS App Links instead
   of the custom scheme, set `ORG_GRADLE_PROJECT_reviewCallbackHost` to the bare
   staging hostname for this command only. The host must serve the `.issue353`
   debug certificate association at `/.well-known/assetlinks.json`. This changes
   the callback only; the planner API remains on the emulator loopback alias.
3. Follow the [T3 install and launch steps](../docs/agents/t3-devices.md#steps) with
   `com.timebox.android.issue353`. Launch with `--activity com.timebox.android.MainActivity`.
   Reinstalling retains any existing review session.
   The API is fixed at `http://10.0.2.2:18053/`, the emulator alias for the host.
4. Select **Sign in with Google** and choose an invited test account in the browser.
   The [test provider](../scripts/auth-proof/android/README.md#configure-a-test-provider)
   must allow `https://<staging-host>/callback/*` for HTTPS review or
   `com.timebox.authproof://oauth/callback/*` for the default build. For HTTPS,
   confirm Android verified the host and opened **Timebox Review** directly.
   For the custom scheme, choose **Timebox Review** if the standalone proof is
   installed too.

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
- Open Assistant and Quick Tracking, then sign out in Settings. Relaunch and check
  that the planner and Quick Tracking tile require sign-in. Sign in as B. The theme
  should remain, but A's tasks, drafts, Calendar events, Assistant thread and Quick
  Tracking failures should not appear. Sign back in as A to recover the draft.
- On a cold start without connectivity, check that the planner stays closed.
  Restore connectivity and retry. A refused account must not open Day.
- Change the device zone across midnight without changing the reporting day.
  Explicitly change the planner zone in **Settings → Day & time** and verify that
  historical days regroup on both clients, preserving elapsed time across DST.
- With a disposable member, check Calendar consent separately from sign-in, review
  and revoke an assistant, and save a JSON export. After 15 minutes, check that
  protected changes ask for fresh sign-in (HTTP 428). Local sign-out must leave a
  browser session active; **Sign out all** must end both without revoking grants.
  Confirm deletion and check that only explicit recovery after fresh login reopens
  the planner during the 30-day window.

Record only outcomes and redacted screenshots. Never capture the Google account
chooser, callback URLs, authorization headers or tokens. The private callback scheme
and emulator HTTP endpoint are for this review only. They are not a verified HTTPS
App Link or a distribution configuration. Calendar and Assistant require their own
backend configuration. Background reminders and check-ins stay off in account builds.

## UI regression tests

The instrumentation suite covers interaction, accessibility, persistence, and
platform behavior. Screenshot-only fixtures and duplicate cosmetic checks have
been removed; theme contrast checks remain in `VisualAccessibilityTest`, and
`ThemeCompositionTest` checks the actual Compose content-color provider.
Run device tests through the [managed emulator helper](../docs/agents/android-emulators.md).

## Legacy single-user debug only

Debug builds without account or Google review configuration default to
`http://10.0.2.2:8001/`, which is the emulator's alias for
the host machine — run the backend on the registered Timebox API port `8001` and it
connects with no setup.

For a physical device or another host, open **Settings → Advanced** in the app and set
the address (for example `http://192.168.1.20:8001`). The value is stored in
DataStore per device.

Cleartext HTTP is permitted only for `localhost`, `127.0.0.1`, `10.0.2.2` and
`192.168.*` — see `res/xml/network_security_config.xml`. Anything else must be
HTTPS.

Only for an older single-user server that expects `X-API-Key`, use **Settings →
Advanced → API key**. This cannot sign in to a protected account deployment.
Account builds ignore and remove saved legacy connection settings.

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

## App Activity

Open **More → App Activity** or use the link in Trends. Allow Android usage access for this installation of Timebox. If you already granted access for check-ins, the report can use it. Overview shows estimated foreground time in your planner’s reporting timezone. Tap an hour or an app to explore it. Timeline lists sessions, and Apps lets you compare app totals and session counts.

App usage always excludes all Timebox builds, Settings, Home launchers and Android System UI. Opening any of these ends the previous app’s session. Camera, Maps, Phone, Photos and other everyday apps count by default. Timebox checks exact package IDs and asks Android which apps provide Home and system Settings. An uninstalled launcher with an unknown ID may still appear in old history.

In **App Activity → settings → Excluded apps**, search by app name or package ID. Check individual apps and choose **Save**. The list includes launchable apps, apps from the displayed week and saved choices, including uninstalled apps. **Cancel** discards edits. Uncheck an app or choose **Clear all** and save to include it again.

Choices apply to past and future reports across planners in this Android profile. Timebox keeps previously saved sessions and stops saving new sessions for excluded apps. Including an app again restores whatever is available from saved history and Android’s recent activity. Deleting the archive leaves these choices intact. The choices stay on this device and are excluded from backups.

The same filter applies to saved sessions, the Apps lane and suggestions when reviewing a gap. Older summaries that mixed excluded apps into hourly totals show only daily totals for the remaining apps. You can still log time manually.

**Save usage history** is off by default. Turning it on archives the sessions Android still has and schedules a background refresh about every six hours. Android can delay this work, so older days may have gaps. Timebox stores app identifiers and times in this Android profile’s private, backup-excluded storage. Anyone using Timebox in this profile can see the history. Revoking usage access hides reports and stops collection. To erase the archive, turn off saving and confirm **Stop and delete**. Android’s own recent usage can still appear when access is allowed.

**View in Day** previews the read-only Apps lane. Turn on **Show apps in Day** to keep it visible. Review a gap to see overlapping usage in the Log time editor. An app’s optional Suggested Task Type is local to the planner and appears when the app accounts for more than half the phone use in the draft. Choosing the suggestion still requires saving the log. Recorded time and these preferences survive archive deletion.

To verify, open Clock, go Home, visit Settings and open Phone. Return to Timebox. Check that the hour and individual sessions include Clock and Phone and exclude Home, Settings and Timebox. Open and cancel a gap review. Confirm that Actual is unchanged. Enable history, exclude Clock and cancel, then repeat and save. Check the Apps list, totals, Day and a gap after relaunch. Clear the selection, save and confirm Clock returns. Compare a saved day. Revoke usage access and check that the Apps lane disappears. Delete the archive in App Activity settings.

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
