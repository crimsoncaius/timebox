import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class ExternalFixtureCredentials: AccountCredentialStore {
    private var value: StoredAccount?
    func read() -> StoredAccount? { value }
    func write(_ value: StoredAccount?) { self.value = value }
}

/// The disposable server holds the connector tokens. The phone can inspect
/// the HTTP outcomes of the two clients while changing access in Settings.
@MainActor @Suite(.serialized, .enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_ASSISTANT_FIXTURE"] == "1"))
struct ExternalAssistantFixtureTests {
    private func login() async throws -> AccountSession {
        let port = ProcessInfo.processInfo.environment["TIMEBOX_ASSISTANT_PORT"].flatMap(UInt16.init) ?? 18376
        let deployment = AccountDeployment(port: port)
        let api = try TimeboxAPI(baseURL: deployment.origin)
        let marker = try await api.send(.init(.get, "ios-assistant-fixture"), as: JSON.self)
        try #require(marker == ["script": "create-task-v1"])
        let session = AccountSession(deployment: deployment, storage: ExternalFixtureCredentials())
        await session.restore()
        await session.signIn(.bob)
        try #require(session.active != nil)
        return session
    }

    private func group(_ account: ActiveAccount) async throws -> AssistantGroup {
        let groups = try await account.assistants()
        try #require(groups.count == 1)
        return try #require(groups.first)
    }

    private func probe(_ account: ActiveAccount, _ step: String) async throws -> JSON {
        let bytes = try await account.data(.init(.post, "ios-assistant-fixture/connector/\(step)"))
        return try JSONDecoder().decode(JSON.self, from: bytes)
    }

    @Test func pauseResumeReviewAndRevoke() async throws {
        let session = try await login()
        defer { if session.active != nil { session.signOut() } }
        let account = try #require(session.active)
        try #require(try await probe(account, "connect") == ["connected": true])
        let original = try await group(account)
        try #require(original.client == "Example" && original.grants.count == 2)
        let writer = try #require(original.grants.first { $0.writes })
        let reader = try #require(original.grants.first { !$0.writes })
        #expect(original.canAdjust && original.writes)

        try await session.apply(.access(original, false), to: account, hasPendingChanges: true)
        let paused = try await group(account)
        #expect(paused.id == original.id)
        #expect(paused.canAdjust && !paused.writes)
        #expect(paused.grants.filter { $0.write_paused == true }.map(\.id) == [writer.id])
        #expect(paused.grants.first { $0.id == reader.id }?.permissions == ["read"])

        #expect(try await probe(account, "access") == ["reader": 200, "writer": 200])
        #expect(try await probe(account, "write") == ["reader": 403, "writer": 403])
        try await session.apply(.access(paused, true), to: account, hasPendingChanges: true)
        session.signOut()
        let reopened = try await login()
        defer { reopened.signOut() }
        let returning = try #require(reopened.active)
        let resumed = try await group(returning)
        #expect(resumed.id == original.id)
        #expect(resumed.grants.filter(\.writes).map(\.id) == [writer.id])
        #expect(resumed.grants.first { $0.id == reader.id }?.permissions == ["read"])
        let created = try await probe(returning, "write")
        try #require(created["reader"] == 403 && created["writer"] == 201)
        let id = try #require(created["task_id"].int)
        try await checkTaskHistory(returning, id: id)
        let day = try #require(try await probe(returning, "blocks")["date"].string)
        try await checkBlocks(returning, day: day)
        try await reopened.apply(.revoke(writer), to: returning, hasPendingChanges: false)
        let remaining = try await group(returning)
        #expect(remaining.grants.map(\.id) == [reader.id])
        #expect(!remaining.canAdjust && !remaining.writes)
        #expect(try await probe(returning, "access") == ["reader": 200, "writer": 401])
        // Another client connects while the phone is showing the Disconnect prompt.
        try #require(try await probe(returning, "reconnect") == ["connected": true])
        try await reopened.apply(.disconnect(remaining), to: returning, hasPendingChanges: false)
        let replacement = try await group(returning)
        #expect(replacement.grants.count == 1 && replacement.grants.first?.id != reader.id)
        #expect(try await probe(returning, "access") == ["reader": 401, "writer": 401, "new": 200])
        try await reopened.apply(.disconnect(replacement), to: returning, hasPendingChanges: false)
        let final = try await returning.assistants()
        #expect(final.isEmpty)
        #expect(try await probe(returning, "access") == ["reader": 401, "writer": 401, "new": 401])
    }

    private func checkTaskHistory(_ account: ActiveAccount, id: Int) async throws {
        let query = [URLQueryItem(name: "source", value: "mcp"), .init(name: "task_id", value: String(id))]
        func items() async throws -> [JSON] {
            let bytes = try await account.data(.init(.get, "change-history", query: query))
            return try JSONDecoder().decode(JSON.self, from: bytes)["items"].array
        }
        let pending = try await items()
        try #require(pending.count == 1 && pending[0]["needs_review"] == true)
        let entry = pending[0]
        #expect(entry["summary"].string?.contains("Read the proofs") == true)
        _ = try await account.data(.init(.post, "change-history/\(entry.id)/acknowledge"))
        let reviewed = try await items()
        #expect(reviewed.map(\.id) == [entry.id])
        #expect(reviewed.first?["needs_review"] == false)
    }

    private func checkBlocks(_ account: ActiveAccount, day: String) async throws {
        let partition = UUID()
        defer { try? AccountStorage.erase(origin: account.origin, id: partition) }
        let storage = try AccountStorage(origin: account.origin, id: partition)
        let planner = try PlannerStore(account: account, storage: storage)
        defer { planner.close() }

        let saved = try await planner.request(.get, "days/\(day)")
        let blocks = saved["time_blocks"].array.filter { $0["lane"] == "planned" }
        #expect(blocks.compactMap { $0["name"].string }.sorted() == ["Plan", "Read", "Write"])
        func inbox() async throws -> [HistoryGroup] {
            let page = try await planner.request(.get, "change-history", query: [
                .init(name: "needs_review", value: "true")
            ])
            return HistoryGroup.group(page["items"].array)
        }
        let groups = try await inbox()
        try #require(groups.count == 1)
        let group = try #require(groups.first)
        try #require(group.blocks.map(\.name) == ["Read", "Plan", "Write"])
        try #require(group.pending.count == 3)
        let first = try #require(group.pending.first)
        for _ in 0..<2 {
            try await planner.request(.post, "change-history/\(first)/acknowledge")
        }
        let rest = try await inbox()
        let pending = try #require(rest.first?.pending)
        #expect(pending == Array(group.pending.dropFirst()))
        for id in pending {
            try await planner.request(.post, "change-history/\(id)/acknowledge")
        }
        let empty = try await inbox()
        #expect(empty.isEmpty)

        let returning = try await login()
        defer { returning.signOut() }
        let reader = try #require(returning.active)
        let bytes = try await reader.data(.init(.get, "change-history", query: [
            .init(name: "source", value: "mcp"), .init(name: "status", value: "reviewed")
        ]))
        let reviewed = HistoryGroup.group(try JSONDecoder().decode(JSON.self, from: bytes)["items"].array)
            .filter { !$0.blocks.isEmpty }
        try #require(reviewed.count == 1)
        #expect(reviewed.first?.blocks.map(\.id) == group.pending)
        #expect(reviewed.first?.pending.isEmpty == true)
    }
}
