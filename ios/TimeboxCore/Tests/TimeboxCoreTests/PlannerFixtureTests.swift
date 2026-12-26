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

/// Queue follow-ups to new records and work beside a conflict, then replay them
/// after a restart. The first journal is the phone. The second is another device.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_TRACKING_FIXTURE"] == "1"))
func offlineFollowUpsAgainstDisposableAccount() async throws {
    let port = try #require(Int(ProcessInfo.processInfo.environment["TIMEBOX_TRACKING_FIXTURE_PORT"] ?? "18266"))
    try #require((1024...65534).contains(port))
    let api = try TimeboxAPI(baseURL: try #require(URL(string: "http://127.0.0.1:\(port)")))
    let grant = TimeboxRequest(.post, "auth/v1/token", query: [.init(name: "grant_type", value: "dev")],
                               body: try JSONEncoder().encode(["profile": "new"]))
    let token = try #require(try await api.send(grant, as: JSON.self)["access_token"].string)
    func post(_ path: String, _ body: JSON) async throws -> JSON {
        let data = try await api.data(for: TimeboxRequest(.post, path, body: JSONEncoder().encode(body)), bearer: token)
        return data.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: data)
    }
    _ = try await post("auth/session", ["timezone": "Asia/Singapore"])

    struct Device {
        var snapshot = JSON.null
        var journal = PlannerJournal()
        var view: PlannerProjection { PlannerProjection(snapshot: snapshot, journal: journal) }
        func task(_ title: String) throws -> JSON { try #require(view.tasks.first { $0["title"].string == title }) }
    }
    func fetch(_ device: inout Device) async throws {
        let operations = device.journal.operations.filter { $0.rejection == nil }.map { JSON.string($0.id) }
        let reply = try await post("sync/battle-plan/snapshot",
                                   ["revision": .null, "window": true, "operations": .array(operations)])
        device.snapshot = try PlannerSnapshot.merging(reply, into: device.snapshot)
        try device.journal.reconcile(reply)
    }
    func deliver(_ device: inout Device) async throws {
        device.journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(device.journal))
        while let queued = device.journal.upload {
            do { _ = try await post("sync/battle-plan/commands", device.journal.command(queued)) }
            catch let error as HTTPFailure where [409, 422].contains(error.status) {
                device.journal.reject(queued.id, reason: error.detail ?? "Conflict")
            }
            try await fetch(&device)
            try #require(device.journal.upload?.id != queued.id)
        }
    }
    func edit(_ row: JSON, _ values: JSON) -> JSON {
        ["kind": "edit", "target": row["id"], "expected": row.fields(Array(values.object.keys)), "values": values]
    }
    func activate(_ row: JSON) -> JSON {
        ["kind": "order", "values": ["placements": [["task_id": row["id"], "status": "in_progress", "position": 0]]],
         "expected": ["placements": [row.fields(["status", "position", "is_blocked"]).merging(["task_id": row["id"]])]]]
    }

    var phone = Device()
    try await fetch(&phone)
    for name in ["Prep", "Review"] { _ = try phone.journal.append(["kind": "project_create", "values": ["name": .string(name)]]) }
    for title in ["Arrange pickup", "Sort labels", "Old errand"] {
        _ = try phone.journal.append(["kind": "create", "values": ["title": .string(title)]])
    }
    try await deliver(&phone)
    let prep = try #require(phone.view.projects.first { $0["name"] == "Prep" }?["id"])
    let review = try #require(phone.view.projects.first { $0["name"] == "Review" }?["id"])

    // #477: only the move that lost to the other device needs review.
    var other = phone
    _ = try other.journal.append(edit(other.task("Arrange pickup"), ["project_id": review]))
    try await deliver(&other)
    _ = try phone.journal.append(edit(phone.task("Arrange pickup"), ["project_id": prep]))
    _ = try phone.journal.append(["kind": "create", "values": ["title": "Order guest badges", "project_id": prep]])
    _ = try phone.journal.append(edit(phone.task("Sort labels"), ["project_id": prep]))
    try await deliver(&phone)
    try #require(phone.journal.operations.count == 1 && phone.journal.operations[0].rejection != nil)
    phone.journal.discard(phone.journal.operations[0].id)
    #expect(try phone.task("Arrange pickup")["project_id"] == review)
    #expect(try phone.task("Sort labels")["project_id"] == prep)
    #expect(phone.view.tasks.filter { $0["title"] == "Order guest badges" }.map { $0["project_id"] } == [prep])

    // #481: Trash holds the last position, so the phone's guess is too low.
    let trashed = try phone.task("Old errand")
    _ = try phone.journal.append(["kind": "trash", "target": trashed["id"], "expected": trashed.fields(["title", "status"])])
    try await deliver(&phone)
    _ = try phone.journal.append(["kind": "create", "values": ["title": "Call supplier"]])
    _ = try phone.journal.append(activate(phone.task("Call supplier")))
    _ = try phone.journal.append(edit(phone.task("Sort labels"), ["title": "Sort all labels"]))
    try await deliver(&phone)
    #expect(phone.journal.operations.isEmpty)
    #expect(try phone.task("Call supplier")["status"] == "in_progress")
    #expect(try phone.task("Sort all labels")["project_id"] == prep)

    // #482: the server creates the Task Type with the block.
    let day = try #require(phone.view.days.dropFirst(4).first?["date"])
    func blocks() -> [JSON] { phone.view.days.first { $0["date"] == day }?["time_blocks"].array ?? [] }
    func change(_ kind: String, _ block: JSON, _ values: JSON) -> JSON {
        ["kind": .string(kind), "date": day, "timezone": "Asia/Singapore", "target": block["id"],
         "expected": block.fields(DayItem.expectedKeys), "values": values]
    }
    for (name, path, start) in [("Review footage", "studio prep", 60), ("Draft warmup", "sound check", 120)] {
        _ = try phone.journal.append(["kind": "block_create", "date": day, "timezone": "Asia/Singapore", "values": [
            "name": .string(name), "task_type_path": .string(path), "start_minute": .int(start), "end_minute": .int(start + 30)]])
    }
    _ = try phone.journal.append(change("block_edit", try #require(blocks().first { $0["name"] == "Review footage" }),
                                        ["note": "Bring cards"]))
    _ = try phone.journal.append(change("block_delete", try #require(blocks().first { $0["name"] == "Draft warmup" }), [:]))
    try await deliver(&phone)
    #expect(phone.journal.operations.isEmpty)
    #expect(blocks().map { $0["name"] } == ["Review footage"])
    #expect(blocks().first?["note"] == "Bring cards")
    #expect(blocks().first?["task_type"]["name"] == "studio prep")
}
