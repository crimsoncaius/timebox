# Timebox web auth proof

This localhost client tests Google sign-in through Supabase PKCE for Timebox issue #343.

## Run the proof

1. Enable Google in a disposable Supabase project. In the Google OAuth client, allow the Supabase Auth callback shown in the project's Google provider settings. For a hosted project it is `https://your-project.supabase.co/auth/v1/callback`.
2. Add `http://127.0.0.1:4174/` to the Supabase Auth redirect allow list.
3. From this directory, run the following commands with Node.js 22 or later. Replace the sample URL and key with the project's HTTPS origin and publishable key.

   ```sh
   npm ci
   SUPABASE_URL=https://your-project.supabase.co \
     SUPABASE_PUBLISHABLE_KEY=sb_publishable_example npm start
   ```

4. Open http://127.0.0.1:4174/ and select **Sign in with Google**. Confirm that the page reports **Google subject recorded**.
5. Select **Sign out**, then sign in with the same Google account in the same tab. Confirm that the page reports **Google subject matched**.
6. Select **Sign out** again and reload. Confirm that the page still reports **Signed out**.

The page compares the Google provider identity ID returned by Supabase Auth. Its baseline stays in this tab's session storage across sign-outs. Close the tab to reset it. The page displays comparison results and session status.

## Test without credentials

```sh
npm ci
npx playwright install chromium
npm test
```

The browser test uses synthetic Supabase responses to check the PKCE challenge, callback cleanup, Google subject comparison, and sign-out after reload. A separate live run against the disposable project confirmed callback cleanup, session restoration, sign-out persistence, matching subjects on repeat sign-in and a different subject for a second Google account.
