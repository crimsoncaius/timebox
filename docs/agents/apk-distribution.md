# APK distribution

APKs go to the `Timebox` folder in the owner's Google Drive (My Drive). Use these
folder IDs directly instead of searching:

| Folder             | ID                                  | Holds                                                   |
| ------------------ | ----------------------------------- | ------------------------------------------------------- |
| `Timebox/`         | `1cQeovW79hud_Zi4SwjveJbIrnnnTtbES` | Only the three folders below                            |
| `Timebox/Current/` | `1HjLDPMum6Nury-3wDD8_YiE9hRSL-YYc` | Exactly one APK: the latest `master` build              |
| `Timebox/Archive/` | `1_Fsux69P_BclgXT3e-3tGSR7rmJ7K5Gl` | Every earlier `master` build                            |
| `Timebox/Testing/` | `1uX9vHwels1SebK5T8pkpK5g4DvWS3_ei` | One subfolder per issue: review and prototype builds    |

## Choose the build

- **Daily app** (“upload the latest APK”) uses the production account-enabled
  `release` variant from `master`, package `com.timebox.android`, signed with
  **Timebox Android Release**. Only this build goes in `Current/`.
- **Testing** builds use an issue suffix and go in `Testing/#<n> <short title>/`.
  Never distribute Dev. The ordinary debug APK has the daily package name but
  a different certificate and configuration. It cannot update the daily app.

An explicit source or destination overrides the corresponding default. Keep the
signing and package checks for the intended app.

## Build the daily app on the signing Mac

Use a clean checkout of the requested commit. For the default, fetch
`origin/master` and verify it matches HEAD. Record `git rev-parse HEAD` and its
first eight characters. Preserve unrelated work in a separate checkout.

