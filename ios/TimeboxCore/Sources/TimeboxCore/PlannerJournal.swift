import Foundation

public enum PlannerFailure: LocalizedError {
    case inconsistent, waiting, paused, invalid
    public var errorDescription: String? {
        switch self {
        case .inconsistent: "Can’t reconcile the planner. Refresh to retry."
        case .waiting: "Sync your saved changes before continuing."
        case .paused: "Planner changes are paused. Refresh before editing."
        case .invalid: "Check your changes and try again."
        }
    }
}

public extension JSON {
    func merging(_ changes: JSON) -> JSON { .object(object.merging(changes.object) { _, latest in latest }) }
    func fields(_ keys: [String]) -> JSON {
        .object(Dictionary(uniqueKeysWithValues: Set(keys).map { ($0, self[$0]) }))
    }

    var completionExpectation: JSON {
        var expected = fields(["status", "completed_at"])
        if let generation = self["completion_generation"].int { expected["completion_generation"] = .int(generation) }
        return expected
    }

    /// Call this on the Task as it was before completion. Completion clears these
    /// fields, so a waiting Undo carries them to show what the server will restore
    /// and to give the next edit the right expected values. The server ignores
    /// the copy and restores its own record.
    func completionUndo(_ operation: String) -> JSON {
        let cleared = ["is_blocked", "blocking_reason", "ready_to_plan", "reminder_at"]
        return ["kind": "undo", "target": self["id"], "values": [
            "operation": .string(operation), "previous": self["status"],
            "restored": .object(object.filter { cleared.contains($0.key) })]]
    }

    fileprivate func resolving(_ ids: [Int: Int], key: String = "", missing: inout Set<Int>) -> JSON {
        switch self {
        case let .object(object):
            var result = object
            for (field, item) in object {
                result[field] = item.resolving(ids, key: field, missing: &missing)
            }
            return .object(result)
        case let .array(array):
            return .array(array.map { $0.resolving(ids, key: key, missing: &missing) })
        case let .int(id) where id < 0 && (key == "target" || key == "ids" || key.hasSuffix("_id")):
            if let resolved = ids[id] { return .int(resolved) }
            missing.insert(id)
            return self
        default: return self
        }
    }
}

public struct PlannerOperation: Codable, Identifiable, Sendable {
    public let id: String
    public let accepted: Date
    public fileprivate(set) var action: JSON
    public let created: [Int]
    public fileprivate(set) var rejection: String?
    /// The record's name when the change was saved. It stays on this device, so
    /// a review can still name a Task that has since left the planner.
    public let title: String?
    public var localID: Int { action["target"].int ?? created.last ?? 0 }
}

public struct PlannerJournal: Codable, Sendable {
    public private(set) var operations: [PlannerOperation] = []
    private var aliases: [Int: Int] = [:]
    private var next = -1
    /// Task Types the server assigned to records whose creator only had a guess.
    /// An editor opened before the receipt still holds that guess. It cannot
    /// outlive the process, so neither does this.
    private var assignedTypes: [Int: JSON] = [:]
    private enum CodingKeys: String, CodingKey { case operations, aliases, next }
    public init() {}
    public func resolve(_ id: Int) -> Int { aliases[id] ?? id }
    public func command(_ op: PlannerOperation) -> JSON {
        var missing = Set<Int>()
        return op.action.resolving(aliases, missing: &missing)
    }
    public var upload: PlannerOperation? { operations.first { $0.rejection == nil } }

    /// A timeout on one item must not stall unrelated edits, or let a later edit
    /// of the same item arrive first. Server IDs are scoped to the entity type.
    public func nextUpload(excluding failed: Set<String>) -> PlannerOperation? {
        if failed.isEmpty { return upload }
        var seen = Set<String>()
        for operation in operations where operation.rejection == nil {
            var keys = resources(operation)
            if operation.action["kind"].string?.hasPrefix("type_") == true { keys.insert("catalog:types") }
            if !failed.contains(operation.id), seen.isDisjoint(with: keys) { return operation }
            seen.formUnion(keys)
        }
        return nil
    }

    private func scope(_ operation: PlannerOperation) -> String {
        let kind = operation.action["kind"].string ?? ""
        if kind.hasPrefix("type_") { return "type" }
        if kind.hasPrefix("project_") { return "project" }
        return kind.hasPrefix("block_") || kind == "plan" ? "block" : "task"
    }

    private func createdKeys(_ operation: PlannerOperation) -> Set<String> {
        Set(operation.created.map { "\(scope(operation)):\(resolve($0))" })
    }

