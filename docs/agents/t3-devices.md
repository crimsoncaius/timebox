# T3 Code device workflow

Use T3's Device panel for interactive Android work. For instrumentation tests,
use the [isolated emulator helper](android-emulators.md). Its disposable devices
are separate from the Pixel 9 emulators used for review.

## Emulators

Check `device_list` on the target host. Choose the Pixel 9 with the highest
installed API level. Compare the number after `API_` in the name. For example,
`Pixel_9_API_37_2` is a second API 37 device.

- Reuse this chat's matching device under `open`, otherwise choose an unbooted
  device at that API level. Use one interactive emulator per chat.
- Leave booted devices outside this chat's `open` list alone. If all matching
  devices are busy or missing, ask before using another API, model or physical device.
- Reinstalling can preserve app data. Check the signed-in account before testing.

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
3. Call `device_open` with the selected host and device IDs. Use the returned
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
