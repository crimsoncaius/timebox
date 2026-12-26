# Timebox Assistant

Web, Android and iPhone stream conversations from the existing FastAPI backend. Conversations
and response attempts are captured in the application's database without
automatic expiry. All three clients can reopen saved Assistant Conversations.
The LangGraph runtime allows up to five read rounds, then proposals, then a
tool-free answer. A Task proposal can accompany a Tracking proposal, or a local Planned
Block proposal on clients that negotiate grouped changes. Each kind can
appear once. Other proposals stand alone.
Independent reads in one round run concurrently (`ASSISTANT_READ_CONCURRENCY`,
one at a time on SQLite); results keep request order (ADR 0024). No reads can
follow a proposal; tool validation failures also consume their allowance. Each
call is checked against the remaining tools on the server.

## Leave a page while Assistant works

After a connected server accepts a command, you can close the Assistant, switch
pages or close the app. Open the activity ring to inspect queued and running work,
stop a command or confirm **Stop all**. Starting a new conversation leaves accepted
commands running. Up to three independent commands can run for the account
across devices. Later requests can finish first. Each answer stays beside
its question. **Earlier response ready** jumps back to a result above you.
You can keep typing while work runs.

A follow-up such as “Actually make it 7” waits for the earlier request.
Name the item if several requests could match. If the item changed, review
the new proposal or dismiss it to keep the current version.
Dictation in Conversation still edits the draft until you press **Send**.

Results appear in the app. A brief card offers **View** or **Read more** and
**Undo** when the saved effect supports it. It normally disappears after five
seconds. Open the bell to find the result again.
For alerts while away, open **Settings → Notifications → Assistant alerts** on
each supported device. **Show previews** defaults to **Summary only** across
your account. Choose **Hidden** to hide the type of result or **Full details**
to include the request and a short excerpt. “Don't notify me” suppresses both
the card and system alert. You can still find the result in the bell and
conversation history. See [setup and delivery limits](assistant-delivery.md).
An interruption before server acceptance can still require resubmission.
Phone-dependent ChatGPT turns need the original connection. Check Assistant for
a saved result before retrying an interrupted request.

The streaming message and Quick Tracking endpoints accept `background_v1: true`.
An additional message can use `POST /assistant/commands` with a fresh `run_id`,
the original `conversation_id` and the usual message fields. It returns 202 after
acceptance. `GET /assistant/commands` returns active and undelivered commands.
`GET /assistant/commands/{run_id}` reconciles one identity even after delivery.
POST to that path with `/stop` or `/delivered` appended to request cancellation or
acknowledge presentation. See [worker startup, safe pause and recovery](adr/0040-background-assistant.md).

## Notifications

Open the bell in a page header. On the web, the panel sits beside your workspace.
On Android and iPhone, Notifications opens above the shortcut bar. The gear opens
the existing settings. The bell shows the unread count. A dot means you have read
everything and a decision is still pending.

- **Running** lists current and queued work. Choose **Edit** before a queued
  command starts, **Stop** for one command or **Stop all** for the displayed set.
  A failed prerequisite can be retried or revised. **Cancel all** cancels the
  requests waiting on it.
- **Needs attention** keeps questions, reviews and failures available until you act.
  Choose an answer, type a reply or cancel the question. **Review** opens the
  matching conversation so you can inspect the proposed changes before confirming.
  Expired requests explain what changed. **Try again** starts a fresh request.
- Completed results appear by day. Tap a result to see the affected item or open
  its conversation. **Details** lists individual targets for a grouped result.
  Use Back to return. **Undo all** checks the full set again. If a later edit
  prevents a full reversal, independent tasks or unlinked blocks can be selected
  individually where safe. **Undo selected** affects only those rows.
- **Resolve remaining** on an approved partial plan lists only the tasks that
  still need a time. Open a task to finish planning it. The existing bookings
  keep their original Undo and are never submitted again.

A banner disappearing leaves the result unread. Viewing a row for about a second,
interacting with it or choosing **Read all** marks it read. Read state syncs across
your signed-in devices. Swipe a completed result away on mobile or choose
**Dismiss** where available. **Clear completed** removes only completed entries.
Completed results stay available for 30 days unless you dismiss them. Clearing
notifications keeps saved changes, conversations and Change History intact.

### Saved on this device

The bell lists unsent commands separately from work Timebox has accepted. **Waiting for connection** means only this device can submit the command. Edit or cancel it here. Keep the original device signed in and open Timebox again to reconnect. Sign-out offers to discard unsent commands and recordings. Accepted work can finish while you are away.

On reconnect, Timebox checks for a receipt using the original ID. A saved receipt takes precedence over an offline edit. The original reporting day, clock, activity and provider are checked before submission. Review any change of day or activity, and confirm a deletion target. An expired read can be asked again. For time-sensitive commands, specify the intended date and time when reviewing. Recovered commands require confirmation before planner changes.

On phones, submitted speech can show **Pending transcription** when permitted cloud transcription and the on-device fallback could not return words. **Retry cloud transcription** checks speech settings again. Review the text before sending. Transcription replaces the protected recording. Cancel discards the recording. Ordinary dictation stays a draft. Phone-only speech never automatically switches to cloud transcription.

### Recover a command

**Check status** looks for a saved result before another attempt. If the status is still uncertain, inspect the current planner. Use **Review conflict** to change a request after intervening edits, or **Reconnect** to restore access. Using a different provider requires an explicit choice. A limit or a large retry asks you to review the request first.

Related failures share a heading. **Retry all** asks for confirmation and checks that every selected failure is current and eligible. **Cancel all** removes the outstanding failures. A cancelled prerequisite also stops commands waiting on it. Saved changes keep their own Undo actions.

## Use a ChatGPT plan on an Android account

The account build can run Assistant and Quick Tracking with the phone’s own ChatGPT connection. The phone needs internet access to OpenAI and an updated Timebox account server. The computer can be off. Leave `LOCAL_CHATGPT` off on that server. Deploy the server before installing the updated app. The HTTPS proxy must support WebSocket upgrades on `/assistant/device-turn`, forward the Authorization header and allow a 135-second turn.

1. Sign in to your Timebox account. Open **Settings → ChatGPT plan → Continue with ChatGPT**. The system browser opens OpenAI’s consent page. Approve plan usage within five minutes. The browser tries to open Timebox automatically. If it stays on the return page, tap **Open Timebox** or switch back manually within two minutes. Check that **Using ChatGPT plan** shows a model. If Android closes the app during sign-in, start again.
2. Choose a model on this phone. Sign-in and the model choice are separate for each Timebox account and installation. Encrypted credentials live in the app's no-backup storage protected by Android Keystore. Signing out of Timebox closes access to that account's local storage. To remove the connection use **Disconnect and use Timebox AI** before signing out. Review the grant in ChatGPT if revocation fails.
3. Ask Assistant to read a saved Task. Check a typed Quick Tracking entry, then confirm it and verify the activity appears once. A plan error interrupts the request. Disconnecting explicitly restores the server’s ordinary AI provider for future requests.

Timebox still processes and saves conversations, planner data and change history. Each user request opens one authenticated socket. The server prepares prompts, permissions and tools, and Android sends the necessary context directly to OpenAI using the selected model. Only text and tool calls return over the socket. The server checks tool arguments and owns planner reads, confirmations, writes and undo. When the server has `SUBQ_API_KEY`, Ambient routing and Quick Tracking still use SubQ. The server key pays for these calls. Quick Tracking can send the message, running Task Type and saved Task Type choices to SubQ and resolve a simple timer command without using the phone plan. Chat and summaries use the phone plan. The configured presentation policy and transient retry limits still apply. Plan errors never switch the turn to a server chat key. The Android connection does not pay for transcription or unrelated server features.