    /// Records the edit would change. Merely assigning an existing Project or
    /// Task Type doesn't change it. Ordering owns positions, not the Tasks.
    private func changes(_ operation: PlannerOperation) -> Set<String> {
        let action = command(operation)
        let placed = action["values"]["placements"].array.compactMap { $0["task_id"].int }
        switch action["kind"].string {
        case "order": return Set(placed.map { "position:\($0)" })
        case "project_order": return ["position:projects"]
        case "archive": return Set(placed.map { "task:\($0)" })
        default:
            let target = operation.localID
            return createdKeys(operation).union(target == 0 ? [] : ["\(scope(operation)):\(resolve(target))"])
        }
    }

    /// What must hold for a later edit to make sense. The server checks its
    /// expected fields, so other references to existing records can still sync.
    private func requirements(_ operation: PlannerOperation) -> Set<String> {
        var keys = changes(operation).union(resources(operation).filter { $0.contains(":-") })
        if let parent = operation.action["values"]["parent_id"].int { keys.insert("task:\(resolve(parent))") }
        return keys
    }

    private func resources(_ operation: PlannerOperation) -> Set<String> {
        let action = command(operation)
        let scope = scope(operation)
        var keys = Set<String>()
        func ref(_ scope: String, _ id: Int?) {
            if let id, id != 0 { keys.insert("\(scope):\(resolve(id))") }
        }
        func day(_ row: JSON) {
            if let date = row["date"].string { keys.insert("day:" + date) }
        }
        ref(scope, operation.localID)
        for id in operation.created { ref(scope, id) }
        day(action)
        for data in [action["values"], action["expected"]] {
            ref("task", data["parent_id"].int)
            ref("task", data["task_id"].int)
            ref("project", data["project_id"].int)
            ref("type", data["task_type_id"].int)
            ref("block", data["keep_id"].int)
            for row in data["children"].array { ref("type", row["task_type_id"].int) }
            for id in data["ids"].array { ref("project", id.int) }
            for row in data["placements"].array {
                ref("task", row["task_id"].int)
                ref("type", row["task_type_id"].int)
                day(row)
            }
        }
        return keys
    }

    public mutating func append(_ input: JSON, title: String? = nil, now: Date = Date()) throws -> PlannerOperation {
        guard operations.count < 4096 else { throw PlannerFailure.waiting }
        let count: Int
        switch input["kind"].string {
        case "create", "project_create", "block_create": count = 1
        case "type_create", "type_edit": count = input["values"]["paths"].array.count
        case "plan": count = input["values"]["placements"].array.count
        case "edit", "check", "project_edit", "project_order", "trash", "undo_trash", "archive",
             "order", "complete", "reopen", "undo", "block_edit", "block_delete": count = 0
        default: throw PlannerFailure.invalid
        }
        var missing = Set<Int>()
        var action = input.resolving(aliases, missing: &missing)
        guard missing.isSubset(of: Set(operations.filter { $0.rejection == nil }.flatMap(\.created))),
              !operations.contains(where: { $0.rejection != nil && $0.id == action["values"]["operation"].string })
        else { throw PlannerFailure.invalid }
        if input["kind"] == "edit", let target = input["target"].int, let type = assignedTypes[target] {
            if action["expected"].object["task_type_id"] != nil { action["expected"]["task_type_id"] = type }
            if action["values"].object["task_type_id"] != nil { assignedTypes[target] = nil }
        }
        let id = UUID().uuidString.lowercased()
        action["operation_id"] = .string(id)
        let op = PlannerOperation(id: id, accepted: now, action: action, created: (0..<count).map { next - $0 },
                                  title: title)
        next -= count
        operations.append(op)
        return op
    }

    public mutating func reject(_ id: String, reason: String) {
        guard let first = operations.firstIndex(where: { $0.id == id && $0.rejection == nil }) else { return }
        // Sharing a day or an existing Project doesn't make the second edit a
        // conflict. Beyond the first edit's own changes, only records that a
        // rejected edit would have created spread the rejection.
        var failed = changes(operations[first])
        var rejected = Set<String>()
        for index in first..<operations.count where operations[index].rejection == nil {
            let op = operations[index]
            if index == first || !requirements(op).isDisjoint(with: failed) || rejected.contains(op.action["values"]["operation"].string ?? "") {
                operations[index].rejection = index == first ? reason : "A required change couldn’t be applied."
                failed.formUnion(createdKeys(op))
                rejected.insert(op.id)
            }
        }
    }

    public mutating func discard(_ id: String) {
        operations.removeAll { $0.id == id && $0.rejection != nil }
    }

