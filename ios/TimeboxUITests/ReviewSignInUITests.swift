#if TIMEBOX_REVIEW && targetEnvironment(simulator)
import XCTest

final class ReviewSignInUITests: XCTestCase {
    @MainActor func testSignInUsesOnlyHostedBuildSettings() throws {
        let state = ProcessInfo.processInfo.environment["TIMEBOX_EXPECT_REVIEW"]
        try XCTSkipUnless(state == "configured" || state == "unconfigured",
                          "Use the reserved settings in verify_staging.sh on an isolated simulator.")
        continueAfterFailure = false
        let app = XCUIApplication()
        // A launch argument or the Dev fixture environment must never unlock Review.
        app.launchArguments = ["-ui-tests"]
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18056"
        app.launchEnvironment["TIMEBOX_API_ORIGIN"] = "http://127.0.0.1:18056"
        app.launch()
        let warning = app.staticTexts["signin.unconfigured"]
        let google = app.buttons["signin.google"]
        if state == "configured" {
            XCTAssertTrue(google.waitForExistence(timeout: 10))
            XCTAssertTrue(google.isHittable)
            XCTAssertEqual(google.label, "Continue with Google")
            XCTAssertFalse(warning.exists)
        } else {
            XCTAssertTrue(warning.waitForExistence(timeout: 10))
            XCTAssertFalse(google.exists)
        }
        for id in ["signin.alice", "signin.bob", "signin.new", "Open sample day", "shortcut.more"] {
            XCTAssertFalse(app.buttons[id].exists)
        }
        XCTAssertFalse(app.scrollViews["day.timeline"].exists)
    }
}
#endif
