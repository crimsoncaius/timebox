# iPhone accounts, consent and Quick Tracking

Use the [Dev fixture](README.md) for local work. Use a signed **Timebox Review** build and isolated staging accounts for the provider and hardware checks below. Keep all account content synthetic. Do not put real tokens, browser returns, invitation paths, speech, command text or export files in source control, logs or screenshots.

Start with the [offline staging rehearsal](Staging.md) to validate public build settings, compare the dedicated callback policy and exercise the two Review sign-in states. This needs no Apple team, provider account or deployed host.

## Build settings

The [Xcode project](../Timebox.xcodeproj/project.pbxproj) targets iPhone on iOS 18 or later. The Quick Tracking control is a separate WidgetKit extension embedded in the app.

| Scheme | App ID | Control ID | Environment |
| --- | --- | --- | --- |
| TimeboxDev | `com.timebox.ios.dev` | `com.timebox.ios.dev.controls` | Simulator only. Alice, Bob and New User connect to `http://127.0.0.1:18056`. Set the launch environment variable `TIMEBOX_DEV_PORT` to match a different fixture port. |
| TimeboxReview | `com.timebox.ios.review` | `com.timebox.ios.review.controls` | Isolated HTTPS staging with invited Google accounts. |
| TimeboxBeta | `com.timebox.ios` | `com.timebox.ios.controls` | Separately configured hosted deployment. No Dev sign-in path. |

Configure the following user-defined Xcode build settings for each hosted configuration. [Info.plist](../Config/Info.plist) expands these settings during the build. Changing launch environment variables will not configure a hosted binary. Unconfigured builds keep admission closed.

| Setting | Required value |
| --- | --- |
| `DEVELOPMENT_TEAM` | Apple team with signing and provisioning for both identifiers. Enable Associated Domains on the app and match the [entitlements](../Config/Timebox.entitlements) in its device profile. |
| `TIMEBOX_API_ORIGIN` | Bare HTTPS origin with a lowercase DNS hostname, for example `https://api.stage.example.test`. Optional port 1–65535 and trailing slash. No credentials, path, query, fragment, IP literal or localhost. |
| `TIMEBOX_SUPABASE_PROJECT` | Hosted project reference of 20 lowercase ASCII letters or digits. The client uses `https://<reference>.supabase.co/auth/v1`. |
| `TIMEBOX_PUBLISHABLE_KEY` | The project's public `sb_publishable_…` key. Keep secret keys, service credentials, Google client secrets and model API keys off the phone. |
| `TIMEBOX_CALLBACK_HOST` | Lowercase hostname alone, for example `return.stage.example.test`. Use different hosts for staging and Beta. |
| `TIMEBOX_PHONE_PLAN_ENABLED` | Leave unset by default. Use the exact string `YES` only on a hosted build after the iPhone return path and provider eligibility have been confirmed. Dev ignores this setting. |

The example domains are placeholders. See [platform readiness](../../docs/ios/platform.md) for the signing, identity and distribution decisions needed before shipping.

## Verify each browser flow separately

### Timebox sign-in and account controls

1. Configure the [account deployment](../../docs/account-rollout.md), Google provider in Supabase, matching project and invitation. Serve the association file at `https://<callback-host>/.well-known/apple-app-site-association` for the signed app's application identifier and `/callback/*` path. Allow `https://<callback-host>/callback/*` in the corresponding Supabase redirect list. The device entitlement is `applinks:<callback-host>`.
2. Check Google sign-in cancellation, a cold return, an incorrect nonce and a duplicate return. Leave the browser without finishing sign-in and verify expiry after ten minutes, including on return to the foreground. The app consumes the saved PKCE attempt before exchanging a code. Only a successful `POST /auth/session` may open the verified account. Reopen while offline, reconnect, rotate the refresh token and repeat with another invited account. The old user's planner must stay closed.
3. Verify that unsynced planner edits, unreviewed rejected recordings, interrupted Assistant submissions and unsent Quick Tracking updates block global sign-out and deletion. Resolve them in Sync status, Assistant or Change History → Needs review. Local sign-out offers explicit discard. Test revocation during a request, locked storage and relaunch after interrupted cleanup. Sign in again if a control requires authentication within 15 minutes. Check a synthetic export in Files. On a disposable, non-administrator account, request deletion and explicitly recover with the same identity within 30 days.
4. Seed read-only and write-enabled grants for a test external assistant. Pause and resume changes, revoke one grant and disconnect the group. Reload after each action. Initially read-only grants must retain their original scope. Ordinary Timebox sign-out leaves external grants in place.

### Google Calendar

Follow the [Calendar setup](../../docs/google-calendar-setup.md) for a separate staging OAuth client. Configure `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_TOKEN_KEY` and `GOOGLE_REDIRECT_URI` on the server. The last value must be exactly `<Timebox API origin>/google-calendar/callback`. The browser opens the Google consent endpoint with state and a PKCE challenge. The backend consumes this return. Reopen Timebox to refresh status. Exercise permission denial, ordered calendar selection, sync retry, exclusions, conflicts and disconnect with synthetic events. Moving a future meeting requires separate write consent and a reviewed preview.

### Personal ChatGPT plan

The default build leaves this integration off. Verify the provider's [dynamic registration flow](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) supports this signed iPhone app and its ephemeral IPv4 loopback return before enabling it. The current implementation uses Safari in the foreground, `http://127.0.0.1:<port>/auth/callback`, a five-minute window, state, nonce, PKCE, the issued client ID and the `chatgpt.tokens.use.direct` scope. There is no Timebox universal link for this flow.

