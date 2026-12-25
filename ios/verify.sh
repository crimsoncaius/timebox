#!/bin/bash
# Run on macOS. Pick an isolated simulator through T3, or let the CI job choose its own.
set -euo pipefail
cd "$(dirname "$0")"
python3 ../scripts/prepare_phone_router.py --ios
project=Timebox.xcodeproj
if [[ -z "${SIMULATOR_ID:-}" && "${GITHUB_ACTIONS:-}" == true ]]; then
    SIMULATOR_ID=$(xcodebuild -project "$project" -scheme TimeboxDev -showdestinations |
        sed -nE '/platform:iOS Simulator,.*name:iPhone /s/.* id:([A-Fa-f0-9-]{36}),.*/\1/p' | sed -n '1p')
fi
: "${SIMULATOR_ID:?Set SIMULATOR_ID to an available iPhone simulator UUID.}"
results="${RESULT_DIR:-$PWD/../artifacts/ios}"
mkdir -p "$results"
results="$(cd "$results" && pwd)"
derived="$results/DerivedData"

swift test --package-path TimeboxCore
for variant in Review Beta Dev; do
    case "$variant" in
        Review) identifier=com.timebox.ios.review ;;
        Beta) identifier=com.timebox.ios ;;
        Dev) identifier=com.timebox.ios.dev ;;
    esac
    args=(-project "$project" -scheme "Timebox$variant" -derivedDataPath "$derived"
          -destination "platform=iOS Simulator,id=$SIMULATOR_ID" -quiet)
    if [[ "$variant" == Dev ]]; then
        xcodebuild "${args[@]}" -parallel-testing-enabled NO test
    else
        xcodebuild "${args[@]}" build
    fi
    plist="$derived/Build/Products/$variant-iphonesimulator/Timebox.app/Info.plist"
    [[ "$(plutil -extract TimeboxEnvironment raw "$plist")" == "$variant" ]]
    [[ "$(plutil -extract CFBundleIdentifier raw "$plist")" == "$identifier" ]]
    activity="${plist%/Info.plist}/Extensions/ActivityReport.appex/Info.plist"
    [[ "$(plutil -extract CFBundleIdentifier raw "$activity")" == "$identifier.activity" ]]
    for metadata in "$plist" "$activity"; do
        [[ "$(plutil -extract TimeboxActivityGroup raw "$metadata")" == "group.$identifier.activity" ]]
    done
    [[ "$(plutil -extract EXAppExtensionAttributes.EXExtensionPointIdentifier raw "$activity")" == "com.apple.deviceactivityui.report-extension" ]]
    controls="${plist%/Info.plist}/PlugIns/TimeboxControls.appex/Info.plist"
    [[ "$(plutil -extract CFBundleIdentifier raw "$controls")" == "$identifier.controls" ]]
    [[ "$(plutil -extract NSExtension.NSExtensionPointIdentifier raw "$controls")" == "com.apple.widgetkit-extension" ]]
    [[ -z "$(plutil -extract TimeboxPhonePlanEnabled raw "$plist")" ]]
    echo "$variant simulator build checked ($identifier, App Activity and Quick Tracking control)"
done

# Review uses a separate simulator build folder so the synthetic settings
# never become the output of a normal Review or Beta build.
SIMULATOR_ID="$SIMULATOR_ID" RESULT_DIR="$results" Testing/verify_staging.sh
