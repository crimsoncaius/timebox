import CoreGraphics
import XCTest

final class PlannerLayoutUITests: XCTestCase {
    @MainActor func testLargeTextBoardControlsAndDraftDiscard() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18290"
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests", "-appearance", "Dark",
                               "-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        app.launch()

        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            for _ in 0..<5 where !button.isHittable { app.swipeUp() }
            XCTAssertTrue(button.isHittable, id)
            button.tap()
        }

        tap("signin.bob")
        tap("shortcut.battlePlan")
        let title = "Update reading list"
        let task = app.buttons[title].firstMatch
        XCTAssertTrue(task.waitForExistence(timeout: 8))
        let check = app.buttons["Complete"].firstMatch
        XCTAssertTrue(check.waitForExistence(timeout: 5))
        XCTAssertEqual(check.value as? String, title)
        let add = app.buttons["battle.add"].firstMatch
        for button in [check, add] {
            XCTAssertTrue(button.isHittable)
            XCTAssertGreaterThanOrEqual(button.frame.width, 44)
            XCTAssertGreaterThanOrEqual(button.frame.height, 44)
            XCTAssertFalse(button.frame.intersects(task.frame))
        }

        tap("battle.add")
        let field = app.textFields["task.title"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText("Recheck book loans")
        XCTAssertTrue(app.buttons["task.save"].isHittable)
        tap("Cancel")
        tap("Discard task")
        XCTAssertTrue(task.waitForExistence(timeout: 5))

        // Discard must clear the stored draft as well as the editor.
        app.terminate()
        app.launch()
        tap("shortcut.battlePlan")
        XCTAssertTrue(task.waitForExistence(timeout: 8))
        XCTAssertFalse(field.exists)
        XCTAssertFalse(app.buttons["Recheck book loans"].exists)
        tap("shortcut.more")
        XCTAssertTrue(app.buttons["Customize"].waitForExistence(timeout: 5))
        // A large-text list creates offscreen rows only as they scroll into view.
        for _ in 0..<5 where !app.buttons["more.settings"].exists { app.swipeUp() }
        tap("more.settings")
        tap("settings.account")
        for _ in 0..<5 where !app.buttons["account.signout"].exists { app.swipeUp() }
        tap("account.signout")
        XCTAssertTrue(app.buttons["signin.alice"].waitForExistence(timeout: 8))
    }
}
