# Android emulator ownership

Interactive emulator work goes through T3 Code's Device panel by default:
follow `docs/agents/t3-devices.md`. Use this helper for instrumentation tests
and to recover or release a device it reserved. Switch interactive work to this
helper only when the user explicitly requests it.

## Acquire and use

Run from the repository root with Python 3.9+ and JDK 17+. On Windows use
`python` in place of `python3`. Unit tests and APK builds need no reservation.

Install Android SDK Platform-Tools, Emulator and the Google Play image specified
in [the pool configuration](../../scripts/android-emulator.json). Native Apple
Silicon Python uses `system-images;android-36.1;google_apis_playstore;arm64-v8a`.
Intel Macs and Windows use `system-images;android-36;google_apis_playstore;x86_64`.
Set `ANDROID_SDK_ROOT`, `ANDROID_HOME` or `sdk.dir` in `android/local.properties`.
On macOS the helper also checks `~/Library/Android/sdk`. Set `JAVA_HOME` to
the JDK on macOS. The helper runs the Android Gradle wrapper directly there.

For a focused check, then the full suite, use

```sh
python3 scripts/android-emulator.py test --owner "task-id: smoke" connectedDebugAndroidTest -Pandroid.testInstrumentationRunnerArguments.class=com.timebox.android.ActivityInstantPlatformTest
python3 scripts/android-emulator.py test --owner "task-id: UI tests"
```

`test` cold boots a disposable headless emulator, sets `ANDROID_SERIAL` for
Gradle and releases the device after success or failure. Arguments after the
owner replace the default `connectedDebugAndroidTest` command, so include the
task when filtering. On macOS, headless runs disable UWB, Bluetooth and the
Wi-Fi packet streamer to avoid startup hangs when the shared network simulator
is unavailable. Use a separately assigned device for tests requiring those radios.

## Explicitly requested interactive helper sessions

`acquire --extra --owner "task-id: additional emulator"` reserves a separate
managed slot beyond the configured baseline without changing shared
configuration or existing reservations. The extra device uses the same token,
command, release, and review lifecycle.

For interactive work, capture the token printed by `acquire`:

```sh
python3 scripts/android-emulator.py acquire --owner "task-id: prototype"
python3 scripts/android-emulator.py adb TOKEN install -r android/app/build/outputs/apk/debug/app-debug.apk
python3 scripts/android-emulator.py adb TOKEN shell am start -n com.timebox.android/.MainActivity
python3 scripts/android-emulator.py gradle TOKEN connectedDebugAndroidTest
python3 scripts/android-emulator.py renew TOKEN
python3 scripts/android-emulator.py release TOKEN
```

Use the exact returned token. The helper selects the serial for ADB and sets
`ANDROID_SERIAL` for Gradle. Device operations are serialized and revalidate
ownership under a kernel lock. Global ADB commands, including server restarts,
are excluded. Use separate worktrees for concurrent builds. Commands outside
the helper remain a behavioral boundary: raw ADB, IDE test launches, and other
device tools can bypass these safeguards, so use the helper for every operation on its reservations.

Renew during gaps in interactive work before the configured lease expires.
Active commands renew automatically. Expiration never reallocates a device by
itself. Release temporary work after success or failure without asking the user.
Release removes the device's writable storage, AVD registration, and emulator log;
capture any diagnostic evidence needed before releasing it. Shared SDK images remain installed.

## Leave a review

Install and launch the updated app, verify the intended screen, then run:

```sh
python3 scripts/android-emulator.py review TOKEN
```

Name the device serial, token, storage root, and pending review in the final response.
Review holds do not expire. When the user finishes reviewing, or after successfully
performing their requested merge, release the matching review with
`release TOKEN --review-done`. Match the recorded owner and worktree to the task;
preserve unrelated comparisons and any device the user explicitly asked to keep.
Complete this before removing the merged worktree or a backend needed by the review.
When revising the same review, use `resume TOKEN`, update that device, and mark it
for review again. These actions need no additional routine confirmation.
A task merely finishing leaves its pending review available.

## Inspect and recover

```sh
python3 scripts/android-emulator.py status
python3 scripts/android-emulator.py status --summary
python3 scripts/android-emulator.py recover TOKEN
```

Default status is the reservation JSON list. Summary reports the actual resolved
root, free bytes, logical file lengths, allocated disk bytes, reservation counts,
and cleanup errors. Logical lengths can exceed physical allocation for sparse
images. Both forms are read-only; an absent pool remains absent.

Recovery accepts expired active reservations and retries `cleanup_pending`
immediately. It obtains the device operation lock, checks leftover command markers,
records cleanup intent, stops the matching emulator, verifies process exit, deletes
only that device's files, then frees the slot. Failed or interrupted cleanup keeps
the slot unavailable and records an error. Retry `release TOKEN` or `recover TOKEN`;
device operations and review/resume are blocked until cleanup finishes.
Old tokens cannot operate after release. Uncertain command startup or a live
host process blocks recovery. Interrupted Gradle commands also require checking
their descendants, even if the launcher has exited. For an interrupted startup, inspect the recorded
task and host processes; remove its `operation-N.json` marker only after verifying
the entire command and its descendants have ended. Never remove registry or lock
files to bypass ownership. Emulator launch identities include process creation
times and observed descendants. A `starting` launch record means startup was
interrupted before identity was confirmed: inspect the processes and descendants
before repairing that record. A live emulator with offline ADB remains pending;
verify that the recorded process has exited before retrying cleanup. PID alone is insufficient.

## Pool and isolation

The per-user pool is `~/TimeboxRuntime/emulators`. All participating
worktrees and terminals must resolve this to the same physical directory and registry.
SQLite transactions allocate atomically;
per-device kernel locks prevent release while a command is running. Treat this
directory as local operational state, not version-controlled project content.

`scripts/android-emulator.json` defines the baseline slot count, port range,
lease duration, installed system-image path, and display configuration. Ordinary
`acquire` reuses free baseline slots first, then grows past that baseline.
Change the JSON only when all slots are free and all participating worktrees
can use the same configuration.
Allocation checks `min_free_space_gib` on the pool's drive inside the transaction.
This is a minimum-free-space guard, not a reservation of future disk growth. On
rejection, inspect status and release completed work; preserve pending reviews.
Both profiles use stock Android with Google Play, a 1080×2424 display at
density 420, 4 GB RAM and font scale 1.0.

Managed AVDs have separate storage and names `timebox-agent-01`, etc. Each new
reservation wipes only its managed AVD and cold boots it; release stops it and
deletes its individual files. Small registry and kernel-lock files remain reusable.
Existing personal emulators are not adopted, reset, or stopped. A port occupied
by an unrelated emulator fails safely. Personal emulators are outside this pool.

The pool isolates devices, not backend data. Debug apps default to port 8001;
before a flow that writes data, configure an isolated test backend/database or
explicitly coordinate its data ownership. A retained review may also depend on
keeping its backend and worktree available.

## Validate helper changes

Run `python3 -m unittest discover -s scripts/tests -p 'test_android_emulator*.py'`,
then run the focused instrumentation check above. Compare `status --summary`
before and after. Confirm the test emulator exited, its files were removed and
unrelated reservations were preserved. If a release failed, inspect the recorded
cleanup error before recovery. For changes to review holds, also test the
review, resume and release transitions.
