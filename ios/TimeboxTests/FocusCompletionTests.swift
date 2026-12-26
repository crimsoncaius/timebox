import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

private final class FocusFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    enum Kind: Sendable { case ordinary, scheduled, session }

    struct Server: Sendable {
        var kind: Kind = .scheduled
        var recording = 41
        var revision = 1
        var generation = 0
        var failure: Int?
        var offline = false
        var reopens = false
        var writes: [String] = []

        private var task: JSON {
            var row: JSON = ["id": 12, "title": "Sort orders", "status": revision == 2 ? "completed" : "open",
                             "completion_generation": .int(generation)]
            if kind != .ordinary { row["recurring_template_id"] = 8 }
            if kind == .scheduled { row["recurrence_kind"] = "scheduled" }
            if kind == .session {
                row = row.merging(["parent_id": 9, "recurrence_kind": "quota_session", "title": "Session 1"])
            }
            return row
        }

        mutating func respond(to path: String, body: JSON) -> (JSON, Int) {
            switch path {
            case "/activity":
                let row: JSON = ["id": .int(recording), "task_id": 12, "planned_block_id": 18,
                                 "task": task.fields(["id", "title", "status"]), "start_at": "2026-12-24T00:00:00Z",
                                 "end_at": revision == 1 ? .null : "2026-12-24T00:20:00Z"]
                return (["protocol": "activity-online-v1", "cursor": .int(revision), "server_at": "2026-12-24T00:20:00Z",
                         "offline_ready": true, "full_snapshot": true, "records": [row],
                         "current": revision == 1 ? row : .null], 200)
            case "/sync/battle-plan/snapshot":
                let tracker: JSON = ["id": 9, "status": "open", "recurrence_kind": "quota_parent",
                                     "quota_completed": revision == 2 ? 1 : 0, "expected_sessions": 2, "session_tasks": [task]]
                return (["revision": .int(revision), "writes_enabled": true, "receipts": [],
                         "tasks": ["items": [kind == .session ? tracker : task]]], 200)
            default:
                writes.append(path)
                if let failure { return (["detail": "Could not save this change."], failure) }
                if path == "/tasks/12/complete", revision == 1 {
                    revision = 2
                    return (["task": task, "undo_token": "saved-token"], 200)
                }
                if path == "/tasks/12/undo-completion", revision == 2, body == ["undo_token": "saved-token"] {
                    revision = 3
                    return (task, 200)
                }
                if path == "/tasks/12/reopen", reopens, revision == 2 {
                    revision = 3
                    return (task, 200)
                }
                return ([:], 422)
            }
        }
    }

    static let server = Mutex(Server())

    override func receive(_ url: URL, body: JSON) {
        if Self.server.withLock({ $0.offline }) {
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
            return
        }
        let (response, status) = Self.server.withLock { $0.respond(to: url.path, body: body) }
        respond(response, status)
    }
}