    /// Only a snapshot can retire work. A command reply can be lost after commit,
    /// and the app can be terminated before it receives the matching snapshot.
    public mutating func reconcile(_ snapshot: JSON) throws {
        guard let revision = snapshot["revision"].int, revision >= 0 else { throw PlannerFailure.inconsistent }
        var retired = Set<String>()
        var mapped = [Int: Int]()
        var assigned = [Int: JSON]()
        let pending = Dictionary(uniqueKeysWithValues: operations.map { ($0.id, $0) })
        for receipt in snapshot["receipts"].array {
            guard let id = receipt["operation_id"].string, let operation = pending[id] else { continue }
            guard operation.rejection == nil, retired.insert(id).inserted,
                  let saved = receipt["revision"].int, (0...revision).contains(saved)
            else { throw PlannerFailure.inconsistent }
            let local = operation.created
            if !local.isEmpty {
                let remote = receipt["result"]["ids"].isNull ? [receipt["task_id"]] : receipt["result"]["ids"].array
                guard remote.count == local.count else { throw PlannerFailure.inconsistent }
                for (key, value) in zip(local, remote) {
                    guard let id = value.int, id > 0 else { throw PlannerFailure.inconsistent }
                    mapped[key] = id
                }
                // Older servers omit these values.
                let values = receipt["result"]["created"].array
                if values.count == local.count { assigned.merge(zip(local, values)) { _, new in new } }
            }
        }
        guard !retired.isEmpty else { return }
        aliases.merge(mapped) { _, new in new }
        operations.removeAll { retired.contains($0.id) }
        for (id, values) in assigned { expect(values, for: id) }
    }

    /// A new record's position and inherited Task Type are guesses until its
    /// receipt arrives. Replace the guess where a queued edit expects it, up to
    /// the first edit that sets the field itself. Never read these from a
    /// snapshot, which could hide another device's change.
    private mutating func expect(_ values: JSON, for id: Int) {
        if !values["position"].isNull,
           let index = operations.firstIndex(where: { op in
               op.rejection == nil && op.action["kind"] == "order" &&
                   op.action["expected"]["placements"].array.contains { $0["task_id"].int == id }
           }) {
            operations[index].action["expected"]["placements"] = .array(
                operations[index].action["expected"]["placements"].array.map {
                    $0["task_id"].int == id ? $0.merging(["position": values["position"]]) : $0
                })
        }
        guard let type = values.object["task_type_id"] else { return }
        for index in operations.indices where operations[index].rejection == nil && operations[index].action["target"].int == id {
            if operations[index].action["expected"].object["task_type_id"] != nil {
                operations[index].action["expected"]["task_type_id"] = type
            }
            if operations[index].action["values"].object["task_type_id"] != nil { return }
        }
        assignedTypes[id] = type
    }
}

public enum PlannerSnapshot {
    public static func merging(_ incoming: JSON, into base: JSON) throws -> JSON {
        guard let revision = incoming["revision"].int, revision >= (base["revision"].int ?? 0),
              incoming["writes_enabled"].bool != nil else { throw PlannerFailure.inconsistent }
        var result = incoming
        if incoming["tasks"].isNull {
            guard base["revision"].int == revision, !base["tasks"].isNull else { throw PlannerFailure.inconsistent }
            for key in ["tasks", "days", "recurring", "online_blocks", "token"] { result[key] = base[key] }
        } else if !incoming["delta"].isNull {
            let delta = incoming["delta"]
            guard !base["token"].isNull, delta["base"] == base["token"], delta["revision"] == base["revision"],
                  case .array(let ids) = delta["task_ids"], case .object(let clocks) = delta["day_clocks"]
            else { throw PlannerFailure.inconsistent }
            var tasks = [Int: JSON]()
            for row in base["tasks"]["items"].array + incoming["tasks"]["items"].array { tasks[row.id] = row }
            result["tasks"]["items"] = .array(try ids.map {
                guard let id = $0.int, let row = tasks[id] else { throw PlannerFailure.inconsistent }
                return row
            })
            var days = [String: JSON]()
            for day in base["days"].array + incoming["days"].array {
                if let date = day["date"].string { days[date] = day }
            }
            let occurrences = base["recurring"].merging(incoming["recurring"])
            var recurring = [String: JSON]()
            result["days"] = .array(try clocks.keys.sorted().map { date in
                guard var day = days[date], !occurrences[date].isNull else { throw PlannerFailure.inconsistent }
                day["meta"]["server_now_iso"] = clocks[date] ?? .null
                recurring[date] = occurrences[date]
                return day
            })
            result["recurring"] = .object(recurring)
        }
        guard case .array(let rows) = result["tasks"]["items"], rows.allSatisfy({ $0.id > 0 }),
              Set(rows.map(\.id)).count == rows.count else { throw PlannerFailure.inconsistent }
        result["delta"] = .null
        result["receipts"] = []
        return result
    }
}
