import XCTest

/// Bob is reserved for the UI test on the scripted Day endpoint.
/// The Swift service tests use a separate planner on the same server.
final class DayAssistantUITests: XCTestCase {
    @MainActor func testEditDraftSwitchScreensScheduleAndUndo() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_DAY_ASSISTANT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18419"
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ identifier: String) {
            let button = app.buttons[identifier].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 10), identifier)
            XCTAssertTrue(button.wait(for: \.isEnabled, toEqual: true, timeout: 6), identifier)
            button.tap()
        }
        tap("signin.bob")
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        tap("assistant.open")
        let message = app.descendants(matching: .any)["assistant.message"].firstMatch
        XCTAssertTrue(message.waitForExistence(timeout: 8))
        message.tap()
        message.typeText("Plan lunch")
        tap("Send")
        let draft = app.buttons["assistant.dayDraft"]
        XCTAssertTrue(draft.waitForExistence(timeout: 12))
        XCTAssertTrue(draft.label.contains("Lunch"))
        let start = app.buttons["assistant.start"]
        let original = try XCTUnwrap(start.value as? String)
        tap("Choose duration or move draft")
        tap("5 minutes later")
        let edited = try XCTUnwrap(start.value as? String)
        XCTAssertNotEqual(original, edited)
        tap("shortcut.battlePlan")
        XCTAssertFalse(draft.exists)
        tap("shortcut.day")
        XCTAssertTrue(draft.waitForExistence(timeout: 6))
        XCTAssertEqual(start.value as? String, edited)
        tap("assistant.schedule")
        let collapse = app.buttons["Collapse"]
        if collapse.waitForExistence(timeout: 3) { collapse.tap() }
        XCTAssertTrue(draft.waitForNonExistence(timeout: 5))
        tap("assistant.dayUndo")
        XCTAssertTrue(app.buttons["assistant.dayUndo"].waitForNonExistence(timeout: 8))
        XCTAssertTrue(app.buttons["Dismiss result"].waitForExistence(timeout: 8))
        tap("Dismiss result")
        XCTAssertFalse(draft.exists)
    }
}
