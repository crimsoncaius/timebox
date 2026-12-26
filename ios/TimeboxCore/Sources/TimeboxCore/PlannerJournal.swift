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
    public let action: JSON
    public let created: [Int]
    public fileprivate(set) var rejection: String?
    public var localID: Int { action["target"].int ?? created.last ?? 0 }
}

public struct PlannerJournal: Codable, Sendable {
    public private(set) var operations: [PlannerOperation] = []
    private var aliases: [Int: Int] = [:]
    private var next = -1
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

    private func resources(_ operation: PlannerOperation) -> Set<String> {
        let action = command(operation)
        let kind = action["kind"].string ?? ""
        let scope: String
        if kind.hasPrefix("type_") { scope = "type" }
        else if kind.hasPrefix("project_") { scope = "project" }
        else if kind.hasPrefix("block_") || kind == "plan" { scope = "block" }
        else { scope = "task" }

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

    public mutating func append(_ input: JSON, now: Date = Date()) throws -> PlannerOperation {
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
        let id = UUID().uuidString.lowercased()
        action["operation_id"] = .string(id)
        let op = PlannerOperation(id: id, accepted: now, action: action, created: (0..<count).map { next - $0 })
        next -= count
        operations.append(op)
        return op
    }

    public mutating func reject(_ id: String, reason: String) {
        guard let first = operations.firstIndex(where: { $0.id == id && $0.rejection == nil }) else { return }
        // Sharing a day alone doesn't make the second edit a conflict. Only
        // provisional references spread a rejection beyond the first resources.
        var failed = resources(operations[first]).filter { !$0.hasPrefix("day:") }
        var rejected = Set<String>()
        for index in first..<operations.count where operations[index].rejection == nil {
            let op = operations[index]
            let keys = resources(op)
            if index == first || !keys.isDisjoint(with: failed) || rejected.contains(op.action["values"]["operation"].string ?? "") {
                operations[index].rejection = index == first ? reason : "A required change couldn’t be applied."
                failed.formUnion(keys.filter { $0.contains(":-") })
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
            }
        }
        guard !retired.isEmpty else { return }
        aliases.merge(mapped) { _, new in new }
        operations.removeAll { retired.contains($0.id) }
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