Allow the phone to reach `https://auth.openai.com` and `https://api.openai.com/v1`. The HTTPS staging proxy must support a bearer-authenticated WebSocket upgrade on `/assistant/device-turn` and allow 140 seconds for a turn. The [local WebSocket test](../TimeboxTests/PhoneTurnFixtureTests.swift) goes directly to port 18291. The [Dev fault proxy](README.md) handles HTTP only. Use approved test access and a usage budget for live inference.

1. Connect a test identity and select a model. Choose **Reconnect ChatGPT**, cancel in Safari and verify that the saved connection stays intact. Reconnect with the same test identity. The phone must reuse its registration, start a fresh authorization attempt and keep the model if still offered.
2. Try returning as a different approved test identity. The phone must reject the mismatch and leave the original connection untouched. The [synthetic tests](../TimeboxTests/IntegrationPhonePlanTests.swift) also exercise a changed client ID and a return without a client ID. Record the outcome only. Do not capture credentials or callback URLs.
3. Check background suspension, token rotation and limits for both Assistant and Quick Tracking. A connected plan must never silently switch to server billing after an error. Disconnect removes the saved token and requests provider revocation. Signing out erases this account's local phone connection. Review the grant in ChatGPT if revocation could not be confirmed.

## Verify Assistant settings

- In a fresh session, Ambient review later is on. Internal review later and Always confirm are off. Change each independently, refresh the account token and verify the choices persist. Sign out and back in, switch accounts or restart the app and verify the defaults return.
- Enable Always confirm. Check that Day, Internal chat and Quick Tracking all wait for confirmation. A stricter choice while the request waits for planner sync must take effect before dispatch. Relaxing the setting should only affect new requests.
- Ask Assistant to toggle Keep display awake in Focus. On signed-in accounts the review must be read-only, including in conversation history. Verify that the preference stays unchanged and that changing it manually in Focus still works. Reminder delivery and check-ins remain unavailable in account builds.

## Verify capture on a signed phone

- Add the Quick Tracking control to Control Center. Try it while locked, signed out, after restoration and during a session switch. The control requires local authentication on the iPhone and opens the app. Check that unlocking only a paired watch cannot start capture. Only the admitted foreground planner may record. Also check the App Shortcut and Assistant microphone.
- Test microphone and Speech Recognition denial, interruption, silence, switching to typing, and the 30-second cutoff. Check the waveform, editable Assistant transcript and cancellation. The app supplies both iOS usage descriptions. Default Apple speech recognition may process speech online when local recognition is unavailable.
- Open **More → Settings → Quick Tracking & voice**. **Voice entry points → Set up** shows microphone and speech recognition status. Verify cloud transcription starts on, then switch it off and back on without a prompt. Cancel the personal hints prompt and verify hints stay off. Configure `OPENROUTER_API_KEY` on the staging backend only for an approved cloud test. The backend sends English audio to Microsoft MAI-Transcribe 2.5 through OpenRouter, which can incur charges. The app does not queue recordings. Hosted analytics can export successful recordings and transcripts to PostHog. A personal ChatGPT plan does not cover transcription.
- Check a live start, a historical entry requiring confirmation, Undo and a retry after a lost reply. Verify the original installation, server, reporting date, server retry window and current journal before confirming. Another installation may inspect the command. It cannot retry it. With microphone access denied, use **Speak again** from Change History. Another failure must add one event to the same attempt. Use **Open Day** when no command was recorded and check the date of the failed attempt.
- Signed-in account builds mirror Android's disabled reminder delivery. The Reminders screen reports notification permission without asking for it. Entering the background does not establish inactivity or stop tracking.

## Automated evidence and gaps

Run the focused Xcode suites from `ios/` with an assigned iPhone simulator UUID in `SIMULATOR_ID`.

```sh
xcodebuild -project Timebox.xcodeproj -scheme TimeboxDev \
  -destination "platform=iOS Simulator,id=$SIMULATOR_ID" \
  -parallel-testing-enabled NO \
  -only-testing:TimeboxTests/AccountSessionTests \
  -only-testing:TimeboxTests/IntegrationCalendarTests \
  -only-testing:TimeboxTests/IntegrationPhonePlanTests \
  -only-testing:TimeboxTests/PhoneInferenceTests \
  -only-testing:TimeboxTests/VoicePolicyTests \
  -only-testing:TimeboxTests/VoiceSessionTests \
  -only-testing:TimeboxTests/AssistantSessionTests \
  -only-testing:TimeboxTests/ProposalDecisionTests test
```

The Xcode command runs the app target with intercepted test requests. The [full runner](README.md#full-account-and-simulator-check) adds fresh local FastAPI and Postgres accounts, the real encrypted store, scripted recognition and model responses, OAuth connector grants, authenticated WebSockets and UI tests. The [Quick Tracking launch test](../TimeboxUITests/QuickTrackingUITests.swift) invokes the intent in Dev before session restoration, simulates microphone denial and types a question. A separate API login checks that no activity was recorded. [Voice tests](../TimeboxTests/VoiceSessionTests.swift) process generated audio and reject permission callbacks from a previous account. See the [verification record](../../docs/ios/evidence.md) for observed outcomes.

These results leave live Google and ChatGPT authorization, provider eligibility, authenticated WebSocket transport through staging, billable transcription and inference, real microphone recognition, signed control dispatch, lock state and background suspension unverified. Record those outcomes against [Q02, Q13, Q14, Q15, Q18 and Q20](../../docs/ios/verification.md) on the release candidate.
