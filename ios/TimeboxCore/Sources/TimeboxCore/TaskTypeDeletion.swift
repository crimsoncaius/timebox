import Foundation

/// Keep the confirmation independent of live planner updates, including a later
/// edit to the target history of a goal with the same ID.
public struct TaskTypeDeletionReview: Sendable {
    public enum Resolution: Hashable, Sendable { case keep, move, delete }

    public struct Confirmation: Sendable {
        public let path: String
        public let title: String
        public let message: String
        public let query: [URLQueryItem]
    }

    public let type: JSON
    public let name: String
    public let goalSummaries: [String]
    public let changed: Bool
    private let token: String
    public var hasBlocks: Bool { (type["usage_count"].int ?? 0) > 0 }
    public var hasTasks: Bool {
        (type["task_usage_count"].int ?? 0) > 0 || (type["recurring_template_usage_count"].int ?? 0) > 0
    }

    public init(_ preview: JSON, expected: JSON, changed: Bool = false) throws {
        let current = preview["task_type"]
        let goals = preview["goal_summaries"].array.compactMap(\.string)
        guard current.id > 0, current.id == expected.id,
              current["created_at"] == expected["created_at"], current["created_at"].string != nil,
              let name = current["name"].string, let token = preview["preview_token"].string, !token.isEmpty,
              current["time_goal_usage_count"].int == goals.count else { throw PlannerFailure.inconsistent }
        self.type = current
        self.name = name
        self.token = token
        self.goalSummaries = goals
        self.changed = changed || current["name"] != expected["name"]
    }

    public func confirmation(clear: Bool, blocks: Resolution, goals: Resolution, destination: JSON?) -> Confirmation? {
        var query = [URLQueryItem(name: "preview_token", value: token)]
        var details: [String] = []
        if hasTasks {
            guard clear else { return nil }
            query.append(.init(name: "clear_task_references", value: "true"))
            let active = type["active_task_usage_count"].int ?? 0
            let archived = type["archived_task_usage_count"].int ?? 0
            let trashed = type["trashed_task_usage_count"].int ?? 0
            let series = type["recurring_template_usage_count"].int ?? 0
            details.append("\(active) active, \(archived) archived and \(trashed) trashed Tasks · \(series) Recurring Task Series.")
            details.append("Affected Tasks and Recurring Task Series will become Unset. Restoring a Task will not restore its type.")
        }
        if hasBlocks {
            switch blocks {
            case .keep: return nil
            case .delete:
                query.append(.init(name: "cascade_blocks", value: "true"))
                details.append("Delete all \(type["usage_count"].int ?? 0) time blocks using this type.")
            case .move:
                guard let destination, destination.id > 0, destination.id != type.id,
                      let path = destination["name"].string else { return nil }
                query.append(.init(name: "migrate_blocks_to", value: String(destination.id)))
                details.append("Move all \(type["usage_count"].int ?? 0) time blocks to \(path).")
            }
        }
        if !goalSummaries.isEmpty {
            details.append(goalSummaries.count == 1 ? "1 Time Goal." : "\(goalSummaries.count) Time Goals.")
            switch goals {
            case .keep: return nil
            case .delete:
                query.append(.init(name: "delete_goals", value: "true"))
                details.append("Deleting goals removes their targets and results, including ended goals.")
            case .move:
                guard let destination, destination.id > 0, destination.id != type.id,
                      let path = destination["name"].string else { return nil }
                query.append(.init(name: "migrate_goals_to", value: String(destination.id)))
                details.append("Retarget goals to \(path). Retargeting recalculates historical progress.")
            }
            details.append(contentsOf: goalSummaries)
        }
        details.append("This cannot be undone.")
        return Confirmation(path: "task-types/\(type.id)", title: "Delete \(name)?",
                            message: details.joined(separator: "\n"), query: query)
    }
}
