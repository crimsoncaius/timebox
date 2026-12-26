import XCTest

/// Use a separate fixture when testing the account journeys on two simulators.
final class AccountUITests: XCTestCase {
    private var fixturePort: String { ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_PORT"] ?? "18290" }

    @MainActor func testSwipeDayAndReturnToToday() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        let login = app.buttons["signin.new"]
        XCTAssertTrue(login.waitForExistence(timeout: 8))
        login.tap()
        let timeline = app.scrollViews["day.timeline"]
        XCTAssertTrue(timeline.waitForExistence(timeout: 10))
        let heading = app.buttons["day.pickDate"]
        let today = try XCTUnwrap(heading.value as? String)
        timeline.swipeRight()
        XCTAssertNotEqual(heading.value as? String, today)
        XCTAssertTrue(app.buttons["shortcut.more"].isHittable)
        app.buttons["day.today"].tap()
        XCTAssertEqual(heading.value as? String, today)
    }

    @MainActor func testProjectPickerReplacesTaskActionsAndBackRestoresThem() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()

        func tap(_ label: String) {
            let button = app.buttons[label].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), label)
            button.tap()
        }
        tap("signin.bob")
        tap("shortcut.battlePlan")
        tap("Task actions")
        XCTAssertTrue(app.buttons["Block task"].waitForExistence(timeout: 5))
        tap("Move to project")
        XCTAssertTrue(app.staticTexts["No other projects available"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Block task"].waitForNonExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Move to Trash"].exists)
        tap("Back to task actions")
        XCTAssertTrue(app.buttons["Block task"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["No other projects available"].waitForNonExistence(timeout: 5))
    }

    @MainActor func testDeadlineStagesDateTimeAndClearInOneRow() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()

        func tap(_ label: String) {
            let button = app.buttons[label].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), label)
            button.tap()
        }
        tap("signin.bob")
        tap("shortcut.battlePlan")
        tap("Update reading list")
        let row = app.buttons["Deadline"].firstMatch
        tap("Deadline")
        XCTAssertFalse(app.buttons["Add time"].isEnabled)
        tap("deadline.date")
        tap("datePicker.set")
        tap("Done")
        let day = try XCTUnwrap(row.value as? String)
        XCTAssertNotEqual(day, "Add deadline")
        XCTAssertFalse(app.buttons["Due date"].exists)
        tap("Deadline")
        tap("Add time")
        tap("timePicker.confirm")
        tap("Done")
        tap("task.save")
        tap("Update reading list")
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        XCTAssertEqual(row.value as? String, day + " · 17:00")
        tap("Deadline")
        tap("Clear deadline")
        tap("Cancel")
        XCTAssertEqual(row.value as? String, day + " · 17:00")
        tap("Deadline")
        tap("Remove time")
        tap("Done")
        XCTAssertEqual(row.value as? String, day)
        tap("Deadline")
        tap("Clear deadline")
        tap("Done")
        XCTAssertEqual(row.value as? String, "Add deadline")
        tap("task.save")
    }

    @MainActor func testTrashConfirmationLeavesNewTaskInHeader() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests", "-appearance", "Light"]
        app.launch()

        func tap(_ label: String) {
            let button = app.buttons[label].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), label)
            button.tap()
        }
        tap("signin.bob")
        tap("shortcut.battlePlan")
        let task = app.buttons["Update reading list"].firstMatch
        XCTAssertTrue(task.waitForExistence(timeout: 8))
        let add = app.buttons["battle.add"].firstMatch
        XCTAssertTrue(add.waitForExistence(timeout: 5))
        XCTAssertLessThanOrEqual(add.frame.maxY, task.frame.minY)
        tap("Task actions")
        tap("Move to Trash")
        let message = app.staticTexts.containing(NSPredicate(
            format: "label CONTAINS %@ AND label CONTAINS %@", "Update reading list", "30 days"
        )).firstMatch
        XCTAssertTrue(message.waitForExistence(timeout: 5))
        XCTAssertGreaterThan(message.frame.minY, add.frame.maxY)
        // Dismiss the native confirmation by tapping its backdrop.
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.15)).tap()
        XCTAssertTrue(message.waitForNonExistence(timeout: 5))
        XCTAssertTrue(task.exists)
        tap("battle.add")
        XCTAssertTrue(app.textFields["task.title"].waitForExistence(timeout: 5))
    }

    @MainActor func testConversationDockOffersTypingAndDoesNotSend() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ name: String) {
            let button = app.buttons[name].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 10), name)
            XCTAssertTrue(button.wait(for: \.isEnabled, toEqual: true, timeout: 6), name)
            button.tap()
        }
        tap("signin.new")
        tap("shortcut.more")
        tap("more.conversation")
        XCTAssertTrue(app.buttons["Dictate message"].firstMatch.waitForExistence(timeout: 5))
        let draft = app.descendants(matching: .any)["assistant.message"].firstMatch
        XCTAssertTrue(draft.waitForExistence(timeout: 5))
        draft.tap()
        draft.typeText("An unsent draft")
        XCTAssertTrue(app.buttons["Send"].isEnabled)
        XCTAssertEqual(app.buttons.matching(identifier: "Dictate message").count, 1)
        XCTAssertEqual(draft.value as? String, "An unsent draft")
    }

    /// Run with a fresh Assistant fixture, separate from the account and connector suites.
    @MainActor func testReopeningConnectedAssistantsReloadsGrants() async throws {
        guard let port = ProcessInfo.processInfo.environment["TIMEBOX_ASSISTANT_UI_PORT"].flatMap(UInt16.init) else {
            throw XCTSkip("Needs a separate synthetic Assistant fixture")
        }
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = String(port)
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            for _ in 0..<3 where !button.isHittable { app.swipeUp() }
            button.tap()
        }
        tap("signin.bob")
        tap("shortcut.more")
        tap("more.settings")
        tap("Connected assistants")
        let empty = app.staticTexts["No assistants have access."].firstMatch
        XCTAssertTrue(empty.waitForExistence(timeout: 6))
        app.navigationBars.buttons.firstMatch.tap()

        // Connect from a second session while the phone stays in Settings.
        let origin = "http://127.0.0.1:\(port)"
        var login = URLRequest(url: try XCTUnwrap(URL(string: origin + "/auth/v1/token?grant_type=dev")))
        login.httpMethod = "POST"
        login.setValue("application/json", forHTTPHeaderField: "Content-Type")
        login.httpBody = Data(#"{"profile":"bob"}"#.utf8)
        let (data, _) = try await URLSession.shared.data(for: login)
        let session = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        let token = try XCTUnwrap(session?["access_token"] as? String)
        var connect = URLRequest(url: try XCTUnwrap(URL(string: origin + "/ios-assistant-fixture/connector/connect")))
        connect.httpMethod = "POST"
        connect.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        let (_, response) = try await URLSession.shared.data(for: connect)
        XCTAssertEqual((response as? HTTPURLResponse)?.statusCode, 200)

        tap("Connected assistants")
        let group = app.buttons.containing(NSPredicate(format: "label CONTAINS %@", "Example")).firstMatch
        XCTAssertTrue(group.waitForExistence(timeout: 8))
        XCTAssertFalse(empty.exists)
        group.tap()
        XCTAssertTrue(app.buttons["Disconnect"].waitForExistence(timeout: 5))
    }

    @MainActor func testSettingsConfirmationOverridePreservesChoices() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            button.tap()
        }
        tap("signin.new")
        tap("shortcut.more")
        tap("more.settings")
        XCTAssertFalse(app.buttons["account.signout"].exists)
        tap("Assistant confirmations")
        let always = app.switches["Always ask first"].firstMatch
        XCTAssertTrue(always.waitForExistence(timeout: 5))
        let day = app.switches["Day & Quick Tracking"].firstMatch
        let chat = app.switches["Assistant chat"].firstMatch
        let control = always.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.5))
        control.tap()
        XCTAssertEqual(always.value as? String, "1")
        XCTAssertFalse(day.isEnabled)
        XCTAssertFalse(chat.isEnabled)
        control.tap()
        XCTAssertTrue(day.isEnabled)
        XCTAssertTrue(chat.isEnabled)
        XCTAssertEqual(day.value as? String, "1")
        XCTAssertEqual(chat.value as? String, "0")
    }

    @MainActor func testCloudDefaultsOnAndHintsRequireConfirmation() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            button.tap()
        }
        tap("signin.new")
        tap("shortcut.more")
        tap("more.settings")
        XCTAssertFalse(app.buttons["account.signout"].exists)
        tap("Quick Tracking & voice")
        let cloud = app.switches["Cloud transcription"].firstMatch
        let hints = app.switches["Personal voice hints"].firstMatch
        for _ in 0..<5 where !hints.isHittable { app.swipeUp() }
        XCTAssertEqual(cloud.value as? String, "1")
        let control = cloud.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.5))
        control.tap()
        XCTAssertEqual(cloud.value as? String, "0")
        control.tap()
        XCTAssertEqual(cloud.value as? String, "1")
        XCTAssertEqual(hints.value as? String, "0")
        hints.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.5)).tap()
        let alert = app.alerts["Share personal voice hints?"]
        XCTAssertTrue(alert.waitForExistence(timeout: 4))
        alert.buttons["Cancel"].tap()
        XCTAssertTrue(alert.waitForNonExistence(timeout: 4))
        XCTAssertEqual(hints.value as? String, "0")
    }

    @MainActor func testFocusRequiresAnActivityAndExitKeepsItRunning() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            button.tap()
        }
        func checkStopped() {
            XCTAssertTrue(app.buttons["tracking.start"].waitForExistence(timeout: 8))
            XCTAssertFalse(app.buttons["tracking.focus"].exists)
        }
        tap("signin.bob")
        checkStopped()
        tap("tracking.start")
        let name = app.textFields["tracking.name"]
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["tracking.save"].isEnabled)
        XCTAssertTrue(app.buttons["tracking.duration.open"].isSelected)
        let chooseTask = app.buttons["Choose a Task"].firstMatch
        XCTAssertFalse(chooseTask.exists)
        tap("tracking.extras")
        XCTAssertTrue(chooseTask.waitForExistence(timeout: 5))
        tap("tracking.extras")
        XCTAssertTrue(chooseTask.waitForNonExistence(timeout: 5))
        name.tap()
        name.typeText("Check sample labels")
        tap("tracking.save")
        tap("tracking.focus")
        XCTAssertTrue(app.staticTexts["Check sample labels"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Running Time"].exists)
        tap("tracking.focusOptions")
        XCTAssertTrue(app.switches["Keep display awake in Focus"].waitForExistence(timeout: 5))
        tap("Done")
        // Stopping requires leaving Focus first, so its menu must not offer it.
        tap("tracking.focusOptions")
        tap("Activity actions")
        XCTAssertTrue(app.buttons["Edit activity"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Plan Now"].exists)
        XCTAssertFalse(app.buttons["Stop tracking"].exists)
        tap("Edit activity")
        XCTAssertTrue(app.buttons["tracking.startTime"].waitForExistence(timeout: 5))
        tap("Cancel")
        tap("tracking.focusNotes")
        let note = app.descendants(matching: .any).matching(identifier: "tracking.note").firstMatch
        XCTAssertTrue(note.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["tracking.saveNote"].isEnabled)
        note.tap()
        note.typeText("Sent for review")
        tap("tracking.saveNote")
        tap("tracking.focusSwitch")
        let timeline = app.descendants(matching: .any).matching(identifier: "tracking.transitionTimeline").firstMatch
        XCTAssertTrue(timeline.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["tracking.save"].isEnabled)
        tap("Cancel")
        tap("tracking.exitFocus")
        XCTAssertTrue(app.buttons["tracking.current"].waitForExistence(timeout: 5))

        // A pan on Day moves the live block and leaves the tracking banner in place.
        let dayTimeline = app.scrollViews["day.timeline"]
        let running = dayTimeline.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Check sample labels,")).firstMatch
        XCTAssertTrue(running.waitForExistence(timeout: 8))
        let blockY = running.frame.minY
        let bannerY = app.buttons["tracking.focus"].frame.minY
        let start = dayTimeline.coordinate(withNormalizedOffset: CGVector(dx: 0.08, dy: 0.35))
        let end = dayTimeline.coordinate(withNormalizedOffset: CGVector(dx: 0.08, dy: 0.56))
        start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.2)
        XCTAssertGreaterThan(running.frame.minY, blockY + 24)
        XCTAssertEqual(app.buttons["tracking.focus"].frame.minY, bannerY, accuracy: 1)

        tap("tracking.stop")
        XCTAssertTrue(timeline.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["tracking.startTime"].isHittable)
        tap("tracking.save")
        checkStopped()
        tap("shortcut.more")
        tap("more.settings")
        tap("settings.account")
        tap("account.signout")
        XCTAssertTrue(app.buttons["signin.bob"].waitForExistence(timeout: 8))
    }

    @MainActor func testCalendarFirstWeekAndReturn() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 8), id)
            button.tap()
        }
        tap("signin.bob")
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        app.scrollViews["day.timeline"].pinch(withScale: 1.5, velocity: 1)
        XCTAssertFalse(app.buttons["day.saveBlock"].waitForExistence(timeout: 1))
        XCTAssertTrue(app.buttons["shortcut.calendar"].isHittable)
        tap("shortcut.calendar")
        XCTAssertTrue(app.buttons["calendar.thisMonth"].waitForExistence(timeout: 6))
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(identifier: "Asia/Singapore"))
        let start = try XCTUnwrap(calendar.dateInterval(of: .month, for: .now)?.start)
        let first = start.formatted(Date.ISO8601FormatStyle(timeZone: calendar.timeZone).year().month().day())
        tap(first)
        let date = app.buttons["day.pickDate"]
        XCTAssertTrue(date.waitForExistence(timeout: 6))
        let label = try XCTUnwrap(date.value as? String)
        XCTAssertNotNil(label.range(of: #"\b1\b"#, options: .regularExpression), "Unexpected date \(label)")
        tap("Chronicle")
        XCTAssertTrue(app.buttons[first].waitForExistence(timeout: 6))
        let tomorrow = try XCTUnwrap(calendar.date(byAdding: .day, value: 1, to: .now))
        let key = tomorrow.formatted(Date.ISO8601FormatStyle(timeZone: calendar.timeZone).year().month().day())
        let future = app.buttons[key].firstMatch
        XCTAssertTrue(future.waitForExistence(timeout: 6))
        XCTAssertTrue(future.isEnabled)
        future.tap()
        XCTAssertTrue(date.waitForExistence(timeout: 6))
        let nextLabel = try XCTUnwrap(date.value as? String)
        let dayNumber = calendar.component(.day, from: tomorrow)
        XCTAssertNotNil(nextLabel.range(of: "\\b\(dayNumber)\\b", options: .regularExpression), nextLabel)
        tap("Chronicle")
        tap("shortcut.more")
        tap("more.settings")
        tap("settings.account")
        tap("account.signout")
        XCTAssertTrue(app.buttons["signin.bob"].waitForExistence(timeout: 6))
    }

    @MainActor func testAccessibleDayAndTaskEditor() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests", "-UIPreferredContentSizeCategoryName",
                               "UICTContentSizeCategoryAccessibilityXXXL"]
        app.launch()
        let alice = app.buttons["signin.alice"]
        XCTAssertTrue(alice.waitForExistence(timeout: 8))
        if !alice.isHittable { app.swipeUp() }
        alice.tap()
        // The accessible list must be usable without the Day display switch,
        // even on a clean install that normally defaults to the timeline.
        XCTAssertTrue(app.scrollViews["day.blockList"].waitForExistence(timeout: 10))
        let block = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Draft weekly plan,")).firstMatch
        XCTAssertTrue(block.waitForExistence(timeout: 8))
        XCTAssertTrue(block.isHittable)
        block.tap()
        XCTAssertTrue(app.descendants(matching: .any)["day.intervalSummary"].firstMatch.waitForExistence(timeout: 5))
        app.buttons["Cancel"].firstMatch.tap()
        let battle = app.buttons["shortcut.battlePlan"]
        XCTAssertTrue(battle.waitForExistence(timeout: 5))
        battle.tap()
        let task = app.buttons["Draft weekly plan"].firstMatch
        XCTAssertTrue(task.waitForExistence(timeout: 5))
        task.tap()
        XCTAssertTrue(app.textFields["task.title"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["task.close"].isHittable)
        app.buttons["task.close"].tap()
        XCTAssertTrue(app.buttons["shortcut.more"].waitForExistence(timeout: 5))
        app.buttons["shortcut.more"].tap()
        let settings = app.buttons["more.settings"]
        for _ in 0..<5 {
            if settings.exists && settings.isHittable { break }
            app.swipeUp()
        }
        settings.tap()
        let account = app.buttons["settings.account"]
        XCTAssertTrue(account.waitForExistence(timeout: 5))
        account.tap()
        let signOut = app.buttons["account.signout"]
        XCTAssertTrue(signOut.waitForExistence(timeout: 5))
        if !signOut.isHittable { app.swipeUp() }
        signOut.tap()
        XCTAssertTrue(alice.waitForExistence(timeout: 8))
    }

    @MainActor func testSharedPlannerAndAccountIsolation() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1")
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment["TIMEBOX_DEV_PORT"] = fixturePort
        app.launchEnvironment["TIMEBOX_TEST_RUN"] = UUID().uuidString
        app.launchArguments = ["-account-ui-tests"]
        app.launch()

        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 10), "Missing \(id)")
            if !button.isHittable { app.swipeUp() }
            button.tap()
        }
        func show(_ key: String, _ title: String) {
            tap("shortcut.more")
            tap("more." + key)
            let header = app.staticTexts.matching(
                NSPredicate(format: "identifier == %@ AND label == %@", "timebox.title", title)
            ).firstMatch
            XCTAssertTrue(header.waitForExistence(timeout: 6), title)
        }
        func leaveAccount() {
            show("settings", "Settings")
            tap("settings.account")
            tap("account.signout")
            XCTAssertTrue(app.buttons["signin.alice"].waitForExistence(timeout: 8))
        }
        let task = "Share samples " + UUID().uuidString.prefix(6)
        tap("signin.alice")
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        tap("shortcut.battlePlan")
        XCTAssertTrue(app.buttons["Draft weekly plan"].waitForExistence(timeout: 6))
        tap("Filters")
        let viewTabs = app.segmentedControls.firstMatch
        XCTAssertTrue(viewTabs.waitForExistence(timeout: 5))
        let compactY = viewTabs.frame.minY
        viewTabs.buttons["Projects"].tap()
        XCTAssertTrue(app.buttons["Admin"].waitForExistence(timeout: 4))
        XCTAssertLessThan(viewTabs.frame.minY, compactY)
        viewTabs.buttons["Filters"].tap()
        XCTAssertTrue(app.buttons["Urgency"].waitForExistence(timeout: 4))
        XCTAssertEqual(viewTabs.frame.minY, compactY, accuracy: 2)
        tap("Urgency")
        tap("High")
        tap("Medium")
        tap("Close")
        XCTAssertEqual(app.buttons["Filters"].firstMatch.value as? String, "1 active filter")
        tap("Filters")
        tap("Clear filters")
        tap("Task type")
        let searchTypes = app.textFields["battle.filterType"]
        XCTAssertTrue(searchTypes.waitForExistence(timeout: 5))
        XCTAssertTrue(searchTypes.isHittable)
        XCTAssertTrue(app.staticTexts["3 tasks"].exists)
        tap("Display")
        let details = app.descendants(matching: .any)["Task details"].firstMatch
        XCTAssertTrue(details.waitForExistence(timeout: 4))
        details.tap()
        tap("Hide")
        XCTAssertEqual(details.value as? String, "Hide")
        tap("Reset display")
        XCTAssertEqual(details.value as? String, "Show")
        tap("Close")
        tap("battle.projects")
        tap("Recurring")
        XCTAssertTrue(app.navigationBars["Recurring Tasks"].waitForExistence(timeout: 6))
        tap("Tasks")
        XCTAssertTrue(app.buttons["Draft weekly plan"].waitForExistence(timeout: 6))
        tap("battle.add")
        let title = app.textFields["task.title"]
        XCTAssertTrue(title.waitForExistence(timeout: 4))
        tap("task.moreDetails")
        tap("task.addSubtask")
        let childTitle = app.textFields["task.subtasks"].firstMatch
        XCTAssertTrue(childTitle.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["task.saveSubtask"].isEnabled)
        childTitle.tap()
        childTitle.typeText("Pack labels")
        tap("task.saveSubtask")
        tap("task.closeSubtask")
        let addedChild = app.buttons["task.editSubtask.0"]
        XCTAssertTrue(addedChild.waitForExistence(timeout: 5))
        tap("Repeat")
        tap("recurring.repeat")
        let quota = app.buttons["Flexible quota"].firstMatch
        XCTAssertTrue(quota.waitForExistence(timeout: 5))
        XCTAssertFalse(quota.isEnabled)
        XCTAssertTrue(app.buttons["On a schedule"].isSelected)
        tap("Cancel")
        XCTAssertTrue(app.buttons["recurring.repeat"].waitForExistence(timeout: 5))
        tap("Cancel")
        XCTAssertTrue(addedChild.waitForExistence(timeout: 5))
        XCTAssertEqual(addedChild.label, "Pack labels")
        if !title.isHittable { app.swipeDown() }
        title.tap()
        title.typeText(task)
        app.terminate()
        app.launch()
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        tap("shortcut.battlePlan")
        XCTAssertTrue(title.waitForExistence(timeout: 6))
        XCTAssertEqual(title.value as? String, task)
        XCTAssertTrue(addedChild.waitForExistence(timeout: 5))
        tap("task.save")
        XCTAssertTrue(app.buttons[task].waitForExistence(timeout: 8))
        app.terminate()
        app.launch()
        XCTAssertTrue(app.scrollViews["day.timeline"].waitForExistence(timeout: 10))
        tap("day.display")
        tap("day.moreOptions")
        let list = app.switches["day.showList"]
        XCTAssertTrue(list.waitForExistence(timeout: 5))
        list.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.5)).tap()
        tap("Done")
        XCTAssertTrue(app.scrollViews["day.blockList"].waitForExistence(timeout: 6))
        let planned = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Draft weekly plan,")).firstMatch
        XCTAssertTrue(planned.waitForExistence(timeout: 5))
        planned.tap()
        let adjust = app.buttons["day.adjust.5"]
        XCTAssertTrue(app.descendants(matching: .any)["day.intervalSummary"].firstMatch.waitForExistence(timeout: 5))
        tap("day.adjustments")
        for _ in 0..<3 {
            if adjust.exists && adjust.isHittable { break }
            app.swipeUp()
        }
        XCTAssertTrue(adjust.isHittable)
        adjust.tap()
        tap("day.saveBlock")
        let moved = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "09:05 to 10:05")).firstMatch
        XCTAssertTrue(moved.waitForExistence(timeout: 8))
        app.terminate()
        app.launch()
        XCTAssertTrue(moved.waitForExistence(timeout: 10))
        tap("shortcut.battlePlan")
        XCTAssertTrue(app.buttons[task].waitForExistence(timeout: 8))
        tap("Draft weekly plan")
        let plannedDate = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "task.planned.")).firstMatch
        for _ in 0..<3 {
            if plannedDate.exists && plannedDate.isHittable { break }
            app.swipeUp()
        }
        XCTAssertTrue(plannedDate.isHittable)
        plannedDate.tap()
        XCTAssertTrue(moved.waitForExistence(timeout: 8))
        tap("Task")
        tap("task.close")
        tap("shortcut.calendar")
        XCTAssertTrue(app.buttons["calendar.thisMonth"].waitForExistence(timeout: 6))
        for (key, label) in [("habits", "Habits"), ("recurring", "Recurring Tasks"), ("trends", "Trends"),
                             ("goals", "Time Goals"), ("history", "Change History"), ("types", "Task Types"),
                             ("conversation", "Conversation")] {
            show(key, label)
            if key == "goals" {
                tap("goals.new")
                XCTAssertTrue(app.buttons["goal-duration"].waitForExistence(timeout: 5))
                tap("goal-task-type")
                let search = app.textFields["task-type-search"]
                XCTAssertTrue(search.waitForExistence(timeout: 5))
                let initial = search.frame
                app.collectionViews["task-type-results"].swipeDown()
                XCTAssertEqual(search.frame.minY, initial.minY, accuracy: 1)
                tap("task-type-done")
                XCTAssertTrue(app.buttons["goal-task-type"].waitForExistence(timeout: 5))
                XCTAssertTrue(app.buttons["goal-period"].isHittable)
                XCTAssertTrue(app.staticTexts["starting"].exists)
                tap("goal-start-date")
                tap("wheelDatePicker.cancel")
                XCTAssertTrue(app.buttons["goal-start-date"].waitForExistence(timeout: 5))
                let create = app.buttons["Create Time Goal"]
                XCTAssertTrue(app.frame.contains(create.frame))
                XCTAssertFalse(create.isEnabled)
                tap("Cancel")
            }
        }
        leaveAccount()
        tap("signin.bob")
        // The display preference belongs to this iPhone. The block belongs to Alice.
        XCTAssertTrue(app.scrollViews["day.blockList"].waitForExistence(timeout: 10))
        XCTAssertFalse(planned.exists)
        tap("shortcut.battlePlan")
        XCTAssertTrue(app.buttons["Update reading list"].waitForExistence(timeout: 6))
        XCTAssertFalse(app.buttons[task].exists)
        leaveAccount()
        tap("signin.new")
        XCTAssertTrue(app.scrollViews["day.blockList"].waitForExistence(timeout: 10))
        XCTAssertFalse(planned.exists)
        tap("shortcut.battlePlan")
        XCTAssertTrue(app.staticTexts["No tasks here"].waitForExistence(timeout: 6))
        XCTAssertFalse(app.buttons["Update reading list"].exists)
        leaveAccount()
    }
}
