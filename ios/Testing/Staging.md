# Prepare Timebox Review in the simulator

Use [Timebox Dev](README.md) for an interactive planner with synthetic accounts. **Timebox Review** checks the hosted sign-in configuration. The [offline preparation tool](staging.py) needs Python 3 and no signing identity. It validates public build settings, writes a simulator configuration and optionally prepares the Apple App Site Association file for a dedicated callback host.

## Rehearse without a deployment

Run from the repository root on a Mac with Xcode. The [example](../Config/Staging.json.example) uses reserved domains, a placeholder project and synthetic public key. The example build can show **Continue with Google**. Leave the browser closed. There is no account service behind the example.

Choose an isolated iPhone simulator with no saved Review account. The [automated rehearsal](verify_staging.sh) runs the configuration tests and launches Review twice. The [UI test](../TimeboxUITests/ReviewSignInUITests.swift) checks that an unconfigured build explains the missing settings and that only the configured build offers Google sign-in. Both launches supply Dev arguments and check that no synthetic accounts, sample or planner appear. The runner inspects the app, extension and local callback file without opening the browser. It is included in [the simulator suite](../verify.sh).

```sh
SIMULATOR_ID="<simulator UUID>" ios/Testing/verify_staging.sh
```

Each state must produce one passing test. A skipped or missing test fails the rehearsal. The generated files and result bundles live in a new `review.*` directory under `artifacts/ios` or the configured `RESULT_DIR`.

To inspect the generated files and build without launching a simulator, run the individual steps below.

```sh
stage=$(mktemp -d)
settings=ios/Config/Staging.json.example
python3 ios/Testing/staging.py "$settings" --output "$stage/Review" --app-prefix A1B2C3D4E5
xcodebuild -project ios/Timebox.xcodeproj -scheme TimeboxReview \
  -destination 'generic/platform=iOS Simulator' -derivedDataPath "$stage/Build" \
  -xcconfig "$stage/Review/Review.xcconfig" -quiet build
python3 ios/Testing/staging.py "$settings" --app-prefix A1B2C3D4E5 \
  --check-aasa "$stage/Review/.well-known/apple-app-site-association" \
  --check-app "$stage/Build/Build/Products/Review-iphonesimulator/Timebox.app"
python3 -m unittest discover -s ios/Testing -p 'test_staging.py'
```

The output directory must be new. Omit `--app-prefix` and `--check-aasa` to skip the association file. The generated settings apply only to the Review configuration for the iPhone Simulator SDK. The tool escapes the two slashes in the HTTPS origin for Xcode. It checks the expanded origin, project, public key, callback hostname, disabled personal plans and the two Review bundle identities in the built app.

## Prepare an isolated deployment

1. Copy the example to an ignored location such as `artifacts/ios/staging.json`. Set the four public values from [account build settings](Accounts.md#build-settings). Keep server credentials out of the input and keep generated files local. Run `python3 ios/Testing/staging.py artifacts/ios/staging.json` to validate the values without writing any files. The checks follow [AccountDeployment](../Timebox/Accounts/AccountProvider.swift). They cannot establish that a domain belongs to staging or that the public key belongs to the specified project.
2. Use that input in the rehearsal. Keep the Review API, Supabase project and callback host separate from production. Follow the [account rollout](../../docs/account-rollout.md) for the isolated API, Google provider and invited account. Allow `https://<callback-host>/callback/*` in that project's redirect list. The [Calendar callback](Accounts.md#google-calendar) returns to the API separately.
3. When the registered app identifier is available, replace the synthetic prefix with the App ID prefix from the Review app's application identifier. The association file should authorize only `<prefix>.com.timebox.ios.review` for `/callback/*`. Serve just that file at `https://<callback-host>/.well-known/apple-app-site-association`. Keep the generated xcconfig and build directory off the web server. The `--check-aasa` option compares a local JSON copy with this exact policy for a dedicated host. It rejects additional apps or broader routes. It cannot verify DNS, HTTPS, deployment or device routing.
4. Keep the [signed-device checks](Accounts.md#timebox-sign-in-and-account-controls) open. The [associated domain entitlement](../Config/Timebox.entitlements) is applied on the device build. Universal-link dispatch after cold launch, lock-screen activation, speech capture and external provider authorization need separate evidence. See [platform readiness](../../docs/ios/platform.md).
