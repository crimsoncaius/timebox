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

## Windows offload

Choose the host before reserving a device. Prefer the external Windows
desktop for compatible instrumentation when reachable and idle enough.
From the Mac, check the SSH alias and the desktop's pool without starting a
second agent or booting a device:

```sh
ssh -o BatchMode=yes -o ConnectTimeout=5 timebox-desktop hostname
ssh timebox-desktop 'cd /d "%USERPROFILE%\Desktop\timebox" && git rev-parse HEAD && python scripts/android-emulator.py status --summary'
```

Check host load, free disk, active builds, reservations and required SDK
image. Windows has its own pool and no Mac queue or hard concurrency cap.
Never assume a stopped review device is free. Preserve reviews and pending
cleanup owned by others. If the host is unavailable, busy or incompatible,
use the local workflow unless the user explicitly required Windows.

Use an isolated Windows checkout matching the exact revision and local
changes under test. Verify the commit and relevant file contents, including
new files. SSH does not sync source. Never reset the desktop's shared checkout
or copy secrets. From that verified checkout, run the [test command](#acquire-and-use)
with `python` and a unique owner. Set `ANDROID_SDK_ROOT` for that process if
needed. Keep the SSH session alive and collect the exit code and test reports.
Afterward check pool status, including after a disconnect. Release or recover
only your own reservation. Report the host, revision and results.

Do not race a Windows launch against a pending Mac request. For interactive
work follow the [Windows Device panel workflow](t3-devices.md#windows-device-panel).

## Mac admission

On macOS, `test`, `acquire` (including `--extra`) and
[T3 reservations](t3-devices.md#mac-emulator-admission) share a **two emulator**
limit per local user across worktrees. Each grant requires 20 GiB plus 5 GiB
per projected guest on the pool volume (25 GiB for one, 30 for two). Recheck
free space before standalone builds and defer below 25 GiB. The helper checks
the 20 GiB floor again before boot and Gradle. Leave space for other work.
There is no reservation of physical bytes or interruption of running builds.

Run one request per need in a persistent command session. Continue independent
work and collect that session's result. SQLite serializes grants in enqueue
order among eligible requests. A busy assigned device can be skipped. Waiters
retry every two seconds, including when disk space recovers. Inspect
`status --summary` for ticket, owner, worktree, candidates and granted T3 device.
Ctrl-C or `python3 scripts/android-emulator.py cancel TICKET` cancels a wait.
If grant won the race, inspect status and use the matching release procedure.

After a crash or restart, another request prunes waits without a heartbeat for
60 seconds. Requeue interrupted work. A T3 hold is pruned only when its AVD
is absent and 30 minutes have passed since grant or last observed running.
Running reviews continue to count. Managed slots, including expired leases,
reviews and failed cleanup, count until safely released. For your own expired
slot follow [recovery](#inspect-and-recover). Never recover another chat's
device to make room. A blocked queue may require the owning chat to act.

The Mac process scan counts QEMU guests even from older worktrees, matching
by AVD name to avoid counting a reservation twice. Unknown names consume
capacity. T3 and older helpers cannot be intercepted. Concurrent uncoordinated
starts, other users, remote hosts and standalone builds remain outside the
atomic gate. Use updated checkouts on the same host and account.

### Sizing evidence

On 2026-12-20 this 14-core, 48 GiB Mac already had three Pixel reviews or
interactive guests and two managed guests. At 11:03 free disk was 22.3 GiB,
CPU idle 6.1%, one-minute load 41.7, compressor 20 GiB, normal memory pressure
and zero swap. Five Gradle wrappers were visible together. Two Dev test/build
wrappers were still present after 4m16s and 3m43s elapsed (including waiting).
At 11:05:30 free disk was 23.1 GiB and CPU idle 0.3%. By 11:05:53 four guests
were visible, disk was 19.0 GiB, idle 0%, load 34, compressor 12 GiB, pressure
normal and swap still zero. These are mixed host samples. They cannot identify
individual build costs or successful build durations.

No extra load was safe. Two is a provisional ceiling using the existing
baseline, below the observed saturated four to five guests. The 5 GiB allowance
rounds up the observed 4.1 GiB host swing. Neither is a verified worst case.
For a future local trial start with a timed Dev build alone, then one focused
test below, then two in separate worktrees if eligible. Sample `df -k .`,
`top -l 1 -n 0`, `sysctl kern.memorystatus_vm_pressure_level vm.swapusage`
and elapsed build times. Stop escalation below 26 GiB free or the admission
threshold, at one-minute load >=14, elevated pressure, swap growth or doubled
build time. Release only owned disposable resources. No paid providers.

## Explicitly requested interactive helper sessions

`acquire --extra --owner "task-id: additional emulator"` reserves a separate
managed slot number beyond the baseline within the Mac limit, without changing shared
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
`acquire` reuses free baseline slots first. Outside macOS the pool can grow
past that baseline.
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
by an unrelated emulator fails safely. Personal emulators remain unmanaged.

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
