import Foundation
import Observation
import TimeboxCore

/// Unsubmitted input belongs only to this installation and account. It must
/// never participate in planner sync until the person chooses Save.
struct NewTaskDraft: Codable, Equatable {
    let original: JSON
    let fields: JSON
    let subtasks: String
    let typePath: String?
    var deadline: TaskDeadlineDraft?
    // Older new-task.v1 drafts stored a single instant plus the deadline kind.
    var due: Date?
    var dateOnly: String?
    var timed: Bool?
    var subtaskInput: String?
    var subtaskIndex: Int?

    func restoredDeadline(in clock: ReportingClock) -> TaskDeadlineDraft? {
        if let deadline { return deadline }
        guard let due else { return nil }
        var fields: JSON = [:]
        if let dateOnly { fields["deadline_date"] = .string(dateOnly) }
        else if timed == true { fields["deadline_at"] = TrackingTime.stamp(due) }
        return TaskDeadlineDraft(fields, clock: clock, defaultDue: due)
    }
}

@Observable @MainActor
final class PlannerStore {
    let account: ActiveAccount
    let storage: AccountStorage
    @ObservationIgnored lazy var localCommands = LocalCommands(storage)
    @ObservationIgnored weak var tracking: TrackingStore?
    @ObservationIgnored weak var decisions: ProposalDecisions?
    private var snapshot: JSON
    private var journal: PlannerJournal
    private(set) var projection: PlannerProjection
    private let now: () -> Date
    private var windowReadAt: Date?
    private var closed = false
    private var worker: Task<Void, Never>?
    private var again = false
    private var onlineWrite = false
    private var reversals: [String: JSON] = [:]
    /// The latest unspent Undo token for a Task completed online.
    private var onlineReversals: [Int: String] = [:]
    private static let draftKey = "new-task.v1"
    private(set) var taskDraft: NewTaskDraft?
    private(set) var unreadableDraft = false
    var hasTaskDraft: Bool { taskDraft != nil || unreadableDraft }
    private(set) var pendingCorrectionIDs: Set<Int>
    private(set) var issue: String?
    var syncing: Bool { worker != nil }
    var ready: Bool {
        guard revision >= 0, case .array = snapshot["tasks"]["items"] else { return false }
        return !closed
    }
    var revision: Int { snapshot["revision"].int ?? -1 }
    var clock: ReportingClock {
        if let tracking, !tracking.snapshot.isNull { return ReportingClock(timeZone: tracking.timeZone) }
        let zone = snapshot["tasks"]["timezone"].string.flatMap(TimeZone.init(identifier:))
        return ReportingClock(timeZone: zone ?? account.timeZone)
    }
    var tasks: [JSON] { projection.tasks }
    var projects: [JSON] { projection.projects }
    var types: [JSON] { projection.types }
    var days: [JSON] { projection.days }
    var recurring: [String: [JSON]] { projection.recurring }
    var onlineBlocks: Set<Int> { Set(snapshot["online_blocks"].array.compactMap(\.int)) }
    var operations: [PlannerOperation] { journal.operations }
    var hasPendingChanges: Bool { !operations.isEmpty }
    var writesEnabled: Bool {
        ready && !onlineWrite && decisions?.pending != true && tracking?.onlineMutation != true &&
        snapshot["writes_enabled"].bool == true
    }
    var blocksTracking: Bool {
        closed || onlineWrite || decisions?.pending == true || operations.contains {
            $0.rejection == nil && ($0.action["kind"] == "complete" || $0.action["kind"] == "undo")
        }
    }
    func resolved(_ id: Int) -> Int { journal.resolve(id) }
    func pending(_ id: Int) -> Bool { projection.pending.contains(resolved(id)) }

    init(account: ActiveAccount, storage: AccountStorage, now: @escaping () -> Date = { .now }) throws {
        self.account = account
        self.storage = storage
        self.now = now
        pendingCorrectionIDs = try storage.pendingCorrectionIDs()
        let snapshot = try storage.read("planner").map { try JSONDecoder().decode(JSON.self, from: $0) } ?? .null
        let journal = try storage.read("outbox").map { try JSONDecoder().decode(PlannerJournal.self, from: $0) } ?? PlannerJournal()
        self.snapshot = snapshot
        self.journal = journal
        self.projection = PlannerProjection(snapshot: snapshot, journal: journal)
        do {
            taskDraft = try storage.read(Self.draftKey).map { try JSONDecoder().decode(NewTaskDraft.self, from: $0) }
        } catch {
            // Keep the existing draft intact and the rest of the planner accessible.
            unreadableDraft = true
        }
        account.phonePlan.attach(storage)
    }

