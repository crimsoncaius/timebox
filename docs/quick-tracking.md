# Quick Tracking

With [background Assistant](adr/0040-background-assistant.md), a server-hosted
interpretation uses the Quick Tracking request ID for replay. A saved Habit tick
retains its original Undo route. A timer that still needs confirmation or the
device journal must finish through the existing client flow. A completed
interpretation alone is insufficient evidence that a timer started.

If the model returns an invalid interpretation, use **Retry** on the original
phone. Each retry checks the saved failure revision and reuses the request ID
and capture time. Reconnecting alone never resubmits the failed interpretation.


On the single-user web app, open **Quick Tracking** in the header. Type one
activity, a time range, or a stop command. **Apply tracking** saves the change
immediately. Moving the same running activity's start earlier into a gap keeps
its block ID, notes and plan link. An earlier start can replace recorded time. A range with an end
must fit in a gap. Interpretation requires a connection. Once interpreted,
the activity journal keeps pending changes on this device until they sync.

When a live reply arrives, web checks for changes to the affected time.
If someone stopped or switched on another device while Quick Tracking was
checking the command, review Day and submit a fresh command if needed.
The journal checks the original request time and revision again when saving
and replaying delayed commands. Web keeps the local save time separately
from the submission time. A change already saved offline can still record
the time before a later switch or stop.

Web, Android and iOS send `ambient_v1`. Older requests use the same
interpretation policy. This flag controls whether a handoff can include a destination.
Web keeps the submitted text available for clarification. If the request
belongs in Assistant, the command bar tells you where to continue and leaves
the activity journal unchanged.

Use **Undo** while the confirmation is visible. If another edit changed the
affected time, inspect it in **Day**. If the reply to **Change type** is lost,
the app checks the running activity before it allows Undo or another type.
A saved type change makes the original Undo unavailable. Undo preserves the original receipt in
**Assistant → Review**.

## Quick Habit Undo

On Android and iOS, Quick Access can tick or untick one Habit for today when
immediate changes are enabled. **Undo** restores the same Task, Session Task
or Checklist Item. Undoing a completion also restores its prior status,
blocking reason, reminder and removed Planned Blocks. If completing the Task
stopped its recording, the recorded time stays saved and the timer stays stopped.

To verify, complete only Session 3 of a weekly quota. Plan Session 1 for later
today and start recording it. Remove a session through Quick Access, tap
**Undo** and reload. Session 3 should have its original completion time.
Session 1 should still be planned and running. Repeat with a scheduled Habit
and add a plan to its reopened Task from another device before tapping **Undo**.
The app should report a conflict and leave the Task open with the new plan.

The [API tests](../backend/tests/test_quick_habit_undo.py) also cover retries
of `POST /assistant/quick-tracking/{request_id}/undo` and a changed Reporting Day.

## Task Type selection

With `SUBQ_API_KEY` configured, a [single SubQ Snap 1.3 call](../backend/app/services/quick_tracking_fast.py)
can handle an immediate start, switch or stop on web, Android and iOS. It
receives the message, the running Task Type if present, and all active saved
paths except `unspecified` (1–254 choices plus a no-match option). It decides
the action, whether it can be applied immediately and which Task Type fits.

The action and simple handling each need at least 80% confidence. Starts and
switches also need a saved path at 50% or higher. A stop requires a running
timer and ignores the type score. Accepted commands use the original command
time and skip both the separate cloud owner call and the Tracking Agent.
The client still applies the result through the activity journal. Retrying
the same request ID reuses the stored interpretation.

Explicit naming, Task links and edits go to the full interpreter. A missing
or oversized catalog, low score, no match on a start, invalid reply or timeout
(1.5 seconds) also falls back. A declined call adds its latency to that path.
Once routing selects tracking, a separate [SubQ classification](../benchmarks/task-types/quick-tracking-cloud.md)
runs alongside the Tracking Agent. That classification uses the raw choice
without a cutoff. No match uses the saved `unspecified` type. If classification
is unavailable or the neutral type is missing on a no-match, the agent's
saved path stands. This flow never creates a Task Type.

To verify, start a workout, switch to lunch and stop. Compare the confirmation
with the saved Blocks. A direct result has `validation.interpreter=subq-snap-1.3`
and one model call. For starts and switches, `validation.task_type_source`
records `subq` or `specialist`. Repeat with a named block to check the full
interpreter. Manual tracking and picker recommendations are unchanged.

## Quick routing

Android and iOS run Q1 on the phone. Opening Quick starts loading the bundled
model in the background. Each new eligible request gets up to 150 ms for a
prediction. Quick sends the owner and confidence or a fallback reason with
the usual request. Retries reuse the original request. The command still
travels to the API for interpretation, history or handoff, so Quick needs
a connection.

