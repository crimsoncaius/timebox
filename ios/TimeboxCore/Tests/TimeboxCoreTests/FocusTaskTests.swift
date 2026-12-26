import Foundation
import Testing
@testable import TimeboxCore

struct FocusTaskTests {
    private let activity: JSON = ["id": 41, "task_id": 12, "start_at": "2026-12-24T23:50:00Z", "end_at": .null]
    private let ordinary: JSON = ["id": 12, "status": "in_progress", "completion_generation": 3]
    private let scheduled: JSON = ["id": 12, "status": "open", "recurring_template_id": 4, "recurrence_kind": "scheduled"]
    private let session: JSON = ["id": 12, "status": "open", "parent_id": 5, "recurring_template_id": 4,
                                 "recurrence_kind": "quota_session", "title": "Session 1"]

    private func projection(_ active: [JSON], dated: [JSON] = []) -> PlannerProjection {
        PlannerProjection(snapshot: ["tasks": ["items": .array(active)], "recurring": ["2026-12-24": .array(dated)]],
                          journal: PlannerJournal())
    }

    private func focus(_ row: JSON, _ planner: PlannerProjection) -> FocusTask? {
        FocusTask(timeline: TrackingTimeline(snapshot: ["records": [row]], pending: []), planner: planner)
    }

    @Test(arguments: [false, true])
    func resolvesScheduledOccurrencesAndSessionsByIDInEitherList(dated: Bool) throws {
        let tracker: JSON = ["id": 5, "recurrence_kind": "quota_parent", "status": "open",
                             "session_tasks": [session.merging(["id": 11]), session]]
        for (root, target) in [(scheduled, scheduled), (tracker, session)] {
            let planner = dated ? projection([], dated: [root]) : projection([root])
            let link = try #require(focus(activity, planner))
            #expect(link.task == target && link.canComplete)
            #expect(!planner.canQueueCompletion(link.task))
            #expect(focus(activity.merging(["task_id": 5]), planner) == nil)
        }
    }

    @Test func ordinaryCompletionRequiresTheSameOpenTaskAndRecording() throws {
        let planner = projection([ordinary])
        let linked = try #require(focus(activity, planner))
        #expect(planner.canQueueCompletion(linked.task))
        #expect(linked.matches(focus(activity, planner)))
        #expect(!linked.matches(focus(activity, projection([]))))
        let edits: [JSON] = [["id": 99], ["task_id": .null], ["task_id": 14], ["end_at": "2026-12-25T00:01:00Z"],
                             ["start_at": "2026-12-25T00:00:00Z"], ["task": ["id": 12, "deleted_at": "now"]],
                             ["task": ["id": 12, "status": "completed"]]]
        for edit in edits {
            #expect(!linked.matches(focus(activity.merging(edit), planner)))
        }
        let changes: [JSON] = [["deleted_at": "now"], ["archived_at": "now"], ["status": "completed"], ["title": "Changed"],
                               ["completion_generation": 4], ["parent_id": 3], ["recurrence_kind": "quota_parent"]]
        for change in changes {
            #expect(!linked.matches(focus(activity, projection([ordinary.merging(change)]))))
        }
    }

    @Test func queuedCheckKeepsTheTitleSeenAndARenameNeedsReview() throws {
        let child: JSON = ["id": 19, "title": "Check brief", "checked": false]
        let snapshot: JSON = ["tasks": ["items": [ordinary.merging(["subtasks": [child]])]]]
        var journal = PlannerJournal()
        func linked() throws -> FocusTask {
            try #require(focus(activity, PlannerProjection(snapshot: snapshot, journal: journal)))
        }
        let action = try FocusTask.check(child, latest: linked())
        #expect(action["expected"] == ["checked": false, "title": "Check brief"])
        let queued = try journal.append(action)
        #expect(try linked().task["subtasks"].array.first?["checked"] == true)
        // Restarting must not lose the title, or rewrite it after a local rename.
        journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
        _ = try journal.append(["kind": "edit", "target": 19, "values": ["title": "Send signed quote"]])
        #expect(journal.command(queued)["expected"]["title"] == "Check brief")
        #expect(throws: TrackingError.self) { try FocusTask.check(child, latest: linked()) }
        #expect(throws: TrackingError.self) { try FocusTask.check(child, latest: nil) }
        #expect(try !linked().hasRejectedCheck(in: journal.operations, resolving: journal.resolve))
        journal.reject(queued.id, reason: "Changed")
        #expect(try linked().hasRejectedCheck(in: journal.operations, resolving: journal.resolve))
        // Checks queued by an earlier build carry only the previous state.
        var older = PlannerJournal()
        let plain = try older.append(["kind": "check", "target": 19, "expected": ["checked": false], "values": ["checked": true]])
        older.reject(plain.id, reason: "Changed")
        #expect(try !linked().hasRejectedCheck(in: older.operations, resolving: older.resolve))
    }

    @Test func onlyTheOriginalPendingStartCanAcquireAServerID() throws {
        var journal = TrackingJournal(account: UUID(), origin: URL(string: "https://example.test")!)
        let start = try #require(TrackingTime.parse(activity["start_at"]))
        try journal.accept(["protocol": "activity-online-v1", "server_at": activity["start_at"],
                            "full_snapshot": true, "offline_ready": true, "cursor": 1, "records": []])
        let operation = try journal.append(.start, now: start, fields: ["task_id": 12])
        let planner = projection([ordinary])
        let local = try #require(FocusTask(timeline: journal.timeline, planner: planner))
        #expect(!local.matches(focus(activity, planner)))
        try journal.accept(["protocol": "activity-online-v1", "server_at": activity["start_at"],
                            "full_snapshot": true, "offline_ready": true, "cursor": 2, "records": [activity],
                            "provenance": ["41": .string(operation)],
                            "acknowledgement": ["operation_id": .string(operation), "outcome": "applied"]],
                           acknowledging: operation)
        #expect(local.matches(FocusTask(timeline: journal.timeline, planner: planner)))
    }
}
