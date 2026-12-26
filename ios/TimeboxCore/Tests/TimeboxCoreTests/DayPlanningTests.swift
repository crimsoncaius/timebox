import Foundation
import Testing
@testable import TimeboxCore

struct DayPlanningTests {
    private let singapore = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!))
    private let newYork = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "America/New_York")!))

    private func placement(_ id: Int, _ start: Date, _ minutes: Int = 30) -> DayItem {
        DayItem(kind: .draft, record: ["id": .int(id), "title": .string("Task \(id)")],
                sourceDate: singapore.clock.dateKey(for: start),
                interval: DateInterval(start: start, duration: Double(minutes * 60)))
    }

    @Test func readinessAndSearch() {
        let tasks: [JSON] = [
            ["id": 1, "status": "in_progress", "title": "Write report"],
            ["id": 2, "status": "open", "title": "Edit report"],
            ["id": 3, "status": "open", "ready_to_plan": true, "recurrence_kind": "scheduled"],
            ["id": 4, "status": "in_progress", "is_blocked": true],
            ["id": 5, "status": "in_progress", "deleted_at": "2026-11-03"],
            ["id": 6, "status": "in_progress", "archived_at": "2026-11-03"],
            ["id": 7, "status": "completed"],
            ["id": 8, "status": "in_progress", "readiness_pending": true],
            ["id": -1, "status": "in_progress"],
            ["id": 9, "status": "in_progress", "recurrence_kind": "quota_parent",
             "session_tasks": [["id": 10, "status": "open", "recurrence_kind": "session", "ready_to_plan": true]]]
        ]
        #expect(DayPlanning.candidates(tasks, search: "").map(\.id) == [1, 3, 10])
        #expect(DayPlanning.candidates(tasks, search: " REPORT ").map(\.id) == [1, 2])
        #expect(DayPlanning.candidates(tasks).map(\.id) == [1, 2, 3, 10])
    }

    @Test func pickerShowsSavingButCannotScheduleItAndSearchMatchesOnlyTitles() {
        let rows: [JSON] = [
            ["id": 1, "status": "open", "title": "Write", "ready_to_plan": true, "position": 4],
            ["id": 2, "status": "in_progress", "title": "Review", "position": 3,
             "description": "Write this", "project": ["name": "Write"]],
            ["id": 3, "status": "open", "title": "Write notes", "position": 2,
             "recurrence_kind": "scheduled", "ready_to_plan": true, "readiness_pending": true],
            ["id": -1, "status": "in_progress", "title": "Unsynced", "position": 5],
            ["id": 4, "status": "in_progress", "title": "Write", "position": 1, "is_blocked": true]
        ]
        let ready = DayPlanning.picker(rows, search: "  ")
        #expect(ready.map(\.id) == [3, 2, -1])
        #expect(ready.filter { $0["readiness_pending"] == true }.map(\.id) == [3, -1])
        #expect(DayPlanning.candidates(rows, search: "").map(\.id) == [2])
        #expect(DayPlanning.picker(rows, search: " write ").map(\.id) == [3, 1])
        #expect(DayPlanning.candidates(rows, search: "WRITE").map(\.id) == [1])
    }

    @Test func recurringEditsMatchByOccurrenceAndKeepTheDatesOwnMembership() throws {
        let current: JSON = ["id": 3, "recurring_template_id": 9, "recurrence_kind": "scheduled",
                             "title": "Write", "status": "open", "ready_to_plan": false]
        let later = current.merging(["id": 4, "outstanding_occurrence_count": 2])
        let quota: JSON = ["id": 5, "recurring_template_id": 10, "recurrence_kind": "quota_parent",
                           "session_tasks": [["id": 6, "status": "in_progress"]]]
        let base: JSON = ["tasks": ["items": [current]], "recurring": [
            "2026-10-03": [current, quota], "2026-10-04": [later, quota]
        ]]
        var journal = PlannerJournal()
        let ready = try journal.append(["kind": "edit", "target": 3, "values": ["ready_to_plan": true]])
        func occurrences(_ day: String = "2026-10-03") -> [JSON] {
            PlannerProjection(snapshot: base, journal: journal).recurring[day] ?? []
        }
        #expect(DayPlanning.picker(occurrences(), search: "").map(\.id) == [3, 6])
        #expect(DayPlanning.candidates(occurrences()).map(\.id) == [6])
        #expect(occurrences("2026-10-04") == [later, quota])
        journal.reject(ready.id, reason: "Conflict")
        #expect(DayPlanning.picker(occurrences(), search: "").map(\.id) == [6])
        _ = try journal.append(["kind": "edit", "target": 3, "values": ["description": "Only a detail"]])
        #expect(DayPlanning.candidates(occurrences(), search: "write").map(\.id) == [3])
        let state = PlannerProjection(snapshot: base, journal: journal)
        let edits = PlannerProjection.OccurrenceEdits(tasks: state.tasks, operations: journal.operations)
        let fresher = current.merging(["is_blocked": true, "outstanding_occurrence_count": 3])
        #expect(edits.apply([fresher]) == [fresher.merging(["description": "Only a detail"])])
        _ = try journal.append(["kind": "edit", "target": 3, "values": ["is_blocked": true]])
        #expect(DayPlanning.picker(occurrences(), search: "write").isEmpty)
        _ = try journal.append(["kind": "trash", "target": 3])
        #expect(occurrences() == [quota])
        #expect(occurrences("2026-10-04") == [later, quota])
    }

    @Test func quotaSessionProjectionUpdatesOnlyThatSessionAndReflectsUnplanning() throws {
        let first: JSON = ["id": 11, "title": "Session 1", "status": "open", "parent_title": "Read",
                           "ready_to_plan": true, "recurrence_kind": "session", "task_type_id": 7]
        let second = first.merging(["id": 12, "title": "Session 2"])
        let parent: JSON = ["id": 10, "status": "open", "title": "Read", "recurrence_kind": "quota_parent",
                            "session_tasks": [first, second]]
        let base: JSON = ["days": [["date": "2026-10-03"]], "tasks": ["items": [parent]],
                          "task_types": [["id": 7, "name": "books"]],
                          "recurring": ["2026-10-03": [parent], "2026-10-04": [parent]]]
        let ready = DayPlanning.picker([parent], search: "")
        #expect(ready.map(DayPlanning.taskLabel) == ["Read · Session 1", "Read · Session 2"])
        #expect(DayPlanning.picker([parent], search: "Read").isEmpty)
        var journal = PlannerJournal()
        let create = try journal.append(["kind": "plan", "values": ["placements": [[
            "date": "2026-10-03", "task_id": 11, "start_minute": 30, "end_minute": 60
        ]]]])
        let projected = PlannerProjection(snapshot: base, journal: journal)
        let block = try #require(projected.days.first?["time_blocks"].array.first)
        #expect(block["task"]["title"] == "Session 1")
        #expect(block["task_type"]["name"] == "books")
        for rows in [projected.tasks] + projected.recurring.values {
            #expect(DayPlanning.candidates(rows, search: "").map(\.id) == [12])
            #expect(DayPlanning.candidates(rows).first?["planned_dates"] == ["2026-10-03"])
        }
        _ = try journal.append(["kind": "block_delete", "date": "2026-10-03", "target": .int(create.localID)])
        let removed = PlannerProjection(snapshot: base, journal: journal)
        #expect(DayPlanning.candidates(removed.tasks).first?["planned_dates"] == [])
        #expect(DayPlanning.candidates(removed.tasks, search: "").map(\.id) == [12])
    }

    @Test func trackingFindsAndNamesSessionsByTheirQuota() {
        func quota(_ id: Int, _ title: String) -> JSON {
            let sessions: [JSON] = (1...2).map {
                ["id": .int(id + $0), "title": .string("Session \($0)"), "parent_title": .string(title), "status": "open",
                 "recurrence_kind": "quota_session"]
            }
            return ["id": .int(id), "title": .string(title), "status": "open", "recurrence_kind": "quota_parent",
                    "session_tasks": .array(sessions)]
        }
        let tasks: [JSON] = [quota(10, "Practice piano"), quota(20, "Read fiction"),
                             ["id": 30, "title": "Session planning", "status": "open"],
                             ["id": 40, "title": "Piano invoice", "status": "completed", "completed_at": "2026-10-03T02:00:00Z"]]
        func labels(_ search: String) -> [String] {
            DayPlanning.trackable(tasks, search: search).map(DayPlanning.taskLabel)
        }
        #expect(labels(" practice PIANO ") == ["Practice piano · Session 1", "Practice piano · Session 2"])
        #expect(labels("session") == ["Practice piano · Session 1", "Practice piano · Session 2", "Read fiction · Session 1",
                                      "Read fiction · Session 2", "Session planning"])
        #expect(DayPlanning.trackable(tasks, search: "Read fiction · Session 1").map(\.id) == [21])
        #expect(DayPlanning.trackable(tasks, search: "", pending: { $0 == 11 }).map(\.id) == [12, 21, 22, 30])
        let earlier = Date(timeIntervalSince1970: 0)
        #expect(DayPlanning.trackable(tasks, search: "invoice", historicalEnd: earlier).map(\.id) == [40])
    }

    @Test func provisionalBlockTypeIsPartOfCreationAndNeverLeaksToTheCatalog() throws {
        let base: JSON = ["days": [["date": "2026-10-03"]], "task_types": [["id": 7, "name": "work"]],
                          "tasks": ["items": [["id": 2, "task_type_id": 7, "description": "Task notes"]]]]
        var journal = PlannerJournal()
        let value = DayPlanning.typeSelection(7, explicit: true, editing: nil, linked: true,
                                              types: [], draftPath: "work/design")
        #expect(value == ["task_type_path": "work/design"])
        let body = value.merging(["task_id": 2, "start_minute": 60, "end_minute": 90, "note": "Block notes"])
        let operation = try journal.append(["kind": "block_create", "date": "2026-10-03", "values": body])
        #expect(journal.operations.count == 1)
        let projected = PlannerProjection(snapshot: base, journal: journal)
        #expect(projected.types == base["task_types"].array)
        #expect(projected.tasks.first?["description"] == "Task notes")
        let block = try #require(projected.days.first?["time_blocks"].array.first)
        #expect(block["note"] == "Block notes")
        #expect(block["task_type"]["name"] == "work/design")
        #expect(block["task_type_id"].isNull)
        journal.reject(operation.id, reason: "Overlap")
        let rejected = PlannerProjection(snapshot: base, journal: journal)
        #expect(rejected.types == base["task_types"].array)
        #expect(rejected.days.first?["time_blocks"].array.isEmpty == true)
    }

    @Test func automaticSelectionDiffersFromClearingAndOverridingTaskDefaults() {
        func value(explicit: Bool, linked: Bool = false, types: [JSON] = []) -> JSON {
            DayPlanning.typeSelection(nil, explicit: explicit, editing: nil, linked: linked, types: types)
        }
        #expect(value(explicit: false).object.isEmpty)
        #expect(value(explicit: true) == ["task_type_id": .null])
        #expect(value(explicit: true, linked: true) == ["task_type_path": "unspecified"])
        #expect(value(explicit: true, linked: true, types: [["id": 5, "name": "unspecified"]]) == ["task_type_id": 5])
    }

    @Test func bothRepeatedHoursAndSkippedHour() throws {
        let spring = try Date("2026-03-08T12:00:00Z", strategy: .iso8601)
        let skipped = newYork.gridTime(150, on: spring)
        #expect(newYork.label(skipped) == "03:30")
        let short = DateInterval(start: newYork.gridTime(90, on: spring), end: skipped)
        #expect(short.duration == 3600)
        #expect(newYork.change(short) == "Clocks +1h")
        #expect(newYork.grid(short) == ["start_minute": 90, "end_minute": 210])
        let fall = try Date("2026-11-01T12:00:00Z", strategy: .iso8601)
        let first = newYork.gridTime(90, on: fall)
        let repeated = DateInterval(start: first, duration: 3600)
        #expect(newYork.label(repeated.end) == "01:30²")
        #expect(newYork.change(repeated) == "Clocks −1h")
        #expect(newYork.grid(repeated) == nil)
        #expect(newYork.clock.dayInterval(containing: fall).duration == 25 * 3600)
        #expect(newYork.clock.dayInterval(containing: spring).duration == 23 * 3600)
    }

    @Test func minuteAndSecondOffsetsSurviveMoves() throws {
        let start = try #require(DayAxis.parse("2026-10-03T08:03:12.654321+08:00"))
        let item = placement(1, start, 1)
        let moved = item.dragged(.move, seconds: 289)
        #expect(moved.duration == 60)
        #expect(DayAxis.instant(moved.start) == "2026-10-03T00:08:12.654321Z")
        #expect(item.dragged(.end, seconds: -300).duration == 60)
        #expect(item.dragged(.start, seconds: 300).duration == 60)
        #expect(item.dragged(.start, seconds: -300).end == item.interval.end)
        #expect(item.dragged(.end, seconds: 300).start == item.interval.start)
        let exact = try DayPlanning.timing(moved, editing: item, exact: true, axis: singapore)
        #expect(exact["start_at"] == DayAxis.instant(moved.start))
        #expect(exact["end_at"] == DayAxis.instant(moved.end))
        #expect(exact.object.count == 2)
        #expect(try DayPlanning.timing(item.interval, editing: item, exact: true, axis: singapore) == [:])
    }

    @Test func midnightIsAnExclusiveBoundary() throws {
        let start = try Date("2026-10-03T15:53:00Z", strategy: .iso8601)
        let item = placement(1, start, 7)
        #expect(singapore.grid(item.interval) == ["start_minute": 1433, "end_minute": 1440])
        let overnight = item.dragged(.move, seconds: 300)
        let exact = try DayPlanning.timing(overnight, editing: item, exact: false, axis: singapore)
        #expect(exact["start_at"] == DayAxis.instant(start.addingTimeInterval(300)))
        #expect(exact["end_at"] == DayAxis.instant(start.addingTimeInterval(720)))
        #expect(exact.object["date"] == nil)
        let row: JSON = ["id": 2, "start_at": exact["start_at"], "end_at": exact["end_at"]]
        let first = try #require(DayItem.planned(row, on: start, axis: singapore, grid: false))
        let next = try #require(DayItem.planned(row, on: overnight.end, axis: singapore, grid: false))
        #expect(first.id == next.id)
        #expect(first.interval == next.interval)
        #expect(first.interval.intersection(with: singapore.clock.dayInterval(containing: start))?.duration == 120)
        #expect(next.interval.intersection(with: singapore.clock.dayInterval(containing: overnight.end))?.duration == 300)
        #expect(throws: DayIssue.self) { try DayPlanning.timing(overnight, editing: nil, exact: false, axis: singapore) }
        #expect(throws: DayIssue.self) {
            try DayPlanning.timing(DateInterval(start: start, duration: 86_401), editing: item, exact: true, axis: singapore)
        }
    }

    @Test func nearestFreeSlotPrefersLaterOnTie() throws {
        let start = try Date("2026-10-03T00:00:00Z", strategy: .iso8601)
        let window = DateInterval(start: start, duration: 3 * 1800)
        let middle = DateInterval(start: start.addingTimeInterval(1800), duration: 1800)
        #expect(DayPlanning.slot(near: middle.start, in: window, occupied: [middle])?.start == middle.end)
        #expect(DayPlanning.slot(near: middle.start, in: window, occupied: [window]) == nil)
    }

    @Test func newPlansAvoidPartialMinutesAndUnrepresentableTimes() throws {
        let start = try Date("2026-10-03T00:00:00Z", strategy: .iso8601)
        let window = DateInterval(start: start, duration: 3600)
        let exact = DateInterval(start: start, duration: 90.5)
        let proposed = try #require(DayPlanning.slot(near: start, in: window, occupied: [exact], grid: singapore))
        #expect(proposed.start == start.addingTimeInterval(120))
        #expect(DayPlanning.slot(near: start, in: window, occupied: [exact])?.start == exact.end)
        let repeated = try Date("2026-11-01T06:30:00Z", strategy: .iso8601)
        let day = newYork.clock.dayInterval(containing: repeated)
        let valid = try #require(DayPlanning.slot(near: repeated, in: day, occupied: [], grid: newYork))
        #expect(newYork.label(valid.start) == "02:00")
        #expect(newYork.grid(valid) != nil)
    }

    @Test func atomicPlanValidatesAllDatesAndRollsBackTogether() throws {
        let first = try Date("2026-10-03T00:03:00Z", strategy: .iso8601)
        let second = first.addingTimeInterval(86_400)
        let a = placement(1, first)
        let b = placement(2, second, 1)
        let occupied = placement(3, first.addingTimeInterval(1799))
        #expect(throws: DayIssue.self) { try DayPlanning.session([a, b], existing: [occupied], axis: singapore) }
        #expect(throws: DayIssue.self) { try DayPlanning.session([a, occupied], existing: [], axis: singapore) }
        #expect(throws: DayIssue.self) { try DayPlanning.session([a, a], existing: [], axis: singapore) }
        let values = try DayPlanning.session([a, b], existing: [], axis: singapore)
        let snapshot: JSON = ["days": [["date": "2026-10-03"], ["date": "2026-10-04"]]]
        var journal = PlannerJournal()
        let command = DayPlanning.action("plan", values: values, axis: singapore)
        let operation = try journal.append(command)
        #expect(operation.created.count == 2)
        #expect(journal.operations.count == 1)
        #expect(command["timezone"] == "Asia/Singapore")
        #expect(values["placements"].array.last == [
            "task_id": 2, "date": "2026-10-04", "start_minute": 483, "end_minute": 484
        ])
        let projected = PlannerProjection(snapshot: snapshot, journal: journal)
        #expect(projected.days.map { $0["time_blocks"].array.count } == [1, 1])
        journal.reject(operation.id, reason: "Overlap")
        let rejected = PlannerProjection(snapshot: snapshot, journal: journal)
        #expect(rejected.days.allSatisfy { $0["time_blocks"].array.isEmpty })
    }

    @Test func expectedFieldsProtectNoteEditsAndDeletion() throws {
        let original: JSON = [
            "id": 9, "start_minute": 483, "end_minute": 484, "task_id": 2, "task_type_id": 1, "note": "Keep this"
        ]
        let date = try Date("2026-10-03T00:00:00Z", strategy: .iso8601)
        let item = try #require(DayItem.planned(original, on: date, axis: singapore, grid: true))
        var newer = original
        newer["note"] = "Changed"
        #expect(!item.matches(newer))
        let command = DayPlanning.action("block_edit", date: item.sourceDate, values: ["note": .null],
                                         item: item, axis: singapore)
        #expect(command["expected"]["note"] == "Keep this")
        #expect(command["expected"].object.count == 6)
        #expect(command["target"] == 9)
        #expect(command["values"].object["note"] == .null)
        #expect(command["values"].object["start_at"] == nil)
    }
}