    func close() {
        guard !closed else { return }
        closed = true
        worker?.cancel()
        worker = nil
        again = false
        tracking?.close()
        storage.close()
        // Existing editors can still hold the retired store during a switch.
        // The encrypted queue stays on disk until the account owner erases it.
        snapshot = .null
        journal = PlannerJournal()
        projection = PlannerProjection(snapshot: .null, journal: journal)
        reversals = [:]
        onlineReversals = [:]
        taskDraft = nil
        unreadableDraft = false
        pendingCorrectionIDs.removeAll()
        issue = nil
    }

    func persistTaskDraft(_ value: NewTaskDraft?) throws {
        guard !closed else { throw CancellationError() }
        if let value {
            guard !unreadableDraft else { throw PlannerFailure.invalid }
            try storage.write(JSONEncoder().encode(value), for: Self.draftKey)
        } else if hasTaskDraft {
            try storage.remove(Self.draftKey)
        }
        taskDraft = value
        unreadableDraft = false
    }

    private func save(_ next: PlannerJournal, snapshot updated: JSON? = nil, consumeDraft: Bool = false) throws {
        guard !closed else { throw CancellationError() }
        try storage.transaction {
            if let updated { try storage.write(JSONEncoder().encode(updated), for: "planner") }
            try storage.write(JSONEncoder().encode(next), for: "outbox")
            if consumeDraft { try storage.remove(Self.draftKey) }
        }
        if consumeDraft { taskDraft = nil }
        if let updated { snapshot = updated }
        journal = next
        projection = PlannerProjection(snapshot: snapshot, journal: next)
    }

    @discardableResult func submit(_ action: JSON) throws -> Int { try enqueue(action).localID }

    /// Clearing an empty Task Type still matters. It ends automatic classification
    /// that may be waiting on the server.
    func edit(_ row: JSON, changes: JSON, clearingType: Bool = false) throws {
        let fields = changes.object.filter {
            row[$0.key] != $0.value || (clearingType && $0.key == "task_type_id" && $0.value.isNull)
        }
        guard !fields.isEmpty else { return }
        var keys = Set(fields.keys)
        for pair in [["is_blocked", "blocking_reason"], ["deadline_date", "deadline_at"]] {
            if !keys.isDisjoint(with: pair) { keys.formUnion(pair) }
        }
        try submit(["kind": "edit", "target": row["id"], "expected": row.fields(Array(keys)), "values": .object(fields)])
    }

    /// Admit the whole draft in one local transaction. The backend still sees
    /// distinct IDs, so a lost parent response cannot create duplicate children.
    @discardableResult func createTask(_ values: JSON, subtasks: [String]) throws -> Int {
        guard writesEnabled, !unreadableDraft else { throw PlannerFailure.paused }
        var next = journal
        let parent = try next.append(["kind": "create", "values": values])
        for title in subtasks {
            guard (1...500).contains(title.unicodeScalars.count) else { throw PlannerFailure.invalid }
            _ = try next.append(["kind": "create", "values": [
                "parent_id": .int(parent.localID), "title": .string(title)]])
        }
        // Removing the draft separately could offer Save again after a crash.
        try save(next, consumeDraft: taskDraft != nil)
        schedule()
        return parent.localID
    }

    private func enqueue(_ action: JSON) throws -> PlannerOperation {
        guard writesEnabled else { throw PlannerFailure.paused }
        var next = journal
        let op = try next.append(action, title: title(of: action["target"].int))
        try save(next)
        schedule()
        return op
    }

    private func title(of target: Int?) -> String? {
        guard let id = target.map(resolved) else { return nil }
        let row = tasks.first { $0.id == id } ?? tasks.lazy.flatMap { $0["subtasks"].array }.first { $0.id == id }
        return row?["title"].string
    }

    func discard(_ operation: PlannerOperation) throws {
        var next = journal
        next.discard(operation.id)
        try save(next)
    }

