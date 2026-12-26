import Foundation
import Testing
@testable import Timebox

struct ShortcutTests {
    @Test func unpinPromotesFirstVisibleAndPersists() throws {
        var layout = ShortcutLayout()
        #expect(layout.pinned == [.day, .battlePlan, .calendar])
        for destination in layout.pinned {
            layout.move(destination, to: .more)
        }
        let saved = try JSONEncoder().encode(layout)
        let restored = try JSONDecoder().decode(ShortcutLayout.self, from: saved)
        #expect(restored.pinned == [.trends, .day, .battlePlan])
        #expect(restored.more == layout.more)
        #expect(!restored.more.contains(.settings))
    }

    @Test func appActivityAppearsBesideTrendsAndCanBePinned() throws {
        let original = ShortcutLayout()
        #expect(original.more.prefix(2) == [.trends, .appActivity])
        let old = Data(#"{"pinned":["calendar","day","goals"],"more":["habits","trends","battlePlan"],"hidden":["history"]}"#.utf8)
        var migrated = try JSONDecoder().decode(ShortcutLayout.self, from: old)
        #expect(migrated.pinned == [.calendar, .day, .goals])
        #expect(migrated.more.prefix(4) == [.habits, .trends, .appActivity, .battlePlan])
        migrated.move(.appActivity, to: .pinned, at: 2)
        let restored = try JSONDecoder().decode(ShortcutLayout.self, from: JSONEncoder().encode(migrated))
        #expect(restored.pinned == [.calendar, .day, .appActivity])
        #expect(restored.more.first == .goals)
        #expect(!restored.more.contains(.appActivity))
    }

    @Test func appActivityMigrationPreservesOptionalWorkoutShortcut() throws {
        let old = Data(#"{"pinned":["day","workouts","battlePlan"],"more":["trends","habits","calendar"],"hidden":[]}"#.utf8)
        let migrated = try JSONDecoder().decode(ShortcutLayout.self, from: old)
        #expect(migrated.workoutsEnabled(true).pinned == [.day, .workouts, .battlePlan])
        #expect(migrated.more.prefix(3) == [.trends, .appActivity, .habits])
        let disabled = migrated.workoutsEnabled(false)
        #expect(disabled.pinned == [.day, .battlePlan, .trends])
        #expect(disabled.more.first == .appActivity)
        #expect(disabled.preservingWorkoutShortcut(from: migrated) == migrated)
    }

    @Test func dragAcrossSectionsKeepsThreePins() throws {
        var layout = ShortcutLayout()
        let start = try #require(layout.rows.firstIndex(of: .destination(.goals)))
        layout.drop(from: IndexSet(integer: start), to: 2)
        #expect(layout.pinned == [.day, .goals, .battlePlan])
        #expect(layout.more.first == .calendar)
        layout.drop(from: IndexSet(integer: 2), to: layout.rows.count)
        #expect(layout.pinned == [.day, .battlePlan, .calendar])
        #expect(layout.hidden == [.goals])
    }

    @Test func droppingAPinIntoMoreKeepsTheDropPosition() throws {
        let original = ShortcutLayout()
        // Insertion targets around the first two More rows. Trends leaves More to fill the pin.
        for (offset, index) in [(0, 0), (1, 0), (2, 1), (3, 2)] {
            for pin in original.pinned {
                var layout = original
                let from = try #require(layout.rows.firstIndex(of: .destination(pin)))
                let more = try #require(layout.rows.firstIndex(of: .destination(.trends)))
                layout.drop(from: IndexSet(integer: from), to: more + offset)
                #expect(layout.pinned == original.pinned.filter { $0 != pin } + [.trends])
                #expect(layout.more.firstIndex(of: pin) == index)
                #expect(layout.more.filter { $0 != pin } == Array(original.more.dropFirst()))
            }
        }
        // Hidden does not lose a row, so its drop index is unchanged.
        var hidden = original
        hidden.move(.goals, to: .hidden)
        hidden.move(.types, to: .hidden)
        let from = try #require(hidden.rows.firstIndex(of: .destination(.day)))
        let target = try #require(hidden.rows.firstIndex(of: .destination(.goals)))
        hidden.drop(from: IndexSet(integer: from), to: target)
        #expect(hidden.hidden == [.types, .day, .goals])
    }

    private func onlyPinsVisible(workoutsAt index: Int) -> ShortcutLayout {
        var layout = ShortcutLayout().workoutsEnabled(true)
        layout.move(.workouts, to: .pinned, at: index)
        for destination in layout.more.reversed() { layout.move(destination, to: .hidden) }
        return layout
    }

    @Test func savingWhileWorkoutsIsOffReturnsItsSubstituteToHidden() throws {
        for index in 0..<3 {
            let saved = onlyPinsVisible(workoutsAt: index)
            let substitute = try #require(saved.hidden.first)
            let disabled = saved.workoutsEnabled(false)
            #expect(disabled.pinned.last == substitute)
            #expect(disabled.preservingWorkoutShortcut(from: saved) == saved)

            var edited = disabled
            edited.move(.habits, to: .more)
            let restored = edited.preservingWorkoutShortcut(from: saved)
            #expect(restored.pinned == saved.pinned)
            #expect(restored.more == [.habits])
            #expect(restored.hidden == saved.hidden.filter { $0 != .habits })
        }
    }

    @Test func movingTheWorkoutSubstituteKeepsTheChosenPlacement() throws {
        let saved = onlyPinsVisible(workoutsAt: 0)
        let substitute = try #require(saved.hidden.first)
        var pinned = saved.workoutsEnabled(false)
        pinned.move(substitute, to: .pinned)
        #expect(pinned.preservingWorkoutShortcut(from: saved).pinned == [.workouts, substitute, saved.pinned[1]])
        var shown = saved.workoutsEnabled(false)
        shown.move(.habits, to: .more)
        shown.move(substitute, to: .more)
        #expect(shown.preservingWorkoutShortcut(from: saved).more.contains(substitute))
        // Restoring defaults deliberately shows every destination.
        #expect(saved.hidden.first == .calendar)
        #expect(ShortcutLayout().preservingWorkoutShortcut(from: saved).hidden.isEmpty)
    }

    @Test func fourthPinDisplacesTheLastShortcutAndPreservesOrder() throws {
        var draft = ShortcutLayout()
        draft.move(.habits, to: .pinned)
        #expect(draft.pinned == [.habits, .day, .battlePlan])
        #expect(draft.more.first == .calendar)
        draft.reorder(.pinned, from: IndexSet(integer: 1), to: 3)
        draft.move(.trends, to: .hidden)
        draft.move(.goals, to: .hidden)
        draft.reorder(.hidden, from: IndexSet(integer: 0), to: 2)
        #expect(draft.pinned == [.habits, .battlePlan, .day])
        #expect(draft.hidden == [.trends, .goals])
        let saved = try JSONEncoder().encode(draft)
        let restored = try JSONDecoder().decode(ShortcutLayout.self, from: saved)
        #expect(restored == draft)
    }

    @Test func decodingRepairsStaleDuplicatesAndPreservesNewDestinations() throws {
        let data = Data("""
            {
                "pinned": ["obsolete", "settings", "calendar", "habits", "calendar", "day", "trends"],
                "more": ["conversation", "habits", "types", "conversation"],
                "hidden": ["types", "settings", "calendar", "types"]
            }
            """.utf8)
        let layout = try JSONDecoder().decode(ShortcutLayout.self, from: data)
        #expect(layout.pinned == [.calendar, .habits, .day])
        #expect(layout.more == [.trends, .appActivity, .conversation, .battlePlan, .recurring, .goals, .history])
        #expect(layout.hidden == [.types])
    }

    @Test func lastThreeVisibleCannotBeUnpinned() throws {
        var layout = ShortcutLayout()
        for destination in layout.more { layout.move(destination, to: .hidden) }
        let before = layout
        layout.move(.day, to: .more)
        layout.move(.settings, to: .pinned)
        #expect(layout == before)
        let data = Data(#"{"pinned":[],"more":[],"hidden":["habits","day","calendar","trends","appActivity","goals","battlePlan","types","history","conversation","recurring"]}"#.utf8)
        let restored = try JSONDecoder().decode(ShortcutLayout.self, from: data)
        #expect(restored.pinned == [.habits, .day, .calendar])
        #expect(restored.more.isEmpty)
        #expect(restored.hidden.count == 8)
    }

    @Test @MainActor func failedShortcutSaveRetainsPreviousLayoutAndRetriesFailedOrder() throws {
        let changes = ShortcutChanges(failNextWrite: false)
        var target = ShortcutLayout()
        target.move(.habits, to: .pinned)
        var saved = Data()
        var attempts = 0

        let first = changes.update(target) { data in
            attempts += 1
            if attempts == 1 { throw ShortcutSaveError.writeFailed }
            saved = data
        }
        #expect(!first)
        #expect(saved.isEmpty)
        #expect(changes.failedOrder == target)
        let firstID = try #require(changes.failureID)

        let retried = changes.retry { data in
            attempts += 1
            saved = data
        }
        #expect(retried)
        #expect(changes.failedOrder == nil)
        #expect(changes.failureID == nil)
        #expect(attempts == 2)
        let restored = try JSONDecoder().decode(ShortcutLayout.self, from: saved)
        #expect(restored == target)

        // Repeated failure generates a fresh notice identity so timers reset.
        #expect(!changes.update(target) { _ in throw ShortcutSaveError.writeFailed })
        let secondID = try #require(changes.failureID)
        #expect(secondID != firstID)
        changes.dismissFailure()
        #expect(changes.failedOrder == nil)
        #expect(changes.failureID == nil)
    }
}
