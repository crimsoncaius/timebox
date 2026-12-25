# T3 Code device workflow

Use T3's Device panel for interactive Android work. For instrumentation tests,
use the [isolated emulator helper](android-emulators.md). Its disposable devices
are separate from the emulators used for review.

## Emulators

Check `device_list` on the target host. Use one interactive emulator per chat.
Reuse this chat's suitable device under `open` or choose an unbooted emulator.
Leave other chats' booted or reserved devices alone. Physical devices require
explicit user assignment.

- On Windows, use [any available emulator](#windows-device-panel).
- On macOS, prefer available Pixel 9 emulators in descending API order, then
  other compatible emulators. Switch API level or model without asking.
  Exclude `Pixel_9_API_37_9`, the user's design reference emulator, unless
  they explicitly assign it. Never wipe or delete it. If all eligible
  devices are busy, wait in the shared queue below.

Reinstalling can preserve app data. Check the signed-in account before testing.

## Steps

1. For an explicitly assigned daily phone update, use the
   [production release and in-place update checks](apk-distribution.md)
   instead of the development build and install commands below.
   Choose the [Android build](../../android/README.md#local-accounts-without-google-353).
   Default to Timebox Dev with synthetic data. Check server ownership before a
   restart, which discards all Dev sessions and data. Use Timebox Review for
   OAuth and callbacks, or ordinary debug for single-user behavior.
2. Build from `android/` with `./gradlew testDevUnitTest assembleDev` for Dev
   or `./gradlew testDebugUnitTest assembleDebug` for ordinary debug. Follow
   the Android README for Review flags and Windows commands.
3. On macOS follow [admission](#mac-emulator-admission) before a new emulator
   open. Call `device_open` with the selected host and device IDs. Use the returned
   command in place of `<agent-device>` below. Use the returned host and device
   IDs for later T3 calls. Record the booted serial for review.
4. Install and launch the matching build. For Dev, from `android/` run

   ```text
   <agent-device> install com.timebox.android.issue353.dev app/build/outputs/apk/dev/app-dev.apk
   <agent-device> open com.timebox.android.issue353.dev --relaunch
   <agent-device> snapshot -i
   ```

   For Review use `com.timebox.android.issue353`, and for ordinary debug use
   `com.timebox.android`. Both use `app/build/outputs/apk/debug/app-debug.apk`.
5. Confirm the snapshot shows Timebox. An `Opened:` line can appear even when
   Android rejects a launch. If the launcher remains visible, repeat the launch
   with `--debug` to inspect Android's response. Exercise the affected flow and
   use `device_screenshot` for visual checks.

Follow T3's device error instructions. Quote the error, follow its advice once,
then report a repeat failure and stop device work. Switch interactive routes
only at the user's explicit request.

## Windows Device panel

For a Windows review, use the linked Windows T3 environment's Device panel.
Run `device_list` there and choose any available emulator, including `Pixel_9a`.
No user assignment or confirmation is needed for the model or API level.
Follow the same [steps](#steps) and [shutdown checks](#lifecycle) in that
environment. Identify devices by host, AVD and serial since serials can
repeat across machines. Verify the build matches the work under review and
that the emulator can reach its intended backend.

The Mac thread can show a screenshot copied from Windows. Link the owning
Windows thread for live interaction. The SSH alias alone does not add a
Windows device to the Mac panel. Use SSH for builds and file transfer,
and T3 device tools for interactive control.

## Mac emulator admission

Reuse this chat's matching open emulator directly. Existing running guests count
automatically. Physical phones do not need emulator slots. For a new emulator,
after the build run this on the device host from the repo root. Substitute the
eligible AVD names from `device_list` in preference order. Include busy
candidates so one request can choose the first available emulator or wait.
For an explicit assignment pass only that AVD.

```sh
python3 scripts/android-emulator.py reserve-t3 --owner "task-id: review" Pixel_9_API_37 Pixel_9_API_36 Pixel_9_API_35
```

Keep the [queue command](android-emulators.md#mac-admission) running while
doing independent work. Save its returned token. Immediately refresh
`device_list` and open only the returned name using its T3 IDs. If busy,
missing, or the grant is over 30 minutes old, do not open it. Recheck
`status --summary`, release an unused hold once confirmed down, and requeue
if needed. If another session took it, never shut it down. On open failure
follow the error rules and release only after confirming it is down.
The helper never opens or controls a T3 device.

## Launching a specific screen

Use the bound command's `help open` for supported launch options. For a deep
link on macOS, quote the entire URL in the shell, including any literal `&`.
For `--activity` with a suffixed package, use the fully qualified class name.
Keep the `DEFAULT` category on the [launcher filter](../../android/app/src/main/AndroidManifest.xml)
so agent-device can launch the app on API 33+.

## Lifecycle

Leave the updated app in front for review and report its serial. Keep any
required backend available. Stop temporary devices when testing ends.

When review finishes or the requested merge into `master` succeeds, stop the
review emulator before removing its worktree. Only stop devices this chat opened.
Check `open` first, call `device_close` with the host, booted device ID and
`shutdown: true`, then confirm `booted: false` with `device_list`. Report any
device still running. Closing the panel or archiving a chat can leave it running.

After confirming shutdown on macOS, release this chat's hold from its worktree
with `python3 scripts/android-emulator.py release-t3 TOKEN`. Keep the hold
through review. If a hold has already expired, verify its absence in
`status --summary`. Never release a different token.