    private func call(_ method: TimeboxRequest.Method, _ path: String, body: JSON? = nil,
                      query: [URLQueryItem] = []) async throws -> JSON {
        guard !closed else { throw CancellationError() }
        let data = try await account.data(TimeboxRequest(method, path, query: query,
                                                        body: try body.map { try JSONEncoder().encode($0) }))
        guard !closed else { throw CancellationError() }
        if data.isEmpty { return .null }
        return try JSONDecoder().decode(JSON.self, from: data)
    }

    func pendingCorrection(_ id: Int) throws -> JSON? {
        try storage.read("review-correction-\(id)").map { try JSONDecoder().decode(JSON.self, from: $0) }
    }

    /// Save the exact submitted payload only after both journals have drained.
    /// A lost reply can then be retried with the same operation and revision.
    func correctRecording(_ id: Int, body: JSON) async throws {
        guard id > 0, id < Int.max else { throw PlannerFailure.invalid }
        let key = "review-correction-\(id)"
        let submitted = try pendingCorrection(id) ?? body
        var started = false
        do {
            try await request(.post, "assistant/reviews/\(id)/correct-event", body: submitted, beforeSend: {
                if let existing = try self.pendingCorrection(id) {
                    guard existing == submitted else { throw PlannerFailure.waiting }
                } else {
                    try self.storage.write(JSONEncoder().encode(submitted), for: key)
                    self.pendingCorrectionIDs.insert(id)
                }
                started = true
            })
        } catch let error as HTTPFailure where started && [400, 404, 409, 422].contains(error.status) {
            try storage.remove(key)
            pendingCorrectionIDs.remove(id)
            throw error
        }
        try storage.remove(key)
        pendingCorrectionIDs.remove(id)
    }

    /// Online-only mutations run after both durable queues drain. A refresh failure
    /// after a successful response must never cause a destructive request to replay.
    @discardableResult
    func request(_ method: TimeboxRequest.Method, _ path: String, body: JSON? = nil,
                 query: [URLQueryItem] = [], allowPendingDecision: Bool = false,
                 beforeSend: (() throws -> Void)? = nil) async throws -> JSON {
        if method == .get { return try await call(method, path, body: body, query: query) }
        guard !closed, !onlineWrite, allowPendingDecision || decisions?.pending != true else { throw PlannerFailure.waiting }
        try await tracking?.flush()
        try await flush()
        guard !closed, !onlineWrite, !hasPendingChanges, allowPendingDecision || decisions?.pending != true,
              tracking?.hasPendingChanges != true, tracking?.needsReview != true else { throw PlannerFailure.waiting }
        onlineWrite = true
        defer { onlineWrite = false }
        try beforeSend?()
        let result = try await call(method, path, body: body, query: query)
        if path.hasPrefix("tasks/"), path.hasSuffix("/reopen"), let id = Int(path.split(separator: "/")[1]) {
            onlineReversals[id] = nil
        }
        await refresh()
        if path.hasPrefix("tasks/") || path.hasPrefix("days/") || path.hasPrefix("history/") { await tracking?.refresh() }
        return result
    }

    func flush() async throws {
        if journal.upload != nil { await refresh() }
        if closed || onlineWrite || hasPendingChanges { throw PlannerFailure.waiting }
    }

    func refresh() async {
        schedule()
        await worker?.value
    }

    private func schedule() {
        guard !closed else { return }
        again = true
        if worker != nil { return }
        worker = Task { [weak self] in
            guard let self else { return }
            defer { worker = nil }
            while again && !closed {
                again = false
                do {
                    try await sync()
                    issue = nil
                } catch is CancellationError { return }
                catch {
                    guard !closed else { return }
                    if let failure = error as? HTTPFailure {
                        issue = failure.detail ?? "Server problem (\(failure.status)). Saved edits will retry automatically."
                    } else if error is URLError {
                        issue = "Offline. Saved edits will retry when you reconnect."
                    } else { issue = error.localizedDescription }
                }
            }
        }
    }

    private func sync() async throws {
        guard journal.upload != nil else { try await fetch(); return }
        var failures = [String: Error]()
        while let op = journal.nextUpload(excluding: Set(failures.keys)) {
            var failure: Error?
            do {
                let receipt = try await call(.post, "sync/battle-plan/commands", body: journal.command(op))
                guard receipt["operation_id"].string == op.id else { throw PlannerFailure.inconsistent }
            } catch let error as HTTPFailure where [409, 422].contains(error.status) {
                var next = journal
                next.reject(op.id, reason: error.detail ?? "The planner changed. Review this edit.")
                try save(next)
                tracking?.checkTaskRejection(in: next.operations)
            } catch is CancellationError { throw CancellationError() }
            catch { failure = error }

            // A dropped command response can still have a receipt. Query before
            // trying disjoint edits and defer retries to the next sync pass.
            try await fetch()
            if operations.contains(where: { $0.id == op.id && $0.rejection == nil }) {
                failures[op.id] = failure ?? PlannerFailure.inconsistent
            }
        }
        for op in operations where op.rejection == nil {
            if let failure = failures[op.id] { throw failure }
        }
    }

