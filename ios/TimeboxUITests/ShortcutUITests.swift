import XCTest

final class ShortcutUITests: XCTestCase {
    @MainActor
    private func launch() -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-ui-tests", "-reset-test-state"]
        app.launch()
        return app
    }

    @MainActor
    private func relaunch(_ app: XCUIApplication) {
        app.terminate()
        app.launchArguments = ["-ui-tests"]
        app.launch()
    }

    @MainActor
    private func tap(_ element: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertTrue(element.waitForExistence(timeout: 5), file: file, line: line)
        element.tap()
    }

    @MainActor
    func testCancelRestoresPinsAndSavingReplacementSurvivesRelaunch() {
        let app = launch()
        tap(app.buttons["shortcut.more"])
        tap(app.buttons["Customize"])
        func row(_ id: String) -> XCUIElement {
            app.descendants(matching: .any)["shortcut.options.\(id)"].firstMatch
        }
        tap(row("day"))
        tap(app.buttons["Unpin"])
        tap(row("day"))
        tap(app.buttons["Hide"])
        tap(app.buttons["Cancel"])

        tap(app.buttons["Customize"])
        // Cancelling restored Day as the first pin. Each removal promotes
        // the first visible row from More and keeps three destinations pinned.
        for pin in ["day", "battlePlan"] {
            tap(row(pin))
            tap(app.buttons["Unpin"])
        }
        tap(app.buttons["Save"])
        XCTAssertTrue(app.buttons["Customize"].waitForExistence(timeout: 5))
        // On short screens the menu can fill the height. Tap beyond its 10-point inset.
        let directory = app.scrollViews["more.destinations"]
        XCTAssertTrue(directory.waitForExistence(timeout: 5))
        directory.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0.5))
            .withOffset(CGVector(dx: -16, dy: 0)).tap()
        XCTAssertTrue(app.buttons["Customize"].waitForNonExistence(timeout: 5))
        XCTAssertTrue(app.buttons["shortcut.more"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["shortcut.trends"].exists)
        XCTAssertFalse(app.buttons["shortcut.battlePlan"].exists)

        relaunch(app)
        XCTAssertTrue(app.buttons["shortcut.more"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["shortcut.trends"].exists)
        XCTAssertFalse(app.buttons["shortcut.battlePlan"].exists)
        tap(app.buttons["shortcut.more"])
        tap(app.buttons["more.calendar"])
        XCTAssertTrue(app.buttons["Open in Day"].waitForExistence(timeout: 5))
    }

    @MainActor
    func testAppActivityOpensDirectlyAndCanBePinned() {
        let app = launch()
        tap(app.buttons["shortcut.more"])
        tap(app.buttons["more.appActivity"])
        XCTAssertTrue(app.buttons["appActivity.request"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "See time spent in other apps")).firstMatch.exists)
        tap(app.buttons["appActivity.settings"])
        let exclusions = app.buttons["appActivity.exclusions"]
        XCTAssertTrue(exclusions.waitForExistence(timeout: 5))
        XCTAssertTrue(exclusions.label.contains("None"))
        tap(exclusions)
        XCTAssertTrue(app.navigationBars["Excluded apps"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Screen Time access required"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Save"].isEnabled)
        tap(app.buttons["Cancel"])
        tap(app.buttons["Customize shortcuts"])
        tap(app.descendants(matching: .any)["shortcut.options.appActivity"].firstMatch)
        tap(app.buttons["Pin"])
        tap(app.buttons["Save"])
        tap(app.buttons["shortcut.day"])
        tap(app.buttons["shortcut.appActivity"])
        XCTAssertTrue(app.buttons["appActivity.request"].waitForExistence(timeout: 5))
    }

    @MainActor
    func testThemeAndSettingsDestinationSurviveRelaunch() {
        let app = launch()
        tap(app.buttons["shortcut.more"])
        XCTAssertTrue(app.buttons["Customize"].waitForExistence(timeout: 5))
        let settings = app.buttons["more.settings"]
        if !settings.isHittable { app.swipeUp() }
        tap(settings)
        let theme = app.descendants(matching: .any).matching(identifier: "settings.theme")
        tap(theme.firstMatch)
        tap(app.buttons["Dark"])
        let dark = theme.matching(NSPredicate(format: "value == 'Dark' OR label CONTAINS 'Dark'")).firstMatch
        XCTAssertTrue(dark.waitForExistence(timeout: 5))

        relaunch(app)
        XCTAssertTrue(app.navigationBars["Settings"].waitForExistence(timeout: 5))
        XCTAssertTrue(dark.waitForExistence(timeout: 5))
    }

    @MainActor
    func testFailedShortcutSaveShowsFloatingPaperRetryAndPersistsOnRetry() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-ui-tests", "-reset-test-state", "-fail-shortcut-save-once"]
        app.launch()

        tap(app.buttons["shortcut.more"])
        tap(app.buttons["Customize"])
        let day = app.descendants(matching: .any)["shortcut.options.day"].firstMatch
        tap(day)
        tap(app.buttons["Unpin"])
        tap(app.buttons["Save"])

        XCTAssertTrue(app.staticTexts["Couldn’t update shortcuts."].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Dismiss"].exists)
        tap(app.buttons["Retry"])
        XCTAssertTrue(app.staticTexts["Couldn’t update shortcuts."].waitForNonExistence(timeout: 5))

        let directory = app.scrollViews["more.destinations"]
        XCTAssertTrue(directory.waitForExistence(timeout: 5))
        directory.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0.5))
            .withOffset(CGVector(dx: -16, dy: 0)).tap()
        XCTAssertTrue(app.buttons["shortcut.trends"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["shortcut.day"].exists)

        relaunch(app)
        XCTAssertTrue(app.buttons["shortcut.trends"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["shortcut.day"].exists)
    }
}
