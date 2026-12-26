import Foundation
import Testing
@testable import TimeboxCore

@Test func addChecklistHabitDoesNotReplaceExistingTracking() {
    #expect(RecurringDraft.trackChecklistItem(81) == ["track_checklist_item_id": 81])
}

@Test(arguments: [false, true])
func quotaProtectsEnteredAndCopiedSubtasks(copied: Bool) throws {
    let axis = DayAxis(clock: ReportingClock(timeZone: .gmt))
    let seed: JSON = [
        "title": "Garden maintenance", "description": "Before breakfast", "importance": "high",
        "checklist_items": copied ? [["title": "Water seedlings"], ["title": "Weed"]] : []
    ]
    var draft = RecurringDraft(seed, axis: axis)
    if !copied { draft.checklist = " Water seedlings\n \nWeed " }
    draft.interval = 2
    draft.keepOverdue = true
    draft.destination = "planned_time"
    draft.track = true
    let original = draft
    #expect(draft.quotaUnavailableReason != nil)
    draft.quota = true
    #expect(throws: DayIssue.self) { try draft.validateSchedule() }
    #expect(throws: DayIssue.self) { try draft.validate() }
    #expect(draft.create(axis, backfill: false)["checklist_titles"] == ["Water seedlings", "Weed"])
    draft.quota = false
    #expect(draft == original)
    try draft.validate()
    #expect(draft.create(axis, backfill: false)["checklist_titles"] == ["Water seedlings", "Weed"])

    draft.checklist = " \n\t"
    #expect(draft.quotaUnavailableReason == nil)
    draft.quota = true
    try draft.validate()
    #expect(draft.create(axis, backfill: false)["checklist_titles"] == [])
}

@Test func editingAnExistingQuotaLeavesLegacyItemsUntouched() throws {
    let axis = DayAxis(clock: ReportingClock(timeZone: .gmt))
    let row: JSON = ["id": 9, "title": "Read", "mode": "quota", "quota_count": 2,
                     "checklist_items": [["id": 5, "title": "Journal"]]]
    #expect(row.scheduledChecklistItems.isEmpty)
    let saved = RecurringDraft(row, axis: axis)
    var edited = saved
    edited.track = true
    try edited.validate()
    #expect(edited.patch(axis, original: saved) == ["track_as_habit": true])
}

@Test(arguments: [false, true])
func recurringDefaultsMatchNewSeriesAndHabits(track: Bool) throws {
    let axis = DayAxis(clock: ReportingClock(timeZone: try #require(TimeZone(identifier: "Asia/Singapore"))))
    var draft = RecurringDraft(habit: track, axis: axis)
    draft.title = "Morning"
    draft.start = try #require(axis.calendarDate("2027-11-30"))
    draft.frequency = "monthly"
    draft.ending = .date
    let monthly = draft.create(axis, backfill: false)
    #expect(monthly["track_as_habit"].bool == track)
    #expect(monthly["month_day"] == 1)
    #expect(monthly["end_date"] == "2028-02-29")
    draft.start = try #require(axis.calendarDate("2027-12-01"))
    #expect(draft.rule(axis)["end_date"] == "2028-02-29")
    draft.ending = .count
    #expect(draft.rule(axis)["cycle_limit"] == 12)
    #expect(draft.rule(axis)["end_date"].isNull)
    draft.frequency = "weekly"
    #expect(throws: DayIssue.self) { try draft.validate() }
    draft.weekdays = [5, 2]
    draft.destination = "planned_time"
    try draft.validate()
    #expect(draft.create(axis, backfill: false)["preplanning_schedule"] == [
        "slots": [["weekday": 2, "start_minute": 540, "end_minute": 600]]
    ])
    draft.keepOverdue = true
    draft.interval = 4
    draft.quota = true
    let quota = draft.create(axis, backfill: false)
    #expect(quota["quota_count"] == 1)
    #expect(quota["interval"] == 1)
    #expect(quota["weekdays"] == [])
    #expect(quota["preplanning_mode"] == "none")
    #expect(quota["keep_unfinished_overdue"] == false)
    draft.quota = false
    #expect(draft.slots.isEmpty)
    #expect(draft.destination == "none")
    #expect(draft.interval == 1)
    #expect(!draft.keepOverdue)
}

@Test func recurringDefaultsDoNotReplaceSavedSchedule() throws {
    let axis = DayAxis(clock: ReportingClock(timeZone: .gmt))
    let series: JSON = [
        "title": "Existing schedule", "frequency": "weekly", "weekdays": [3, 5],
        "start_date": "2026-10-01", "end_date": "2027-05-14",
        "preplanning_mode": "planned_time", "preplanning_schedule": [
            "slots": [["weekday": 5, "key": "saved", "start_minute": 400, "end_minute": 455]]
        ]
    ]
    let original = RecurringDraft(series, axis: axis)
    var changed = original
    changed.title = "Renamed"
    try changed.validate()
    #expect(changed.weekdays == [3, 5])
    #expect(changed.rule(axis)["end_date"] == series["end_date"])
    #expect(changed.create(axis, backfill: false)["preplanning_schedule"] == series["preplanning_schedule"])
    #expect(changed.patch(axis, original: original) == ["title": "Renamed"])
}

