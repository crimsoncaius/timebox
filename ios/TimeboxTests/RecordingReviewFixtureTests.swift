import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class RecordingFixtureCredentials: AccountCredentialStore {
    private var value: StoredAccount?
    func read() -> StoredAccount? { value }
    func write(_ value: StoredAccount?) { self.value = value }
}

@MainActor
struct RecordingReviewFixtureTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_ASSISTANT_FIXTURE"] == "1"),
          .timeLimit(.minutes(1)))
    func lostCorrectionReceiptReplaysOnceAndDayReflectsBothEventEdits() async throws {
        let deployment = AccountDeployment(port: 18376)
        let api = try TimeboxAPI(baseURL: deployment.origin)
        let marker = try await api.send(.init(.get, "ios-assistant-fixture"), as: JSON.self)
        try #require(marker == ["script": "create-task-v1"])
        func login() async throws -> AccountSession {
            let session = AccountSession(deployment: deployment, storage: RecordingFixtureCredentials())
            await session.restore()
            await session.signIn(.alice)
            try #require(session.active != nil)
            return session
        }
        let session = try await login()
        let account = try #require(session.active)
        let partition = UUID()
        defer {
            session.signOut()
            try? AccountStorage.erase(origin: account.origin, id: partition)
        }
        func open() async throws -> PlannerStore {
            let storage = try AccountStorage(origin: account.origin, id: partition)
            let planner = try PlannerStore(account: account, storage: storage)
            await planner.refresh()
            return planner
        }
        let planner = try await open()
        defer { planner.close() }
        let inbox = try await planner.request(.get, "change-history", query: [
            .init(name: "source", value: "assistant"), .init(name: "status", value: "needs_review")
        ])
        let reviews = try await planner.request(.get, "assistant/reviews")
        let start = try #require(reviews["items"].array.first { $0["receipt"]["action"] == "start" })
        let stop = try #require(reviews["items"].array.first { $0["receipt"]["action"] == "stop" })
        #expect(Set(inbox["items"].array.compactMap { $0["review_id"].int }) == [start.id, stop.id])
        try #require(start["correction_available"] == true && stop["correction_available"] == true)
        let original = start["record"]
        let began = try #require(TrackingTime.parse(original["start_at"]))
        let ended = try #require(TrackingTime.parse(original["end_at"]))
        let day = planner.clock.dateKey(for: began)
        let type = try await planner.request(.post, "task-types", body: ["name": "Fixture study"])
        let body: JSON = [
            "operation_id": .string(UUID().uuidString.lowercased()), "revision": start["revision"],
            "name": "Read design notes", "task_type_id": type["id"],
            "effective_at": TrackingTime.stamp(began.addingTimeInterval(300))
        ]
        // FastAPI commits the edit before the fixture replaces its first reply.
        do {
            try await planner.correctRecording(start.id, body: body)
            Issue.record("Expected the fixture to withhold the first correction receipt")
        } catch let error as HTTPFailure {
            try #require(error.status == 503)
        }
        #expect(try planner.pendingCorrection(start.id) == body)
        planner.close()

        let reopened = try await open()
        defer { reopened.close() }
        #expect(reopened.pendingCorrectionIDs == [start.id])
        let committed = try await reopened.request(.get, "assistant/reviews", query: [
            .init(name: "reviewed", value: "true"), .init(name: "before", value: String(start.id + 1))
        ])
        let saved = try #require(committed["items"].array.first { $0.id == start.id })
        #expect(saved["receipt"] == start["receipt"] && saved["changed_since_review"] == false)
        #expect(saved["record"]["end_at"] == original["end_at"] && saved["record"]["name"] == body["name"])
        try await reopened.correctRecording(start.id, body: ["name": "An unsent change"])
        #expect(try reopened.pendingCorrection(start.id) == nil)
        #expect(reopened.pendingCorrectionIDs.isEmpty)
        let replayed = try await reopened.request(.get, "assistant/reviews", query: [
            .init(name: "reviewed", value: "true")
        ])
        #expect(replayed["items"].array == [saved])

        // Both receipts refer to one interval. The stop editor must refresh its
        // revision after the start changed and must preserve the new category.
        var adjustment: JSON = [
            "operation_id": .string(UUID().uuidString.lowercased()), "revision": stop["revision"],
            "effective_at": TrackingTime.stamp(ended.addingTimeInterval(-300))
        ]
        do {
            try await reopened.correctRecording(stop.id, body: adjustment)
            Issue.record("Accepted a stale stop correction")
        } catch let error as HTTPFailure {
            try #require(error.status == 409)
        }
        #expect(try reopened.pendingCorrection(stop.id) == nil)
        let pending = try await reopened.request(.get, "assistant/reviews")
        let current = try #require(pending["items"].array.first { $0.id == stop.id })
        adjustment["revision"] = current["revision"]
        adjustment["operation_id"] = .string(UUID().uuidString.lowercased())
        try await reopened.correctRecording(stop.id, body: adjustment)

        let fresh = try await login()
        defer { fresh.signOut() }
        let reader = try #require(fresh.active)
        try #require(reader.id == account.id)
        func read(_ path: String) async throws -> JSON {
            let data = try await reader.data(.init(.get, path))
            return try JSONDecoder().decode(JSON.self, from: data)
        }
        let projection = try await read("days/\(day)")["actual_blocks"].array
        try #require(projection.count == 1)
        let actual = projection[0]["actual_block"]
        #expect(actual["name"] == body["name"] && actual["task_type_id"] == type["id"])
        #expect(TrackingTime.parse(actual["start_at"]) == TrackingTime.parse(body["effective_at"]))
        #expect(TrackingTime.parse(actual["end_at"]) == TrackingTime.parse(adjustment["effective_at"]))
        #expect(projection[0]["duration_minutes"] == 20)
        let remaining = try await read("assistant/reviews")
        #expect(remaining["unchecked_count"] == 0)
        let changes = try await read("change-history")["items"].array
        let corrections = changes.filter { $0["source"] == "manual" && $0["summary"] == "Corrected a tracking entry" }
        #expect(corrections.count == 2)
        let recordings = changes.filter { $0["source"] == "assistant" && $0["needs_review"] == false }
        #expect(Set(recordings.compactMap { $0["review_id"].int }) == [start.id, stop.id])
    }
}
