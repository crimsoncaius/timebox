import XCTest

final class DayUITests: XCTestCase {
    @MainActor
    func testFailedRefreshKeepsBlocksVisibleUntilRetry() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-ui-tests", "-reset-test-state"]
        app.launch()
        app.buttons["Day view"].tap()
        app.buttons["day.preview"].tap()
        app.buttons["Failed refresh"].tap()
        app.buttons["Done"].tap()
        let retry = app.buttons["Retry"]
        XCTAssertTrue(retry.waitForExistence(timeout: 4))
        XCTAssertTrue(app.buttons["block.Actual-540"].isHittable)
        retry.tap()
        XCTAssertTrue(retry.waitForNonExistence(timeout: 4))
        XCTAssertTrue(app.buttons["block.Actual-540"].isHittable)
    }

    @MainActor
    func testDayLaunchPreviewAndReturnToToday() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-ui-tests", "-reset-test-state"]
        app.launch()

        let review = app.buttons["block.Planned-540"]
        XCTAssertTrue(review.waitForExistence(timeout: 8))
        XCTAssertTrue(review.isHittable)
        review.tap()
        XCTAssertTrue(app.staticTexts["Task Type"].waitForExistence(timeout: 4))
        app.buttons["Done"].tap()

        app.buttons["date.2026-12-17"].tap()
        XCTAssertTrue(review.waitForNonExistence(timeout: 4))
        app.buttons["Today"].tap()
        XCTAssertTrue(review.waitForExistence(timeout: 4))
        let morning = app.buttons["block.Planned-480"]
        XCTAssertTrue(morning.isHittable)
        app.scrollViews["day.timeline"].swipeUp()
        XCTAssertFalse(morning.isHittable)
        app.buttons["shortcut.calendar"].tap()
        app.buttons["Open in Day"].tap()
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 4))
        XCTAssertFalse(morning.isHittable, "Returning to Day should preserve the scrolled time")
    }
}
