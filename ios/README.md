# Timebox for iPhone

The native SwiftUI client targets iPhone on iOS 18 and later. It uses the existing Timebox account API, the same planner as Android and the account's Reporting Time Zone. The [feature map](../FEATURES.md#iphone), [Android parity ledger](../docs/ios/parity.md) and [verification record](../docs/ios/evidence.md) distinguish working flows from checks still needed on a signed phone.

## Try it

Before opening Xcode in a fresh checkout, run `python3 scripts/prepare_phone_router.py --ios`
from the repository root with `uv` on PATH. This stages the [Quick model](../backend/quick_owner/README.md)
and ONNX Runtime for both the simulator and iPhone. `ios/verify.sh` runs this automatically.

Use macOS with Xcode, Docker and the [backend prerequisites](../README.md#tests). Open this project from the entire checkout so Xcode can bundle the shared Android fonts and licenses. From the repository root, start the disposable Dev service in a separate terminal.

```sh
(cd backend && uv sync --locked --extra dev --extra eval)
backend/.venv/bin/python ios/Testing/fixture.py serve
```

1. Open [Timebox.xcodeproj](Timebox.xcodeproj), choose **TimeboxDev** and an iPhone simulator. Run and select **Alice**. The [fixture](Testing/README.md) serves synthetic data at `http://127.0.0.1:18056`. Keep it running through relaunches. Stopping it deletes its database and sessions.
2. Open **Tasks → New task**. To change an existing task’s project, choose **Task actions → Move to project**. Choose **Admin** to remove its project. Undo returns it to the original project. Choose **More details → Add subtask** and add a few items. Close the sheet to edit or remove them. To start a series from the draft, scroll down to **Repeat**. If the app closes before saving, reopen Tasks with the same account to resume the encrypted draft. Other devices see the Task only after you save and sync.
3. In **Day → Plan**, drag the Task from **Tasks to Plan** onto the timeline, or tap it and choose **Set time**. **Done** in the header saves the placements. Outside planning, **Start** records the current Planned Block immediately. When there’s no matching plan it opens the activity editor. The link icon in the header reveals **Task and note**. **Started earlier?** opens the timeline. Tap **Not tracking** for other options. **Plan Now** creates a Planned Block and starts tracking together. Review any later plans it would replace. Open a recording to follow its Task or Planned Block link.
4. While tracking, open **Focus → Notes**. For a linked Task, edit the Description. For a standalone recording, edit the Supporting Note. Exit Focus to keep the activity running. Choose **Switch** or **Stop** and check the planned and recorded columns before confirming an earlier time. Completing linked work stops tracking. Undo keeps that recording stopped.
5. Open the project selector and choose **Recurring Tasks** in Tasks. Change **Repeat** and cancel just that change, or choose **Set repeat** to apply it to the draft. Save the series separately. Back returns to Tasks.
6. Tap the last item in the floating dock to open **More**. The arrows beside the account name open **Customize**, where exactly three destinations stay pinned. Unpin one to promote the first destination in More. When More is empty, reorder the pins or replace one with a hidden destination. Drag the reorder handles between sections and tap the checkmark to save. Tap outside the menu to close it. A new session starts on Day. The selected date, search and filters belong to the current account session.
7. Choose **More → Settings** to open Preferences and sign out. Bob has a separate reading Task and New User starts empty. For a UI-only sample without a server, select **Open sample day** before signing in. The sample uses fixed Singapore dates and no account writes.

### Review a populated Day

With the Dev service running, use a second terminal to add sample plans and finished recordings around the current hour. This step is optional and writes only to the local synthetic Alice account.

```sh
backend/.venv/bin/python ios/Testing/fixture.py review-day
```

Open **Day → Today** as Alice. The blue column shows planned time and the teal column shows recorded time. Tap a planned block, open **Move or resize**, and move it five minutes. Try **Cancel → Keep editing** and **Cancel → Discard changes**. Tap the sliders in Day and choose **More options (…) → Show blocks as a list** to inspect short blocks. VoiceOver and accessibility text sizes use the list automatically. In **More → Settings → Appearance**, try Dark and then restore System. Changes to the synthetic account are visible on other clients using the same fixture.

## Compare with Android

Use the same synthetic account, date and Reporting Time Zone on both clients. Pin order stays local.

- Swipe horizontally on Day to preview the adjacent date at the same clock time. In a Google Calendar plan, check the event title, time range and source link. Recording becomes available after the start.
- In Trends, compare the period, share bar, percentage and recorded time. In Time Goals, expand two goals and select a different day in each. Recorded time crossing midnight contributes only its share on the selected day.
- In Conversation, the microphone fills the draft. Review the text and tap **Send**. Cloud transcription starts enabled each session. Turn it off in **Settings → Quick Tracking & voice** to use Apple Speech. When the cloud service fails and the phone supplies a transcript, an inline message identifies the fallback.

## Data and account boundaries

[Account admission](Timebox/Accounts/AccountSession.swift) must succeed before the app opens a saved planner. [Local storage](Timebox/Planner/AccountStorage.swift) uses an encrypted SQLite store scoped by origin and account with a device-local Keychain key. After bootstrap, selected [planner commands](Timebox/Planner/PlannerStore.swift) and [activity operations](Timebox/Tracking/TrackingStore.swift) survive interruption. A fresh launch still requires admission. Resolve rejected edits from sync status. In Change History → Needs review, check recording corrections that lost a response before signing out. Review Assistant confirmations in [Conversation](Timebox/Assistant/ConversationView.swift) before repeating an uncertain submission.

Sync or resolve outstanding Android edits before switching devices. Local drafts, queued commands, phone credentials and retry ownership stay on the originating installation. Account builds preserve existing reminders and omit single-user reminder delivery and inactivity check-ins.

## Build separation

| Scheme | App ID | Use |
| --- | --- | --- |
| TimeboxDev | `com.timebox.ios.dev` | Simulator only, loopback synthetic accounts and optional sample. Never distribute. |
| TimeboxReview | `com.timebox.ios.review` | Isolated HTTPS account testing and signed-phone qualification. |
| TimeboxBeta | `com.timebox.ios` | Optimized private-beta candidate. Only this scheme enables archiving. |

Each scheme embeds its own Quick Tracking control. Hosted builds without valid deployment settings keep sign-in closed. The [offline staging rehearsal](Testing/Staging.md) checks both Review launch states and generates a callback policy with reserved settings. See [accounts and callbacks](Testing/Accounts.md) for the required build settings, Apple team and domain setup, Google consent and the separate phone-plan gate. The repository supplies no production credentials. The [platform checklist](../docs/ios/platform.md) tracks hardware, provider and release requirements.

## Verification

Run these commands from the repository root. Choose an isolated iPhone simulator UUID from the T3 device list, separate from the interactive review phone.

```sh
# Swift package on macOS 15 or newer, no server required
swift test --package-path ios/TimeboxCore

# All three builds, control identities, package, Dev tests and Review launches
SIMULATOR_ID="<simulator UUID>" ios/verify.sh

# Just the staging rehearsal on a simulator with no Review account
SIMULATOR_ID="<simulator UUID>" ios/Testing/verify_staging.sh

# Same checks plus live synthetic Swift and XCUITest journeys using disposable Postgres
SIMULATOR_ID="<simulator UUID>" backend/.venv/bin/python ios/Testing/verify_account.py

# Local unsigned iPhoneOS archive with reserved placeholder settings, no upload
python3 ios/Testing/verify_archive.py

# Fault proxy, lost response, replay and isolation
TIMEBOX_BATTLE_PLAN_POSTGRES=1 backend/.venv/bin/python -m pytest -q ios/Testing/test_fixture.py
```

The [full account runner](Testing/README.md#full-account-and-simulator-check) checks each synthetic account directly. It covers the native UI, planner replay, Calendar, Assistant, Quick Tracking, external writes and authenticated WebSocket turns. Google, transcription and model outputs are scripted. The [macOS workflow](../.github/workflows/ios.yml) runs the server-independent checks. Reports default to `artifacts/ios/DerivedData/Logs/Test`. Set `RESULT_DIR` to separate outputs. The [Day checks](Testing/Day.md), [performance samples](Testing/Performance.md), [fault sequence](../docs/ios/verification.md#first-journey) and [signed-device checks](Testing/Accounts.md) cover additional scenarios.

For an interactive T3 review use `device_list`, `device_open`, then the bound agent-device command to install the Dev app from `Dev-iphonesimulator/Timebox.app` and open `com.timebox.ios.dev` with `--relaunch`. Inspect the snapshot and use `device_screenshot` for visual review. Build Android Dev with `-PdevApiPort=18056` to compare the same fixture.

### App Activity

Open **More → App Activity** or follow the link below the period controls in **Trends**. Choose **View app usage** to request individual Screen Time access. Use the sliders to pin the page through **Customize shortcuts** or turn on **Show apps in Day**. The same switch appears in **Day → Display settings** as **App Activity** and starts off.

**Overview** shows app usage and a tappable hourly chart. **Timeline** groups usage by hour. **Apps** sorts by time or pickups. Tap an app to see its breakdown. **View in Day** previews the **Apps** column for that day without changing your saved display settings. Tap an hour there to see the apps used then.

The report always excludes all Timebox variants, [Settings](https://support.apple.com/guide/deployment/depece748c41/web) and identifiable system navigation from app lists, totals, pickups, the Day lane and gap evidence. System navigation includes SpringBoard (the Home Screen), Spotlight, the sleep lock screen and UIKit system overlays. Camera, Maps, Phone and Photos count by default.

In **App Activity → settings → Excluded apps**, select individual apps in [Apple’s picker](https://developer.apple.com/documentation/familycontrols/familyactivitypicker), then choose **Save**. Categories and websites can’t be excluded. **Cancel** leaves the saved choice alone. Deselect an app or choose **Clear all** and save to include it again in past and future reports. These choices apply to anyone using this installation. [Revoking Screen Time access invalidates the tokens](https://developer.apple.com/documentation/familycontrols/familyactivityselection), so choose apps again after restoring access.

The extension compares exact [bundle identifiers](https://developer.apple.com/forums/thread/725570) and matching Screen Time [tokens](https://developer.apple.com/documentation/managedsettings/application/token) on the device. If neither identifies an excluded app, that activity remains visible. The extension never guesses an app’s identity from its display name.

The host stores only the selected opaque app tokens in a protected App Group directory excluded from backups. The [report extension](https://developer.apple.com/documentation/deviceactivity/deviceactivityreport) reads this file when custom exclusions are active. If the saved selection can’t be read, the report stays hidden. No usage data flows back to the host.

The report uses the account’s Reporting Day. When the day matches the iPhone’s local day, the report can also compare the previous day and show seven-day totals overall and per app. Otherwise it labels hours in iPhone time and skips those comparisons.

The report extension reads only the hours Screen Time makes available. Timebox never stores or syncs app usage. Screen Time doesn’t provide exact session boundaries here. In **Timeline → Review gaps**, choose an untracked interval to open the normal Log time sheet. The hourly totals can include activity outside the selected interval. Only saving the log creates an Actual Block.

For signed builds, enable Family Controls and [App Groups](https://developer.apple.com/documentation/xcode/configuring-app-groups) on both the host App ID and its matching `.activity` extension. Register `group.com.timebox.ios.review.activity` for Review and `group.com.timebox.ios.activity` for Beta. The simulator-only Dev build uses `group.com.timebox.ios.dev.activity`. The project’s `TIMEBOX_ACTIVITY_GROUP` must match `TimeboxActivityGroup` in both built Info.plists and the App Group in both provisioning profiles. Request Family Controls distribution approval for both targets and refresh the profiles before distribution.

Verify on a signed iPhone. Switch between Maps and Photos via Timebox, Settings and the Home Screen. Compare today and yesterday with the other apps’ Screen Time totals. Exclude Photos, cancel once and then save. Verify that only Maps counts across all tabs, Day, and a gap log. Cancel the log and check that Actual hasn’t changed. Relaunch, clear the selection and save. Verify that Photos returns and the built-in exclusions remain. Revoke access in Settings → Screen Time and verify the report and lane disappear. Restore access and check the selection is empty. Simulator tests cover packaging, local selection storage and the permission screen. A signed device is needed to verify the picker and filtered reports with real data.
