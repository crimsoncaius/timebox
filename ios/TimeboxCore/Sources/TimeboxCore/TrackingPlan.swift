import Foundation

/// Capture a new Task Type together with its owning Activity. The server rejects a
/// path accompanied by a task_type_id key, even if that key's value is null.
public enum TrackingSelection {
    public static func fields(typeID: Int?, draftPath: String?, automatic: Bool, unspecifiedID: Int?,
                              taskID: Int?, plan: JSON?) -> JSON {
        var fields: JSON = [:]
        if let draftPath, !draftPath.isEmpty {
            fields["task_type_path"] = .string(draftPath)
        } else if let typeID {
            fields["task_type_id"] = .int(typeID)
        } else if !automatic {
            if let unspecifiedID { fields["task_type_id"] = .int(unspecifiedID) }
            else { fields["task_type_path"] = "unspecified" }
        }
        if let taskID { fields["task_id"] = .int(taskID) }
        if let plan, fields["task_type_path"].isNull, fields["task_type_id"] == plan["task_type_id"],
           taskID == plan["task_id"].int { fields["planned_block_id"] = plan["id"] }
        return fields
    }

    static func validate(_ selection: JSON) throws {
        if let path = selection["task_type_path"].string,
           selection.object["task_type_id"] != nil || path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            throw TrackingError("Choose an existing Task Type or enter a new path.")
        }
    }
}

/// A Plan Now save includes every affected plan ID and the exact revision previewed.
/// If time advances into the next plan the UI must show that new effect before retrying.
public struct TrackingPlan: Sendable {
    public let start: Date
    public let end: Date
    public let minutes: Int
    public let revision: JSON
    public let selected: JSON
    public let currentID: JSON
    public let matching: JSON?
    public let affected: [JSON]

    public init(snapshot: JSON, selected: JSON, start: Date, minutes: Int) {
        self.start = start
        self.minutes = minutes
        self.selected = selected
        let end = start.addingTimeInterval(Double(minutes) * 60)
        self.end = end
        revision = snapshot["plan_now_revision"]
        let current = snapshot["current"]
        currentID = current["id"]
        let path = selected["task_type_path"].string
        let selectedID = path.flatMap { name in
            snapshot["task_types"].array.first { $0["name"].string == name }?["id"]
        } ?? selected["task_type_id"]
        func same(_ row: JSON) -> Bool {
            (path == nil || !selectedID.isNull) && row["task_type_id"] == selectedID &&
                row["task_id"] == selected["task_id"] && row["name"] == selected["name"]
        }
        let plans = snapshot["plans"].array
        let match = plans.first { plan in
            guard same(plan), let range = TrackingTime.interval(plan) else { return false }
            guard range.start <= start else { return false }
            if range.end > start { return true }
            // An ended plan is extended only if no other plan has begun since.
            return same(current) && current["planned_block_id"].int == plan.id && !plans.contains { other in
                guard other.id != plan.id, let span = TrackingTime.interval(other) else { return false }
                return span.start < start && span.end > range.end
            }
        }
        matching = match
        affected = plans.filter { $0.id != match?.id && TrackingTime.overlaps($0, start: start, end: end) }
    }

    public func request() throws -> JSON {
        guard !revision.isNull, (1...90).contains(minutes) else {
            throw TrackingError("Sync first and choose a duration between 1 and 90 minutes.")
        }
        try TrackingSelection.validate(selected)
        guard !selected["name"].isNull || !selected["task_type_id"].isNull ||
                !selected["task_type_path"].isNull || !selected["task_id"].isNull else {
            throw TrackingError("Enter an activity name or choose a Task Type.")
        }
        var body: JSON = ["operation_id": .string(UUID().uuidString.lowercased()),
                          "revision": revision, "current_id": currentID,
                          "minutes": .int(minutes), "effective_at": TrackingTime.stamp(start),
                          "replace_plan_ids": .array(affected.map { $0["id"] })]
        for key in ["task_type_id", "task_type_path", "task_id", "name"] where !selected[key].isNull {
            if let id = selected[key].int, id <= 0 { throw TrackingError("Sync the selected item first.") }
            body[key] = selected[key]
        }
        return body
    }

    public static func effect(_ row: JSON, start: Date, end: Date) -> String {
        guard let span = TrackingTime.interval(row) else { return "Review" }
        if span.start < start && span.end > end { return "Split" }
        if span.start < start { return "Trim end" }
        if span.end > end { return row["end_at"].isNull ? "Resume after" : "Trim start" }
        return "Replace"
    }
}