The mobile tokenizer handles printable ASCII up to 256 characters and 22
content tokens. Repeated spaces, special tokens and unsupported text fall
back without truncation. Android skips inference in a 32-bit process, on a
low-RAM device or with less than 300 MiB above the low-memory threshold.
iOS requires at least 3 GB of RAM. Both use one inference at a time.

Explicit page navigation takes priority. The API accepts a [phone model](../backend/quick_owner/README.md)
suggestion (`quick_owner_v1`) only for a known owner with at least 99% calibrated
confidence and no running timer. A local clarification or handoff skips the
tracking shortcut and interpreter. A local tracking prediction can still use
the single SubQ call. The API image contains no Q1 model or inference runtime.

When the shortcut defers, the usual owner policy applies. Without an accepted
phone prediction, SubQ routes the request using the current activity label
if a timer is running. If SubQ selects tracking
below 80% confidence, Quick asks for clarification. Other valid SubQ winners
stand. If SubQ cannot return a valid answer, the Tracking Agent handles recovery.
The owner decision cannot save anything. Tracking interpretation, Habit decisions,
confirmation and Undo still use their existing rules.

With the model installed, submit “Only for the next forty minutes” with no
running timer. Check that Quick asks for clarification, the journal stays
unchanged and the hosted event shows `source=phone` and `cloud_called=false`.
Repeat with the model loaded. On Android and iOS check the [PostHog event](posthog.md)
for `model_was_warm=true`, the same `model_init_ms` and a fresh `inference_ms`.
A timeout captures only the scoring time observed before fallback. The phone
does not wait for a late result to collect metrics.
Submit “Track café” to check that unsupported input goes to SubQ. With a running timer, submit “Stop tracking” and check the
[owner event](posthog.md#recorded-events) on a hosted account. A direct stop
reports `policy=quick_fast_v1`. The fallback router reports `active_timer`.

## Android account with ChatGPT

[Connect on the phone](assistant.md#use-a-chatgpt-plan-on-an-android-account). When the full interpreter is needed, Timebox sends the activity context to this phone, validates the result and saves confirmed entries through the normal journal. The ChatGPT connection does not transcribe audio.

## Local ChatGPT plan

With [local ChatGPT mode](assistant.md#use-a-chatgpt-plan-locally), the full interpreter uses the selected model to interpret the activity and timing in one structured tool call. Activity Tracking must already be enabled. For an isolated development database only, use `ACTIVITY_TRACKING_DEV=true` when launching the API. The plan does not transcribe audio. On Android use **Type activity** or Android speech recognition.

## Android capture

The Quick Settings tile and default digital assistant open the same voice capture.
The microphone starts automatically. The listening waveform responds to microphone
levels when available. An undisputed final transcript submits immediately.
Before submission, **Cancel** or **×** discards the recording. **Type activity**
also cancels recording and opens the keyboard in the same panel. Silence offers **Retry**.
During interpretation and recording, the panel shows progress without exposing
the transcript. Once the result appears, use **Show steps** to inspect the
completed operations. Permission denial, unavailable recognition, and model failures
keep an explicit retry/text path. Leaving via Home or Back stops the mic and requests a
final result; switching to typing or rotating cancels capture. A retained draft never
executes automatically after restart or reconnect.

Android uses [Quick routing](#quick-routing). While waiting for SubQ, the API
can start tracking interpretation in parallel. A redirect discards that result. The server verifies the original Quick
request ID and text before handing off to a page specialist or Internal. Explicit
“Ask Timebox” skips tracking and goes directly to a new Internal conversation.

Live starts, switches and stops can save with Undo. In [Assistant confirmations](assistant.md#assistant-confirmations), select **Always ask** or disable **Start or stop tracking** in **Custom**. Recorded time and Habit updates have separate controls. The server checks the current policy again at execution.
Android requires confirmation for historical changes and checks the activity
snapshot before recording. Retries reuse the journal identity. The server checks
the operation against the stored interpretation; the journal protocol does not
carry separate proof of the confirmation tap.

Quick Tracking and both Assistant microphones use cloud transcription on
Android 13+ with a secure, authenticated connection. Recording starts after system permissions.
Turn off **Cloud transcription** in **Settings → Quick Tracking & voice** to use Android speech.
Saved cloud opt-outs and older phone-only personal vocabularies stay on Android speech.
Android speech recognition handles older devices and unconfigured connections.
Android's default service may process audio and vocabulary online. With
no network, Timebox prefers an installed on-device recognizer where available.
Submitted speech can fall back to the encrypted account store if cloud transcription was allowed and neither recognizer returned usable words. Open [Saved on this device](assistant.md#saved-on-this-device) to retry transcription or discard the recording. Ordinary dictation does not enter that queue. Quick Tracking keeps its original time when a connection fails. Check any uncertain recording against Day before retrying. Interpretation requires a connection.

Cloud transcription supports English through your Timebox server.
Configure `OPENROUTER_API_KEY` on the backend only. Account builds use the
signed-in planner's bearer session, not a shared key. A recording cannot move
to another session. Only legacy single-user builds also require `API_KEY` on
the backend and the HTTPS server address and **Timebox** key on Android.
The authenticated `POST /assistant/transcribe` route sends audio
and hints to Microsoft MAI-Transcribe 2.5 via OpenRouter. This may incur charges. It requests
providers that deny data collection, not a guarantee of zero retention.

Timebox captures one in-memory recording (16 kHz mono PCM16), finishes after
two seconds of quiet or an explicit stop, and rejects recordings that reach 30
seconds to avoid executing a truncated command. Where supported, Android's on-device recognizer receives the same
frames in parallel. Its final result is the backup if the cloud request fails.
An inline notice explains when the phone supplied the transcript. A protected recording requires an explicit **Retry cloud transcription** on the originating device. This retry skips audio analytics. Cancel to discard it. Existing history rules still apply to submitted text.

Timebox suggests built-in terms such as “Timebox” and “Battle Plan” on Android
13+. **Personal voice hints** optionally adds recent activity names, Task Types,
linked task titles and, for dock commands, visible task or Habit titles. Up to
40 terms go to the selected services, never notes or descriptions. Personal hints default
off. Changing the transcription service clears personal hints. In account builds,
cloud transcription resets to on and hints to off when the app process restarts or the
planner session changes. In legacy builds they reset on server or key changes.
Hosted accounts with [analytics](posthog.md) enabled export successful cloud
recordings and transcripts to PostHog.

For Android's up to five alternatives, the first transcript wins unless a close-scoring alternative joins
two words into a known name (such as “time box” → “Timebox”). Personal names
require an explicit cue like “task” or “called”. Missing scores keep the first
result. Quick Tracking sends automatically, but [Ambient voice commands](assistant.md#voice-commands)
require a tap on **✓**. Before sending, Timebox checks the cloud and on-device readings for
conflicting start/stop verbs, negation and times (for example, 15 vs 50 minutes).
With Android alone it checks plausible alternatives and suspicious stop commands.
A conflict prompts you to repeat or type instead of changing your day. This is a
guardrail, not a guarantee: a second reading may be unavailable or both can be
wrong. The Assistant composer still lets you edit the preferred transcript.
See the [recording sheet and offline benchmark](experiments/voice-benchmark.md).

Older clients that request Assistant handoffs receive the original
`assistant` flag without a page destination. Replaying a stored request
returns the saved interpretation without running the model again.

For a command like “Track writing blog named Weekly Wrap”, Quick Tracking
accepts “blog” as “block” only immediately after the selected activity name
in an explicit tracking command. It keeps the original transcript for review.
A simple “since 11:40 PM” later than the request's local time is rejected as
future rather than being moved to yesterday. For simple commands like
“I’ve been reading since 3:30 PM” or “Start tracking writing at 2:05 PM”,
if the selected activity matches,
Timebox reads the AM/PM clock directly and validates it in the Reporting
Time Zone. When the interpreter identifies a relative time and the command
has one clear numeric duration such as
“10 minutes ago”, Timebox calculates the seconds from the transcript.
Multiple durations, dated requests and intervals use the normal interpreter.

On Android and iOS, the first command after launch uses server time, adjusted
for the time spent waiting for the initial sync. If the phone cannot sync,
it keeps the words for review. Reconnect and send a new command. Retrying a
submitted command keeps its original time. If the server reports that the
command time is ahead, check the device clock before sending a new command.

Results live in Assistant → Review alongside conversation results.
Unsynced local actions appear separately until the
canonical journal transaction creates their account-level receipt. Rejected and
superseded operations must be inspected rather than reported as successful sync.

## Review and correction

Each row shows the recorded category/name, Started at (or Stopped at), and the
spoken request. Details preserves the original receipt and links to Day.
Looks right acknowledges that displayed revision without changing tracking.
Save correction applies the edit and acknowledges its resulting revision in one
transaction. Reviewed items remain inspectable and correctable.

A start correction edits category, optional name, and start time only, preserving
any eventual end from later tracking. A stop correction edits only stopped time,
preserving its activity's start and identity. If a stop removed its affected
record, or the record is split or running again, correction is unavailable and
Day provides recovery. Overlaps, future times, and stale revisions are rejected;
moving a start later leaves the preceding gap intact. Older receipts can be
corrected on their actual dates. The existing time field handles Reporting Time
Zone conversion and asks which occurrence to use during repeated local times.

Review corrections require connectivity and a synced local journal. Failed
validation preserves an editable draft. A lost reply preserves the exact
operation for explicit Retry; fields are locked until its outcome is known.
Closing an edited draft asks before discarding it. Neither a retained draft nor
reconnecting automatically applies a correction. On web, a pending change made in
any tab syncs before Review saves. If it cannot sync, nothing is reviewed. Unsynced quick tracking remains
in the existing durable activity journal and cannot be marked reviewed early.

## Setup

Open Settings → Quick Tracking & voice → Set up. Add the Quick Settings tile and select
Timebox as the default digital assistant. Setup opens Android's digital assistant
settings and verifies the assigned role on return. Android 36 exposes the role
but rejects `createRequestRoleIntent(ROLE_ASSISTANT)` as not requestable.
The tile works independently
of the assistant role. Locked-device tile invocation requests unlock first.

On supported Samsung devices, also select Settings → Advanced features → Side
button → Long press → Digital assistant. Selecting the default assistant alone
does not replace a side-button assignment to Bixby or the power menu. Check gesture
navigation's assistant gesture setting as well; menus and support vary by model
and One UI release. A stock Android emulator cannot validate Samsung hardware
button dispatch. Speech recognition availability and network requirements depend
on the installed recognition service; the assistant role does not provide speech
transcription by itself.

Platform references:

- [Android assistant role](https://developer.android.com/reference/android/app/role/RoleManager)
- [Assistant eligibility](https://developer.android.com/reference/androidx/core/role/RoleManagerCompat)
- [Quick Settings tiles](https://developer.android.com/develop/ui/views/quicksettings-tiles)
- [Speech recognition](https://developer.android.com/reference/android/speech/SpeechRecognizer)
- [Samsung digital assistant](https://www.samsung.com/us/support/answer/ANS10001575/)
- [Samsung side button](https://www.samsung.com/uk/support/mobile-devices/how-to-customise-the-side-button-with-new-features-on-your-galaxy-phone-and-tablet/)

## Implementation sources

The current uncommitted `codex/tracking-review-lab` implementation supplied the
concurrent d1-ultra activity/timing prompts, conditional GLM extraction, and strict
Today/no-future rules. Only its interpretation code was extracted; its isolated
SQLite timeline, fixture UI, comparison tools, and Undo stack are not shipped.
`codex/prototype-review-location` selected Assistant Review (commit `361d1f56`).
Production review components were reused from `709b0064`, with quick tracking
integrated through Android's existing offline activity journal.

Request arrival fixes effective “now” and relative arithmetic. Start-time
correction to a later time preserves the gap; earlier tracking replaces recording
onward, and an earlier Stop removes recording onward. Ordinary continuation
preserves its original start. A local activity change during interpretation
requires Retry. New application of an interpretation is limited to fifteen
minutes and the same reporting date; already-journaled actions can sync later.

## Validation

Backend tests cover interpretation routing, time zone/DST boundaries, failed
extraction, stable operation identities, corrections, and receipt atomicity.
To check [delayed replies](../backend/tests/test_delayed_quick_tracking.py),
open the same planner in two separate browser profiles. Start one
activity and confirm both profiles show it.
Hold the first profile's Quick switch reply. Stop tracking in the second
profile, then release the reply and reload both. Check that the original
recording keeps its ID and end time. Repeat with a Quick Stop in the first
profile and with a later Quick switch in the second. The later switch should
keep its ID and start time, with no Undo for the declined command.

Android unit tests cover continuation versus start correction and durable
offline execution/restart. The opt-in `QuickTrackingEntryTest` uses a final speech
recognition callback against an isolated live backend; it verifies automatic
submission and persistence, not acoustic recognition quality. Run it only on an
owned review emulator with microphone permission and the isolated backend set:

```powershell
python scripts/android-emulator.py gradle TOKEN connectedDebugAndroidTest `
  "-Pandroid.testInstrumentationRunnerArguments.class=com.timebox.android.ui.assistant.QuickTrackingEntryTest" `
  "-Pandroid.testInstrumentationRunnerArguments.liveQuickTracking=true" `
  "-PreviewApiBaseUrl=http://10.0.2.2:12096/"
```

Validated on 2026-10-24: 427 Android unit tests; 64 focused backend tests with two
existing skips; the live recognition-callback instrumentation test; live d1-ultra
now/extract/future requests; system tile add/launch; assistant selection in Android
Settings; assistant key and bottom-corner gesture dispatch; and native Review
correction with the original receipt preserved. Android 36 Google Play emulator,
not Samsung hardware. Acoustic transcription remains dependent on the installed
speech service and was not covered by the injected final-recognition test.
