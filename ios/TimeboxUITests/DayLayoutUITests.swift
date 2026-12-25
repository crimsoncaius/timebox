import XCTest

final class DayLayoutUITests: XCTestCase {
    @MainActor func testPlacementEndUsesTimeboxTimePicker() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18290"
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ name: String) {
            let button = app.buttons[name].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), name)
            for _ in 0..<4 where !button.isHittable { app.swipeUp() }
            button.tap()
        }

        tap("signin.alice")
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        tap("day.plan")
        tap("Review project notes")
        tap("Set time")
        let end = app.buttons["day.end"]
        XCTAssertTrue(end.waitForExistence(timeout: 5))
        end.tap()
        let confirm = app.buttons["timePicker.confirm"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["PLANNED · END"].waitForExistence(timeout: 5))
        app.buttons["30m"].tap()
        let chosen = app.staticTexts["timePicker.value"].label
        XCTAssertEqual(confirm.label, "Set \(chosen)")
        confirm.tap()
        XCTAssertTrue(confirm.waitForNonExistence(timeout: 5))
        XCTAssertTrue((end.value as? String)?.hasSuffix(chosen) == true, "Set must update the End field")

        // Cancel leaves the field as it was.
        end.tap()
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        app.buttons["1h"].tap()
        app.buttons["timePicker.cancel"].tap()
        XCTAssertTrue(confirm.waitForNonExistence(timeout: 5))
        XCTAssertTrue((end.value as? String)?.hasSuffix(chosen) == true, "Cancel must keep the End field")
        tap("Cancel")
    }

    @MainActor func testMovingAndDiscardingAnIntervalLeavesTheOriginalPlan() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = "18290"
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()

        func tap(_ name: String) {
            let button = app.buttons[name].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), name)
            for _ in 0..<4 where !button.isHittable { app.swipeUp() }
            XCTAssertTrue(button.isHittable, name)
            button.tap()
        }

        tap("signin.alice")
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        for id in ["day.pickDate", "day.today", "day.plan", "day.display"] {
            let button = app.buttons[id]
            XCTAssertTrue(button.isHittable, id)
            XCTAssertGreaterThanOrEqual(button.frame.height, 44, id)
            XCTAssertGreaterThanOrEqual(button.frame.width, 44, id)
        }
        let timeline = app.scrollViews["day.timeline"]
        let start = app.buttons["tracking.start"]
        let dock = app.buttons["shortcut.more"]
        XCTAssertTrue(start.isHittable)
        XCTAssertLessThanOrEqual(start.frame.maxY, timeline.frame.minY)
        XCTAssertTrue(dock.isHittable)
        XCTAssertGreaterThan(dock.frame.minY, timeline.frame.midY)
        tap("day.plan")
        let rail = app.scrollViews["day.taskRail"]
        XCTAssertTrue(rail.waitForExistence(timeout: 5))
        XCTAssertLessThanOrEqual(timeline.frame.maxX, rail.frame.minX)
        XCTAssertTrue(app.textFields["day.taskSearch"].isHittable)
        XCTAssertFalse(dock.exists)
        tap("Review project notes")
        tap("Set time")
        tap("day.saveBlock")
        XCTAssertTrue(app.buttons["day.savePlan"].waitForExistence(timeout: 5))
        let draft = app.buttons.matching(
            NSPredicate(format: "label BEGINSWITH %@", "Review project notes,")
        ).firstMatch
        XCTAssertTrue(draft.waitForExistence(timeout: 5))
        let originalY = draft.frame.minY
        timeline.swipeUp(velocity: .slow)
        XCTAssertLessThan(draft.frame.minY, originalY - 24, "Scrolling must move the block inside the timeline")
        XCTAssertTrue(app.buttons["day.savePlan"].exists, "Scrolling must not discard the placement")
        tap("day.plan")
        tap("Discard placements")
        XCTAssertTrue(dock.waitForExistence(timeout: 5))
        XCTAssertFalse(rail.exists)

        // In the evening the planning scroll can cross midnight. The fixture's
        // morning block belongs to Today, regardless of where the scroll settled.
        tap("day.today")
        tap("day.display")
        let reset = app.buttons["day.resetZoom"]
        XCTAssertTrue(reset.waitForExistence(timeout: 5))
        XCTAssertFalse(reset.isEnabled)
        XCTAssertTrue(app.buttons["Done"].isHittable)
        XCTAssertFalse(app.switches["day.showList"].exists)
        tap("day.moreOptions")
        let list = app.switches["day.showList"].firstMatch
        XCTAssertTrue(list.waitForExistence(timeout: 5))
        list.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.5)).tap()
        tap("Done")
        XCTAssertTrue(app.scrollViews["day.blockList"].waitForExistence(timeout: 5))
        let plan = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Draft weekly plan,")).firstMatch
        XCTAssertTrue(plan.waitForExistence(timeout: 5))
        let before = plan.label
        plan.tap()
        let summary = app.descendants(matching: .any)["day.intervalSummary"].firstMatch
        XCTAssertTrue(summary.waitForExistence(timeout: 5))
        let range = summary.label
        XCTAssertFalse(app.buttons["day.saveBlock"].isEnabled)
        tap("day.adjustments")
        tap("day.adjust.5")
        XCTAssertTrue(app.buttons["day.saveBlock"].isEnabled)
        tap("Cancel")
        tap("Keep editing")
        XCTAssertNotEqual(summary.label, range)
        tap("Cancel")
        tap("Discard changes")
        XCTAssertTrue(plan.waitForExistence(timeout: 5))
        XCTAssertEqual(plan.label, before)
        tap("shortcut.more")
        XCTAssertTrue(app.staticTexts["more.account"].waitForExistence(timeout: 8))
        let menu = app.scrollViews["more.destinations"]
        XCTAssertTrue(menu.exists)
        XCTAssertLessThan(menu.frame.width, app.frame.width)
        XCTAssertTrue(app.buttons["more.settings"].isHittable)
        tap("more.settings")
        tap("settings.account")
        tap("account.signout")
        XCTAssertTrue(app.buttons["signin.alice"].waitForExistence(timeout: 8))
    }
}
