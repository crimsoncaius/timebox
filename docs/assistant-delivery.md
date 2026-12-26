# Assistant system notifications

Open **Settings → Notifications** on each signed-in device. Choose **Enable** for
Assistant alerts and allow notifications when prompted. Opening Timebox never
prompts for this permission. If the system blocks notifications, change the
permission in system or site settings and return to Timebox. **Turn off** stops
system delivery on this installation. Reminder schedules and local check-ins keep their own settings.

**Show previews** applies to all devices on the account.

| Choice | What can appear outside the app |
| --- | --- |
| Summary only (default) | Timebox and a short status, such as “Assistant has a question.” |
| Full details | The request title and a short excerpt from the result. Choose this only if both can appear on the lock screen. |
| Hidden | A generic invitation to open Timebox. No result text or suggested actions. |

System settings can further restrict previews. Include “don't notify me” in a
command to keep it out of banners and pushes, including after editing or
retrying it. The signed-in [Notification Centre](assistant.md#notifications)
still holds the result. Changing a preference cannot recall content already
seen by a provider or user.

## Delivery choices

**Settings → Notifications** controls feedback. **Assistant confirmations** controls permission to make changes. Choose **All devices** for account defaults or override individual channels on this installation. Each supported category has separate Centre, In-app and System choices. Running work and decisions stay available. Banners last five seconds by default. Choose three seconds, ten seconds or **Until dismissed**. Interaction pauses dismissal and accessibility settings can extend it.

**Quiet hours** starts off. Set a start, end and repeat days in the displayed reporting time zone. A period spanning midnight belongs to its starting weekday. Selected categories can interrupt during that period if the device allows it. Commands continue, the centre updates silently and one catch-up summarises outstanding updates when quiet hours end. Private commands stay out of the summary.

## Reminders

Set a Task reminder independently of its deadline in the Task editor. Timebox attempts online delivery for up to 30 minutes after the selected instant. The first eligible client claims presentation. An expired reminder without a display report is missed. Completion, removal and rescheduling invalidate the old occurrence.

In **Settings → Reminders**, choose Day planning and Day review times, the Planned Block lead time, and a time for each desired Habit. These sources start off. Account schedules use the reporting zone. A browser with an existing account schedule can initialise the account preferences once. Single-user schedules stay local. Routine prompts have a one-minute online delivery window. A moved block or completed Habit invalidates its prompt. Opening the reminder checks the current target and takes you to the corresponding date. This never records an activity or ticks a Habit.

System delivery is best effort. Without provider configuration or permission, use the centre and in-app banners. Enabling a channel cannot schedule a reminder or grant system permission.

## How delivery works

1. The authenticated account API binds an installation ID to a login-specific
   ID. Clients send the installation in `X-Timebox-Installation` on Assistant
   requests. `POST /assistant/delivery` registers presence and handles opt-in,
   token changes, display reports, privacy and revocation. Addresses are
   account-scoped. A separate index of digests detects reassignment of the same
   installation or address. Sign-out clears local copies and invalidates the
   binding. Switching accounts, signing out everywhere and account deactivation
   also invalidate previous destinations.
2. The most recently active client gets the in-app result. After clients leave,
   the server prefers the submitting installation, then another eligible one.
   An abrupt disconnect may take eight seconds to register. Delivery workers
   claim under the account lock and recheck the binding, latest result, preview
   and foreground state before sending. The server skips old results after
   five minutes and expires inactive registrations after 30 days.
3. A provider accepting an alert, a client posting it, reading the result and
   resolving a question are separate events. Supported badges count outstanding
   items requiring attention. The bell also shows unread results. Read,
   dismissed, changed or resolved entries withdraw obsolete copies where
   possible. Returning to the app reconciles the local list.
4. Tap to open the matching entry. When available, **Reply** opens the question
   in Timebox. **Undo** and **Retry** require confirmation. These actions use
   the signed-in account and the original entry version. A newer edit, an
   answer on another device or a changed login cannot be overwritten by a
   delayed tap. The notification never grants permission to apply a proposal.

## Configure an isolated account deployment

From `backend/` install the locked dependencies and run `uv run alembic upgrade head`
with the migration role through `061_assistant_series` before starting the API.
Keep the Notification Centre enabled. Set `TIMEBOX_ASSISTANT_PUSH=1` on the
account API workers only after configuring at least one provider. The switch
defaults off. Delivery runs in the account API lifespan independently of
command generation. Local single-user servers and unconfigured platforms keep
the in-app experience. No live provider is needed for Dev testing.

Keep service credentials in server secret storage. Mount key files read-only.
Keep account environments separate. Never include provider tokens, subscription
URLs, request bodies or private text in logs, traces or client builds.

### Android

Register the exact account build application ID in a Firebase project and
enable the FCM HTTP v1 API. Give the sender service account permission to send
messages for this project. Set `TIMEBOX_FCM_CREDENTIALS` to the server-side path
of its service account JSON. Alongside the [Android account build](../android/README.md)
properties, supply all four public Firebase Gradle properties
`-PfirebaseAppId`, `-PfirebaseApiKey`, `-PfirebaseSenderId` and `-PfirebaseProjectId`.
Use a device with Google Play services. On the built account APK, check that
`android.permission.POST_NOTIFICATIONS` and `AssistantMessaging` are present.
The [account manifest](../android/app/src/accountReview/AndroidManifest.xml)
keeps local reminder alarms and their boot receiver disabled. WorkManager
can still resume opt-in App Activity history after reboot. The app receives [FCM data
messages](https://firebase.google.com/docs/cloud-messaging/android/receive-messages)
and checks the login before posting in the **Assistant alerts** channel.

### iPhone

Enable Push Notifications for the app identifier and regenerate the device
profile with Push Notifications and Associated Domains. Keep Family Controls
and the matching App Activity group on both the app and its report extension.
For a signed Review or
Beta build, set `TIMEBOX_PUSH_SUFFIX=Push` to select
[the push entitlements](../ios/Config/TimeboxPush.entitlements). Leave the suffix
unset for builds without push. The app includes the remote notification
background mode. Set `TIMEBOX_APNS_KEY` to the path of the APNs authentication
key (.p8), `TIMEBOX_APNS_KEY_ID` and `TIMEBOX_APNS_TEAM_ID` to the corresponding
Apple identifiers, and `TIMEBOX_APNS_TOPIC` to the signed app's bundle ID.
Use `TIMEBOX_APNS_SANDBOX=1` with development provisioning (Review). Leave it
unset for production provisioning (Beta). Each environment needs a matching
[APNs destination](https://developer.apple.com/documentation/usernotifications/sending-notification-requests-to-apns).

The server sends a background update. The app checks the current login before
posting a local alert or changing the badge. [Apple may delay or drop these
updates](https://developer.apple.com/documentation/usernotifications/pushing-background-updates-to-your-app).
Force-quitting or restricting background activity can prevent an alert.
Opening the app still retrieves the result.

### Web

Serve the account build over HTTPS with `/assistant-push.js` served as JavaScript
on the app origin. The worker uses the dedicated `/assistant-delivery/` scope.
Generate a VAPID key pair for this deployment. Set `TIMEBOX_VAPID_PRIVATE_KEY`
to the private PEM file path, `TIMEBOX_VAPID_PUBLIC_KEY` to the matching
uncompressed URL-safe base64 public key, and `TIMEBOX_VAPID_SUBJECT` to a
monitored mailto URI. Only the public key goes to the browser. The browser
[creates the subscription](https://developer.mozilla.org/en-US/docs/Web/API/PushManager/subscribe)
after the user's gesture. The server accepts HTTPS endpoints on
`fcm.googleapis.com`, `updates.push.services.mozilla.com` and `web.push.apple.com`.
Use the centre on unsupported browsers. After changing VAPID keys, turn
alerts off and back on to replace existing subscriptions.

## Isolated native push test

The [test launcher](../backend/scripts/verify_native_push.py) runs the account API,
planner sync, command recovery and delivery together. The ordinary Dev and Review launchers
skip these workers. Use macOS or Linux with PostgreSQL 15+ and the backend dev
dependencies. From `backend/`, run the offline check first.

```bash
# Set PG_BIN if pg_config selects an older installation.
export PG_BIN="$(brew --prefix postgresql@17)/bin"  # Homebrew example
.venv/bin/python -m scripts.verify_native_push
```

This creates a private Unix-socket database, migrates it, and simulates Android
and iOS on separate synthetic accounts. It loads the initial planner window and
checks that creating a task triggers a sync update. It also verifies saved
answers from Conversation and the Day microphone, withdrawal when a second
installation reads the result, and Task Reminder display acknowledgement. It intercepts
both transports in memory and exits. No provider account or phone is required.

### Signed Review devices

Use an isolated staging Supabase project and a dedicated test account. Inject
these variables into the launch process through your local secret manager.
The launcher ignores `backend/.env`, any existing database URL and Web Push
settings. Keep key files outside the checkout.

| Scope | Process environment |
| --- | --- |
| Staging sign-in | `TIMEBOX_PUSH_TEST_PROJECT` (20-character project reference), `TIMEBOX_PUSH_TEST_PUBLISHABLE_KEY`, `TIMEBOX_PUSH_TEST_EMAIL` (one invited tester) |
| Android | `TIMEBOX_FCM_CREDENTIALS` (absolute path to the staging project's service-account JSON) |
| iPhone | `TIMEBOX_APNS_KEY` (absolute path to the .p8 file), `TIMEBOX_APNS_KEY_ID`, `TIMEBOX_APNS_TEAM_ID` |

Run `.venv/bin/python -m scripts.verify_native_push --live both` for real sends,
or replace `both` with `android` or `ios` to enable one provider. The launcher
enables the Notification Centre and push for this process. An explicit `0` for
either switch blocks live startup. iOS is restricted to the APNs sandbox and
`com.timebox.ios.review`. Startup checks file paths. Provider authentication
happens on the first send.

1. Forward a private staging HTTPS origin to `127.0.0.1:18569` (override with
   `--port`). Configure the [Android account build](../android/README.md) and
   [signed iPhone Review build](../ios/Testing/Accounts.md) with this origin
   and the same staging project. Use the provider setup above. The launcher
   creates no tunnel and serves no Dev login endpoint.
2. Wait for `/ready` to return 200, then sign in afresh with the invited account.
   Enable **Assistant alerts** in **Settings → Notifications**. Use synthetic
   content only. Leave other clients in the background.
3. Open Conversation (on iPhone, **More → Conversation**), send **Test push** and immediately background
   the app. The Day microphone opens Ambient, which the launcher also scripts.
   Expect one alert on the originating phone after the 12-second scripted reply.
   Tap it, select the completed result in Notifications and confirm **Your native
   push test is complete.** in Conversation. Check that the result is read.
   Repeat from the other phone. An `accepted` line confirms
   provider acceptance only. Verify display on the device itself.
4. Stop the launcher with Ctrl+C to discard the database, then remove the
   staging route. Each run starts with fresh invitations and registrations.

## Verify and troubleshoot

- In `backend/`, run `uv run --extra dev --extra eval python -m pytest tests/test_assistant_delivery.py`
  for the offline simulator and provider adapters. Run
  `uv run python -m scripts.check_assistant_commands` with Docker for concurrent
  Postgres workers and an account switch on one installation.
- In `frontend/`, run `npm test -- assistant-push delivery NotificationCentre`.
  Run Android's `testDevUnitTest` and the iOS `TimeboxTests` suite for matching
  foreground, disabled, stale and switched-login cases.
- In isolated staging, allow one browser and two phones for the same test
  account. Leave a command running and bring a second client forward. Expect
  one in-app result. Repeat with every client in the background and check the
  originating device. Repeat with each preview level and a private command.
  Answer on another device and check withdrawal. Try an old Undo after editing
  the target. Sign out, switch accounts and test a delayed tap on cold launch.
  Check the saved item and the authenticated inbox after each action.
- An unavailable switch means the client or server lacks provider configuration
  or support. Check permissions, the Android channel, the signed iPhone profile
  and the browser subscription. An expired address is retired. Explicit temporary
  rejection allows up to two further attempts after five and ten seconds.
  An ambiguous timeout is never automatically replayed. Delivery cannot rerun
  a command. Turn off `TIMEBOX_ASSISTANT_PUSH` to pause external sends while
  keeping the bell, background work and stored results available.