    // The server omits the Day window at an unchanged revision. Time alone
    // can change which occurrences and dates belong in this account's window.
    private var needsWindow: Bool {
        guard ready, let windowReadAt else { return true }
        let age = now().timeIntervalSince(windowReadAt)
        guard (0..<60).contains(age) else { return true }
        let server = TrackingTime.parse(snapshot["tasks"]["server_now_iso"]) ?? windowReadAt
        return !clock.calendar.isDate(server, inSameDayAs: server.addingTimeInterval(age))
    }

    private func fetch(full: Bool = false) async throws {
        let requestWindow = full || needsWindow
        let body: JSON = ["revision": requestWindow ? .null : snapshot["revision"], "window": true,
                          "operations": .array(operations.filter { $0.rejection == nil }.map { .string($0.id) })]
        var query = [URLQueryItem(name: "incremental", value: "true")]
        if !requestWindow, let token = snapshot["token"].string { query.append(.init(name: "base", value: token)) }
        let incoming: JSON
        do { incoming = try await call(.post, "sync/battle-plan/snapshot", body: body, query: query) }
        catch let error as HTTPFailure where !requestWindow && [409, 410].contains(error.status) {
            try await fetch(full: true)
            return
        }
        guard !requestWindow || (!incoming["tasks"].isNull && incoming["delta"].isNull) else {
            throw PlannerFailure.inconsistent
        }
        let updated: JSON
        do { updated = try PlannerSnapshot.merging(incoming, into: snapshot) }
        catch where !requestWindow { try await fetch(full: true); return }
        // Reload the latest queue after awaiting the server. Edits made while
        // the request was in flight belong on top of the new snapshot.
        var next = journal
        try next.reconcile(incoming)
        if updated != snapshot || next.operations.count != operations.count {
            let receipts = Set(incoming["receipts"].array.compactMap { $0["operation_id"].string })
            let refreshActivity = operations.contains {
                guard receipts.contains($0.id), let kind = $0.action["kind"].string else { return false }
                return kind == "complete" || kind == "undo" || kind == "plan" || kind.hasPrefix("block_")
            }
            try save(next, snapshot: updated)
            // Plan Now already awaits the planner worker. Keep this follow-up
            // independent to avoid having the two workers await each other.
            if refreshActivity, let tracking { Task { await tracking.refresh() } }
        }
        if !incoming["tasks"].isNull { windowReadAt = now() }
    }

    func observeChanges() async {
        guard !Task.isCancelled, !closed else { return }
        await refresh()
        while !Task.isCancelled && !closed {
            do {
                if !ready || issue != nil {
                    try await Task.sleep(for: .seconds(5))
                } else {
                    do {
                        let hint = try await call(.get, "sync/battle-plan/changes",
                                                  query: [.init(name: "revision", value: String(revision))])
                        if hint.bool != true { try await Task.sleep(for: .seconds(1)) }
                    } catch is CancellationError { return }
                    catch { try await Task.sleep(for: .seconds(4)) }
                }
            } catch { return }
            if Task.isCancelled || closed { return }
            await refresh()
        }
    }

    func check(_ subtask: JSON) throws {
        try submit(["kind": "check", "target": subtask["id"], "expected": subtask.fields(["checked"]),
                    "values": ["checked": .bool(subtask["checked"].bool != true)]])
    }

    enum Completion: Equatable {
        case queued(String)
        case online(Int, String)
    }

    func completeLinkedTask(_ task: JSON, beforeSend: (() throws -> Void)? = nil) async throws -> Completion {
        if projection.canQueueCompletion(task) { return .queued(try complete(task)) }
        let result = try await request(.post, "tasks/\(task.id)/complete", beforeSend: beforeSend)
        guard result["task"].id == task.id, result["task"]["status"] == "completed",
              let token = result["undo_token"].string, !token.isEmpty else { throw PlannerFailure.inconsistent }
        onlineReversals[task.id] = token
        return .online(task.id, token)
    }

