import Foundation

/// Interpret only the two negotiated Assistant tracking schemas. Preparing a preview
/// has no side effects. Confirmation recomputes these steps against the current journal.
public struct TrackingProposal: Sendable, Equatable {
    public struct Step: Sendable, Equatable {
        public let action: TrackingJournal.Action
        public let target: JSON?
        public let start: Date?
        public let end: Date?
        public let fields: JSON
    }

    public let label: String
    public let steps: [Step]
    public let affected: [JSON]
    public let cursor: Int?
    public let proposalID: String

    public init(_ proposal: JSON, journal: TrackingJournal, selection: Int?, now: Date) throws {
        let invalid = TrackingError("This tracking proposal cannot be applied. Ask again.")
        let stale = TrackingError("The activity changed. Review Day and ask again.")
        let state = journal.snapshot
        let current = journal.timeline.current
        let records = journal.timeline.records
        let kinds = ["track", "stop", "backfill", "edit", "delete", "split", "move_boundary"]
        guard let schema = proposal["schema_version"].int, [1, 2].contains(schema),
              let kind = proposal["action"].string, kinds.contains(kind),
              schema == 2 || ["track", "stop"].contains(kind),
              let identifier = proposal["proposal_id"].string, (1...100).contains(identifier.count),
              let proposed = TrackingTime.parse(proposal["proposed_at"]),
              let expiry = TrackingTime.parse(proposal["expires_at"]), proposed < expiry,
              case .array(let types) = proposal["task_types"] else { throw invalid }
        guard now < expiry else { throw TrackingError("This tracking proposal expired. Ask again.") }
        guard state["reporting_timezone"] == proposal["reporting_timezone"] else {
            throw TrackingError("The Reporting Time Zone changed. Ask again.")
        }
        proposalID = identifier
        cursor = kind == "move_boundary" ? state["cursor"].int : nil
        func instant(_ key: String, _ row: JSON) throws -> Date? {
            if row[key].isNull { return nil }
            guard let date = TrackingTime.parse(row[key]) else { throw invalid }
            return date
        }
        let at = try instant("at", proposal)
        let start = try instant("start", proposal)
        let end = try instant("end", proposal)
        let clear = proposal["clear"].array
        let task = proposal["task"]
        let plan = proposal["planned_block"]
        let note = proposal["note"]
        let name = proposal["block_name"]
        guard clear.allSatisfy({ $0 == "block_name" || $0 == "note" }),
              clear.isEmpty || kind == "edit",
              note.isNull == proposal["note_mode"].isNull,
              note.isNull || (["edit", "backfill"].contains(kind) &&
                (proposal["note_mode"] == "replace" || (kind == "edit" && proposal["note_mode"] == "append"))),
              (start == nil && end == nil) || ["edit", "backfill"].contains(kind),
              at == nil || ["track", "stop", "split", "move_boundary"].contains(kind),
              task.isNull || (task.id > 0 && task["title"].string != nil),
              !["stop", "delete", "move_boundary"].contains(kind) || (name.isNull && task.isNull && note.isNull),
              proposal["target"].isNull != ["edit", "delete", "split", "move_boundary"].contains(kind),
              proposal["next_target"].isNull == (kind != "move_boundary") else { throw invalid }
        for type in types {
            guard type.id > 0, let path = type["path"].string,
                  state["task_types"].array.contains(where: { $0.id == type.id && $0["name"].string == path })
            else { throw TrackingError("Task Types changed. Ask again.") }
        }
        if ["track", "backfill"].contains(kind) {
            guard (1...4).contains(types.count) else { throw invalid }
        } else if !types.isEmpty && (types.count > 1 || !["edit", "split"].contains(kind)) { throw invalid }
        let type = types.count == 1 ? types.first : types.first { $0.id == selection }
        if !types.isEmpty && type == nil { throw TrackingError("Choose a Task Type to continue.") }
        var fields: JSON = ["assistant_proposal_id": proposal["proposal_id"]]
        if let type { fields["task_type_id"] = type["id"] }
        if !name.isNull { fields["name"] = name }
        if !note.isNull { fields["note"] = note }
        if !task.isNull { fields["task_id"] = task["id"] }
        var linked: JSON?
        if !plan.isNull {
            guard ["track", "backfill"].contains(kind), types.count == 1, type?.id == plan["task_type"].id,
                  let saved = state["plans"].array.first(where: { $0.id == plan.id }),
                  saved["task_type_id"].int == type?.id, saved["task_id"] == plan["task"]["id"] else {
                throw TrackingError("That Planned Block changed. Review Day first.")
            }
            linked = saved
            fields["planned_block_id"] = saved["id"]
            fields["task_id"] = saved["task_id"]
        }

        func observed(_ item: JSON) throws -> JSON {
            guard let record = records.first(where: { $0.id == item.id }),
                  let observed = try instant("start_at", item), observed == TrackingTime.parse(record["start_at"]),
                  try instant("end_at", item) == TrackingTime.parse(record["end_at"]),
                  record["name"] == item["name"], record["task_id"] == item["task"]["id"],
                  record["task_type_id"] == item["task_type"]["id"] else { throw stale }
            return record
        }

        if kind == "stop" {
            guard let current else { throw TrackingError("Nothing is being tracked.") }
            label = "Stop tracking"
            affected = [current]
            steps = [Step(action: .stop, target: current, start: at, end: nil, fields: fields)]
        } else if kind == "track" {
            if let linked {
                fields["name"] = linked["name"]
                fields["note"] = linked["note"]
            }
            if let current, let since = TrackingTime.parse(current["start_at"]), since <= (at ?? now),
               current["task_type_id"] == fields["task_type_id"] {
                if let linked, current["task_id"] == linked["task_id"] {
                    guard current["planned_block_id"] != linked["id"] else {
                        throw TrackingError("This activity already counts toward the plan.")
                    }
                    label = "Count toward plan"
                    let content = current.fields(["task_type_id", "task_id", "name", "note"])
                        .merging(["planned_block_id": linked["id"], "assistant_proposal_id": proposal["proposal_id"]])
                    steps = [Step(action: .edit, target: current, start: since, end: nil, fields: content)]
                    affected = [current]
                    return
                }
                if linked == nil && (name.isNull || current["name"] == name) && (task.isNull || current["task_id"] == task["id"]) {
                    throw TrackingError("Already tracking this activity.")
                }
            }
            label = current == nil ? "Start tracking" : "Switch activity"
            affected = records.filter { (TrackingTime.parse($0["end_at"]) ?? .distantFuture) > (at ?? now) }
            steps = [Step(action: current == nil ? .start : .switch, target: current, start: at, end: nil, fields: fields)]
        } else if kind == "backfill" {
            guard let start, let end, start < end else { throw invalid }
            label = "Log time"
            affected = []
            steps = [Step(action: .add, target: nil, start: start, end: end, fields: fields)]
        } else {
            let record = try observed(proposal["target"])
            guard let left = TrackingTime.parse(record["start_at"]) else { throw invalid }
            let right = TrackingTime.parse(record["end_at"])
            var original = record.fields(["task_type_id", "task_id", "name", "note"])
            original["assistant_proposal_id"] = proposal["proposal_id"]
            switch kind {
            case "move_boundary":
                let following = try observed(proposal["next_target"])
                guard let right, let at, let last = TrackingTime.parse(following["end_at"]),
                      TrackingTime.parse(following["start_at"]) == right,
                      left < at && at < last && at != right && last <= now else { throw invalid }
                label = "Move boundary"
                affected = [record, following]
                steps = [Step(action: .moveBoundary, target: record, start: at, end: nil, fields: fields)]
            case "delete":
                guard let right else { throw TrackingError("Stop tracking before removing this record.") }
                label = "Delete Actual Block"
                affected = [record]
                steps = [Step(action: .delete, target: record, start: left, end: right, fields: fields)]
            case "split":
                guard let at, let right, left < at, at < right else { throw TrackingError("Choose a time inside an ended block.") }
                label = "Split Actual Block"
                affected = [record]
                let second = original.fields(["task_type_id", "task_id", "name"]).merging(fields)
                steps = [Step(action: .edit, target: record, start: left, end: at, fields: original),
                         Step(action: .add, target: nil, start: at, end: right, fields: second)]
            case "edit":
                guard right != nil || end == nil else { throw TrackingError("Use Stop to finish a running activity.") }
                label = "Edit Actual Block"
                affected = [record]
                var merged = original.merging(fields)
                if proposal["note_mode"] == "append", let previous = original["note"].string,
                   !previous.isEmpty, let newText = note.string { merged["note"] = .string(previous + "\n" + newText) }
                let removed = clear.map { $0 == "block_name" ? JSON.string("name") : $0 }
                for key in removed.compactMap(\.string) { merged[key] = .null }
                if !removed.isEmpty { merged["clear_fields"] = .array(removed) }
                steps = [Step(action: .edit, target: record, start: start ?? left, end: end ?? right, fields: merged)]
            default: throw invalid
            }
        }
        // The same validation handles overlapping ranges, future times and transition guards
        // both here and at confirmation. The trial journal never reaches disk.
        var trial = journal
        _ = try trial.apply(self, now: now)
    }
}

extension TrackingJournal {
    public mutating func apply(_ proposal: TrackingProposal, now: Date) throws -> [String] {
        guard proposals?[proposal.proposalID] == nil else { throw TrackingError("Already handled on this phone.") }
        var next = self
        var operations: [String] = []
        for step in proposal.steps {
            operations.append(try next.append(step.action, now: now, target: step.target, start: step.start,
                                              end: step.end, fields: step.fields))
        }
        if next.proposals == nil { next.proposals = [:] }
        next.proposals?[proposal.proposalID] = operations
        self = next
        return operations
    }
}
