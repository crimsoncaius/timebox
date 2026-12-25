import XCTest

final class RecurringUITests: XCTestCase {
    @MainActor func testRepeatCancelKeepsOtherSeriesEditsAndSetRepeatAppliesOnlyToDraft() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18290"
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()

        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            if !button.isHittable { app.swipeUp() }
            button.tap()
        }
        tap("signin.new")
        tap("shortcut.more")
        tap("more.recurring")
        tap("recurring.create")
        let tracking = app.switches["recurring.track"].firstMatch
        XCTAssertTrue(tracking.waitForExistence(timeout: 5))
        tracking.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.5)).tap()
        XCTAssertEqual(tracking.value as? String, "1")
        let rule = app.buttons["recurring.repeat"].firstMatch
        XCTAssertEqual(rule.value as? String, "Daily")
        tap("recurring.repeat")
        tap("Flexible quota")
        tap("Cancel")
        tap("Discard changes")
        XCTAssertTrue(rule.waitForExistence(timeout: 5))
        XCTAssertEqual(rule.value as? String, "Daily")
        XCTAssertEqual(tracking.value as? String, "1")

        tap("recurring.repeat")
        tap("Flexible quota")
        XCTAssertEqual(app.buttons["recurring.applyRule"].label, "Set repeat")
        tap("recurring.applyRule")
        XCTAssertTrue(rule.waitForExistence(timeout: 5))
        XCTAssertEqual(rule.value as? String, "1 per day")
        XCTAssertEqual(tracking.value as? String, "1")
        tap("Cancel")
        tap("Discard changes")
        XCTAssertTrue(app.buttons["recurring.create"].waitForExistence(timeout: 5))
        tap("shortcut.more")
        tap("more.habits")
        tap("habits.add")
        let name = app.descendants(matching: .any).matching(identifier: "recurring.title").firstMatch
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        XCTAssertTrue(name.isHittable)
        XCTAssertTrue(app.buttons["recurring.trackExisting"].isHittable)
        XCTAssertTrue(rule.isHittable)
        tap("recurring.repeat")
        XCTAssertTrue(app.buttons["Flexible quota"].waitForExistence(timeout: 5))
        tap("Cancel")
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["recurring.save"].exists)
        XCTAssertTrue(app.frame.contains(app.buttons["recurring.save"].frame))
        XCTAssertFalse(app.buttons["recurring.save"].isEnabled)
        tap("Cancel")
        XCTAssertTrue(app.buttons["habits.add"].waitForExistence(timeout: 5))
        tap("shortcut.more")
        tap("more.settings")
        tap("settings.account")
        tap("account.signout")
        XCTAssertTrue(app.buttons["signin.new"].waitForExistence(timeout: 8))
    }
}