@Test func seriesTrackingDefaultsResetAndAllowExplicitExceptions() {
    let axis = DayAxis(clock: ReportingClock(timeZone: .gmt))
    let original = RecurringDraft([
        "track_as_habit": true, "checklist_items": [
            ["id": 5, "title": "Review", "track_as_habit": true],
            ["id": 8, "title": "Pack", "track_as_habit": false]
        ]
    ], axis: axis)
    var draft = original
    draft.trackedItems.remove(5)
    draft.checklist += "\nStretch"
    let combined = draft.patch(axis, original: original)
    #expect(combined["inherit_new_item_tracking"] == true)
    #expect(combined["habit_checklist_item_ids"] == [])
    draft = original
    draft.track = false
    #expect(draft.trackedItems.isEmpty)
    #expect(draft.patch(axis, original: original) == ["track_as_habit": false])
    draft.trackedItems.insert(8)
    #expect(draft.patch(axis, original: original) == ["track_as_habit": false, "habit_checklist_item_ids": [8]])
    draft.track = true
    #expect(draft.trackedItems == [5])
    #expect(draft.patch(axis, original: original).object.isEmpty)
}

extension DayFixtureTests {
    @Test func endedSeriesCanChangeNameAndHabitTrackingWithoutRestarting() async throws {
        let writer = try await session()
        let week = try await request(.get, "habits", token: writer)
        let today = try #require(axis.calendarDate(week["today"].string))
        var initial = RecurringDraft(habit: true, axis: axis)
        initial.title = "Past series"
        initial.checklist = "Review"
        initial.start = axis.shift(today, by: -1)
        initial.typeCleared = true
        let created = try await request(.post, "recurring-templates", token: writer,
                                        body: initial.create(axis, backfill: true))
        let path = "recurring-templates/\(created.id)"
        let yesterday = axis.clock.dateKey(for: initial.start)
        let tick = "habits/\(created.id)/days/\(yesterday)"
        _ = try await request(.post, tick, token: writer)
        let ended = try await request(.post, "\(path)/end", token: writer)
        #expect(ended["status"] == "ended")
        let saved = RecurringDraft(ended, axis: axis)
        var draft = saved
        draft.title = "Renamed past series"
        draft.track = false
        let patch = draft.patch(axis, original: saved)
        #expect(patch == ["title": "Renamed past series", "track_as_habit": false])
        _ = try await request(.patch, path, token: writer, body: patch)
        let reader = try await session()
        let fresh = try await request(.get, path, token: reader)
        #expect(fresh["title"] == "Renamed past series")
        #expect(fresh["status"] == "ended")
        #expect(fresh["track_as_habit"] == false)
        #expect(fresh["checklist_items"].array.first?["track_as_habit"] == false)
        let query = [URLQueryItem(name: "week", value: yesterday)]
        let hidden = try await request(.get, "habits", token: reader, query: query)
        #expect(!hidden["habits"].array.contains { $0["template_id"] == created["id"] })
        _ = try await request(.patch, path, token: writer, body: ["track_as_habit": true])
        let visible = try await request(.get, "habits", token: reader, query: query)
        let row = try #require(visible["habits"].array.first { $0["template_id"] == created["id"] })
        #expect(row["status"] == "ended")
        #expect(row["days"].array.first { $0["date"].string == yesterday }?["state"] == "met")
        _ = try await request(.delete, path, token: writer)
    }

    @Test func seriesTrackingSwitchAndItemChoicesPersistTogether() async throws {
        let writer = try await session()
        let reader = try await session()
        let week = try await request(.get, "habits", token: writer)
        var initial = RecurringDraft(axis: axis)
        initial.title = "Synthetic habit choices"
        initial.checklist = "Review\nPack"
        initial.start = try #require(axis.calendarDate(week["today"].string))
        initial.typeCleared = true
        let created = try await request(.post, "recurring-templates", token: writer,
                                        body: initial.create(axis, backfill: false))
        let path = "recurring-templates/\(created.id)"
        let review = try #require(created["checklist_items"].array.first { $0["title"] == "Review" }?.id)
        let pack = try #require(created["checklist_items"].array.first { $0["title"] == "Pack" }?.id)
        for (track, item) in [(true, review), (false, pack)] {
            let current = try await request(.get, path, token: writer)
            let original = RecurringDraft(current, axis: axis)
            var draft = original
            draft.track = track
            draft.trackedItems = [item]
            let change = draft.patch(axis, original: original)
            #expect(change == ["track_as_habit": .bool(track), "habit_checklist_item_ids": [.int(item)]])
            _ = try await request(.patch, path, token: writer, body: change)
            let saved = try await request(.get, path, token: reader)
            #expect(saved["track_as_habit"].bool == track)
            #expect(saved["checklist_items"].array.filter { $0["track_as_habit"] == true }.map(\.id) == [item])
            let habits = try await request(.get, "habits", token: reader)
            let row = try #require(habits["habits"].array.first { $0["template_id"] == created["id"] })
            #expect(row["tracked"].bool == track)
            #expect(row["items"].array.map { $0["item_id"].int } == [item])
        }
        _ = try await request(.post, path + "/end", token: writer)
        _ = try await request(.delete, path, token: writer)
    }
}
