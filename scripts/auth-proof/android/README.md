# Run the Android Google sign-in proof

Use this debug-only Android app to check Google sign-in through Supabase for Timebox #343. The app uses package `com.timebox.authproof`. It runs beside Timebox and has its own Gradle project.

## Run the local checks

Use JDK 17 and Android SDK Platform 34. Set `JAVA_HOME` and `ANDROID_HOME` for your installations. From the repository root, run the proof's JVM tests with the existing Android Gradle wrapper.

```sh
./android/gradlew -p scripts/auth-proof/android testDebugUnitTest
```

The tests exercise the authorization URL, callback validation, one-use and expired attempts, and the authenticated user check with synthetic HTTP responses.

## Configure a test provider

1. Create a disposable hosted Supabase project. Copy its 20-character project ref and `sb_publishable_` key.
2. In Google Cloud, configure the OAuth consent screen for testing and add two Google test accounts. Create a **Web application** OAuth client. Add `https://<project-ref>.supabase.co/auth/v1/callback` as its authorized redirect URI.
3. In the Supabase project's authentication settings, enable Google. Enter the Google client ID and secret there. Enable new user sign-ups for the test accounts if needed. [Supabase Google setup](https://supabase.com/docs/guides/auth/social-login/auth-google)
4. In the Supabase project's authentication URL configuration, add `com.timebox.authproof://oauth/callback/*` to **Redirect URLs**. The wildcard permits one random path segment generated for each sign-in attempt. [Supabase redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls)

## Verify on Android

1. Open `scripts/auth-proof/android` as a standalone project in Android Studio. Select Gradle 8.11.1 and JDK 17 in the project's Gradle settings. Run the `debug` variant on an assigned Android test device with a browser.
2. Enter the test project ref and publishable key in **Timebox Auth Proof**. Tap **Sign in with Google** and complete sign-in in the browser. If the browser asks to open the app, accept.
3. Confirm the app shows **Google identity verified** and two identifier fingerprints. The app exchanges the one-use code and checks that Supabase's `/auth/v1/user` returns the same Supabase user ID and Google subject as the exchange. It prints neither raw ID.
4. Repeat sign-in with the same account and confirm both fingerprints match. Select the other test account and confirm both fingerprints change. Cancel a sign-in and confirm that a fresh attempt still works.

The proof keeps the verifier and session tokens in memory. If Android recreates the activity while the browser is open, start a new attempt. The proof accepts successful callbacks only for the active nonce and before its ten-minute deadline. A private-use URI scheme can be claimed by another installed app. PKCE binds the code to this app's verifier, and the live test must confirm that the device's browser delivers the callback. Use a verified HTTPS App Link for a production design. Persistent sessions, remote sign-out, and backend token validation are outside this proof.
