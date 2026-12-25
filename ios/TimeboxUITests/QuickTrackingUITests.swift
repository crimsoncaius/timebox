import XCTest

final class QuickTrackingUITests: XCTestCase {
    @MainActor func testSignedOutQuickTrackingLaunchShowsFloatingPaperNoticeAndDismisses() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests", "-quick-tracking-denied"]
        app.launch()

        let notice = app.staticTexts["Sign in to track activity."]
        XCTAssertTrue(notice.waitForExistence(timeout: 10))
        let dismiss = app.buttons["Dismiss"]
        XCTAssertTrue(dismiss.exists)
        dismiss.tap()
        XCTAssertTrue(notice.waitForNonExistence(timeout: 5))
    }

    @MainActor func testColdLaunchRequiresAnExistingAccountAndDenialAllowsTypedHandoff() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_DAY_ASSISTANT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18419"
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests", "-quick-tracking-denied"]
        func tap(_ name: String) {
            let button = app.buttons[name].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 10), name)
            XCTAssertTrue(button.wait(for: \.isEnabled, toEqual: true, timeout: 5), name)
            button.tap()
        }
        let sheet = app.navigationBars["Quick Tracking"]
        let command = app.descendants(matching: .any)["quick.command"].firstMatch
        let question = "What is next?"
        let answer = "Review the change if needed."

        // No saved identity. This launch shows sign-in feedback and must not capture after fresh sign-in.
        app.launch()
        XCTAssertTrue(app.staticTexts["Sign in to track activity."].waitForExistence(timeout: 10))
        tap("signin.alice")
        XCTAssertTrue(app.buttons["assistant.open"].waitForExistence(timeout: 10))
        XCTAssertFalse(sheet.exists)
        XCTAssertFalse(app.buttons["Type activity"].exists)

        // The same launch on a restored account may reach capture. The test
        // substitutes only the permission response, never a live microphone.
        app.terminate()
        app.launch()
        XCTAssertTrue(sheet.waitForExistence(timeout: 10))
        XCTAssertFalse(app.alerts["Use voice input?"].exists)
        XCTAssertTrue(app.buttons["Open iPhone settings"].waitForExistence(timeout: 6))
        tap("Type activity")
        XCTAssertTrue(command.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Submit"].isEnabled)
        command.tap()
        command.typeText("Ask Timebox, " + question)
        tap("Submit")
        XCTAssertTrue(sheet.waitForNonExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts[answer].waitForExistence(timeout: 12))
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", question)).count, 1)
        XCTAssertTrue(app.descendants(matching: .any)["assistant.message"].waitForExistence(timeout: 6))
        tap("Collapse")
        XCTAssertTrue(app.buttons["tracking.start"].waitForExistence(timeout: 5))

        tap("shortcut.more")
        tap("more.settings")
        tap("settings.account")
        tap("account.signout")
        XCTAssertTrue(app.buttons["signin.alice"].waitForExistence(timeout: 8))
        XCTAssertFalse(command.exists)
        XCTAssertFalse(app.staticTexts[answer].exists)
    }
}