@MainActor @Suite(.serialized)
struct FocusCompletionTests {
    private func run(_ kind: FocusFixture.Kind = .scheduled,
                     _ check: (PlannerStore, TrackingStore, FocusTask) async throws -> Void) async throws {
        FocusFixture.server.withLock { $0 = .init(kind: kind) }
        let session = await syntheticAccountSession(protocolClass: FocusFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let planner = try PlannerStore(account: account, storage: storage)
        let store = TrackingStore(account: account, storage: storage)
        planner.tracking = store
        store.planner = planner
        defer {
            planner.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        await planner.refresh()
        await store.refresh()
        store.configureFocus(active: true)
        let linked = try #require(store.focusTask)
        try await check(planner, store, linked)
    }

    @Test(arguments: [FocusFixture.Kind.scheduled, .session])
    private func completionAndUndoRefreshBothStores(_ kind: FocusFixture.Kind) async throws {
        try await run(kind) { planner, store, linked in
            #expect(linked.task.id == 12 && linked.canComplete)
            try await store.completeFocusTask(linked)
            let undo = try #require(store.taskUndo)
            #expect(undo == .online(12, "saved-token"))
            #expect(!store.focused && store.current == nil && planner.operations.isEmpty)
            #expect(planner.projection.linkedTask(12)?["status"] == "completed")
            if kind == .session { #expect(planner.tasks.first?["quota_completed"] == 1) }
            let ended = try #require(store.records.first?["end_at"].string)

            await store.undoTaskCompletion(.online(12, "old-token"))
            #expect(store.taskUndo == undo)
            await store.undoTaskCompletion(undo)
            #expect(store.taskUndo == nil && store.taskProblem == nil)
            #expect(planner.projection.linkedTask(12)?["status"] == "open")
            if kind == .session { #expect(planner.tasks.first?["quota_completed"] == 0) }
            #expect(store.current == nil && store.records.first?["end_at"].string == ended)
            #expect(store.snapshot["cursor"] == 3 && planner.operations.isEmpty)
            #expect(FocusFixture.server.withLock { $0.writes } == ["/tasks/12/complete", "/tasks/12/undo-completion"])
        }
    }

    @Test func aReopenedOccurrenceRequiresReviewEvenWhenItsIDAndStatusMatch() async throws {
        try await run { planner, store, linked in
            FocusFixture.server.withLock { $0.generation += 1 }
            await #expect(throws: TrackingError.self) { try await store.completeFocusTask(linked) }
            #expect(FocusFixture.server.withLock { $0.writes.isEmpty })
            #expect(store.focused && store.taskUndo == nil && planner.operations.isEmpty)
            #expect(store.focusTask?.task["completion_generation"] == 1)
        }
    }

    @Test func replacedRecordingAndRefusedCompletionNeverPublishSuccess() async throws {
        try await run { planner, store, linked in
            FocusFixture.server.withLock { $0.recording = 42 }
            await #expect(throws: TrackingError.self) { try await store.completeFocusTask(linked) }
            #expect(FocusFixture.server.withLock { $0.writes.isEmpty })
            let latest = try #require(store.focusTask)
            FocusFixture.server.withLock { $0.failure = 422 }
            await #expect(throws: HTTPFailure.self) { try await store.completeFocusTask(latest) }
            #expect(store.taskUndo == nil && !store.changingTask && store.focused)
            #expect(store.current?.id == 42 && planner.operations.isEmpty)
            #expect(FocusFixture.server.withLock { $0.writes } == ["/tasks/12/complete"])
        }
    }

    @Test func failedUndoCanRetryUntilTheServerRejectsItsToken() async throws {
        try await run(.session) { planner, store, linked in
            try await store.completeFocusTask(linked)
            let undo = try #require(store.taskUndo)
            FocusFixture.server.withLock { $0.failure = 503 }
            await store.undoTaskCompletion(undo)
            #expect(store.taskUndo == undo && store.taskProblem != nil)
            FocusFixture.server.withLock { $0.failure = 409 }
            await store.undoTaskCompletion(undo)
            #expect(store.taskUndo == nil && store.taskProblem != nil)
            #expect(store.current == nil && planner.operations.isEmpty)
        }
    }

    @Test func offlineSessionWaitsForAnExplicitRetryWithoutQueuingCompletion() async throws {
        try await run(.session) { planner, store, linked in
            FocusFixture.server.withLock { $0.offline = true }
            await #expect(throws: TrackingError.self) { try await store.completeFocusTask(linked) }
            #expect(store.focused && store.taskUndo == nil && planner.operations.isEmpty)
            FocusFixture.server.withLock { $0.offline = false }
            await store.refresh()
            #expect(FocusFixture.server.withLock { $0.writes.isEmpty })
            try await store.completeFocusTask(linked)
            #expect(store.current == nil && store.taskUndo == .online(12, "saved-token"))
        }
    }

    @Test func ordinaryCompletionAndUndoKeepTheirOfflineQueueAndRecordingIdentity() async throws {
        try await run(.ordinary) { planner, store, linked in
            FocusFixture.server.withLock { $0.offline = true }
            try await store.completeFocusTask(linked)
            let operation = try #require(planner.operations.first)
            #expect(operation.action["kind"] == "complete")
            #expect(operation.action["values"]["running_id"] == 41 && operation.action["values"]["keep_id"] == 18)
            #expect(store.taskUndo == .queued(operation.id))
            await store.undoTaskCompletion(.queued(operation.id))
            await planner.refresh()
            #expect(store.taskUndo == nil && planner.tasks.first?["status"] == "open")
            #expect(planner.operations.map { $0.action["kind"] } == ["complete", "undo"])
            #expect(planner.operations.last?.action["values"]["operation"].string == operation.id)
        }
    }

    @Test func reopeningAnywhereRetiresTheCompletionUndoAndKeepsTheNextEdit() async throws {
        try await run(.ordinary) { planner, store, linked in
            FocusFixture.server.withLock { $0.offline = true }
            try await store.completeFocusTask(linked)
            let undo = try #require(store.availableTaskUndo)
            #expect(planner.canUndo(undo))
            // Tasks reopens it. Focus feedback and Day use the same check.
            try planner.reopen(try #require(planner.tasks.first))
            #expect(!planner.canUndo(undo) && store.availableTaskUndo == nil)
            await #expect(throws: PlannerFailure.self) { try await planner.undoCompletion(undo) }
            try planner.edit(try #require(planner.tasks.first), changes: ["title": "Sort orders by noon"])
            #expect(planner.operations.map { $0.action["kind"] } == ["complete", "reopen", "edit"])
            #expect(planner.operations.allSatisfy { $0.title == "Sort orders" })
            // A newer completion of the same Task offers its own Undo only.
            let again = PlannerStore.Completion.queued(try planner.complete(try #require(planner.tasks.first)))
            #expect(planner.canUndo(again) && !planner.canUndo(undo))
        }
    }

    @Test func reopeningAnOccurrenceOnlineRetiresItsUndo() async throws {
        try await run(.scheduled) { planner, store, linked in
            try await store.completeFocusTask(linked)
            let undo = try #require(store.availableTaskUndo)
            _ = try? await planner.request(.post, "tasks/12/reopen")
            #expect(planner.canUndo(undo)) // The fixture refused that reopen.
            FocusFixture.server.withLock { $0.reopens = true }
            try await planner.reopenLinkedTask(try #require(planner.projection.linkedTask(12)))
            #expect(!planner.canUndo(undo) && store.availableTaskUndo == nil)
        }
    }

    @Test func rejectedOrdinaryCompletionLosesItsUndoEvenAfterDiscard() async throws {
        try await run(.ordinary) { planner, store, linked in
            FocusFixture.server.withLock { $0.failure = 409 }
            try await store.completeFocusTask(linked)
            let undo = try #require(store.taskUndo)
            await planner.refresh()
            let rejected = try #require(planner.operations.first)
            #expect(rejected.rejection != nil && store.taskUndo == nil && store.taskProblem != nil)
            try planner.discard(rejected)
            await store.undoTaskCompletion(undo)
            #expect(store.taskUndo == nil && planner.operations.isEmpty && store.focused)
        }
    }
}