Use the [local ChatGPT plan protocol](https://developers.openai.com/siwc/token-sharing-open-source) for personal use. Confirm eligibility with OpenAI before distributing a paid or hosted integration.

## Use a ChatGPT plan locally

For a personal installation on one computer, run the [local web and API servers](../README.md#run-locally) on loopback with one API worker. Set `LOCAL_CHATGPT=true` in `backend/.env` and clear `OPENAI_API_KEY` and `OPENROUTER_API_KEY` before starting. Set `SUBQ_API_KEY` to enable separately billed SubQ routing and Task Type recommendations, or leave it unset to avoid SubQ calls. Keep both servers private. Do not expose them through a tunnel or remote proxy. The account server rejects this mode.

1. Open **Settings → Connection → Continue with ChatGPT** on the same computer. Allow the sign-in tab and approve plan usage. Timebox listens temporarily on a random loopback port.
2. Return to Settings and choose a model. The first model in the account's visible catalog is selected initially. **Manage usage** opens ChatGPT's usage settings.
3. In Assistant, ask for a schedule suggestion. Each turn can use multiple calls. Messages, planner tool results and conversation summaries go to OpenAI and count against the connected plan. Timebox requests no response storage (`store: false`) and keeps its own conversation history. Usage limits interrupt the request without switching to an API key.
4. Use **Disconnect** to remove local credentials and request revocation. Reconnect to refresh the model list or change accounts. Disable `LOCAL_CHATGPT` and restart with your previous keys to return to API billing.

The connection is shared by local Timebox sessions under the same OS user. The file `~/.config/timebox/chatgpt/connection.json` contains credentials in plain text with owner-only permissions on Unix. Protect it like a password. Disconnecting keeps the installation identifier. Don't run multiple backends against one connection because refresh tokens rotate.

The separate Android single-user build shares the computer’s connection. In the emulator use the host alias `http://10.0.2.2:8001/` (adjust the port to match your API). For a USB-connected Android device with debugging enabled, forward the port with `adb -s SERIAL reverse tcp:8001 tcp:8001` and use `http://127.0.0.1:8001/` in Settings → Advanced. Keep the computer running. Only use a trusted device. Sign in and disconnect on the computer. In Android Settings → ChatGPT plan, select the model for both clients. Android never receives the ChatGPT credentials.

[Quick Tracking](quick-tracking.md) uses the selected model when a typed or transcribed command needs the full interpreter. Voice transcription and automatic classification do not use the subscription. See [OpenAI's local integration guide](https://developers.openai.com/siwc/token-sharing-open-source).

## API key providers

All provider choice and calls live in [`backend/app/ai`](../backend/app/ai/). See [ADR 0038](adr/0038-ai-provider-boundary.md) before adding a model call.

With `OPENAI_API_KEY`, Assistant and the Quick Tracking fallback use direct OpenAI chat
completions. `OPENAI_ASSISTANT_MODEL` defaults to `gpt-6.1-terra`. Quick Tracking
uses structured choices. With only `OPENROUTER_API_KEY`, LangChain's OpenRouter adapter uses `ASSISTANT_CHAT_MODEL` (default
`z-ai/glm-5.3-flash`), then the comma-separated `ASSISTANT_CHAT_FALLBACK_MODELS`
in order. A request that fails with a timeout, connection error, 429 or 5xx
before producing any output is retried `ASSISTANT_MODEL_RETRIES` times (default
one, short backoff honouring `Retry-After`) and then handed to the next model; a
404 hands on directly. Once a request has produced output it is never retried, so
streamed text is not duplicated. Authentication, credit and validation errors are
not retried. Model spans record the model actually used and the attempt count.
The stored attempt records the configured primary model. A response has a
120-second deadline.

Proposal wording is enforced structurally (issue #299, ADR 0024). A tool-free
answer written while the response has no valid proposal is checked for
invitations to confirm, claims of having proposed or prepared a change,
proposal-shaped JSON or a proposal tool name. A violation discards that answer
and makes one corrective call offering only the proposal tools (forcing the
matching one when the reply contained its arguments); if no proposal tool remains
it must answer without the claim. A second violation fails the attempt with "The
Assistant described a proposal but did not create one" instead of completing.
An attempt makes at most `MAX_MODEL_CALLS` (eight) model calls plus at most one corrective call. The latest 20 explicitly acknowledged completed exchanges enter later context verbatim;
older acknowledged exchanges contribute a rolling summary (see Conversation history).
Android acknowledges the previous completed response before sending the next
message. A lost acknowledgement can be repeated without regenerating an answer.

## Answering agent questions

The web and Android Internal Agent and Android Ambient specialists can ask one
question per turn. A question may offer a single choice, several choices, a
ranking, date, time or duration. Type a custom answer in the composer or use
Android voice input. Cancel ends the request without invoking the model. A question never authorizes a change.

Clients advertise `questions_v1` on each message. The standalone `ask_user` tool
ends the run with a `text_delta` containing the prompt and an `ask_user` object
(kind, prompt, options and optional recommended label). The transcript returns
the same object for completed questions. Show controls only on the latest
completed turn in an open, idle conversation. Acknowledge that run, then send
the answer as a new message with `reply_to` set to its run ID and tracking mode
`confirm`. Stale answers return 409. Ambient replies resume the specialist with
the original screen, even after navigation. A handoff to Internal blocks a
second answer while it runs. Once the reply finishes in Internal, the original
Ambient question is answered. A stopped or interrupted reply can be retried.
Reload the transcript and check that answering the same question twice
returns 409.

Both Android agents use the same question controls. Tap a single answer to
send it immediately. For multiple answers, select the rows and tap **Send
selection**. For a ranking, tap every row in priority order, then tap **Send
ranking**. Tapping a ranked row again removes it and renumbers the remaining
choices. The composer stays available for a custom answer.

## Ambient and Internal Agents

Apply migrations through `053_day_action_undo` before updating Android. Downgrade
past 053 is blocked while private Day inverses exist. Downgrade past 052 is
blocked while Ambient conversations exist so they cannot appear in Internal history.
Android keeps one **Ambient Agent** conversation in the background for voice and text
across Day, Battle Plan, Habits, Calendar (Chronicle), Trends, Time Goals,
Recurring, Task Types, Settings and Change History. Each starts a full model
with its own instructions and allowed tools. Calendar, Trends and Change History
are read-only. Battle Plan can propose Task and Project edits or schedule saved
Tasks; Recurring manages series rather than individual Tasks. Settings separates
device preferences from the shared Reporting Time Zone.

In text mode the dock opens a single-line field. Send replaces the shortcuts
with progress and Stop. A follow-up question appears above the shortcuts
without taking focus. Suggested answers appear immediately. Short choices share
a row and long choices wrap. A single choice sends immediately. Multiple choices
and rankings keep their send button. Duration questions without suggestions offer
15 minutes, 30 minutes and an hour. Use **Type reply** for a custom answer or
**Cancel** to end the request and continue planning. Details and Review expand
only the current response in place. The Ambient dock has no transcript view.

For reversible Day saves, the server includes the surviving Planned and Actual
blocks in `block_targets`, with dates and minutes in the reporting time zone.
Android sends a sparkle from the dock to a saved block, the appropriate edge
of the timeline, or the date strip or month header. Tap an offscreen cue to
visit the block. The timeline otherwise stays in place.

After the 900 ms flight, the highlight lasts two seconds for a visible block,
four seconds for an earlier or later block on the same day, and five seconds
for another date. Undo lasts six seconds. The final 500 ms of each interval
is a fade. Holding the cue or confirmation pauses both timers. Android
accessibility settings can extend the intervals. Reduced motion skips the
flight and fade. Older receipts can still offer Undo and use
`planned_block_ids` for local highlights.

Android requests it with `POST /assistant/conversations` using `surface: "ambient"`
and `ambient_v1` in `capabilities`. The account has one Ambient history across
pages. It appears separately from the selected **Internal Agent** chat. The Assistant composer sends `internal_v1`
for both submitted text and dictation. Internal uses the full tool set directly.

With `SUBQ_API_KEY`, Ambient page requests start two SubQ Snap 1.3 calls
concurrently. The first asks whether the current page can handle the whole
request. The second asks three questions together: where the request should go
if not, whether opening a page is enough, and which day it names. The origin
decision takes precedence. “Open Habits” from Day ends with navigation. “Show
me my habits for yesterday” opens Habits for that date. “Tick Reading yesterday”
goes to Habits for a reviewable proposal. Only the selected specialist starts.
It may still escalate on its first call.

Each Snap answer must meet 0.8 confidence within three seconds. Without
`SUBQ_API_KEY`, or when the first decision or the destination is uncertain, the
origin agent handles the request. Navigation also needs a confident day answer.
Only Day, Habits and Time Goals can open yesterday, today or tomorrow. Any other
named date or period, or an uncertain answer, keeps the selected agent. Ambient
page routing never infers navigation from a phrase match. On Day, the first
decision can also select yesterday, today or tomorrow for in-place navigation.
Dates use the Reporting Time Zone at submission. The router cannot grant writes.
The speculative second call can send bounded prior screen references even when
the origin wins. It is cancelled locally when unneeded, but SubQ may still bill it.

**Optional Ambient page routing on Android** is off by default. [Quick routing](quick-tracking.md#quick-routing) runs separately on the API. A single-user Android debug
build with `-PambientLocalRouter=true` and local TS-Ettin 150M model files can
send a score with the request. With both `AMBIENT_LOCAL_ROUTER=true` and
`SUBQ_API_KEY`, the backend can use a confident, eligible score to skip the
first Snap call. A route makes only the combined destination call. A stay starts
the current specialist except on Day, where Snap still checks for date-only
navigation. Missing or rejected scores use the default path.

See the [routing diagram and eligibility rules](design/ambient-and-internal-agents.md#router-contract),
[Android setup](experiments/ambient-routing.md#android-opt-in) and
[routing benchmark](../benchmarks/routing/README.md).

An Internal handoff moves the same run to a new conversation and preserves
the prior chat. Use **Open** on the notification to switch to Internal. See the [design](design/ambient-and-internal-agents.md)
for each specialist's responsibilities and handoff rules.

Only Day and Battle Plan can replace a pending Ambient Task creation draft.
Android pauses the draft while routing. For other owners and navigation-only
turns, `completed` includes `preserve_task_drafts: true` so the draft becomes
available again. This does not reopen a previously suspended draft.

### Assistant confirmations

Open **Settings → Assistant confirmations** under **Assistant & voice** on
mobile, or **Settings → Assistant** on web. The account setting follows you
across devices. **Always ask** prepares changes for review. **Automatic** is
the default for new accounts. **Custom** independently controls creating,
editing, completing and trashing tasks, scheduling blocks, changing recorded
time, starting or stopping tracking and updating habits.

**Pause automatic changes** lasts one hour. You can resume sooner.
**Ask before making changes** applies to one conversation. A command retains
its original restrictions and checks for stricter settings just before saving.
Enabling Automatic leaves earlier reviews pending.

Expanded saves require the [rollout switch](adr/0040-background-assistant.md#operations)
and a compatible client. Eligible changes must be reversible, clear and affect
at most five items across the request. Larger groups require review. Review
recurring series, settings, external actions, permanent deletion and changes
that stop a timer as a side effect. Internal handoffs require confirmation.
Unsupported combinations may need a revised request. For supported task and
block combinations, review the complete list in Notifications before choosing
**Apply all** or **Dismiss**.

### Day actions and Undo

Android advertises `day_ranges_v1` on Day messages. When a new Planned Block
needs a time or duration, Day can return `ask_user` with kind `time_range` and
a `draft` containing its name, reporting date and start and end minutes. A range
fits within one day, with 1440 representing midnight at the end. Older clients
and other specialists keep the ordinary question schema.

The draft lives in the question and does not count toward planned totals.
Drag its center to move it or either edge to resize in five-minute increments.
Tap Start or End to expand the hour and minute wheels inside the question.
Swipe or tap an adjacent number to adjust by an hour or five minutes.
Start moves the range while preserving its duration. End resizes it.
Tap the active field or use Android Back to collapse the picker.
A read-only pill shows the duration, which follows the chosen times.
The time fields also work from another date. A persistent
cue above or below the visible timeline, on the week strip or beside the date
jumps to the proposed interval. Conflicts use the target day's plan. **Find next
slot** changes the preview only. **Schedule** sends the chosen `selected_range`
as part of the reply. An immediate save must match the selected name, date and
interval or the transaction rolls back to review. Dismissal writes no block.

When answering a Day question, Android and iOS keep the `confirm` wire mode and send
`continue_day_scheduling: true` only if immediate saves remain enabled.
The server checks the stored permission from the previous question at every
turn. For replies processed by the model, only a single new Planned Block
can save this way. Choosing a free slot leaves the original block in place.
Cancelling, switching to Always confirm, or replying without the flag ends
this permission. Older clients and servers keep the review flow.

On Android and iOS, a Day question marked `direct_actions` can apply the
selected option without a second model call only when the answering client
sends `day_option_actions_v1`. A client that resumes without this capability
uses the ordinary question flow above. Moving or removing an existing Planned
Block then requires review. Before saving a direct option, Day checks the
selected block against the original read. A corrected recording or a changed
Supporting Note on a Planned Block marked for removal requires review. Older
options that cannot verify the original recording or note also require review.
Moving a block preserves a newer note, including through Undo.

A bound duration answer sets an existing block's total length unless the question
asks how much to extend or shorten it (`change`). Durations count elapsed minutes,
including when the clocks change. A plan that wall-clock minutes cannot express is
saved with exact instants. If the start occurs twice, Day asks which one before
saving. A skipped start or a duration past midnight also returns to the model.
Recording choices use the exact 24-hour times on the button. `end_minute: 1440`
means midnight at the end of the day.

Android sends `day_actions_v1` on Ambient messages from Day. When Day owns
the response and `tracking_mode` is `review_later`, the server can save
reversible plan edits, Ready to Plan placements, ordinary Task changes, live
tracking, gap backfills and corrections to ended recordings. Related plan
edits can use one ordered `plan_sequence`. A plan sequence or Task set saves
together and has one Undo. Mixed Task and tracking changes, consequential
linked changes, imported meetings and Task Type Recommendations still need
review. The shared [Task Type resolver](adr/0033-shared-task-type-recommendations.md)
uses the same `SUBQ_API_KEY` and Snap 1.3 as routing. If classification fails,
Day shows a review. A valid no-match can save an unclassified block.
See [ADR 0034](adr/0034-day-ambient-actions.md) for the boundaries.

For a relative change such as “extend Lunch by ten minutes”, Day can send
`resize_planned_block` with a signed `delta_minutes`. The server adjusts the
saved end of that block, including any earlier move in the same sequence.
An overlap stops the change and identifies the conflicting block and interval.
For a completed recording today without AM or PM, Day uses the only elapsed
interpretation when one exists. Explicit times take precedence.

A direct save returns a `tracking_result` event and no review card. Plan, Task
and historical recording receipts include `action=day`, `message` and
`undo_available`. Live tracking keeps its existing receipt. Use **Refresh
the previous response** or `GET /assistant/tracking-results/{run_id}` after
an interruption. Avoid resending a command whose outcome is unknown.
`POST /assistant/runs/{run_id}/undo` returns the same result on retry and
refuses to overwrite newer edits. Undoing Task creation moves it to Trash.
Older clients retain the existing proposal and live tracking behavior.

## Voice commands

Both Android microphones use the [voice capture settings](quick-tracking.md#android-capture),
including cloud transcription with automatic on-device fallback and optional personal vocabulary. If the readings
disagree about a time, negation or start/stop action, the dock asks you to repeat
instead of sending. Dictation inside the conversation stays an editable draft.

Tap the microphone beside the Android shortcuts or in the Day planning header
to record. Captions show interim words when available. Tap **✓** to finish and
send the final transcript to Ambient, or **×** or **Back** to discard it. If
recognition ends first, the transcript waits for **✓**. Silence and errors never
send a command. By default, cloud transcription can process audio before you
confirm. Voice messages include `input_mode=voice` and `screen` with the page,
displayed dates and available ordered rows from when listening started.

To type instead, hold the idle microphone, drag up to **Text** (down from the
planning header) and release. The conversation opens with the keyboard ready.
Timebox remembers this choice for this planner on this device. Repeat the gesture
on the keyboard button and release over **Voice** to restore the idle microphone
without starting a recording. Releasing elsewhere leaves the mode unchanged.

After sending from the shortcut, the compact panel shows the request and live
steps. Each checkmark means that operation completed. Preparing a change does
not mean it was saved. A saved Day move shows the previous and new times,
with **Undo** while available. **Show steps** expands the action history and
keeps the panel open while you inspect it. Steps stay in memory for the current
conversation and are not restored from the server.

The dock streams the current reply. **Details** expands that reply in place.
**Open** follows a destination or an explicit handoff to the Internal Agent.
**Review** opens proposed changes for confirmation without applying
them. Dismissing captions after sending does not cancel the request. Use Stop
to cancel. An Ambient redirect can navigate while the response is still streaming.
A correction can replace a single pending Habit review. Undo can propose an
untick for a verified single completion made on its Habit date.

On older clients without an Ambient specialist, the legacy command
router still applies. With direct OpenAI configured, `SUBQ_API_KEY` enables a bounded decision for
simple navigation and single-Habit commands. Confidence below 0.8, an invalid
choice or a provider failure sends the command to the configured OpenAI model.
Complex commands go directly to that model. The full Assistant handles requests
outside the command router's scope. Timebox validates Habit changes against
live records and stores the result of confirmation.

## Conversation history

**Conversation history** opens saved conversations, newest first. It restores
submitted messages, partial and stopped attempts, Assistant Cards, and proposal
states. `GET /assistant/current` returns the selected conversation ID or null.
`POST /assistant/current` creates a conversation if needed and negotiates client
capabilities. Web and Android load the server selection on open and check the
transcript before a follow-up. Resuming a conversation selects it across devices.
Quick Tracking audit entries are excluded from this selection. Each message can
specify the capabilities supported by its sending client.

`GET /assistant/conversations` accepts `limit` (1–50, default 20) and a
`before` conversation ID from the returned `next_before` value. Each entry has
a title from the first message, a preview from the latest message, and timestamps.
`GET /assistant/conversations/{id}` returns the transcript, including for closed
conversations. `POST /assistant/conversations/{id}/resume` reopens the same
conversation and returns its transcript. Use `include_ambient=true` to include
Ambient and `archived=true` for archived conversations. The list indicates
running work and outstanding decisions. **Continue in conversation** copies
the selected completed Ambient exchange and its saved context into a new chat.

New conversation and Archive leave accepted work running. Restore an archived
conversation to return to it. Confirming Delete stops unfinished work in that
conversation, discards pending proposals and hides the conversation. Saved
effects remain in the planner. These actions use
`POST /assistant/conversations/{id}/control`.

For conversations without background commands, **New conversation** and
`DELETE /assistant/conversations/{id}` close the conversation and stop its
active reply. While a live worker is stopping, resume returns 409. Once the
worker stops or its lease or stop grace period expires, resume keeps the saved
partial answer and allows a new message. It never restarts the reply.

Closing a conversation cancels pending Task and Planning proposals and
dismisses pending server reviews for Habits, Time Goals, settings and workouts.
These results survive reopening, so a delayed confirmation cannot save the
old change. Applied receipts remain available. Selecting an already-open
conversation keeps its eligible reviews available for confirmation.

Historical Tracking Proposals are read-only. History shows the saved Review later
execution outcome when available. Android, iOS and Web restore Task, Planning,
and Habit, Goal or Setting proposal reviews and their server results. Saved
device-setting proposals are informational because the server has no device
execution receipt.

When conversation context exceeds 20 acknowledged completed exchanges, the
backend summarizes the older questions, answers and displayed read scope in
batches of up to eight exchanges per turn. The summary is limited to 3,600
characters and precedes the recent verbatim exchanges. A failed or timed-out
summary leaves the previous summary in place and retries on later turns. Set
`ASSISTANT_SUMMARY_MODEL` to choose a model for the configured provider for this tool-free call.
It defaults to the chat model and has a ten-second limit within the shared
response deadline. The summary is scoped to one conversation. See
[ADR 0025](adr/0025-resume-assistant-conversations.md).

The Android composer can dictate text into the draft. Review or edit the draft
before tapping Send. Answers render Markdown headings, lists, inline and block
code, web links, and simple tables.

## Quick Tracking

The Quick Settings tile and system assistant gesture start the same microphone-first
overlay. **Type activity** cancels speech capture and opens a text field.
Speaking submits a final transcript automatically. Typing uses **Record**.
Say **“Ask Timebox”** followed by a request to go directly to Conversation.
On a compatible backend, the overlay can also route questions, broader changes,
and mixed requests to Conversation automatically.

| Voice request | Where it goes |
| --- | --- |
| “Start tracking writing” or “Record reading yesterday from 3 to 4 pm” | Quick Tracking records one activity through the journal. Assistant Review retains the command and result. |
| “What am I tracking?”, “What overlaps that interval?”, or “What counted toward my writing goal?” | Conversation reads saved activity and reports the answer. Chronicle and routine calendar questions work the same way. |
| “Schedule both Ready to Plan tasks tomorrow” or “Change that Planned Block to writing” | Conversation prepares a Planning Proposal for confirmation. |
| “Mark the draft in progress” or “Read the draft’s full description” | Conversation uses the same Battle Plan reads and Task Proposals as typed requests. |
| “Create a weekly gym routine” or “Count two training sessions today” | Conversation reviews recurrence, backfill, Habit, or Time Goal changes using the ordinary proposal cards. |
| “Stop tracking and complete the draft” | Conversation handles the whole request and presents the relevant confirmations. |

A routed request opens in the main app, after unlocking when necessary. Replies
and confirmation controls are shown in Conversation. Activity Tracking continues
while the Assistant handles broader requests unless the user confirms a change
to it.

Commands can name a Block with wording such as `block named "First draft"` or
link a Battle Plan Task with wording such as `for task "Write release notes"`.
A link requires one eligible existing Task with that exact title. A closed
interval such as `Reading yesterday 3–4 pm` records one ended Actual Block
where the timeline is vacant. Start, Switch and Stop commands that name a
single effective time can reach back to Today. The success feedback offers
Undo while the affected activity revision still matches. See
[ADR 0030](adr/0030-quick-tracking-uses-the-journal-for-history-and-undo.md).

The API checks direct navigation and eligible phone predictions first.
For a simple live start, switch or stop, one SubQ call can choose the action
and Task Type without invoking the Tracking Agent. If more interpretation
is needed, the agent uses Assistant's chat provider and retry policy. It can
run alongside cloud routing and returns a structured activity and timing
decision. A redirect discards the tracking result. Web keeps the command bar open for clarifications and
directs broader requests to Assistant without recording an activity. See
[Quick Tracking](quick-tracking.md) for the journal and recovery checks.

## Web Conversation and Review

Web displays Assistant Cards in the order received. It requests
`activity_cards_v1` for Block and Task Type Cards and `plan_card_v1` for legacy
Plan Cards. Task Cards are sent without a separate capability. Cards show the
captured read time in the Reporting Time Zone. Open Task and Open Day go to
current details. Open Trends selects the Task Type Card's date range when the
range ends on or before Today. The transcript renders Markdown with tables,
links, and code. Raw HTML and embedded images are disabled.

Stop asks the server to stop the active response and keeps visible partial
output. Retry appends a new attempt of the last interrupted or stopped message.
Web acknowledges each displayed, unacknowledged completed run before sending the
next message. It retries an acknowledgement after a lost reply. Refresh reloads
a restored conversation whose latest response is still running. New conversation
closes the existing server conversation and clears the transcript and the tab's
saved selection. The server retains the captured record. Web requests
`answer_reset_v1` for new conversations. A reset clears the current attempt's
answer and read cards while preserving proposal cards and earlier attempts.
Assistant Review appends earlier activity while preserving the selection. Each
review acknowledgement can include up to 50 records.

## Quick Tracking failure recovery

Android retains each failed command (or a capture failure with no transcript),
its readable reason, original time reference, request identities and retry history.
Assistant Review shows these under **Needs attention** on Android and web;
dismissed and resolved attempts remain in **History**. Only the originating
installation on its original server can retry. Retry reconciles local operations
and server receipts, then previews the interpreted activity and original time.
Confirmation rechecks activity state. Commands outside the retry window or
from an earlier Reporting Day require correction in Day. The server setting
`QUICK_TRACKING_RETRY_WINDOW_MINUTES` defaults to 15 (range 1–1,440) to limit
how long an original command can replace recorded time. Reconnection reconciles
the journal, and the user confirms any retry. See
[ADR 0022](adr/0022-quick-tracking-failure-recovery.md).

`quick_tracking_failures` stores shared product history without expiry.
`quick_tracking_diagnostics` stores technical events keyed by attempt and request
IDs: exception class, stack frames without messages or locals, HTTP/speech error
codes, app version and Android version. It contains no audio, credentials or
unrelated activity. Diagnostic events expire after 30 days; an hourly backend
cleanup and ingestion cleanup remove expired events, including delayed uploads.
The phone also removes expired queued diagnostics. Original command text and
readable reasons remain product history, separate from these technical details.

Android uploads through authenticated `/assistant/quick-failures` and
`/assistant/quick-failures/{id}/diagnostics`, using a durable queue and a
network-constrained WorkManager job. Upload failure never blocks recording.
`GET /assistant/quick-failures?history=false` lists attention entries; `history=true`
lists resolved/dismissed entries. `POST /assistant/quick-failures/{id}/dismiss`
is independent of client report revisions, so a delayed upload cannot undo it.
Backend interpretation failures are captured before any activity mutation.
This is Quick Tracking diagnostics, not general crash reporting.

Deploy migration `045_quick_failures` and the backend before updated clients.

## Tracking Proposal schema 2 and Untracked Gaps

See [ADR 0026](adr/0026-assistant-proposes-recorded-time-changes.md). A conversation created with
`capabilities: ["tracking_proposal_v1", "tracking_proposal_v2"]` gets schema 2 tools; one with only
`tracking_proposal_v1` keeps the live-only schema 1 tool and payload, and the route fails a response that
would send it a schema 2 payload. Android offers both capabilities. New Web
conversations offer only v1 because a split needs two journal writes and the
Web journal cannot commit them together.

Apply migration `054_type_inference` before enabling [delegated classification](adr/0035-agent-task-type-inference.md).
Give Tasks and series descriptive titles and standalone plans or activities descriptive names.
Omit `task_type_id` to inherit or classify after saving, pass an existing ID to override, or null to leave unclassified.
Timebox reuses a fitting path or can create a broad root on first use, even in an empty planner.
Edits preserve omitted classifications. Tracking proposals use the reserved neutral ID with
`infer_task_type: true` for delegation. Only the confirmed command or an authorized Review Later execution
can enqueue work. Use `read_task_choices` with `kind=task_types` to inspect optional questions and
`answer_classification` in a confirmed planning proposal to remember a future preference or skip.
For an offered new category, pass its exact path as `new_root` with a null ID. Leave both null to skip.

The model has two tracking tools, both of the tracking kind (at most one Tracking Proposal per response):

- `propose_tracking` — `action` `track` | `stop` | `backfill`. Schema 1 time fields (`minutes_ago`, or
  `hour`/`minute`/`meridiem`), plus `task_id`, `planned_block_id`, and for backfill `date` (local start date),
  `end_minutes_ago` or `end_hour`/`end_minute`/`end_meridiem` or `duration_minutes`, and an optional dictated `note`.
  A backfill with only `planned_block_id` records that ended Planned Block's time. Live adoption needs a Planned
  Block on Today that has not ended.
- `propose_actual_block_change` — `action` `edit` | `split` | `delete` on `actual_block_id` from `read_activity`.
  Edits take new `start_*`/`end_*` clock times (resolved nearest the block's original start, or on `date`),
  `task_type_path`, `block_name`/`clear_block_name`, `task_id`, `note` with `note_mode` replace/append, or `clear_note`.
  Splits take `at_*`; their Task Type, name and Task apply to the part after the split. The running block can be
  renamed, reclassified, linked or re-noted, never split, deleted or given an end.

The server resolves local times in the Reporting Time Zone (rejecting times daylight saving skips; ambiguous
fall-back times use their first occurrence), rejects future times, overlaps with stored Actual Blocks, unknown
or inactive Tasks, work after a Task Completion, and Planned Blocks whose Task Type differs. It never persists.

The `tracking_proposal` SSE event carries this payload (all instants UTC, `...Z`):

```json
{"schema_version": 2, "proposal_id": "uuid", "action": "track|stop|backfill|edit|split|delete",
 "task_types": [{"id": 1, "path": "Work"}],
 "block_name": "string|null", "task": {"id": 7, "title": "Write report"} | null,
 "planned_block": {"id": 4, "start_at": "...", "end_at": "...", "name": "string|null",
                   "task_type": {"id": 1, "path": "Work"}, "task": {"id": 7, "title": "..."} | null} | null,
 "at": "track/stop instant, or split instant | null", "start": "...|null", "end": "...|null",
 "note": "string|null", "note_mode": "replace|append|null", "clear": ["block_name", "note"],
 "target": {"id": 10, "start_at": "...", "end_at": "...|null", "name": "string|null",
            "task_type": {"id": 1, "path": "Work"}, "task": {"id": 7, "title": "..."} | null} | null,
 "proposed_at": "...", "expires_at": "...", "reporting_timezone": "Asia/Singapore"}
```

Shape rules: track/backfill have 1–4 `task_types` (choices when ambiguous); stop/delete none; edit/split at most
one (the new type). `planned_block` only on track/backfill, with its own Task Type as the single choice. Backfill
needs `start < end`; edit's `start`/`end` are new edges (null keeps the edge); `at` belongs to track, stop and split.
`target` is present exactly for edit, split and delete. `note` needs `note_mode`; only edit appends or clears.

Android applies a confirmed schema 2 proposal through the activity journal only while the observed `target` or
`planned_block` still matches local state: Start/Switch with the Task or Planned Block, Count toward plan when the
running activity already matches the adopted Planned Block, `Add` for backfill (carrying `planned_block_id`), `Edit`
for edits (append composes the local note), `Edit` then `Add` for a split, and `Delete`.
Legacy Review later allows live track/stop with links. Ambient and Internal
require confirmation for new tracking links. Only [Day actions](#day-actions-and-undo)
can apply eligible historical corrections immediately.

A response may carry one Tracking Proposal and one task change proposal, each its own card, confirmed separately.
They can be requested together in one batch or in successive calls; reads end at the first proposal.

`read_untracked_gaps` returns Untracked Gaps for a date or range (up to 62 days; `when` as in `read_activity`),
using Day's rule from Android `UntrackedGaps.kt`: 15+ minutes without an Actual Block after that date's first
Actual Block, ending at its latest Actual Block's end or now on Today; future dates are excluded. It returns
times only, never cards.

## Plan cards and compatibility

Conversation creation accepts `capabilities: ["plan_card_v1"]` and echoes the
accepted capabilities. The mode belongs to the conversation. Clients without
card support get a server-rendered textual schedule; a new client talking to an
older server also stays in text mode. Roll out the compatible backend first.

The model selects no cards, one snapshot, or an ordered list of up to three
distinct snapshots using a bounded 512-byte JSON control line. The plural selector
is `{"presentation":"snapshots","snapshot_ids":["id1","id2"]}`; the existing
singular selector remains valid. Each read contributes at most one card, and the
model chooses which reads to display and their order. A Tracking Proposal may
precede these read cards. The backend validates and consumes the header before
emitting ordered `plan_card` events followed by answer text.

Streaming (issue #287) depends on the `answer_reset_v1` conversation capability.
With it, text from every model call streams as it is generated. If that call then
requests a tool, or its answer is rejected by proposal enforcement, the server
emits `answer_reset` (payload: only the run/sequence envelope). The client must
discard the answer text and Assistant Cards it has shown for this attempt;
Tracking and Task Proposals are never retracted, and proposals and cards that
follow a reset are valid in their usual order. The stored answer is reset the same
way. Without the capability, the server keeps the earlier behaviour: each
tool-capable call is held until its terminal confirms a tool-free answer, and only
the forced final call streams (unless a proposal attempt failed, when it is held
too). A rejected answer that already streamed to such a client fails the attempt.
Web and Android request `answer_reset_v1` for every conversation and message,
including Ambient, voice and question replies, so both stream ordinary replies.
Android clears the attempt's answer and Block/Task Cards on reset and keeps its
Tracking, Task, planning and domain proposals.
Snapshot IDs,
read times, dates, time zones and rows come from the server. Reading a plan does
not force a card. Completed reads, including undisplayed reads, join temporary
response context only on acknowledgement; stopped and interrupted attempts never do.

For text-only answers the selector is optional: ordinary prose selects no cards.
A leading `{"presentation":"none"}` is still accepted and consumed. Selector
problems degrade instead of interrupting the response: control syntax never
reaches the answer, and the problem is recorded in the
`assistant.presentation_issues` span attribute.

- Malformed, truncated, duplicate-field or over-long selectors are withheld; the
  answer continues as text.
- Unknown, duplicate, choice or excess (more than three) snapshot IDs are dropped;
  valid IDs in the same selector are still shown. Extra fields are ignored.
- A selector glued to text without a newline, or followed by a literal `\n`, is
  accepted.
- A selector after answer text is withheld. Its cards are moved ahead of the text
  when nothing has been shown yet (a held call), or via `answer_reset` for
  `answer_reset_v1` clients; otherwise the cards are dropped.
- An answer that merely begins with `{` but is not a selector is plain text.
- When the user explicitly asks to show their plan, schedule, day or Tasks and the
  answer omits a valid selector, the single displayable read made in this
  response is shown. An explicit `{"presentation":"none"}` or several reads
  disable this recovery.

The study grader stays strict: selector problems and server-recovered cards earn
no credit (`selector_report` in `assistant_presentation.py`). Proposal completion still requires a successful
model terminal; acknowledgement, confirmation and mutation rules are unchanged.

Android uses the approved Conversation layout with a dated inline card, three
initial rows and expansion for longer plans. Retry appends an attempt. Idle time
and exchange count do not end a conversation. Malformed or out-of-order card events cannot become completed
context. Card-only answers require a valid selector and confirmed completion; an
empty answer with no card or proposal still fails.

The implementation handoff is in `docs/specs/assistant-redesign-handoff.md`.
Live card-only generations omitted the original mandatory trailing newline.
The user approved a narrow amendment: after a confirmed normal model completion,
a complete valid snapshot selector alone can produce the card without a newline.
The newline is still required before any answer text. No exception applies to
EOF, cancellation, truncation, malformed selectors or unauthorized references.
The eight-call smoke budget was exhausted during diagnosis; regression replay
checks cover the captured output pattern without additional provider calls.

`read_activity` replaces `read_today_plan`. Its arguments are `lane` (`planned`,
`actual`, `both`), `when` (one ISO date, `today` by default, or `yesterday`),
`group_by: blocks`, optional existing `task_type` subtree, and `include_text`.
Ranges are rejected for blocks. Task Type Paths match case-insensitively, as in
Tracking Proposals; unknown paths are rejected.

The tool resolves Today and date boundaries in the Reporting Time Zone at execution.
It reads stored rows only, never materializing Days or recurring work. Each block
has a server ID, lane, full start/end, whole-minute Block Duration, minutes inside
the date, Block Name, Task Type, linked Task ID/title, and linked Planned Block ID.
Cross-midnight Actual Blocks appear in full; running blocks end at the captured
read time. Future dates contain stored Planned Blocks only, with an explicit
recurring-work caveat and explanation when Actual Blocks were requested.

Schema version 2 snapshots retain the server-owned ID and read time. Version 1
historical plan snapshots remain supported. Until clients support Block Cards,
version 2 selections render a textual schedule even on plan-card-v1 clients.
Supporting Notes and Task Descriptions appear only with `include_text`, capped
at 2,000 characters per field per item. The prompt permits that flag only on an
explicit request (including follow-ups), treats text as untrusted data, and keeps
it out of card/textual-schedule rendering. Included text goes to the provider,
retained snapshots and Phoenix traces, as described in ADR 0018.

## Day Planning, Google Calendar, Projects, and Task Types

The Planned Block rows from `read_activity` may include `google_calendar`
with `occurrence_id`, a calendar display name, and a `frozen` flag.
`read_google_calendar` reads stored state only. It reports connection and
sync status, selected calendar names, and paged Calendar Import Conflicts and
Excluded Calendar Occurrences. Omit the date for upcoming notices or give an
ISO date in the Reporting Time Zone to include expired conflicts on that Day.
Calendar reads are retained as schema 5 snapshots for text answers. They do
not contain credentials, Supporting Notes, or Google event descriptions.

Outside [Day actions](#day-actions-and-undo), `propose_planning_change` prepares one Assistant Planning Proposal per response.
Planned Blocks can be created, moved, resized, renamed, linked or unlinked,
reclassified, or deleted. Proposals can set, clear, or append to a Supporting Note.
`commit_plan` reviews up to 20 Ready to Plan placements across one or more days
and confirms the whole set together.
Ordinary intervals use the Day service's
one-minute minimum and overlap rules. A whole move preserves the elapsed
duration and seconds of an exact Planned Block. Linking uses the existing Task
lifecycle rules and clears Ready to Plan when applicable. Google owns imported
names and times. Deleting a future Google-linked Planned Block excludes that
occurrence at its current interval.

A Calendar Import Conflict can be resolved by leaving the meeting out or by
reviewing each blocking Planned Block and competing occurrence before making
room. The server rechecks Google before applying the confirmed edits. A refresh
proposal reconciles the selected calendars after confirmation. Started plans
follow the freeze rules in ADR 0021.

Projects can be created, renamed, or deleted with their assigned Battle Plan
Tasks. Task Types can be created, renamed or reparented by full path, merged into
an existing branch, or deleted. Type deletion requires explicit handling of
references and honors the existing activity journal and Time Goal restrictions.
The review identifies Block, Task, and Recurring Task Series effects.

### Proposal protocol

Request `planning_proposal_v1` when creating the conversation. The
`planning_proposal` SSE event uses the common `run_id` and `sequence`
envelope. Its fields are `schema_version: 1`, `proposal_id`,
`conversation_id`, `originating_run_id`, `expires_at` (ISO instant),
`action`, `title`, `details` (ordered strings), and `confirm_label`.
Render the review and wait for the stream's `completed` event before enabling
confirmation. A new Supporting Note can appear in this review. Existing
Supporting Notes stay private unless explicitly requested through a read.

`POST /assistant/planning-proposals/{proposal_id}/confirm` and
`POST /assistant/planning-proposals/{proposal_id}/dismiss` accept an empty
body. `GET /assistant/planning-proposals/{proposal_id}` checks the outcome.
All three return `schema_version: 1`, `proposal_id`, `status`, `message`
and `committed_at` (present as an instant for `applied`). Status is one of
`draft`, `pending`, `applied`, `stale`, `dismissed`, `cancelled`,
`expired`, `replaced`, or `invalid`. A lost reply can be checked or
confirmed again using the same proposal identity. An applied receipt survives
backend restarts. Android and Web can check after a lost reply and show the
saved result when reopening the conversation.

Deploy migration `046_stream_F_assistant_changes` before enabling this
capability. See [ADR 0027](adr/0027-assistant-planning-proposals-use-server-confirmation.md).

## Recurring Task Series and reports

`read_recurrence_preview` calculates upcoming periods and backfill counts from
a proposed rule. The Assistant can review and confirm creation of a scheduled or
quota series, resumption of a paused series, and changes to series details,
rules, pre-planning and Habit tracking. Creation confirmation includes any
backfill shown on the proposal. Pause and end use Task Proposals.

`read_routine_calendar` reads the month for a saved series, with saved completions
and projected upcoming dates. It reports the displayed month when the calendar
range clamps the requested month. `read_chronicle_month` indexes days with plans,
recorded time, or Task Completions. Use `read_activity` for individual blocks on
those days. `read_time_goal_period` lists contributing Actual Blocks and the time
each contributed, with continuation offsets for longer lists.

`read_current_activity` reports the saved Current Activity and server clock.
`check_recording_overlap` checks a past interval against Actual Blocks without
writing or reserving time. Actual Blocks touching an interval boundary do not
overlap it.

## Habits, Time Goals and settings

`read_habits` (one Calendar Week: `this_week`, `last_week` or a date) returns each Habit's
Habit Periods (Met, Missed, Open, Excused, Upcoming; quota Habits carry session counts)
and its Checklist Item Habits. It uses the Habits view's read, so it materializes due
recurring occurrences as opening Habits does, and never changes an outcome.
`read_time_goals` returns the week's goals with current and next targets, lifecycle
(active, upcoming, ended) and period progress from Actual Blocks, plus every goal's target
history. `read_settings` returns the Reporting Time Zone and the device-local settings the
sending device reports in the message's optional `device_settings` object (Focus keep-awake,
Inactivity Prompts, Daily Reminders, Planned Block Reminders). Web omits this object.

Conversations that negotiate `domain_proposals_v1` (Android, iOS and web) also get
`propose_habit_ticks` (up to 14 ticks, unticks or quota sessions in total, with
multiple quota sessions on a single date),
`propose_time_goal` (create, change target from next period, replace, delete) and
`propose_setting`. The stream emits one `domain_proposal` event (schema version 1).
Habit ticks, Time Goal changes and the Reporting Time Zone are confirmed on the server
with `POST /assistant/domain-proposals/{id}/confirm`. Confirmation requires the
originating response to have completed and the proposal to be pending and less than 15
minutes old. The whole set applies in one transaction under writer admission, or the
proposal becomes `stale` when its reviewed state changed. Repeats return the saved receipt.
`GET` returns its status and `POST .../dismiss` dismisses it.

Habit confirmation checks the names of the series, Task Occurrence, Checklist Item
and its Subtask, and the Session Tasks selected for a quota. Renaming the reviewed
work or completing and reopening the targeted Task requires a fresh review.
Reordering a checklist keeps the same Checklist Item.
The review identifies any Planned Blocks, Supporting Notes and Task Reminders that
completion will remove and any recording it will stop. It keeps note text private.
If any of those effects change, the entire proposal becomes stale. Backdated ticks
keep plans and recordings. Checklist Item ticks only change their Subtask.
Older pending reviews without these checks need a fresh review.

Time Goal confirmation checks the identity and full path of each reviewed Task Type,
including both the current and proposed types for a replacement. If a type was renamed,
moved, merged away or deleted, ask the Assistant for a fresh review. Reusing a path
for another type cannot redirect an approval. Confirmation still works after a merge
into a reviewed type if its identity and path stay the same. Older pending Time Goal
proposals without these checks require a fresh review. Applied receipts remain available.

Device-local settings use `applier: "device"`. Android applies `device_change` to its own preferences
and the server never executes them. Web shows device proposals with an
Android-only label and no action controls. See [ADR 0028](adr/0028-assistant-habit-goal-and-settings-proposals.md).
Deploy migration `046_stream_G_domain_proposals` before the backend.

## Run

From the repository root, start local Phoenix:

```powershell
docker compose -f compose.assistant.yaml up -d
```

Configure `OPENROUTER_API_KEY` and optionally
`ASSISTANT_TRACE_ENDPOINT=http://127.0.0.1:12022/v1/traces` in the ignored backend
environment file (`backend/.env`, also loaded by the repository launcher). Start
the backend from `backend/`:

```powershell
cd backend
uv sync --extra dev --locked
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Use the project's existing `DATABASE_URL` and Android API connection settings.
The implementation review instead uses port 12023 and an isolated SQLite database
under `artifacts/assistant/`; its debug APK points to `http://10.0.2.2:12023/`.
Provider credentials belong only on the backend. Android's optional Timebox API
key is a separate existing setting.

Run `uv run alembic upgrade head` before starting the updated backend; revision
`033_assistant_conversations` adds `assistant_conversations` and `assistant_attempts`,
`046_stream_J_assistant_run_leases` adds the run-lease columns, and
`046_stream_D_assistant_summary` adds the rolling summary and its progress marker.

### Multiple workers and replicas

On PostgreSQL the API may run several workers (`--workers N`) or replicas
([ADR 0023](adr/0023-assistant-runs-leased-across-workers.md)). SQLite stays
single-process: its writer admission is a process-local lock.

- A running response attempt is leased to the worker streaming it, which renews
  the lease every 2 seconds. The one-active-response rule is checked in the
  database when the message is saved, so it holds across workers.
- Stop and New conversation may reach any worker. Closing by DELETE or
  replacing a conversation records a stop request in the same transaction.
  The owner sees it on its next write or heartbeat (about 2 seconds).
  Only the last saved output survives closure. A stopped reply cannot enter
  later response context.
- A worker that dies mid-response leaves its lease to lapse after 45 seconds, or
  15 seconds after an unhonoured Stop. The attempt is then ended with its partial
  output kept (`interrupted`, or `stopped` if Stop was requested). This happens
  when a closed conversation is resumed, the next message is sent, a proposal
  is kept, or any worker starts.
  Generation never resumes; retry is a new message.
- Worker startup ends only runs no live worker owns. Other workers' streams continue.
- Each response reloads its context from stored acknowledged exchanges, so an
  acknowledgement or close handled by another worker is always seen.
- Assistant writes (checkpoints, acknowledgement, Stop, proposal lifecycle) hold
  shared writer admission and a per-conversation lock. They no longer serialize
  other conversations or ordinary API requests. Task confirmation keeps the
  per-conversation lock from claim to commit. Only sets that touch saved Tasks
  take exclusive writer admission, and only for their domain commit.
  Creation-only sets lock just their referenced Project/Task Type rows. If
  exclusive admission times out after the claim, the submission is a conclusive
  `rolled_back` that may be retried.

Restarting the backend retains captured conversations and ends unfinished runs
that no live worker owns. Restarting the Android process reloads the selected conversation. New conversation cancels the old run (on whichever worker streams it)
and closes its conversation without deleting the captured record (the existing
DELETE endpoint now means close).

Each attempt stores the submitted message, model, timestamps, accumulated answer,
read snapshots, ordered displayed cards, completion status, safe error message and receipt
acknowledgement. Messages are saved before generation; response text and plan
events are checkpointed as they stream, including partial and stopped attempts.
If saving the message fails, generation does not start. A response-save failure
is reported in the stream, keeping any visible answer and excluding it from later
context. Messages that never reach the server cannot be captured. A process crash
can lose output since the most recent successful checkpoint.

Each input can contain 4,000 characters. Legacy streams run one at a time per
conversation. Detached commands reserve independent response slots and freeze
the eligible context at acceptance. A bound follow-up uses its prerequisite.
Committed outcomes can be used before notification delivery. Legacy sessions
use the 20 most recent acknowledged exchanges and the older rolling summary. Stored
reads and cards remain available for rendering. The
legacy `displayed_plan` JSON column stores a dictionary for one card and an
ordered list for multiple cards; no database migration is required. Response
call/card counts, the verbatim context window and the 120-second deadline are centralized
in `backend/app/services/assistant_limits.py`. Idle context can be evicted from the bounded RAM cache;
every response reloads it from the database. Summaries are per conversation; there is no cross-conversation memory.
Stop closes the upstream stream where supported; provider billing cancellation
is not guaranteed. Retry is always explicit.

## Local traces

Production uses the authenticated [Railway Phoenix dashboard](https://phoenix-production-6691.up.railway.app).
The backend exports over Railway private networking with `ASSISTANT_TRACE_ENDPOINT`
and `ASSISTANT_TRACE_API_KEY`. The latter is optional locally and is scrubbed from
exported content along with backend and provider keys. See
[deployment instructions](DEPLOYMENT.md#phoenix-observability) for access, retention,
key rotation, and disabling production export. Local traces are not migrated.

Open [Phoenix](http://127.0.0.1:12022) and choose `timebox-assistant`.
Root, graph, model and tool spans share a trace ID. SSE's `started` event includes
that ID. Full message and tool content is captured; the exporter scrubs backend
and provider keys. Model spans include reported token usage. An interrupted
call without reported usage has no usage count, rather than a fabricated zero.
Export is asynchronous with a bounded queue; an unavailable collector does not
block a response. Omitting the trace endpoint disables tracing.

Phoenix persists SQLite in the Compose `traces` volume. Its default retention
policy is seven days; cleanup follows Phoenix's scheduled retention sweep.
New conversation does not remove traces or captured conversations. Clearing traces
does not delete the conversation records in the application database. To clear the Assistant
project's traces, run from `backend/`:

```powershell
uv run python scripts/assistant_traces.py --clear
```

Stopping Compose preserves traces. The UI and collector bind to loopback only.
See [Phoenix retention documentation](https://arize.com/docs/phoenix/settings/data-retention).

## Verification

### Task reads and confirmed changes

`read_tasks` and `read_task_choices` share the activity read rounds. Task reads
use schema 4. Query manifests retain fixed membership and order, with 20-row
pages, 15-minute opaque continuations and up to 1,000 saved identities. Reads
report unavailable results and partial coverage. Database reads have a
five-second budget. Ordinary reads do not synchronize recurrence or purge
Trash. A title search with an explicit `planning_date` can materialize eligible
recurring work for that date using the Battle Plan scheduling lookup. Searches
and saved Task details default to active work. Use `state: "archived"` or
`state: "trash"` for explicitly requested ordinary Tasks and Task Occurrences
in those collections. Trash reads respect the 30-day retention policy.

`read_tasks(mode: "series")` reads Recurring Task Series rules, Checklist
Items and Recurring Pre-planning Schedules. An optional date range of up to
366 days returns upcoming Task Occurrences or quota periods. Its start is
inclusive and its end is exclusive. A null `saved_task_id` marks a computed
period with no saved Task identity. Quota projections give the period and
requirement, while saved Task reads give individual Session Tasks. Series and
choice snapshots support textual answers. Saved Task Cards exclude Task
Descriptions, source arguments and projection hashes.

Before each response, `task_refresh_v1` supplies current evidence for up to
40 known Tasks, including related labels, Subtasks and saved planned dates.
Refresh never fetches Task Descriptions. A description read still requires an
explicit request. A detail read for a single Task can read the full Task Description
in bounded chunks. Searches and multi-Task detail reads provide excerpts of up to
2,000 characters.

`propose_task_changes` supports Task Completion, reopening and field edits for
saved Task Occurrences and Session Tasks, and explicit Open or In progress status.
It supports ordinary Task lifecycle and ordering, and removal, ordering and
reparenting of first-level Subtasks. Subtask removal
moves the item to Trash. Permanent deletion requires a Task already in Trash.
Record a Task Completion within its recurrence period to resolve a Skipped Task
Occurrence.
Use Battle Plan for permanent deletion of work linked to Blocks. Task and
Subtask placement uses stored positions, with tied positions sorted by ID.
Parent Task lifecycle changes and changes to its Subtasks use separate reviews.

Standalone series proposals to pause or end a series preview the generated work
the recurrence service will remove. Use the planning proposal for new series,
resuming a series, and reviewed edits that may generate or reschedule work.

A review can include up to 20 parent Tasks and 20 operations within 64 KiB.
Proposed Task Descriptions remain limited to 8,000 characters and 16 KiB.
The dedicated review shows the full replacement once, in the target's
`after.description`. If the current text would exceed the review budget,
`before.description` is a hash and size marker, and Android links to Task
Detail to inspect it. A change to the current text still makes the proposal
stale. Public events and receipts use description markers.

Undo applies the entire reversible set. The receipt identifies which
operation can be undone. Undo of creation moves the new work to Trash, and
Undo of complete-now restores eligible Task state and plans while tracking
stays stopped. A set with permanent deletion, a Recurring Task Series
change, overlapping complete-now steps or a changed in-flight reminder
claim has no Undo. Later changes to affected work or an elapsed prior
reminder can cause Undo to conflict. If you start tracking a reopened Task
or schedule it for after its original completion, Undo reports a conflict.
The Task stays open and the recording and plan stay intact. A stopped
recording alone does not block Undo. Confirmation and Undo require a live
connection. Android reconciles local writes before fetching the review and
persists the submission identity before sending. After connection loss,
Android checks status and offers an explicit retry when allowed.

See [ADR 0029](adr/0029-assistant-task-coverage-and-undo.md).

```powershell
cd backend
uv run python -m pytest
```

Android unit tests cover interrupted streams, Stop/Retry, reset isolation,
streamed replies and `answer_reset` handling, and completed response acknowledgement. Run with `scripts/android-gradle.ps1
:app:testDebugUnitTest` from the root. Follow `docs/agents/android-emulators.md`
before device work. A live model check requires the backend provider credential
and sends message/tool content to OpenRouter.

### Verified on 2026-09-19

- Backend: 335 tests passed, six skipped. Android: the 304-test unit suite passed,
  followed by five focused Assistant tests after adding the acknowledgement-loss case.
- A real GLM 5.3 Flash request streamed a tool call and a grounded answer from an
  isolated known plan. Android retained the response across tab navigation, and
  a follow-up correctly identified the block's 60-minute duration.
- Real invalid-key authentication and cancellation after partial text were checked.
  Credit/rate errors, tool failures, timeout, missing terminal output, limits and
  expiry were checked deterministically; credits were not deliberately exhausted.
- Phoenix contained correlated root/model/tool spans, full messages, empty tool
  arguments and filtered results, reported usage on completed calls and unknown
  usage on cancellation. Credential and excluded-field sentinels were absent.
  Its stored default retention rule was seven days; explicit clearing removed
  the test traces. Resetting a conversation preserved historical traces.
- The Android debug review uses the isolated review API and seeded data, not the
  main Timebox database. Phoenix and the review API must stay running for review.

### Durable capture verified on 2026-09-25

- 54 focused backend tests passed, covering durable records, database reopen,
  startup recovery, rolling context and snapshot eviction, historical cards,
  partial/cancelled attempts, duplicate runs and storage failures. The new
  migration was tested against a file-backed SQLite database.
- The full backend suite had 471 passes and six skips. Two recurrence tests failed
  because their fixed 01:00 UTC Actual Block start was still in the future; both
  failures reproduced on the unchanged `df4c0ec1` baseline.
- All 327 Android unit tests passed, including fresh-process state and visible
  answer retention after a save failure. Instrumentation compilation was blocked
  by unrelated unresolved trash-undo references in `BattlePlanScreenTest`.
- A real Android request through the updated backend displayed a plan card and
  answer. The database retained both before acknowledgement; New conversation
  reset the screen, closed the conversation and preserved the completed attempt.
- The isolated review API is `http://127.0.0.1:12063/`, with database
  `artifacts/assistant-review/review-current.sqlite`. The review APK points to
  `http://10.0.2.2:12063/`. No production database was changed.

### DSPy presentation policy

DSPy 3.4.0 remains a runtime dependency. The application and optimization share
`app/services/assistant_policy.py` and the native agent executor. DSPy stores and
executes the presentation predictor; the native graph still owns tools, streaming
and proposal handling. This wrapper adds no extra model request.

Set `ASSISTANT_POLICY_PATH` to an absolute path to a reviewed DSPy JSON state file.
Without it, the current built-in presentation instructions are used. Optimization
requires the optional `eval` extra, but inference does not. See the
[study guide](../backend/studies/presentation/README.md) for evaluation and
[historical reports](experiments/assistant-presentation-315/README.md).

## Web proposals and Review

**Tracking Proposals** (ADR 0014). The card is live: it re-derives Start, Switch or Stop,
its impact and any invalid reason from local Activity Tracking each second, and refreshes
activity every 15 seconds while pending. Confirmation calls the ordinary activity journal
(`ActivityRepository.command`) with the observed current activity as target. Web therefore
shares manual tracking's validation, offline queueing, server acknowledgement, conflict
rejection and switch Undo. A backdated Start uses `start_history_ready` and offers the same
Undo. Undo returns the card to pending until it expires 15 minutes after proposal. An
applied card follows its record by journal provenance and links to Day. Android's
**Change** hand-off to the Day tracking sheet is not on Web yet. New Web
conversations negotiate schema 2, as do new Android conversations. With schema
2, Web can link a Task, adopt a Planned Block, add a closed interval, or edit or
delete an Actual Block. Web rechecks the observed target against the local
snapshot inside the journal lock. Split proposals are informational on Web.

**Planning, Habit, Goal or Setting Proposals.** Web requests the planning and
domain capabilities. It shows the review as the response streams, enables
server confirmation after completion, and offers Check result when a reply is
lost. A response can contain both a Tracking Proposal and a Task Proposal.
It can also present one Planning or domain proposal on its own.

**Task Proposals** (ADR 0019, [ADR 0031](adr/0031-web-assistant-task-confirmation.md)). A
draft becomes confirmable only after its response completes. Sending another message
suspends creation-only reviews, and a newer completed proposal replaces older open ones.
Confirm first re-fetches the review and requires an unchanged `content_hash` and a pending
status. It then saves a submission pointer to `localStorage` before calling
`/task-proposals/{id}/confirm`. A lost or `checking` reply is established by polling
`/task-operations/status` (immediately, then after 1 s and 2 s). Retry reuses the same
submission ID and is offered only for `not_seen`. The card also offers Keep (suspended),
Refresh (stale/expired), Dismiss, Check result, and a full description review before
confirming description changes. The description review shows the full proposed
replacement and links to Task Detail when the current description exceeds the
review budget. Cards review Task lifecycle and ordering, Subtask removal and
moves, saved Task Occurrences and Session Tasks, and supported Recurring Task
Series changes. Reversible sets offer the server's conflict-checked Undo and
display the affected Task identities from the receipt. Completing a Task that
stops tracking first requires local activity to be synced. The Saved task
results panel restores submission pointers from browser storage across reloads
and conversations.

**Review.** The correction dialog edits times in the Reporting Time Zone returned by
`/assistant/reviews`, not the browser zone. A repeated wall-clock time requires choosing
the earlier or later occurrence, and a nonexistent one is rejected. Unedited times keep
their stored precision. Task Types can be created inline with the shared Task Type Path
picker. **Details** opens Android's Day-sheet view of a row: current range, date, zone,
duration, command, event time, the original recording, Open day and Adjust.
