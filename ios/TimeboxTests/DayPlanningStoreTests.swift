import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
struct DayPlanningStoreTests {
    private var snapshot: JSON {
        let overnight: JSON = [
            "id": 5, "lane": "planned", "name": "Trip",
            "start_at": "2026-12-21T15:41:00Z", "end_at": "2026-12-21T16:16:00Z"
        ]
        return [
            "writes_enabled": true, "revision": 8, "online_blocks": [5],
            "tasks": ["timezone": "Asia/Singapore", "items": [
                ["id": 1, "title": "Active", "status": "in_progress"],
                ["id": 2, "title": "To Do", "status": "open"],
                ["id": 3, "title": "Blocked", "is_blocked": true, "status": "in_progress"]
            ]],
            "recurring": ["2026-12-21": [], "2026-12-22": [
                ["id": 4, "title": "Dated", "status": "open", "recurrence_kind": "scheduled",
                 "recurring_template_id": 1, "ready_to_plan": true]
            ]],
            "days": [
                ["date": "2026-12-21", "time_blocks": [
                    ["id": 6, "lane": "planned", "name": "Meet", "task_id": 1,
                     "start_minute": 540, "end_minute": 590], overnight
                ]],
                ["date": "2026-12-22", "time_blocks": [overnight]]
            ]
        ]
    }

    @Test func syncedDaysAreVisibleBeforeAnyNavigationRequest() async throws {
        try await exercise { model in
            let today = try #require(model.axis.calendarDate("2026-12-21"))
            let tomorrow = model.axis.shift(today, by: 1)
            for date in [today, tomorrow, today] {
                #expect(model.loaded(date))
                #expect(model.items(date, now: today).contains { $0.record.id == 5 })
            }
            #expect(!model.loaded(model.axis.shift(today, by: 2)))
        }
    }

    @Test func linkedCompletionUsesThePlannerJournalAndCanBeUndone() async throws {
        try await exercise { model in
            let date = try #require(model.axis.calendarDate("2026-12-21"))
            let plan = try #require(model.items(date, now: date).first { $0.record.id == 6 })
            let active = try #require(model.linkedTask(plan))
            #expect(active["status"] == "in_progress")
            var stale = active
            stale["status"] = "completed"
            await #expect(throws: DayIssue.self) { try await model.transition(stale, on: plan) }
            #expect(model.planner.operations.isEmpty)
            try await model.transition(active, on: plan)
            #expect(model.linkedTask(plan)?["status"] == "completed")
            #expect(model.completion != nil)
            #expect(model.planner.operations.first?.action["kind"] == "complete")
            await model.undoCompletion()
            #expect(model.completion == nil)
            #expect(model.linkedTask(plan)?["status"] == "in_progress")
            #expect(model.planner.operations.last?.action["kind"] == "undo")
        }
    }

    private func exercise(_ check: (DayModel) async throws -> Void) async throws {
        let session = await syntheticAccountSession()
        let account = try #require(session.active)
        let id = UUID()
        defer { try? AccountStorage.erase(origin: account.origin, id: id) }
        let storage = try AccountStorage(origin: account.origin, id: id)
        try storage.write(JSONEncoder().encode(snapshot), for: "planner")
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        defer { planner.close(); tracking.close() }
        try await check(DayModel(planner: planner, tracking: tracking))
        withExtendedLifetime(session) {}
    }

    @Test func oneOvernightCardAndOneOperationForBothDates() async throws {
        try await exercise { model in
            let first = try #require(model.axis.calendarDate("2026-12-21"))
            let second = model.axis.shift(first, by: 1)
            let visible = model.items(first, now: first)
            #expect(visible.filter { $0.record.id == 5 }.count == 1)
            #expect(model.available(first, search: "").map(\.id) == [1])
            #expect(model.available(first, search: "To Do").map(\.id) == [2])
            #expect(model.available(second, search: "").map(\.id) == [1, 4])
            model.begin()
            let active = try #require(model.available(first).first)
            let blocked = DateInterval(start: first.addingTimeInterval(540 * 60), duration: 60)
            #expect(throws: DayIssue.self) { try model.place(active, blocked) }
            #expect(model.drafts.isEmpty)
            try model.place(active, DateInterval(start: first.addingTimeInterval(483 * 60), duration: 60))
            let dated = try #require(model.available(second).first { $0.id == 4 })
            try model.place(dated, DateInterval(start: second.addingTimeInterval(600 * 60), duration: 1800))
            #expect(model.planner.operations.isEmpty)
            try await model.commit()
            #expect(!model.planning)
            #expect(model.planner.operations.count == 1)
            let action = try #require(model.planner.operations.first?.action)
            #expect(action["kind"] == "plan")
            #expect(action["values"]["placements"].array.map { $0["date"] } == ["2026-12-21", "2026-12-22"])
        }
    }

    @Test func questionChangesDoNotWriteAndSubmitExactlyOnce() async throws {
        try await exercise { model in
            let assistant = DayAssistant(planner: model.planner)
            let id = UUID().uuidString
            let range: JSON = ["name": "Gym", "date": "2026-12-21", "start_minute": 530, "end_minute": 600]
            let question: JSON = ["ask_user": ["kind": "time_range", "draft": range]]
            var replies: [JSON] = []
            assistant.onReply = { _, selection in replies.append(selection) }
            assistant.receive(kind: "text_delta", data: question, runID: id)
            #expect(!assistant.canReply)
            assistant.receive(kind: "completed", data: [:], runID: id)
            #expect(assistant.conflict?.record.id == 6)
            assistant.schedule()
            #expect(replies.isEmpty)
            let next = try #require(assistant.alternative)
            #expect(next.start == 590)
            assistant.change(next)
            assistant.schedule()
            assistant.schedule()
            #expect(replies == [next.payload])
            #expect(model.planner.operations.isEmpty)
            let second = UUID().uuidString
            assistant.receive(kind: "text_delta", data: question, runID: second)
            assistant.receive(kind: "answer_reset", data: [:], runID: id)
            #expect(assistant.range != nil)
            assistant.receive(kind: "answer_reset", data: [:], runID: second)
            #expect(assistant.range == nil)
            #expect(model.planner.operations.isEmpty)
        }
    }
}