    func undoCompletion(_ completion: Completion, beforeSend: (() throws -> Void)? = nil) async throws {
        guard canUndo(completion) else { throw PlannerFailure.invalid }
        switch completion {
        case let .queued(operation): try undo(operation)
        case let .online(id, token):
            let task = try await request(.post, "tasks/\(id)/undo-completion", body: ["undo_token": .string(token)],
                                         beforeSend: beforeSend)
            onlineReversals[id] = nil
            guard task.id == id, task["status"] == "open" || task["status"] == "in_progress" else {
                throw PlannerFailure.inconsistent
            }
        }
    }

    /// Every surface that offers Undo checks this, so reopening a Task anywhere
    /// retires the notice. A queued completion must also still be in effect.
    func canUndo(_ completion: Completion) -> Bool {
        switch completion {
        case let .online(id, token): return onlineReversals[id] == token
        case let .queued(operation):
            guard let action = reversals[operation] else { return false }
            guard action["kind"] == "undo", let target = action["target"].int else { return true }
            return tasks.contains { $0.id == resolved(target) && $0["status"] == "completed" }
        }
    }

    func reopenLinkedTask(_ task: JSON) async throws {
        if projection.canQueueCompletion(task) { return try reopen(task) }
        try await request(.post, "tasks/\(task.id)/reopen")
    }

    @discardableResult func complete(_ task: JSON, keep: Int? = nil) throws -> String {
        guard tracking?.hasPendingChanges != true else { throw PlannerFailure.waiting }
        // Completion clears fields that the caller's copy may hold an old value of.
        let before = tasks.first { $0.id == resolved(task.id) } ?? task
        let running = tracking?.current
        let linked = running?["task_id"].int == resolved(task.id) ? running : nil
        let values: JSON = ["captured_at": TrackingTime.stamp(tracking?.now ?? clock.now),
                            "running_id": linked?["id"] ?? .null,
                            "keep_id": keep.map(JSON.int) ?? linked?["planned_block_id"] ?? .null]
        let op = try enqueue(["kind": "complete", "target": task["id"], "values": values,
                              "expected": task.completionExpectation])
        reversals[op.id] = before.completionUndo(op.id)
        return op.id
    }

    func reopen(_ task: JSON) throws {
        try submit(["kind": "reopen", "target": task["id"], "expected": task.completionExpectation])
        // An earlier completion of this Task can no longer be undone.
        reversals = reversals.filter { _, action in
            action["kind"] != "undo" || action["target"].int.map(resolved) != resolved(task.id)
        }
    }

    func trash(_ task: JSON) throws -> String {
        let fields = task["checked"].isNull ? ["title", "status"] : ["title", "checked"]
        let op = try enqueue(["kind": "trash", "target": task["id"], "expected": task.fields(fields)])
        reversals[op.id] = ["kind": "undo_trash", "target": task["id"], "values": ["operation": .string(op.id)]]
        return op.id
    }

    func moveProject(_ task: JSON, to project: JSON) throws -> String {
        let old = task["project_id"]
        try checkProjectMove(task: task["id"], from: old, to: project)
        let op = try enqueue(["kind": "edit", "target": task["id"],
                              "expected": ["project_id": old], "values": ["project_id": project]])
        reversals[op.id] = ["kind": "edit", "target": task["id"],
                            "expected": ["project_id": project], "values": ["project_id": old]]
        return op.id
    }

    private func checkProjectMove(task: JSON, from source: JSON, to destination: JSON) throws {
        guard let id = task.int, let current = tasks.first(where: { $0.id == resolved(id) }),
              current["status"] != "completed", current["parent_id"].isNull,
              current["recurring_template_id"].isNull, source != destination,
              current["project_id"].int == source.int.map(resolved),
              destination.isNull || projects.contains(where: { $0.id == destination.int.map(resolved) })
        else { throw PlannerFailure.invalid }
    }

    func undo(_ operation: String) throws {
        guard canUndo(.queued(operation)), let action = reversals[operation] else { throw PlannerFailure.invalid }
        if action["kind"] == "edit" {
            try checkProjectMove(task: action["target"], from: action["expected"]["project_id"],
                                 to: action["values"]["project_id"])
        }
        try submit(action)
        reversals[operation] = nil
    }
}
