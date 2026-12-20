#!/bin/bash
# Exercise both Review launch states with local, reserved settings. No provider sign-in.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SIMULATOR_ID:?Choose an isolated iPhone simulator without a Review account.}"
results="${RESULT_DIR:-$PWD/../artifacts/ios}"
mkdir -p "$results"
results="$(cd "$results" && pwd)"
stage="$(mktemp -d "$results/review.XXXXXX")"
example=Config/Staging.json.example
python3 -m unittest discover -s Testing -p test_staging.py
python3 Testing/staging.py "$example" --app-prefix A1B2C3D4E5 --output "$stage/Review"

args=(-project Timebox.xcodeproj -scheme TimeboxReview -derivedDataPath "$results/StagingBuild"
      -destination "platform=iOS Simulator,id=$SIMULATOR_ID" -quiet -parallel-testing-enabled NO
      -only-testing:TimeboxUITests/ReviewSignInUITests)
check_review_launch() {
    local state="$1" result="$stage/$1.xcresult"
    shift
    TEST_RUNNER_TIMEBOX_EXPECT_REVIEW="$state" xcodebuild "${args[@]}" "$@" -resultBundlePath "$result" test
    # A successful xcodebuild can also mean the selected test was skipped.
    xcrun xcresulttool get test-results summary --path "$result" | python3 -c '
import json, sys
summary = json.load(sys.stdin)
if summary["result"] != "Passed" or summary["passedTests"] != 1 or summary["totalTestCount"] != 1:
    raise SystemExit("Expected one successful Review launch with no skipped tests.")
'
    echo "Review sign-in passed ($state)"
}
check_review_launch unconfigured
check_review_launch configured -xcconfig "$stage/Review/Review.xcconfig"
python3 Testing/staging.py "$example" --app-prefix A1B2C3D4E5 \
    --check-aasa "$stage/Review/.well-known/apple-app-site-association" \
    --check-app "$results/StagingBuild/Build/Products/Review-iphonesimulator/Timebox.app"
