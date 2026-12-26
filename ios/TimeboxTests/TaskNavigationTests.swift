import Foundation
import Testing
import TimeboxCore
@testable import Timebox

struct TaskNavigationTests {
    @Test func deadlineRecoveryReadsOlderDraftsAndRetainsAnUnresolvedClockTime() throws {
        let zone = ReportingClock(timeZone: try #require(TimeZone(identifier: "America/New_York")))
        let stored = Data(#"{"original":{},"fields":{},"subtasks":"","due":0,"dateOnly":"2027-03-14","timed":false}"#.utf8)
        let legacy = try JSONDecoder().decode(NewTaskDraft.self, from: stored)
        var deadline = try #require(legacy.restoredDeadline(in: zone))
        #expect(deadline.day.key == "2027-03-14")
        #expect(deadline.mode == .date)
        deadline.mode = .timed
        deadline.minute = 135
        let edited = NewTaskDraft(original: [:], fields: [:], subtasks: "", typePath: nil, deadline: deadline)
        let reopened = try JSONDecoder().decode(NewTaskDraft.self, from: JSONEncoder().encode(edited))
        let restored = try #require(reopened.restoredDeadline(in: zone))
        #expect(restored == deadline)
        #expect(restored.changes(from: [:], in: zone) == nil)
    }

    @Test func plannedDatesUseReportingTodayAndNearestFutureThenMostRecentPast() throws {
        // Still Saturday in UTC, already Sunday in Singapore.
        let now = try Date("2026-12-19T17:29:00Z", strategy: .iso8601)
        let clock = ReportingClock(timeZone: try #require(TimeZone(identifier: "Asia/Singapore")), now: { now })
        let task: JSON = ["planned_dates": [
            "2026-12-18", "2027-01-01", "2026-12-19", "2026-12-21", "2026-12-20", "2026-12-19",
            "2026-12-22", "2026-11-31", "invalid", .null
        ]]
        let ordered = TaskDetail.orderedDates(task, clock: clock)
        #expect(ordered.map(clock.dateKey) == [
            "2026-12-20", "2026-12-21", "2026-12-22", "2027-01-01", "2026-12-19", "2026-12-18"
        ])
        #expect(TaskDetail.orderedDates([:], clock: clock).isEmpty)
    }

    @Test func trackingOpensForSavedTasksAndSessionsOnly() {
        let open: JSON = ["id": 7, "status": "open"]
        let child = open.merging(["parent_id": 3])
        #expect(TaskDetail.canTrack(open))
        #expect(TaskDetail.canTrack(child.merging(["recurrence_kind": "quota_session", "status": "in_progress"])))
        #expect(!TaskDetail.canTrack(child))
        #expect(!TaskDetail.canTrack(open.merging(["recurrence_kind": "quota_parent"])))
        #expect(!TaskDetail.canTrack(open.merging(["status": "completed"])))
        #expect(!TaskDetail.canTrack(open.merging(["deleted_at": "2026-11-01"])))
        #expect(!TaskDetail.canTrack(open.merging(["archived_at": "2026-11-01"])))
        #expect(!TaskDetail.canTrack(open.merging(["id": -1])))
    }

    @Test func quotaTrackerEditsLeaveSessionDerivedStatusAndOwnershipUntouched() throws {
        let original: JSON = ["recurrence_kind": "quota_parent", "title": "Run", "status": "open",
                              "importance": "high", "deadline_date": "2026-12-25", "reminder_at": "future"]
        let draft: JSON = ["title": "Run", "status": "in_progress", "importance": .null,
                           "project_id": 3, "reminder_at": .null, "ready_to_plan": true,
                           "deadline_date": "2026-12-24", "urgency": "high"]
        let patch = try TaskDetail.occurrencePatch(original, draft: draft, current: original)
        #expect(patch == ["importance": .null, "urgency": "high", "deadline_date": "2026-12-24"])
    }

    @Test func sessionEditsCheckRelatedFieldsAndKeepUnrelatedRemoteChanges() throws {
        let original: JSON = ["recurrence_kind": "quota_session", "title": "Session 2", "status": "open",
                              "urgency": "high", "deadline_date": .null, "deadline_at": .null]
        let draft: JSON = ["status": "in_progress", "deadline_date": "2026-12-28", "urgency": "high"]
        let current = original.merging(["urgency": "medium"])
        let patch = try TaskDetail.occurrencePatch(original, draft: draft, current: current)
        #expect(patch == ["status": "in_progress", "deadline_date": "2026-12-28"])
        for changed in [current.merging(["deadline_at": "2026-12-24T09:30:00Z"]), current.merging(["status": "completed"])] {
            #expect(throws: DayIssue.self) {
                try TaskDetail.occurrencePatch(original, draft: draft, current: changed)
            }
        }
    }
}
