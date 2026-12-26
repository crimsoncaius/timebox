import Foundation
import Testing
import TimeboxCore
@testable import Timebox

struct RecurringDraftTests {
    private let axis = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!))
    private let template: JSON = [
        "title": "Prepare", "start_date": "2026-03-09", "weekdays": [0, 3], "frequency": "weekly", "mode": "scheduled",
        "track_as_habit": true, "checklist_items": [["id": 15, "title": "Plan", "track_as_habit": true],
                                                   ["id": 16, "title": "Pack", "track_as_habit": false]],
        "preplanning_mode": "planned_time", "preplanning_schedule": [
            "slots": [["id": 34, "position": 0, "key": "saved-slot", "weekday": 0, "start_minute": 480, "end_minute": 540]]
        ]
    ]

    @Test func createRetriesKeepOneIdentityWithoutChangingEdits() {
        let draft = RecurringDraft(template, axis: axis)
        let id = UUID()
        let payload = draft.create(axis, backfill: true, creationID: id)
        #expect(payload["creation_id"].string == id.uuidString.lowercased())
        #expect(draft.create(axis, backfill: true, creationID: id) == payload)
        #expect(draft.create(axis, backfill: true, creationID: UUID()) != payload)
        #expect(draft.patch(axis, original: draft).object["creation_id"] == nil)
    }

    @Test func quotaCardsUseTheInclusiveWindowEnd() throws {
        for end in ["2026-12-21", "2026-12-27", "2026-12-31"] {
            let row: JSON = ["mode": "quota", "next_occurrence": "2026-12-21",
                             "upcoming": [["start": "2026-12-21", "end": .string(end)]]]
            let date = try #require(axis.calendarDate(end))
            #expect(axis.routineTiming(row) == "Period ends " + axis.routineDate(date))
        }
        #expect(axis.routineTiming(["mode": "quota", "upcoming": []]) == "No current period")
    }

    @Test func routineDatesUseReadableMonthsInTheAccountTimeZone() throws {
        let instant = try Date("2026-11-30T16:30:00Z", strategy: .iso8601)
        let december = DateFormatter()
        december.locale = .current
        december.calendar = axis.calendar
        december.timeZone = axis.zone
        december.dateFormat = "MMM"
        #expect(axis.routineDate(instant) == "1 \(december.string(from: instant))")
        #expect(axis.routineMonth(instant) != "M12")
    }

    @Test func datesAndServerSlotKeys() throws {
        let before = RecurringDraft(template, axis: axis)
        #expect(axis.clock.dateKey(for: before.start) == "2026-03-09")
        #expect(before.start == axis.day(before.start))
        #expect(before.weekdays == [0, 3])
        var draft = before
        draft.slots[0].end = 570
        try draft.validate()
        let patch = draft.patch(axis, original: before)
        #expect(patch.object.count == 1)
        #expect(patch["preplanning_schedule"]["slots"].array.first == [
            "key": "saved-slot", "weekday": 0, "start_minute": 480, "end_minute": 570
        ])
        draft.destination = "ready_to_plan"
        #expect(draft.patch(axis, original: before) == ["preplanning_mode": "ready_to_plan", "preplanning_schedule": .null])
    }

    @Test func rejectInvalidAndOverlappingSlots() throws {
        var draft = RecurringDraft(template, axis: axis)
        draft.slots.append(RecurringSlot(["start_minute": 530, "end_minute": 560], weekday: 0))
        #expect(throws: DayIssue.self) { try draft.validate() }
        draft.slots[1].weekday = 3
        try draft.validate()
        draft.slots[1].end = 559
        #expect(throws: DayIssue.self) { try draft.validate() }
        draft.slots.removeLast()
        draft.weekdays.remove(0)
        #expect(throws: DayIssue.self) { try draft.validate() }
        draft.weekdays = []
        #expect(throws: DayIssue.self) { try draft.validateRule() }
    }

    @Test func quotaUsesCalendarPeriodsOnly() throws {
        var draft = RecurringDraft(template, axis: axis)
        draft.checklist = ""
        draft.quota = true
        draft.interval = 3
        draft.keepOverdue = true
        draft.ending = .count
        draft.quotaCount = 4
        draft.cycles = 5
        try draft.validate()
        let body = draft.create(axis, backfill: true)
        #expect(body["quota_count"] == 4)
        #expect(body["cycle_limit"] == 5)
        #expect(body["interval"] == 1)
        #expect(body["preplanning_schedule"].isNull)
        #expect(body["preplanning_mode"] == "none")
        #expect(body["weekdays"] == [])
        #expect(body["keep_unfinished_overdue"] == false)
        #expect(body["confirm_backfill"] == true)
        #expect(body.object["task_type_id"] == nil)
        draft.typeCleared = true
        #expect(draft.create(axis, backfill: false).object["task_type_id"] == .null)
    }

    @Test func checklistRenamesRetainTrackingWithoutResendingChoices() {
        let original = RecurringDraft(template, axis: axis)
        var draft = original
        #expect(original.trackedItems == [15])
        draft.checklist = "Plan tomorrow\n  Pack\n"
        #expect(draft.patch(axis, original: original) == ["checklist_titles": ["Plan tomorrow", "Pack"]])
        draft = original
        draft.trackedItems = [16]
        #expect(draft.patch(axis, original: original) == ["habit_checklist_item_ids": [16]])
        draft.track = false
        #expect(draft.patch(axis, original: original) == ["track_as_habit": false])
    }
}
