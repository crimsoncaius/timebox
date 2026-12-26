import Foundation
import Testing
@testable import TimeboxCore

/// Uses New User on the disposable loopback fixture. Keep the same operation ID
/// across a lost response and a process restart, including dependent offline edits.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_TRACKING_FIXTURE"] == "1"))
func plannerAgainstDisposableAccount() async throws {
    let origin = URL(string: "http://127.0.0.1:18266")!
    let api = try TimeboxAPI(baseURL: origin)
    let grant = TimeboxRequest(.post, "auth/v1/token", query: [.init(name: "grant_type", value: "dev")],
                               body: try JSONEncoder().encode(["profile": "new"]))
    let auth = try await api.send(grant, as: JSON.self)
    let token = try #require(auth["access_token"].string)
    func request(_ method: TimeboxRequest.Method, _ path: String, _ body: JSON? = nil,
                 query: [URLQueryItem] = []) async throws -> JSON {
        let request = TimeboxRequest(method, path, query: query, body: try body.map { try JSONEncoder().encode($0) })
        let data = try await api.data(for: request, bearer: token)
        return data.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: data)
    }
    _ = try await request(.post, "auth/session", ["timezone": "Asia/Singapore"])
    var snapshot = JSON.null
    var journal = PlannerJournal()
    func fetch() async throws {
        var query = [URLQueryItem(name: "incremental", value: "true")]
        if let base = snapshot["token"].string { query.append(.init(name: "base", value: base)) }
        let operations = journal.operations.map { JSON.string($0.id) }
        let response = try await request(.post, "sync/battle-plan/snapshot",
                                         ["revision": snapshot["revision"], "window": true, "operations": .array(operations)],
                                         query: query)
        snapshot = try PlannerSnapshot.merging(response, into: snapshot)
        try journal.reconcile(response)
    }
    func deliver() async throws {
        while let queued = journal.upload {
            let receipt = try await request(.post, "sync/battle-plan/commands", journal.command(queued))
            try #require(receipt["operation_id"].string == queued.id)
            try await fetch()
            try #require(journal.upload?.id != queued.id)
        }
    }

    try await fetch()
    try #require(snapshot["writes_enabled"] == true)
    let created = try journal.append(["kind": "create", "values": ["title": "Sync a local Task"]])
    let first = try await request(.post, "sync/battle-plan/commands", journal.command(created))
    journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
    let target = JSON.int(created.localID)
    let local = try #require(PlannerProjection(snapshot: snapshot, journal: journal).tasks.first { $0.id == created.localID })
    #expect(local["completion_generation"] == 0)
    var offline = PlannerJournal()
    _ = try offline.append(["kind": "complete", "target": first["task_id"], "expected": local.completionExpectation,
                            "values": ["captured_at": TrackingTime.stamp(.now.addingTimeInterval(50))]])
    let captured = TrackingTime.stamp(.now)
    _ = try journal.append(["kind": "complete", "target": target, "expected": local.completionExpectation,
                            "values": ["captured_at": captured, "running_id": .null, "keep_id": .null]])
    let done = try #require(PlannerProjection(snapshot: snapshot, journal: journal).tasks.first { $0.id == created.localID })
    _ = try journal.append(["kind": "reopen", "target": target, "expected": done.completionExpectation])
    try await deliver()
    let id = journal.resolve(created.localID)
    #expect(first["task_id"].int == id)
    let row = try #require(snapshot["tasks"]["items"].array.first { $0.id == id })
    #expect(row["status"] == "open")
    #expect(row["completed_at"].isNull)
    #expect(row["completion_generation"] == 1)
    #expect(snapshot["tasks"]["items"].array.filter { $0["title"] == "Sync a local Task" }.count == 1)

    // An existing reminder may have been set on another client. The account
    // editor never sends a reminder field when editing an unrelated detail.
    let reminder: JSON = "2099-01-12T00:15:00Z"
    _ = try await request(.patch, "tasks/\(id)", ["reminder_at": reminder])
    try await fetch()
    offline = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(offline))
    let stale = try #require(offline.upload)
    do {
        _ = try await request(.post, "sync/battle-plan/commands", offline.command(stale))
        Issue.record("An earlier completion closed the reopened Task")
    } catch let error as HTTPFailure {
        try #require(error.status == 409)
        offline.reject(stale.id, reason: try #require(error.detail))
    }
    #expect(offline.operations.first?.rejection?.contains("Review") == true)
    let saved = try await request(.get, "tasks/\(id)")
    #expect(saved["status"] == "open")
    #expect(TrackingTime.parse(saved["reminder_at"]) == TrackingTime.parse(reminder))

    let edit = try journal.append(["kind": "edit", "target": target,
                                   "values": ["title": "Pack sample labels"], "expected": ["title": row["title"]]])
    #expect(journal.command(edit)["values"].object["reminder_at"] == nil)
    let projected = PlannerProjection(snapshot: snapshot, journal: journal)
    let pending = try #require(projected.tasks.first { $0.id == id })
    #expect(TrackingTime.parse(pending["reminder_at"]) == TrackingTime.parse(reminder))
    try await deliver()
    let edited = try await request(.get, "tasks/\(id)")
    #expect(edited["title"] == "Pack sample labels")
    #expect(TrackingTime.parse(edited["reminder_at"]) == TrackingTime.parse(reminder))

    var tracking = TrackingJournal(account: UUID(), origin: origin)
    try tracking.accept(await request(.get, "activity"))
    let start = try tracking.append(.start, now: .now, fields: ["task_id": .int(id)], task: edited)
    try tracking.accept(await request(.post, "activity/commands", tracking.first), acknowledging: start)
    let current = try #require(tracking.timeline.current)
    try #require(current["task_id"].int == id)
    let completion = try journal.append(["kind": "complete", "target": target, "expected": edited.completionExpectation,
        "values": ["captured_at": TrackingTime.stamp(.now), "running_id": current["id"], "keep_id": .null]])
    try await deliver()
    let stopped = try await request(.get, "activity")
    #expect(stopped["current"].isNull)
    #expect(snapshot["tasks"]["items"].array.first { $0.id == id }?["status"] == "completed")
    #expect(snapshot["tasks"]["items"].array.first { $0.id == id }?["reminder_at"] == .null)
    _ = try journal.append(["kind": "undo", "target": target,
                            "values": ["operation": .string(completion.id), "previous": "open"]])
    try await deliver()
    let restored = try await request(.get, "tasks/\(id)")
    #expect(restored["status"] == "open")
    #expect(restored["completed_at"].isNull)
    #expect(restored["completion_generation"] == 2)
    #expect(TrackingTime.parse(restored["reminder_at"]) == TrackingTime.parse(reminder))
}
