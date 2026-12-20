import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class AssistantFixtureCredentials: AccountCredentialStore {
    private var value: StoredAccount?
    func read() -> StoredAccount? { value }
    func write(_ value: StoredAccount?) { self.value = value }
}

/// Requires a fresh ios/Testing/assistant_fixture.py. Check its marker before
/// signing in so a regular Dev service can never receive a model request.
@MainActor
struct AssistantFixtureTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_ASSISTANT_FIXTURE"] == "1"),
          .timeLimit(.minutes(1)))
    func confirmTwiceAndReloadFromFastAPI() async throws {
        let deployment = AccountDeployment(port: 18376)
        let api = try TimeboxAPI(baseURL: deployment.origin)
        let marker = try await api.send(.init(.get, "ios-assistant-fixture"), as: JSON.self)
        try #require(marker == ["script": "create-task-v1"])
        let session = AccountSession(deployment: deployment, storage: AssistantFixtureCredentials())
        await session.restore()
        await session.signIn(.new)
        let account = try #require(session.active)
        let partition = UUID()
        defer {
            try? AccountStorage.erase(origin: account.origin, id: partition)
            session.signOut()
        }
        let storage = try AccountStorage(origin: account.origin, id: partition)
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        defer { planner.close() }
        await planner.refresh()
        await tracking.refresh()
        try #require(planner.writesEnabled && tracking.ready)
        try #require(planner.tasks.isEmpty, "Restart the disposable fixture before each run.")

        let assistant = AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner))
        assistant.send("Create a Task called Pack the iPhone fixture")
        let deadline = ContinuousClock.now.advanced(by: .seconds(30))
        while assistant.sending && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(25)) }
        try #require(!assistant.sending && assistant.issue == nil)
        let exchange = try #require(assistant.exchanges.last)
        try #require(exchange.status == "completed")
        let review = try #require(exchange.reviews.first)
        let operation = try #require(review.operation)
        let before = try await planner.request(.get, "tasks")
        try #require(before["items"].array.isEmpty)
        func classifications() async throws -> Int? {
            try await api.send(.init(.get, "ios-assistant-fixture/inference"), as: JSON.self)["calls"].int
        }
        #expect(try await classifications() == 0)

        await assistant.decisions.perform("confirm", review, historical: false)
        try #require(assistant.decisions.issue == nil && !assistant.decisions.pending)
        let saved = try #require(assistant.decisions.results[review.id])
        try #require(saved["status"] == "applied")
        let taskID = try #require(saved["receipt"]["created"]["pack"].int)
        #expect(planner.tasks.map(\.id) == [taskID])
        let submission = try #require(saved["submission"]["submission_id"].string)
        let duplicate = try await planner.request(.post, "assistant/task-proposals/\(review.id)/confirm", body: [
            "revision": 1, "operation_id": .string(operation), "submission_id": .string(submission)
        ])
        #expect(duplicate["receipt"] == saved["receipt"])
        #expect(duplicate["submission"]["submission_id"] == .string(submission))

        // A new login and fresh responses rule out relying on a local projection.
        let reader = AccountSession(deployment: deployment, storage: AssistantFixtureCredentials())
        await reader.restore()
        await reader.signIn(.new)
        defer { reader.signOut() }
        let other = try #require(reader.active)
        try #require(other.id == account.id)
        func readTasks() async throws -> [JSON] {
            let data = try await other.data(.init(.get, "tasks"))
            return try JSONDecoder().decode(JSON.self, from: data)["items"].array
        }
        var items = try await readTasks()
        let limit = ContinuousClock.now.advanced(by: .seconds(6))
        while items.first?["task_type_id"].int == nil && ContinuousClock.now < limit {
            try await Task.sleep(for: .milliseconds(75))
            items = try await readTasks()
        }
        #expect(items.map(\.id) == [taskID])
        #expect(items.first?["title"] == "Pack the iPhone fixture")
        let type = try #require(items.first?["task_type_id"].int)
        let types = try await planner.request(.get, "task-types")
        #expect(types.array.first { $0.id == type }?["name"] == "preparation")
        #expect(try await classifications() == 1)
        let history = try await other.data(.init(.get, "change-history", query: [
            .init(name: "task_id", value: String(taskID)), .init(name: "source", value: "assistant")
        ]))
        let changes = try JSONDecoder().decode(JSON.self, from: history)["items"].array
        #expect(changes.count == 1)
        #expect(changes.first?["source"] == "assistant")

        await assistant.loadHistory()
        #expect(assistant.history.contains { $0["conversation_id"].string == exchange.owner })
        await assistant.open(exchange.owner)
        try #require(assistant.issue == nil)
        let restored = try #require(assistant.exchanges.last)
        #expect(restored.historical && restored.id == exchange.id)
        let receipt = try #require(restored.reviews.first)
        #expect(receipt.operation == operation)
        #expect(receipt.result["receipt"] == saved["receipt"])

        await tracking.refresh()
        try await checkTracking(assistant, type: type, reader: other, partition: partition)
    }

    private func checkTracking(_ assistant: AssistantSession, type: Int, reader: ActiveAccount,
                               partition: UUID) async throws {
        let tracking = assistant.tracking
        func activity() async throws -> JSON {
            try JSONDecoder().decode(JSON.self, from: await reader.data(.init(.get, "activity")))
        }
        let initial = try await activity()
        try #require(initial["current"].isNull)
        assistant.send("Start packing a case")
        let limit = ContinuousClock.now.advanced(by: .seconds(10))
        while assistant.sending && ContinuousClock.now < limit { try await Task.sleep(for: .milliseconds(25)) }
        try #require(!assistant.sending && assistant.issue == nil)
        let proposal = try #require(assistant.exchanges.last?.tracking)
        let preview = try tracking.preview(proposal, choice: nil)
        #expect(preview.steps.first?.fields["task_type_id"].int == type)
        #expect(try await activity()["cursor"] == initial["cursor"])
        // A planner edit arrives while the review is open. The activity must
        // follow the planner flush and go through the durable journal.
        try assistant.planner.submit(["kind": "project_create", "values": ["name": "Packing list"]])
        try await tracking.confirm(proposal, choice: nil, expected: preview)
        #expect(!assistant.planner.hasPendingChanges)
        let commands = try #require(tracking.decision(preview.proposalID))
        try #require(commands.count == 1 && tracking.hasPendingChanges)
        let committed = try await activity()
        #expect(committed["current"]["name"] == "Pack a case")
        #expect(committed["current"]["task_type_id"].int == type)
        #expect(committed["records"].array.count == 1)
        assistant.planner.close()
        let storage = try AccountStorage(origin: reader.origin, id: partition)
        let resumed = TrackingStore(account: reader, storage: storage)
        defer { resumed.close(); storage.close() }
        try #require(resumed.hasPendingChanges && resumed.decision(preview.proposalID) == commands)
        try await resumed.flush()
        #expect(resumed.snapshot["operation_outcomes"][commands[0]]["outcome"] == "applied")
        do {
            try await resumed.confirm(proposal, choice: nil, expected: preview)
            Issue.record("Accepted a duplicate tracking decision")
        } catch is TrackingError {}
        let after = try await activity()
        #expect(after["cursor"] == committed["cursor"])
        #expect(after["records"] == committed["records"])
    }
}
