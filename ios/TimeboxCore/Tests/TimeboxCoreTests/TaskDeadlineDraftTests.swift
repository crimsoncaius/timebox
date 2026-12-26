import Foundation
import Testing
import TimeboxCore

struct TaskDeadlineDraftTests {
    private let newYork = ReportingClock(timeZone: TimeZone(identifier: "America/New_York")!)

    @Test func reconfirmingEitherOccurrenceOrAFractionalInstantLeavesThePatchEmpty() throws {
        for (zone, stamp, day, minute) in [
            ("America/New_York", "2027-11-07T05:30:00Z", "2027-11-07", 90),
            ("America/New_York", "2027-11-07T06:30:00Z", "2027-11-07", 90),
            ("America/New_York", "2027-11-07T01:45:27.250001-05:00", "2027-11-07", 105),
            ("Asia/Singapore", "2026-12-20T16:30:27.25Z", "2026-12-21", 30)
        ] {
            let clock = ReportingClock(timeZone: try #require(TimeZone(identifier: zone)))
            let task: JSON = ["deadline_at": .string(stamp)]
            var draft = TaskDeadlineDraft(task, clock: clock, defaultDue: .distantPast)
            #expect(draft.mode == .timed)
            #expect(draft.day.key == day)
            #expect(draft.minute == minute)
            draft.day = try #require(CalendarDay(key: day))
            draft.minute = minute
            #expect(draft.changes(from: task, in: clock) == [:])
        }
    }

    @Test func skippedTimeRemainsEditableAndCannotBeSavedOrLostOnDraftRecovery() throws {
        let task: JSON = ["deadline_at": "2027-03-13T07:30:00Z"]
        var draft = TaskDeadlineDraft(task, clock: newYork, defaultDue: .distantPast)
        draft.day = draft.day.adding(days: 1)
        #expect(draft.day.key == "2027-03-14")
        #expect(draft.minute == 150)
        #expect(draft.changes(from: task, in: newYork) == nil)
        let restored = try JSONDecoder().decode(TaskDeadlineDraft.self, from: JSONEncoder().encode(draft))
        #expect(restored == draft)
        #expect(restored.changes(from: [:], in: newYork) == nil)

        draft.minute = 195
        #expect(draft.changes(from: task, in: newYork) == ["deadline_at": "2027-03-14T07:15:00.000000Z"])
        draft = restored
        draft.day = draft.day.adding(days: 1)
        #expect(draft.changes(from: task, in: newYork) == ["deadline_at": "2027-03-15T06:30:00.000000Z"])
        draft.day = draft.day.adding(days: -2)
        #expect(draft.changes(from: task, in: newYork) == [:])
    }

    @Test func changingADayKeepsTheReportingZonesClockTimeAcrossMidnightUTC() {
        let singapore = ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!)
        let task: JSON = ["deadline_at": "2026-12-20T16:30:00Z"]
        var draft = TaskDeadlineDraft(task, clock: singapore, defaultDue: .distantPast)
        draft.day = CalendarDay(year: 2026, month: 12, day: 24)
        #expect(draft.changes(from: task, in: singapore) == ["deadline_at": "2026-12-23T16:30:00.000000Z"])
    }

    @Test func dateOnlyDaysSurviveZoneChangesAndUnrelatedEdits() throws {
        for (from, to, key) in [
            ("America/New_York", "America/Los_Angeles", "2027-01-05"),
            ("America/Los_Angeles", "Pacific/Honolulu", "2027-02-01"),
            ("UTC", "Pacific/Apia", "2011-12-30")
        ] {
            let old = ReportingClock(timeZone: try #require(TimeZone(identifier: from)))
            let new = ReportingClock(timeZone: try #require(TimeZone(identifier: to)))
            let task: JSON = ["deadline_date": .string(key), "deadline_at": .null]
            let draft = TaskDeadlineDraft(task, clock: old, defaultDue: .distantPast)
            #expect(draft.mode == .date)
            #expect(TaskDeadlineDraft(task, clock: new, defaultDue: .distantPast) == draft)
            #expect(draft.changes(from: task, in: new) == [:])
            #expect(draft.changes(from: [:], in: new) == ["deadline_date": .string(key)])
        }
    }

    @Test func changingKindClearsOnlyTheOldRepresentation() {
        let task: JSON = ["deadline_at": "2027-11-07T06:30:00Z"]
        var draft = TaskDeadlineDraft(task, clock: newYork, defaultDue: .distantPast)
        draft.mode = .date
        #expect(draft.changes(from: task, in: newYork) == ["deadline_date": "2027-11-07", "deadline_at": .null])
        draft.mode = .none
        #expect(draft.changes(from: task, in: newYork) == ["deadline_at": .null])
        draft.mode = .timed
        #expect(draft.changes(from: task, in: newYork) == [:])
        #expect(draft.changes(from: ["deadline_date": "2027-11-07"], in: newYork) ==
            ["deadline_date": .null, "deadline_at": "2027-11-07T05:30:00.000000Z"])
    }
}