Use JDK 17 or newer. Set the four [account properties](../../android/README.md#configured-account-builds-343-350-353-354-358)
from the approved production configuration. The values are the HTTPS API origin
with trailing slash, Supabase project ref, **publishable** key and verified HTTPS
callback hostname. Use only public client values. If needed, confirm them against
the last known working production-signed APK in Archive. Never use the example,
staging, emulator or single-user settings. Check inherited Gradle properties for
review, prototype, sync and API overrides.

From `android/` with these four environment variables set, run the following
in Bash. Keep the signing password in macOS Keychain. Never log it or pass it
as a command argument.

```bash
set -euo pipefail
: "${ORG_GRADLE_PROJECT_accountApiBaseUrl:?}"
: "${ORG_GRADLE_PROJECT_accountSupabaseProject:?}"
: "${ORG_GRADLE_PROJECT_accountSupabasePublishableKey:?}"
: "${ORG_GRADLE_PROJECT_accountCallbackHost:?}"
./gradlew testReleaseUnitTest assembleRelease

bt="${ANDROID_HOME:?}/build-tools/34.0.0"
out=$(mktemp -d)
apk="$out/Timebox-master-$(TZ=Asia/Singapore date +%F)-$(git rev-parse HEAD | cut -c1-8).apk"
unsigned=app/build/outputs/apk/release/app-release-unsigned.apk
"$bt/zipalign" -c 4 "$unsigned"
security find-generic-password -s 'Timebox Android release signing' -w |
  "$bt/apksigner" sign --ks "$HOME/.local/share/timebox-signing/android-release.p12" \
    --ks-type PKCS12 --ks-key-alias timebox --ks-pass stdin --out "$apk" "$unsigned"
"$bt/apksigner" verify --verbose --print-certs "$apk" > "$out/signer.txt"
fingerprint=1fc8763c3ceff883f2cf74dd99d14d95bfc38efbe88904709c03062966431d3b
grep -Fx "Signer #1 certificate SHA-256 digest: $fingerprint" "$out/signer.txt"
grep -Fx "Number of signers: 1" "$out/signer.txt"
"$bt/aapt" dump badging "$apk" > "$out/badging.txt"
grep -F "package: name='com.timebox.android'" "$out/badging.txt"
if grep -q '^application-debuggable' "$out/badging.txt"; then exit 1; fi
stat -f %z "$apk"
shasum -a 256 "$apk"
```

Require a successful build and tests. The final file is `$apk` in the temporary
output directory. Do not upload the unsigned Gradle output or a signing sidecar.
Verify the signed APK contains `assets/QuickOwner/owner.onnx` and
`assets/QuickOwner/tokenizer.json` with the [pinned digests](../../scripts/prepare_phone_router.py),
and the matching `lib/arm64-v8a/libonnxruntime.so` and JNI library.
Check the generated release BuildConfig for `MULTI_USER=true`, production
endpoints and the expected sync settings.
Confirm the callback host's `/.well-known/assetlinks.json` associates this package
with the same release SHA-256. Stop on any mismatch or missing key. Never substitute
the debug key, generate a replacement or sign a debug APK for production.

## Verify an in-place update

When the owner assigns a phone, follow the [device workflow](t3-devices.md).
Use its serial to read the installed base APK path with
`adb -s "$serial" shell pm path com.timebox.android`. Pull only that base APK
and use `apksigner verify --print-certs` to compare the signer with the new file.
Without a phone, compare against a verified prior production release. A previous
upload alone does not prove compatibility.

On a mismatch or `INSTALL_FAILED_UPDATE_INCOMPATIBLE`, stop and report the two
fingerprints. Never uninstall or clear data to force an update. When installation
is requested, use `adb -s "$serial" install -r "$apk"` for an in-place update.
Read the new base path again and compare its SHA-256 with the local file.
Use the bound device command to open `com.timebox.android` and check the snapshot.
Keep the same signed file unchanged for upload.

## Build for testing

From a clean branch checkout, run `./gradlew testDebugUnitTest assembleDebug
-PreviewApplicationIdSuffix=.issue<n>` in `android/` on macOS, or
`.\scripts\android-gradle.ps1 testDebugUnitTest assembleDebug -PreviewApplicationIdSuffix=.issue<n>`
from the root on Windows. Replace `<n>` with the issue number. Supply any required
prototype or review flags. Verify the output `android/app/build/outputs/apk/debug/app-debug.apk`
has package `com.timebox.android.issue<n>` so it installs beside the daily app.
Record the commit, byte size and SHA-256 and keep a stable copy for upload.

## Upload and verify

1. Copy the APK into the `Timebox` folder that Google Drive for desktop syncs, and
   let it upload. An APK is too large to pass through the Google Drive connector,
   which only accepts file contents inline. On the Mac the folder is
   `~/Library/CloudStorage/GoogleDrive-*/My Drive/Timebox/`. Name the file with the
   upload date in `Asia/Singapore`:
   - **Release build:** first move the APK currently in `Current/` to `Archive/`,
     then copy in `Timebox-master-YYYY-MM-DD-<commit8>.apk` to `Current/`.
     `Current/` then holds exactly one file.
   - **Testing build:** copy `Timebox-#<n>-<label>-YYYY-MM-DD-<commit8>.apk` to the
     issue's `Testing/` subfolder, where `<label>` names the option (`option-a`) or
     is `review`.
2. Sync takes about a minute. Find the file through the Google Drive connector by
   its exact name, retrying for a few minutes, and use the file ID and link it
   returns. If search misses a synced file on macOS, read its ID with
   `xattr -p 'com.google.drivefs.item-id#S' "Current/$name"` from the Timebox
   folder, with `name` set to the uploaded filename. Retrieve metadata through
   the connector by that ID. Confirm the exact filename, MIME type,
   parent folder and byte size match the local artifact. When Drive exposes a
   checksum, compare it with a local hash using the same algorithm. A mismatch is an
   unsuccessful verification; report it instead of calling the upload verified. If
   checksums are unavailable, state that verification covered metadata and size.
3. Return the Drive link, source commit, filename, build/test result and verification
   result. Report any Git push status separately from the upload status.

Keep previous files in Drive. Never delete files, overwrite an archive entry
or change sharing permissions. Mark any incompatible debug upload clearly
when moving it to Archive.

Uploading an APK does not establish that a particular feature works against the
user's running backend. Report feature availability only to the extent separately
verified.
